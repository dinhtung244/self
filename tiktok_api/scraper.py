"""Local TikTok Shop VN scraper. Public HTTP first; no challenge bypass."""
import argparse
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx


class ScrapeError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def validate_url(url):
    p = urlsplit(url)
    if (p.scheme != 'https' or not p.hostname or
            not (p.hostname == 'tiktok.com' or p.hostname.endswith('.tiktok.com')) or
            p.username or p.password or p.port not in (None, 443)):
        raise ScrapeError('INVALID_URL', 'Expected an HTTPS TikTok URL.')
    return url


def product_id(url):
    p = urlsplit(url)
    m = re.search(r'/(?:pdp|product)/(?:(?:[^/]+)/)?(\d+)(?:/|$)', p.path)
    if m:
        return m[1]
    for key in ('product_id', 'item_id'):
        value = parse_qs(p.query).get(key, [None])[0]
        if value and value.isdigit():
            return value
    return None


class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts = {}
        self.active = None
        self.canonical = None
        self.text = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag == 'script' and attrs.get('id') == '__MODERN_ROUTER_DATA__':
            self.active = attrs['id']
            self.scripts[self.active] = ''
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical = attrs.get('href')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        if tag == 'script':
            self.active = None

    def handle_data(self, data):
        if self.active:
            self.scripts[self.active] += data
        if not self.hidden:
            self.text.append(data)


def check_access(html, status=200):
    doc = Document()
    doc.feed(html)
    visible = ' '.join(doc.text).lower()
    if 'SlardarWAF' in html and '_wafchallengeid' in html:
        raise ScrapeError('ACCESS_DENIED', 'TikTok returned a WAF challenge; stopped without executing it.')
    if any(s in visible for s in ('security check', 'verify you are human',
                                  'complete the captcha', 'verify to continue',
                                  'drag the slider', 'xác minh bạn là con người')):
        raise ScrapeError('CAPTCHA_BLOCKED', 'TikTok returned a security challenge; stopped without solving or retrying.')
    if status in (401, 403, 429, 451) or any(s in visible for s in ('access denied', 'too many requests')):
        raise ScrapeError('ACCESS_DENIED', f'Access refused (HTTP {status}); no retry.')
    if status >= 400:
        raise ScrapeError('HTTP_ERROR', f'HTTP {status}')
    return doc


def request_page(client, url, attempts):
    """GET redirects explicitly so every destination is checked before fetching."""
    for _ in range(11):
        validate_url(url)
        r = client.get(url)
        attempts.append({'method': 'httpx', 'url': str(r.url), 'status': r.status_code,
                         'bytes': len(r.content), 'location': r.headers.get('location')})
        if r.is_redirect:
            check_access(r.text, r.status_code)
            url = urljoin(url, r.headers.get('location', ''))
            continue
        return r
    raise ScrapeError('REDIRECT_LIMIT', 'Too many redirects.')


def embedded_data(html, expected_id):
    doc = check_access(html)
    script = doc.scripts.get('__MODERN_ROUTER_DATA__')
    if not script:
        raise ScrapeError('NO_EMBEDDED_DATA', 'No __MODERN_ROUTER_DATA__ in HTML.')
    try:
        raw = json.loads(script)
    except json.JSONDecodeError as exc:
        raise ScrapeError('INVALID_EMBEDDED_JSON', str(exc)) from exc
    # Scope to PDP components, never recommendation cards or global ID-only stubs.
    for page in raw.get('loaderData', {}).values():
        if not isinstance(page, dict):
            continue
        components = page.get('page_config', {}).get('components_map', [])
        if not isinstance(components, list):
            continue
        for component in components:
            data = component.get('component_data', {})
            if component.get('component_name') == 'product_info' and data.get('error_code'):
                raise ScrapeError('PRODUCT_UNAVAILABLE',
                                  f"TikTok {data['error_code']}: {data.get('error_message', 'Product unavailable')}")
            p = data.get('product_info', {})
            if p.get('title') and p.get('product_id'):
                if expected_id and str(p['product_id']) != expected_id:
                    raise ScrapeError('PRODUCT_ID_MISMATCH', 'Response belongs to a different product.')
                return raw, p, data.get('shop_info'), doc.canonical
    raise ScrapeError('PRODUCT_UNAVAILABLE', 'PDP JSON present, but no actual product detail. Product may be unavailable.')


