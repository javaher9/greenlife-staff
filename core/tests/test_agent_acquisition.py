from datetime import time, timedelta
from unittest.mock import patch
from urllib.parse import quote

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.agent_acquisition import AGENTS, EVENT_SOURCE
from core.models import (AgentIntake, Branch, EmployeeProfile, FinancialTransaction, LeadFollowUpLog,
                         ReferralLead, VisitAppointment)


class AcquisitionTests(TestCase):
    def setUp(self):
        self.payload = {'full_name':'نمونه', 'phone':'۰۹۱۲۰۰۰۰۱۸۱', 'topic':'1'}
        self.url = reverse('agent_landing', args=['price'])
        self.office = reverse('agent_office')
        router = patch('core.agent_intake.assign_external_lead', return_value=None)
        self.route = router.start()
        self.addCleanup(router.stop)

    def user(self, role, branch=None):
        u = User.objects.create_user(username='acq-' + role)
        EmployeeProfile.objects.update_or_create(user=u, defaults={
            'role':role, 'is_active':True, 'branch':branch,
        })
        return User.objects.get(pk=u.pk)

    def report(self):
        res = self.client.get(self.office, {'view':'acquisition','days':'30'})
        self.assertIn('no-store', res['Cache-Control'])
        self.assertNotContains(res, self.payload['full_name'])
        self.assertNotContains(res, '09120000181')
        return res.json()

    def test_public_form_only_captures_a_valid_explicit_request(self):
        for key in AGENTS:
            res = self.client.get(reverse('agent_landing', args=[key]))
            self.assertContains(res, 'با من تماس بگیرید')
            self.assertContains(res, 'csrfmiddlewaretoken')
        self.assertEqual(self.client.get(reverse('agent_landing', args=['unknown'])).status_code,404)
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url,self.payload).status_code,403)
        for invalid in ({'phone':'1234567890'},{'topic':'made-up'}, {'company_url':'spam'}):
            self.client.post(self.url, dict(self.payload, **invalid))
        self.assertFalse(ReferralLead.objects.exists())
        response = self.client.post(self.url, dict(self.payload,agent='branch'))
        self.assertContains(response, reverse('agent_landing', args=['friend']))
        self.assertNotContains(response,'09120000181')
        lead = ReferralLead.objects.get()
        self.assertEqual(lead.agent_intake.agent,'price')
        self.assertIn('جلسات دستگاه', lead.interested_service)
        self.route.assert_called_once_with(lead,'website')
        self.client.post(reverse('agent_landing',args=['guide']),self.payload)
        self.assertEqual(AgentIntake.objects.count(),1)

    def test_existing_event_qr_is_preserved_and_regular_forms_do_not_get_credit(self):
        url = reverse('website_public_lead')
        self.client.post(url + '?page=' + quote(EVENT_SOURCE, safe=''), self.payload)
        lead = ReferralLead.objects.get()
        self.assertEqual((lead.agent_intake.agent,lead.source_url),('event', EVENT_SOURCE))
        with patch('core.website_public_lead_views._assign_lead'):
            self.client.post(url, dict(self.payload,phone='09120000182'))
        self.assertEqual(ReferralLead.objects.count(),2)
        self.assertEqual(AgentIntake.objects.count(),1)

    def test_first_phone_to_approved_revenue_and_returning_requests(self):
        self.client.post(self.url, self.payload)
        lead = ReferralLead.objects.get()
        self.client.force_login(self.user('admin'))
        began = self.report()
        self.assertEqual((began['totals']['fresh'],began['totals']['pending']),(1,1))
        branch = Branch.objects.create(name='acq')
        flower = self.user('call_center',branch)
        ReferralLead.objects.filter(pk=lead.pk).update(assigned_to=flower.profile,
                                                       created_at=timezone.now()-timedelta(days=2))
        choice = {'acquired':'price','days':'30'}
        self.assertEqual([r['id'] for r in self.client.get(self.office,choice).json()['rows']],[lead.pk])
        self.assertEqual(self.client.get(self.office,dict(choice,days='1')).json()['rows'],[])
        self.client.post(reverse('agent_landing',args=['guide']),self.payload)
        self.assertEqual(AgentIntake.objects.filter(fresh=False).count(),1)
        LeadFollowUpLog.objects.create(lead=lead,action='attempt',result='no_answer')
        visit = VisitAppointment.objects.create(lead=lead,branch=branch,appointment_date=timezone.localdate(),
            appointment_time=time(10),status='completed',full_name=lead.full_name,phone=lead.phone)
        FinancialTransaction.objects.create(appointment=visit,source='manual',entry_type='inc',
            review_status='approved',amount=25000000,occurred_at=timezone.now())
        result = self.report()
        totals = result['totals']
        self.assertEqual([totals[k] for k in ('fresh','returning','delivered','contacted','booked','sold')],[1]*6)
        self.assertEqual(float(totals['salesMillions']),2.5)
        by_agent = {a['key']:a for a in result['agents']}
        self.assertEqual(by_agent['guide']['fresh'],0)
        self.assertEqual(by_agent['guide']['returning'],1)
        self.assertEqual(float(by_agent['price']['flowers'][0]['salesMillions']),2.5)
        self.assertEqual(self.client.get(self.office,choice).json()['rows'],[])
        self.client.force_login(flower)
        self.assertEqual(self.client.get(self.office,{'view':'acquisition'}).status_code,403)
        self.client.force_login(self.user('manager',branch))
        scoped = self.report()
        self.assertFalse(scoped['finance'])
        self.assertNotIn('salesMillions',str(scoped))
        self.assertEqual(scoped['totals']['returning'],0)
        self.assertEqual(scoped['totals']['delivered'],1)

    def test_idle_visitor_assistance_does_not_replace_campaign_attribution(self):
        url = reverse('website_public_lead')
        page = 'https://greenlifeclinics.com/contact-us/'
        self.assertContains(self.client.get(url, {'page':page}), 'id="gl-choices" hidden')
        for args in ({'page':page+'?utm_source=ad'},{'utm_source':'ad'}, {'page':EVENT_SOURCE}):
            self.assertNotContains(self.client.get(url, args), 'id="gl-choices"')
        self.assertFalse(ReferralLead.objects.exists())

    def test_isolated_agent_filter(self):
        self.client.force_login(self.user('admin'))
        for invalid in ({'acquired':'none'}, {'acquired':'guide','pending':'first'},
                        {'acquired':'price','channel':'website'}, {'view':'acquisition','days':'100'},
                        {'acquired':'price','view':'results'}, {'acquired':['price','guide']}):
            self.assertEqual(self.client.get(self.office,invalid).status_code,400)


