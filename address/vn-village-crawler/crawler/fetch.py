import os, re, time, urllib.robotparser
from urllib.parse import urlsplit, urlunsplit, urljoin
import httpx
from bs4 import BeautifulSoup
from .storage import sha, norm

UA='VillageMappingResearchBot/0.1'
ALLOWED=('gov.vn','thuvienphapluat.vn')
MAX_BYTES=40*1024*1024


def allowed(url):
    try:
        p=urlsplit(url); h=p.hostname or ''
        return p.scheme=='https' and not p.username and not p.password and p.port in (None,443) and any(h==x or h.endswith('.'+x) for x in ALLOWED)
    except ValueError: return False


def clean_url(url):
    p=urlsplit(url); return urlunsplit((p.scheme,p.netloc,p.path,p.query,''))


class Fetcher:
    def __init__(self, delay=1.5, client=None):
        self.delay=max(1.0,delay); self.last={}; self.robots={}; self.client=client or httpx.Client(timeout=httpx.Timeout(35,connect=12),headers={'User-Agent':UA+(' ('+os.environ['CRAWLER_CONTACT']+')' if os.getenv('CRAWLER_CONTACT') else '')},follow_redirects=False)
    def pace(self, host, delay=None):
        time.sleep(max(0,(delay or self.delay)-(time.monotonic()-self.last.get(host,0))))
        self.last[host]=time.monotonic()
    def request(self,url,check_robots=True, max_bytes=MAX_BYTES):
        for _ in range(6):
            if not allowed(url): raise ValueError('URL outside HTTPS allowlist: '+url)
            host=urlsplit(url).netloc
            if check_robots and not self.permitted(url): raise PermissionError('robots.txt disallows or unavailable')
            rp=self.robots.get(host); delay=max(self.delay,rp.crawl_delay(UA) or rp.crawl_delay('*') or 0) if rp else self.delay
            for attempt in range(3):
                self.pace(host,delay)
                try:
                    with self.client.stream('GET',url) as r:
                        if r.status_code in (301,302,303,307,308):
                            url=clean_url(urljoin(url,r.headers['location'])); break
                        if r.status_code==404 and not check_robots: return url,'',b''
                        if r.status_code in (429,500,502,503,504):
                            if attempt==2: r.raise_for_status()
                            retry=r.headers.get('Retry-After',''); wait=int(retry) if retry.isdigit() else 2**(attempt+1)
                            if wait>120: raise RuntimeError('Retry-After >120s; retry later manually')
                            time.sleep(wait); continue
                        r.raise_for_status(); chunks=[]; size=0
                        for chunk in r.iter_bytes():
                            size+=len(chunk)
                            if size>max_bytes: raise ValueError('download exceeds size cap')
                            chunks.append(chunk)
                        return str(r.url),r.headers.get('content-type',''),b''.join(chunks)
                except (httpx.ConnectError,httpx.TimeoutException):
                    if attempt==2: raise
                    time.sleep(2**attempt)
            else: raise RuntimeError('download failed')
        raise RuntimeError('too many redirects')
    def permitted(self,url):
        host=urlsplit(url).netloc
        if host not in self.robots:
            try:
                _,_,data=self.request('https://'+host+'/robots.txt',False,512*1024)
                rp=urllib.robotparser.RobotFileParser(); rp.parse(data.decode('utf-8','replace').splitlines()); self.robots[host]=rp
            except Exception:
                return False
        return self.robots[host].can_fetch(UA,url)


def file_type(data,mime,url):
    if data.startswith(b'%PDF'): return 'pdf'
    if data.startswith(b'PK\x03\x04'):
        import zipfile,io
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist())>300*1024*1024: raise ValueError('archive expands beyond cap')
            names=set(z.namelist())
        if 'word/document.xml' in names: return 'docx'
        if 'xl/workbook.xml' in names: return 'xlsx'
    if 'html' in mime.lower() or b'<html' in data[:4096].lower(): return 'html'
    raise ValueError('Unsupported or blocked file format: '+mime)


def attachments(data,url):
    soup=BeautifulSoup(data,'html.parser'); out=[]
    for a in soup.find_all('a',href=True):
        target=clean_url(urljoin(url,a['href'])); label=norm(a.get_text(' ',strip=True)+' '+target)
        if not allowed(target) or target==url: continue
        path=urlsplit(target).path.lower()
        if path.endswith(('.pdf','.docx','.xlsx')) or ('doc2htm/' in path and path.endswith('.htm')) or ('download=1' in target) or ('phụ lục' in label and ('tải' in label or 'file' in label)):
            if target not in out: out.append(target)
    return out


def collect(store,fetcher,province=None,limit=100,depth=1,retry=False,max_links=25):
    seen=set(); count=0
    while count<limit:
        options=[r for r in store.selected(province) if r['state'] in ({'queued','error'} if retry else {'queued'}) and r['id'] not in seen and r['depth']<=depth]
        if not options: break
        row=options[0]; seen.add(row['id']); count+=1
        print(f"[fetch] {row['province']} {row['ward']} {row['url']}",flush=True)
        try:
            url,mime,data=fetcher.request(row['url']); ext=file_type(data,mime,url); digest=sha(data); path=store.root/'raw'/f'{digest}.{ext}'; path.write_bytes(data)
            store.update_doc(row['id'],state='downloaded',final_url=url,mime=ext,digest=digest,raw_path=str(path.relative_to(store.root)),error=None)
            if ext=='html' and row['depth']<depth:
                for target in attachments(data,url)[:max_links]: store.enqueue(row['province'],row['ward'],target,row['kind'],url,row['depth']+1)
        except Exception as exc:
            store.update_doc(row['id'],state='error',error=str(exc)); print(f'  ERROR: {exc}',flush=True)
