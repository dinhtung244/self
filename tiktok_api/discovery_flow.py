"""Local sitemap keyword discovery followed by existing PDP scraper and cautious filtering."""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

import scraper

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'validation/2026-12-10-sitemap'))
from product_filter import matches, normalize, field_text, forbidden_positive, classify, brand_evidence


def discover(keywords):
    plan = json.loads((ROOT / 'validation/2026-12-10-sitemap/sampling-plan.json').read_text())
    found = {}
    for source in plan['selected']:
        tree = ET.parse(source['file'])
        for loc in tree.iter('{http://www.sitemaps.org/schemas/sitemap/0.9}loc'):
            url = loc.text
            parts = urlsplit(url)
            hit = re.fullmatch(r'/vn/pdp/([^/]+)/([0-9]+)/?', parts.path)
            if parts.hostname != 'shop.tiktok.com' or not hit:
                continue
            slug = unquote(hit[1])
            terms = [term for term in keywords if matches(slug, term)]
            if not terms:
                continue
            pid = hit[2]
            row = found.setdefault(pid, {'product_id': pid, 'source_url': url,
                'slug': slug, 'matched_search_keywords': [], 'sitemaps': []})
            row['matched_search_keywords'] = list(dict.fromkeys(row['matched_search_keywords'] + terms))
            row['sitemaps'] = list(dict.fromkeys(row['sitemaps'] + [source['url']]))
    return list(found.values())




def prefilter(candidate, config):
    """Slug hints only; never report these as verified PDP facts."""
    slug = candidate['slug']
    reasons = []
    for banned in config['exclude_brands']:
        if matches(slug, banned):
            reasons.append(f'Slug chứa dấu hiệu thương hiệu loại trừ: {banned}.')
    if config.get('product_type') == 'kem đánh răng' and normalize(slug).split()[:1] in (['ke'], ['nap']):
        reasons.append('Slug bắt đầu bằng tên phụ kiện kệ/nắp, sai loại sản phẩm dự kiến.')
    return reasons








def cached_product(pid, output=None):
    paths = [output / 'pdp' / pid / 'product.json'] if output else []
    paths += [ROOT / 'output' / pid / 'product.json']
    paths += sorted((ROOT / 'validation/2026-12-10-discovery-flow').glob(f'*/pdp/{pid}/product.json'))
    paths += sorted((ROOT / 'validation').glob(f'2026-12-09-round*/**/{pid}/product.json'))
    for path in paths:
        if path.is_file():
            data = json.loads(path.read_text())
            if str(data.get('product_id')) == pid and data.get('status') in ('success', 'partial'):
                return data, path
    return None, None


def cached_error(pid, output):
    paths = [output / 'pdp' / pid / 'error.json']
    paths += sorted((ROOT / 'validation/2026-12-10-discovery-flow').glob(f'*/pdp/{pid}/error.json'))
    for path in paths:
        if path.exists():
            error = json.loads(path.read_text())
            if error.get('code') in ('CAPTCHA_BLOCKED', 'ACCESS_DENIED', 'PRODUCT_UNAVAILABLE'):
                return error
    return None


def run(config, output, live):
    output.mkdir(parents=True, exist_ok=True)
    all_candidates = discover(config['search_keywords'])
    candidates = []
    for candidate in all_candidates:
        hints = prefilter(candidate, config)
        candidates.append({**candidate, 'prefilter_reasons': hints})
        if len(candidates) >= config['max_products']:
            break
    rows = []
    stop = False
    for i, candidate in enumerate(candidates):
        pid = candidate['product_id']
        product, path = cached_product(pid, output)
        origin = 'saved_pdp' if product else None
        error = None
        if candidate['prefilter_reasons']:
            classification, reasons = 'REJECTED', candidate['prefilter_reasons']
            stage = 'slug_prefilter'
            origin = None
            product = None
            path = None
        else:
            stage = 'pdp_verified' if product else 'pdp_unavailable'
        if product is None and not candidate['prefilter_reasons']:
            error = cached_error(pid, output)
        if error:
            if error.get('code') in ('CAPTCHA_BLOCKED', 'ACCESS_DENIED'):
                stop = True
        if product is None and not candidate['prefilter_reasons'] and error is None and live and not stop:
            if i:
                time.sleep(config.get('request_interval_seconds', 8))
            status = scraper.scrape(candidate['source_url'], output / 'pdp', use_browser=False,
                                    download_images_enabled=False)
            path = output / 'pdp' / pid / 'product.json'
            if status in (0, 2) and path.exists():
                product = json.loads(path.read_text())
                origin = 'new_pdp'
            else:
                path = None
                err_path = output / 'pdp' / pid / 'error.json'
                error = json.loads(err_path.read_text()) if err_path.exists() else {'code': 'SCRAPE_FAILED'}
                if error.get('code') in ('CAPTCHA_BLOCKED', 'ACCESS_DENIED'):
                    stop = True
        if not candidate['prefilter_reasons']:
            classification, reasons = classify(product, config)
        if product is None and not candidate['prefilter_reasons']:
            reasons = [f'PDP chưa có dữ liệu: {error.get("code") if error else "NOT_ATTEMPTED_AFTER_ACCESS_LIMIT" if stop else "OFFLINE_ONLY"}.']
        rows.append({**candidate, 'classification': classification, 'reasons': reasons,
                     'decision_stage': stage,
                     'brand_evidence': brand_evidence(product, config),
                     'pdp_origin': origin, 'pdp_file': str(path) if path else None,
                     'product': product, 'error': error})
    for name, data in [('discovered_products.json', candidates),
                       ('matched_products.json', [r for r in rows if r['classification']=='MATCH']),
                       ('rejected_products.json', [r for r in rows if r['classification']=='REJECTED']),
                       ('unknown_products.json', [r for r in rows if r['classification']=='UNKNOWN'])]:
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
    diagnostic = {'sitemap_files_read_local': 20, 'candidates_selected': len(candidates),
                  'filter_mode': config.get('filter_mode', 'strict_ingredient'),
                  'prefilter_rejected': sum(r['decision_stage']=='slug_prefilter' for r in rows),
                  'counts': {s:sum(r['classification']==s for r in rows) for s in ('MATCH','REJECTED','UNKNOWN')},
                  'new_pdp': sum(r['pdp_origin']=='new_pdp' for r in rows),
                  'saved_pdp': sum(r['pdp_origin']=='saved_pdp' for r in rows),
                  'access_limit_stopped': stop, 'live_enabled': live,
                  'cases': [{'product_id': r['product_id'], 'classification':r['classification'],
                             'decision_stage':r['decision_stage'],
                             'pdp_origin':r['pdp_origin'], 'error_code':(r['error'] or {}).get('code'),
                             'reason':r['reasons']} for r in rows]}
    (output / 'diagnostics.json').write_text(json.dumps(diagnostic, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(diagnostic, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config')
    parser.add_argument('--output', default='output/discovery')
    parser.add_argument('--offline', action='store_true', help='Use saved PDP only; do not request new PDP')
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    config.setdefault('max_products', 10)
    config.setdefault('filter_mode', 'strict_ingredient')
    if config['filter_mode'] not in ('keyword_screening', 'strict_ingredient'):
        parser.error('filter_mode must be keyword_screening or strict_ingredient')
    if not 1 <= config['max_products'] <= 10:
        parser.error('max_products must be 1..10 in this POC')
    for key in ('search_keywords','include_keywords','exclude_keywords','exclude_brands'):
        if not isinstance(config.get(key), list):
            parser.error(f'{key} must be a list')
    run(config, Path(args.output), not args.offline)
