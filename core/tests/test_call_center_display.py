from datetime import time
from decimal import Decimal
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from core.models import (Branch,EmployeeProfile,FinancialTransaction,ReferralLead,ReferralProfile,VisitAppointment,SalesTargetBand)
from core.jalali import gregorian_to_jalali
from core.call_center_display_views import wall_payload,step

@override_settings(LAN_MODE=True,CALL_CENTER_DISPLAY_NETWORKS='192.168.40.0/24,127.0.0.1/32',
                   CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=True)
class CallCenterDisplayTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='نیاوران نمونه')
        self.flower=User.objects.create_user('flower-tavana',first_name='نام واقعی آزمایشی')
        self.other=User.objects.create_user('flower-salehi',first_name='همکار واقعی آزمایشی')
        for u in [self.flower,self.other]:
            EmployeeProfile.objects.filter(user=u).update(role='call_center',branch=self.branch,is_active=True)
        source=User.objects.create_user('source-wall')
        ref=ReferralProfile.objects.create(user=source,referral_code='GLWALLTEST',created_by=source)
        self.lead=ReferralLead.objects.create(referrer=ref,full_name='اطلاعات محرمانه آزمایشی',phone='09129998888',assigned_to=self.flower.profile)
        self.visit=VisitAppointment.objects.create(lead=self.lead,branch=self.branch,full_name=self.lead.full_name,
                    phone=self.lead.phone,appointment_date=timezone.localdate(),appointment_time=time(10),
                    source='call_center',created_by=self.flower,status='arrived')
        EmployeeProfile.objects.filter(user__in=[self.flower,self.other]).update(avatar='avatars/synthetic-wall.webp')
        center=User.objects.create_user('center-staff-synthetic')
        EmployeeProfile.objects.filter(user=center).update(role='consultant',branch=self.branch,avatar='avatars/synthetic-center.webp')
        self.center_staff=center
        doctor,_=User.objects.get_or_create(username='drjavaherian')
        EmployeeProfile.objects.filter(user=doctor).update(is_active=True,avatar='avatars/synthetic-doctor.webp')
        self.receipt=FinancialTransaction.objects.create(branch=self.branch,appointment=self.visit,occurred_at=timezone.now(),
               amount=Decimal('123450000'),entry_type='inc',review_status='approved',call_center_owner=self.flower,
               source='manual',person_name=self.lead.full_name)
        y,m,_=gregorian_to_jalali(*[getattr(timezone.localdate(),x) for x in ('year','month','day')])
        for u in [self.flower,self.other]:
            SalesTargetBand.objects.create(key=f'{y}-{m:02d}:flower:{u.pk}',scope='flower',employee=u,period_year=y,period_month=m,
                 heavy_limit=70,sales_floor=100,target_one=130,target_two=160)
        SalesTargetBand.objects.create(key=f'{y}-{m:02d}:branch:{self.branch.pk}',scope='branch',branch=self.branch,
                 period_year=y,period_month=m,heavy_limit=70,sales_floor=100,target_one=130,target_two=160)

    def lan_get(self,url,**kw):
        return self.client.get(url,HTTP_HOST='192.168.40.96',HTTP_X_REAL_IP='192.168.40.23',**kw)

    def test_public_app_and_external_addresses_denied_even_with_spoofed_xff(self):
        url=reverse('call_center_display')
        with self.settings(LAN_MODE=False):
            self.assertEqual(self.lan_get(url).status_code,404)
        self.assertEqual(self.client.get(url,HTTP_HOST='staff.greenlifeclinics.com',HTTP_X_REAL_IP='192.168.40.23').status_code,404)
        self.assertEqual(self.client.get(url,HTTP_HOST='192.168.40.96',HTTP_X_REAL_IP='8.8.8.8',
                         HTTP_X_FORWARDED_FOR='192.168.40.23').status_code,404)
        self.assertEqual(self.client.get(reverse('call_center_display_data'),HTTP_HOST='192.168.40.96',HTTP_X_REAL_IP='10.3.40.15').status_code,404)

    def test_lan_no_login_and_only_qualitative_payload(self):
        # Representative seven-flower / three-center synthetic visual fixture.
        branches=[self.branch,Branch.objects.create(name='پونک نمونه'),Branch.objects.create(name='اصفهان نمونه')]
        day=timezone.localdate()
        y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
        for b in branches[1:]:
            SalesTargetBand.objects.create(key=f'{y}-{m:02d}:branch:{b.pk}',scope='branch',branch=b,
                period_year=y,period_month=m,heavy_limit=70,sales_floor=100,target_one=130,target_two=160)
        for ix,alias in enumerate(('babaei','azadi','abbasi','kolkoli'),start=1):
            u=User.objects.create_user('wall-'+alias)
            EmployeeProfile.objects.filter(user=u).update(role='call_center',branch=branches[ix%3],
                         avatar='avatars/synthetic-wall.webp')
            p=EmployeeProfile.objects.get(user=u)
            SalesTargetBand.objects.create(key=f'{y}-{m:02d}:flower:{u.pk}',scope='flower',employee=u,
                period_year=y,period_month=m,heavy_limit=70,sales_floor=100,target_one=130,target_two=160)
            phone='0912999900'+str(ix)
            lead=ReferralLead.objects.create(referrer=self.lead.referrer,full_name='مراجع ساختگی',phone=phone,assigned_to=p)
            appt=VisitAppointment.objects.create(lead=lead,branch=branches[ix%3],full_name=lead.full_name,
                  phone=phone,appointment_date=day,appointment_time=time(10+ix),source='call_center',created_by=u,status='arrived')
            FinancialTransaction.objects.create(branch=appt.branch,appointment=appt,occurred_at=timezone.now(),
                 amount=Decimal(10000000*ix),entry_type='inc',review_status='approved',call_center_owner=u,source='manual')
        for prof in EmployeeProfile.objects.filter(role='call_center',is_active=True,user__is_active=True):
            if not SalesTargetBand.objects.filter(scope='flower',employee_id=prof.user_id,period_year=y,period_month=m).exists():
                SalesTargetBand.objects.create(key=f'{y}-{m:02d}:flower:{prof.user_id}',scope='flower',employee_id=prof.user_id,
                    period_year=y,period_month=m,heavy_limit=70,sales_floor=100,target_one=130,target_two=160)
        for idx,b in enumerate(branches):
            for sub in range(4):
                u=User.objects.create_user(f'wall-centre-{idx}-{sub}')
                EmployeeProfile.objects.filter(user=u).update(role='employee',branch=b,avatar='avatars/synthetic-center.webp')
        page=self.lan_get(reverse('call_center_display'))
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'نمایش کال‌سنتر')
        data=self.lan_get(reverse('call_center_display_data')).json()
        self.assertEqual(data['daily'][0]['members'][0]['name'],'بنفشه')
        self.assertEqual(data['monthly'][0]['members'][0]['name'],'بنفشه')
        self.assertTrue({'بنفشه','خورشیدی'} <= {x['name'] for x in data['flowers']})
        self.assertIn('نیاوران نمونه',{x['name'] for x in data['branches']})
        self.assertTrue(next(x for x in data['branches'] if x['name']=='نیاوران نمونه')['photos'])
        self.assertTrue(data['appointments_percent'].endswith('%'))
        self.assertEqual({x['name'] for x in data['curves']},{'نیاوران','پونک','اصفهان'})
        self.assertTrue(next(x for x in data['curves'] if x['name']=='نیاوران')['points'])
        self.assertTrue(next(x for x in data['flowers'] if x['name']=='بنفشه')['track']['one'].endswith('%'))
        def all_strings(v):
            if isinstance(v,dict): return all(all_strings(x) for x in v.values())
            if isinstance(v,list): return all(all_strings(x) for x in v)
            return v is None or isinstance(v,str)
        self.assertTrue(all_strings(data))
        serialized=json.dumps(data,ensure_ascii=False)
        for forbidden in ('123450000','09129998888','اطلاعات محرمانه آزمایشی','نام واقعی آزمایشی'):
            self.assertNotIn(forbidden,serialized)
            self.assertNotContains(page,forbidden)
        self.assertIn('no-store',page.headers['Cache-Control'])
        if os.environ.get('WALL_UI_QA_OUTPUT'):
            Path(os.environ['WALL_UI_QA_OUTPUT']).write_bytes(page.content)

    def test_pending_or_duplicate_income_never_creates_leader(self):
        self.receipt.review_status='pending'
        self.receipt.save(update_fields=['review_status'])
        self.assertEqual(wall_payload()['daily'],[])
        self.assertEqual(wall_payload()['monthly'],[])

    def test_only_authorized_avatar_is_served(self):
        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            b=BytesIO();Image.new('RGB',(40,40),'green').save(b,'PNG')
            profile=EmployeeProfile.objects.get(user=self.flower)
            profile.avatar.save('synthetic.png',ContentFile(b.getvalue()),save=True)
            url=reverse('call_center_display_photo',args=[profile.pk])
            self.assertEqual(self.lan_get(url).headers['Content-Type'],'image/webp')
            with self.settings(LAN_MODE=False): self.assertEqual(self.lan_get(url).status_code,404)
            center=EmployeeProfile.objects.get(user=self.center_staff)
            center.avatar.save('center-synthetic.png',ContentFile(b.getvalue()),save=True)
            self.assertEqual(self.lan_get(reverse('call_center_display_photo',args=[center.pk])).headers['Content-Type'],'image/webp')
            other=User.objects.create_user('not-a-display-user')
            other.profile.avatar.save('private.png',ContentFile(b.getvalue()),save=True)
            self.assertEqual(self.lan_get(reverse('call_center_display_photo',args=[other.profile.pk])).status_code,404)

    def test_steps_do_not_claim_target_achieved_early(self):
        self.assertEqual(step(Decimal('99'),Decimal('100')),'almost')
        self.assertEqual(step(Decimal('100'),Decimal('100')),'complete')
        self.assertEqual(step(Decimal('101'),Decimal('100')),'exceeded')

    @override_settings(LAN_MODE=False, EXECUTIVE_USERNAMES={'drjavaherian'})
    def test_management_display_requires_active_configured_executive_all_routes(self):
        owner=User.objects.get(username='drjavaherian')
        owner.profile.role='admin';owner.profile.save(update_fields=['role'])
        url=reverse('management_call_center_display');data=reverse('management_call_center_display_data')
        photo=reverse('management_call_center_display_photo',args=[self.flower.profile.pk])
        for endpoint in (url,data,photo):
            self.assertEqual(self.client.get(endpoint).status_code,404)
        staff_admin=User.objects.create_user('not-configured-admin',is_superuser=True)
        staff_admin.profile.role='admin';staff_admin.profile.save(update_fields=['role'])
        for candidate in (self.flower,staff_admin):
            self.client.force_login(candidate)
            for endpoint in (url,data,photo):self.assertEqual(self.client.get(endpoint).status_code,404)
        self.client.force_login(owner)
        page=self.client.get(url);self.assertEqual(page.status_code,200)
        self.assertIn('no-store',page['Cache-Control'])
        self.assertContains(page,data);self.assertContains(page,'/management/call-center-display/photo/')
        payload=self.client.get(data).json();encoded=json.dumps(payload,ensure_ascii=False)
        self.assertNotIn('09129998888',encoded);self.assertNotIn('123450000',encoded)
        self.assertNotIn('/call-center/display/photo/',encoded)
        self.assertEqual(self.client.get(reverse('call_center_display')).status_code,404)
        self.assertContains(self.client.get('/',follow=True),url)
        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            image=BytesIO();Image.new('RGB',(40,40),'green').save(image,'PNG')
            profile=EmployeeProfile.objects.get(user=self.flower)
            profile.avatar.save('synthetic-management.png',ContentFile(image.getvalue()),save=True)
            avatar=self.client.get(photo)
            self.assertEqual(avatar.status_code,200)
            self.assertEqual(avatar.headers['Content-Type'],'image/webp')
            self.assertIn('no-store',avatar.headers['Cache-Control'])
            staff_admin.profile.avatar.save('excluded.png',ContentFile(image.getvalue()),save=True)
            self.assertEqual(self.client.get(reverse('management_call_center_display_photo',args=[staff_admin.profile.pk])).status_code,404)
        session=self.client.session;session['impersonator_user_id']=staff_admin.pk;session.save()
        self.assertEqual(self.client.get(data).status_code,404)
        session=self.client.session;del session['impersonator_user_id'];session.save()
        owner.profile.is_active=False;owner.profile.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(data).status_code,404)
