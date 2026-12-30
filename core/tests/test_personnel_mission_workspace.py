"""Existing mission workspace relocation; synthetic actual HTTP entrypoints."""
from datetime import date,timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase,Client,RequestFactory,override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import Branch,Country,EmployeeProfile,LeaveRequest,PayrollSnapshot,FinancialTransaction
from core.payroll_review_models import PayrollMissionDay,PayrollReviewVersion
from core.payroll_mission_views import mission_workspace_allowed,valid_mission_day
from core.payroll_month_preview import preview
from payments.models import PaymentRequest

class MissionPersonnelTests(TestCase):
    def setUp(self):
        self.a=Branch.objects.create(name='Synthetic mission A')
        self.b=Branch.objects.create(name='Synthetic mission B')
        self.day=date(2026,12,22);self.next=self.day+timedelta(days=1)
        self.staff,self.profile=self.person('mission-employee','employee',self.a)
        self.manager,self.manager_profile=self.person('mission-manager','manager',self.a)
        self.other,self.other_profile=self.person('mission-other','manager',self.b)
        self.plan=LeaveRequest.objects.create(user=self.staff,request_type='mission',start_date=self.day,end_date=self.next,status='approved',reviewed_by=self.manager)
        self.url=reverse('payroll_mission_workspace')
        self.query='from_day=2026-12-22&to_day=2026-12-23&status=pending'
    def person(self,name,role,branch):
        user=get_user_model().objects.create_user(name,password='synthetic-unused')
        p,_=EmployeeProfile.objects.get_or_create(user=user);p.role=role;p.branch=branch;p.is_active=True;p.save()
        return user,p
    def payload(self,day=None,driver=False,plan=None,**extra):
        data={'request':(plan or self.plan).pk,'day':(day or self.day).isoformat(),'destination':'Synthetic destination','completion_note':'Synthetic proof'}
        if driver:data['driving']='on'
        return {**data,**extra}
    def counts(self):
        return tuple(x.objects.count() for x in (PayrollSnapshot,FinancialTransaction,PaymentRequest,PayrollReviewVersion))
    def register(self,day=None,driver=False,query=''):
        self.client.force_login(self.staff)
        return self.client.post(self.url+('?' + query if query else ''),self.payload(day,driver))
    def review(self,pk,decision='approved',query=''):
        self.client.force_login(self.manager)
        return self.client.post(reverse('payroll_mission_review',args=[pk])+('?' + query if query else ''),
                                {'decision':decision,'note':'Synthetic review'})
    def test_existing_url_not_duplicated_and_nav_in_personnel(self):
        self.assertEqual(self.url,'/requests/mission-completed/')
        self.client.force_login(self.staff);r=self.client.get(self.url)
        self.assertEqual(r.status_code,200);self.assertContains(r,'پرسنل / حضور و غیاب / مأموریت')
        self.assertContains(r,'mission-personnel-nav');self.assertNotContains(r,'class="gl-review"')
        html=r.content.decode();nav=html.split('<nav class="app-nav">',1)[1]
        self.assertLess(nav.index('href="/attendance/"'),nav.index('class="mission-personnel-nav'))
        self.assertContains(r,'href="/requests/"')
        self.assertEqual(self.client.get(reverse('payroll_review')).status_code,403)
    def test_jalali_submission_filter_and_visible_rows(self):
        self.client.force_login(self.staff)
        r=self.client.get(self.url)
        self.assertContains(r,'1405/10/01 تا 1405/10/02')
        payload={**self.payload(),'day':'1405/10/01'}
        response=self.client.post(self.url+'?from_day=1405/10/01',payload)
        self.assertRedirects(response,self.url+'?from_day=2026-12-22',fetch_redirect_response=False)
        r=self.client.get(self.url+'?from_day=2026-12-22')
        self.assertContains(r,'<td>1405/10/01</td>',html=True)
        self.assertContains(r,'value="1405/10/01"')
        self.assertNotContains(r,'<td>2026-12-22</td>',html=True)
        self.assertEqual(PayrollMissionDay.objects.get(profile=self.profile).day,self.day)
        # Legacy persisted mission branch without a country: do not guess Iran.
        Branch.objects.filter(pk=self.a.pk).update(country=None)
        r=self.client.get(self.url+'?from_day=2026-12-22')
        self.assertEqual(r.status_code,200)
        self.assertContains(r,'<td>تقویم نامشخص</td>',html=True)

    def test_claimant_register_two_days_rates_and_duplicate_no_write(self):
        before=self.counts();r=self.register(self.day,False,self.query);self.assertRedirects(r,self.url+'?'+self.query,fetch_redirect_response=False)
        r=self.register(self.next,True,self.query);self.assertRedirects(r,self.url+'?'+self.query,fetch_redirect_response=False)
        self.assertEqual(PayrollMissionDay.objects.filter(profile=self.profile).count(),2)
        r=self.register(self.day,True);self.assertEqual(r.status_code,200)
        normal,driver=PayrollMissionDay.objects.filter(profile=self.profile).order_by('day')
        self.assertFalse(normal.driving);self.assertTrue(driver.driving);self.assertEqual(normal.status,'pending')
        self.assertEqual(self.counts(),before)
        self.review(normal.pk,query=self.query);self.review(driver.pk,query=self.query)
        normal.refresh_from_db();driver.refresh_from_db();self.assertTrue(valid_mission_day(normal));self.assertTrue(valid_mission_day(driver))
        self.assertEqual(self.counts(),before)
        cfg=PayrollReviewVersion.objects.create(effective_month=self.day,values={'mission':'23','mission_driver':'47'},created_by=self.manager)
        c=preview(self.profile,self.day,date(2027,1,21),cfg,None)
        self.assertEqual(c.amounts['mission'],Decimal('700'))
    def test_registration_rejects_wrong_day_other_plan_rejected_and_locked(self):
        before=self.counts();self.client.force_login(self.staff)
        r=self.client.post(self.url,self.payload(day=self.day-timedelta(days=1)));self.assertEqual(r.status_code,200)
        foreign=LeaveRequest.objects.create(user=self.other,request_type='mission',start_date=self.day,end_date=self.day,status='approved',reviewed_by=self.manager)
        self.assertEqual(self.client.post(self.url,self.payload(plan=foreign)).status_code,200)
        self.plan.status='rejected';self.plan.save();self.assertEqual(self.client.post(self.url,self.payload()).status_code,200)
        self.assertEqual(PayrollMissionDay.objects.count(),0);self.assertEqual(self.counts(),before)
        self.plan.status='approved';self.plan.save();PayrollSnapshot.objects.create(profile=self.profile,month_start=self.day)
        self.assertEqual(self.client.post(self.url,self.payload()).status_code,200);self.assertEqual(PayrollMissionDay.objects.count(),0)
    def test_queue_scope_dates_pending_count_and_filter_after_review(self):
        self.register(self.day);self.register(self.next,True)
        rows=list(PayrollMissionDay.objects.order_by('day'));self.client.force_login(self.manager)
        q='from_day=2026-12-23&to_day=2026-12-23&status=approved'
        r=self.client.get(self.url+'?'+q);self.assertEqual(r.context['pending_total'],2);self.assertEqual(list(r.context['queue']),[rows[1]])
        resp=self.review(rows[1].pk,query=q);self.assertRedirects(resp,self.url+'?'+q,fetch_redirect_response=False)
        r=self.client.get(self.url+'?'+q);self.assertEqual(r.context['pending_total'],1);self.assertEqual(list(r.context['queue']),[])
        self.client.force_login(self.other);r=self.client.get(self.url);self.assertEqual(r.context['pending_total'],0)
        self.assertEqual(self.client.post(reverse('payroll_mission_review',args=[rows[0].pk]),{'decision':'approved','note':'forged'}).status_code,403)
    def test_own_status_and_date_filter(self):
        self.register(self.day);self.register(self.next)
        row=PayrollMissionDay.objects.get(day=self.next);self.review(row.pk)
        self.client.force_login(self.staff);r=self.client.get(self.url+'?status=approved&from_day=2026-12-23')
        self.assertEqual(list(r.context['rows']),[PayrollMissionDay.objects.get(pk=row.pk)])
        self.assertFalse(r.context['can_review']);self.assertEqual(list(r.context['queue']),[])
        r=self.client.get(self.url+'?from_day=2026-12-23&to_day=2026-12-22')
        self.assertTrue(r.context['filters'].errors)
    def test_review_post_only_no_self_or_duplicate_and_no_open_redirect(self):
        self.register();row=PayrollMissionDay.objects.get();url=reverse('payroll_mission_review',args=[row.pk])
        self.client.force_login(self.staff);self.assertEqual(self.client.post(url,{'decision':'approved','note':'self'}).status_code,403)
        self.client.force_login(self.manager);self.assertEqual(self.client.get(url).status_code,405)
        r=self.review(row.pk,query='next=https://example.invalid/&status=pending');self.assertRedirects(r,self.url+'?status=pending',fetch_redirect_response=False)
        row.refresh_from_db();original=(row.status,row.reviewed_by_id,row.reviewed_at,row.review_note);before=self.counts()
        self.review(row.pk,decision='rejected');row.refresh_from_db()
        self.assertEqual((row.status,row.reviewed_by_id,row.reviewed_at,row.review_note),original);self.assertEqual(self.counts(),before)
    def test_csrf_for_register_and_approval(self):
        client=Client(enforce_csrf_checks=True);client.force_login(self.staff)
        self.assertIn(client.post(self.url,self.payload()).status_code,(403,302))
        self.assertEqual(PayrollMissionDay.objects.count(),0)
        self.register();row=PayrollMissionDay.objects.get();client.force_login(self.manager)
        self.assertIn(client.post(reverse('payroll_mission_review',args=[row.pk]),{'decision':'approved','note':'no csrf'}).status_code,(403,302))
        row.refresh_from_db();self.assertEqual(row.status,'pending')
    def test_impersonation_and_unauthorized_profiles(self):
        for role in ('scan_station','referrer'):
            u,p=self.person('mission-block-'+role,role,self.a)
            self.client.force_login(u);self.assertEqual(self.client.get(self.url).status_code,403)
        self.profile.is_active=False;self.profile.save(update_fields=['is_active']);self.client.force_login(self.staff)
        self.assertIn(self.client.get(self.url).status_code,(403,302))
        self.profile.is_active=True;self.profile.save(update_fields=['is_active'])
        self.client.force_login(self.staff);session=self.client.session;session['impersonator_user_id']=self.manager.pk;session.save()
        self.assertEqual(self.client.get(self.url).status_code,403)
    def test_country_and_missing_request_access_gate(self):
        req=RequestFactory().get(self.url);self.assertFalse(mission_workspace_allowed(req))
        req.user=get_user_model().objects.get(pk=self.staff.pk);req.session={};req.country_scope=self.profile.country
        self.assertTrue(mission_workspace_allowed(req))
        req.country_scope=Country.objects.create(code='ZZ',name_english='Synthetic country',name_local='Synthetic country')
        self.assertFalse(mission_workspace_allowed(req))
    def test_light_internal_manager_group_link_no_review_privilege(self):
        u,p=self.person('mission-internal-light','internal_manager',self.a)
        p.preferred_theme='light';p.save(update_fields=['preferred_theme'])
        self.client.force_login(u);r=self.client.get(self.url)
        self.assertEqual(r.status_code,200);self.assertContains(r,'پرسنل و عملکرد');self.assertContains(r,'mission-personnel-nav')
        self.assertFalse(r.context['can_review'])
