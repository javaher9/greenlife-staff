from datetime import datetime, timedelta
from django.contrib.auth import get_user_model
from core.models import Attendance, EmployeeProfile
from unittest.mock import patch
from django.test import TestCase, RequestFactory
from .models import Callback, Policy
from .views import DEFAULTS, TEHRAN, active, feeder, desk


class ShatelTests(TestCase):
    def test_key_one_backup(self):
        now = datetime(2026, 12, 25, 11, tzinfo=TEHRAN)
        rows = []
        for role, ext in [('quality_control', '191'), ('call_center', '192')]:
            user = get_user_model().objects.create_user(username='routing-'+role)
            EmployeeProfile.objects.update_or_create(user=user, defaults={'is_active':True, 'role':role})
            rows.append(dict(employee=user.pk, enabled=True, extension=ext, backup=role=='quality_control'))
        p = Policy(rows=rows)
        route = lambda: active(p, now, reachable=['191'])
        self.assertEqual(route(), [])
        Attendance.objects.create(user_id=rows[0]['employee'], date=now.date(), check_in=now)
        self.assertEqual(route(), ['191'])
        self.assertEqual(active(p, now, reachable=[]), [])
        primary = Attendance.objects.create(user_id=rows[1]['employee'], date=now.date(), check_in=now)
        self.assertEqual(route(), ['192'])
        primary.check_out = now
        primary.save()
        self.assertEqual(route(), ['191'])
        rows[0]['enabled'] = False
        self.assertEqual(route(), [])
        rows[0]['enabled'] = True
        p.closed = True
        self.assertEqual(route(), [])

    def test_attendance_even_on_friday(self):
        p = Policy(rows=DEFAULTS)
        at = lambda h: datetime(2026, 12, 25, h, tzinfo=TEHRAN)
        self.assertEqual(active(p, at(9)), [])
        p.rows = [dict(enabled=True, days=['5'], extension='111', start='08:00', end='16:00')]
        self.assertEqual(active(p, at(8)), [])
        user = get_user_model().objects.create_user(username='shatel-test-agent')
        EmployeeProfile.objects.update_or_create(user=user, defaults={'is_active':True, 'role':'call_center'})
        p.rows[0]['employee'] = user.pk
        self.assertEqual(active(p, at(8)), [])
        record = Attendance.objects.create(user=user, date=at(8).date(), check_in=at(8))
        self.assertEqual(active(p, at(8)), ['111'])
        for status, pause, out, expected in [
            ('late', None, None, ['111']), ('leave', None, None, []),
            ('absent', None, None, []), ('present', at(9), None, []),
            ('present', None, None, ['111']), ('present', None, at(10), []),
        ]:
            record.status, record.break_started_at, record.check_out = status, pause, out
            record.save()
            self.assertEqual(active(p, at(11)), expected)
        record.check_out = None
        record.save()
        self.assertEqual(active(p, at(8) + timedelta(days=7)), [])
        p.rows[0]['enabled'] = False
        self.assertEqual(active(p, at(9)), [])
        p.rows[0]['enabled'] = True
        self.assertEqual(at(23).weekday(), 4)
        self.assertEqual(active(p, at(23)), ['111'])
        self.assertEqual(active(p, at(7)), [])
        self.assertEqual(active(p, at(8) + timedelta(days=1)), [])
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
