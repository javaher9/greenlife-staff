from datetime import time, datetime, timedelta, date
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
from core.models import (Branch,EmployeeProfile,FinancialTransaction,ReferralLead,ReferralProfile,VisitAppointment,SalesTargetBand,LeadCallSession,LeadCallProfile,LeadFollowUpLog)
from core.jalali import gregorian_to_jalali, jalali_to_gregorian
from core.call_center_display_views import wall_payload,step,appointment_curves,actual_appointments_today,wall_dial,daily_plan,flower_stage,flower_comparison,month_comparison_window,wall_team_pulse
from core.call_center_deposit_views import DEPOSIT_MARKER
from core.sales_target_views import _monthly_target_plans, _call_center_gauge
from core.sales_target_models import TargetPercentPolicy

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

    def test_comparison_uses_equal_jalali_days_and_each_month_target(self):
        self.receipt.review_status="pending"
        self.receipt.save(update_fields=["review_status"])
        today=date(*jalali_to_gregorian(1405,11,5))
        current=date(*jalali_to_gregorian(1405,11,1))
        prior=date(*jalali_to_gregorian(1405,10,1))
        for m,floor,one in ((10,100,130),(11,200,260)):
            SalesTargetBand.objects.update_or_create(key=f'1405-{m:02d}:flower:{self.flower.pk}',defaults={
                'scope':'flower','employee':self.flower,'period_year':1405,'period_month':m,
                'sales_floor':floor,'heavy_limit':floor*Decimal('.7'),'target_one':one,'target_two':floor*Decimal('1.6')})
        def deposit(day,amount,status='approved'):
            FinancialTransaction.objects.create(source='manual',entry_type='inc',review_status=status,
                occurred_at=timezone.make_aware(datetime.combine(day,time(10))),call_center_owner=self.flower,
                sale_origin='afsariyeh',raw_data={'payment_kind':DEPOSIT_MARKER},amount=Decimal(amount))
        deposit(prior+timedelta(days=2),'650000000')
        deposit(prior+timedelta(days=6),'650000000') # too late for equivalent day
        deposit(current+timedelta(days=2),'1560000000')
        deposit(current+timedelta(days=2),'2600000000','pending')
        f=next(x for x in wall_payload(today)['flowers'] if x['name']=='بنفشه')
        self.assertEqual(f['comparison'],{'current':'60%','previous':'50%','delta':'10','tone':'up','day':'5'})
        self.assertEqual(f['stage'],'neutral')
        self.assertNotIn('650000000',json.dumps(f))
        # The immediately preceding month is outside the verified pilot.
        old=next(x for x in wall_payload(prior+timedelta(days=4))['flowers'] if x['name']=='بنفشه')
        self.assertEqual(old['comparison']['tone'],'unset')
        self.assertEqual(old['comparison']['previous'],'—')

    def test_gandom_uses_authorized_existing_portrait_without_transferring_sales(self):
        from core.models import CallCenterDisplayPhotoPreference
        branch=Branch.objects.create(name='نیاوران نمونه دوم')
        gandom,_=User.objects.get_or_create(username='flower-gandom')
        EmployeeProfile.objects.filter(user=gandom).update(role='call_center',branch=branch,is_active=True,avatar='avatars/gandom-synthetic.webp')
        consultant=User.objects.create_user('synthetic-photo-owner',last_name='نمونه')
        EmployeeProfile.objects.filter(user=consultant).update(role='consultant',branch=branch,is_active=True,avatar='avatars/consultant-synthetic.webp')
        gandom.refresh_from_db(); consultant.refresh_from_db()
        self.assertFalse(CallCenterDisplayPhotoPreference.objects.exists())
        self.assertEqual(next(x for x in wall_payload()['flowers'] if x['name']=='گندم')['photo'],reverse('call_center_display_photo',args=[gandom.profile.pk]))
        url=reverse('management_call_center_display')
        self.client.force_login(self.flower)
        self.assertEqual(self.client.post(url,{'action':'gandom_photo','profile':consultant.profile.pk}).status_code,404)
        admin=User.objects.get(username='drjavaherian')
        self.client.force_login(admin)
        self.assertEqual(self.client.post(url,{'action':'gandom_photo','profile':self.flower.profile.pk}).status_code,404)
        self.assertEqual(self.client.post(url,{'action':'gandom_photo','profile':consultant.profile.pk}).status_code,302)
        g=next(x for x in wall_payload()['flowers'] if x['name']=='گندم')
        self.assertEqual(g['photo'],reverse('call_center_display_photo',args=[consultant.profile.pk]))
        manager=next(x for x in wall_payload(management=True)['flowers'] if x['name']=='گندم')
        self.assertEqual(manager['photo'],reverse('management_call_center_display_photo',args=[consultant.profile.pk]))
        self.assertEqual(gandom.profile.role,'call_center')
        self.assertEqual(consultant.profile.role,'consultant')
        self.assertFalse(any(x['name']=='نمونه' for x in wall_payload()['flowers']))
        self.assertEqual(self.client.post(url,{'action':'gandom_photo','profile':''}).status_code,302)
        self.assertEqual(next(x for x in wall_payload()['flowers'] if x['name']=='گندم')['photo'],reverse('call_center_display_photo',args=[gandom.profile.pk]))

    def test_pending_proposal_only_moves_provisional_flower_marker(self):
        from core.models import FlowerAttributionDecision
        from core.verified_flower_sales import receipt_snapshot
        self.receipt.refresh_from_db()
        f0=next(x for x in wall_payload()['flowers'] if x['name']=='بنفشه')
        d=FlowerAttributionDecision.objects.create(receipt=self.receipt,flower=self.flower,phone=self.lead.phone,
            evidence='نمونه مستند',status='pending',receipt_snapshot=receipt_snapshot(self.receipt),proposed_by=self.center_staff)
        f=next(x for x in wall_payload()['flowers'] if x['name']=='بنفشه')
        self.assertEqual(f['percent'],'0%')
        self.assertEqual(f['pending_percent'],f0['percent'])
        self.assertNotEqual(f['track']['pending_pointer'],f['track']['pointer'])
        self.assertEqual(wall_payload()['monthly'],[])
        d.receipt_snapshot='0'*64;d.save(update_fields=['receipt_snapshot'])
        f=next(x for x in wall_payload()['flowers'] if x['name']=='بنفشه')
        self.assertEqual(f['pending_percent'],'')
        d.receipt_snapshot=receipt_snapshot(self.receipt);d.status='approved';d.reviewed_by=User.objects.get(username='drjavaherian');d.reviewed_at=timezone.now();d.save()
        f=next(x for x in wall_payload()['flowers'] if x['name']=='بنفشه')
        self.assertEqual(f['percent'],f0['percent'])
        self.assertEqual(f['pending_percent'],'')

    def test_comparison_short_month_and_stage_thresholds(self):
        start=date(*jalali_to_gregorian(1406,1,1));today=start+timedelta(days=30)
        py,pm,previous,days,current_cut,prev_cut=month_comparison_window(today,start,1406,1)
        self.assertEqual((py,pm),(1405,12));self.assertEqual(days,(start-previous).days)
        self.assertEqual((current_cut-start).days,(prev_cut-previous).days)
        self.assertEqual(flower_stage(Decimal('129'),(70,100,130,160))[0],'floor')
        self.assertEqual(flower_stage(130,(70,100,130,160))[0],'one')
        self.assertEqual(flower_stage(160,(70,100,130,160))[0],'two')
        self.assertEqual(flower_comparison(20,30,100,100,3)['tone'],'down')
        self.assertEqual(flower_comparison(0,None,100,100,3)['previous'],'—')

    def test_team_pulse_deduplicates_calls_and_excludes_closed_optouts(self):
        today=timezone.localdate();ids={self.flower.pk,self.other.pk}
        def lead(suffix,**kwargs):
            return ReferralLead.objects.create(referrer=self.lead.referrer,full_name='نمونه محرمانه',phone=f'0912555{suffix:04d}',assigned_to=self.flower.profile,**kwargs)
        unbooked=lead(1,next_follow_up=today-timedelta(days=1),status='contacted')
        optout=lead(2,next_follow_up=today-timedelta(days=1),status='contacted')
        LeadCallProfile.objects.create(lead=optout,do_not_contact=True)
        lead(3,next_follow_up=today-timedelta(days=1),status='lost')
        unanswered=lead(4,next_follow_up=today+timedelta(days=1))
        for revision in (1,2):
            LeadCallSession.objects.create(lead=self.lead,actor=self.flower,state='final',revision=revision,data={'outcome':'answered'})
        LeadFollowUpLog.objects.create(lead=self.lead,actor=self.flower,action='closed',result='appointment')
        LeadCallSession.objects.create(lead=unbooked,actor=self.flower,state='final',revision=1,data={'outcome':'follow_up'})
        LeadCallSession.objects.create(lead=unanswered,actor=self.flower,state='final',revision=1,data={'outcome':'no_answer'})
        LeadCallSession.objects.create(lead=unanswered,actor=self.flower,state='draft',revision=2,data={'outcome':'answered'})
        self.assertEqual(wall_team_pulse(today,ids),{'overdue':'1','conversion':'50%'})
        self.visit.status='cancelled';self.visit.save(update_fields=['status'])
        self.assertEqual(wall_team_pulse(today,ids)['conversion'],'0%')
        self.assertEqual(wall_team_pulse(today,set())['conversion'],'—')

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
        arghavan=User.objects.create_user('wall-hosseini',last_name='حسینی')
        EmployeeProfile.objects.filter(user=arghavan).update(role='call_center',branch=branches[1],avatar='avatars/synthetic-wall.webp')
        for prof in EmployeeProfile.objects.filter(role='call_center',is_active=True,user__is_active=True):
            if not SalesTargetBand.objects.filter(scope='flower',employee_id=prof.user_id,period_year=y,period_month=m).exists():
                SalesTargetBand.objects.create(key=f'{y}-{m:02d}:flower:{prof.user_id}',scope='flower',employee_id=prof.user_id,
                    period_year=y,period_month=m,heavy_limit=70,sales_floor=100,target_one=130,target_two=160)
        for prof in EmployeeProfile.objects.filter(role='call_center',is_active=True,user__is_active=True):
            SalesTargetBand.objects.get_or_create(key=f'{y}-{m:02d}:flower_deposit:{prof.user_id}',defaults=dict(scope='flower_deposit',employee_id=prof.user_id,period_year=y,period_month=m,heavy_limit=7,sales_floor=10,target_one=13,target_two=16))
        FinancialTransaction.objects.create(source='manual',entry_type='inc',review_status='approved',occurred_at=timezone.now(),call_center_owner=self.flower,sale_origin='afsariyeh',raw_data={'payment_kind':DEPOSIT_MARKER},amount=Decimal('9000000'))
        for idx,b in enumerate(branches):
            for sub in range(4):
                u=User.objects.create_user(f'wall-centre-{idx}-{sub}')
                EmployeeProfile.objects.filter(user=u).update(role='employee',branch=b,avatar='avatars/synthetic-center.webp')
        # Representative real appointment rows throughout the month, including
        # direct bookings and already-reserved future dates in the fixture.
        start=datetime(*jalali_to_gregorian(y,m,1)).date();ny,nm=(y+1,1) if m==12 else (y,m+1)
        end=datetime(*jalali_to_gregorian(ny,nm,1)).date()
        for ix in range(1,(end-start).days,2):
            scheduled=start+timedelta(days=ix)
            if scheduled==day:continue
            for bi,branch in enumerate(branches):
                for slot in range((ix+bi)%4):
                    VisitAppointment.objects.create(branch=branch,full_name='نمونه نوبت ماه',phone=f'090000{ix:02d}{bi}{slot}0',appointment_date=scheduled,appointment_time=time(9+slot),source='receptionist' if bi else 'independent',status='booked')
        for ix,status in enumerate(('completed','no_show','no_show','booked','booked','booked','cancelled')):
            VisitAppointment.objects.create(branch=branches[ix%3],full_name='نمونه وضعیت امروز',phone=f'090000990{ix:02d}',appointment_date=day,appointment_time=time(17 if status=='booked' else 9,(ix%4)*15),source='receptionist',status=status)
        page=self.lan_get(reverse('call_center_display'))
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'نمایش کال‌سنتر')
        data=self.lan_get(reverse('call_center_display_data')).json()
        self.assertEqual(data['daily'][0]['members'][0]['name'],'بنفشه')
        self.assertEqual(data['monthly'][0]['members'][0]['name'],'بنفشه')
        self.assertEqual({x['name'] for x in data['flowers']},{'بنفشه','خورشیدی','ارغوان','نرگس','لاله','گندم','یاسمن'})
        self.assertTrue(next(x for x in data['flowers'] if x['name']=='ارغوان')['photo'])
        yasmin=next(x for x in data['flowers'] if x['name']=='یاسمن')
        self.assertTrue(yasmin['photo'])
        self.assertIsNotNone(yasmin['track'])
        self.assertIn('یاسمن',{x['name'] for x in wall_payload(management=True)['flowers']})
        self.assertIn('یاسمن',{p['name'] for group in data['daily']+data['monthly'] for p in group['members']})
        self.assertFalse({'کاملیا'} & {x['name'] for x in data['flowers']})
        self.assertFalse({'کاملیا'} & {p['name'] for group in data['daily']+data['monthly'] for p in group['members']})
        hidden=User.objects.get(username='wall-kolkoli')
        self.assertEqual(self.lan_get(reverse('call_center_display_photo',args=[hidden.profile.pk])).status_code,404)
        self.assertIn('نیاوران نمونه',{x['name'] for x in data['branches']})
        self.assertTrue(next(x for x in data['branches'] if x['name']=='نیاوران نمونه')['photos'])
        self.assertTrue(data['appointments_percent'].endswith('%'))
        self.assertEqual(data['appointment_total'],'12')
        self.assertEqual(data['resolved_arrival_percent'],'75%')
        self.assertEqual({x['key']:x['count'] for x in data['appointment_breakdown']},{'arrived':'6','no_show':'2','pending':'3','cancelled':'1'})
        self.assertEqual({x['name'] for x in data['curves']},{'نیاوران','پونک','اصفهان','کل مراکز'})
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

    def test_temporary_roster_does_not_guess_ambiguous_hosseini_or_mutate_roles(self):
        branch=Branch.objects.create(name='پونک نمونه')
        ids=[]
        for name in ('hosseini-one','hosseini-two'):
            u=User.objects.create_user(name,last_name='حسینی')
            EmployeeProfile.objects.filter(user=u).update(role='employee',branch=branch,avatar='avatars/synthetic-center.webp')
            ids.append(u.pk)
        item=next(f for f in wall_payload()['flowers'] if f['name']=='ارغوان')
        self.assertEqual((item['photo'],item['percent']),('','—'))
        self.assertEqual(EmployeeProfile.objects.filter(user_id__in=ids,role='employee').count(),2)

    def test_outcome_rate_ignores_booked_and_cancelled_and_handles_no_resolved(self):
        self.visit.status='booked'
        self.visit.save(update_fields=['status'])
        self.assertEqual(wall_payload()['resolved_arrival_percent'],'—')
        self.visit.status='no_show'
        self.visit.save(update_fields=['status'])
        self.assertEqual(wall_payload()['resolved_arrival_percent'],'0%')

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


    def test_all_actual_appointment_sources_and_future_dates_in_month(self):
        today=timezone.localdate();y,m,_=gregorian_to_jalali(today.year,today.month,today.day)
        start=datetime(*jalali_to_gregorian(y,m,1)).date();ny,nm=(y+1,1) if m==12 else (y,m+1)
        end=datetime(*jalali_to_gregorian(ny,nm,1)).date()
        branch=Branch.objects.create(name='پونک نمونه آزمون')
        for ix,source in enumerate(('receptionist','independent','admin'),start=11):
            VisitAppointment.objects.create(branch=branch,full_name='مراجع مصنوعی',phone=f'091299990{ix}',appointment_date=today,appointment_time=time(ix),source=source,status='arrived' if source=='receptionist' else 'booked')
        VisitAppointment.objects.create(branch=branch,full_name='لغوشده مصنوعی',phone='09121111111',appointment_date=today,appointment_time=time(15),source='admin',status='cancelled')
        other=today+timedelta(days=1) if today+timedelta(days=1)<end else start
        VisitAppointment.objects.create(branch=branch,full_name='نوبت دیگر ماه',phone='09122222222',appointment_date=other,appointment_time=time(16),source='receptionist',status='booked')
        booked,arrived,shares,breakdown=actual_appointments_today(today,[self.branch,branch])
        self.assertEqual((booked,arrived),(4,2))
        self.assertEqual({x["key"]:x["count"] for x in breakdown},{"arrived":"2","no_show":"0","pending":"2","cancelled":"1"})
        self.assertEqual(len(shares),2)
        self.assertEqual(sum(int(x['percent'].rstrip('%')) for x in shares),100)
        data=appointment_curves(start,end,[self.branch,branch]);series={x['name']:x['points'].split() for x in data}
        self.assertEqual(len(series['کل مراکز']),(end-start).days)
        self.assertEqual(float(series['کل مراکز'][0].split(',')[0]),12.0)
        self.assertEqual(float(series['کل مراکز'][-1].split(',')[0]),988.0)
        idx=(today-start).days
        self.assertEqual(float(series['کل مراکز'][idx].split(',')[1]),12.0) # peak = four real appointments
        self.assertEqual(float(series['پونک'][idx].split(',')[1]),41.5) # three of four
        self.assertLess(float(series['کل مراکز'][(other-start).days].split(',')[1]),130)

    def test_daily_true_receipts_and_exact_staff_dial_with_deposit_only_afseriyeh(self):
        today=timezone.localdate();y,m,_=gregorian_to_jalali(today.year,today.month,today.day)
        start=datetime(*jalali_to_gregorian(y,m,1)).date();ny,nm=(y+1,1) if m==12 else (y,m+1)
        end=datetime(*jalali_to_gregorian(ny,nm,1)).date();days=(end-start).days
        for u in (self.flower,self.other):
            SalesTargetBand.objects.create(key=f'{y}-{m:02d}:flower_deposit:{u.pk}',scope='flower_deposit',employee=u,period_year=y,period_month=m,heavy_limit=7,sales_floor=10,target_one=13,target_two=16)
        FinancialTransaction.objects.create(branch=self.branch,source='manual',entry_type='inc',review_status='approved',occurred_at=timezone.now()-timedelta(days=1),amount=Decimal('900000000'))
        FinancialTransaction.objects.create(branch=self.branch,source='manual',entry_type='inc',review_status='pending',occurred_at=timezone.now(),amount=Decimal('600000000'))
        deposit=FinancialTransaction.objects.create(source='manual',entry_type='inc',review_status='approved',occurred_at=timezone.now(),call_center_owner=self.flower,sale_origin='afsariyeh',raw_data={'payment_kind':DEPOSIT_MARKER},amount=Decimal('9000000'))
        pending=FinancialTransaction.objects.create(source='manual',entry_type='inc',review_status='pending',occurred_at=timezone.now(),call_center_owner=self.flower,sale_origin='afsariyeh',raw_data={'payment_kind':DEPOSIT_MARKER},amount=Decimal('500000000'))
        data=wall_payload(today=today);cards={x['name']:x for x in data['branches']}
        policy=TargetPercentPolicy(period_year=y,period_month=m)
        plans=_monthly_target_plans(policy,{self.flower.pk,self.other.pk})
        expected=wall_dial(self.receipt.amount,daily_plan(plans[f'branch:{self.branch.pk}'],days),Decimal('600000000'));self.assertEqual(cards[self.branch.name]['dial'],expected)
        official=wall_dial(self.receipt.amount,daily_plan(plans[f'branch:{self.branch.pk}'],days));self.assertEqual(expected['percent'],official['percent']);self.assertEqual(expected['needle'],official['needle']);self.assertTrue(expected['pending_needle'])
        direct=wall_dial(deposit.amount,daily_plan(plans['call_center'],days),pending.amount);self.assertEqual(cards['افسریه · کال‌سنتر']['dial'],direct)
        self.assertEqual(len(direct['segments']),5)
        encoded=json.dumps(data,ensure_ascii=False)
        for secret in ('123450000','900000000','500000000','09129998888'):
            self.assertNotIn(secret,encoded)


