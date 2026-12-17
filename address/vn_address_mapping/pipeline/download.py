"""Bounded public-document downloads with persistent robots and URL state."""
import asyncio
from datetime import datetime, timezone
import ipaddress
import json
import re
import time
import urllib.robotparser
from urllib.parse import urljoin, urlsplit,parse_qs

from bs4 import BeautifulSoup
import httpx

from .core import LOG, canonical_url, digest, json_text, now

UA = 'VillageMappingResearchBot'
MAX_BYTES = 40 * 1024 * 1024
MANUAL_HOSTS = ('facebook.com', 'fb.com', 'fb.watch', 'tiktok.com', 'zalo.me', 'youtube.com', 'youtu.be')


def public_url(url):
    try:
        p = urlsplit(url)
        host = p.hostname or ''
        if p.scheme not in ('http', 'https') or p.username or p.password or p.port not in (None, 80, 443):
            return False
        if '.' not in host or host.endswith(('.local', '.localhost', '.internal')):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False


def manual_url(url):
    h = urlsplit(url).hostname or ''
    return any(h == x or h.endswith('.' + x) for x in MANUAL_HOSTS)


def file_type(data, mime='', filename=''):
    if b'%PDF-' in data[:1024]: return 'pdf'
    if data.startswith(b'\xff\xd8\xff'): return 'jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'): return 'png'
    if data.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
        if 'msword' in mime or urlsplit(filename).path.lower().endswith('.doc'):return 'doc'
        if 'ms-excel' in mime or urlsplit(filename).path.lower().endswith('.xls'):return 'xls'
    if data.startswith(b'PK\x03\x04'):
        import io, zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 300 * 1024 * 1024:
                raise ValueError('archive_expansion_limit')
            names = z.namelist()
        if 'word/document.xml' in names: return 'docx'
        if 'xl/workbook.xml' in names: return 'xlsx'
    if 'html' in mime.lower() or re.search(br'<(?:!doctype|html|body)', data[:8000], re.I): return 'html'
    if data.startswith(b'{') or data.startswith(b'['): return 'json'
    raise ValueError('unsupported_format:' + mime[:120])


def attached_urls(data, base):
    soup = BeautifulSoup(data, 'html.parser')
    for el in soup.select('nav,footer,header,aside,noscript'): el.decompose()
    links = []
    def embedded_target(url):
        for k,values in parse_qs(urlsplit(url).query).items():
            if k.lower() not in ('file','url','src'):continue
            for value in values:
                if public_url(value) and urlsplit(value).path.lower().endswith(('.pdf','.docx','.doc','.xlsx','.xls')):
                    yield canonical_url(value)
    links.extend(embedded_target(base))
    for el in soup.find_all(['a', 'iframe', 'embed', 'object']):
        raw = el.get('href') or el.get('src') or el.get('data') or el.get('data-src')
        if not raw: continue
        url = canonical_url(urljoin(base, raw))
        label = (el.get_text(' ', strip=True) + ' ' + url).casefold()
        path = urlsplit(url).path.casefold()
        isfile = path.endswith(('.pdf', '.docx', '.xlsx', '.doc', '.xls'))
        download = any(x in label for x in ['download=', '/download/', 'file_path=', 'fileid=', 'file=', '/tai-ve', 'attachment'])
        source = el.name == 'a' and any(x in label for x in ['sắp xếp', 'sáp nhập', 'tổ chức lại', 'phụ lục']) and any(x in label for x in ['thôn', 'xóm', 'ấp', 'tổ dân phố', 'khu phố', 'đề án', 'phương án'])
        excluded = any(x in url for x in ['googletagmanager.', 'google-analytics.', '/loaivb/', '?search=', 'type_id='])
        if not excluded and public_url(url) and url != canonical_url(base) and (isfile or download or source):
            if url not in links: links.append(url)
        for target in embedded_target(url):
            if target not in links:links.append(target)
    # Several Vietnamese CMSs keep their attachment URLs in script or data attrs.
    text = str(soup).replace('\\/', '/')
    for raw in re.findall(r'''(?:https?://|/)[^\s<>"']+\.(?:pdf|docx|xlsx)(?:\?[^\s<>"']*)?''', text, re.I):
        url = canonical_url(urljoin(base, raw))
        if public_url(url) and url not in links: links.append(url)
    return links


