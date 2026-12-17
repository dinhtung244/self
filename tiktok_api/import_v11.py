"""Offline additive V11 importer. Dry-run by default; --apply commits validated data."""
import argparse,csv,hashlib,io,json
from pathlib import Path
from zipfile import ZipFile
from collections import Counter
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
from import_research import cluster_id,identifier,number,upsert
from research_db import connection,search_text
ROOT=Path(__file__).resolve().parent
M8='v8_semantic_and_text'
M11='incremental_context_phrase_v11'

def prepare(root):
 archive=root/'research_final_v11.zip'
 with ZipFile(archive) as z:
  def read(name):return json.loads(z.read('research_final_v11/'+name))
  summary=read('summary.json');clusters=read('product_keywords_updated.json');labels={}
  for filename,status in [('product_keyword_assignments_updated.json','candidate_assigned'),('category_only_assignments.json','category_only_candidate'),('products_need_review.json','unknown'),('products_outside_scope_candidates.json','outside_scope_suspect')]:
   for r in read(filename):
    pid=identifier(r['product_id'])
    assert pid not in labels,'Overlapping labels'
    labels[pid]=(status,r)
  incremental=[json.loads(x) for x in z.read('research_final_v11/incremental_candidate_matches.jsonl').splitlines() if x.strip()]
  coverage=list(csv.DictReader(io.StringIO(z.read('research_final_v11/cluster_coverage_combined.csv').decode('utf-8-sig'))))
 products=json.loads((root/'tiktok_products/all_products.json').read_text())
 with ZipFile(root/'facebook_checkpoint_v7.zip') as z:ads=json.loads(z.read('all_ads_merged_v7.json'))
 matches=[]
 for line in (root/'matching_v8_results/results/candidate_matches.jsonl').open():
  r=json.loads(line);matches.append((r,M8,r.get('ranking_score')))
 matches += [(r,M11,r.get('lexical_evidence_score')) for r in incremental]
 pids={identifier(r['product_id']) for r in products};aids={identifier(r['id']) for r in ads};keys={(r['group'],r['keyword']) for r in clusters}
 assert len(pids)==len(products)==summary['total_listings']
 assert len(aids)==len(ads)==summary['ads_used']
 assert set(labels)==pids and len(keys)==len(clusters)
 assert len(coverage)==summary['active_clusters']
 assert len(matches)==summary['v8_candidate_pairs_preserved']+summary['incremental_candidate_pairs']
 assert len({(r['group'],r['keyword'],r['ad_id'],m) for r,m,_ in matches})==len(matches)
 for r,m,s in matches:assert (r['group'],r['keyword']) in keys and identifier(r['ad_id']) in aids
 for pid,(status,r) in labels.items():
  if status=='candidate_assigned':assert (r['group'],r['keyword']) in keys
 counts={'products':len(products),'ads':len(ads),'active_clusters':len(coverage),'historical_clusters':len(clusters)-len(coverage),'matches':len(matches),'classifications':dict(Counter(s for s,r in labels.values()))}
 return products,ads,clusters,labels,matches,counts,hashlib.sha256(archive.read_bytes()).hexdigest()

def checkpoint(c):
 return {t:c.execute('SELECT count(*) AS n FROM research.'+t).fetchone()['n'] for t in ['tiktok_products','facebook_ads','product_clusters','product_ad_matches']}

