"""Synthetic actual-route date country and localized filter roundtrip checks."""
from datetime import date,datetime,time,timedelta,timezone as utc
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase,SimpleTestCase,RequestFactory,override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import Branch,Country,EmployeeProfile,PatientProfile,VisitAppointment,FinancialTransaction,ReferralProfile,ReferralLead,CustomerPortalMember
from core.staff_dates import format_staff_date
from core.staff_date_filters import date_filter,filter_country,range_filter
from payments.models import PaymentRequest
from schools.models import Organization,SchoolProgram,FamilyEnrollment,Child

DAY=date(2026,12,22)
STAMP=datetime(2026,12,22,10,0,tzinfo=utc.utc)

class FilterAdapterTests(SimpleTestCase):
    def request(self,p,code='IR'):
        req=RequestFactory().get('/',p);req.country_scope_code=code;return req
    def test_strict_country_and_machine_compatibility(self):
        for code in ('IR','TR'):
            request=self.request({'date_local':format_staff_date(DAY,code),'date':'2024-01-01'},code)
            result=date_filter(request,'date',filter_country(request));self.assertEqual(result.value,DAY);self.assertEqual(result.iso,DAY.isoformat())
            canonical=date_filter(self.request({'date':DAY.isoformat()},code),'date',code);self.assertEqual(canonical.value,DAY)
        mixed=self.request({'date_local':'1405/10/01'},'ALL');self.assertTrue(date_filter(mixed,'date',filter_country(mixed)).error)
        mixed=self.request({'date_local':'1405/10/01','filter_calendar':'IR'},'ALL');self.assertEqual(date_filter(mixed,'date',filter_country(mixed)).value,DAY)
        self.assertTrue(date_filter(self.request({'date_local':'1405/12/31'}),'date','IR').error)
        self.assertTrue(range_filter(self.request({'from_local':'1405/10/02','to_local':'1405/10/01'}),'IR')[2])
        self.assertIsNone(date_filter(self.request({'date':'2026-12-22','date_local':''}),'date','IR').value)

