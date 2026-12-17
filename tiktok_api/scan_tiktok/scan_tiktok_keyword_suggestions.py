#!/usr/bin/env python3
"""Collect TikTok Shop keyword suggestions; no product search calls."""
import argparse
import getpass
import hashlib
import json
import os
import time
import unicodedata
import urllib.request
import urllib.error
from collections import Counter
from pathlib import Path

URL = 'https://api.sandbase.ai/v1/api/tiktok/shop-web/search-word-suggestion-v2'
GROUPS = {'nha_bep', 'nha_cua', 'tui_treo'}
KITCHEN = {'859400','859528','859016','858632','859144','858888','859272','858760','858504'}
HOME = {'852232','851976','851848','852104','852488','852360','852616'}

def norm(s):
    return ' '.join(unicodedata.normalize('NFC', s).casefold().split())

def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)

def load(path):
    return json.loads(path.read_text(encoding='utf-8'))

def seeds_from(path):
    seeds = {}
    for cid, entries in load(path).items():
        if not isinstance(entries, list): entries = [entries]
        for entry in entries:
            default = 'nha_bep' if cid in KITCHEN else 'nha_cua' if cid in HOME else 'tui'
            if isinstance(entry, str): entry = {'keyword':entry, 'group':default}
            group = entry.get('group', default)
            if group not in GROUPS: continue
            word = ' '.join(entry['keyword'].split())
            if not word: continue
            seed = seeds.setdefault(norm(word), {'keyword':word, 'sources':[]})
            source = {'group':group, 'category_id':cid}
            if source not in seed['sources']: seed['sources'].append(source)
    return list(seeds.values())

def body_for(seed):
    return {'search_word':seed['keyword'],'region':'VN','lang':'vi-VN'}

def cache_path(out, body):
    return out/'raw'/(hashlib.sha256(json.dumps(body,sort_keys=True,ensure_ascii=False).encode()).hexdigest()+'.json')

def parse(raw):
    if raw.get('status') != 'completed': raise ValueError('status not completed')
    d = raw['outputs'][0]['data']
    if d.get('code') != 0 or not isinstance(d.get('data'), list): raise ValueError('invalid suggestion payload')
    if not all(isinstance(w,str) for w in d['data']): raise ValueError('non-string suggestion')
    return d['data']

def request(body, key):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},method='POST')
    with urllib.request.urlopen(req,timeout=60) as r: return json.load(r)

def summarize(seeds, out, ledger, attempts, errors, reason):
    candidates = {}; completed = 0; raw_count = 0
    for seed in seeds:
        p = cache_path(out, body_for(seed))
        if not p.exists(): continue
        try: words = parse(load(p))
        except (ValueError,KeyError,IndexError,TypeError): continue
        completed += 1; raw_count += len(words)
        for rank, word in enumerate(words,1):
            k = norm(word)
            if not k: continue
            item = candidates.setdefault(k,{'keyword':word.strip(),'sources':[]})
            source = {'seed_keyword':seed['keyword'],'rank':rank,'seed_sources':seed['sources']}
            if source not in item['sources']: item['sources'].append(source)
    rows = list(candidates.values())
    rows.sort(key=lambda x: (-len({norm(s['seed_keyword']) for s in x['sources']}), norm(x['keyword'])))
    seed_norms = {norm(s['keyword']) for s in seeds}
    for row in rows: row['is_existing_seed'] = norm(row['keyword']) in seed_norms
    save(out/'suggestions.json',rows)
    summary = {'seeds':len(seeds),'seeds_completed':completed,'raw_suggestions':raw_count,'unique_suggestions':len(rows),'unique_non_seed_suggestions':sum(not r['is_existing_seed'] for r in rows),'api_requests_attempted_this_run':attempts,'api_requests_attempted_cumulative':len(ledger),'estimated_cost_this_run_usd':round(attempts*.001,6),'estimated_cost_cumulative_usd':round(len(ledger)*.001,6),'cost_basis':'assumed 0.001 USD per attempt; not actual billed credits','errors_this_run':errors,'stop_reason':reason}
    save(out/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
    return summary

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--keywords-file',type=Path,required=True)
    p.add_argument('--output',type=Path,default=Path('tiktok_keyword_suggestions'))
    p.add_argument('--max-requests',type=int,default=55,help='maximum NEW attempts this run')
    p.add_argument('--delay',type=float,default=.3)
    p.add_argument('--plan-only',action='store_true')
    p.add_argument('--yes',action='store_true')
    a = p.parse_args()
    if a.max_requests<0 or a.delay<0: p.error('limits must be non-negative')
    seeds = seeds_from(a.keywords_file)
    print(f'{len(seeds)} seeds | groups: {dict(Counter(s["sources"][0]["group"] for s in seeds))} | max new requests {a.max_requests} | estimated cap ${a.max_requests*.001:.3f}')
    if a.plan_only: return
    if not a.yes and input('Continue? [y/N] ').strip().lower()!='y': return
    out = a.output; (out/'raw').mkdir(parents=True,exist_ok=True)
    ledger_path = out/'request_ledger.json'
    ledger = load(ledger_path) if ledger_path.exists() else []
    key = None; attempts = 0; errors = []; reason = None
    try:
        for i,seed in enumerate(seeds,1):
            body = body_for(seed); path = cache_path(out,body)
            if path.exists():
                try:
                    words = parse(load(path)); print(f'[{i}/{len(seeds)}] {seed["keyword"]} | {len(words)} suggestions | cache',flush=True); continue
                except (ValueError,KeyError,IndexError,TypeError): pass
            if attempts >= a.max_requests: reason='request_limit'; break
            if key is None: key = os.getenv('SANDBASE_API_KEY') or getpass.getpass('SandBase API key: ')
            attempts += 1
            entry = {'request':body,'status':'attempted','time_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())}
            ledger.append(entry); save(ledger_path,ledger)
            try:
                raw = request(body,key); words = parse(raw); save(path,raw)
                entry.update(status='success',suggestions=len(words))
                print(f'[{i}/{len(seeds)}] {seed["keyword"]} | {len(words)} suggestions | API',flush=True)
            except urllib.error.HTTPError as e:
                error = {'keyword':seed['keyword'],'http_status':e.code,'body':e.read().decode(errors='replace')[:1000]}
                errors.append(error); entry.update(status='error',error=error); reason=f'http_{e.code}'
                print(error,flush=True); break
            except Exception as e:
                error = {'keyword':seed['keyword'],'error':str(e)}
                errors.append(error); entry.update(status='error',error=error); reason='request_or_parse_error'
                print(error,flush=True); break
            finally: save(ledger_path,ledger)
            time.sleep(a.delay)
    except KeyboardInterrupt: reason='interrupted'
    summarize(seeds,out,ledger,attempts,errors,reason)

if __name__=='__main__': main()
