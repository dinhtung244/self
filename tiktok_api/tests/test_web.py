"""Security/runtime tests; real captured product payloads for the web wrapper."""
import base64
import csv
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
import httpx

import web_app
from web_safety import DemoError,LocalLease,RedisLease
from web_providers import WebProviders

ROOT=Path(__file__).resolve().parents[1]
ENV={'DEMO_USERNAME':'tester','DEMO_PASSWORD':'test-password-strong','DEMO_MAX_SEARCH_REQUESTS':'10','DEMO_MAX_DETAIL_REQUESTS':'20','DEMO_MAX_TOTAL_DETAIL_REQUESTS':'20'}

class WebTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,ENV);self.env.start()
        self.client=TestClient(web_app.app);self.auth=('tester','test-password-strong')
    def tearDown(self):self.client.close();self.env.stop()
    def test_all_routes_require_auth_including_backend_and_assets(self):
        for path in ('/','/assets/app.js','/assets/style.css','/docs','/api/run'):
            res=self.client.post(path,json={}) if path=='/api/run' else self.client.get(path)
            self.assertEqual(res.status_code,401,path)
    def test_auth_fails_closed_and_origin_is_checked(self):
        with patch.dict(os.environ,{'DEMO_PASSWORD':''}):self.assertEqual(self.client.get('/').status_code,503)
        r=self.client.post('/api/run',auth=self.auth,headers={'Origin':'https://attacker.invalid'},json={})
        self.assertEqual(r.status_code,403)
    def test_server_enforces_caps_and_no_user_provider_urls_or_keys(self):
        for body in ({'search_keywords':['abc'],'max_detail_requests':6},{'search_keywords':['abc'],'max_pages_per_keyword':3},{'search_keywords':['a','b'],'max_pages_per_keyword':2},{'search_keywords':['abc'],'api_key':'injected'}):
            with patch('web_app.lease') as lock:
                r=self.client.post('/api/run',auth=self.auth,json=body)
                self.assertEqual(r.status_code,422)
                lock.assert_not_called()
    def test_vercel_cannot_run_without_shared_lock(self):
        with patch.dict(os.environ,{'VERCEL':'1','UPSTASH_REDIS_REST_URL':'','UPSTASH_REDIS_REST_TOKEN':''}):
            r=self.client.post('/api/run',auth=self.auth,json={'search_keywords':['abc']})
            self.assertEqual(r.status_code,503);self.assertEqual(r.json()['error'],'SHARED_LOCK_NOT_CONFIGURED')
    def test_local_lock_and_budget_persist_across_instances(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'DEMO_LOCAL_STATE_DIR':tmp,'DEMO_MAX_TOTAL_DETAIL_REQUESTS':'5'}):
            with LocalLease({'search':2,'detail':5,'total_detail':5}):
                with self.assertRaisesRegex(DemoError,'RUN_BUSY'):
                    with LocalLease({'search':0,'detail':0,'total_detail':0}):pass
            with self.assertRaisesRegex(DemoError,'APP_BUDGET_EXHAUSTED'):
                with LocalLease({'search':0,'detail':1,'total_detail':1}):pass
    def test_redis_lock_has_atomic_reservation_and_owner_release(self):
        with patch.dict(os.environ,{'UPSTASH_REDIS_REST_URL':'https://redis.invalid','UPSTASH_REDIS_REST_TOKEN':'secret'}):
            guard=RedisLease({'search':2,'detail':5,'total_detail':5})
            with patch.object(guard,'command',side_effect=['OK',guard.owner,1]) as command:
                with guard:guard.check()
                self.assertEqual(command.call_args_list[0].args[0][0],'EVAL')
                self.assertIn('redis.call',command.call_args_list[0].args[0][1])
    @unittest.skipUnless((ROOT/'validation/api-demo/parser-fix/screening/matched_products.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_real_cached_result_can_stream_and_csv_is_safe(self):
        actual=json.loads((ROOT/'validation/api-demo/parser-fix/screening/matched_products.json').read_text())
        def cached_run(cfg,folder,**kwargs):
            self.assertFalse(kwargs['legacy_cache'])
            for kind,data in [('matched',actual),('rejected',[]),('unknown',[])]:
                (folder/f'{kind}_products.json').write_text(json.dumps(data))
            return {'unique_products':len(actual),'cached_details':len(actual),'new_detail_requests':0,'new_search_requests':0,'counts':{'MATCH':len(actual),'REJECTED':0,'UNKNOWN':0}}
        class Lease:
            def __enter__(self):return self
            def __exit__(self,*_):pass
        with patch('web_app.lease',return_value=Lease()),patch('web_app.WebProviders'),patch('web_app.run',side_effect=cached_run):
            r=self.client.post('/api/run',auth=self.auth,json={'search_keywords':['dầu gội thảo dược']})
            events=[json.loads(x[6:]) for x in r.text.splitlines() if x.startswith('data: ')]
            result=next(x for x in events if x['type']=='result')
            self.assertEqual(len(result['products']),5)
            self.assertEqual(len(list(csv.reader(io.StringIO(result['csv'])))),6)
            self.assertNotIn(str(ROOT),r.text)
    def test_errors_never_expose_exception_credentials(self):
        class Lease:
            def __enter__(self):return self
            def __exit__(self,*_):pass
        with patch('web_app.lease',return_value=Lease()),patch('web_app.WebProviders',side_effect=RuntimeError('api_key=never-leak')):
            r=self.client.post('/api/run',auth=self.auth,json={'search_keywords':['new']})
            self.assertNotIn('never-leak',r.text);self.assertIn('PROVIDER_ERROR',r.text)
    def test_csv_formula_cells_are_escaped(self):
        row={'product_id':'1','product':{'name':'=HYPERLINK("https://evil")'},'classification':'MATCH','reasons':[],'data_source':{}}
        text=web_app.csv_data([row]);self.assertIn("'=HYPERLINK",text)

if __name__=='__main__':unittest.main()

class RedisLuaTests(unittest.TestCase):
    def test_actual_lua_serialization_budget_and_owner_guard(self):
        try:
            import fakeredis
        except ImportError:
            self.skipTest('Install requirements-dev.txt to execute Redis Lua tests')
        redis=fakeredis.FakeStrictRedis(decode_responses=True)
        environment={'UPSTASH_REDIS_REST_URL':'https://redis.invalid','UPSTASH_REDIS_REST_TOKEN':'secret','DEMO_MAX_TOTAL_DETAIL_REQUESTS':'5'}
        with patch.dict(os.environ,environment):
            first=RedisLease({'search':1,'detail':5,'total_detail':5})
            second=RedisLease({'search':1,'detail':1,'total_detail':1})
            with patch.object(RedisLease,'command',lambda self,args:redis.execute_command(*args)):
                first.__enter__()
                self.assertGreater(redis.ttl(first.keys[0]),0)
                with self.assertRaisesRegex(DemoError,'RUN_BUSY'):second.__enter__()
                first.check();first.__exit__(None,None,None)
                with self.assertRaisesRegex(DemoError,'APP_BUDGET_EXHAUSTED'):second.__enter__()
                self.assertEqual(redis.get(first.keys[3]),'5')
                redis.set(first.keys[0],'other-owner')
                first.__exit__(None,None,None)
                self.assertEqual(redis.get(first.keys[0]),'other-owner')