def description(blocks):
    lines = []
    for block in blocks or []:
        if block.get('type') == 'text' and isinstance(block.get('text'), str):
            lines.append(block['text'])
        elif block.get('type') in ('ul', 'ol'):
            lines.extend(s for s in block.get('content', []) if isinstance(s, str))
    return '\n\n'.join(lines) or None


def numeric(value, integer=False):
    if value is None or isinstance(value, bool):
        return None
    text = str(value)
    if not re.fullmatch(r'\d+(?:\.\d+)?', text):
        return None
    if integer:
        return int(text) if text.isdigit() else None
    return float(text)


def image_assets(p):
    """Only seller product media; exclude review photos, avatars and promotions."""
    sources = [('gallery', p.get('images') or []),
               ('description', [b.get('image') for b in p.get('desc_blocks', []) if b.get('type') == 'image']),
               ('size_guide', [(p.get('size_guide') or {}).get('image')])]
    for prop in p.get('sale_props') or []:
        sources.append(('variant', [v.get('image') for v in prop.get('sale_prop_values', [])]))
    assets = {}
    for kind, images in sources:
        for img in images:
            if not isinstance(img, dict):
                continue
            urls = [u for u in img.get('url_list', []) if isinstance(u, str) and u.startswith('https://')]
            if not urls:
                continue
            key = img.get('uri') or urls[0]
            if key not in assets:
                assets[key] = {'uri': img.get('uri'), 'roles': [], 'urls': [],
                               'width': img.get('width'), 'height': img.get('height')}
            asset = assets[key]
            if kind not in asset['roles']:
                asset['roles'].append(kind)
            asset['urls'] = list(dict.fromkeys(asset['urls'] + urls))
    return list(assets.values())


def normalize(p, shop, input_url, resolved_url, canonical):
    price = p.get('price') or {}
    review = p.get('review') or {}
    assets = image_assets(p)
    videos = []
    video_assets = {}
    for key in ('header_video', 'desc_video'):
        video = p.get(key) or {}
        if video:
            # Only an explicit source ID establishes that two roles share a video.
            identity = video.get('id') or key
            asset = video_assets.setdefault(identity, {'video_id': video.get('id'),
                'roles': [], 'representations': []})
            asset['roles'].append(key)
        for info in video.get('video_infos', []):
            if info not in asset['representations']:
                asset['representations'].append(info)
            for field in ('main_url', 'backup_url'):
                url = info.get(field)
                if url and url not in videos:
                    videos.append(url)
    skus = []
    for sku in p.get('skus') or []:
        sp = sku.get('price') or {}
        skus.append({'sku_id': sku.get('sku_id'), 'attributes': sku.get('sku_sale_props') or None,
                     'price_current': sp.get('sale_price_decimal'),
                     'price_original': sp.get('origin_price_decimal'),
                     'currency': sp.get('currency_name'), 'stock': sku.get('stock'),
                     'status': sku.get('status')})
    return {'product_id': str(p['product_id']), 'name': p.get('title'),
            'description': description(p.get('desc_blocks')), 'description_blocks': p.get('desc_blocks') or None,
            'images': list(dict.fromkeys(u for a in assets for u in a['urls'])) or None,
            'image_assets': assets or None, 'videos': videos or None,
            'video_assets': list(video_assets.values()) or None,
            # Preserve localized display prices, don't guess separators or interval endpoints.
            'price_current': price.get('real_price'), 'price_original': price.get('original_price'),
            'currency': price.get('currency'), 'price_details': price or None,
            'skus': skus or None, 'variants': p.get('sale_props') or None,
            'sold_count': numeric(p.get('sold_count'), integer=True),
            'sold_count_note': p.get('sold_count_note'),
            'rating': numeric(review.get('product_rating')), 'review_count': numeric(review.get('review_count'), integer=True),
            'shop': shop or p.get('seller') or None, 'specifications': p.get('specifications') or None,
            'input_url': input_url, 'resolved_url': resolved_url,
            'product_url': canonical or resolved_url,
            'captured_at': datetime.now(timezone.utc).isoformat()}


