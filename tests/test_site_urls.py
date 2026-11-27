import os
import importlib.util
from pathlib import Path
import unittest
from urllib.parse import urljoin

PATH = Path(__file__).resolve().parents[1] / os.environ.get('DTSC_TEST_ROOT', 'odoo16E/src/odooE/odoo/custom-addons/dtsc') / 'utils/site_urls.py'
spec = importlib.util.spec_from_file_location('site_urls', PATH)
urls = importlib.util.module_from_spec(spec)
spec.loader.exec_module(urls)


class SiteUrlsTests(unittest.TestCase):
    def test_all_internal_paths_are_relative(self):
        for host in urls.LEGACY_AUTHORITIES:
            for path in ['/', '/en/print-area-calculator', '/shop/category/23', '/custom/login', '/my/checkout-orders', '/web/image/5']:
                self.assertEqual(urls.local_url('https://' + host + path + '?a=1#x'), path + '?a=1#x')

    def test_external_urls_and_schemes_unchanged(self):
        for value in ['https://www.coinimaging.com.tw/', 'https://line.me/x', 'mailto:a@example.com', 'https://shop.coinimaging.com.tw.evil.test/', '/shop', '#x', 'javascript:void(0)']:
            self.assertEqual(urls.local_url(value), value)

    def test_protocol_relative_and_safe_path(self):
        self.assertEqual(urls.local_url('//shop.coinimaging.com.tw//shop'), '/shop')

    def test_html_preserves_layout_and_external_links(self):
        source = '<a class="x" href="https://shop.coinimaging.com.tw/en/shop?a=1&amp;b=2">Shop</a><form action="https://coinimaging.euhon.com/custom/login"></form>'
        self.assertEqual(urls.localize_html(source), '<a class="x" href="/en/shop?a=1&amp;b=2">Shop</a><form action="/custom/login"></form>')

    def test_inline_code_and_comments_unchanged(self):
        source = '''<script>const s='<a href="https://shop.coinimaging.com.tw/">';</script><!-- <a href="https://shop.coinimaging.com.tw/"> -->'''
        self.assertEqual(urls.localize_html(source), source)

    def test_deployment_hostname_is_never_selected_by_code(self):
        relative = urls.local_url('https://shop.coinimaging.com.tw/en/shop')
        for origin in ['https://coinimaging.euhon.com', 'https://shop.coinimaging.com.tw', 'https://another.example:8443']:
            self.assertEqual(urljoin(origin, relative), origin + '/en/shop')

    def test_resources(self):
        self.assertEqual(urls.localize_html('<img src="https://shop.coinimaging.com.tw/web/image/5"/>'), '<img src="/web/image/5"/>')


if __name__ == '__main__':
    unittest.main()
