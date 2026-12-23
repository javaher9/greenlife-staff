
import hashlib
import json
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from core.models import EmployeeProfile, PhoneAssistantKnowledge as K


class UnansweredQuestionTests(TestCase):
    TOKEN = 'only-for-tests-secret'
    FLAGS = {'VOICE_UNANSWERED_ENABLED':'1','VOICE_UNANSWERED_TOKEN_SHA256':hashlib.sha256(TOKEN.encode()).hexdigest(),
        'VOICE_KNOWLEDGE_ENABLED':'1','VOICE_KNOWLEDGE_TOKEN_SHA256':hashlib.sha256(b'read-only-token').hexdigest()}

    @classmethod
    def setUpTestData(cls):
        U=get_user_model()
        cls.owner=U.objects.create_user(username='drjavaherian')
        cls.staff=U.objects.create_user(username='desk-admin-unanswered')
        EmployeeProfile.objects.update_or_create(user=cls.staff,defaults={'role':'admin','is_active':True})

    def setUp(self):
        self.capture_url=reverse('phone_assistant_unanswered_capture')
        self.desk=reverse('phone_assistant_desk')
        self.read_url=reverse('phone_assistant_knowledge')
        self.client.force_login(self.owner)

    def capture(self, question='هزینه مشاوره چقدر است؟', assistant='rose', token=TOKEN, secure=True, **extra):
        body={'question':question,'assistant':assistant,'consent':True,'generalized':True,**extra}
        return self.client.post(self.capture_url,json.dumps(body),content_type='application/json',secure=secure,HTTP_AUTHORIZATION='Bearer '+token)

    def approved(self, assistant='rose'):
        return self.client.get(self.read_url,{'assistant':assistant},HTTP_AUTHORIZATION='Bearer read-only-token').json()['items']

    def edit(self, row, answer='', status='draft', **extra):
        data={'action':'knowledge_save','id':str(row.pk),'assistant':row.assistant,'question':row.question,'answer':answer,'status':status,**extra}
        return self.client.post(self.desk,data)

    def test_default_off_and_only_separate_https_bearer(self):
        with patch.dict(os.environ,{'VOICE_UNANSWERED_ENABLED':'0'}):
            self.assertEqual(self.capture().status_code,403)
        with patch.dict(os.environ,self.FLAGS):
            self.assertEqual(self.capture(token='read-only-token').status_code,403)
            self.assertEqual(self.capture(secure=False).status_code,403)
            self.assertEqual(self.client.get(self.capture_url).status_code,405)
        self.assertFalse(K.objects.exists())

    def test_privacy_fail_closed_no_personal_or_raw_transcript(self):
        with patch.dict(os.environ,self.FLAGS):
            for q in ('شماره 09120000000 چقدر است؟','شماره ۰۹۱۲۰۰۰۰۰۰۰ چقدر است؟','نام سارا چیست؟',
                'آیا برای بیماری دیابت من مناسب است؟','وزنم ۹۰ کیلو است؟','برای آدرس https://example.test؟',
                'آیا دکتر سارا حضور دارد؟','کلینیک کجا هست؟\nاسم من علی است'):
                self.assertEqual(self.capture(q).status_code,400,repr(q))
            self.assertEqual(self.capture(consent=False).status_code,400)
            self.assertEqual(self.capture(generalized=False).status_code,400)
            self.assertEqual(self.capture(raw_transcript='private').status_code,400)
            self.assertEqual(self.capture(assistant='all').status_code,400)
            self.assertEqual(self.capture(assistant='bad-id').status_code,400)
        self.assertFalse(K.objects.exists())

    def test_dedupe_count_per_assistant_and_owner_inbox(self):
        with patch.dict(os.environ,self.FLAGS):
            self.assertEqual(self.capture().status_code,201)
            self.assertEqual(self.capture(' هزينه   مشاوره چقدر است ? ').status_code,200)
            self.assertEqual(self.capture(assistant='davoodi').status_code,200)
            self.assertEqual(self.capture('آیا بیمه قبول می‌کنید؟').status_code,201)
            row=K.objects.get(assistant='rose-davoodi',question='هزینه مشاوره چقدر است؟')
            self.assertEqual(row.received_count,3)
            self.assertEqual(row.status,'draft')
            self.assertEqual(row.answer,'')
            self.assertEqual(self.approved(),[])
            page=self.client.get(self.desk)
            self.assertEqual(page.context['unanswered_count'],2)
            self.assertContains(page,'سؤال‌های بی‌پاسخ')
            self.assertContains(page,'3 بار دریافت')
            self.assertNotContains(page,'<p>private</p>')
            self.client.force_login(self.staff)
            self.assertNotContains(self.client.get(self.desk),'سؤال‌های بی‌پاسخ')
            self.assertEqual(self.edit(row,answer='test',status='approved').status_code,403)

    def test_manual_answer_then_approve_and_no_overwrite_on_capture(self):
        with patch.dict(os.environ,self.FLAGS):
            self.assertEqual(self.capture().status_code,201)
            row=K.objects.get()
            self.assertEqual(self.edit(row,status='approved').status_code,200)
            row.refresh_from_db(); self.assertEqual(row.status,'draft')
            self.assertEqual(self.edit(row,answer='پاسخ مدیر',question='سؤال متفاوت').status_code,200)
            self.assertEqual(self.edit(row,answer='پاسخ مدیر').status_code,302)
            self.assertEqual(self.approved(),[])
            self.assertEqual(self.client.get(self.desk).context['unanswered_count'],0)
            self.assertEqual(self.edit(row,answer='پاسخ مدیر',status='approved').status_code,302)
            val=self.approved()
            self.assertEqual(len(val),1)
            self.assertEqual(val[0]['answer'],'پاسخ مدیر')
            self.assertEqual(self.approved('davoodi'),val)
            self.assertEqual(self.capture().status_code,200)
            row.refresh_from_db()
            self.assertEqual(row.answer,'پاسخ مدیر')
            self.assertEqual(row.status,'approved')
            self.assertEqual(row.received_count,2)

    def test_legacy_davoodi_capture_remains_shared_without_rewrite(self):
        from core.phone_unanswered_questions import capture_key
        question='هزینه مشاوره چقدر است؟'
        key=capture_key('davoodi',question)
        row=K.objects.create(assistant='davoodi',question=question,captured_key=key,received_count=1,answer='پاسخ',status='approved')
        with patch.dict(os.environ,self.FLAGS):
            self.assertEqual(self.capture(question,assistant='rose').status_code,200)
            self.assertEqual(K.objects.count(),1)
            row.refresh_from_db()
            self.assertEqual((row.captured_key,row.received_count,row.answer,row.assistant),(key,2,'پاسخ','davoodi'))
            self.assertEqual(self.approved('rose'),self.approved('davoodi'))
            self.assertEqual(self.capture(question,assistant='yasaman').status_code,201)

    def test_archive_unanswered_and_shared_known_question(self):
        with patch.dict(os.environ,self.FLAGS):
            K.objects.create(assistant='all',question='هزینه مشاوره چقدر است؟',answer='پاسخ مشترک',status='approved')
            resp=self.capture()
            self.assertEqual(resp.status_code,200)
            self.assertTrue(resp.json()['known'])
            self.assertEqual(K.objects.count(),1)
            self.assertEqual(self.capture('چه آدرس شخصی دارید؟').status_code,400)
            # A valid, general different question can be archived while blank.
            self.assertEqual(self.capture('آیا بیمه قبول می کنید؟').status_code,201)
            row=K.objects.get(assistant='rose-davoodi')
            self.assertEqual(self.edit(row,status='archived').status_code,302)
            self.assertEqual(self.client.get(self.desk).context['unanswered_count'],0)
            self.assertEqual(self.capture('آیا بیمه قبول می کنید؟').status_code,200)
            row.refresh_from_db();self.assertEqual(row.status,'archived')


