"""Explicit full-dataset integration check; not part of unit-test discovery."""
from pathlib import Path
import sys,tempfile,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import embedded_postgres,fasteners,psycopg
from psycopg.rows import dict_row
from import_v11 import prepare,apply,ROOT
with tempfile.TemporaryDirectory(prefix='lv-',dir='/tmp') as tmp:
 embedded_postgres.PostgresServer.runtime_path=Path(tmp)
 embedded_postgres.PostgresServer._lock=fasteners.InterProcessLock(Path(tmp)/'lock')
 with embedded_postgres.get_server(Path(tmp)/'db',cleanup_mode='delete') as pg:
  data=prepare(ROOT/'scan_tiktok')
  with psycopg.connect(pg.get_uri(),row_factory=dict_row) as c:
   c.execute((ROOT/'sql/research.sql').read_text())
   first=apply(c,data);pid=data[0][0]['product_id']
   c.execute("UPDATE research.classifications SET verified=true,family='human-kept' WHERE product_id=%s",[pid])
   second=apply(c,data)
   assert first==second
   assert c.execute('SELECT family FROM research.classifications WHERE product_id=%s',[pid]).fetchone()['family']=='human-kept'
   assert c.execute('SELECT count(*) AS n FROM research.effective_matches').fetchone()['n']==126522
   assert c.execute('SELECT count(*) AS n FROM research.classifications').fetchone()['n']==93539
   import os
   os.environ['DATABASE_URL']=pg.get_uri()
   import research_db
   c.commit()
   for group in ['nha_bep','nha_cua','tui_treo','tui']:
    rows=research_db.products(group,page_size=2)
    assert rows['total']>0
    assert research_db.ads(rows['items'][0]['product_id']) is not None
   filtered=research_db.products('nha_bep',keyword='bếp',min_sold=0,has_ads=True,page_size=2)
   assert filtered['total']>0
   report={'idempotent':True,'human_label_preserved':True,'source':data[-2],'after':second,'api_queries':'PASS'}
   (ROOT/'validation/research/v11-local-test.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
   print(json.dumps(report,ensure_ascii=False,indent=2))