@override_settings(LAN_MODE=True, CALL_CENTER_DISPLAY_NETWORKS='192.168.40.0/24,127.0.0.1/32',
                   EXECUTIVE_USERNAMES={'executive-wall'})
class WallManagementMessageTests(TestCase):
    def setUp(self):
        from core.models import CallCenterDisplayMessage
        self.owner = User.objects.create_user('executive-wall')
        self.staff = User.objects.create_user('synthetic-wall-staff', is_staff=True, is_superuser=True)
        EmployeeProfile.objects.filter(user__in=[self.owner, self.staff]).update(is_active=True)
        self.owner.refresh_from_db()
        self.staff.refresh_from_db()
        self.lan_headers = {'HTTP_HOST':'192.168.40.96', 'HTTP_X_REAL_IP':'192.168.40.23'}
        self.url = reverse('management_call_center_display')
        self.message_url = reverse('management_call_center_display_message')
        self.lan_url = reverse('call_center_display')
        self.lan_message = reverse('call_center_display_message')
        self.message_model = CallCenterDisplayMessage

    def test_owner_can_publish_replace_and_clear_single_message_without_affecting_targets(self):
        from core.models import AuditLog
        self.assertEqual(self.client.get(self.lan_message, **self.lan_headers).json(), {'text':''})
        self.assertContains(self.client.get(self.lan_url, **self.lan_headers), 'id="wall-message" role="status" aria-live="polite" aria-atomic="true" hidden')
        before = wall_payload()
        self.client.force_login(self.owner)
        owner_page = self.client.get(self.url)
        self.assertContains(owner_page, 'پیام نمایشگر')
        self.assertContains(owner_page, 'maxlength="100"')
        text = 'تیم نمونه امروز پرانرژی باشید'
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'  '+text+'  '}).status_code, 302)
        public_page = self.client.get(self.lan_url, **self.lan_headers)
        self.assertContains(public_page, text)
        self.assertNotContains(public_page, 'wall-message-draft')
        self.assertContains(self.client.get(self.url), 'value="'+text+'"')
        response = self.client.get(self.lan_message, **self.lan_headers)
        self.assertEqual(response.json(), {'text':text})
        self.assertIn('no-store',response['Cache-Control'])
        self.assertEqual(self.client.get(self.message_url).json(), {'text':text})
        self.assertEqual(self.client.get(reverse('call_center_display_data'), **self.lan_headers).json()['management_message'], text)
        self.assertEqual(self.message_model.objects.count(), 1)
        self.assertEqual(self.message_model.objects.get().updated_by, self.owner)
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'پیام دومِ نمونه'}).status_code, 302)
        self.assertEqual(self.message_model.objects.count(), 1)
        self.assertEqual(self.client.get(self.lan_message, **self.lan_headers).json(), {'text':'پیام دومِ نمونه'})
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_clear','text':'مقدار قبلی'}).status_code, 302)
        self.assertEqual(self.client.get(self.lan_message, **self.lan_headers).json(), {'text':''})
        self.assertEqual(wall_payload(), before)
        self.assertEqual(self.message_model.objects.count(), 1)
        audit = AuditLog.objects.filter(action__in=['wall_message_clear','wall_message_save'])
        self.assertEqual(audit.count(),3)
        self.assertFalse(AuditLog.objects.filter(metadata__payload__text__isnull=False).exists())
        self.assertNotIn(text, str(list(audit.values('summary','metadata'))))

    def test_lan_access_public_denied_staff_cannot_edit_impersonation_and_inactive_denied(self):
        from django.test import Client
        self.assertEqual(self.client.get(self.message_url).status_code,404)
        self.assertEqual(self.client.get(self.lan_message, HTTP_HOST='staff.greenlifeclinics.com', HTTP_X_REAL_IP='192.168.40.23').status_code,404)
        self.assertEqual(self.client.get(self.lan_message, HTTP_HOST='192.168.40.96', HTTP_X_REAL_IP='8.8.8.8').status_code,404)
        with self.settings(LAN_MODE=False):
            self.assertEqual(self.client.get(self.lan_message, **self.lan_headers).status_code,404)
        self.assertEqual(self.client.post(self.lan_message, {'text':'مقدار نمونه'}, **self.lan_headers).status_code,405)
        self.assertEqual(self.client.post(self.lan_url, {'action':'wall_message_save','text':'مقدار نمونه'}, **self.lan_headers).status_code,405)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'مقدار نمونه'}).status_code,404)
        self.assertEqual(self.client.get(self.message_url).status_code,404)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(self.message_url, {'text':'مقدار نمونه'}).status_code,405)
        session = self.client.session
        session['impersonator_user_id'] = self.staff.pk
        session.save()
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'مقدار نمونه'}).status_code,404)
        self.assertEqual(self.client.get(self.message_url).status_code,404)
        session = self.client.session
        del session['impersonator_user_id']
        session.save()
        csrf_client=Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        rejected=csrf_client.post(self.url, {'action':'wall_message_save','text':'مقدار نمونه'})
        # Staff's CSRF failure handler redirects to a fresh GET page; it must
        # not execute the write despite returning a redirect.
        self.assertEqual(rejected.status_code,302)
        self.assertFalse(self.message_model.objects.exists())
        EmployeeProfile.objects.filter(user=self.owner).update(is_active=False)
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'مقدار نمونه'}).status_code,404)
        self.assertFalse(self.message_model.objects.exists())

    def test_invalid_and_unsafe_message_input_plain_text_and_never_markup(self):
        self.client.force_login(self.owner)
        text = 'نمونه </script><img src=x onerror=alert(1)>'
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':text}).status_code,302)
        self.assertEqual(self.client.get(self.lan_message, **self.lan_headers).json(), {'text':text})
        html = self.client.get(self.lan_url, **self.lan_headers)
        self.assertNotContains(html, '<img src=x onerror=alert(1)>')
        self.assertContains(html, '&lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;')
        self.assertContains(html, 'content.textContent=text')
        self.assertContains(html, 'setInterval(refreshWallMessage,5000)')
        for draft in ['x'*101, '', '  ', 'نمونه\u202e', 'نمونه\x00']:
            response=self.client.post(self.url, {'action':'wall_message_save','text':draft})
            self.assertEqual(response.status_code,400)
            self.assertContains(response,'role="alert"',status_code=400)
            self.assertEqual(self.message_model.objects.get().text,text)
        self.assertEqual(self.client.post(self.url, {'action':'wall_message_save','text':'باهم  می\u200cتوانیم\nامروز'}).status_code,302)
        self.assertEqual(self.message_model.objects.get().text,'باهم می\u200cتوانیم امروز')
