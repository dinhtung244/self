"""Add source provenance and reviewed scope corrections. Dry-run unless --apply."""
import argparse,json
from pathlib import Path
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
from research_db import connection
ROOT=Path(__file__).resolve().parent

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--apply',action='store_true');a=p.parse_args()
 load_dotenv(ROOT/'.env');load_dotenv(ROOT/'.env.demo')
 reviews=json.loads((ROOT/'config.research-reviews.json').read_text())
 raw=json.loads((ROOT/'scan_tiktok/tiktok_products/all_products.json').read_text())
 report={'apply':a.apply,'source_rows':len(raw),'review_count':len(reviews)}
 with connection() as c:
  if a.apply:c.execute("SELECT pg_advisory_xact_lock(hashtext('lightning-research-import'))")
  report['before_labels']=c.execute('SELECT category_id,classification_status,count(*) AS n FROM research.classifications GROUP BY 1,2 ORDER BY 1,2').fetchall()
  labels={r['product_id']:r for r in c.execute('SELECT * FROM research.classifications WHERE product_id=ANY(%s)',[[r['product_id'] for r in reviews]]).fetchall()}
  assert len(labels)==len(reviews)
  report['reviews']=[dict(r,original_group=labels[r['product_id']]['category_id'],original_status=labels[r['product_id']]['classification_status'],protected=labels[r['product_id']]['verified']) for r in reviews]
  if a.apply:
   c.execute((ROOT/'sql/research_scope.sql').read_text())
   with c.cursor() as cur:
    cur.executemany('UPDATE research.tiktok_products SET source_groups=%s WHERE product_id=%s AND source_groups IS NULL',[(sorted({s['group'] for s in r.get('sources',[])}),r['product_id']) for r in raw])
    for r in reviews:
     old=labels[r['product_id']]
     if old['verified']:continue
     cur.execute('''INSERT INTO research.classification_reviews(product_id,classification_status,category_id,family,reason,original_label) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(product_id) DO NOTHING''',[r['product_id'],r['classification_status'],r['category_id'],r.get('family'),r['reason'],Jsonb(old)])
   after=c.execute('SELECT category_id,classification_status,count(*) AS n FROM research.classifications GROUP BY 1,2 ORDER BY 1,2').fetchall()
   assert after==report['before_labels'],'Original V11 labels changed'
   report['display_counts']=c.execute("SELECT category_id,count(*) AS n FROM research.effective_classifications WHERE classification_status IN ('candidate_assigned','category_only_candidate') AND category_id IN ('nha_bep','nha_cua','tui_treo') GROUP BY 1 ORDER BY 1").fetchall()
   report['raw_count']=c.execute('SELECT count(*) AS n FROM research.tiktok_products').fetchone()['n']
   assert report['raw_count']==len(raw)
 out=ROOT/'validation/research';out.mkdir(exist_ok=True,parents=True)
 (out/('scope-fix-applied.json' if a.apply else 'scope-fix-dry-run.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
