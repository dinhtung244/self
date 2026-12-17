"""One active run and conservative request reservations; no quota overage fallback."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import time
from datetime import datetime, timezone
import httpx

class DemoError(Exception):
    def __init__(self,code):self.code=code;super().__init__(code)

LIMITS={'search':10,'detail':20,'total_detail':20}
def limits():
    return {k:int(os.getenv('DEMO_MAX_'+k.upper()+'_REQUESTS',v)) for k,v in LIMITS.items()}

class LocalLease:
    def __init__(self,cost):self.cost=cost;self.file=None
    def __enter__(self):
        import fcntl
        directory=Path(os.getenv('DEMO_LOCAL_STATE_DIR','.demo-state'));directory.mkdir(parents=True,exist_ok=True)
        self.file=(directory/'lock').open('a+')
        try:fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:self.file.close();raise DemoError('RUN_BUSY')
        self.path=directory/'budget.json'
        try:
            data=json.loads(self.path.read_text()) if self.path.exists() else {}
            day=datetime.now(timezone.utc).date().isoformat()
            if data.get('day')!=day:data={'day':day,'search':0,'detail':0,'total_detail':data.get('total_detail',0)}
            lim=limits()
            if any(data.get(k,0)+self.cost.get(k,0)>lim[k] for k in lim):raise DemoError('APP_BUDGET_EXHAUSTED')
            for k in lim:data[k]=data.get(k,0)+self.cost.get(k,0)
            self.path.write_text(json.dumps(data))
            return self
        except Exception:self.__exit__(None,None,None);raise
    def check(self):
        if self.file is None or self.file.closed:raise DemoError('LOCK_LOST')
    def __exit__(self,*_):
        if self.file and not self.file.closed:self.file.close()

class RedisLease:
    ACQUIRE="""
if redis.call('EXISTS',KEYS[1])==1 then return 'RUN_BUSY' end
for i=2,4 do
 if tonumber(redis.call('GET',KEYS[i]) or '0')+tonumber(ARGV[i])>tonumber(ARGV[i+3]) then return 'APP_BUDGET_EXHAUSTED' end
end
redis.call('SET',KEYS[1],ARGV[1],'EX',900)
for i=2,4 do redis.call('INCRBY',KEYS[i],ARGV[i]); if i<4 then redis.call('EXPIRE',KEYS[i],172800) end end
return 'OK'
"""
    RELEASE="if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0"
    def __init__(self,cost):
        self.cost=cost;self.owner=secrets.token_hex(20)
        self.url=os.environ.get('UPSTASH_REDIS_REST_URL','').rstrip('/')
        self.token=os.environ.get('UPSTASH_REDIS_REST_TOKEN','')
        if not self.url.startswith('https://') or not self.token:raise DemoError('SHARED_LOCK_NOT_CONFIGURED')
        # Same provider keys across deployments => same lock and quota ledger.
        fingerprint=hashlib.sha256((os.getenv('SANDBASE_API_KEY','')+os.getenv('SEARCHAPI_API_KEY','')).encode()).hexdigest()[:24]
        base='tiktok-demo:'+fingerprint;day=datetime.now(timezone.utc).date().isoformat()
        self.keys=[base+':lock',base+':'+day+':search',base+':'+day+':detail',base+':total-detail']
    def command(self,args):
        try:
            r=httpx.post(self.url,json=args,headers={'Authorization':'Bearer '+self.token},timeout=8)
            r.raise_for_status();data=r.json()
            if data.get('error'):raise DemoError('SHARED_LOCK_UNAVAILABLE')
            return data.get('result')
        except httpx.HTTPError:raise DemoError('SHARED_LOCK_UNAVAILABLE') from None
    def __enter__(self):
        lim=limits();result=self.command(['EVAL',self.ACQUIRE,4,*self.keys,self.owner,self.cost['search'],self.cost['detail'],self.cost['total_detail'],lim['search'],lim['detail'],lim['total_detail']])
        if result!='OK':raise DemoError(result if result in ('RUN_BUSY','APP_BUDGET_EXHAUSTED') else 'SHARED_LOCK_UNAVAILABLE')
        return self
    def check(self):
        if self.command(['GET',self.keys[0]])!=self.owner:raise DemoError('LOCK_LOST')
    def __exit__(self,*_):
        try:self.command(['EVAL',self.RELEASE,1,self.keys[0],self.owner])
        except DemoError:pass # Expiry remains conservative; never delete another owner's lease.

def lease(search,detail):
    cost={'search':search,'detail':detail,'total_detail':detail}
    if os.environ.get('VERCEL') or os.environ.get('UPSTASH_REDIS_REST_URL'):return RedisLease(cost)
    return LocalLease(cost)