def browser_page(url, folder, attempts, headed=False):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel='chrome', headless=not headed)
            try:
                page = browser.new_page()
                response = page.goto(validate_url(url), wait_until='domcontentloaded', timeout=30000)
                attempts.append({'method': 'playwright', 'url': page.url,
                                 'status': response.status if response else None})
                for _ in range(8):
                    html = page.content()
                    (folder / 'playwright.html').write_text(html, encoding='utf-8')
                    check_access(html, response.status if response else 200)
                    if '__MODERN_ROUTER_DATA__' in html:
                        break
                    page.wait_for_timeout(1000)
                attempts[-1].update(url=page.url, bytes=len(html.encode()))
                page.screenshot(path=str(folder / 'playwright.png'), full_page=True)
                return html, page.url
            finally:
                browser.close()
    except ScrapeError:
        raise
    except Exception as exc:
        raise ScrapeError('BROWSER_ERROR', str(exc)) from exc


def download_images(client, product, folder):
    image_dir = folder / 'images'
    image_dir.mkdir(exist_ok=True)
    files, errors = [], []
    first_file_by_hash = {}
    for i, asset in enumerate(product.get('image_assets') or [], 1):
        # CDN URLs in url_list are mirrors: save one file per image, retain every URL.
        url = asset['urls'][0]
        try:
            r = client.get(url, follow_redirects=True)
            if r.status_code in (401, 403, 429, 451) or 'text/html' in r.headers.get('content-type', ''):
                check_access(r.text, r.status_code)
            r.raise_for_status()
            mime = r.headers.get('content-type', '').split(';')[0]
            ext = {'image/webp': '.webp', 'image/jpeg': '.jpg', 'image/png': '.png',
                   'image/avif': '.avif', 'image/gif': '.gif'}.get(mime)
            if not ext or not r.content:
                raise ValueError(f'Not a supported image: {mime}')
            name = f'{i:03d}{ext}'
            (image_dir / name).write_bytes(r.content)
            digest = hashlib.sha256(r.content).hexdigest()
            files.append({'file': f'images/{name}', 'url': url, 'roles': asset['roles'],
                          'bytes': len(r.content), 'sha256': digest,
                          'duplicate_of': first_file_by_hash.get(digest)})
            first_file_by_hash.setdefault(digest, f'images/{name}')
        except (httpx.HTTPError, ValueError) as exc:
            errors.append({'url': url, 'error': str(exc)})
        time.sleep(0.25)
    product['downloaded_images'] = files or None
    product['image_download_errors'] = errors or None


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def scrape(url, output, use_browser=True, headed=False, download_images_enabled=True):
    validate_url(url)
    key = product_id(url) or 'unresolved-' + hashlib.sha256(url.encode()).hexdigest()[:12]
    folder = Path(output) / key
    folder.mkdir(parents=True, exist_ok=True)
    attempts = []
    requests = []
    stage = 'initial_response'

    def record_request(request):
        request.extensions['diagnostic_index'] = len(requests)
        requests.append({'stage': stage, 'method': request.method, 'url': str(request.url), 'status': None})

    def record_response(response):
        requests[response.request.extensions['diagnostic_index']].update(
            status=response.status_code, location=response.headers.get('location'))

    def diagnostics(status):
        return {'status': status, 'attempts': attempts, 'requests': requests,
                'httpx_request_count': len(requests),
                'httpx_response_count': sum(r['status'] is not None for r in requests),
                'page_request_count': sum(r['stage'] != 'images' for r in requests),
                'image_request_count': sum(r['stage'] == 'images' for r in requests),
                'last_stage': stage}

    raw = None
    resolved = url
    try:
        with httpx.Client(timeout=30, follow_redirects=False,
                          event_hooks={'request': [record_request], 'response': [record_response]}) as client:
            r = request_page(client, url, attempts)
            resolved = str(r.url)
            html = r.text
            (folder / 'http.html').write_text(html, encoding='utf-8')
            check_access(html, r.status_code)
            pid = product_id(resolved) or product_id(url)

            def parse_current_response():
                nonlocal raw
                doc = Document()
                doc.feed(html)
                if doc.scripts.get('__MODERN_ROUTER_DATA__'):
                    try:
                        raw = json.loads(doc.scripts['__MODERN_ROUTER_DATA__'])
                    except json.JSONDecodeError:
                        pass
                try:
                    return embedded_data(html, pid)
                except ScrapeError as exc:
                    if exc.code == 'NO_EMBEDDED_DATA':
                        return None
                    raise

            # Parse the response already received, before considering another route.
            result = parse_current_response()
            complete = result is not None and all((result[1].get('title'),
                (result[1].get('price') or {}).get('real_price'),
                description(result[1].get('desc_blocks')), image_assets(result[1])))
            if not complete and pid and '/pdp/' not in urlsplit(resolved).path:
                region = parse_qs(urlsplit(resolved).query).get('region', ['VN'])[0].lower()
                if region != 'vn':
                    raise ScrapeError('UNSUPPORTED_REGION', 'This POC targets Vietnam only.')
                time.sleep(1)
                stage = 'pdp_fallback'
                r = request_page(client, f'https://shop.tiktok.com/vn/pdp/{pid}', attempts)
                resolved, html = str(r.url), r.text
                (folder / 'pdp.html').write_text(html, encoding='utf-8')
                check_access(html, r.status_code)
                result = parse_current_response()
            method = 'httpx'
            if result is None and use_browser:
                stage = 'playwright'
                html, resolved = browser_page(resolved, folder, attempts, headed)
                if not product_id(resolved) and not pid:
                    raise ScrapeError('SHORT_LINK_UNRESOLVED', 'URL did not resolve to a product; it may be expired or link to a video/shop.')
                result = parse_current_response()
                method = 'playwright'
            if result is None:
                raise ScrapeError('NO_EMBEDDED_DATA', 'No __MODERN_ROUTER_DATA__ in HTML.')
            raw, p, shop, canonical = result
            destination = Path(output) / str(p['product_id'])
            if destination != folder:
                destination.mkdir(parents=True, exist_ok=True)
                for f in folder.iterdir():
                    f.replace(destination / f.name)
                folder.rmdir()
                folder = destination
            product = normalize(p, shop, url, resolved, canonical)
            product['method'] = method
            if download_images_enabled:
                stage = 'images'
                download_images(client, product, folder)
            else:
                product['downloaded_images'] = None
                product['image_download_errors'] = None
            missing = [k for k in ('name', 'price_current', 'description', 'images') if not product.get(k)]
            product['status'] = 'success' if not missing and (not download_images_enabled or
                (product['downloaded_images'] and not product['image_download_errors'])) else 'partial'
            product['missing_required_fields'] = missing
            write_json(folder / 'product.json', product)
            write_json(folder / 'raw.json', raw)
            write_json(folder / 'diagnostics.json', diagnostics(product['status']))
            # A previous failed run must not leave a misleading current error.
            (folder / 'error.json').unlink(missing_ok=True)
            print(json.dumps({'status': product['status'], 'output': str(folder),
                              'name': product['name'], 'price': product['price_current'],
                              'images_downloaded': len(product['downloaded_images'] or [])}, ensure_ascii=False))
            return 0 if product['status'] == 'success' else 2
    except (ScrapeError, httpx.HTTPError) as exc:
        code = getattr(exc, 'code', 'NETWORK_ERROR')
        error = {'status': 'failed', 'code': code, 'message': str(exc), 'input_url': url,
                 'resolved_url': resolved, 'attempts': attempts,
                 'stage': stage, 'httpx_request_count': len(requests),
                 'captured_at': datetime.now(timezone.utc).isoformat()}
        write_json(folder / 'error.json', error)
        write_json(folder / 'diagnostics.json', diagnostics('failed'))
        write_json(folder / 'raw.json', raw)
        # Do not leave a success product from an older run next to a fresh failure.
        (folder / 'product.json').unlink(missing_ok=True)
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('url')
    parser.add_argument('--output', default='output')
    parser.add_argument('--no-browser', action='store_true', help='Disable optional Playwright fallback')
    parser.add_argument('--headed', action='store_true', help='Show fallback Chrome (never solves CAPTCHA)')
    parser.add_argument('--no-download-images', action='store_true', help='Keep image URLs without downloading image files')
    args = parser.parse_args()
    try:
        return scrape(args.url, args.output, not args.no_browser, args.headed, not args.no_download_images)
    except ScrapeError as exc:
        print(f'{exc.code}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
