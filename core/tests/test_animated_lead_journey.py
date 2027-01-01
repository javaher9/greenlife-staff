from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.animated_lead_journey import flower_waits
from core.call_plaque_models import LeadCallSession
from core.models import (
    Branch, EmployeeProfile, FinancialTransaction, LeadFollowUpLog, ReferralLead, ReferralProfile,
    VisitAppointment,
)


class AnimatedLeadJourneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user('journey-admin')
        EmployeeProfile.objects.update_or_create(user=cls.admin, defaults={'role': 'admin'})
        cls.branch = Branch.objects.create(name='Journey test')
        cls.operator = User.objects.create_user('journey-operator')
        cls.flower, _ = EmployeeProfile.objects.update_or_create(
            user=cls.operator, defaults={'role': 'call_center', 'branch': cls.branch})
        cls.referrer = ReferralProfile.objects.create(user=cls.operator, referral_code='journey-tests')

    def lead(self, name, **values):
        return ReferralLead.objects.create(referrer=self.referrer, full_name=name, phone='',
                                           assigned_to=self.flower, **values)

    def detail(self, source='greenlifeclinics.com', **filters):
        return self.client.get(reverse('animated_agents'), {'source': source, 'period': 'all', **filters})

    def test_bees_queue_uses_scoped_uncontacted_leads(self):
        self.client.force_login(self.admin)
        source = '@greenlife.bees'
        url = 'https://www.instagram.com/greenlife.bees/'
        self.lead('pending', source_url=url)
        self.lead('attempted', source_url=url, contact_result='no_answer')
        self.lead('different', source_url='https://www.instagram.com/greenlife.cafe/')
        result = self.detail(source, period='waiting').json()
        self.assertEqual([row['name'] for row in result['journey']['rows']], ['pending'])
        self.assertIsNone(result['crm'])
        self.assertEqual(self.detail(period='waiting').status_code, 400)
        self.client.force_login(self.operator)
        self.assertEqual(self.detail(source, period='waiting').status_code, 403)

    def test_wait_requires_no_call_or_booking_and_keeps_original_legacy_age(self):
        now = timezone.now()
        untouched = self.lead('legacy')
        ReferralLead.objects.filter(pk=untouched.pk).update(created_at=now - timedelta(hours=25))
        self.lead('assigned', assigned_at=now - timedelta(minutes=35))
        self.lead('old result', contact_result='no_answer')
        self.lead('booked', first_appointment_by=self.operator)
        LeadFollowUpLog.objects.create(lead=self.lead('attempt'), action='attempt')
        LeadCallSession.objects.create(lead=self.lead('final'), state='final', revision=1)
        LeadCallSession.objects.create(lead=self.lead('draft'), state='draft', revision=1)
        result = flower_waits(ReferralLead.objects.all(), EmployeeProfile.objects.all(), now)
        self.assertEqual(result[self.flower.pk], {'count': 3, 'oldestMinutes': 1500})

    def test_deposits_before_booking_and_duplicate_receipts_are_counted_per_lead(self):
        self.client.force_login(self.admin)
        url = 'https://www.greenlifeclinics.com/service'
        direct = self.lead('direct', source_url=url, contact_result='no_answer')
        booked = self.lead('booked', source_url=url)
        self.lead('other', source_url=url.replace('.com', '.com.example'))
        appt = VisitAppointment.objects.create(lead=booked, branch=self.branch, full_name='booked',
                    phone='09000000000', appointment_date=timezone.localdate(), appointment_time=time(10))
        for status in ('pending', 'pending', 'cancelled'):
            FinancialTransaction.objects.create(source='manual', entry_type='inc', review_status=status,
                occurred_at=timezone.now(), amount=100, raw_data={'payment_kind':'call_center_deposit','lead_id':direct.pk})
        FinancialTransaction.objects.create(source='manual', entry_type='inc', review_status='approved',
            occurred_at=timezone.now(), amount=200, appointment=appt, sale_origin='afsariyeh', service='بیعانه')
        journey = self.detail().json()['journey']
        self.assertEqual(journey['totals'], dict(total=2, assigned=2, waiting=0, contacted=1, booked=1, pending=1, approved=1))
        rows = {row['name']:row for row in journey['rows']}
        self.assertTrue(rows['direct']['pending'])
        self.assertFalse(rows['direct']['booked'])
        self.assertTrue(rows['booked']['approved'])
        self.assertFalse(rows['booked']['pending'])

    def test_exact_page_cohort_pagination_and_authorization(self):
        self.client.force_login(self.admin)
        source = '@greenlifeclinics.slim'
        for i in range(13):
            self.lead(str(i), source_url='https://www.instagram.com/greenlifeclinics.slim/')
        self.lead('other', source_url='https://www.instagram.com/greenlifeclinics.slimmer/')
        one = self.detail(source).json()['journey']
        two = self.detail(source, before=str(one['next'])).json()['journey']
        self.assertEqual(one['totals']['total'], 13)
        self.assertEqual(len(one['rows']), 12)
        self.assertEqual([r['name'] for r in two['rows']], ['0'])
        self.assertIsNone(two['next'])
        ReferralLead.objects.update(created_at=timezone.now() - timedelta(days=2))
        self.assertEqual(self.detail(source, period='today').json()['journey']['totals']['total'], 0)
        self.assertEqual(self.detail(source, before='bad').status_code, 400)
        self.client.force_login(self.operator)
        self.assertEqual(self.detail(source).status_code, 403)
        self.flower.role = 'manager'
        self.flower.save(update_fields=['role'])
        other = self.lead('no owner', source_url='https://www.instagram.com/greenlifeclinics.slim/')
        ReferralLead.objects.filter(pk=other.pk).update(assigned_to=None)
        filtered = self.detail(source).json()['journey']
        self.assertEqual(filtered['totals']['total'], 13)
        self.assertNotIn('pending', filtered['totals'])