class UnansweredQuestionMigrationTests(TransactionTestCase):
    """Exercise reversible schema changes against the isolated CI database."""

    def test_existing_answers_survive_forward_and_rollback(self):
        previous=('core','0168_phone_assistant_desk')
        current=('core','0169_voice_unanswered_knowledge')
        executor=MigrationExecutor(connection)
        try:
            executor.migrate([previous])
            old=executor.loader.project_state([previous]).apps.get_model('core','PhoneAssistantKnowledge')
            existing=old.objects.create(assistant='rose',question='سؤال قبلی',answer='پاسخ قبلی',status='approved')
            executor=MigrationExecutor(connection)
            executor.migrate([current])
            new=executor.loader.project_state([current]).apps.get_model('core','PhoneAssistantKnowledge')
            row=new.objects.get(pk=existing.pk)
            self.assertEqual((row.answer,row.status,row.received_count,row.captured_key),('پاسخ قبلی','approved',0,None))
            draft=new.objects.create(assistant='rose',question='سؤال عمومی',answer='',status='draft',captured_key='a'*64,received_count=2)
            executor=MigrationExecutor(connection)
            executor.migrate([previous])
            old=executor.loader.project_state([previous]).apps.get_model('core','PhoneAssistantKnowledge')
            row=old.objects.get(pk=existing.pk)
            self.assertEqual((row.answer,row.status),('پاسخ قبلی','approved'))
            self.assertEqual(old.objects.get(pk=draft.pk).status,'draft')
            self.assertEqual(old.objects.get(pk=draft.pk).answer,'')
        finally:
            MigrationExecutor(connection).migrate([current])
