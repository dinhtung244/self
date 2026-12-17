#!/usr/bin/env python3
"""Facebook Ads V5: cumulative cache, bounded automatic invalid-cursor recovery. Python 3.8+."""
import argparse
import getpass
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

URL = 'https://api.sandbase.ai/v1/api/facebook/ads-search'


def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def load_keywords(path):
    rows = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(rows, list) or not rows:
        raise ValueError('Expected a nonempty JSON array of keyword records')
    result = {}
    for row in rows:
        keyword = ' '.join(row['keyword'].split())
        if not keyword:
            raise ValueError('Empty keyword')
        result.setdefault(keyword.casefold(), {'keyword': keyword, 'groups': [], 'product_ids': []})
        entry = result[keyword.casefold()]
        for group in row.get('groups', []) + ([row['group']] if row.get('group') else []):
            if group not in entry['groups']:
                entry['groups'].append(group)
        entry['product_ids'] = sorted(set(entry['product_ids']) | set(map(str, row.get('product_ids', []))))
    return list(result.values())


def parse(raw):
    if not isinstance(raw, dict):
        raise ValueError('Unexpected response type')
    if raw.get('status') != 'completed':
        raise ValueError('SandBase request not completed: ' + str(raw.get('status', raw.get('error'))))
    payload = raw['outputs'][0]['data']
    if not isinstance(payload, dict):
        raise ValueError('Unexpected payload type')
    if payload.get('error') or raw.get('error'):
        raise ValueError('SandBase reported an error')
    data = payload.get('data')
    # Observed successful no-result response from SandBase.
    if payload.get('found') is False and 'data' in payload and data is None:
        return [], None
    if not isinstance(data, dict) or not isinstance(data.get('ads'), list):
        raise ValueError('Unexpected ads response; cannot treat as empty results')
    for ad in data['ads']:
        if not isinstance(ad, dict) or not ad.get('id'):
            raise ValueError('Ad record missing ID')
    cursor = data.get('nextCursor')
    if cursor is not None and not isinstance(cursor, str):
        raise ValueError('Unexpected nextCursor type')
    return data['ads'], cursor


def recover_empty(path, body):
    # V2 logged valid empty responses as errors. Reuse only exact matching
    # requests with the verified completed/found=false/data=null envelope.
    try:
        failure = json.loads(path.read_text(encoding='utf-8'))
        if failure.get('request') != body or 'http_status' in failure:
            return None
        raw = failure.get('response')
        if not isinstance(raw, dict) or raw.get('model') != 'facebook/ads-search':
            return None
        payload = raw['outputs'][0]['data']
        if payload.get('found') is False and 'data' in payload and payload['data'] is None:
            if parse(raw) == ([], None):
                return raw
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        pass
    return None