class HypnosisCallbackTests(TestCase):
    def test_explicit_consent_and_branch_preference(self):
        url = reverse('agent_landing', args=['hypnosis'])
        data = {'full_name':'نمونه آزمایشی','phone':'۰۹۱۲۰۰۰۰۱۸۸','topic':'1','interested_service':'UNTRUSTED HEALTH TEXT'}
        response = self.client.get(url)
        self.assertContains(response, 'درخواست جلسه حضوری هیپنوتیزم')
        self.assertContains(response, 'contact_consent')
        self.assertNotContains(response, 'name="interested_service"')
        self.assertFalse(ReferralLead.objects.exists())
        self.assertEqual(Client(enforce_csrf_checks=True).post(url, data).status_code,403)
        self.client.post(url, data)
        self.assertFalse(ReferralLead.objects.exists())
        with patch('core.agent_intake.assign_external_lead', return_value=None) as route:
            response = self.client.post(url, dict(data,contact_consent='on'))
            self.assertContains(response, 'تأیید نوبت نیست')
            lead = ReferralLead.objects.get()
            self.assertEqual(lead.agent_intake.agent, 'hypnosis')
            self.assertEqual(lead.interested_service, 'هیپنوتیزم حضوری · پونک')
            self.assertNotIn('UNTRUSTED HEALTH TEXT', lead.notes)
            route.assert_called_once_with(lead,'website')
            self.client.post(url, dict(data,contact_consent='on'))
            self.assertEqual(ReferralLead.objects.count(),1)
            self.assertEqual(VisitAppointment.objects.count(),0)
