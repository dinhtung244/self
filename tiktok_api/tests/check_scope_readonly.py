"""Read-only regression checks against the configured real research database."""
from pathlib import Path
import os,sys,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
load_dotenv('.env');load_dotenv('.env.demo')
from fastapi.testclient import TestClient
from unittest.mock import patch
import research_db,web_app
expected={'nha_bep':40725,'nha_cua':33425,'tui_treo':1963}
report={'expected_counts':expected,'groups':{},'provider_calls':0}
auth=(os.environ['DEMO_USERNAME'],os.environ['DEMO_PASSWORD'])
with TestClient(web_app.app) as client,patch('web_app.WebProviders') as provider,patch('web_app.run') as engine:
 assert client.get('/api/research/categories').status_code==401
 categories=client.get('/api/research/categories',auth=auth).json()['items']
 assert {r['category_id']:r['product_count'] for r in categories}==expected
 for group,count in expected.items():
  seen=set();top=[]
  for page in [1,2]:
   res=client.get('/api/research/products',params={'category':group,'page_size':50,'page':page},auth=auth)
   assert res.status_code==200,res.text
   d=res.json();assert d['total']==count
   ids={r['product_id'] for r in d['items']};assert not ids&seen;seen|=ids
   for r in d['items']:
    assert r['classified_group']==group
    assert r['classification']['status'] in ['candidate_assigned','category_only_candidate']
    assert isinstance(r['source_groups'],list)
   top+=d['items']
  sales=[r['sold_count'] for r in top];assert sales==sorted(sales,reverse=True)
  report['groups'][group]={'count':count,'checked_rows':len(top),'first_product_id':top[0]['product_id'],'first_title':top[0]['title']}
 for bad in ['unknown','outside_scope_suspect']:
  assert client.get('/api/research/products',params={'category':'nha_bep','classification_status':bad},auth=auth).status_code==422
 # Actual problem listings must not pass the backend, regardless of the browser.
 for title in ['Combo 4 quần sịp nam Boxer','Combo 2 bịch Tã/bỉm quần Bejoyle','Xốt Phô Mai Tanzy Foods']:
  assert client.get('/api/research/products',params={'category':'nha_bep','q':title},auth=auth).json()['total']==0
 for group in expected:
  for status in ['candidate_assigned','category_only_candidate']:
   r=client.get('/api/research/products',params={'category':group,'classification_status':status,'page_size':2},auth=auth)
   assert r.status_code==200 and all(p['classification']['status']==status for p in r.json()['items'])
 provider.assert_not_called();engine.assert_not_called()
with research_db.reader() as c:
 report['raw_rows']=c.execute('SELECT count(*) AS n FROM research.tiktok_products').fetchone()['n'];assert report['raw_rows']==93539
 report['original_unknown']=c.execute("SELECT count(*) AS n FROM research.classifications WHERE classification_status='unknown'").fetchone()['n'];assert report['original_unknown']==15582
 report['original_outside']=c.execute("SELECT count(*) AS n FROM research.classifications WHERE classification_status='outside_scope_suspect'").fetchone()['n'];assert report['original_outside']==1180
 hook=c.execute('SELECT source_groups FROM research.tiktok_products WHERE product_id=%s',['1731933502087596670']).fetchone()
 assert 'nha_bep' in hook['source_groups']
 assert research_db.products('nha_bep',q='Combo 20 móc inox dán tường')['total']==0
 assert research_db.products('nha_cua',q='Combo 20 móc inox dán tường')['total']>0
 report['source_vs_classified_regression']='PASS'
report['status']='PASS'
Path('validation/research/scope-regression.json').write_text(json.dumps(report,ensure_ascii=False,indent=2))
print(json.dumps(report,ensure_ascii=False,indent=2))
