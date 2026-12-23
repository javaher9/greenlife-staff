from unittest import TestCase
from core.agent_seo import HOME, inspect_home


class SEOTests(TestCase):
    html = ('<title>Green Life</title><meta name="description" content="test">'
            f'<link rel="canonical" href="{HOME}"><h1>گرین لایف</h1>')

    def test_valid(self):
        self.assertEqual(inspect_home(self.html), [])

    def test_multiple(self):
        self.assertIn('چند H1', inspect_home(self.html + '<h1>second</h1>'))

    def test_empty(self):
        self.assertEqual(len(inspect_home('<h1> </h1>')), 4)

    def test_robots(self):
        self.assertIn('noindex', inspect_home(self.html, 'NOINDEX, follow'))
        self.assertIn('noindex', inspect_home(self.html + '<meta name="robots" content="none">'))

    def test_wrong_canonical(self):
        self.assertEqual(len(inspect_home(self.html.replace(HOME, '/wrong'))), 1)

    def test_delayed_success_and_cache(self):
        from unittest.mock import patch, Mock
        from core import agent_seo as seo
        cache = Mock()
        cache.get.return_value = None
        with patch.object(seo, 'Thread') as thread, patch.object(seo, 'build_opener') as opener:
            self.assertEqual(seo._start(cache)['state'], 'busy')
            self.assertEqual(seo._start(cache)['state'], 'busy')
            thread.assert_called_once()
            opener.assert_not_called()
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = 'text/html'
            response.headers.get_all.return_value = []
            response.length = 0
            response.read1.side_effect = [self.html.encode(), b'']
            seo._worker(cache)
            cached = cache.set.call_args.args[1]
            self.assertEqual(cached['state'], 'ok')
            cache.get.return_value = cached
            self.assertEqual(seo._start(cache), cached)
            thread.assert_called_once()

    def test_network_errors(self):
        from unittest.mock import patch
        from core import agent_seo as seo
        with patch.object(seo, 'build_opener') as opener:
            for error, label in [(TimeoutError(), 'مهلت'), (seo.gaierror(), 'DNS'),
                                 (seo.SSLError(), 'TLS')]:
                opener.return_value.open.side_effect = seo.URLError(error)
                self.assertIn(label, seo.measure()['reason'])

    def test_oversize(self):
        from unittest.mock import patch
        from core import agent_seo as seo
        with patch.object(seo, 'build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = 'text/html'
            response.read1.return_value = b'x' * 65536
            self.assertIn('حجم', seo.measure()['reason'])
