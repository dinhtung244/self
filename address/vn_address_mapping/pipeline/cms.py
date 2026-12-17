"""Read-only POST used by a public CMS, discovered in each source page."""
import asyncio
import html
import json
import re
from urllib.parse import urljoin,urlsplit
from bs4 import BeautifulSoup

from .core import LOG,digest,json_text,now,canonical_url
from .download import Downloader,attached_urls,public_url
from .parse import parse_file


async def read_cms(store,province=None,wards=None):
    store.execute('''CREATE TABLE IF NOT EXISTS cms_snapshots(doc_id INTEGER PRIMARY KEY,state TEXT,request TEXT,sha256 TEXT,path TEXT,error TEXT,updated TEXT)''')
    selected=[]
    for d in store.selected_docs(province,wards,['parsed','needs_ocr']):
        if d['mime']!='html' or store.rows('SELECT doc_id FROM cms_snapshots WHERE doc_id=?',(d['id'],)):continue
        source=(store.root/d['path']).read_text(errors='replace')
        if '/api/TinBaiNew/BaiVIetApi/Detail' not in source:continue
        slug=re.search(r'let chiTiet\s*=\s*"([^"]+)"',source)
        pid=re.search(r'let tpid\s*=\s*(\d+)',source)
        module=re.search(r'const ModuleId\s*=\s*(\d+)',source)
        tab=re.search(r'const TabId\s*=\s*(\d+)',source)
        if all([slug,pid,module,tab]):selected.append((d,slug[1],int(pid[1]),module[1],tab[1]))
    f=Downloader(store,workers=4);semaphore=asyncio.Semaphore(4)
    async def one(item):
      async with semaphore:
        d,slug,pid,module,tab=item;p=urlsplit(d['url']);endpoint=f'{p.scheme}://{p.netloc}/api/TinBaiNew/BaiVIetApi/Detail'
        payload={'ID':slug,'PortalID':pid,'ChuyenMucKhac':True,'LienThong':False,'ThongTinMoRong':True}
        request={'method':'POST','url':endpoint,'json':payload,'discovered_in_document':d['id']}
        try:
            allowed,note,delay=await f.robots(endpoint)
            if not allowed:raise PermissionError(note)
            # A fresh renderer may just have accessed this host; wait its full delay.
            async with f.locks.setdefault(p.netloc,asyncio.Lock()):
                await asyncio.sleep(delay)
                r=await f.client.post(endpoint,json=payload,headers={'Referer':d['url'],'ModuleId':module,'TabId':tab})
            r.raise_for_status()
            if len(r.content)>40*1024*1024:raise ValueError('CMS_response_size_limit')
            data=r.json();article=data.get('BaiViet')
            if not isinstance(article,dict):raise ValueError('CMS_no_article')
            content=article.get('BaiViet') or ''
            sha=digest(r.content);relative='raw/'+sha+'.cms.json';(store.root/relative).write_bytes(r.content)
            body='<html><head><title>'+html.escape(article.get('TieuDe',''))+'</title></head><body>'+content+'</body></html>'
            bodyhash=digest(body.encode());bodypath=store.root/'raw'/(bodyhash+'.cms.html');bodypath.write_text(body)
            original=store.root/'text'/(d['sha256']+'.json');parsed=json.loads(original.read_text());extra=parse_file(bodypath,'html')
            for u in extra['units']:u['locator']='cms_article'
            parsed['units'].extend(extra['units']);parsed['cms_snapshot']={'sha256':sha,'path':relative,'request':request,'html_sha256':bodyhash}
            tmp=original.with_suffix('.tmp.json');tmp.write_text(json_text(parsed));tmp.replace(original)
            store.update_doc(d['id'],state='parsed');store.execute('DELETE FROM extraction WHERE doc_id=?',(d['id'],))
            links=attached_urls(content.encode(),d['url'])
            for img in BeautifulSoup(content,'html.parser').find_all('img'):
                raw=img.get('src') or img.get('data-src')
                if raw:
                    url=canonical_url(urljoin(d['url'],raw))
                    if public_url(url) and urlsplit(url).path.lower().endswith(('.jpg','.jpeg','.png')):links.append(url)
            def strings(x):
                if isinstance(x,str):yield x
                elif isinstance(x,dict):
                    for v in x.values():yield from strings(v)
                elif isinstance(x,list):
                    for v in x:yield from strings(v)
            for raw in strings(data.get('TepKemTheo',[])):
                url=canonical_url(urljoin(d['url'],raw))
                if public_url(url) and urlsplit(url).path.lower().endswith(('.pdf','.doc','.docx','.xls','.xlsx')):links.append(url)
            if d['depth']<2:
                for url in list(dict.fromkeys(links))[:24]:
                    for s in store.rows('SELECT * FROM scopes WHERE doc_id=?',(d['id'],)):store.enqueue(url,s['province_code'],s['ward_code'],'cms_attachment:'+str(d['id']),d['priority'],d['id'],d['depth']+1)
            store.execute('INSERT OR REPLACE INTO cms_snapshots VALUES(?,?,?,?,?,?,?)',(d['id'],'retrieved',json_text(request),sha,relative,'',now()))
            LOG.info('CMS doc=%s: %s article characters, %s attachments',d['id'],len(content),len(set(links)))
        except Exception as exc:
            store.execute('INSERT OR REPLACE INTO cms_snapshots VALUES(?,?,?,?,?,?,?)',(d['id'],'access_limited' if isinstance(exc,PermissionError) else 'read_error',json_text(request),'','',str(exc)[:1000],now()))
            LOG.warning('CMS doc=%s: %s',d['id'],str(exc)[:160])
    try:await asyncio.gather(*(one(item) for item in selected))
    finally:await f.close()
    return len(selected)