def call(key, body):
    req = Request(URL, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                  headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'}, method='POST')
    with urlopen(req, timeout=90) as response:
        return json.load(response)


def request_body(args, keyword, cursor=None):
    body = {'query': keyword, 'country': args.country, 'adType': 'all', 'searchType': args.search_type}
    if cursor:
        body['cursor'] = cursor
    return body


def digest_of(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_json(path, default):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else default


def list_errors(out):
    from collections import Counter
    entries = []
    for path in sorted((out / 'errors').glob('*.json')):
        try:
            item = read_json(path, {})
            req = item.get('request', {})
            if item.get('http_status') == 400:
                entries.append({'keyword': req.get('query'), 'has_cursor': bool(req.get('cursor')),
                                'http_body': item.get('http_body', '(body unavailable)')})
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    print(json.dumps({'http_400_files': len(entries),
                      'keywords': sorted({str(e['keyword']) for e in entries}),
                      'examples': entries[:10]}, ensure_ascii=False, indent=2))
    return entries


def add_ads(ads_by_id, records, seed, page):
    ids = set()
    source = {'keyword': seed['keyword'], 'groups': seed['groups'], 'page': page}
    for ad in records:
        ad_id = str(ad['id'])
        ids.add(ad_id)
        previous = ads_by_id.get(ad_id, {})
        sources = list(previous.get('matched_queries', []))
        if source not in sources:
            sources.append(source)
        ads_by_id[ad_id] = dict(previous, **dict(ad, id=ad_id, matched_queries=sources))
    return ids


def restore_chain(args, seed, directory, ads_by_id):
    cursor, seen, ids, pages = None, set(), set(), 0
    status = 'not_scanned'
    while True:
        path = directory / (digest_of(request_body(args, seed['keyword'], cursor)) + '.json')
        if not path.exists():
            if pages:
                status = 'page_limit'
            break
        try:
            records, nxt = parse(read_json(path, None))
        except (OSError, ValueError, TypeError, KeyError, IndexError):
            status = 'cache_error'
            break
        pages += 1
        ids.update(add_ads(ads_by_id, records, seed, pages))
        cursor = nxt
        if not nxt:
            status = 'complete'
            break
        if nxt in seen:
            status = 'repeated_cursor'
            break
        seen.add(nxt)
    return dict(seed, pages_scanned=pages, status=status, error=None,
                next_cursor=cursor, ad_ids=sorted(ids), ad_count=len(ids))


def scan(args, seeds, key, request_fn=call):
    from uuid import uuid4
    out = args.output
    raw_dir = out / 'raw'
    raw_dir.mkdir(parents=True, exist_ok=True)
    error_dir = out / 'errors'
    error_dir.mkdir(exist_ok=True)
    session_root = out / 'raw_v4_sessions'
    session_root.mkdir(exist_ok=True)
    ads_by_id = {str(a['id']): a for a in read_json(out / 'all_ads.json', [])}
    results = {r['keyword']: r for r in read_json(out / 'keyword_results.json', [])}
    session_dirs = sorted(p for p in session_root.iterdir() if p.is_dir())
    allowed = [s for s in seeds if not (s['groups'] and set(s['groups']) <= set(args.exclude_group))]
    if args.only_keyword:
        selected = {k.casefold() for k in args.only_keyword}
        allowed = [s for s in allowed if s['keyword'].casefold() in selected]
    # Recover all old chains, including excluded queries. Cache never deleted.
    chains = {}
    for seed in seeds:
        keyword = seed['keyword']
        ids = set(map(str, results.get(keyword, {}).get('ad_ids', [])))
        choices = []
        for directory in [raw_dir] + session_dirs:
            first = directory / (digest_of(request_body(args, keyword)) + '.json')
            if not first.exists():
                continue
            restored = restore_chain(args, seed, directory, ads_by_id)
            ids.update(restored['ad_ids'])
            # Prefer a terminal chain over any partial chain; otherwise longest.
            choices.append((directory, restored, first.stat().st_mtime_ns))
        chains[keyword] = choices
        old = results.get(keyword, {})
        best = max([c[1] for c in choices] + [dict(seed, pages_scanned=0, status='not_scanned', next_cursor=None, error=None)],
                   key=lambda r: (r['status'] == 'complete', r['pages_scanned']))
        results[keyword] = dict(old, **best)
        results[keyword].update(ad_ids=sorted(ids), ad_count=len(ids))
    # Reconstruct links from all preserved ads.
    links = {}
    for aid, ad in ads_by_id.items():
        for source in ad.get('matched_queries', []):
            links.setdefault(source.get('keyword'), set()).add(aid)
    for keyword, r in results.items():
        ids = (set(r.get('ad_ids', [])) | links.get(keyword, set())) & ads_by_id.keys()
        r.update(ad_ids=sorted(ids), ad_count=len(ids))
    requests = cached = restarts = skipped = consecutive_errors = 0
    stop_reason = None
    attempted = []
    for i, seed in enumerate(allowed, 1):
        keyword = seed['keyword']
        choices = chains[keyword]
        ids = set(results[keyword]['ad_ids'])
        done = [c for c in choices if c[1]['status'] == 'complete' or c[1]['pages_scanned'] >= args.pages]
        if done:
            directory, result, _ = max(done, key=lambda c: (c[1]['status'] == 'complete', c[1]['pages_scanned']))
            result = dict(result, cache_session=directory.name if directory != raw_dir else 'v3')
            result.update(ad_ids=sorted(ids), ad_count=len(ids))
            results[keyword] = result
            attempted.append(result)
            skipped += 1
            cached += result['pages_scanned']
            print(f'[{i}/{len(allowed)}] {keyword} | {result["pages_scanned"]} pages | already complete/target | cache', flush=True)
            continue
        if choices:
            directory, previous, _ = max(choices, key=lambda c: (c[2], c[1]['pages_scanned']))
        else:
            directory = raw_dir
        recovered = 0
        # Restart only on a confirmed invalid_cursor response; at most once by default.
        while True:
            cursor, seen_cursors = None, set()
            result = dict(seed, pages_scanned=0, status='complete', error=None, next_cursor=None,
                          cache_session=directory.name if directory != raw_dir else 'v3')
            restart = False
            for page in range(1, args.pages + 1):
                body = request_body(args, keyword, cursor)
                digest = digest_of(body)
                cache_path = directory / (digest + '.json')
                raw = None
                try:
                    if cache_path.exists():
                        raw = read_json(cache_path, None)
                        records, next_cursor = parse(raw)
                        cached += 1
                        origin = 'cache'
                    elif directory == raw_dir and (old_empty := recover_empty(error_dir / (digest + '.json'), body)) is not None:
                        raw = old_empty
                        records, next_cursor = parse(raw)
                        save(cache_path, raw)
                        cached += 1
                        origin = 'recovered cache'
                    else:
                        if requests >= args.max_requests:
                            stop_reason = 'request_budget_reached'
                            result['status'] = 'budget_reached'
                            break
                        requests += 1
                        raw = request_fn(key, body)
                        records, next_cursor = parse(raw)
                        save(cache_path, raw)
                        origin = 'API'
                        consecutive_errors = 0
                        if args.delay:
                            time.sleep(args.delay)
                    result['pages_scanned'] += 1
                    ids.update(add_ads(ads_by_id, records, seed, page))
                    print(f'[{i}/{len(allowed)}] {keyword} | page {page} | {len(records)} ads | {origin}', flush=True)
                    result['next_cursor'] = next_cursor
                    if not next_cursor:
                        break
                    if next_cursor in seen_cursors:
                        result['status'] = 'repeated_cursor'
                        break
                    seen_cursors.add(next_cursor)
                    cursor = next_cursor
                    if page == args.pages:
                        result['status'] = 'page_limit'
                except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError) as exc:
                    result.update(status='error', error=str(exc))
                    failure = {'request': body, 'error': str(exc), 'response': raw, 'session': result['cache_session']}
                    consecutive_errors += 1
                    if isinstance(exc, HTTPError):
                        failure['http_status'] = exc.code
                        try:
                            failure['http_body'] = exc.read().decode('utf-8', errors='replace')
                        except OSError:
                            pass
                    save(error_dir / (digest + '.json'), failure)
                    print(f'ERROR {keyword} | page {page}: {exc}', file=sys.stderr, flush=True)
                    if failure.get('http_body'):
                        print(failure['http_body'][:2000], file=sys.stderr, flush=True)
                    invalid = (isinstance(exc, HTTPError) and exc.code == 400 and bool(cursor)
                               and 'invalid_cursor' in failure.get('http_body', '').lower())
                    if invalid and recovered < args.max_cursor_restarts and requests < args.max_requests and consecutive_errors < args.max_consecutive_errors:
                        restart = True
                    elif invalid and requests >= args.max_requests:
                        stop_reason = 'request_budget_reached'
                    elif invalid and consecutive_errors < args.max_consecutive_errors:
                        print(f'{keyword}: restart limit reached; preserving data and moving on', flush=True)
                    elif isinstance(exc, HTTPError) and exc.code in (400, 401, 402, 403, 404, 429):
                        stop_reason = 'http_' + str(exc.code)
                    elif isinstance(raw, dict) and str(raw.get('error', '')).lower() in {'insufficient_credits', 'insufficient_balance', 'quota_exceeded', 'rate_limit_exceeded', 'unauthorized', 'invalid_api_key', 'endpoint_not_found'}:
                        stop_reason = 'api_reported_error'
                    elif consecutive_errors >= args.max_consecutive_errors:
                        stop_reason = 'consecutive_errors_limit'
                    break
                except KeyboardInterrupt:
                    result['status'] = 'interrupted'
                    stop_reason = 'interrupted'
                    break
            if restart:
                recovered += 1
                restarts += 1
                directory = session_root / ('auto_' + uuid4().hex)
                directory.mkdir()
                print(f'{keyword}: invalid cursor; restarting from page 1 ({recovered}/{args.max_cursor_restarts})', flush=True)
                continue
            break
        result.update(ad_ids=sorted(ids), ad_count=len(ids))
        results[keyword] = result
        attempted.append(result)
        if stop_reason:
            break
    ads = list(ads_by_id.values())
    keyword_results = list(results.values())
    summary = {'keywords_input': len(allowed), 'keywords_attempted': len(attempted),
               'keywords_already_complete_or_target': skipped,
               'keywords_with_successful_page': sum(r['pages_scanned'] > 0 for r in attempted),
               'keywords_with_ads': sum(r['ad_count'] > 0 for r in attempted),
               'keywords_without_ads_on_scanned_pages': sum(r['pages_scanned'] > 0 and not r['ad_count'] for r in attempted),
               'keywords_with_errors': sum(r['status'] == 'error' for r in attempted),
               'failed_keywords': [r['keyword'] for r in attempted if r['status'] == 'error'],
               'cursor_restarts_this_run': restarts,
               'unique_ads': len(ads), 'unique_pages': len({str(a['pageId']) for a in ads if a.get('pageId')}),
               'active_ads': sum(a.get('active') is True for a in ads), 'api_requests_attempted_this_run': requests,
               'cached_pages_reused': cached, 'max_requests_this_run': args.max_requests,
               'pages_per_keyword': args.pages, 'country': args.country, 'search_type': args.search_type,
               'stop_reason': stop_reason, 'matching_verified': False,
               'aggregates_are_cumulative': True, 'historical_keywords_retained': len(keyword_results)}
    save(out / 'all_ads.json', ads)
    save(out / 'keyword_results.json', keyword_results)
    save(out / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--keywords-file', type=Path, default=Path('product_keywords.json'))
    p.add_argument('--output', type=Path, default=Path('facebook_scan_results'))
    p.add_argument('--pages', type=int, default=1)
    p.add_argument('--max-requests', type=int, default=None, help='Maximum NEW API attempts in this run')
    p.add_argument('--country', default='VN')
    p.add_argument('--search-type', default='keyword_exact_phrase', choices=['keyword_exact_phrase', 'keyword_unordered'])
    p.add_argument('--max-consecutive-errors', type=int, default=3, help='Stop after this many consecutive failed pages')
    p.add_argument('--delay', type=float, default=0.3)
    p.add_argument('--dry-run', action='store_true', help='Read keywords and print plan without calling API')
    p.add_argument('--yes', action='store_true')
    p.add_argument('--inspect-errors', action='store_true', help='Read saved HTTP 400 bodies offline; no API key required')
    p.add_argument('--exclude-group', action='append', default=[], help='Skip new calls for keywords belonging only to excluded groups')
    p.add_argument('--only-keyword', action='append', default=[], help='Restrict new scanning to named keywords')
    p.add_argument('--max-cursor-restarts', type=int, default=1, help='Maximum automatic fresh sessions per keyword per run')
    args = p.parse_args()
    if args.inspect_errors:
        list_errors(args.output)
        return 0
    try:
        seeds = load_keywords(args.keywords_file)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        p.error(str(e))
    allowed = [s for s in seeds if not (s['groups'] and set(s['groups']) <= set(args.exclude_group))]
    if args.only_keyword:
        selected = {k.casefold() for k in args.only_keyword}
        allowed = [s for s in allowed if s['keyword'].casefold() in selected]
    if not allowed:
        p.error('No keywords selected')
    if args.max_requests is None:
        args.max_requests = len(allowed) * args.pages
    if args.pages < 1 or args.max_requests < 1 or args.delay < 0 or args.max_consecutive_errors < 1 or args.max_cursor_restarts < 0:
        p.error('pages/max-requests must be positive; delay must be nonnegative')
    print(f'{len(allowed)} selected keywords / {len(seeds)} total | {args.pages} page(s)/keyword | max {min(args.max_requests, len(allowed)*args.pages)} new requests')
    if args.dry_run:
        return 0
    if not args.yes and input('Proceed with Facebook requests? [y/N]: ').strip().lower() != 'y':
        return 0
    key = os.environ.get('SANDBASE_API_KEY') or getpass.getpass('SandBase API key: ')
    if not key.strip():
        p.error('API key required')
    summary = scan(args, seeds, key.strip())
    return 1 if summary['stop_reason'] or summary['keywords_with_errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
