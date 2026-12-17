#!/usr/bin/env python3
"""Offline candidate retrieval; no matching verification or paid calls."""
import argparse,json,re,unicodedata,collections,csv,shutil
from pathlib import Path
from rapidfuzz import fuzz

def load(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def norm(s):
    return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',str(s or '')).casefold()))
def dump(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
def jsonl(p,rows):
    with p.open('w',encoding='utf-8') as f:
        for row in rows:f.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ads-old',required=True,type=Path);p.add_argument('--ads-new',required=True,type=Path);p.add_argument('--research',required=True,type=Path);p.add_argument('--output',required=True,type=Path);a=p.parse_args()
    out=a.output;out.mkdir(parents=True,exist_ok=True)
    old,new=load(a.ads_old),load(a.ads_new); clusters=load(a.research/'product_keywords_updated.json');plan=load(a.research/'facebook_search_plan_full.json');results=load(a.research/'facebook_existing_keyword_results.json')
    ads={}; queries=collections.defaultdict(set); adqueries=collections.defaultdict(set); origins=collections.defaultdict(set)
    for name,rows in [('old',old),('increment',new)]:
        for r in rows:
            aid=str(r['id']); origins[aid].add(name)
            if aid not in ads:ads[aid]=dict(r)
            else:
                for k,v in r.items():
                    if v not in (None,'',[],{}):ads[aid][k]=v
            for q in r.get('matched_queries',[]):queries[q['keyword']].add(aid);adqueries[aid].add(q['keyword'])
    missing=set()
    for r in results:
        for aid in map(str,r['ad_ids']):
            if aid not in ads:missing.add(aid);continue
            queries[r['keyword']].add(aid);adqueries[aid].add(r['keyword'])
    if missing:raise ValueError(f'{len(missing)} missing ad IDs')
    cmap={r['keyword']:r for r in clusters}; assert len(cmap)==len(clusters)
    # Query association is a retrieval signal, not evidence that the advertised product is the target.
    candidates=collections.defaultdict(set)
    for r in plan:
        for k in r['target_keywords']:
            if k not in cmap:raise ValueError('Missing target '+k)
            for aid in queries[r['keyword']]:candidates[(k,aid)].add(r['keyword'])
    query_count=len(candidates)
    # Search ALL existing ad texts for literal target phrases, even if original query was different.
    idx=collections.defaultdict(list)
    for k in cmap:
        words=tuple(norm(k).split())
        if words:idx[words[0]].append((words,k))
    clean={}; textfields={}; literal={}; added=0
    for aid,r in ads.items():
        cards=[{k:c.get(k) for k in ('title','body','linkDescription','linkUrl','image','videoUrl','caption') if c.get(k)} for c in r.get('creatives') or [] if isinstance(c,dict)]
        main=[norm(r.get(k)) for k in ('title','text','linkDescription') if r.get(k)]
        card=[norm(c.get(k)) for c in cards for k in ('title','body','linkDescription') if c.get(k)]
        textfields[aid]=(main,card)
        for typ,fields in [('main_phrase',main),('creative_phrase',card)]:
            for field in fields:
                words=tuple(field.split())
                for i,w in enumerate(words):
                    for phrase,k in idx.get(w,[]):
                        if words[i:i+len(phrase)]==phrase:
                            pair=(k,aid)
                            if pair not in candidates:candidates[pair]=set();added+=1
                            literal.setdefault(pair,typ)
        clean[aid]={'ad_id':aid,'page_id':r.get('pageId'),'page_name':r.get('pageName'),'page_url':r.get('pageUrl'),'active':r.get('active'),'start_date':r.get('startDate'),'end_date':r.get('endDate'),'format':r.get('displayFormat'),'source_url':r.get('sourceUrl'),'link_url':r.get('linkUrl'),'text':r.get('text'),'title':r.get('title'),'linkDescription':r.get('linkDescription'),'creatives':cards,'source_datasets':sorted(origins[aid]),'search_keywords':sorted(adqueries[aid])}
    pairs=[]; counts=collections.Counter(); exactcounts=collections.Counter(); exactpages=collections.defaultdict(set); querycounts=collections.Counter()
    for (k,aid),qs in candidates.items():
        main,card=textfields[aid];n=norm(k);e=literal.get((k,aid),'no_phrase');counts[k]+=1
        if qs:querycounts[k]+=1
        if e!='no_phrase':exactcounts[k]+=1;exactpages[k].add(clean[aid]['page_id'])
        best=max((fuzz.partial_ratio(n,s) for s in main+card),default=0)
        pairs.append({'target_keyword':k,'group':cmap[k]['group'],'ad_id':aid,'search_keywords':sorted(qs),'phrase_evidence':e,'fuzzy_partial_ratio':round(best,2),'retrieval_sources':(['query'] if qs else [])+(['literal_text'] if e!='no_phrase' else []),'status':'unreviewed','matching_verified':False})
    report=[]
    for k,r in cmap.items():
        report.append({'keyword':k,'group':r['group'],'product_count':len(r['product_ids']),'query_candidates':querycounts[k],'all_candidates':counts[k],'literal_candidates':exactcounts[k],'literal_pages':len(exactpages[k]-{None}),'status':'literal_candidate' if exactcounts[k] else 'query_only' if counts[k] else 'no_candidate'})
    report.sort(key=lambda r:(r['status']!='no_candidate',r['status']!='query_only',-r['product_count'],r['keyword']))
    jsonl(out/'ads.jsonl',clean.values());jsonl(out/'product_clusters.jsonl',clusters);jsonl(out/'matching_candidates.jsonl',pairs)
    with (out/'coverage.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(report[0]));w.writeheader();w.writerows(report)
    summary={'old_ads':len(old),'increment_ads':len(new),'unique_ads':len(ads),'overlap_ads':len({r['id'] for r in old}&{r['id'] for r in new}),'unique_pages':len({r.get('pageId') for r in ads.values()}-{None}), 'clusters':len(clusters),'query_candidate_pairs':query_count,'additional_literal_pairs':added,'total_candidate_pairs':len(pairs),'phrase_evidence':dict(collections.Counter(r['phrase_evidence'] for r in pairs)),'cluster_coverage':dict(collections.Counter(r['status'] for r in report)),'product_coverage':{s:sum(r['product_count'] for r in report if r['status']==s) for s in ('literal_candidate','query_only','no_candidate')},'ads_without_main_or_card_text':sum(not any(m+c) for m,c in textfields.values()),'matching_verified':False,'note':'Literal text and query provenance are retrieval signals, not confirmed product matches. All ads are retained, including historical fashion bags. This is semantic input, not database import.'}
    dump(out/'preparation_summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