class Downloader:
    def __init__(self, store, workers=8, delay=1.5):
        self.store = store
        self.workers = workers
        self.delay = max(1.0, delay)
        self.locks = {}; self.last = {}; self.robot_cache = {}; self.blocked = {}
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10),
            headers={'User-Agent': UA + '/1.0 (public administrative document research)', 'Accept': '*/*'}, follow_redirects=False)

    async def close(self):
        await self.client.aclose()

    async def get(self, url, cap=MAX_BYTES, robot=False):
        for redirect in range(6):
            if not public_url(url): raise ValueError('non_public_or_unsupported_url')
            host = urlsplit(url).netloc
            if not robot:
                permitted, note, crawl_delay = await self.robots(url)
                if not permitted: raise PermissionError(note)
                if host in self.blocked: raise PermissionError(self.blocked[host])
            else:
                note = ''; crawl_delay = self.delay
            lock = self.locks.setdefault(host, asyncio.Lock())
            async with lock:
                await asyncio.sleep(max(0, crawl_delay - (time.monotonic() - self.last.get(host, 0))))
                self.last[host] = time.monotonic()
                for attempt in range(3):
                    try:
                        async with self.client.stream('GET', url) as r:
                            if r.status_code in (301, 302, 303, 307, 308):
                                url = canonical_url(urljoin(url, r.headers['location'])); break
                            if r.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                                retry = r.headers.get('Retry-After', '')
                                wait = int(retry) if retry.isdigit() else 2 ** (attempt + 1)
                                if wait > 30: raise RuntimeError('retry_later_retry_after_' + str(wait))
                                await asyncio.sleep(wait); continue
                            if not robot and r.status_code in (401, 403, 429):
                                self.blocked[host] = 'host_access_restricted_HTTP_' + str(r.status_code)
                            chunks = []; size = 0
                            async for chunk in r.aiter_bytes():
                                size += len(chunk)
                                if size > cap: raise ValueError('download_size_limit')
                                chunks.append(chunk)
                            return str(r.url), r.status_code, r.headers.get('content-type', ''), b''.join(chunks), note
                    except httpx.TransportError:
                        if attempt == 2:
                            if not robot: self.blocked[host] = 'host_network_unreachable'
                            raise
                        await asyncio.sleep(2 ** attempt)
        raise RuntimeError('redirect_limit')

    async def robots(self, url):
        p = urlsplit(url); host = p.netloc
        if host in self.robot_cache:
            rule = self.robot_cache[host]
            return (rule[0].can_fetch(UA, url) if rule[0] else rule[1], rule[2], rule[3])
        # One lock for initial robots loading per host; other targets await it.
        lock = self.locks.setdefault('robots:' + host, asyncio.Lock())
        async with lock:
            if host in self.robot_cache:
                return await self.robots(url)
            rp = None; allowed = False; note = ''; delay = self.delay
            saved = self.store.rows('SELECT * FROM robots WHERE host=?', (host,))
            recent = saved and (datetime.now(timezone.utc) - datetime.fromisoformat(saved[0]['checked'])).total_seconds() < 86400
            try:
                if recent:
                    status, body = saved[0]['status'], saved[0]['body']
                else:
                    _, status, _, raw, _ = await self.get(f'{p.scheme}://{host}/robots.txt', cap=512*1024, robot=True)
                    body = raw.decode('utf-8', errors='replace')
                if 200 <= status < 300:
                    rp = urllib.robotparser.RobotFileParser(); rp.parse(body.splitlines())
                    allowed = rp.can_fetch(UA, url)
                    delay = max(self.delay, rp.crawl_delay(UA) or rp.crawl_delay('*') or 0)
                    note = 'robots_rules_applied'
                elif 400 <= status < 500 and status != 429:
                    # RFC 9309 §2.3.1.3: robots 4xx is unavailable, not target authorization.
                    # A 401/403 on the actual document is always respected and recorded.
                    allowed = True; note = f'robots_unavailable_HTTP_{status}_RFC9309_2.3.1.3'
                else:
                    note = 'robots_unreachable_HTTP_' + str(status)
                self.store.execute('INSERT OR REPLACE INTO robots VALUES(?,?,?,?,?)', (host, status, body, now(), note))
            except Exception as exc:
                note = 'robots_unreachable:' + type(exc).__name__
            self.robot_cache[host] = (rp, allowed, note, delay)
            return allowed, note, delay

    async def download(self, row):
        doc_id = row['id']; url = row['url']
        if manual_url(url):
            self.store.update_doc(doc_id, state='manual_access_required', error='social_media_or_auth_provider_not_automatically_crawled')
            return
        if not public_url(url):
            self.store.update_doc(doc_id, state='unsupported_url', error='non_public_url'); return
        LOG.info('Fetch %s %s', doc_id, url)
        self.store.update_doc(doc_id, attempts=row['attempts'] + 1)
        try:
            final, status, mime, data, note = await self.get(url)
            if status < 200 or status >= 300:
                self.store.update_doc(doc_id, state='access_restricted' if status in (401, 403, 429) else 'http_error',
                    final_url=final, http_status=status, error='HTTP_' + str(status), robots_note=note)
                return
            try:ext = file_type(data, mime,final)
            except ValueError as exc:
                sha=digest(data);path=self.store.root/'raw'/(sha+'.bin')
                if not path.exists():path.write_bytes(data)
                self.store.update_doc(doc_id,state='unsupported_format',final_url=final,http_status=status,mime=mime,sha256=sha,path=str(path.relative_to(self.store.root)),error=str(exc),robots_note=note)
                return
            if ext == 'html':
                sample = BeautifulSoup(data, 'html.parser').get_text(' ', strip=True)
                if len(sample) < 300 and any(x in sample.casefold() for x in ['captcha', 'access denied', 'verify you are human', 'just a moment']):
                    self.store.update_doc(doc_id, state='access_restricted', error='interactive_challenge', http_status=status, robots_note=note)
                    return
            sha = digest(data); path = self.store.root / 'raw' / (sha + '.' + ext)
            if not path.exists(): path.write_bytes(data)
            self.store.update_doc(doc_id, state='downloaded', final_url=final, http_status=status, mime=ext, sha256=sha,
                path=str(path.relative_to(self.store.root)), error=None, robots_note=note)
            scopes = self.store.rows('SELECT * FROM scopes WHERE doc_id=?', (doc_id,))
            for s in scopes:
                folder = self.store.root / 'by_province' / (s['province_code'] or 'unknown') / (s['ward_code'] or 'province')
                folder.mkdir(parents=True, exist_ok=True)
                (folder / (str(doc_id) + '.json')).write_text(json_text({'source_url': url, 'sha256': sha, 'raw_path': str(path.resolve())}))
            if row['depth'] < 2:
                attached = attached_urls(data, final) if ext == 'html' else []
                if ext == 'pdf':
                    import pymupdf as fitz
                    with fitz.open(stream=data, filetype='pdf') as pdf:
                        for page in pdf:
                            for link in page.get_links():
                                target = link.get('uri', '')
                                if public_url(target): attached.append(target)
                for target in attached[:12]:
                    for s in scopes:
                        self.store.enqueue(target, s['province_code'], s['ward_code'], 'attachment:' + str(doc_id), row['priority'], doc_id, row['depth'] + 1)
        except Exception as exc:
            state = 'robots_blocked' if isinstance(exc, PermissionError) and 'robots' in str(exc) else 'download_error'
            if isinstance(exc, PermissionError) and 'host_access' in str(exc): state = 'access_restricted'
            self.store.update_doc(doc_id, state=state, error=type(exc).__name__ + ': ' + str(exc)[:700])
            LOG.warning('Download %s: %s', doc_id, str(exc)[:180])

    async def bounded_download(self, row):
        try:
            await asyncio.wait_for(self.download(row), timeout=180)
        except asyncio.TimeoutError:
            self.store.update_doc(row['id'],state='download_error',error='total_document_deadline_180_seconds')
            LOG.warning('Download %s exceeded total 180-second deadline',row['id'])


async def collect(store, province=None, wards=None, limit=0, workers=8, retry=False):
    downloader = Downloader(store, workers)
    seen = set(); processed = 0
    states = ['queued'] + (['download_error', 'http_error', 'robots_blocked'] if retry else [])
    pending = {}
    try:
        while True:
            queue = [d for d in store.selected_docs(province, wards, states) if d['id'] not in seen]
            host_counts = {}
            for d in pending.values():
                h = urlsplit(d['url']).netloc; host_counts[h] = host_counts.get(h, 0) + 1
            for d in queue:
                if len(pending) >= workers or (limit and len(seen) >= limit): break
                host = urlsplit(d['url']).netloc
                if host_counts.get(host, 0) >= 2: continue
                host_counts[host] = host_counts.get(host, 0) + 1
                seen.add(d['id'])
                pending[asyncio.create_task(downloader.bounded_download(d))] = d
            if not pending: break
            done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result(); del pending[task]; processed += 1
            if processed % 20 == 0 or not pending:
                LOG.info('Checkpoint: %s URLs processed, %s in flight', processed, len(pending))
    finally:
        await downloader.close()
    return processed
