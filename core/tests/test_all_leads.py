from datetime import date, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, ConsultationPlan, EmployeeProfile, ReferralLead, ReferralProfile, VisitAppointment


class AllLeadsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('archive-manager')
        EmployeeProfile.objects.update_or_create(user=cls.manager, defaults={'role': 'admin', 'is_active': True})
        cls.worker = User.objects.create_user('tavana')
        cls.flower, _ = EmployeeProfile.objects.update_or_create(user=cls.worker, defaults={'role': 'call_center', 'is_active': True})
        cls.referrer, _ = ReferralProfile.objects.get_or_create(user=cls.manager, defaults={'referral_code': 'archive-tests'})
        cls.branch = Branch.objects.create(name='Archive test branch')
        cls.leads = [ReferralLead.objects.create(referrer=cls.referrer, full_name=f'لید {i}', phone=f'09123450{i:03d}', assigned_to=cls.flower) for i in range(8)]
        # Tied timestamps prove the id tie-breaker, not offset pagination, is used.
        ReferralLead.objects.filter(pk__in=[x.pk for x in cls.leads]).update(created_at=timezone.now()-timedelta(days=250))

    def setUp(self):
        self.client.force_login(self.manager)
        self.url = reverse('management_all_leads_data')

    def appointment(self, lead, status):
        return VisitAppointment.objects.create(lead=lead, branch=self.branch, full_name=lead.full_name, phone=lead.phone, appointment_date=timezone.localdate()+timedelta(days=lead.pk), appointment_time='10:00', status=status)

    def test_auth_and_role_on_page_and_data(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        comparison = reverse('management_all_leads_comparison')
        self.assertEqual(self.client.get(comparison).status_code, 302)
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.get(reverse('management_all_leads')).status_code, 403)
        self.assertEqual(self.client.get(comparison).status_code, 403)

    def test_comparison_periods_respect_tehran_midnight_and_jalali_boundaries(self):
        fixed = date(2026, 12, 13)
        for lead, stamp in zip(self.leads, (
            '2026-12-12T20:45:00+00:00',  # Sunday 00:15 in Tehran
            '2026-12-11T21:00:00+00:00',  # Saturday 00:30 in Tehran
            '2026-12-04T20:00:00+00:00',  # Friday of the previous week
            '2026-04-04T12:00:00+00:00',  # Earlier in the same Jalali year
            '2026-03-19T12:00:00+00:00',  # Earlier Jalali year
            '2026-05-01T12:00:00+00:00',
            '2026-06-01T12:00:00+00:00',
            '2026-07-01T12:00:00+00:00',
        )):
            ReferralLead.objects.filter(pk=lead.pk).update(created_at=datetime.fromisoformat(stamp))
        url = reverse('management_all_leads_comparison')
        with patch('core.all_leads_views.timezone.localdate', return_value=fixed):
            for period, start, total in (
                ('day', '1405/09/22', 1), ('week', '1405/09/21', 2),
                ('month', '1405/09/01', 3), ('year', '1405/01/01', 7), ('all', '', 8),
            ):
                with self.subTest(period=period):
                    response = self.client.get(url, {'period': period})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response['Cache-Control'], 'private, no-store')
                    data = response.json()
                    self.assertEqual((data['from'], data['to']), (start, '1405/09/22' if start else ''))
                    flower = next(row for row in data['flowers'] if row['id'] == self.flower.pk)
                    self.assertEqual(flower['total'], total)
        self.assertEqual(self.client.get(url, {'period': 'invalid'}).status_code, 400)

    def test_comparison_uses_archive_states_and_booking_drilldown_for_team_scope(self):
        first, second, third, fourth = self.leads[:4]
        self.appointment(first, 'no_show')
        self.appointment(first, 'arrived')
        self.appointment(second, 'cancelled')
        ReferralLead.objects.filter(pk=third.pk).update(status='contacted', contact_result='no_answer')
        ReferralLead.objects.filter(pk=fourth.pk).update(status='appointment')
        ReferralLead.objects.create(referrer=self.referrer, full_name='Unassigned', phone='09001112222')
        manager_profile = EmployeeProfile.objects.get(user=self.manager)
        ReferralLead.objects.create(referrer=self.referrer, full_name='Outside team', phone='09001112223', assigned_to=manager_profile)
        gandom, _ = User.objects.get_or_create(username='flower-gandom')
        gandom_profile, _ = EmployeeProfile.objects.get_or_create(user=gandom)
        ReferralLead.objects.create(referrer=self.referrer, full_name='Lead for Gandom', phone='09001112224', assigned_to=gandom_profile)

        data = self.client.get(reverse('management_all_leads_comparison'), {'period': 'all'}).json()
        rows = {row['name']: row for row in data['flowers']}
        self.assertEqual(sum(row['total'] for row in rows.values()), 9)
        row = rows['بنفشه']
        self.assertEqual(row['total'], 8)
        self.assertEqual(rows['گندم']['total'], 1)
        self.assertEqual(row['booked'], 3)
        self.assertEqual(row['states'], {'appointment': 1, 'visited': 1, 'other': 1, 'no_answer': 1, 'new': 4})
        for state, expected in (('booked', {first.pk, second.pk, fourth.pk}), ('other', {second.pk}), ('no_answer', {third.pk})):
            items = self.client.get(self.url, {'scope': 'flowers', 'flower': self.flower.pk, 'state': state}).json()['items']
            self.assertEqual({item['id'] for item in items}, expected)
        self.assertEqual(self.client.get(self.url, {'scope': 'flowers'}).json()['total'], 9)

    def test_page_and_real_flower(self):
        page = self.client.get(reverse('management_all_leads'))
        self.assertContains(page, 'همه لیدها')
        self.assertContains(page, 'بنفشه')
        data = self.client.get(self.url).json()
        self.assertEqual(data['total'], 8)
        self.assertTrue(all(x['flower'] == 'بنفشه' and x['label'] == 'جدید' for x in data['items']))
        self.assertNotIn('phone', data['items'][0])

    @patch('core.all_leads_views.PAGE_SIZE', 3)
    def test_cursor_both_directions_ties_and_filter_binding(self):
        for order in ('newest', 'oldest'):
            params = {'sort': order}
            ids = []
            while True:
                data = self.client.get(self.url, params).json()
                ids.extend(x['id'] for x in data['items'])
                if not data['next']:
                    break
                params['cursor'] = data['next']
            self.assertEqual(ids, sorted([x.pk for x in self.leads], reverse=order=='newest'))
        first = self.client.get(self.url).json()
        self.assertEqual(self.client.get(self.url, {'cursor':first['next'], 'q':'changed'}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {'cursor':'tampered'}).status_code, 400)

    def test_recorded_outcomes_and_no_inferred_failure(self):
        self.appointment(self.leads[0], 'no_show')
        self.appointment(self.leads[1], 'arrived')
        appt = self.appointment(self.leads[2], 'completed')
        ConsultationPlan.objects.create(appointment=appt, status='paid')
        appt = self.appointment(self.leads[3], 'completed')
        ConsultationPlan.objects.create(appointment=appt, status='no_sale')
        appt = self.appointment(self.leads[4], 'booked')
        ConsultationPlan.objects.create(appointment=appt, status='draft')
        data = {row['id']:row['state'] for row in self.client.get(self.url).json()['items']}
        self.assertEqual([data[x.pk] for x in self.leads[:5]], ['no_show','visited','won','sale_lost','appointment'])
        result = self.client.get(self.url, {'state':'sale_lost'}).json()['items']
        self.assertEqual([x['id'] for x in result], [self.leads[3].pk])

    def test_filters_unknown_branch_date_and_untouched(self):
        self.appointment(self.leads[0], 'booked')
        self.assertEqual(self.client.get(self.url, {'branch':self.branch.pk}).json()['total'], 1)
        self.assertEqual(self.client.get(self.url, {'branch':'none'}).json()['total'], 7)
        self.assertEqual(self.client.get(self.url, {'untouched':'1'}).json()['total'], 7)
        self.assertEqual(self.client.get(self.url, {'q':self.leads[0].full_name}).json()['total'], 1)
        self.assertEqual(self.client.get(self.url, {'from':'not-a-date'}).status_code, 400)
        self.assertEqual(self.client.get(self.url, {'from':'۱۴۰۰/۰۱/۰۱','to':'۱۴۹۹/۱۲/۲۹'}).json()['total'], 8)
        self.assertEqual(self.client.get(self.url, {'flower': self.flower.pk}).json()['total'], 8)

    def test_repeated_call_replaces_month_old_unanswered_result_in_both_screens(self):
        lead = self.leads[0]
        ReferralLead.objects.filter(pk=lead.pk).update(
            status='contacted', contact_result='no_answer', next_follow_up=None,
        )
        before = {r['id']: r for r in self.client.get(self.url).json()['items']}
        self.assertEqual(before[lead.pk]['label'], 'پاسخ نداد')

        # Clicking to call again must allow a new result, but must NOT
        # pretend the customer answered before the operator records it.
        self.client.force_login(self.worker)
        started = self.client.post(reverse('call_center_mark_call_started', args=[lead.pk]))
        self.assertEqual(started.status_code, 200)
        self.assertTrue(started.json()['needs_result'])
        lead.refresh_from_db()
        self.assertEqual(lead.contact_result, 'no_answer')

        follow_date = timezone.localdate() + timedelta(days=2)
        saved = self.client.post(
            reverse('call_center_save_call_result', args=[lead.pk]),
            {'result': 'follow_up', 'next_follow_up': follow_date.isoformat()},
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()['result'], 'follow_up')
        lead.refresh_from_db()
        self.assertEqual(lead.contact_result, 'follow_up')
        self.assertEqual(lead.next_follow_up, follow_date)

        # Compact archive is a fresh DB read, not a one-time status snapshot.
        self.client.force_login(self.manager)
        after = {r['id']: r for r in self.client.get(self.url).json()['items']}
        self.assertEqual(after[lead.pk]['label'], 'نیاز به پیگیری')
        hub = self.client.get(reverse('lead_management_dashboard'))
        self.assertEqual(hub.status_code, 200)
        self.assertContains(hub, 'آخرین نتیجه')
        self.assertContains(hub, 'نیاز به پیگیری')

    def test_original_no_answer_remains_when_no_later_result_was_recorded(self):
        lead = self.leads[1]
        ReferralLead.objects.filter(pk=lead.pk).update(
            status='contacted', contact_result='no_answer', next_follow_up=None,
        )
        row = next(r for r in self.client.get(self.url).json()['items'] if r['id'] == lead.pk)
        # Do not invent a successful call merely because time has passed.
        self.assertEqual(row['label'], 'پاسخ نداد')

    def test_new_appointment_overrides_old_unanswered_badge(self):
        lead = self.leads[2]
        ReferralLead.objects.filter(pk=lead.pk).update(
            status='appointment', contact_result='no_answer',
        )
        row = next(r for r in self.client.get(self.url).json()['items'] if r['id'] == lead.pk)
        self.assertEqual(row['label'], 'نوبت داده شد')

    def test_manager_explicit_result_updates_compact_archive_and_legacy_posts_preserve_it(self):
        from core.forms import ReferralLeadManageForm
        from core.jalali import format_jalali

        lead = self.leads[3]
        ReferralLead.objects.filter(pk=lead.pk).update(
            status='contacted', contact_result='no_answer',
        )
        lead.refresh_from_db()
        date = timezone.localdate() + timedelta(days=2)
        fields = {
            'status': 'contacted', 'contact_result': 'follow_up',
            'assigned_to': str(self.flower.pk),
            'next_follow_up': format_jalali(date),
            'interested_service': '', 'notes': 'دوباره تماس گرفتیم، پیگیری خواسته است.',
        }
        form = ReferralLeadManageForm(fields, instance=lead)
        self.assertTrue(form.is_valid(), form.errors.as_json())
        form.save()
        lead.refresh_from_db()
        self.assertEqual((lead.contact_result, lead.status), ('follow_up', 'contacted'))
        self.assertEqual(lead.next_follow_up, date)
        row = next(r for r in self.client.get(self.url).json()['items'] if r['id'] == lead.pk)
        self.assertEqual(row['label'], 'نیاز به پیگیری')

        # Cached older manager pages without the new result field must not
        # wipe it when someone edits a note or owner.
        fields.pop('contact_result')
        fields['notes'] = 'ویرایش یادداشت بدون ثبت تماس تازه'
        old_form = ReferralLeadManageForm(fields, instance=lead)
        self.assertTrue(old_form.is_valid(), old_form.errors.as_json())
        old_form.save()
        lead.refresh_from_db()
        self.assertEqual(lead.contact_result, 'follow_up')

    def test_repeat_result_control_available_on_already_contacted_queue_row(self):
        lead = self.leads[4]
        ReferralLead.objects.filter(pk=lead.pk).update(
            status='contacted', contact_result='no_answer',
        )
        self.client.force_login(self.worker)
        dashboard = self.client.get(reverse('call_center_dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        # Dashboard helper no longer quits before adding controls to an
        # unanswered or follow-up row, and each new call resets the strip.
        self.assertContains(dashboard, "badgeText==='جدید'")
        self.assertContains(dashboard, "if(old)old.remove()")

    def test_query_count_does_not_grow_with_page(self):
        from django.test.utils import CaptureQueriesContext
        from django.db import connection
        # CountryWorkspaceMiddleware initializes/saves the session on the first request.
        self.client.get(self.url)
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url)
        with CaptureQueriesContext(connection) as one:
            self.client.get(self.url, {'q': self.leads[0].full_name})
        self.assertEqual(len(many), len(one))
