"""HTTP-only provider adapter: read-only SandBase quota tools + REST data APIs."""
from contextlib import contextmanager
import json
import time
import httpx
from provider_support import keys,redact
from web_safety import DemoError

class WebProviders:
    def __init__(self,lock):
        self.lock=lock;self.secrets=keys();self.deadline=time.monotonic()+220;self.session=None;self.rpc_id=0
        if not all(self.secrets.get(k) for k in ('SANDBASE_API_KEY','SEARCHAPI_API_KEY')):raise DemoError('API_KEYS_NOT_CONFIGURED')
        self.meta=httpx.Client(timeout=12,headers={'Authorization':'Bearer '+self.secrets['SANDBASE_API_KEY']})
    def close(self):self.meta.close()
    def check(self):
        self.lock.check()
        if time.monotonic()>self.deadline-30:raise DemoError('RUN_TIME_LIMIT')
    def tool(self,name,args):
        # Only the two non-billable control tools used by the official SandBase CLI.
        if name not in ('sandbase_account','sandbase_inspect'):raise DemoError('UNSUPPORTED_CONTROL_TOOL')
        self.check();self.rpc_id+=1
        headers={'Accept':'application/json, text/event-stream'}
        if self.session:headers['mcp-session-id']=self.session
        try:
            response=self.meta.post('https://api.sandbase.ai/v1/mcp',json={'jsonrpc':'2.0','id':self.rpc_id,'method':'tools/call','params':{'name':name,'arguments':args}},headers=headers)
            response.raise_for_status();self.session=response.headers.get('mcp-session-id',self.session)
            candidates=[response.text] if 'text/event-stream' not in response.headers.get('content-type','') else [s[5:].strip() for s in response.text.splitlines() if s.startswith('data:')]
            rpc=next(json.loads(s) for s in candidates if s and json.loads(s).get('id')==self.rpc_id)
            result=rpc.get('result') or {}
            if rpc.get('error') or result.get('isError'):raise DemoError('QUOTA_CONTROL_ERROR')
            data=result.get('structuredContent')
            if not data:
                data=json.loads('\n'.join(c['text'] for c in result.get('content',[]) if c.get('type')=='text'))
            return redact(data,self.secrets.values())
        except (httpx.HTTPError,ValueError,StopIteration,KeyError):raise DemoError('QUOTA_CONTROL_UNAVAILABLE') from None
    def control(self,args):
        if args==['balance']:return self.tool('sandbase_account',{})
        if args[:1]==['inspect']:return self.tool('sandbase_inspect',{'name':args[1]})
        if args[:2]!=['run','tiktok/shop-web/search-products-list']:raise DemoError('UNSUPPORTED_ENDPOINT')
        self.check()
        metadata=self.tool('sandbase_inspect',{'name':'tiktok/shop-web/search-products-list'})
        quota=self.tool('sandbase_account',{})
        if not metadata.get('pricing',{}).get('free_quota') or quota.get('free_api_quota',{}).get('remaining',0)<1:raise DemoError('SANDBASE_FREE_QUOTA_EXHAUSTED')
        params=json.loads(args[args.index('-i')+1])
        try:
            response=self.meta.post('https://api.sandbase.ai/v1/api/tiktok/shop-web/search-products-list',json=params,timeout=45)
            response.raise_for_status();body=redact(response.json(),self.secrets.values())
            # No retries, including a timeout that might already have consumed quota.
            if body.get('status') in ('failed','error','pending','running'):raise DemoError('SEARCH_NOT_COMPLETED')
            return body
        except (httpx.HTTPError,ValueError):raise DemoError('SEARCH_API_ERROR') from None
    def before_detail(self):
        self.check()
        with httpx.Client(timeout=12,headers={'Authorization':'Bearer '+self.secrets['SEARCHAPI_API_KEY']}) as client:
            try:
                r=client.get('https://www.searchapi.io/api/v1/me');r.raise_for_status();a=r.json().get('account',{})
            except (httpx.HTTPError,ValueError):raise DemoError('DETAIL_QUOTA_UNAVAILABLE') from None
        if a.get('monthly_allowance')!=0 or a.get('remaining_credits',0)<1:raise DemoError('SEARCHAPI_FREE_QUOTA_EXHAUSTED')
    @contextmanager
    def client_context(self):
        with httpx.Client(timeout=25,headers={'Authorization':'Bearer '+self.secrets['SEARCHAPI_API_KEY']}) as client:yield client
