import hashlib,os
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from core.models import EmployeeProfile,PhoneAssistantKnowledge,PhoneAssistantProspect,PhoneVoiceSample,AuditLog

class AssistantDeskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        U=get_user_model();cls.owner=U.objects.create_user(username='drjavaherian');cls.admin=U.objects.create_user(username='desk-admin');cls.other=U.objects.create_user(username='desk-other')
        EmployeeProfile.objects.update_or_create(user=cls.admin,defaults={'role':'admin','is_active':True})
        PhoneVoiceSample.objects.create(assistant='rose',contents=b'fake-wave')
    def setUp(self):
        self.url=reverse('phone_assistant_desk')
        self.client.force_login(self.owner)
    def post(self,**body):return self.client.post(self.url,body)
    def test_layout_private_roles_and_disabled(self):
        r=self.client.get(self.url)
        for value in ('اتاق فرمان دستیارهای صوتی','بانک سؤال‌وجواب','میز تماس خروجی رز','تماس خودکار','هپی‌کال','نمونه قبلی رز'):self.assertContains(r,value)
        self.assertContains(self.client.get(reverse('phone_center')),self.url)
        self.client.force_login(self.other);self.assertEqual(self.client.get(self.url).status_code,403)
    def test_knowledge_draft_approve_archive(self):
        q={'action':'knowledge_save','assistant':'rose','question':'پرسش ساختگی','answer':'پاسخ ساختگی','status':'draft'}
        self.assertEqual(self.post(**q).status_code,302)
        obj=PhoneAssistantKnowledge.objects.get();self.assertEqual(obj.status,'draft')
        token='example-test-token';env={'VOICE_KNOWLEDGE_ENABLED':'1','VOICE_KNOWLEDGE_TOKEN_SHA256':hashlib.sha256(token.encode()).hexdigest()}
        with patch.dict(os.environ,env):
            read=lambda:self.client.get(reverse('phone_assistant_knowledge'),{'assistant':'rose'},HTTP_AUTHORIZATION='Bearer '+token)
            self.assertEqual(read().json()['items'],[])
            self.assertEqual(self.post(**{**q,'id':str(obj.pk),'status':'approved'}).status_code,302)
            self.assertEqual(len(read().json()['items']),1)
            self.assertEqual(self.post(**{**q,'id':str(obj.pk),'status':'archived'}).status_code,302)
            self.assertEqual(read().json()['items'],[])
            self.assertEqual(self.client.get(reverse('phone_assistant_knowledge'),{'assistant':'rose','token':token}).status_code,403)
        self.assertEqual(self.client.get(reverse('phone_assistant_knowledge'),{'assistant':'rose'}).status_code,403)
    def test_import_permission_and_dedup_do_not_requeue(self):
        self.assertEqual(self.post(action='prospect_import',numbers='09120000000',contact_permission='yes').status_code,200)
        self.assertFalse(PhoneAssistantProspect.objects.exists())
        self.assertEqual(self.post(action='prospect_import',numbers='09120000000\n+989120000000').status_code,302)
        p=PhoneAssistantProspect.objects.get();self.assertEqual(p.status,'review');self.assertFalse(p.contact_permission)
        self.assertEqual(self.post(action='prospect_import',numbers='09120000001',consent_source='رضایت ساختگی',contact_permission='yes').status_code,302)
        obj=PhoneAssistantProspect.objects.get(phone='09120000001');self.assertEqual(obj.status,'ready');self.assertEqual(obj.sms_status,'not_asked');self.assertEqual(obj.attempts,0)
        self.assertEqual(self.post(action='prospect_stop',id=str(obj.pk)).status_code,302)
        self.assertEqual(self.post(action='prospect_import',numbers=obj.phone,consent_source='رضایت ساختگی',contact_permission='yes').status_code,302)
        obj.refresh_from_db();self.assertTrue(obj.do_not_contact);self.assertEqual(obj.status,'cancelled')
        self.assertEqual(PhoneAssistantProspect.objects.count(),2)
    def test_admin_cannot_edit_or_read_recording_and_no_public_phone(self):
        p=PhoneAssistantProspect.objects.create(phone='09120000002',status='interested',recording_data=b'OggSexample',recording_consent=True,summary='جزئیات خصوصی')
        recording=reverse('phone_assistant_recording',args=[p.pk])
        self.assertEqual(self.client.get(recording).status_code,200)
        self.client.force_login(self.admin);r=self.client.get(self.url)
        self.assertEqual(r.status_code,200);self.assertNotContains(r,p.phone);self.assertNotContains(r,'جزئیات خصوصی')
        self.assertEqual(self.client.get(recording).status_code,403)
        self.assertEqual(self.post(action='prospect_stop',id=str(p.pk)).status_code,403)
    def test_without_recording_consent_denied(self):
        p=PhoneAssistantProspect.objects.create(phone='09120000003',recording_data=b'OggSexample')
        self.assertEqual(self.client.get(reverse('phone_assistant_recording',args=[p.pk])).status_code,404)
