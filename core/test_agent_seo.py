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
