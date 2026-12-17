import json
from pathlib import Path
import unittest
from api_flow import merge, decide, detail_record, search_record, content

ROOT=Path(__file__).resolve().parents[1]
class ApiFlowTests(unittest.TestCase):
    @unittest.skipUnless((ROOT/'validation/api-providers/searchapi/details/1739095069469279453.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_real_price_conflict_does_not_force_unknown(self):
        base=ROOT/'validation/api-providers'
        s=next(x for x in json.loads((base/'sandbase/search/live-01.json').read_text())['output'][0]['data']['data']['products'] if x['product_id']=='1739095069469279453')
        d=json.loads((base/'searchapi/details/1739095069469279453.json').read_text())['response']['product']
        m,e,c=merge(search_record(s,'search','kem đánh răng'),detail_record(d,'detail'))
        cfg=json.loads((ROOT/'config.api.json').read_text())
        self.assertEqual(decide(m,cfg,c,True)[0],'MATCH')
        self.assertTrue(e['price'])

    @unittest.skipUnless((ROOT/'validation/api-providers/searchapi/details/1735082578176018251.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_old_strict_match_is_not_full_ingredient_evidence(self):
        p=ROOT/'validation/api-providers/searchapi/details/1735082578176018251.json'
        d=json.loads(p.read_text())['response']['product'];m=detail_record(d,'detail')
        cfg=json.loads((ROOT/'config.api.json').read_text());cfg['filter_mode']='strict_ingredient'
        self.assertEqual(decide(m,cfg,[],True)[0],'UNKNOWN')

    def test_id_mismatch_and_null_preservation(self):
        with self.assertRaises(ValueError):merge({'product_id':'1'},{'product_id':'2'})
        s={'product_id':'1','brand':'Known','source':'search'}
        m,e,c=merge(s,{'product_id':'1','brand':None,'source':'detail'})
        self.assertEqual(m['brand'],'Known')
        self.assertEqual(e['brand'][0]['source'],'search')

    def test_same_listing_url_variants_not_conflict(self):
        s={'product_id':'123','url':'https://shop.tiktok.com/vn/pdp/a/123','source':'search'}
        m,e,c=merge(s,{'product_id':'123','url':'https://shop.tiktok.com/vn/pdp/123','source':'detail'})
        self.assertFalse(c)

if __name__=='__main__':unittest.main()

class ApiPaginationTests(unittest.TestCase):
    @unittest.skipUnless((ROOT/'validation/2026-12-10-sitemap/sampling-plan.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_real_saved_page_two_without_network(self):
        import tempfile,contextlib,io
        from unittest.mock import patch
        from api_flow import run
        cfg=json.loads((ROOT/'config.api.json').read_text());cfg['max_pages_per_keyword']=2
        with tempfile.TemporaryDirectory() as out, patch('httpx.Client.get',side_effect=AssertionError('Offline must not request network')),contextlib.redirect_stdout(io.StringIO()):
            run(cfg,Path(out),offline=True)
            diag=json.loads((Path(out)/'diagnostics.json').read_text())
            self.assertEqual(diag['cached_search_pages'],3)
            self.assertEqual(diag['found_records'],85)
            self.assertEqual(diag['unique_products'],83)

class ApiEvidenceTests(unittest.TestCase):
    def test_labels_preserve_verbatim_and_scope(self):
        from api_flow import description_labels
        text='Thương hiệu: ABC\nThành phần chính: Bạc hà\nƯu tiên thành phần: Tự nhiên\nThành phần đầy đủ: Aqua, X'
        labels=description_labels(text,'real-source-shape-unit-test')
        self.assertEqual(len(labels),3)
        self.assertEqual(labels[1]['scope'],'partial')
        self.assertEqual(labels[2]['scope'],'complete_claim')
        self.assertEqual(labels[1]['verbatim'],'Thành phần chính: Bạc hà')
    def test_keyword_round_robin_and_reason_codes(self):
        from api_flow import detail_order,reason_code
        records=[{'keyword':'a','product_id':'1'},{'keyword':'a','product_id':'2'},{'keyword':'b','product_id':'3'}]
        self.assertEqual([x['product_id'] for x in detail_order(records,['a','b'])],['1','3','2'])
        self.assertEqual(reason_code('UNKNOWN',{},[],False),'PENDING_DETAIL')
        self.assertEqual(reason_code('UNKNOWN',{},[],True),'MISSING_DESCRIPTION')
        self.assertEqual(reason_code('UNKNOWN',{'description':'text'},[],True),'INSUFFICIENT_INGREDIENT_DATA')
        self.assertEqual(reason_code('UNKNOWN',{},[{'affects_filter':True}],True),'DATA_CONFLICT')

class RealIngredientRegressionTests(unittest.TestCase):
    def cached(self,pid):
        return json.loads((ROOT/'output/api-cache'/f'{pid}.json').read_text())['response']['product']
    @unittest.skipUnless((ROOT/'output/api-cache/1729619850090941130.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_nguyen_xuan_full_multiline_section(self):
        from api_flow import description_labels
        data=self.cached('1729619850090941130');labels=description_labels(data['description'],'captured-detail')
        full=next(x for x in labels if x['scope']=='complete_claim')
        self.assertIn('Water, Sodium laureth sulfate',full['value'])
        self.assertNotIn('2. Công dụng',full['value'])
        self.assertFalse(full['independently_verified'])
    @unittest.skipUnless((ROOT/'output/api-cache/1729934676298991881.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_nam_nung_partial_multiline_and_negation(self):
        from api_flow import description_labels,decide,detail_record
        data=self.cached('1729934676298991881');labels=description_labels(data['description'],'captured-detail')
        partial=next(x for x in labels if x['scope']=='partial')
        self.assertIn('Bồ kết:',partial['value']);self.assertIn('Bưởi:',partial['value'])
        self.assertNotIn('CÔNG DỤNG CHÍNH',partial['value'])
        cfg=json.loads((ROOT/'config.api.fresh.json').read_text())
        self.assertEqual(decide(detail_record(data,'cached'),cfg,[],True)[0],'MATCH')
    @unittest.skipUnless((ROOT/'validation/api-demo/parser-fix/before/fresh/unknown_products.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_yomani_pronunciation_is_same_not_fuzzy(self):
        from api_flow import same
        self.assertTrue(same('brand','YOMANI [yo ma ni]','Yomani'))
        self.assertFalse(same('brand','YOMANI [premium]','Yomani'))
        self.assertFalse(same('brand','Yomani Plus','Yomani'))
        before=ROOT/'validation/api-demo/parser-fix/before/fresh/unknown_products.json'
        old=next(x for x in json.loads(before.read_text()) if x['product_id']=='1734209437829924500')
        search={'product_id':old['product_id'],'brand':old['product']['brand'],'source':str(before)}
        merged,evidence,conflicts=merge(search,detail_record(self.cached(old['product_id']),'cached-detail'))
        self.assertFalse(any(x['field']=='brand' for x in conflicts))
        self.assertTrue(any(x.get('value')=='Yomani' for x in evidence['brand']))
    @unittest.skipUnless((ROOT/'output/api-cache/1729619850090941130.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_sls_sles_aliases_are_distinct(self):
        from api_flow import decide
        data=self.cached('1729619850090941130');product=detail_record(data,'cached')
        cfg=json.loads((ROOT/'config.api.fresh.json').read_text())
        self.assertEqual(decide(product,{**cfg,'exclude_keywords':['SLS']},[],True)[0],'MATCH')
        self.assertEqual(decide(product,{**cfg,'exclude_keywords':['SLES']},[],True)[0],'REJECTED')
        self.assertEqual(decide(product,{**cfg,'exclude_keywords':['Sodium Laureth Sulfate']},[],True)[0],'REJECTED')
