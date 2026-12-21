from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.call_plaque_models import LeadCallSession
from core.models import (AgentOpportunity, AgentScanPulse, Branch, EmployeeProfile, FinancialTransaction,
                         LeadFollowUpLog, ReferralLead, ReferralProfile, VisitAppointment)


class AgentOfficeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(name='office test')

        def user(name, role, branch=None):
            instance = User.objects.create_user('office-' + name)
            EmployeeProfile.objects.update_or_create(user=instance,
                defaults={'role': role, 'branch': branch, 'is_active': True})
            return User.objects.get(pk=instance.pk)
        cls.admin = user('admin', 'admin')
        cls.manager = user('manager', 'manager', cls.branch)
        cls.flower = user('one', 'call_center', cls.branch)
        cls.other = user('two', 'call_center')
        referrer = ReferralProfile.objects.create(user=cls.flower, referral_code='office-test')
        cls.lead = ReferralLead.objects.create(full_name='one', assigned_to=cls.flower.profile,
            referrer=referrer, phone='09000000001', source_url='https://greenlifeclinics.com/instagram/ads/')
        cls.second = ReferralLead.objects.create(full_name='two', assigned_to=cls.other.profile,
            referrer=referrer, phone='09000000002', notes='[channel:website]')

    def test_scoped_first_call_recovery(self):
        url = reverse('agent_office')
        params = {'desk': 'first', 'recover': self.flower.profile.pk}
        self.client.force_login(self.manager)
        old = timezone.now() - timedelta(days=15)
        lead = ReferralLead.objects.filter(pk=self.lead.pk)
        lead.update(created_at=old, assigned_at=old)
        self.assertEqual(self.client.get(url, {'desk': 'first'}).json()['counts']['first'], 0)
        self.assertEqual([r['id'] for r in self.client.get(url, params).json()['rows']], [self.lead.pk])
        foreign = dict(params, recover=self.other.profile.pk)
        self.assertEqual(self.client.get(url, foreign).json()['rows'], [])
        self.assertEqual(self.client.get(url, dict(params, recover='bad')).status_code, 400)
        from core.call_plaque_models import LeadCallProfile
        LeadCallProfile.objects.update_or_create(lead=self.lead, defaults={'do_not_contact': True})
        self.assertEqual(self.client.get(url, params).json()['rows'], [])
        self.client.force_login(self.flower)
        self.assertEqual(self.client.get(reverse('agent_priorities'), foreign).status_code, 400)

    def test_operator_recovery_follows_current_work_and_uses_own_records_only(self):
        self.client.force_login(self.flower)
        url = reverse('agent_priorities')
        old = timezone.now() - timedelta(days=12)
        ReferralLead.objects.filter(pk=self.second.pk).update(created_at=old, assigned_at=old)
        params = {'desk': 'backlog', 'flower': self.other.profile.pk}
        self.assertEqual(self.client.get(url, params).json()['rows'], [])
        auto = {'desk': 'auto', 'fallback': '1'}
        self.assertNotIn('backlog', self.client.get(url, auto).json())
        lead = ReferralLead.objects.filter(pk=self.lead.pk)
        lead.update(created_at=old, assigned_at=old)
        for query in (params, auto):
            data = self.client.get(url, query).json()
            self.assertEqual(data['backlog'], 1)
            self.assertEqual([r['url'] for r in data['rows']],
                             [reverse('call_center_lead', args=[self.lead.pk])])
        lead.update(status='contacted')
        self.assertEqual(self.client.get(url, auto).json()['rows'], [])

    def test_member_can_only_view_their_own_priority_list(self):
        url = reverse('agent_priorities')
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.flower)
        self.assertEqual(self.client.get(reverse('agent_office')).status_code, 403)
        r = self.client.get(url, {'flower': self.other.profile.pk, 'view': 'results'})
        self.assertIn('no-store', r['Cache-Control'])
        self.assertNotContains(r, self.lead.phone)
        self.assertEqual([row['url'] for row in r.json()['rows']], [reverse('call_center_lead', args=[self.lead.pk])])
        self.assertNotIn('finance', r.json())
        self.assertNotIn('desks', r.json())
        self.assertEqual(r.json()['selected'], 'auto')
        self.assertEqual(r.json()['rows'][0]['desk'], 'first')
        self.assertEqual(self.client.post(url).status_code, 405)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_manager_scope_and_filters(self):
        url = reverse('agent_office')
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(url).json()['counts']['first'], 1)
        report = self.client.get(url, {'view': 'results'}).json()
        self.assertFalse(report['finance'])
        self.assertNotIn('millions', report['incoming'])
        self.assertEqual(report['incoming']['total'], 1)
        EmployeeProfile.objects.filter(pk=self.manager.profile.pk).update(branch=None)
        self.assertEqual(self.client.get(url).json()['rows'], [])
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url, {'channel': 'website'}).json()['counts']['first'], 1)
        for invalid in ({'desk': 'xx'}, {'channel': 'xx'}, {'page': '-1'}, {'days': '10'}):
            self.assertEqual(self.client.get(url, invalid).status_code, 400)
        self.assertFalse(self.client.get(url).json()['healthy'])
        AgentScanPulse.objects.create(pk=1, checked_at=timezone.now())
        self.assertTrue(self.client.get(url).json()['healthy'])

    def test_first_detection_outcomes_and_single_source_attribution(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        ReferralLead.objects.filter(pk=self.lead.pk).update(created_at=now-timedelta(hours=3))
        AgentOpportunity.objects.create(lead=self.lead, desk='first', detected_at=now-timedelta(hours=1))
        booking = VisitAppointment.objects.create(lead=self.lead, branch=self.branch, full_name='one',
            phone=self.lead.phone, appointment_date=timezone.localdate(), appointment_time=time(10))
        for amount, status, minutes in [(1,'approved',80), (2,'approved',30), (3,'approved',20), (4,'pending',10)]:
            FinancialTransaction.objects.create(source='manual', entry_type='inc', review_status=status,
                amount=amount*10000000, occurred_at=now-timedelta(minutes=minutes),
                raw_data={'payment_kind': 'call_center_deposit', 'lead_id': self.lead.pk})
        def results():
            return self.client.get(reverse('agent_office'), {'view':'results'}).json()
        report = results()
        self.assertEqual(report['incoming']['total'], 2)
        self.assertEqual([row['key'] for row in report['channels']], ['advertising','website'])
        self.assertEqual(float(report['incoming']['millions']), 6)
        self.assertEqual(report['detected']['booked'], 1)
        self.assertEqual(report['detected']['paid'], 1)
        self.assertEqual(float(report['detected']['millions']), 5)
        desks = {row['key']: row for row in report['desks']}
        self.assertEqual(set(desks), {'due', 'retry', 'first', 'unassigned'})
        self.assertEqual(desks['first'], dict(key='first', **report['detected']))
        self.assertEqual(desks['first']['contacted'], 0)
        for key in ('due', 'retry', 'unassigned'):
            self.assertTrue(all(Decimal(desks[key][field]) == 0 for field in report['detected']))
        VisitAppointment.objects.filter(pk=booking.pk).update(status='cancelled')
        self.assertEqual(results()['detected']['booked'], 0)

    def test_desk_attempts_are_timed_unique_and_scoped_to_the_original_desk(self):
        self.client.force_login(self.admin)
        now = timezone.now()
        detected = now - timedelta(hours=1)
        AgentOpportunity.objects.create(lead=self.lead, desk='due', detected_at=detected)
        AgentOpportunity.objects.create(lead=self.second, desk='retry', detected_at=detected)
        ReferralLead.objects.filter(pk=self.second.pk).update(created_at=now - timedelta(days=14))
        # Multiple records for one attempt count once, including an unanswered call.
        LeadFollowUpLog.objects.create(lead=self.lead, action='attempt', result='no_answer')
        LeadCallSession.objects.create(lead=self.lead, state='final', revision=1, data={'outcome': 'no_answer'})
        LeadFollowUpLog.objects.create(lead=self.lead, action='attempt')
        LeadFollowUpLog.objects.create(lead=self.second, action='updated', result='follow_up')
        LeadFollowUpLog.objects.create(lead=self.second, action='scheduled', result='follow_up')
        LeadCallSession.objects.create(lead=self.second, state='draft', revision=1)
        for stamp in (detected - timedelta(minutes=1), now + timedelta(hours=1)):
            log = LeadFollowUpLog.objects.create(lead=self.second, action='attempt')
            LeadFollowUpLog.objects.filter(pk=log.pk).update(created_at=stamp)
            plaque = LeadCallSession.objects.create(lead=self.second, state='final', revision=2,
                                                      data={'outcome': 'answered'})
            LeadCallSession.objects.filter(pk=plaque.pk).update(created_at=stamp)
        for lead, amount in [(self.lead, 5000000), (self.second, 2000000)]:
            FinancialTransaction.objects.create(source='manual', entry_type='inc', review_status='approved',
                amount=amount, occurred_at=now, raw_data={'payment_kind':'call_center_deposit', 'lead_id':lead.pk})

        def results():
            report = self.client.get(reverse('agent_office'), {'view':'results'}).json()
            for field, value in report['detected'].items():
                self.assertEqual(sum(Decimal(r[field]) for r in report['desks']), Decimal(value), field)
            return report, {row['key']: row for row in report['desks']}

        report, desks = results()
        self.assertEqual(report['detected']['total'], 2)
        self.assertEqual(report['incoming']['total'], 1)
        self.assertEqual(report['detected']['contacted'], 1)
        self.assertEqual(desks['due']['contacted'], 1)
        self.assertEqual(desks['retry']['contacted'], 0)
        self.assertEqual(Decimal(desks['due']['millions']), Decimal('0.5'))
        self.assertEqual(Decimal(desks['retry']['millions']), Decimal('0.2'))
        LeadCallSession.objects.create(lead=self.second, state='final', revision=3, data={'outcome':'answered'})
        report, desks = results()
        self.assertEqual(desks['retry']['contacted'], 1)
        self.assertEqual(report['detected']['contacted'], 2)

        self.client.force_login(self.manager)
        report, desks = results()
        self.assertEqual(report['detected'], dict(total=1, contacted=1, booked=0))
        self.assertEqual(desks['retry']['total'], 0)
        self.assertFalse(report['finance'])
        for bucket in [report['detected'], report['incoming'], *report['desks'], *report['channels']]:
            self.assertNotIn('paid', bucket)
            self.assertNotIn('millions', bucket)

    def test_pending_desk_rechecks_time_window_current_eligibility_and_access(self):
        self.client.force_login(self.admin)
        url = reverse('agent_office')
        for invalid in ({'pending':'auto'}, {'pending':''}, {'pending':'xx'},
                        {'pending':'first', 'channel':'website'}, {'pending':'due', 'view':'results'},
                        {'pending':['due', 'retry']}):
            self.assertEqual(self.client.get(url, invalid).status_code, 400)

        now = timezone.now()
        AgentOpportunity.objects.create(lead=self.lead, desk='first', detected_at=now - timedelta(days=2))
        AgentOpportunity.objects.create(lead=self.second, desk='retry', detected_at=now - timedelta(minutes=10))
        ReferralLead.objects.filter(pk=self.lead.pk).update(
            status='contacted', created_at=now - timedelta(days=3), next_follow_up=timezone.localdate())
        LeadFollowUpLog.objects.create(lead=self.lead, action='scheduled', result='follow_up')

        def queue(key='first', **params):
            response = self.client.get(url, {'pending':key, **params})
            self.assertEqual(response.status_code, 200)
            return response.json()['rows']

        self.assertEqual(queue(days='1'), [])
        row, = queue(days='7')
        self.assertEqual((row['id'], row['desk']), (self.lead.pk, 'due'))
        self.assertEqual(queue('due'), [])
        self.assertEqual(queue(desk='first'), [])
        self.assertEqual([r['id'] for r in queue('retry')], [self.second.pk])
        self.client.force_login(self.manager)
        self.assertEqual(queue('retry'), [])
        self.assertEqual([r['id'] for r in queue()], [self.lead.pk])
        self.client.force_login(self.admin)
        ReferralLead.objects.filter(pk=self.second.pk).update(status='lost')
        self.assertEqual(queue('retry'), [])
        LeadFollowUpLog.objects.create(lead=self.lead, action='attempt', result='no_answer')
        self.assertEqual(queue(), [])
        ReferralLead.objects.filter(pk=self.second.pk).update(status='new')
        self.assertEqual([r['id'] for r in queue('retry')], [self.second.pk])
        VisitAppointment.objects.create(lead=self.second, branch=self.branch, full_name='two',
            phone=self.second.phone, appointment_date=timezone.localdate(), appointment_time=time(10))
        self.assertEqual(queue('retry'), [])

    def test_campaign_qr_preserves_attribution_through_the_public_form(self):
        from urllib.parse import urlsplit
        from unittest.mock import patch
        url = reverse('agent_campaign')
        params = {'code': 'fair-01'}
        self.client.force_login(self.flower)
        self.assertEqual(self.client.get(url, params).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url, {'code': '../test'}).status_code, 400)
        link = urlsplit(self.client.get(url, params).json()['link'])
        self.assertEqual(link.path, reverse('website_public_lead'))
        png = self.client.get(url, dict(params, format='png'))
        self.assertTrue(png.content.startswith(b'\x89PNG'))
        self.client.logout()
        with patch('core.website_public_lead_views._assign_lead'):
            self.client.post(link.path + '?' + link.query, {'full_name':'آزمون کمپین', 'phone':'09123456718'})
        lead = ReferralLead.objects.get(phone='09123456718')
        ReferralLead.objects.filter(pk=lead.pk).update(assigned_to=self.flower.profile)
        self.client.force_login(self.admin)
        office = reverse('agent_office')
        report = self.client.get(office, {'view':'results'}).json()
        self.assertEqual(report['incoming']['total'], 3)
        self.assertIn('link-fair-01', [r['key'] for r in report['channels']])
        queue = self.client.get(office, {'channel':'link-fair-01'}).json()
        self.assertEqual([r['id'] for r in queue['rows']], [lead.pk])
        self.assertEqual(self.client.get(office, {'channel':'campaign'}).json()['rows'], [])
