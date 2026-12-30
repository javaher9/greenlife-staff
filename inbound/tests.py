from datetime import datetime
from unittest.mock import patch
from django.test import TestCase, RequestFactory
from .models import Callback, Policy
from .views import DEFAULTS, TEHRAN, active, feeder, desk


class ShatelTests(TestCase):
    def test_schedule(self):
        p = Policy(rows=DEFAULTS)
        at = lambda h: datetime(2026, 12, 26, h, tzinfo=TEHRAN)
        self.assertEqual(active(p, at(9)), [])
        p.rows = [dict(enabled=True, days=['5'], extension='111', start='08:00', end='16:00')]
        self.assertEqual(active(p, at(8)), ['111'])
        self.assertEqual(active(p, at(16)), [])
        p.closed = True
        self.assertEqual(active(p, at(9)), [])

    @patch.dict('os.environ', {'SHATEL_ROUTING_TOKEN':'x'*32, 'SHATEL_REFERRER_ID':''})
    def test_callback(self):
        Policy.objects.create(pk=1, callbacks=True)
        event = dict(line='02191002000', action='callback', confirmed=True,
                     phone='09120000000', call_id='98038b43-032d-49a7-af0f-b4473faac895')
        def send(key):
            return feeder(RequestFactory().post('/', event, content_type='application/json',
                                                HTTP_AUTHORIZATION='Bearer '+key)).status_code
        self.assertEqual(send('wrong'), 401)
        self.assertEqual(send('x'*32), 200)
        self.assertEqual(send('x'*32), 200)
        self.assertEqual(Callback.objects.count(), 1)
        event['confirmed'] = False
        self.assertEqual(send('x'*32), 400)
