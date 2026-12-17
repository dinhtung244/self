#!/usr/bin/env python3
"""Offline merge of old and incremental Facebook scans. Does not call APIs."""
import argparse,json,collections
from pathlib import Path

def load(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf-8')
def main():
 a=argparse.ArgumentParser(description=__doc__);a.add_argument('--plan',type=Path,required=True);a.add_argument('--old',type=Path,required=True);a.add_argument('--new',type=Path,required=True);a.add_argument('--output',type=Path,required=True);args=a.parse_args()
 if args.output.resolve() in {args.old.resolve(),args.new.resolve()}:raise ValueError('Use a separate output directory')
 plan=load(args.plan);pm={x['keyword']:x for x in plan};assert len(pm)==len(plan)
 ads={};rs={};sources=collections.defaultdict(dict)
 for d in (args.old,args.new):
  rr=load(d/'keyword_results.json');aa=load(d/'all_ads.json'); localids={str(x['id']) for x in aa}
  assert len(localids)==len(aa),'Duplicate ads in '+str(d)
  expected={(r['keyword'],str(i)) for r in rr for i in r['ad_ids']};actual={(s['keyword'],str(x['id'])) for x in aa for s in x.get('matched_queries',[])}
  assert expected==actual,'Inconsistent ad links '+str(d)
  for r in rr:
   q=r['keyword'];assert q in pm,'Unknown query '+q
   if q in rs:
    # A partial rescan must never replace more complete old results.
    prev=rs[q];best=max((prev,r),key=lambda x:(x.get('pages_scanned',0),x['status']=='complete'))
    rs[q]=dict(best,ad_ids=sorted(set(map(str,prev['ad_ids']))|set(map(str,r['ad_ids']))))
   else:rs[q]=dict(r,ad_ids=list(map(str,r['ad_ids'])))
  for x in aa:
   i=str(x['id']);ads[i]=dict(x,id=i)
   for s in x.get('matched_queries',[]):
    q=s['keyword'];sources[i][(q,s['page'])]=dict(s,groups=pm[q]['groups'])
 for i,x in ads.items():x['matched_queries']=list(sources[i].values())
 results=[]
 for q,p in pm.items():
  r=rs.get(q,dict(keyword=q,pages_scanned=0,status='not_scanned',error=None,next_cursor=None,ad_ids=[]));r=dict(r,groups=p['groups'],product_ids=p['product_ids'],ad_count=len(r['ad_ids']));results.append(r)
 assert {(r['keyword'],i) for r in results for i in r['ad_ids']}=={(s['keyword'],i) for i,x in ads.items() for s in x['matched_queries']}
 assert set(ads)=={i for r in results for i in r['ad_ids']}
 summary=dict(unique_ads=len(ads),unique_pages=len({str(x['pageId']) for x in ads.values() if x.get('pageId')}),keywords_input=len(plan),query_status=dict(collections.Counter(r['status'] for r in results)),matching_verified=False)
 args.output.mkdir(parents=True,exist_ok=True)
 for n,v in [('all_ads.json',list(ads.values())),('keyword_results.json',results),('summary.json',summary)]:save(args.output/n,v)
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