@override_settings(EXECUTIVE_USERNAMES={'phase2-owner-synthetic'})
class Phase2ActualRouteTests(TestCase):
    def setUp(self):
        self.ir=Country.objects.get(code='IR');self.tr=Country.objects.get(code='TR')
        self.b1=Branch.objects.create(name='IR synthetic phase2',country=self.ir);self.b2=Branch.objects.create(name='TR synthetic phase2',country=self.tr)
        self.owner=self.user('phase2-owner-synthetic','admin',self.b1)
    def user(self,name,role,branch):
        user=User.objects.create_user(name,password='synthetic')
        EmployeeProfile.objects.update_or_create(user=user,defaults={'role':role,'branch':branch,'country':branch.country,'is_active':True})
        return user
    def test_expense_local_query_same_as_canonical_and_bad_filter_fails_closed(self):
        for branch,day in [(self.b1,STAMP),(self.b2,STAMP+timedelta(days=1))]:
            payment=PaymentRequest.objects.create(kind='payment',amount_toman=222,description='synthetic phase2 '+branch.name,requester=self.owner,branch=branch)
            PaymentRequest.objects.filter(pk=payment.pk).update(created_at=day)
        self.client.force_login(self.owner);url=reverse('payments_expenses')
        old=self.client.get(url,{'from':DAY.isoformat(),'to':DAY.isoformat()})
        new=self.client.get(url,{'from_local':format_staff_date(DAY,'IR'),'to_local':format_staff_date(DAY,'IR')})
        self.assertEqual(old.status_code,200);self.assertEqual(new.status_code,200)
        self.assertEqual([x.pk for x in old.context['requests_page']],[x.pk for x in new.context['requests_page']]);self.assertEqual(new.context['requests_page'].paginator.count,1)
        self.assertContains(new,'name="from_local"');self.assertContains(new,DAY.isoformat());self.assertContains(new,format_staff_date(DAY,'IR'))
        invalid=self.client.get(url,{'from_local':'1405/12/31'});self.assertEqual(invalid.context['requests_page'].paginator.count,0);self.assertContains(invalid,'role="alert"')
        self.assertEqual(PaymentRequest.objects.count(),2);self.assertEqual(old.context['summary'],invalid.context['summary'])
    def test_patient_quick_display_country_and_canonical_storage(self):
        for branch,phone in [(self.b1,'09129997101'),(self.b2,'09129997102')]:
            with self.subTest(country=branch.country.code):
                user=self.user('phase2-clinical-'+branch.country.code,'consultant',branch)
                p=PatientProfile.objects.create(full_name='Synthetic phase2 '+branch.country.code,phone=phone,home_branch=branch)
                a=VisitAppointment.objects.create(branch=branch,full_name=p.full_name,phone=phone,appointment_date=DAY,appointment_time=time(10),status='arrived',source='receptionist',created_by=user)
                f=FinancialTransaction.objects.create(source='manual',branch=branch,appointment=a,occurred_at=STAMP,amount=Decimal('12000'),entry_type='inc',review_status='approved',recorded_by=user)
                self.client.force_login(user);r=self.client.get(reverse('patient_360_quick_from_appointment',args=[a.pk]))
                self.assertEqual(r.status_code,200);d=r.json()['patient'];self.assertEqual(d['recent_appointments'][0]['date'],format_staff_date(DAY,branch.country.code));self.assertEqual(d['latest_payment']['date'],format_staff_date(STAMP,branch.country.code))
                a.refresh_from_db();f.refresh_from_db();self.assertEqual(a.appointment_date,DAY);self.assertEqual(f.occurred_at,STAMP);self.assertEqual(f.amount,Decimal('12000'))
    def test_callback_local_date_filter_and_management_rows(self):
        source=self.user('phase2-ref-source','employee',self.b1);ref=ReferralProfile.objects.get_or_create(user=source,defaults={'referral_code':'PHASE2SYNTH'})[0]
        due=timezone.localdate()+timedelta(days=10)
        for branch,phone in [(self.b1,'09129997201'),(self.b2,'09129997202')]:
            with self.subTest(country=branch.country.code):
                worker=self.user('phase2-worker-'+branch.country.code,'call_center',branch)
                lead=ReferralLead.objects.create(referrer=ref,full_name='Synthetic callback '+branch.country.code,phone=phone,country=branch.country,assigned_to=worker.profile,status='contacted',contact_result='follow_up',next_follow_up=due)
                self.client.force_login(worker);url=reverse('call_center_follow_up_agenda');res=self.client.get(url,{'tab':'future','date_local':format_staff_date(due,branch.country.code)})
                self.assertEqual(res.status_code,200);self.assertEqual(res.context['page'].paginator.count,1);self.assertContains(res,format_staff_date(due,branch.country.code));self.assertIn(due.isoformat(),res.context['page_query'])
                bad=self.client.get(url,{'tab':'future','date_local':'bad'});self.assertEqual(bad.context['page'].paginator.count,0)
                lead.refresh_from_db();self.assertEqual(lead.next_follow_up,due)
        self.client.force_login(self.owner);r=self.client.get(reverse('management_follow_up_agenda'),{'tab':'future','date':due.isoformat()});self.assertEqual(r.status_code,200)
        self.assertContains(r,format_staff_date(due,'IR'));self.assertContains(r,format_staff_date(due,'TR'))
    def test_school_row_country_and_local_filter(self):
        for i,branch in enumerate((self.b1,self.b2)):
            staff=self.user('phase2-school-'+branch.country.code,'consultant',branch);staff.profile.can_manage_schools=True;staff.profile.save(update_fields=['can_manage_schools'])
            org=Organization.objects.create(branch=branch,name='Synthetic school '+branch.country.code,created_by=staff)
            program=SchoolProgram.objects.create(organization=org,coordinator=staff,terms='Synthetic',ends_on=DAY)
            member=CustomerPortalMember.objects.create(phone='0912999730'+str(i),referral_code='SYNTHPHASE2'+str(i));enrollment=FamilyEnrollment.objects.create(program=program,member=member,parent_name='Synthetic parent',consent_at=STAMP,terms_snapshot='Synthetic',appointment_at=STAMP)
            Child.objects.create(enrollment=enrollment,name='Synthetic child',birth_date=date(2016,1,1),sex='f');FamilyEnrollment.objects.filter(pk=enrollment.pk).update(created_at=STAMP)
            self.client.force_login(staff);r=self.client.get(reverse('schools_detail',args=[program.pk]));self.assertEqual(r.status_code,200);self.assertContains(r,format_staff_date(DAY,branch.country.code));self.assertContains(r,format_staff_date(STAMP,branch.country.code,with_time=True))
            r=self.client.get(reverse('schools_dashboard'),{'from_local':format_staff_date(DAY,branch.country.code),'to_local':format_staff_date(DAY,branch.country.code)});self.assertEqual(r.status_code,200);self.assertEqual(r.context['metrics'][0]['count'],1)
            bad=self.client.get(reverse('schools_dashboard'),{'from_local':'bad'});self.assertEqual(bad.context['metrics'][0]['count'],0);self.assertContains(bad,'role="alert"')
            enrollment.refresh_from_db();self.assertEqual(enrollment.appointment_at,STAMP)
    def test_school_known_branch_clinical_date_form_roundtrip(self):
        from schools.forms import GrowthForm,ChildForm
        for branch in (self.b1,self.b2):
            code=branch.country.code
            birthday=date(2016,1,1)
            measure=timezone.localdate()-timedelta(days=1)
            followup=measure+timedelta(days=12)
            cf=ChildForm({'name':'Synthetic child','birth_date':format_staff_date(birthday,code),'sex':'f'},country=branch.country)
            self.assertTrue(cf.is_valid(),cf.errors);self.assertEqual(cf.cleaned_data['birth_date'],birthday)
            gf=GrowthForm({'measured_on':format_staff_date(measure,code),'height_cm':'130','weight_kg':'32','interpretation':'Synthetic','follow_up_on':format_staff_date(followup,code)},country=branch.country)
            self.assertTrue(gf.is_valid(),gf.errors);self.assertEqual(gf.cleaned_data['measured_on'],measure);self.assertEqual(gf.cleaned_data['follow_up_on'],followup)
            bad=GrowthForm({'measured_on':'bad','height_cm':'130','weight_kg':'32','interpretation':'Synthetic'},country=branch.country);self.assertFalse(bad.is_valid())
            # Canonical old ISO remains valid for existing integrations without writing anything.
            cf=ChildForm({'name':'Synthetic','birth_date':birthday.isoformat(),'sex':'f'},country=branch.country);self.assertTrue(cf.is_valid(),cf.errors);self.assertEqual(cf.cleaned_data['birth_date'],birthday)
    def test_public_network_dates_country_and_member_scope(self):
        from public_network.models import PublicNetworkMember
        members=[]
        for branch,phone in [(self.b1,'+989129998101'),(self.b2,'+905559998102')]:
            code=branch.country.code
            owner=User.objects.create_user('phase2-public-'+code,password='synthetic')
            sponsor=PublicNetworkMember.objects.create(user=owner,country=branch.country,phone=phone,photo='public-network/synthetic-calendar.png',preferred_language='tr' if code=='TR' else 'fa')
            child_user=User.objects.create_user('phase2-direct-'+code,password='synthetic')
            child=PublicNetworkMember.objects.create(user=child_user,country=branch.country,sponsor=sponsor,phone=phone[:-1]+'3',photo='public-network/synthetic-calendar.png',preferred_language='tr' if code=='TR' else 'fa')
            PublicNetworkMember.objects.filter(pk=child.pk).update(created_at=STAMP)
            members.append((owner,child,code))
        # Public accounts can see only their own direct members. The visible
        # dates derive from each row's actual country, not the current viewer.
        for owner,child,code in members:
            with self.subTest(country=code):
                self.client.force_login(owner)
                url=reverse('public_network:turkey_dashboard' if code=='TR' else 'public_network:dashboard')
                page=self.client.get(url)
                self.assertEqual(page.status_code,200)
                self.assertContains(page,format_staff_date(STAMP,code,with_time=True))
                self.assertContains(page,child.user.username)
                other=next(c for _,c,k in members if k!=code)
                self.assertNotContains(page,other.user.username)
        unknown_user=User.objects.create_user('phase2-public-country-unknown',password='synthetic')
        unknown=PublicNetworkMember.objects.create(user=unknown_user,country=None,phone='+989129998199',photo='public-network/synthetic-calendar.png')
        PublicNetworkMember.objects.filter(pk=unknown.pk).update(created_at=STAMP)
        self.client.force_login(self.owner)
        page=self.client.get(reverse('public_network:management'))
        self.assertEqual(page.status_code,200)
        self.assertContains(page,format_staff_date(STAMP,'IR',with_time=True));self.assertContains(page,format_staff_date(STAMP,'TR',with_time=True));self.assertContains(page,'تقویم نامشخص')
        self.assertEqual(PublicNetworkMember.objects.get(pk=unknown.pk).country_id,None)
        self.assertEqual(PublicNetworkMember.objects.get(pk=unknown.pk).created_at,STAMP)

    def test_customer_request_history_uses_exact_branch_only(self):
        from core.models import CustomerServiceRequest
        customer=CustomerPortalMember.objects.create(phone='09129997501',referral_code='SYNTHPHASE2CUST')
        foreign=CustomerPortalMember.objects.create(phone='09129997502',referral_code='SYNTHPHASE2FOREIGN')
        for branch in (self.b1,self.b2):
            row=CustomerServiceRequest.objects.create(member=customer,kind='device',branch=branch,status='resolved',preferred_date=DAY)
            CustomerServiceRequest.objects.filter(pk=row.pk).update(created_at=STAMP)
        other=CustomerServiceRequest.objects.create(member=foreign,kind='device',branch=self.b1,status='resolved',preferred_date=DAY-timedelta(days=1))
        CustomerServiceRequest.objects.filter(pk=other.pk).update(created_at=STAMP-timedelta(days=1))
        self.client.logout();session=self.client.session;session['gl_customer_member_id']=customer.pk;session['gl_customer_auth_at']=timezone.now().timestamp();session.save()
        response=self.client.get(reverse('customer_request',args=['device']));self.assertEqual(response.status_code,200)
        self.assertContains(response,format_staff_date(STAMP,'IR'));self.assertContains(response,format_staff_date(STAMP,'TR'))
        self.assertEqual(len(response.context['requests']),2);self.assertNotIn(other.pk,[row.pk for row in response.context['requests']])
        self.assertEqual(CustomerServiceRequest.objects.filter(member=customer,preferred_date=DAY,created_at=STAMP).count(),2)
