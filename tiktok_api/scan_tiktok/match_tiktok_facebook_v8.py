#!/usr/bin/env python3
"""Local cluster-to-ad retrieval, no paid API. Results are unverified candidates."""
import argparse, collections as C, csv, hashlib, json, os, re, sys, unicodedata, zipfile
from pathlib import Path
from contextlib import contextmanager

GROUPS = {'nha_bep', 'nha_cua', 'tui_treo'}
MODEL = 'intfloat/multilingual-e5-small'

def norm(s):
    return ' '.join(re.findall(r'[^\W\d_]+', unicodedata.normalize('NFC', str(s or '')).lower(), re.UNICODE))

def tidy(s):
    return ' '.join(str(s or '').split())

def atomic_json(p, data):
    tmp=p.with_suffix(p.suffix+'.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp,p)

@contextmanager
def source(path):
    if path.is_dir():
        def read(name):
            with (path/name).open(encoding='utf-8-sig') as f: return json.load(f)
        yield read
    else:
        with zipfile.ZipFile(path) as z:
            def read(name):
                names=[n for n in z.namelist() if n.rsplit('/',1)[-1]==name and not n.endswith('/')]
                if len(names)!=1: raise ValueError(f'{path}: expected exactly one {name}, found {len(names)}')
                with z.open(names[0]) as f: return json.load(f)
            yield read

def inputs(args):
    with source(args.tiktok) as read:
        clusters=[r for r in read('product_keywords_updated.json') if r['group'] in GROUPS]
        aliases={(r['group'],r['keyword']):r['aliases'] for r in read('alias_catalog.json')}
    with source(args.facebook) as read:
        ads=read('all_ads_merged_v7.json')
        evidence={(r['group'],r['keyword']):r for r in read('literal_ad_ids_by_cluster_v7.json')}
    clusters.sort(key=lambda r:(r['group'],r['keyword']))
    keys=[(r['group'],r['keyword']) for r in clusters]
    if len(set(keys))!=len(keys) or set(keys)!=set(aliases) or set(keys)!=set(evidence):
        raise ValueError('Cluster/evidence versions do not agree. Use V6 TikTok and V7 Facebook.')
    ad_ids=[str(r['id']) for r in ads]; ids=set(ad_ids)
    if len(ids)!=len(ad_ids): raise ValueError('Duplicate ad IDs in checkpoint')
    if any(not set(map(str,r.get('ad_ids',[])+r.get('v7_query_candidate_ad_ids',[])))<=ids for r in evidence.values()):
        raise ValueError('Evidence refers to missing ad IDs')
    if not args.allow_other_counts and (len(clusters),len(ads))!=(677,41364):
        raise ValueError(f'Unexpected counts: {len(clusters)} clusters/{len(ads)} ads. Use existing V6/V7 checkpoint.')
    return clusters, aliases, ads, evidence

def ad_chunks(ad, words_per_chunk=110, stride=85):
    # Preserve product title and split long body instead of truncating it to the first sentence.
    parts=[]
    def add(s):
        s=tidy(s)
        if s and s not in parts: parts.append(s)
    for f in ('title','text','linkDescription','caption'): add(ad.get(f))
    for creative in ad.get('creatives') or []:
        if isinstance(creative,dict):
            for f in ('title','body','text','linkDescription','caption'): add(creative.get(f))
    if not parts:return []
    words=' '.join(parts).split()
    chunks=[]
    for start in range(0,len(words),stride):
        chunk=' '.join(words[start:start+words_per_chunk])
        if chunk and chunk not in chunks: chunks.append(chunk)
        if start+words_per_chunk>=len(words): break
    return chunks

def build_units(ads,clusters,aliases,max_aliases):
    # Equal passage texts share one embedding; references to every ad are retained.
    passage_buf=[]; passage_index={}; pairs=[]; no_text=[]
    for ai,ad in enumerate(ads):
        chunks=ad_chunks(ad)
        if not chunks:no_text.append(ai)
        for ch in chunks:
            key=ch
            ui=passage_index.get(key)
            if ui is None:
                ui=len(passage_buf);passage_index[key]=ui;passage_buf.append(ch)
            pairs.append((ai,ui))
    queries=[]; qi={}; cluster_q=[]
    for r in clusters:
        k=(r['group'],r['keyword'])
        names=[r['keyword']]+sorted(set(aliases[k]),key=lambda s:(len(s.split()),s))
        # Canonical keyword plus distinct aliases; representative product titles NOT used
        # in retrieval: seller/brand and unrelated SEO terms can dominate scores.
        seen=set(); zz=[]
        for s in names:
            ns=norm(s)
            if not ns or ns in seen:continue
            seen.add(ns);s=tidy(s)
            if s not in qi:qi[s]=len(queries);queries.append(s)
            zz.append(qi[s])
            if len(zz)>=max_aliases:break
        if not zz:raise ValueError(f'Empty cluster name: {k}')
        cluster_q.append(zz)
    return passage_buf,pairs,queries,cluster_q,no_text

def digest_texts(texts,prefix,model,seq):
    h=hashlib.sha256()
    h.update(json.dumps(['v8.1',prefix,model,seq],ensure_ascii=False).encode())
    for s in texts:
        b=s.encode();h.update(len(b).to_bytes(8,'big'));h.update(b)
    return h.hexdigest()

def embed_cached(texts,prefix,model,model_name,device,args):
    import numpy as np
    digest=digest_texts(texts,prefix,model_name,args.max_seq_length)
    d=args.output/'embedding_cache'/digest; d.mkdir(parents=True,exist_ok=True)
    progress=d/'progress.json'; path=d/'embeddings.npy'
    dim=int(model.get_sentence_embedding_dimension())
    expected={'digest':digest,'rows':len(texts),'dim':dim,'dtype':'float32'}
    if progress.exists():
        meta=json.loads(progress.read_text())
        if any(meta.get(k)!=v for k,v in expected.items()) or not path.exists():
            raise ValueError(f'Cache integrity error: {d}; preserve it and use a new output directory.')
        arr=np.load(path,mmap_mode='r+')
        offset=int(meta['completed'])
        if arr.shape!=(len(texts),dim) or arr.dtype!=np.float32 or not 0<=offset<=len(texts):
            raise ValueError(f'Cache shape/progress error: {d}')
    else:
        if path.exists():raise ValueError(f'Cache has no progress marker: {d}; use a new output directory.')
        arr=np.lib.format.open_memmap(path,mode='w+',dtype='float32',shape=(len(texts),dim))
        offset=0;atomic_json(progress,dict(expected,completed=0))
    before=offset
    for start in range(offset,len(texts),args.checkpoint_rows):
        end=min(start+args.checkpoint_rows,len(texts))
        vec=model.encode([prefix+s for s in texts[start:end]],batch_size=args.batch_size,
                         normalize_embeddings=True,convert_to_numpy=True,
                         show_progress_bar=False,device=device)
        if vec.shape!=(end-start,dim) or not np.isfinite(vec).all():raise ValueError('Invalid embeddings')
        arr[start:end]=vec.astype(np.float32,copy=False);arr.flush()
        atomic_json(progress,dict(expected,completed=end))
        print(f'{prefix.strip()} embeddings {end}/{len(texts)}',flush=True)
    print(f'{prefix.strip()} cache reused {before}/{len(texts)}',flush=True)
    return arr,before

def rank_one(qvec,pvec,ad_ix,unit_ix,n_ads,top_k,literal,retrieved):
    import numpy as np
    # Compare every query variant with every passage; pool maximum by ad.
    pv=np.asarray(qvec @ pvec.T,dtype=np.float32)
    best_q=pv.argmax(axis=0)
    unit_scores=pv.max(axis=0)
    ad_scores=np.full(n_ads,-np.inf,dtype=np.float32)
    np.maximum.at(ad_scores,ad_ix,unit_scores[unit_ix])
    valid=np.flatnonzero(np.isfinite(ad_scores))
    k=min(top_k,len(valid))
    if k:
        # Stable tie break by ad row. Full sort is cheap at 41k ads.
        chosen=valid[np.lexsort((valid,-ad_scores[valid]))[:k]]
    else: chosen=np.array([],dtype=int)
    candidate=set(map(int,chosen))|literal|retrieved
    # Retrieve best passage for each candidate via ordered relation scan, deterministic ties.
    selected=np.full(n_ads,False);selected[list(candidate)]=True
    hits=selected[ad_ix] & (unit_scores[unit_ix]==ad_scores[ad_ix])
    best_unit={}
    for a,u in zip(ad_ix[hits],unit_ix[hits]):best_unit.setdefault(int(a),int(u))
    def row(ai):
        score=float(ad_scores[ai]) if np.isfinite(ad_scores[ai]) else None
        # Heuristic bonus for independently available lexical evidence, not probability.
        bonus=(.04 if ai in literal else 0)+(.01 if ai in retrieved else 0)
        combined=score+bonus if score is not None else None
        u=best_unit.get(ai)
        return (ai,score,combined,u,int(best_q[u]) if u is not None else None,ai in literal,ai in retrieved)
    rows=[row(a) for a in candidate]
    return sorted(rows,key=lambda r:(r[2] is None,-(r[2] or 0),r[0]))

def writer(path,fields):
    f=path.open('w',encoding='utf-8-sig',newline='')
    w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
    return f,w

def match_all(args,clusters,aliases,ads,evidence,passages,pairs,queries,cq,pe,qe,no_text,device,reused):
    import numpy as np
    pairarray=np.asarray(pairs,dtype=np.int64).reshape(-1,2)
    ad_ix,unit_ix=pairarray.T
    idx={str(a['id']):i for i,a in enumerate(ads)}
    # Historical exact-query provenance (not proof that returned ad sells the product).
    hist=C.defaultdict(set)
    for i,a in enumerate(ads):
        for q in a.get('matched_queries') or []:
            if isinstance(q,dict):
                ns=norm(q.get('keyword'))
                if ns:hist[ns].add(i)
    candidate_fields=['group','keyword','rank','ad_id','page_id','page_name','source_url','page_url',
                      'semantic_cosine','ranking_score','evidence_tier','literal_evidence','query_evidence',
                      'best_query_variant','text_snippet','match_status']
    page_fields=['group','keyword','page_rank','page_id','page_name','page_url','best_ad_id','best_ad_url',
                 'best_ranking_score','best_semantic_cosine','candidate_ads','literal_candidate_ads','query_candidate_ads','match_status']
    sum_fields=['group','keyword','listing_count','candidate_ads','candidate_fanpages','literal_candidate_ads',
                'literal_fanpages','query_candidate_ads','query_fanpages','semantic_only_candidates',
                'best_semantic_cosine','gap_priority','matching_verified']
    # Do not leave half-written final files if interrupted; embeddings remain reusable.
    run_dir=args.output/'output_in_progress';run_dir.mkdir(exist_ok=True)
    totals=C.Counter();group_stats=C.defaultdict(C.Counter)
    with (run_dir/'candidate_matches.jsonl').open('w',encoding='utf-8') as jf:
        cf,cw=writer(run_dir/'cluster_ad_candidates.csv',candidate_fields)
        pf,pw=writer(run_dir/'cluster_fanpages.csv',page_fields)
        sf,sw=writer(run_dir/'cluster_summary.csv',sum_fields)
        try:
            for ci,c in enumerate(clusters):
                key=(c['group'],c['keyword']); ev=evidence[key]
                literal={idx[str(a)] for a in ev.get('ad_ids',[])}
                retrieved={idx[str(a)] for a in ev.get('v7_query_candidate_ad_ids',[])}
                for name in set(aliases[key])|{key[1]}:retrieved.update(hist[norm(name)])
                ranked=rank_one(qe[cq[ci]],pe,ad_ix,unit_ix,len(ads),args.top_k,literal,retrieved)
                page_groups=C.defaultdict(list); best_sem=None; lit_pages=set(); query_pages=set()
                for rank,(ai,sem,score,ui,qi,lit,query) in enumerate(ranked,1):
                    a=ads[ai]; page=str(a.get('pageId') or '')
                    if sem is not None:best_sem=sem if best_sem is None else max(best_sem,sem)
                    if lit and page:lit_pages.add(page)
                    if query and page:query_pages.add(page)
                    tier='literal_text' if lit else 'query_returned' if query else 'semantic_only'
                    row=dict(group=key[0],keyword=key[1],rank=rank,ad_id=str(a['id']),page_id=page,
                             page_name=a.get('pageName') or '',source_url=a.get('sourceUrl') or '',
                             page_url=a.get('pageUrl') or '',semantic_cosine=round(sem,6) if sem is not None else None,
                             ranking_score=round(score,6) if score is not None else None,evidence_tier=tier,
                             literal_evidence=lit,query_evidence=query,
                             best_query_variant=queries[cq[ci][qi]] if qi is not None else '',
                             text_snippet=passages[ui][:550] if ui is not None else '',match_status='unverified_candidate')
                    cw.writerow(row);jf.write(json.dumps(row,ensure_ascii=False)+'\n')
                    if page:page_groups[page].append(row)
                # Every candidate page is included; page ordering uses its best ad.
                for page_rank,(pid,pp) in enumerate(page_groups.items(),1):
                    best=pp[0]
                    pw.writerow(dict(group=key[0],keyword=key[1],page_rank=page_rank,page_id=pid,
                                     page_name=best['page_name'],page_url=best['page_url'],best_ad_id=best['ad_id'],
                                     best_ad_url=best['source_url'],best_ranking_score=best['ranking_score'],
                                     best_semantic_cosine=best['semantic_cosine'],candidate_ads=len(pp),
                                     literal_candidate_ads=sum(r['literal_evidence'] for r in pp),
                                     query_candidate_ads=sum(r['query_evidence'] for r in pp),match_status='unverified_candidate'))
                # This is only a review/crawl priority, not proven market absence.
                priority='no_literal_or_query_evidence' if not literal and not retrieved else 'no_literal_evidence' if not literal else 'literal_under_3_pages' if len(lit_pages)<3 else 'literal_3plus_pages'
                sw.writerow(dict(group=key[0],keyword=key[1],listing_count=c['listing_count'],candidate_ads=len(ranked),
                                 candidate_fanpages=len(page_groups),literal_candidate_ads=len(literal),literal_fanpages=len(lit_pages),
                                 query_candidate_ads=len(retrieved),query_fanpages=len(query_pages),
                                 semantic_only_candidates=len(ranked)-len(literal|retrieved),
                                 best_semantic_cosine=round(best_sem,6) if best_sem is not None else None,
                                 gap_priority=priority,matching_verified=False))
                t=group_stats[key[0]];t['clusters']+=1;t[priority]+=1
                totals['candidate_pairs']+=len(ranked);totals['cluster_page_pairs']+=len(page_groups);totals[priority]+=1
                totals['clusters_with_semantic_candidates']+=int(best_sem is not None)
                if (ci+1)%25==0 or ci+1==len(clusters):print(f'Matched {ci+1}/{len(clusters)} clusters',flush=True)
        finally:cf.close();pf.close();sf.close()
    s=dict(model=args.model,device=device,clusters=len(clusters),ads_total=len(ads),
           ads_with_text=len(ads)-len(no_text),ads_without_text=len(no_text),unique_passages=len(passages),
           unique_query_variants=len(queries),top_semantic_per_cluster=args.top_k,**totals,
           group_stats={k:dict(v) for k,v in group_stats.items()},
           cached_ad_passages_reused=reused[0],cached_query_variants_reused=reused[1],
           paid_api_calls=0,estimated_paid_api_cost_usd=0,matching_verified=False,
           score_note='Uncalibrated cosine plus 0.04 literal and 0.01 query bonuses; no acceptance threshold. Top K are candidates even if unrelated. Query provenance and literal mentions are not product identity.', 
           gap_note='Priority labels describe evidence availability only; semantic-only candidates do not establish true coverage or absence.')
    atomic_json(run_dir/'summary.json',s)
    # Publish under a new result directory; previous completed results are not overwritten.
    target=args.output/'results'
    if target.exists():
        import time
        target=args.output/f'results_{time.strftime("%Y%m%d_%H%M%S")}'
        if target.exists():raise FileExistsError(target)
    os.replace(run_dir,target)
    print(json.dumps(s,ensure_ascii=False,indent=2),flush=True)
    print(f'Outputs saved to: {target}',flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tiktok',type=Path,default=Path('research_increment_v6.zip'),help='V6 zip or extracted directory')
    p.add_argument('--facebook',type=Path,default=Path('facebook_checkpoint_v7.zip'),help='V7 zip or extracted directory')
    p.add_argument('--output',type=Path,default=Path('matching_v8_results'))
    p.add_argument('--model',default=MODEL)
    p.add_argument('--device',choices=('auto','mps','cpu','cuda'),default='auto')
    p.add_argument('--batch-size',type=int,default=64)
    p.add_argument('--checkpoint-rows',type=int,default=2048)
    p.add_argument('--max-seq-length',type=int,default=256)
    p.add_argument('--max-aliases',type=int,default=8)
    p.add_argument('--top-k',type=int,default=150)
    p.add_argument('--allow-download',action='store_true',help='Allow Hugging Face model download if not cached; no paid API')
    p.add_argument('--allow-other-counts',action='store_true')
    p.add_argument('--dry-run',action='store_true',help='Read input data and report plan only, without importing ML libraries')
    args=p.parse_args()
    if min(args.batch_size,args.checkpoint_rows,args.max_seq_length,args.max_aliases,args.top_k)<1:p.error('All sizes must be positive')
    clusters,aliases,ads,evidence=inputs(args)
    passages,pairs,queries,cq,no_text=build_units(ads,clusters,aliases,args.max_aliases)
    print(json.dumps(dict(clusters=len(clusters),ads=len(ads),ads_with_text=len(ads)-len(no_text),
                          unique_passages=len(passages),query_variants=len(queries),max_semantic_candidates_per_cluster=args.top_k,
                          literal_candidate_pairs=sum(len(r['ad_ids']) for r in evidence.values()),paid_api_cost_usd=0),indent=2),flush=True)
    if args.dry_run:return
    if not passages:raise ValueError('No ad text available for semantic matching')
    try:
        import torch
        from sentence_transformers import SentenceTransformer
    except ImportError as e:
        raise SystemExit(f'Missing package: {e}. Run: python3 -m pip install sentence-transformers numpy')
    device=args.device
    if device=='auto':device='mps' if torch.backends.mps.is_available() else 'cuda' if torch.cuda.is_available() else 'cpu'
    if device=='mps' and not torch.backends.mps.is_available():raise SystemExit('MPS not available. Use --device cpu or --device auto.')
    if not args.allow_download:
        os.environ['HF_HUB_OFFLINE']='1';os.environ['TRANSFORMERS_OFFLINE']='1'
    print(f'Loading {args.model} on {device}',flush=True)
    try:model=SentenceTransformer(args.model,device=device,local_files_only=not args.allow_download)
    except Exception as e:raise SystemExit(f'Model load failed: {e}\nIf model is not cached, rerun with --allow-download (free model download).')
    model.max_seq_length=args.max_seq_length
    if model.max_seq_length!=args.max_seq_length:raise ValueError('Unexpected model max sequence length')
    args.output.mkdir(parents=True,exist_ok=True)
    pe,n1=embed_cached(passages,'passage: ',model,args.model,device,args)
    qe,n2=embed_cached(queries,'query: ',model,args.model,device,args)
    match_all(args,clusters,aliases,ads,evidence,passages,pairs,queries,cq,pe,qe,no_text,device,(n1,n2))

if __name__=='__main__':main()
