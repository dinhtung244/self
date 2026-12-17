"""Offline tests only: replay captured TikTok responses; never contact providers."""
import contextlib
import copy
from decimal import Decimal
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'scan_tiktok'
SCRIPT = DATA / 'scan_tiktok_categories_v4.py'


@unittest.skipUnless(SCRIPT.exists() and (DATA / 'tiktok_products/raw/nha_bep_01_p03.json').exists(),
                     'Requires the local crawler and real captured TikTok dataset.')
class CategoryScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('category_scan', SCRIPT)
        cls.scan = importlib.util.module_from_spec(spec); spec.loader.exec_module(cls.scan)
        cls.legacy = json.loads((DATA / 'tiktok_products/category_keywords.json').read_text())
        if not all(isinstance(v,str) for v in cls.legacy.values()) or len(cls.legacy)!=21:
            raise unittest.SkipTest('Legacy 21-keyword snapshot has been replaced by a newer user checkpoint.')
        cls.mapping = json.loads((DATA / 'category_keywords_generated.json').read_text())
        cls.roots = cls.scan.roots_from(json.loads((DATA / 'category_discovery/categories.json').read_text()))
        cls.pages = [json.loads((DATA / f'tiktok_products/raw/nha_bep_01_p{i:02d}.json').read_text()) for i in range(1, 4)]

    def setUp(self):
        self.no_network = patch.object(self.scan, 'urlopen', side_effect=AssertionError('No API calls allowed in tests'))
        self.no_network.start()

    def tearDown(self):
        self.no_network.stop()

    def plan(self, mapping):
        return self.scan.apply_keywords(self.scan.discover(self.roots), mapping)

    def collect(self, output, **kwargs):
        plan = kwargs.pop('plan', {'nha_bep': [self.plan(self.legacy)['nha_bep'][0]]})
        with contextlib.redirect_stdout(io.StringIO()):
            return self.scan.collect('not-a-live-key', output, 3, plan, 'VN', delay=0, **kwargs)

    def test_exact_24_keywords_old_21_unchanged_new_group_and_source_id(self):
        old_plan = self.plan(self.legacy); plan = self.plan(self.mapping)
        old = {(g, s['category_id'], s['keyword']) for g, rows in old_plan.items() for s in rows}
        new = {(g, s['category_id'], s['keyword']) for g, rows in plan.items() for s in rows}
        self.assertEqual(len(old), 21); self.assertEqual(len(new), 24); self.assertTrue(old <= new)
        added = new - old
        self.assertEqual({(g, cid) for g, cid, _ in added}, {('tui_treo', '851848')})
        self.assertEqual({s['keyword'] for s in plan['tui_treo']},
                         {'túi treo đựng đồ', 'túi vải treo tường', 'túi treo nhiều ngăn'})
        self.assertEqual(set(self.mapping), set(self.legacy))
        for cid, kw in self.legacy.items():
            if cid != '851848': self.assertEqual(self.mapping[cid], kw)

    def test_legacy_string_mapping_and_input_validation(self):
        self.assertEqual(sum(map(len, self.plan(self.legacy).values())), 21)
        for bad in ([], [{'keyword': 'ok', 'group': '../escape'}], [''], [None]):
            cfg = dict(self.legacy); cfg['851848'] = bad
            with self.assertRaises(ValueError): self.plan(cfg)

    def test_two_request_budget_then_resume_reserves_only_one_more(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp); calls = []
            def fetch(key, body):
                calls.append(copy.deepcopy(body)); return self.pages[len(calls) - 1]
            first = self.collect(output, fetch=fetch, exhaust=True, max_requests=1000,
                                 budget_usd=Decimal('.002'), request_cost_usd=Decimal('.001'))
            self.assertEqual(len(calls), 2); self.assertEqual(first['nominal_reserved_usd'], '0.002')
            self.assertEqual(first['stop_reason'], 'request_budget_exhausted')
            ids_before = {r['product_id'] for r in json.loads((output / 'all_products.json').read_text())}
            second = self.collect(output, fetch=fetch, resume=True, exhaust=True, max_requests=1000,
                                  budget_usd=Decimal('.003'), request_cost_usd=Decimal('.001'))
            self.assertEqual(len(calls), 3); self.assertEqual(second['requests_attempted'], 1)
            self.assertEqual(second['cache_hits'], 2); self.assertEqual(second['requests_attempted_total'], 3)
            self.assertEqual(second['nominal_reserved_usd'], '0.003')
            rows = json.loads((output / 'all_products.json').read_text())
            self.assertTrue(ids_before <= {r['product_id'] for r in rows})
            for row in rows:
                sources = [json.dumps(s, sort_keys=True) for s in row['sources']]
                self.assertEqual(len(sources), len(set(sources)))

    def test_legacy_resume_preserves_all_saved_products_and_request_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'scan'
            shutil.copytree(DATA / 'tiktok_products', output)
            previous_plan = json.loads((output / 'seed_plan.json').read_text())
            rows_before = json.loads((output / 'all_products.json').read_text())
            def forbidden(*args): raise AssertionError('Legacy pages must be reused; no requests at cap')
            summary = self.collect(output, plan=self.plan(self.mapping), fetch=forbidden, resume=True,
                                   previous_plan=previous_plan, max_requests=63,
                                   budget_usd=Decimal('1'), request_cost_usd=Decimal('.001'))
            self.assertEqual(summary['requests_attempted'], 0)
            self.assertEqual(summary['requests_attempted_total'], 63)
            self.assertEqual(summary['cache_hits'], 63)
            self.assertEqual(summary['unique_listings_total'], len(rows_before))
            again = self.collect(output, plan=self.plan(self.mapping), fetch=forbidden, resume=True,
                                 max_requests=63, budget_usd=Decimal('1'), request_cost_usd=Decimal('.001'))
            self.assertEqual(again['requests_attempted_total'], 63)

    def test_failed_attempt_counts_and_429_stops_without_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            def rejected(*args):
                calls.append(1); raise HTTPError('https://provider.invalid', 429, 'rate limited', {}, None)
            summary = self.collect(Path(tmp), fetch=rejected, exhaust=True,
                                   max_requests=10, budget_usd=Decimal('1'), request_cost_usd=Decimal('.001'))
            self.assertEqual(len(calls), 1); self.assertEqual(summary['nominal_reserved_usd'], '0.001')
            again = self.collect(Path(tmp), fetch=rejected, resume=True, exhaust=True,
                                 max_requests=1, budget_usd=Decimal('1'), request_cost_usd=Decimal('.001'))
            self.assertEqual(len(calls), 1); self.assertEqual(again['requests_attempted_total'], 1)

    def test_new_business_group_retains_source_category(self):
        plan = self.plan(self.mapping)
        with tempfile.TemporaryDirectory() as tmp:
            self.collect(Path(tmp), plan={'tui_treo': plan['tui_treo'][:1]},
                         fetch=lambda *_: self.pages[0], max_requests=1)
            rows = json.loads((Path(tmp) / 'tui_treo.json').read_text())
            self.assertTrue(rows)
            self.assertTrue(all(s['source_category_id'] == '851848' and s['group'] == 'tui_treo'
                                for r in rows for s in r['sources']))

    def test_exhaust_uses_terminal_flag_not_page_limit(self):
        # Terminal flag is varied only in this unit test, not reported as a live result.
        final = copy.deepcopy(self.pages[0]); final['outputs'][0]['data']['data']['has_more'] = False
        with tempfile.TemporaryDirectory() as tmp:
            summary = self.collect(Path(tmp), fetch=lambda *_: final, exhaust=True, max_requests=10)
            self.assertEqual(summary['requests_attempted'], 1); self.assertFalse(summary['errors'])


if __name__ == '__main__':
    unittest.main()
