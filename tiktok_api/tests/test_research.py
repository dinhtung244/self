"""Research security plus optional PostgreSQL integration over the real local dataset."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import psycopg

import research_db as db
from import_research import prepare, import_data, cluster_id
import web_app

ROOT = Path(__file__).resolve().parents[1]
AUTH_ENV = {'DEMO_USERNAME': 'research-test', 'DEMO_PASSWORD': 'research-test-password'}
AUTH = ('research-test', 'research-test-password')


class ResearchSecurityTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, AUTH_ENV | {'DATABASE_URL': ''}); self.env.start()
        self.client = TestClient(web_app.app)

    def tearDown(self):
        self.client.close(); self.env.stop()

    def test_page_assets_and_every_api_require_auth(self):
        for url in ('/research', '/assets/research.js', '/assets/research.css',
                    '/api/research/categories', '/api/research/products?category=nha_bep',
                    '/api/research/products/123/ads'):
            self.assertEqual(self.client.get(url).status_code, 401, url)

    def test_missing_database_is_clear_and_old_page_still_works(self):
        result = self.client.get('/api/research/categories', auth=AUTH)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json()['detail']['code'], 'RESEARCH_DATABASE_NOT_CONFIGURED')
        self.assertEqual(self.client.get('/', auth=AUTH).status_code, 200)
        self.assertEqual(self.client.get('/research', auth=AUTH).status_code, 200)

    def test_pagination_and_filters_validated_before_query(self):
        bad = ['category=other', 'category=tui&page_size=51', 'category=tui&page=0',
               'category=tui&min_price=-1', 'category=tui&min_price=NaN',
               'category=tui&min_price=Infinity', 'category=tui&min_price=2&max_price=1',
               'category=tui&sort=sql_injection']
        with patch('research_db.products') as query:
            for params in bad:
                self.assertEqual(self.client.get('/api/research/products?' + params, auth=AUTH).status_code, 422, params)
            query.assert_not_called()
        self.assertEqual(self.client.get('/api/research/products/123/ads?page_size=21', auth=AUTH).status_code, 422)

    def test_database_error_never_exposes_connection_credentials(self):
        with patch('research_db.categories', side_effect=psycopg.OperationalError('postgresql://user:secret@host/db')):
            result = self.client.get('/api/research/categories', auth=AUTH)
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('secret', result.text); self.assertNotIn('postgresql:', result.text)

    def test_media_policy_scoped_to_new_page_and_no_inline_scripts(self):
        old = self.client.get('/', auth=AUTH)
        new = self.client.get('/research', auth=AUTH)
        self.assertIn("img-src 'none'", old.headers['content-security-policy'])
        self.assertIn('https://*.fbcdn.net', new.headers['content-security-policy'])
        self.assertNotIn('unsafe-inline', new.headers['content-security-policy'])
        self.assertIn('/assets/research.js', new.text)

    def test_normalize_search_and_cluster_identity(self):
        self.assertEqual(db.search_text('  NỒI   ĐIỆN '), 'noi dien')
        self.assertEqual(cluster_id('tui', 'a'), cluster_id('tui', 'a'))
        self.assertNotEqual(cluster_id('tui', 'a'), cluster_id('nha_bep', 'a'))


@unittest.skipUnless(os.getenv('RESEARCH_TEST_DATABASE_URL') and
                     (ROOT / 'scan_tiktok/research_prepared/ads.jsonl').exists(),
                     'Requires a disposable PostgreSQL database and the actual local scan_tiktok dataset.')
class ResearchRealDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = patch.dict(os.environ, AUTH_ENV | {'DATABASE_URL': os.environ['RESEARCH_TEST_DATABASE_URL']})
        cls.env.start()
        cls.data = prepare(ROOT / 'scan_tiktok')
        cls.counts = import_data(cls.data)
        cls.client = TestClient(web_app.app)

    @classmethod
    def tearDownClass(cls):
        cls.client.close(); cls.env.stop()

    def test_import_is_idempotent_and_foreign_keys_are_intact(self):
        self.assertEqual(import_data(self.data), self.counts)
        tables = {'tiktok_products': 'products', 'facebook_ads': 'ads', 'product_clusters': 'clusters',
                  'product_cluster_members': 'cluster_memberships', 'product_ad_matches': 'matches',
                  'tiktok_product_categories': 'category_memberships'}
        with db.reader() as conn:
            for table, key in tables.items():
                count = conn.execute(f'SELECT count(*) AS n FROM research.{table}').fetchone()['n']
                self.assertEqual(count, self.counts[key])
        self.assertEqual(self.counts['products'], 1706)
        self.assertEqual(self.counts['matches'], 24307)

    def test_complete_authenticated_flow_no_provider_calls(self):
        with patch('web_app.WebProviders') as providers, patch('web_app.run') as run:
            categories = self.client.get('/api/research/categories', auth=AUTH).json()['items']
            self.assertEqual({r['category_id'] for r in categories}, set(db.CATEGORIES))
            for category in categories:
                listing = self.client.get('/api/research/products', params={'category': category['category_id']}, auth=AUTH)
                self.assertEqual(listing.status_code, 200)
                data = listing.json(); self.assertEqual(data['total'], category['product_count'])
                self.assertLessEqual(len(data['items']), 20)
                sold = [r['sold_count'] for r in data['items']]
                self.assertEqual(sold, sorted(sold, reverse=True))
                product = next((r for r in data['items'] if r['candidate_ad_count']), None)
                self.assertIsNotNone(product)
                response = self.client.get(f"/api/research/products/{product['product_id']}/ads", auth=AUTH)
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertEqual(result['total'], product['candidate_ad_count'])
                self.assertFalse(result['matching_verified'])
                values = [r['semantic_score'] for r in result['items'] if r['semantic_score'] is not None]
                self.assertEqual(values, sorted(values, reverse=True))
                self.assertEqual(len({r['ad_id'] for r in result['items']}), len(result['items']))
            providers.assert_not_called(); run.assert_not_called()

    def test_products_without_cluster_or_matches_are_visible(self):
        with db.reader() as conn:
            unclustered = conn.execute('''SELECT p.product_id,p.title,pc.category_id FROM research.tiktok_products p
                JOIN research.tiktok_product_categories pc USING(product_id)
                WHERE NOT EXISTS (SELECT 1 FROM research.product_cluster_members cm WHERE cm.product_id=p.product_id) LIMIT 1''').fetchone()
            without_ads = conn.execute('''SELECT cm.product_id FROM research.product_cluster_members cm
                WHERE NOT EXISTS (SELECT 1 FROM research.product_ad_matches m WHERE m.cluster_id=cm.cluster_id) LIMIT 1''').fetchone()
        data = db.products(unclustered['category_id'], q=unclustered['title'])
        self.assertIn(unclustered['product_id'], [r['product_id'] for r in data['items']])
        self.assertEqual(db.ads(unclustered['product_id'])['total'], 0)
        self.assertEqual(db.ads(without_ads['product_id'])['total'], 0)

    def test_product_card_evidence_is_the_exact_matched_card(self):
        with db.reader() as conn:
            row = conn.execute('''SELECT m.evidence,a.creatives,cm.product_id FROM research.product_ad_matches m
                JOIN research.facebook_ads a USING(ad_id) JOIN research.product_cluster_members cm USING(cluster_id)
                WHERE m.evidence ? 'matched_creative' LIMIT 1''').fetchone()
        evidence = row['evidence']
        self.assertEqual(evidence['matched_creative'], row['creatives'][evidence['matched_creative_index']])
        self.assertTrue(evidence['semantic_evidence_text'])

    def test_search_accent_price_sort_and_pagination(self):
        accented = db.products('nha_bep', q='bình giữ nhiệt')
        plain = db.products('nha_bep', q='binh giu nhiet')
        self.assertGreater(accented['total'], 0)
        self.assertEqual(accented, plain)
        data = db.products('nha_bep', min_price=50000, max_price=200000, sort='price_asc')
        prices = [r['price_vnd'] for r in data['items']]
        self.assertEqual(prices, sorted(prices)); self.assertTrue(all(50000 <= x <= 200000 for x in prices))
        second = db.products('nha_bep', page=2)
        first = db.products('nha_bep')
        self.assertFalse({r['product_id'] for r in first['items']} & {r['product_id'] for r in second['items']})
        self.assertEqual(db.products('nha_bep', q="%' OR 1=1 --")['total'], 0)

    def test_ads_pagination_ties_and_null_score_last(self):
        with db.reader() as conn:
            row = conn.execute('''SELECT cm.product_id FROM research.product_cluster_members cm
                JOIN research.product_ad_matches m USING(cluster_id) WHERE m.semantic_score IS NULL LIMIT 1''').fetchone()
        all_rows = []
        first = db.ads(row['product_id'], page_size=20)
        for page in range(1, first['total_pages'] + 1):
            all_rows.extend(db.ads(row['product_id'], page=page, page_size=20)['items'])
        self.assertEqual(len({r['ad_id'] for r in all_rows}), len(all_rows))
        expected = sorted(all_rows, key=lambda r: (r['semantic_score'] is None, -(r['semantic_score'] or 0),
                                                   r['fuzzy_score'] is None, -(r['fuzzy_score'] or 0), r['ad_id']))
        self.assertEqual([r['ad_id'] for r in all_rows], [r['ad_id'] for r in expected])
        self.assertIsNone(all_rows[-1]['semantic_score'])

    def test_readonly_transaction_and_unknown_product(self):
        with self.assertRaises(psycopg.errors.ReadOnlySqlTransaction):
            with db.reader() as conn:
                conn.execute('DELETE FROM research.categories')
        self.assertEqual(self.client.get('/api/research/products/000000000000000000/ads', auth=AUTH).status_code, 404)


if __name__ == '__main__':
    unittest.main()
