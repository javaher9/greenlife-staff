from datetime import datetime,date
from io import BytesIO
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.utils import timezone
from PIL import Image
from core.models import Country,Branch,EmployeeProfile
from .models import Candidate,Job,Advertisement,Application,TalentIntake,TalentInterest,TalentReviewEvent
from .talent import date_bounds

@override_settings(EXECUTIVE_USERNAMES={'talent-owner'},ALLOWED_HOSTS=['testserver'])
class EvergreenTalentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ir,_=Country.objects.get_or_create(code='IR',defaults={'name_local':'Iran','name_english':'Iran','is_active':True})
        cls.tr,_=Country.objects.get_or_create(code='TR',defaults={'name_local':'Turkey','name_english':'Turkey','is_active':True})
        cls.b1=Branch.objects.create(name='Talent Tehran',country=cls.ir)
        cls.b2=Branch.objects.create(name='Talent Isfahan',country=cls.ir)
        cls.inactive_branch=Branch.objects.create(name='Not public',country=cls.ir,is_active=False)
        cls.foreign_branch=Branch.objects.create(name='Foreign branch',country=cls.tr)
        User=get_user_model()
        cls.owner=User.objects.create_user(username='talent-owner')
        cls.manager=User.objects.create_user(username='talent-hashemi')
        cls.employee=User.objects.create_user(username='talent-employee')
        for user,role in [(cls.owner,'admin'),(cls.manager,'internal_manager'),(cls.employee,'employee')]:
            EmployeeProfile.objects.update_or_create(user=user,defaults={'role':role,'branch':cls.b1,'country':cls.ir,'is_active':True})

    def setUp(self):
        cache.clear()
        self.data={'name':'Synthetic Person','phone':'۰۹۱۲۱۲۳۴۵۶۷','roles':['doctor','call_center'],
                   'branches':[self.b1.pk,self.b2.pk],'intro':'Synthetic experience','salary':'15000000',
                   'consent':'on'}

    def submit(self,**changes):
        return self.client.post('/careers/?utm_source=instagram&utm_content=greenlifeclinics',{**self.data,**changes})

    def test_always_available_and_no_private_job_title(self):
        job=Job.objects.create(country=self.ir,owner=self.manager,created_by=self.owner,title='Sensitive internal',status='open')
        page=self.client.get('/careers/')
        self.assertContains(page,'پزشک')
        self.assertContains(page,'ثبت درخواست همکاری')
        self.assertNotContains(page,'Sensitive internal')
        self.assertNotContains(page,'Foreign branch')
        self.assertNotContains(page,'Not public')
        Advertisement.objects.create(job=job,created_by=self.owner,title='Public highlight',body='Public copy',source='website',status='active',external_id='public-careers')
        self.assertContains(self.client.get('/careers/'),'Public highlight')

    def test_multi_interest_and_one_candidate_without_job_application(self):
        self.assertContains(self.submit(),'درخواست شما دریافت شد')
        row=TalentIntake.objects.get()
        self.assertEqual(row.candidate.phone,'+989121234567')
        self.assertEqual(set(row.interests.values_list('role',flat=True)),{'doctor','call_center'})
        self.assertEqual(set(row.branches.values_list('pk',flat=True)),{self.b1.pk,self.b2.pk})
        self.assertEqual(row.source,'instagram')
        self.assertEqual(row.source_detail,'greenlifeclinics')
        self.assertFalse(row.phone_verified)
        self.assertEqual(Application.objects.count(),0)
        self.assertEqual(row.requested_salary,15000000)
        self.assertEqual(Candidate.objects.count(),1)
        self.assertContains(self.submit(phone='+989121234567',roles=['nutritionist']),'درخواست شما دریافت شد')
        self.assertEqual(TalentIntake.objects.count(),1)
        self.assertEqual(set(row.interests.values_list('role',flat=True)),{'doctor','call_center'})
        self.assertContains(self.submit(name='Imposter'),'درخواست شما دریافت شد')
        self.assertEqual(Candidate.objects.get().name,'Synthetic Person')

    def test_existing_candidate_and_legacy_record_are_not_overwritten(self):
        existing=Candidate.objects.create(country=self.ir,name='Synthetic Person',phone='+989121234567',city='Old city',resume_text='Old CV')
        self.assertContains(self.submit(intro='New public intro'),'درخواست شما دریافت شد')
        existing.refresh_from_db()
        self.assertEqual(existing.city,'Old city')
        self.assertEqual(existing.resume_text,'Old CV')
        self.assertEqual(TalentIntake.objects.get().candidate_id,existing.pk)

    def test_invalid_consent_role_branch_phone(self):
        for changes in [{'consent':''},{'roles':['unknown']},{'branches':[self.foreign_branch.pk]},{'branches':[self.inactive_branch.pk]},{'phone':'02134247'},{'branches':[]},{'roles':['other']}]:
            with self.subTest(changes=changes):
                self.submit(**changes)
                self.assertFalse(TalentIntake.objects.exists())

    def test_any_branch_and_source_allowlist(self):
        response=self.client.post('/careers/?utm_source=instagram&utm_content=drjavaherian',{**self.data,'branches':[],'any_branch':'on'})
        self.assertContains(response,'درخواست شما دریافت شد')
        self.assertTrue(TalentIntake.objects.get().any_branch)
        self.assertEqual(TalentIntake.objects.get().source_detail,'drjavaherian')
        self.client.post('/careers/?utm_source=unknown&utm_content=<script>',{**self.data,'phone':'09121234568'})
        self.assertEqual(TalentIntake.objects.get(candidate__phone='+989121234568').source,'website')
        self.client.force_login(self.manager)
        filtered=self.client.get('/management/recruitment/',{'page_source':'drjavaherian'})
        self.assertContains(filtered,'1 متقاضی')

    def test_private_validated_uploads_and_access(self):
        pic=BytesIO(); Image.new('RGB',(20,20),'red').save(pic,'PNG')
        self.assertContains(self.submit(resume=SimpleUploadedFile('resume.pdf',b'%PDF-1.4\n%%EOF\n'),photo=SimpleUploadedFile('img.png',pic.getvalue())), 'درخواست شما دریافت شد')
        row=TalentIntake.objects.get()
        self.assertTrue(bytes(row.photo_data).startswith(b'\xff\xd8'))
        path=f'/management/recruitment/talent/{row.pk}/file/resume/'
        self.assertEqual(self.client.get(path).status_code,403)
        self.client.force_login(self.employee)
        self.assertEqual(self.client.get(path).status_code,403)
        for auth in [self.owner,self.manager]:
            self.client.force_login(auth)
            response=self.client.get(path)
            self.assertEqual(response.status_code,200)
            self.assertIn('attachment',response['Content-Disposition'])
            self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(Client().get('/careers/').status_code,200)
        self.assertNotContains(Client().get('/careers/'),'Synthetic Person')

    def test_reject_untrusted_uploads(self):
        self.submit(photo=SimpleUploadedFile('img.png',b'<script>'))
        self.assertFalse(TalentIntake.objects.exists())
        self.submit(resume=SimpleUploadedFile('resume.pdf',b'%PDF-1.4 no eof'))
        self.assertFalse(TalentIntake.objects.exists())

    def test_scoped_bank_filters_and_status_audit(self):
        self.submit()
        self.submit(name='Second Person',phone='09121234568',roles=['nutritionist'],branches=[self.b2.pk])
        row=TalentIntake.objects.get(candidate__phone='+989121234567')
        path='/management/recruitment/'
        for auth in [self.owner,self.manager]:
            self.client.force_login(auth)
            page=self.client.get(path)
            self.assertContains(page,'Synthetic Person')
            self.assertContains(page,'Second Person')
            self.assertLess(page.content.index(b'Second Person'),page.content.index(b'Synthetic Person'))
            filtered=self.client.get(path,{'role':'doctor','branch':self.b1.pk,'source':'instagram','period':'today','status':'new'})
            self.assertContains(filtered,'Synthetic Person')
            self.assertNotContains(filtered,'Second Person')
            self.assertContains(self.client.get(path+'?advanced=1'),'استخدام')
        self.client.post(f'{path}talent/{row.pk}/status/',{'status':'contacted'})
        row.refresh_from_db()
        self.assertEqual(row.status,'contacted')
        self.assertEqual(TalentReviewEvent.objects.get().actor_id,self.manager.pk)
        self.assertNotContains(self.client.get(path,{'status':'new'}),'Synthetic Person')
        self.client.force_login(self.employee)
        self.assertEqual(self.client.get(path).status_code,403)

    def test_jalali_range(self):
        self.assertEqual(date_bounds({'period':'range','date_from':'۱۴۰۵/۱۰/۰۱','date_to':'1405/10/02'}),(date(2026,12,22),date(2026,12,23)))
        for item in [{'date_from':'1405/13/01'},{'date_from':'1405/10/15','date_to':'1405/10/01'}]:
            with self.assertRaises(ValueError):date_bounds({'period':'range',**item})
