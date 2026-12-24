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
        self.assertContains(r,'class="app-sidebar"'); self.assertContains(r,'viewBox="0 0 60 60"'); self.assertContains(r,'x="0" y="0" width="60" height="60"')
        self.assertContains(r,'<div class="va-bar">')
        self.assertContains(r,'<div class="va-nav" role="navigation"')
        self.assertNotContains(r,'<header class="bar">')
        self.assertNotContains(r,'<nav class="nav">')
        self.assertContains(r,'class="va-kpi"')
        self.assertContains(r,'background:#20384e!important')
        self.assertContains(r,'-webkit-text-fill-color:#d1e5f6!important')

        self.assertContains(r,'color:#a9d9ff!important')

        for value in ('اتاق فرمان دستیارهای صوتی','بانک سؤال‌وجواب','میز تماس خروجی دستیارها','تماس خودکار','هپی‌کال','نمونه قبلی رز','گوش دادن زنده','جدول عملکرد روزانه'):self.assertContains(r,value)
        self.assertContains(self.client.get(reverse('phone_center')),self.url)
        self.client.force_login(self.other);self.assertEqual(self.client.get(self.url).status_code,403)
    def test_davoodi_is_builtin_and_separately_scoped(self):
        from core.phone_assistant_desk_models import assistant_label
        from core.models import PhoneAssistantCallEvent
        from django.utils import timezone
        sample=PhoneVoiceSample.objects.create(assistant='davoodi',contents=b'fake-wave')
        prospect=PhoneAssistantProspect.objects.create(phone='09120000089',assistant='davoodi')
        PhoneAssistantCallEvent.objects.create(prospect=prospect,assistant='davoodi',occurred_at=timezone.now(),answered=True)
        response=self.client.get(self.url)
        self.assertContains(response,'class="lane assistant-davoodi"')
        self.assertContains(response,'href="#desk-flower-davoodi"')
        self.assertContains(response,'تماس اول خروجی، معرفی مجموعه و نوبت‌دهی')
        self.assertContains(response,reverse('phone_voice_sample',args=[sample.pk]))
        candidate=next(a for a in response.context['assistants'] if a['id']=='davoodi')
        self.assertEqual(candidate['today']['called'],1)
        self.assertEqual(candidate['state'],'unverified')
        self.assertEqual(assistant_label('davoodi'),'داوودی')
        self.assertEqual(self.post(action='profile_add',slug='davoodi',name='تکراری',role='آزمون').status_code,200)
        self.assertEqual(self.post(action='knowledge_save',assistant='davoodi',question='پرسش آزمون',answer='پاسخ آزمون',status='draft').status_code,302)
        self.assertEqual(PhoneAssistantKnowledge.objects.get().assistant,'davoodi')

    def test_shared_rose_davoodi_knowledge_scope(self):
        page=self.client.get(self.url)
        self.assertIn(('rose-davoodi','رز و داوودی'),page.context['scopes'])
        self.assertNotIn(('rose','رز'),page.context['scopes'])
        self.assertNotIn(('davoodi','داوودی'),page.context['scopes'])
        self.assertIn('rose',{a['id'] for a in page.context['roster']})
        self.assertIn('davoodi',{a['id'] for a in page.context['roster']})
        self.assertEqual(self.post(action='profile_add',slug='rose-davoodi',name='آزمون',role='آزمون').status_code,200)
        self.assertEqual(self.post(action='knowledge_save',assistant='rose-davoodi',question='سؤال گروه',answer='جواب گروه',status='approved').status_code,302)
        PhoneAssistantKnowledge.objects.create(assistant='rose',question='سؤال قدیمی رز',answer='جواب رز',status='approved')
        PhoneAssistantKnowledge.objects.create(assistant='davoodi',question='سؤال قدیمی داوودی',answer='جواب داوودی',status='approved')
        PhoneAssistantKnowledge.objects.create(assistant='rose-davoodi',question='پیش نویس',answer='منتظر',status='draft')
        PhoneAssistantKnowledge.objects.create(assistant='yasaman',question='خصوصی یاسمن',answer='جواب یاسمن',status='approved')
        token='test-shared'
        with patch.dict(os.environ,{'VOICE_KNOWLEDGE_ENABLED':'1','VOICE_KNOWLEDGE_TOKEN_SHA256':hashlib.sha256(token.encode()).hexdigest()}):
            read=lambda scope:self.client.get(reverse('phone_assistant_knowledge'),{'assistant':scope},HTTP_AUTHORIZATION='Bearer '+token)
            rose=read('rose').json()['items'];davoodi=read('davoodi').json()['items']
            self.assertEqual(rose,davoodi)
            self.assertEqual({i['question'] for i in rose},{'سؤال گروه','سؤال قدیمی رز','سؤال قدیمی داوودی'})
            self.assertEqual({i['question'] for i in read('yasaman').json()['items']},{'خصوصی یاسمن'})
            self.assertEqual(read('rose-davoodi').status_code,400)
        page=self.client.get(self.url)
        self.assertContains(page,'رز و داوودی')
        self.assertEqual(PhoneAssistantKnowledge.objects.get(question='سؤال قدیمی داوودی').get_knowledge_scope(),'rose-davoodi')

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

    def test_daily_stats_are_assistant_and_day_specific(self):
        from core.models import PhoneAssistantCallEvent
        from django.utils import timezone
        from datetime import timedelta
        p=PhoneAssistantProspect.objects.create(phone='09120000011',assistant='rose',status='ready',contact_permission=True)
        other=PhoneAssistantProspect.objects.create(phone='09120000012',assistant='yasaman',status='ready',contact_permission=True)
        PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,interested=True)
        PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=False)
        PhoneAssistantCallEvent.objects.create(prospect=other,assistant='yasaman',occurred_at=timezone.now()-timedelta(days=1),answered=True)
        r=self.client.get(self.url,{'days':2}); rows=r.context['daily_rows']
        self.assertEqual(len(rows),8)
        rose,yas,cam,davoodi=rows[:4]
        self.assertEqual((davoodi['assistant'],davoodi['name'],davoodi['called']),('davoodi','داوودی',0))
        self.assertEqual((rose['assigned'],rose['called'],rose['attempts'],rose['answered']), (1,1,2,1))
        self.assertEqual((yas['assigned'],yas['called'],cam['called']),(1,0,0))
        self.assertEqual(rows[5]['answered'],1)
        self.assertEqual(r.context['today_stats']['called'],1)

    def test_event_recordings_and_sms_require_consent(self):
        from core.models import PhoneAssistantCallEvent
        from django.db import IntegrityError,transaction
        from django.utils import timezone
        p=PhoneAssistantProspect.objects.create(phone='09120000013',assistant='rose')
        with self.assertRaises(IntegrityError),transaction.atomic():
            PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,sms_sent=True)
        with self.assertRaises(IntegrityError),transaction.atomic():
            PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,recording_data=b'OggSexample')
        event=PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,recording_consent=True,recording_data=b'OggSexample',sms_consent=True,sms_consent_at=timezone.now(),sms_sent=True)
        self.assertEqual(self.client.get(reverse('phone_assistant_call_recording',args=[event.pk])).status_code,200)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('phone_assistant_call_recording',args=[event.pk])).status_code,403)

    def test_roster_extensible_and_fresh_status_only(self):
        from core.models import PhoneAssistantProfile
        from django.utils import timezone
        from datetime import timedelta
        r=self.client.get(self.url)
        self.assertContains(r,'ورود مستقیم به مکالمه')
        self.assertEqual([a['state'] for a in r.context['assistants']],['unverified']*4)
        self.assertEqual(self.post(action='profile_add',slug='newflower',name='گل آزمایشی',role='هماهنگی آزمون').status_code,302)
        new=PhoneAssistantProfile.objects.get(slug='newflower');self.assertEqual(new.runtime_state,'offline')
        self.assertEqual(len(self.client.get(self.url,{'days':1}).context['daily_rows']),5)
        new.runtime_state='analyzing';new.heartbeat_at=timezone.now()-timedelta(minutes=3);new.save()
        self.assertEqual(self.client.get(self.url).context['assistants'][-1]['state'],'unverified')
        new.heartbeat_at=timezone.now();new.save()
        self.assertEqual(self.client.get(self.url).context['assistants'][-1]['state'],'analyzing')

    def test_targets_and_private_transcript_analysis(self):
        from core.models import PhoneAssistantCallEvent,PhoneAssistantProfile
        from django.db import IntegrityError,transaction
        from django.utils import timezone
        self.assertEqual(self.post(action='profile_target',assistant='rose',call_target=20,appointment_target=5).status_code,302)
        self.assertEqual(PhoneAssistantProfile.objects.get(slug='rose').daily_call_target,20)
        p=PhoneAssistantProspect.objects.create(phone='09120000014',assistant='rose')
        with self.assertRaises(IntegrityError),transaction.atomic():
            PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,transcript='متن بدون رضایت')
        call=PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True,transcription_consent=True,transcript='دستیار: سلام.\nمخاطب: هزینه زیاده.',duration_seconds=10)
        r=self.client.get(reverse('phone_assistant_call_detail',args=[call.pk]));self.assertContains(r,'هزینه زیاده'); self.assertContains(r,'class="app-sidebar"')
        self.assertEqual(self.post(action='call_analyze',id=str(call.pk)).status_code,302)
        call.refresh_from_db();self.assertEqual(call.analysis_state,'needs_review');self.assertIn('هزینه',call.decline_reason)
        r=self.client.get(self.url);rose=r.context['assistants'][0]
        self.assertEqual(rose['call_progress'],5);self.assertEqual(rose['answer_rate'],100)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('phone_assistant_call_detail',args=[call.pk])).status_code,403)
        self.assertNotContains(self.client.get(self.url),'هزینه زیاده')

    def test_runtime_heartbeat_gated_and_consent_required(self):
        import json
        from core.models import PhoneAssistantProfile
        url=reverse('phone_assistant_heartbeat')
        token='test-telemetry-only'
        def beat(data):return self.client.post(url,json.dumps(data),content_type='application/json',HTTP_AUTHORIZATION='Bearer '+token)
        p=PhoneAssistantProspect.objects.create(phone='09120000015',assistant='rose',contact_permission=False)
        self.assertEqual(beat({'assistant':'rose','state':'ready'}).status_code,403)
        with patch.dict(os.environ,{'VOICE_TELEMETRY_ENABLED':'1','VOICE_TELEMETRY_TOKEN_SHA256':hashlib.sha256(token.encode()).hexdigest()}):
            self.assertEqual(beat({'assistant':'rose','state':'calling','prospect_id':p.pk}).status_code,409)
            self.assertEqual(beat({'assistant':'rose','state':'ready'}).status_code,200)
            self.assertIsNotNone(PhoneAssistantProfile.objects.get(slug='rose').heartbeat_at)
            p.contact_permission=True;p.consent_source='رضایت آزمایشی';p.save()
            self.assertEqual(beat({'assistant':'rose','state':'calling','prospect_id':p.pk}).status_code,200)
            self.assertEqual(self.client.get(self.url).context['assistants'][0]['state'],'calling')

    def test_content_library_channel_consent_and_no_sending(self):
        from core.models import PhoneAssistantOutboundContent,PhoneAssistantContentDelivery,PhoneAssistantCallEvent
        from django.utils import timezone
        from unittest.mock import patch
        url=reverse('phone_assistant_content_library')
        r=self.client.get(url);self.assertContains(r,'کتابخانه پیام‌ها');self.assertContains(r,'class="app-sidebar"')
        self.assertEqual(self.client.post(url,{'title':'آزمون','kind':'website','url':'http://example.com','approved':'yes','sms_allowed':'yes'}).status_code,200)
        self.assertEqual(self.client.post(url,{'title':'فیلم آزمایشی','kind':'video','url':'https://example.com/movie','approved':'yes','sms_allowed':'yes','whatsapp_allowed':'yes'}).status_code,302)
        c=PhoneAssistantOutboundContent.objects.get(title='فیلم آزمایشی')
        p=PhoneAssistantProspect.objects.create(phone='09120000016',assistant='rose')
        event=PhoneAssistantCallEvent.objects.create(prospect=p,assistant='rose',occurred_at=timezone.now(),answered=True)
        data={'action':'prepare_content','id':str(event.pk),'channel':'sms','content_ids':[str(c.pk)]}
        self.assertEqual(self.post(**data).status_code,200)
        self.assertFalse(PhoneAssistantContentDelivery.objects.exists())
        event.sms_consent=True;event.sms_consent_at=timezone.now();event.save()
        with patch('core.sms.send_sms') as send:
            self.assertEqual(self.post(**data).status_code,302)
            self.assertEqual(self.post(**data).status_code,302)
            send.assert_not_called()
        item=PhoneAssistantContentDelivery.objects.get()
        self.assertEqual(item.status,'prepared')
        self.assertEqual(item.payload['url'],c.url)
        self.assertEqual(self.post(**{**data,'channel':'whatsapp'}).status_code,200)
        event.whatsapp_consent=True;event.whatsapp_consent_at=timezone.now();event.save()
        self.assertEqual(self.post(**{**data,'channel':'whatsapp'}).status_code,302)
        self.assertEqual(PhoneAssistantContentDelivery.objects.count(),2)
        p.do_not_contact=True;p.save()
        self.assertEqual(self.post(**data).status_code,200)
        self.client.force_login(self.admin);self.assertEqual(self.client.get(url).status_code,403)

    def test_complete_recording_archive_owner_only_paginated(self):
        from core.models import PhoneAssistantCallEvent
        from django.utils import timezone
        from datetime import timedelta
        prospect=PhoneAssistantProspect.objects.create(phone='09120000051',assistant='rose')
        now=timezone.now()
        for i in range(31):
            PhoneAssistantCallEvent.objects.create(prospect=prospect,assistant='rose',occurred_at=now-timedelta(minutes=i),answered=True,recording_consent=True,recording_data=b'OggSfixture')
        no_record=PhoneAssistantCallEvent.objects.create(prospect=prospect,assistant='rose',occurred_at=now+timedelta(minutes=1),answered=True)
        first=self.client.get(self.url,{'recordings':'1'})
        self.assertEqual(first.status_code,200)
        self.assertEqual(first.context['recording_page'].paginator.count,31)
        self.assertEqual(len(first.context['recent_calls']),30)
        self.assertNotIn(no_record.pk,[x.pk for x in first.context['recent_calls']])
        self.assertIn('no-store',first.headers['Cache-Control'])
        second=self.client.get(self.url,{'recordings':'1','rpage':'2'})
        self.assertEqual(len(second.context['recent_calls']),1)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url,{'recordings':'1'}).status_code,403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(self.url,{'recordings':'1'}).status_code,403)
