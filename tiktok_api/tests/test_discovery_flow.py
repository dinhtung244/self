import json
from pathlib import Path
import unittest

from discovery_flow import classify, discover, forbidden_positive, cached_product, prefilter


ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / 'config.discovery.json').read_text())


class DiscoveryFlowTests(unittest.TestCase):
    @unittest.skipUnless((ROOT/'validation/2026-12-10-sitemap/sampling-plan.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_local_discovery_is_distinct_and_bounded(self):
        found = discover(['kem đánh răng', 'KEM DANH RANG'])
        self.assertEqual(len(found), 14)
        self.assertEqual(len({x['product_id'] for x in found}), 14)
        self.assertTrue(all(x['source_url'].startswith('https://shop.tiktok.com/vn/pdp/') for x in found))

    @unittest.skipUnless((ROOT/'output/1737487989633615526/product.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_real_saved_non_toothpaste_pdp_is_rejected(self):
        path = ROOT / 'output/1737487989633615526/product.json'
        product = json.loads(path.read_text())
        status, reasons = classify(product, CONFIG)
        self.assertEqual(status, 'REJECTED')
        self.assertIn('loại sản phẩm', reasons[0])

    def test_missing_ingredients_remain_unknown_and_negation_is_not_positive(self):
        product = {'status':'success', 'name':'Kem đánh răng X',
                   'description':'Không chứa SLS và paraben.', 'specifications':[{'name':'Brand','value':'X'}]}
        self.assertFalse(forbidden_positive(product['description'], 'SLS'))
        self.assertEqual(classify(product, {**CONFIG, 'filter_mode':'strict_ingredient'})[0], 'UNKNOWN')
        self.assertEqual(classify(product, CONFIG)[0], 'MATCH')

    def test_negation_does_not_hide_later_positive_clause(self):
        self.assertFalse(forbidden_positive('Không chứa SLS và paraben', 'paraben'))
        self.assertTrue(forbidden_positive('Không chứa SLS, có paraben', 'paraben'))

    @unittest.skipUnless((ROOT/'validation/2026-12-10-discovery-flow/live/pdp/1731460377671863292/product.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_real_saved_toothpaste_screening_and_strict(self):
        pid = '1731460377671863292'
        product, path = cached_product(pid)
        self.assertIsNotNone(path)
        self.assertEqual(classify(product, CONFIG)[0], 'MATCH')
        self.assertEqual(classify(product, {**CONFIG, 'filter_mode':'strict_ingredient'})[0], 'UNKNOWN')

    @unittest.skipUnless((ROOT/'validation/2026-12-10-sitemap/sampling-plan.json').exists(), 'Local raw dataset is intentionally not committed; see tests/README.md')
    def test_prefilter_reason_is_slug_only(self):
        found = discover(['kem đánh răng'])
        colgate = next(x for x in found if x['product_id']=='1731251942967116898')
        self.assertIn('Slug', prefilter(colgate, CONFIG)[0])


if __name__ == '__main__':
    unittest.main()
