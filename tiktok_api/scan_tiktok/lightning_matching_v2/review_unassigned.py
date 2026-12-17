#!/usr/bin/env python3
"""Retrieve tentative cluster suggestions for unassigned product titles, no auto assignment."""
import argparse,json,collections,unicodedata,re
from pathlib import Path
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

def load(p):return json.loads(p.read_text(encoding='utf-8'))
def norm(s):return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold()))
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--research',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
 clusters=load(a.research/'product_keywords_updated.json');pending=load(a.research/'products_need_review.json');
 profiles=[norm(x['keyword'])*1+' '+norm(x['keyword'])+' '+norm(x['keyword'])+' '+' '.join(norm(y.get('title') or '')[:160] for y in x.get('representative_products',[])) for x in clusters]; titles=[norm(x['title'])[:240] for x in pending]
 v=TfidfVectorizer(analyzer='char',ngram_range=(3,5),min_df=2,sublinear_tf=True,dtype=np.float32,max_features=100000);mat=v.fit_transform(profiles+titles);c=mat[:len(clusters)];t=mat[len(clusters):];group_indices={g:np.array([i for i,r in enumerate(clusters) if r['group']==g]) for g in {r['group'] for r in clusters}};counts=collections.Counter();summary=collections.Counter()
 with (a.output/'unassigned_cluster_candidates.jsonl').open('w',encoding='utf-8') as f:
  for start in range(0,len(pending),256):
   scores=(t[start:start+256] @ c.T).toarray()
   for j,r in enumerate(pending[start:start+256]):
    groups=set(r['groups']);
    if groups-{'tui'}:groups.discard('tui')
    ix=np.concatenate([group_indices[g] for g in sorted(groups) if g in group_indices]) if any(g in group_indices for g in groups) else np.array([],dtype=int)
    top=ix[np.argsort(-scores[j,ix],kind='stable')[:3]]; candidates=[{'keyword':clusters[i]['keyword'],'group':clusters[i]['group'],'lexical_similarity':round(float(scores[j,i]),4)} for i in top if scores[j,i]>0]
    if candidates:counts[candidates[0]['keyword']]+=1;summary['with_suggestion']+=1
    else:summary['without_suggestion']+=1
    f.write(json.dumps({**r,'tentative_clusters':candidates,'method':'char_ngram_tfidf','status':'needs_review','matching_verified':False},ensure_ascii=False)+'\n')
 result={'pending_products':len(pending),**summary,'assigned_automatically':0,'note':'Lexical similarity is not confidence or semantic score; out-of-scope and unseen product types may be present. Review before assigning.'};(a.output/'review_summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