def apply(c,data):
 products,ads,clusters,labels,matches,counts,digest=data
 c.execute("SELECT pg_advisory_xact_lock(hashtext('lightning-research-import'))")
 c.execute((ROOT/'sql/research_v11.sql').read_text())
 c.execute((ROOT/'sql/research_scope.sql').read_text())
 upsert(c,'categories',['category_id','name'],['category_id'],[('nha_bep','Đồ dùng nhà bếp'),('nha_cua','Đồ dùng nhà cửa'),('tui_treo','Túi treo lưu trữ'),('tui','Túi thời trang · lịch sử')])
 cols=['product_id','title','search_title','image_url','price_vnd','currency','sold_count','rating','review_count','shop_name','seller_id','product_url','brand','source_groups']
 rows=[(r['product_id'],r['title'],search_text(r['title']),r.get('image_url'),number(r.get('price_vnd'),float),r.get('currency'),number(r.get('sold_count'),int),number(r.get('rating'),float),number(r.get('review_count'),int),r.get('shop_name'),str(r['seller_id']) if r.get('seller_id') else None,r.get('product_url'),r.get('brand'),sorted({x['group'] for x in r.get('sources',[])})) for r in products]
 with c.cursor() as cur:
  cur.executemany('INSERT INTO research.tiktok_products AS old ('+','.join(cols)+') VALUES ('+','.join(['%s']*len(cols))+') ON CONFLICT(product_id) DO UPDATE SET '+','.join(f'{k}=COALESCE(EXCLUDED.{k},old.{k})' for k in cols[1:]),rows)
 upsert(c,'product_clusters',['cluster_id','category_id','keyword','dataset_version'],['cluster_id'],[(cluster_id(r['group'],r['keyword']),r['group'],r['keyword'],'V11') for r in clusters])
 classrows=[];categories=set()
 for r in products:
  for s in r.get('sources',[]):
   if s['group'] in ['nha_bep','nha_cua','tui_treo','tui']:categories.add((r['product_id'],s['group']))
 for pid,(status,r) in labels.items():
  group=r.get('group');keyword=r.get('keyword') if status=='candidate_assigned' else None
  cid=cluster_id(group,keyword) if keyword else None
  classrows.append((pid,status,group,cid,r.get('family'),Jsonb(r),'V11'))
  if group:categories.add((pid,group))
 with c.cursor() as cur:
  cur.executemany('''INSERT INTO research.classifications AS old (product_id,classification_status,category_id,cluster_id,family,evidence,dataset_version) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(product_id) DO UPDATE SET classification_status=EXCLUDED.classification_status,category_id=EXCLUDED.category_id,cluster_id=EXCLUDED.cluster_id,family=EXCLUDED.family,evidence=EXCLUDED.evidence,dataset_version=EXCLUDED.dataset_version WHERE NOT old.verified''',classrows)
 upsert(c,'tiktok_product_categories',['product_id','category_id'],['product_id','category_id'],sorted(categories))
 c.execute('INSERT INTO research.product_cluster_members SELECT cluster_id,product_id FROM research.classifications WHERE cluster_id IS NOT NULL ON CONFLICT DO NOTHING')
 adrows=[]
 for r in ads:
  media=[]
  for item in r.get('media') or []:
   if item.get('videoUrl'):media.append({'kind':'video','url':item['videoUrl']})
   if item.get('url'):media.append({'kind':'image','url':item['url']})
  adrows.append((identifier(r['id']),identifier(str(r['pageId'])),Jsonb({'name':r.get('pageName'),'url':r.get('pageUrl')}),r.get('active'),r.get('startDate'),r.get('endDate'),r.get('displayFormat'),r.get('sourceUrl'),r.get('linkUrl'),r.get('text'),r.get('title'),r.get('linkDescription'),Jsonb(media),Jsonb(r.get('creatives') or []),Jsonb([])))
 acols=['ad_id','page_id','page_info','active','start_date','end_date','format','source_url','link_url','text','title','link_description','media','creatives','landing_links']
 updates=[]
 for col in acols[1:]:
  val='EXCLUDED.'+col
  if col in ('media','creatives','landing_links'):val="NULLIF("+val+",'[]'::jsonb)"
  elif col in ('format','source_url','link_url','text','title','link_description'):val="NULLIF("+val+",'')"
  updates.append(col+'=COALESCE('+val+',old.'+col+')')
 with c.cursor() as cur:
  cur.executemany('INSERT INTO research.facebook_ads AS old ('+','.join(acols)+') VALUES ('+','.join(['%s']*len(acols))+') ON CONFLICT(ad_id) DO UPDATE SET '+','.join(updates),adrows)
 upsert(c,'versioned_matches',['cluster_id','ad_id','retrieval_method','score','evidence'],['cluster_id','ad_id','retrieval_method'],[(cluster_id(r['group'],r['keyword']),r['ad_id'],m,s,Jsonb(r)) for r,m,s in matches])
 upsert(c,'import_checkpoints',['dataset_version','archive_sha256','counts'],['dataset_version'],[('V11',digest,Jsonb(counts))])
 for table in ['tiktok_products','tiktok_product_categories','product_clusters','classifications','product_cluster_members','versioned_matches']:
  c.execute('ANALYZE research.'+table)
 assert c.execute('SELECT count(*) AS n FROM research.versioned_matches').fetchone()['n']==counts['matches']
 assert c.execute('SELECT count(*) AS n FROM research.classifications').fetchone()['n']>=len(labels)
 return checkpoint(c)

def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--dataset',type=Path,default=ROOT/'scan_tiktok');parser.add_argument('--apply',action='store_true');args=parser.parse_args()
 load_dotenv(ROOT/'.env');load_dotenv(ROOT/'.env.demo');data=prepare(args.dataset)
 with connection() as c:
  report={'mode':'apply' if args.apply else 'dry-run','before':checkpoint(c),'source':data[-2],'archive_sha256':data[-1]}
  if args.apply:report['after']=apply(c,data)
 path=ROOT/'validation/research';path.mkdir(parents=True,exist_ok=True)
 (path/('v11-import.json' if args.apply else 'v11-dry-run.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
