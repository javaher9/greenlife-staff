from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (AgentOpportunity, AgentScanPulse, Branch, EmployeeProfile, FinancialTransaction,
                         ReferralLead, ReferralProfile, VisitAppointment)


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
        ReferralLead.objects.create(full_name='two', assigned_to=cls.other.profile,
            referrer=referrer, phone='09000000002', notes='[channel:website]')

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
        VisitAppointment.objects.filter(pk=booking.pk).update(status='cancelled')
        self.assertEqual(results()['detected']['booked'], 0)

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
