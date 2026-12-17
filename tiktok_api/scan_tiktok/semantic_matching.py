#!/usr/bin/env python3
"""Rank existing TikTok cluster / Facebook ad candidates; no paid API calls.
Scores are retrieval signals, NOT verified matches. Original input is unchanged.
"""
import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path


def rows(path):
    with path.open(encoding='utf-8') as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def clean(*parts):
    return '\n'.join(dict.fromkeys(' '.join(p.split()) for p in parts if isinstance(p,str) and p.strip()))[:1800]


def prepare(root):
    candidates = list(rows(root/'matching_candidates.jsonl'))
    clusters = {(x['group'], x['keyword']): x for x in rows(root/'product_clusters.jsonl')}
    wanted = {x['ad_id'] for x in candidates}
    ads = {x['ad_id']: x for x in rows(root/'ads.jsonl') if x['ad_id'] in wanted}
    if len(ads) != len(wanted):
        raise ValueError(f'Missing ads: {len(wanted-set(ads))}')
    keys = list(dict.fromkeys((x['group'],x['target_keyword']) for x in candidates))
    if any(k not in clusters for k in keys):
        raise ValueError('Some target clusters are missing')
    if len({(x['group'],x['target_keyword'],x['ad_id']) for x in candidates}) != len(candidates):
        raise ValueError('Duplicate candidate pairs')
    docs, doc_index, evidence = [], {}, {}
    for aid,a in ads.items():
        units = [('main', clean(a.get('title'),a.get('text'),a.get('linkDescription')), a.get('link_url'))]
        for i,c in enumerate(a.get('creatives') or []):
            # Card title is more specific than shared DPA body / description.
            # Do not mix text from distinct cards or inherit the main ad landing URL.
            txt = clean(c.get('title')) or clean(c.get('body'),c.get('linkDescription'))
            units.append((f'creative:{i}',txt,c.get('linkUrl')))
        evidence[aid] = []
        for source,txt,url in units:
            if not txt: continue
            if txt not in doc_index:
                doc_index[txt] = len(docs)
                docs.append(txt)
            evidence[aid].append((doc_index[txt],source,url))
    return candidates, clusters, ads, keys, docs, evidence


def score_pairs(prepared, qvec, dvec):
    import numpy as np
    candidates,clusters,ads,keys,docs,evidence = prepared
    key_index = {k:i for i,k in enumerate(keys)}
    results=[]
    for c in candidates:
        k=(c['group'],c['target_keyword']); aid=c['ad_id']
        units=evidence[aid]
        best_score=source=txt=url=None
        if units:
            scores = dvec[[u[0] for u in units]] @ qvec[key_index[k]]
            pos=int(np.argmax(scores)); docid,source,url=units[pos]
            txt=docs[docid]; best_score=round(float(scores[pos]),6)
        results.append({**c, 'semantic_score':best_score,'semantic_evidence_source':source,
                        'semantic_evidence_text':txt,'evidence_link_url':url,
                        'page_id':ads[aid].get('page_id'),'source_url':ads[aid].get('source_url'),
                        'status':'unreviewed'})
    # Rankings only: use semantic similarity first, fuzzy score as tie-breaker.
    results.sort(key=lambda x:(x['group'],x['target_keyword'], -(x['semantic_score'] if x['semantic_score'] is not None else -2), -float(x.get('fuzzy_partial_ratio') or 0),x['ad_id']))
    ranks=Counter()
    for x in results:
        key=(x['group'],x['target_keyword']); ranks[key]+=1; x['rank_in_cluster']=ranks[key]
    return results


def write_jsonl(path,items):
    with path.open('w',encoding='utf-8') as f:
        for x in items: f.write(json.dumps(x,ensure_ascii=False)+'\n')


def sample_review(results, size):
    # Stratified by score quantile and exact-phrase presence. No fixed acceptance threshold.
    ordered=sorted([x for x in results if x['semantic_score'] is not None],key=lambda x:x['semantic_score'])
    buckets=defaultdict(list)
    for i,x in enumerate(ordered):
        buckets[(min(3,i*4//max(1,len(ordered))),x.get('phrase_evidence')!='no_phrase')].append(x)
    buckets[('no_text',False)]=[x for x in results if x['semantic_score'] is None]
    rng=random.Random(42)
    for b in buckets.values(): rng.shuffle(b)
    sample=[]
    while len(sample)<size and any(buckets.values()):
        for k,b in buckets.items():
            if b and len(sample)<size: sample.append(b.pop())
    return sample


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,default=Path('research_prepared'))
    p.add_argument('--output',type=Path,default=Path('semantic_results'))
    p.add_argument('--device',choices=['auto','cpu','mps','cuda'],default='auto')
    p.add_argument('--batch-size',type=int,default=32)
    p.add_argument('--review-size',type=int,default=120)
    p.add_argument('--check-inputs',action='store_true')
    args=p.parse_args()
    if args.batch_size<1 or args.review_size<1: p.error('Batch and review sizes must be positive')
    prepared=prepare(args.input)
    candidates,clusters,ads,keys,docs,evidence=prepared
    print(f'Candidates: {len(candidates):,} | Clusters: {len(keys):,}/{len(clusters):,} | Ads: {len(ads):,} | Unique text units: {len(docs):,}',flush=True)
    if args.check_inputs: return
    if not candidates or not docs: raise ValueError('No candidate pairs or text to score')
    import torch
    from sentence_transformers import SentenceTransformer
    device=args.device
    if device=='auto':
        device='cuda' if torch.cuda.is_available() else ('mps' if torch.backends.mps.is_available() else 'cpu')
    model_id='intfloat/multilingual-e5-small'
    print(f'Model: {model_id} | Device: {device}',flush=True)
    model=SentenceTransformer(model_id,device=device)
    model.max_seq_length=256
    qvec=model.encode(['query: '+k[1] for k in keys],batch_size=args.batch_size,normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=True)
    dvec=model.encode(['passage: '+txt for txt in docs],batch_size=args.batch_size,normalize_embeddings=True,convert_to_numpy=True,show_progress_bar=True)
    results=score_pairs(prepared,qvec,dvec)
    args.output.mkdir(parents=True,exist_ok=True)
    write_jsonl(args.output/'semantic_matches.jsonl',results)
    write_jsonl(args.output/'top_candidates.jsonl',(x for x in results if x['rank_in_cluster']<=10 and x['semantic_score'] is not None))
    sample=sample_review(results,args.review_size)
    fields=['group','target_keyword','ad_id','semantic_score','fuzzy_partial_ratio','phrase_evidence','semantic_evidence_source','semantic_evidence_text','evidence_link_url','source_url','review_label','review_note']
    with (args.output/'review_sample.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(sample)
    # Include full per-card text/links for sample review rather than treating winning evidence as truth.
    write_jsonl(args.output/'review_sample.jsonl',({**x,'ad':ads[x['ad_id']]} for x in sample))
    summary={'model':model_id,'device':device,'candidate_pairs':len(results),'clusters_with_candidates':len(keys),'clusters_total':len(clusters),'ads_with_candidates':len(ads),'unique_text_units':len(docs),'scored_pairs':sum(x['semantic_score'] is not None for x in results),'pairs_without_text':sum(x['semantic_score'] is None for x in results),'review_sample_size':len(sample),'matching_verified':False,'ranking_method':'semantic cosine descending, fuzzy partial ratio as tie-breaker','note':'No match threshold applied; all rows are unreviewed. Review sample is stratified, not a population accuracy estimate.'}
    (args.output/'semantic_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__': main()
