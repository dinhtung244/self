#!/usr/bin/env python3
"""Parallel driver for the existing Facebook Ads V5 crawler. No external packages."""
import argparse
import concurrent.futures as cf
import getpass
import hashlib
import json
import os
from pathlib import Path
import signal
import threading
import time
from urllib.error import HTTPError, URLError
from uuid import uuid4

import scan_facebook_ads_v5 as v5


def run(args, seeds, key, request_fn=v5.call):
    out = args.output
    out.mkdir(parents=True, exist_ok=True)
    # A dedicated output directory avoids mixing V5 sequential and parallel caches.
    manifest_path = out / 'parallel_manifest.json'
    manifest = {'workers': args.workers, 'country': args.country, 'search_type': args.search_type,
                'plan_sha256': hashlib.sha256(json.dumps(seeds, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
    if manifest_path.exists():
        if v5.read_json(manifest_path, {}) != manifest:
            raise ValueError('Plan/worker count/search type changed. Use a new output directory.')
    else:
        if any(out.iterdir()):
            raise ValueError('Use an empty output directory for the first parallel run.')
        v5.save(manifest_path, manifest)
    shards = [seeds[i::args.workers] for i in range(args.workers)]
    # Fixed shard budgets sum exactly to the requested global limit. Any unused
    # share can be used in a subsequent resume; no worker can overspend its share.
    budgets = [args.max_requests * len(s) // len(seeds) for s in shards]
    for i in range(args.max_requests - sum(budgets)):
        budgets[i] += 1
    stop = threading.Event()
    lock = threading.Lock()
    reason = [None]
    run_id = uuid4().hex
    attempts = [0] * len(shards)
    journal = out / 'request_attempts.jsonl'
    start = time.monotonic()

    def halt(why):
        with lock:
            if reason[0] is None:
                reason[0] = why
            stop.set()

    def worker(i, subset):
        if not subset:
            return None
        worker_out = out / 'workers' / f'{i:02d}'
        if not budgets[i]:
            return None
        a = argparse.Namespace(**vars(args))
        a.output = worker_out
        a.max_requests = budgets[i]
        a.exclude_group = []
        a.only_keyword = []

        def guarded_call(k, body):
            with lock:
                if stop.is_set():
                    raise URLError('Global stop: ' + str(reason[0]))
                if attempts[i] >= budgets[i]:
                    raise URLError('Worker request budget reached')
                # Reserve and record BEFORE making an API call, including failures.
                with journal.open('a', encoding='utf-8') as f:
                    f.write(json.dumps({'run_id': run_id, 'worker': i, 'keyword': body['query'],
                                        'has_cursor': bool(body.get('cursor')), 'time': time.time()}, ensure_ascii=False) + '\n')
                    f.flush()
                    os.fsync(f.fileno())
                attempts[i] += 1
            try:
                raw = request_fn(k, body)
            except HTTPError as exc:
                if exc.code in (401, 402, 403, 404, 429):
                    halt('http_' + str(exc.code))
                raise
            if isinstance(raw, dict) and str(raw.get('error', '')).lower() in {
                'insufficient_credits', 'insufficient_balance', 'quota_exceeded', 'rate_limit_exceeded',
                'unauthorized', 'invalid_api_key', 'endpoint_not_found'}:
                halt('api_reported_error')
            return raw

        summary = v5.scan(a, subset, key, request_fn=guarded_call)
        if summary.get('stop_reason') in {'http_400', 'http_401', 'http_402', 'http_403', 'http_404', 'http_429', 'api_reported_error'}:
            halt(summary['stop_reason'])
        return summary

    old_handler = None
    if threading.current_thread() is threading.main_thread():
        old_handler = signal.getsignal(signal.SIGINT)
        def interrupt(sig, frame):
            # Do not acquire a lock from a signal handler. In-flight calls may finish.
            reason[0] = reason[0] or 'interrupted'
            stop.set()
            print('\nStopping new requests; saving completed work...', flush=True)
        signal.signal(signal.SIGINT, interrupt)
    summaries = []
    failures = []
    try:
        with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(worker, i, subset) for i, subset in enumerate(shards)]
            for f in cf.as_completed(futures):
                try:
                    s = f.result()
                    if s:
                        summaries.append(s)
                except Exception as exc:
                    halt('worker_exception')
                    failures.append(str(exc))
    finally:
        if old_handler is not None:
            signal.signal(signal.SIGINT, old_handler)

    ads = {}
    rows = {}
    for i in range(len(shards)):
        directory = out / 'workers' / f'{i:02d}'
        for ad in v5.read_json(directory / 'all_ads.json', []):
            aid = str(ad['id'])
            prev = ads.get(aid, {})
            sources = list(prev.get('matched_queries', []))
            for s in ad.get('matched_queries', []):
                if s not in sources:
                    sources.append(s)
            ads[aid] = dict(prev, **dict(ad, id=aid, matched_queries=sources))
        for r in v5.read_json(directory / 'keyword_results.json', []):
            rows[r['keyword']] = r
    results = [rows.get(s['keyword'], dict(s, status='not_scanned', pages_scanned=0, ad_ids=[], ad_count=0)) for s in seeds]
    # Count completed/target rows from persisted result state, not just this run.
    done = sum(r.get('status') == 'complete' or (r.get('status') == 'page_limit' and r.get('pages_scanned', 0) >= args.pages) for r in results)
    errors = [r['keyword'] for r in results if r.get('status') == 'error']
    total = sum(attempts)
    budget_total = 0
    if journal.exists():
        with journal.open(encoding='utf-8') as f:
            budget_total = sum(1 for line in f if line.strip())
    summary = {'keywords_input': len(seeds), 'keywords_at_target_or_complete': done,
               'keywords_remaining': len(seeds)-done, 'keywords_with_ads': sum(r.get('ad_count', 0)>0 for r in results),
               'keywords_without_ads_on_scanned_pages': sum(r.get('pages_scanned',0)>0 and not r.get('ad_count',0) for r in results),
               'keywords_with_errors': len(errors), 'failed_keywords': errors,
               'unique_ads': len(ads), 'unique_pages': len({str(a['pageId']) for a in ads.values() if a.get('pageId')}),
               'active_ads': sum(a.get('active') is True for a in ads.values()),
               'api_requests_attempted_this_run': total, 'api_requests_attempted_parallel_total': budget_total,
               'max_requests_this_run': args.max_requests, 'workers': args.workers, 'worker_budgets': budgets,
               'worker_attempts': attempts, 'pages_per_keyword': args.pages,
               'search_type': args.search_type, 'country': args.country,
               'cached_pages_reused': sum(s.get('cached_pages_reused',0) for s in summaries),
               'cursor_restarts_this_run': sum(s.get('cursor_restarts_this_run',0) for s in summaries),
               'estimated_cost_this_run_usd': f'{total*0.0011:.4f}', 'estimated_cost_parallel_total_usd': f'{budget_total*0.0011:.4f}',
               'cost_basis': 'Nominal $0.0011 per attempted request, not actual invoice',
               'stop_reason': reason[0] or ('worker_budget_or_error' if done<len(seeds) else None),
               'worker_exceptions': failures, 'elapsed_seconds': round(time.monotonic()-start,1), 'matching_verified': False}
    v5.save(out / 'all_ads.json', list(ads.values()))
    v5.save(out / 'keyword_results.json', results)
    v5.save(out / 'summary.json', summary)
    print('\nMERGED SUMMARY\n'+json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--keywords-file', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--workers', type=int, default=10)
    p.add_argument('--pages', type=int, default=20)
    p.add_argument('--max-requests', type=int, required=True)
    p.add_argument('--country', default='VN')
    p.add_argument('--search-type', choices=['keyword_exact_phrase','keyword_unordered'], default='keyword_exact_phrase')
    p.add_argument('--max-cursor-restarts', type=int, default=1)
    p.add_argument('--max-consecutive-errors', type=int, default=3)
    p.add_argument('--delay', type=float, default=.3)
    p.add_argument('--exclude-group', action='append', default=[])
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--yes', action='store_true')
    args = p.parse_args()
    seeds = [s for s in v5.load_keywords(args.keywords_file) if not (s['groups'] and set(s['groups']) <= set(args.exclude_group))]
    if not seeds or not 1<=args.workers<=len(seeds) or args.pages<1 or args.max_requests<args.workers or args.delay<0 or args.max_cursor_restarts<0 or args.max_consecutive_errors<1:
        p.error('Invalid plan, workers, pages, budget or retry settings')
    print(f'{len(seeds)} keywords | {args.workers} workers | {args.pages} pages/keyword | max {args.max_requests} NEW requests ($ {args.max_requests*.0011:.4f} nominal)')
    if args.dry_run:
        return 0
    if not args.yes and input('Proceed? [y/N]: ').strip().lower()!='y':
        return 0
    key = (os.environ.get('SANDBASE_API_KEY') or getpass.getpass('SandBase API key: ')).strip()
    if not key:
        p.error('API key required')
    s = run(args, seeds, key)
    return int(bool(s['stop_reason'] or s['keywords_with_errors']))

if __name__=='__main__':
    raise SystemExit(main())
