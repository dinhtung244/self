"""Regression tests use captured real VN PDPs, not generated product data."""
import copy
import json
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from scraper import (ScrapeError, check_access, embedded_data, normalize,
                     product_id, request_page, validate_url, scrape)

FIXTURES = Path(__file__).parent / 'fixtures'


def html(raw):
    return '<script id="__MODERN_ROUTER_DATA__" type="application/json">' + json.dumps(raw) + '</script>'


class ScraperTests(unittest.TestCase):
    def test_no_download_images_keeps_urls_without_media_requests(self):
        pid = '1730616254630693229'
        seen = []
        def handler(request):
            seen.append(str(request.url))
            if request.url.host == 'www.tiktok.com':
                return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
            self.fail('No image or extra PDP request expected')
        client_class = httpx.Client
        def client(**kwargs):
            return client_class(transport=httpx.MockTransport(handler), **kwargs)
        with tempfile.TemporaryDirectory() as output, patch('scraper.httpx.Client', side_effect=client), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scrape(f'https://www.tiktok.com/view/product/{pid}', output,
                                    download_images_enabled=False), 0)
            folder = Path(output)/pid
            p = json.loads((folder/'product.json').read_text())
            d = json.loads((folder/'diagnostics.json').read_text())
            self.assertTrue(p['images'])
            self.assertIsNone(p['downloaded_images'])
            self.assertFalse((folder/'images').exists())
            self.assertEqual(d['httpx_request_count'], 1)
            self.assertEqual(d['image_request_count'], 0)
            self.assertEqual(len(seen), 1)

    def run_scrape(self, handler, url, output):
        client_class = httpx.Client
        # Only network transport and delay are substituted; production parser,
        # routing, downloader and writer all run against captured real fixtures.
        def client(**kwargs):
            return client_class(transport=httpx.MockTransport(handler), **kwargs)
        with patch('scraper.httpx.Client', side_effect=client), patch('scraper.time.sleep'), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return scrape(url, output)

    def test_penguin_short_share_never_requests_pdp_when_response_complete(self):
        pid = '1730616254630693229'
        seen = []
        def handler(request):
            seen.append(str(request.url))
            if request.url.host == 'vt.tiktok.com':
                return httpx.Response(301, headers={'location': f'https://www.tiktok.com/view/product/{pid}'})
            if request.url.host == 'www.tiktok.com':
                return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
            if request.url.host == 'shop.tiktok.com':
                self.fail('Complete Penguin share HTML must not trigger a PDP request')
            return httpx.Response(200, content=(FIXTURES/'captured-image.webp').read_bytes(),
                                  headers={'content-type': 'image/webp'})
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, 'https://vt.tiktok.com/penguin/', output), 0)
            folder = Path(output)/pid
            p = json.loads((folder/'product.json').read_text())
            d = json.loads((folder/'diagnostics.json').read_text())
            self.assertEqual(p['product_id'], pid)
            self.assertEqual(p['price_current'], '114.000₫')
            self.assertIn('Cốc sứ Vô Tri', p['name'])
            self.assertEqual(len(p['skus']), 16)
            self.assertTrue(p['description'])
            self.assertEqual(d['page_request_count'], 2)
            self.assertEqual(d['httpx_request_count'], len(seen))
            self.assertEqual(d['image_request_count'], len(p['downloaded_images']))
            self.assertFalse((folder/'pdp.html').exists())
            # Equal downloaded bytes have a single canonical content identity.
            self.assertIsNone(p['downloaded_images'][0]['duplicate_of'])
            self.assertTrue(all(i['duplicate_of'] == 'images/001.webp' for i in p['downloaded_images'][1:]))

    def test_share_without_product_json_requests_pdp_once(self):
        pid = '1730616254630693229'
        seen = []
        def handler(request):
            seen.append(str(request.url))
            if request.url.host == 'www.tiktok.com':
                return httpx.Response(200, text='<html>Open product</html>')
            if request.url.host == 'shop.tiktok.com':
                return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
            return httpx.Response(200, content=(FIXTURES/'captured-image.webp').read_bytes(),
                                  headers={'content-type':'image/webp'})
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, f'https://www.tiktok.com/view/product/{pid}', output), 0)
            self.assertEqual(sum('shop.tiktok.com' in u for u in seen), 1)
            d = json.loads((Path(output)/pid/'diagnostics.json').read_text())
            self.assertEqual(d['page_request_count'], 2)
            self.assertEqual(d['requests'][1]['stage'], 'pdp_fallback')

    def test_share_with_incomplete_product_uses_pdp(self):
        pid = '1730616254630693229'
        _, source, _, _ = embedded_data((FIXTURES/'penguin-share.html').read_text(), pid)
        partial = copy.deepcopy(source)
        partial.pop('desc_blocks')
        raw = {'loaderData': {'page': {'page_config': {'components_map': [
            {'component_name': 'product_info', 'component_data': {'product_info': partial}}]}}}}
        seen = []
        def handler(request):
            seen.append(request.url.host)
            if request.url.host == 'www.tiktok.com':
                return httpx.Response(200, text=html(raw))
            if request.url.host == 'shop.tiktok.com':
                return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
            return httpx.Response(200, content=(FIXTURES/'captured-image.webp').read_bytes(),
                                  headers={'content-type':'image/webp'})
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, f'https://www.tiktok.com/view/product/{pid}', output), 0)
            self.assertEqual(seen.count('shop.tiktok.com'), 1)

    def test_wrong_product_id_stops_without_pdp_or_images(self):
        seen = []
        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, 'https://www.tiktok.com/view/product/123456789', output), 1)
            self.assertEqual(len(seen), 1)
            error = json.loads((Path(output)/'123456789/error.json').read_text())
            self.assertEqual(error['code'], 'PRODUCT_ID_MISMATCH')

    def test_captcha_stops_without_pdp_browser_or_images(self):
        for status, body, code in [(200, '<title>Security Check</title>', 'CAPTCHA_BLOCKED'),
                                    (429, 'Too many requests', 'ACCESS_DENIED')]:
            seen = []
            def handler(request):
                seen.append(str(request.url))
                return httpx.Response(status, text=body)
            with self.subTest(status=status), tempfile.TemporaryDirectory() as output, \
                    patch('scraper.browser_page', side_effect=AssertionError('Must not launch browser')):
                self.assertEqual(self.run_scrape(handler, 'https://www.tiktok.com/view/product/123456789', output), 1)
                self.assertEqual(len(seen), 1)
                d = json.loads((Path(output)/'123456789/diagnostics.json').read_text())
                self.assertEqual(d['httpx_request_count'], 1)
                self.assertEqual(d['last_stage'], 'initial_response')
                e = json.loads((Path(output)/'123456789/error.json').read_text())
                self.assertEqual(e['code'], code)

    def test_image_access_denial_stops_remaining_requests(self):
        pid = '1730616254630693229'
        seen = []
        def handler(request):
            seen.append(str(request.url))
            if request.url.host == 'www.tiktok.com':
                return httpx.Response(200, text=(FIXTURES/'penguin-share.html').read_text())
            return httpx.Response(403, text='Access denied', headers={'content-type':'text/html'})
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, f'https://www.tiktok.com/view/product/{pid}', output), 1)
            self.assertEqual(len(seen), 2)
            e = json.loads((Path(output)/pid/'error.json').read_text())
            self.assertEqual(e['code'], 'ACCESS_DENIED')
            self.assertEqual(e['stage'], 'images')

    def test_captcha_in_redirect_response_is_not_followed(self):
        seen = []
        def handler(request):
            seen.append(str(request.url))
            return httpx.Response(302, text='<title>Security Check</title>',
                headers={'location':'https://shop.tiktok.com/vn/pdp/1730616254630693229'})
        with tempfile.TemporaryDirectory() as output:
            self.assertEqual(self.run_scrape(handler, 'https://vt.tiktok.com/penguin/', output), 1)
            self.assertEqual(len(seen), 1)

    def test_video_ids_are_distinct_from_mirror_and_rendition_urls(self):
        raw = json.loads((FIXTURES/'1736500203400889597.json').read_text())
        _, p, shop, canonical = embedded_data(html(raw), None)
        x = normalize(p, shop, '', '', canonical)
        self.assertEqual(len(x['videos']), 2)
        self.assertEqual(len(x['video_assets']), 1)
        self.assertEqual(x['video_assets'][0]['roles'], ['header_video', 'desc_video'])
        self.assertEqual(len(x['video_assets'][0]['representations']), 1)
        self.assertEqual(x['sold_count_note'], p['sold_count_note'])
        self.assertEqual(normalize({'product_id':'1'},None,'','',None)['video_assets'],None)

    def test_three_real_products(self):
        expected = {
            '1736500203400889597': ('113.692₫', 1251, 20),
            '1737487989633615526': ('67.392₫', 1232, 7),
            '1730339717680040451': ('128.500₫', 2665, 11),
        }
        for pid, (price, description_chars, image_count) in expected.items():
            with self.subTest(pid=pid):
                raw = json.loads((FIXTURES / f'{pid}.json').read_text())
                _, p, shop, canonical = embedded_data(html(raw), pid)
                x = normalize(p, shop, '', '', canonical)
                self.assertEqual(x['product_id'], pid)
                self.assertEqual(x['price_current'], price)
                self.assertEqual(x['currency'], 'VND')
                self.assertEqual(len(x['description']), description_chars)
                self.assertEqual(len(x['image_assets']), image_count)

    def test_lists_and_variants_are_not_lost(self):
        raw = json.loads((FIXTURES / '1736500203400889597.json').read_text())
        _, p, shop, canonical = embedded_data(html(raw), None)
        x = normalize(p, shop, '', '', canonical)
        self.assertIn('Không sử dụng chất tẩy mạnh.', x['description'])
        self.assertEqual(len(x['skus']), 15)
        self.assertEqual(x['skus'][0]['price_current'], '113692')
        self.assertEqual(x['rating'], 4.3)
        self.assertEqual(x['review_count'], 33)
        self.assertTrue(x['videos'])
        self.assertIn('across all e-commerce platforms', x['sold_count_note']['text'])

    def test_missing_is_null(self):
        raw = json.loads((FIXTURES / '1730339717680040451.json').read_text())
        _, p, shop, canonical = embedded_data(html(raw), None)
        self.assertIsNone(normalize(p, shop, '', '', canonical)['price_original'])
        p = copy.deepcopy(p)
        for key in ('price', 'desc_blocks', 'images', 'sale_props', 'size_guide', 'header_video', 'desc_video', 'skus', 'review', 'sold_count', 'seller'):
            p.pop(key, None)
        x = normalize(p, None, '', '', None)
        for key in ('price_current', 'description', 'images', 'videos', 'skus', 'rating', 'review_count', 'sold_count', 'shop'):
            self.assertIsNone(x[key], key)

    def test_mismatched_product_rejected(self):
        raw = json.loads((FIXTURES / '1736500203400889597.json').read_text())
        with self.assertRaises(ScrapeError) as ctx:
            embedded_data(html(raw), '1730339717680040451')
        self.assertEqual(ctx.exception.code, 'PRODUCT_ID_MISMATCH')

    def test_challenges_stop_even_on_http_200(self):
        for body, code in [('<title>Security Check</title>', 'CAPTCHA_BLOCKED'),
                           ('SlardarWAF <p class="_wafchallengeid">', 'ACCESS_DENIED'),
                           ('Access denied', 'ACCESS_DENIED')]:
            with self.subTest(code=code), self.assertRaises(ScrapeError) as ctx:
                check_access(body)
            self.assertEqual(ctx.exception.code, code)
        # Merely loading a captcha SDK in an otherwise normal page is not a challenge.
        check_access('<script src="captcha.js"></script><h1>Product</h1>')

    def test_unavailable_keeps_upstream_error(self):
        raw = {'loaderData': {'page': {'page_config': {'components_map': [
            {'component_name': 'product_info', 'component_data': {
                'error_code': 23002002, 'error_message': 'get product detail not exist'}}]}}}}
        with self.assertRaises(ScrapeError) as ctx:
            embedded_data(html(raw), None)
        self.assertEqual(ctx.exception.code, 'PRODUCT_UNAVAILABLE')
        self.assertIn('23002002', str(ctx.exception))

    def test_url_forms(self):
        pid = '1736500203400889597'
        for url in [f'https://shop.tiktok.com/vn/pdp/{pid}',
                    f'https://shop.tiktok.com/vn/pdp/ao-yem/{pid}?x=1',
                    f'https://www.tiktok.com/view/product/{pid}',
                    f'https://www.tiktok.com/shop/pdp/ao/{pid}']:
            self.assertEqual(product_id(validate_url(url)), pid)
        for url in ['https://vt.tiktok.com/example/', 'https://vm.tiktok.com/example/']:
            self.assertEqual(validate_url(url), url)
            self.assertIsNone(product_id(url))
        for url in ['https://tiktok.com.evil.test/x', 'http://tiktok.com/x', 'https://localhost/x']:
            with self.assertRaises(ScrapeError):
                validate_url(url)

    def test_short_redirect_resolution(self):
        # Mock transport tests redirect logic only; it is not a successful live scrape.
        for host in ('vt.tiktok.com', 'vm.tiktok.com'):
            seen = []
            def handler(request):
                seen.append(str(request.url))
                if request.url.host == host:
                    return httpx.Response(302, headers={'location': 'https://shop.tiktok.com/vn/pdp/1736500203400889597'})
                return httpx.Response(200, text='ok')
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                response = request_page(client, f'https://{host}/example/', [])
            self.assertEqual(product_id(str(response.url)), '1736500203400889597')
            self.assertEqual(len(seen), 2)


if __name__ == '__main__':
    unittest.main()
