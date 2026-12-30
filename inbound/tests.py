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

    @patch('core.phone_lock.gate.eligible', return_value=True)
    @patch('core.phone_lock.gate.pin_enabled', return_value=False)
    def test_owner_metadata_only_save_and_collision(self, _pin, _eligible):
        user = get_user_model().objects.create_user(username='synthetic-owner-ui')
        self.client.force_login(user)
        roster = [dict(name='test flower', site='test', extension='104', employee=None, enabled=False, backup=False)]
        p = Policy.objects.create(pk=1, rows=roster, revision=3)
        data = {'action':'save_owner_extensions', 'owner_revision':'3',
                'owner-TOTAL_FORMS':'2', 'owner-INITIAL_FORMS':'0',
                'owner-0-extension':'193', 'owner-1-extension':'194'}
        r = self.client.post('/management/phone-center/inbound/', data)
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual(p.rows, roster)
        self.assertEqual(p.owner_extensions, ['193','194'])
        self.assertEqual(p.revision, 4)
        self.assertEqual(active(p, datetime(2026,12,25,11,tzinfo=TEHRAN)), [])
        page = self.client.get('/management/phone-center/inbound/')
        self.assertContains(page, 'دکتر جواهریان')
        self.assertContains(page, 'داخلی شخصی')
        data.update({'owner_revision':'4', 'owner-INITIAL_FORMS':'2',
                     'owner-0-extension':'104', 'owner-1-extension':'194'})
        self.assertEqual(self.client.post('/management/phone-center/inbound/', data).status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.owner_extensions, ['193','194'])
        self.assertEqual(p.rows, roster)
        self.assertEqual(p.revision, 4)

    @patch('core.phone_lock.gate.eligible', return_value=True)
    @patch('core.phone_lock.gate.pin_enabled', return_value=False)
    def test_group_fallback_maps_one_disabled_row_and_preserves_owner_metadata(self, _pin, _eligible):
        user = get_user_model().objects.create_user(username='synthetic-group-ui')
        qc = get_user_model().objects.create_user(username='synthetic-qc')
        EmployeeProfile.objects.update_or_create(user=qc, defaults={'is_active':True, 'role':'quality_control'})
        self.client.force_login(user)
        roster = [dict(name='test QC', site='test', extension=ext, employee=qc.pk, enabled=False, backup=False)
                  for ext in ('125','130')]
        p = Policy.objects.create(pk=1, rows=roster, owner_extensions=['193'], revision=3)
        data = {'revision':'3', 'form-TOTAL_FORMS':'2', 'form-INITIAL_FORMS':'2',
                'call_center_fallback':'130'}
        for i, row in enumerate(roster):
            for field in ('name','site','extension','employee'):
                data[f'form-{i}-{field}'] = str(row[field])
            data[f'form-{i}-site'] = 'forged'  # disabled field must preserve persisted geographic site
        # Tampered old per-row flag cannot override the group selector.
        data['form-0-backup'] = 'on'
        r = self.client.post('/management/phone-center/inbound/', data)
        self.assertEqual(r.status_code, 302)
        p.refresh_from_db()
        self.assertEqual([r['backup'] for r in p.rows], [False, True])
        self.assertTrue(all(not r['enabled'] for r in p.rows))
        self.assertEqual(p.owner_extensions, ['193'])
        self.assertEqual([r['site'] for r in p.rows], ['test', 'test'])
        self.assertEqual([r['work_mode'] for r in p.rows], ['unknown', 'unknown'])
        self.assertEqual(p.revision, 4)
        self.assertEqual(active(p, datetime(2026,12,25,11,tzinfo=TEHRAN)), [])


    def test_default_remote_exclusion_with_actual_attendance(self):
        now = datetime(2026,12,25,11,tzinfo=TEHRAN)
        rows = []
        for role, ext, mode, backup in [('quality_control','191','unknown',True), ('call_center','192','remote',False)]:
            user = get_user_model().objects.create_user(username='synthetic-remote-'+role)
            EmployeeProfile.objects.update_or_create(user=user, defaults={'is_active':True, 'role':role})
            Attendance.objects.create(user=user, date=now.date(), check_in=now)
            rows.append(dict(employee=user.pk, enabled=True, extension=ext, work_mode=mode, backup=backup))
        policy = Policy(rows=rows)
        self.assertEqual(active(policy, now, reachable=['191','192']), ['191'])
        rows[0]['work_mode'] = 'remote'
        self.assertEqual(active(policy, now, reachable=['191','192']), [])
        rows[1]['work_mode'] = 'unknown'
        self.assertEqual(active(policy, now, reachable=['191','192']), ['192'])

    @patch('core.phone_lock.gate.eligible', return_value=True)
    @patch('core.phone_lock.gate.pin_enabled', return_value=False)
    def test_guessed_future_revision_both_scopes_no_write(self, _pin, _eligible):
        user = get_user_model().objects.create_user(username='synthetic-stale-ui')
        self.client.force_login(user)
        roster = [dict(name='test flower', site='test', extension='104', employee=None, enabled=False, backup=False)]
        p = Policy.objects.create(pk=1, rows=roster, owner_extensions=['193'], revision=3)
        main = {'revision':'4','form-TOTAL_FORMS':'1','form-INITIAL_FORMS':'1','call_center_fallback':'',
                'form-0-name':'test flower','form-0-extension':'193'}
        owner = {'action':'save_owner_extensions','owner_revision':'4','owner-TOTAL_FORMS':'1',
                 'owner-INITIAL_FORMS':'1','owner-0-extension':'104'}
        for payload in (main, owner):
            self.assertEqual(self.client.post('/management/phone-center/inbound/', payload).status_code, 409)
            p.refresh_from_db()
            self.assertEqual((p.rows,p.owner_extensions,p.revision),(roster,['193'],3))


    @patch('core.phone_lock.gate.eligible', return_value=True)
    @patch('core.phone_lock.gate.pin_enabled', return_value=False)
    def test_concurrent_owner_change_rejects_callcenter_before_save(self, _pin, _eligible):
        user = get_user_model().objects.create_user(username='synthetic-race-main')
        self.client.force_login(user)
        roster = [dict(name='test flower', site='test', extension='104', employee=None, enabled=False, backup=False)]
        p = Policy.objects.create(pk=1, rows=roster, owner_extensions=['193'], revision=3)
        original = Policy.objects.select_for_update
        def concurrent_change():
            Policy.objects.filter(pk=1).update(owner_extensions=['105'], revision=4)
            return original()
        data = {'revision':'3','form-TOTAL_FORMS':'1','form-INITIAL_FORMS':'1','call_center_fallback':'',
                'form-0-name':'test flower','form-0-extension':'105'}
        with patch.object(Policy.objects, 'select_for_update', side_effect=concurrent_change):
            self.assertEqual(self.client.post('/management/phone-center/inbound/', data).status_code, 409)
        p.refresh_from_db()
        self.assertEqual((p.rows,p.owner_extensions,p.revision),(roster,['105'],4))

    @patch('core.phone_lock.gate.eligible', return_value=True)
    @patch('core.phone_lock.gate.pin_enabled', return_value=False)
    def test_concurrent_callcenter_change_rejects_owner_before_save(self, _pin, _eligible):
        user = get_user_model().objects.create_user(username='synthetic-race-owner')
        self.client.force_login(user)
        roster = [dict(name='test flower', site='test', extension='104', employee=None, enabled=False, backup=False)]
        p = Policy.objects.create(pk=1, rows=roster, owner_extensions=['193'], revision=3)
        concurrent = [dict(roster[0], extension='194')]
        original = Policy.objects.select_for_update
        def concurrent_change():
            Policy.objects.filter(pk=1).update(rows=concurrent, revision=4)
            return original()
        data = {'action':'save_owner_extensions','owner_revision':'3','owner-TOTAL_FORMS':'1',
                'owner-INITIAL_FORMS':'1','owner-0-extension':'194'}
        with patch.object(Policy.objects, 'select_for_update', side_effect=concurrent_change):
            self.assertEqual(self.client.post('/management/phone-center/inbound/', data).status_code, 409)
        p.refresh_from_db()
        self.assertEqual((p.rows,p.owner_extensions,p.revision),(concurrent,['193'],4))
