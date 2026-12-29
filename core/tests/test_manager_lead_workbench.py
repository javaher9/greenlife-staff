from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.models import (
    EmployeeProfile, LeadCallProfile, LeadCallSession, LeadFollowUpLog,
    ReferralLead, ReferralProfile, Branch, VisitAppointment,
)
from core.manager_lead_workbench import _history_for


class ManagerLeadWorkbenchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('manager-light-synthetic')
        EmployeeProfile.objects.update_or_create(user=cls.manager, defaults={
            'role': 'internal_manager', 'is_active': True, 'preferred_theme': 'light',
        })
        cls.peer = User.objects.create_user('manager-default-synthetic')
        EmployeeProfile.objects.update_or_create(user=cls.peer, defaults={
            'role': 'internal_manager', 'is_active': True, 'preferred_theme': 'default',
        })
        cls.worker = User.objects.create_user('salehi-test-worker')
        cls.flower, _ = EmployeeProfile.objects.update_or_create(user=cls.worker, defaults={
            'role': 'call_center', 'is_active': True,
        })
        cls.prior_worker = User.objects.create_user('tavana-test-worker')
        cls.prior_flower, _ = EmployeeProfile.objects.update_or_create(user=cls.prior_worker, defaults={
            'role': 'call_center', 'is_active': True,
        })
        cls.referrer, _ = ReferralProfile.objects.get_or_create(user=cls.manager, defaults={'referral_code': 'manager-leads-tests'})
        cls.leads = [
            ReferralLead.objects.create(referrer=cls.referrer, full_name=f'نمونه {i}', phone=f'090010020{i:02d}',
                                        assigned_to=cls.flower)
            for i in range(8)
        ]
        cls.today = timezone.localdate()

    def setUp(self):
        self.client.force_login(self.manager)
        self.url = reverse('management_all_leads')

    def test_opt_in_and_permission_scope(self):
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, 'core/manager_lead_workbench.html')
        self.assertContains(response, 'صف یکپارچه')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertTemplateUsed(self.client.get(self.url, {'view':'archive'}), 'core/all_leads.html')
        self.client.force_login(self.peer)
        self.assertTemplateUsed(self.client.get(self.url), 'core/all_leads.html')
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_assignee_actor_and_latest_record_are_not_confused(self):
        lead = self.leads[0]
        ReferralLead.objects.filter(pk=lead.pk).update(status='contacted', contact_result='follow_up',
                                                       next_follow_up=self.today + timedelta(days=2))
        old = LeadFollowUpLog.objects.create(lead=lead, actor=self.prior_worker, action='attempt', result='no_answer',
                                             note='secret-not-to-render')
        LeadFollowUpLog.objects.filter(pk=old.pk).update(created_at=timezone.now()-timedelta(days=80))
        event = LeadFollowUpLog.objects.create(lead=lead, actor=self.prior_worker, action='scheduled', result='follow_up')
        # A later metadata edit with no outcome cannot overwrite that event.
        LeadFollowUpLog.objects.create(lead=lead, actor=self.worker, action='updated', result='')
        response = self.client.get(self.url, {'flower':self.flower.pk})
        self.assertEqual(response.status_code, 200, response.content[:1000])
        row = next(r for r in response.context['rows'] if r['id']==lead.pk)
        self.assertEqual(row['assigned'], 'خورشیدی')
        self.assertEqual(row['history']['latest']['actor'], 'بنفشه')
        self.assertEqual(row['history']['latest']['result'], 'نیاز به پیگیری')
        self.assertEqual(row['history']['attempts'], 1)
        self.assertEqual(row['history']['result_logs'], 2)
        self.assertEqual(row['due_label'], 'موعد آینده')
        self.assertEqual(row['due_time'], 'ساعت ثبت نشده')
        self.assertNotContains(response, lead.phone)
        self.assertNotContains(response, 'secret-not-to-render')

    def test_final_answered_event_and_blank_mirror_are_not_double_counted(self):
        lead = self.leads[1]
        ReferralLead.objects.filter(pk=lead.pk).update(status='contacted', contact_result='')
        LeadFollowUpLog.objects.create(lead=lead, actor=self.prior_worker, action='attempt', result='no_answer')
        LeadCallSession.objects.create(lead=lead, actor=self.worker, state='final', revision=1,
                                       data={'outcome':'answered','answers':{'weight_kg':{'value':'secret-weight'}}})
        LeadFollowUpLog.objects.create(lead=lead, actor=self.worker, action='updated', result='')
        LeadCallSession.objects.create(lead=lead, actor=self.prior_worker, state='draft', revision=2,
                                       data={'outcome':'not_interested'})
        response = self.client.get(self.url, {'detail':lead.pk})
        self.assertEqual(response.status_code, 200)
        row = next(r for r in response.context['rows'] if r['id']==lead.pk)
        self.assertEqual(row['history']['latest']['result'], 'گفت‌وگو انجام شد')
        self.assertEqual(row['history']['latest']['actor'], 'خورشیدی')
        self.assertEqual(row['history']['plaques'], 1)
        self.assertEqual(row['history']['result_logs'], 1)
        self.assertEqual(len(response.context['detail']['plaque_events']), 1)
        self.assertNotContains(response, 'secret-weight')
        self.assertNotContains(response, lead.phone)

    def test_legacy_and_terminal_or_blocked_followups_are_clear(self):
        legacy, overdue, blocked, terminal, future = self.leads[:5]
        for lead, values in (
            (legacy, dict(status='contacted', contact_result='no_answer')),
            (overdue, dict(status='contacted', contact_result='follow_up', next_follow_up=self.today-timedelta(days=1))),
            (blocked, dict(status='contacted', contact_result='follow_up', next_follow_up=self.today-timedelta(days=3))),
            (terminal, dict(status='won', contact_result='won', next_follow_up=self.today-timedelta(days=1))),
            (future, dict(status='contacted', contact_result='follow_up', next_follow_up=self.today+timedelta(days=1))),
        ):
            ReferralLead.objects.filter(pk=lead.pk).update(**values)
        LeadCallProfile.objects.create(lead=blocked, do_not_contact=True)
        response = self.client.get(self.url)
        rows = {r['id']:r for r in response.context['rows']}
        self.assertEqual(rows[legacy.pk]['result'], 'پاسخ نداد')
        self.assertIsNone(rows[legacy.pk]['history']['latest'])
        self.assertContains(response, 'سابقه زمان‌دار نتیجه پیدا نشد')
        self.assertEqual(rows[blocked.pk]['due_label'], 'عدم تماس')
        self.assertEqual(rows[terminal.pk]['due_label'], 'بدون پیگیری باز در این وضعیت')
        for category, expected in (('overdue', {overdue.pk}), ('future', {future.pk}), ('blocked', {blocked.pk})):
            result = self.client.get(self.url, {'callback':category})
            self.assertEqual({r['id'] for r in result.context['rows']}, expected)
        urgent = self.client.get(self.url, {'callback':'attention'})
        ids = {r['id'] for r in urgent.context['rows']}
        self.assertIn(legacy.pk, ids)
        self.assertIn(overdue.pk, ids)
        self.assertNotIn(blocked.pk, ids)
        self.assertNotIn(terminal.pk, ids)
        self.assertNotIn(future.pk, ids)

    @patch('core.manager_lead_workbench.PAGE_SIZE', 3)
    def test_refresh_and_pagination_of_old_cohort(self):
        ReferralLead.objects.filter(pk__in=[lead.pk for lead in self.leads]).update(
            created_at=timezone.now()-timedelta(days=90)
        )
        query = {'sort':'oldest','flower':self.flower.pk}
        first = self.client.get(self.url, query)
        self.assertEqual([r['id'] for r in first.context['rows']], [lead.pk for lead in self.leads[:3]])
        self.assertEqual(first.context['page'].paginator.count, 8)
        last = self.client.get(self.url, {**query, 'page':3})
        self.assertEqual([r['id'] for r in last.context['rows']], [lead.pk for lead in self.leads[6:]])
        lead = self.leads[0]
        LeadFollowUpLog.objects.create(lead=lead, actor=self.worker, action='attempt', result='no_answer')
        ReferralLead.objects.filter(pk=lead.pk).update(status='contacted', contact_result='no_answer')
        after = self.client.get(self.url, query)
        self.assertEqual(after.context['rows'][0]['history']['latest']['result'], 'پاسخ نداد')
        self.assertEqual(after.context['rows'][0]['state_label'], 'پاسخ نداد')

    def test_state_current_business_state_can_differ_from_older_result(self):
        lead = self.leads[0]
        ReferralLead.objects.filter(pk=lead.pk).update(contact_result='no_answer',status='contacted')
        branch = Branch.objects.create(name='Synthetic')
        VisitAppointment.objects.create(lead=lead, branch=branch, full_name=lead.full_name, phone=lead.phone,
                                        appointment_date=self.today + timedelta(days=1), appointment_time='10:00', status='booked')
        row = next(r for r in self.client.get(self.url).context['rows'] if r['id']==lead.pk)
        self.assertEqual(row['state_label'], 'نوبت داده شد')
        self.assertEqual(row['result'], 'پاسخ نداد')

    def test_filters_preserve_legacy_semantics_and_fail_closed(self):
        response = self.client.get(self.url, {'q': self.leads[0].phone})
        self.assertEqual(len(response.context['rows']), 1)
        for filters in ({'from':'bad'},{'flower':'invalid'},{'callback':'bad'},{'sort':'bad'},{'scope':'bad'}):
            response = self.client.get(self.url, filters)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.context['rows'], [])
        self.assertEqual(self.client.get(self.url, {'detail':-100}).status_code, 404)

    def test_history_bulk_query_count_does_not_scale_with_row_count(self):
        LeadFollowUpLog.objects.create(lead=self.leads[0], actor=self.worker, action='attempt', result='no_answer')
        LeadCallSession.objects.create(lead=self.leads[1], actor=self.worker, state='final', revision=1,
                                       data={'outcome':'answered'})
        with self.assertNumQueries(5):
            result = _history_for(self.leads)
            self.assertEqual(result[self.leads[0].pk]['attempts'], 1)
            self.assertEqual(result[self.leads[1].pk]['latest']['result'], 'گفت‌وگو انجام شد')
