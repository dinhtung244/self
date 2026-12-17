"""Optional anonymous JavaScript rendering; no login or challenge handling."""
import asyncio
import json
import time
from urllib.parse import urlsplit

from .core import LOG,digest,json_text,now
from .download import Downloader,UA,attached_urls,manual_url,public_url
from .parse import parse_file


async def render_pages(store,province=None,wards=None,limit=0,retry=False):
    from playwright.async_api import async_playwright
    store.execute('''CREATE TABLE IF NOT EXISTS browser_snapshots(
        doc_id INTEGER PRIMARY KEY,state TEXT,sha256 TEXT,path TEXT,error TEXT,updated TEXT)''')
    selected=[]
    for d in store.selected_docs(province,wards,['parsed','needs_ocr']):
        if d['mime']!='html':continue
        old=store.rows('SELECT state FROM browser_snapshots WHERE doc_id=?',(d['id'],))
        if old and (not retry or old[0]['state']=='rendered'):continue
        text=store.root/'text'/(d['sha256']+'.json')
        if not text.exists():continue
        parsed=json.loads(text.read_text())
        if parsed.get('cms_snapshot'):continue
        if any('little_text_or_javascript_page' in w for w in parsed.get('warnings',[])):selected.append(d)
    if limit:selected=selected[:limit]
    if not selected:return 0
    fetcher=Downloader(store,workers=2);count=0
    async with async_playwright() as playwright:
        browser=await playwright.chromium.launch(channel='chrome',headless=True)
        try:
            for d in selected:
                context=await browser.new_context(user_agent=UA+'/1.0 (public document research)',service_workers='block')
                page=await context.new_page();denied=[]
                async def raw_route(route,request,_denied=denied,_counter=None):
                    url=request.url;host=urlsplit(url).netloc
                    if request.method!='GET' or not public_url(url) or manual_url(url) or request.resource_type in ('image','font','media','stylesheet') or any(t in host for t in ('googletagmanager','google-analytics','doubleclick')):
                        await route.abort();return
                    permitted,note,delay=await fetcher.robots(url)
                    if not permitted:
                        _denied.append(note);await route.abort();return
                    lock=fetcher.locks.setdefault(host,asyncio.Lock())
                    async with lock:
                        await asyncio.sleep(max(0,delay-(time.monotonic()-fetcher.last.get(host,0))))
                        fetcher.last[host]=time.monotonic();await route.continue_()
                requests=[0]
                async def route_request(route,request,_raw=raw_route,_counter=requests,_denied=denied):
                    _counter[0]+=1
                    try:
                        if _counter[0]>100:
                            _denied.append('page_request_limit_100');await route.abort();return
                        await _raw(route,request)
                    except Exception as exc:
                        _denied.append('resource_error:'+type(exc).__name__)
                        try:await route.abort()
                        except Exception:pass
                await page.route('**/*',route_request)
                try:
                    response=await page.goto(d['final_url'] or d['url'],wait_until='domcontentloaded',timeout=45000)
                    if response and response.status in (401,403,429):raise PermissionError('browser_HTTP_'+str(response.status))
                    try:await page.wait_for_load_state('networkidle',timeout=10000)
                    except Exception:pass
                    html=await page.content();body=await page.locator('body').inner_text()
                    if any(x in body.casefold() for x in ('verify you are human','just a moment','access denied','captcha')) and len(body)<600:raise PermissionError('browser_interactive_challenge')
                    sha=digest(html.encode());relative='raw/'+sha+'.rendered.html';target=store.root/relative
                    target.write_text(html,encoding='utf-8')
                    original=store.root/'text'/(d['sha256']+'.json');parsed=json.loads(original.read_text())
                    rendered=parse_file(target,'html')
                    for u in rendered['units']:u['locator']='rendered_html'
                    parsed['units'].extend(rendered['units']);parsed['rendered_snapshot']={'sha256':sha,'path':relative,'browser':'Chrome','source_url':page.url}
                    temporary=original.with_suffix('.tmp.json');temporary.write_text(json_text(parsed));temporary.replace(original)
                    store.execute('DELETE FROM extraction WHERE doc_id=?',(d['id'],));store.update_doc(d['id'],state='parsed')
                    store.execute('INSERT OR REPLACE INTO browser_snapshots VALUES(?,?,?,?,?,?)',(d['id'],'rendered',sha,relative,json_text({'blocked_resources':denied}),now()))
                    scopes=store.rows('SELECT * FROM scopes WHERE doc_id=?',(d['id'],))
                    if d['depth']<2:
                        for url in attached_urls(html.encode(),page.url)[:12]:
                            for s in scopes:store.enqueue(url,s['province_code'],s['ward_code'],'browser_attachment:'+str(d['id']),d['priority'],d['id'],d['depth']+1)
                    count+=1;LOG.info('Browser rendered %s: %s body characters',d['id'],len(body))
                except Exception as exc:
                    store.execute('INSERT OR REPLACE INTO browser_snapshots VALUES(?,?,?,?,?,?)',(d['id'],'access_limited' if isinstance(exc,PermissionError) else 'render_error','','',str(exc)[:1000],now()))
                    LOG.warning('Browser %s: %s',d['id'],str(exc)[:160])
                finally:await context.close()
        finally:
            await browser.close();await fetcher.close()
    return count
