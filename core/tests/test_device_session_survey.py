from datetime import timedelta,time
from django.contrib.auth.models import User
from django.test import TestCase,Client,override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import (Branch,CustomerPortalMember,CustomerServiceRequest,PatientProfile,
    VisitAppointment,DeviceTypeSchedule,DeviceCabin,PhysicalDevice,DeviceSessionBooking,DeviceSessionSurvey,
    SmsMessageLog,SmsScheduledMessage)
from core.device_session_survey import candidate_amount_toman,eligible_operators,operator_title_allowed


@override_settings(DEVICE_SESSION_SURVEY_ENABLED=True,DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON='["Synthetic operator"]',PAYROLL_CLINICAL_RATE_POLICY_JSON='[{"effective_from": "2000-01-01", "approved": true, "survey_toman": {"1": -113, "2": -71, "3": 0, "4": 71, "5": 113}}]')
class DeviceSessionSurveyTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='Synthetic survey branch')
        self.other_branch=Branch.objects.create(name='Synthetic other branch')
        self.staff=User.objects.create_superuser('synthetic-survey-staff','s@example.invalid','test')
        self.staff.profile.role='admin';self.staff.profile.branch=self.branch;self.staff.profile.save()
        self.operator=User.objects.create_user('synthetic-device-operator')
        self.operator.profile.branch=self.branch;self.operator.profile.role='employee';self.operator.profile.job_title='Synthetic operator';self.operator.profile.save()
        self.other_operator=User.objects.create_user('synthetic-other-operator')
        self.other_operator.profile.branch=self.other_branch;self.other_operator.profile.role='employee';self.other_operator.profile.job_title='Synthetic operator';self.other_operator.profile.save()
        self.patient=PatientProfile.objects.create(full_name='Synthetic own patient',phone='+989001111111',home_branch=self.branch)
        self.member=CustomerPortalMember.objects.create(phone='09001111111',referral_code='SYNTH-ONE')
        self.other=CustomerPortalMember.objects.create(phone='09001111112',referral_code='SYNTH-TWO')
        self.appointment=VisitAppointment.objects.create(branch=self.branch,full_name='Synthetic visit',phone='۰۹۰۰۱۱۱۱۱۱۱',
                            appointment_date=timezone.localdate(),appointment_time=time(10))
        self.kind=DeviceTypeSchedule.objects.create(code='SURVEY',name='Synthetic device',treatment_minutes=30,preparation_minutes=10)
        self.cabin=DeviceCabin.objects.create(branch=self.branch,name='Synthetic Cabin')
        self.device=PhysicalDevice.objects.create(branch=self.branch,device_type=self.kind,name='Synthetic Machine',cabin=self.cabin)
        self.staff_client=Client();self.staff_client.force_login(self.staff)
        self.member_client=self.auth_client(self.member)
        self.other_client=self.auth_client(self.other)
        self.url=reverse('customer_appointments')

    def auth_client(self,member,csrf=False):
        c=Client(enforce_csrf_checks=csrf);session=c.session
        session['gl_customer_member_id']=member.pk;session['gl_customer_auth_at']=timezone.now().timestamp();session.save()
        return c

    def booking(self,**kwargs):
        now=timezone.now()-timedelta(hours=1)
        v=dict(branch=self.branch,patient=self.patient,appointment=self.appointment,cabin=self.cabin,device=self.device,
               operator=self.operator,starts_at=now,treatment_ends_at=now+timedelta(minutes=30),
               blocked_until=now+timedelta(minutes=40),treatment_minutes_snapshot=30,preparation_minutes_snapshot=10)
        v.update(kwargs);return DeviceSessionBooking.objects.create(**v)

    def complete(self,b,**data):
        return self.staff_client.post(reverse('device_booking_status',args=[b.pk,'completed']),data)

    def rate(self,c,s,score,**kwargs):
        return c.post(reverse('customer_device_survey',args=[s.pk]),{'score':score},**kwargs)

    def test_real_completion_and_authenticated_csrf_idempotent_submit(self):
        booking=self.booking()
        CustomerServiceRequest.objects.create(member=self.member,kind='device',branch=self.branch,
                    status='booked',device_session=booking)
        self.assertEqual(self.complete(booking).status_code,302)
        survey=DeviceSessionSurvey.objects.get(booking=booking)
        self.assertEqual((survey.member_id,survey.operator_id,survey.branch_id),(self.member.pk,self.operator.pk,self.branch.pk))
        self.assertIsNone(survey.score);self.assertEqual(candidate_amount_toman(survey),0)
        self.assertEqual(self.complete(booking).status_code,302)
        self.assertEqual(DeviceSessionSurvey.objects.count(),1)
        self.assertContains(self.member_client.get(self.url),'چقدر از تجربه این جلسه رضایت داشتید؟')
        self.assertNotContains(self.other_client.get(self.url),'Synthetic Machine')
        self.assertNotContains(self.member_client.get(self.url),self.operator.username)
        self.assertEqual(self.rate(self.other_client,survey,5).status_code,404)
        self.assertEqual(self.rate(self.staff_client,survey,5).status_code,401)
        self.assertEqual(self.rate(Client(),survey,5).status_code,401)
        protected=self.auth_client(self.member,csrf=True)
        page=protected.get(self.url);self.assertEqual(page.status_code,200)
        self.assertEqual(self.rate(protected,survey,5).status_code,403)
        token=protected.cookies['csrftoken'].value
        self.assertEqual(self.rate(protected,survey,5,HTTP_X_CSRFTOKEN=token).status_code,302)
        survey.refresh_from_db();self.assertEqual(survey.score,5);self.assertEqual(candidate_amount_toman(survey),113)
        submitted=survey.submitted_at
        self.assertEqual(self.rate(protected,survey,5,HTTP_X_CSRFTOKEN=token).status_code,302)
        self.assertEqual(self.rate(protected,survey,1,HTTP_X_CSRFTOKEN=token).status_code,409)
        survey.refresh_from_db();self.assertEqual(survey.submitted_at,submitted);self.assertEqual(survey.score,5)
        self.assertContains(protected.get(self.url),'امتیاز ثبت‌شده: 5 از 5')
        self.assertEqual(SmsMessageLog.objects.count(),0);self.assertEqual(SmsScheduledMessage.objects.count(),0)

    def test_completion_selection_same_branch_title_only_and_missing(self):
        missing=self.booking(operator=None)
        self.assertEqual(self.complete(missing,survey_operator=self.other_operator.pk).status_code,404)
        self.assertEqual(self.complete(missing,survey_operator=self.staff.pk).status_code,404)
        missing.refresh_from_db();self.assertEqual(missing.status,'booked')
        self.assertEqual(self.complete(missing,survey_operator=self.operator.pk).status_code,302)
        self.assertEqual(DeviceSessionSurvey.objects.get(booking=missing).operator_id,self.operator.pk)
        other=self.booking(operator=None)
        self.assertEqual(self.complete(other).status_code,302)
        self.assertFalse(DeviceSessionSurvey.objects.filter(booking=other).exists())
        other.refresh_from_db();self.assertEqual(other.status,'completed');self.assertIsNone(other.operator_id)

    def test_operator_titles_exact_normalization_branch_role_and_activity(self):
        def person(name,title,role='employee',branch=None,active=True,profile_active=True):
            user=User.objects.create_user(name,is_active=active)
            user.profile.branch=branch or self.branch
            user.profile.role=role
            user.profile.job_title=title
            user.profile.is_active=profile_active
            user.profile.save()
            return user
        normalized=person('synthetic-normalized','  Ｓynthetic   OPERATOR ')
        similar=person('synthetic-similar','Synthetic operator assistant')
        person('synthetic-disabled','Synthetic operator',active=False)
        person('synthetic-profile-disabled','Synthetic operator',profile_active=False)
        person('synthetic-other-role','Synthetic operator',role='manager')
        self.assertSetEqual(set(eligible_operators(self.branch.pk).values_list('pk',flat=True)),{self.operator.pk,normalized.pk})
        self.assertFalse(eligible_operators(None).exists())
        self.assertTrue(operator_title_allowed(normalized.profile.job_title))
        self.assertFalse(operator_title_allowed(similar.profile.job_title))
        b=self.booking(operator=None)
        self.assertEqual(self.complete(b,survey_operator=similar.pk).status_code,404)
        self.assertEqual(self.complete(b,survey_operator=normalized.pk).status_code,302)
        self.assertEqual(DeviceSessionSurvey.objects.get(booking=b).operator_id,normalized.pk)

    def test_unset_or_invalid_title_policy_fails_closed_for_new_selection(self):
        for raw in ('','[]','not-json','{"title":"Synthetic operator"}','["Synthetic operator",null]','[" "]'):
            with self.subTest(raw=raw),override_settings(DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON=raw):
                self.assertFalse(eligible_operators(self.branch.pk).exists())
                b=self.booking(operator=None)
                self.assertEqual(self.complete(b,survey_operator=self.operator.pk).status_code,404)
                b.refresh_from_db();self.assertEqual(b.status,'booked')
                self.assertFalse(DeviceSessionSurvey.objects.filter(booking=b).exists())

    @override_settings(DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON='')
    def test_existing_explicit_assignment_preserved_but_revalidated(self):
        existing=self.booking()
        self.assertEqual(self.complete(existing).status_code,302)
        self.assertTrue(DeviceSessionSurvey.objects.filter(booking=existing).exists())
        off_branch=self.booking(operator=self.other_operator)
        self.complete(off_branch)
        self.assertFalse(DeviceSessionSurvey.objects.filter(booking=off_branch).exists())
        self.operator.is_active=False;self.operator.save(update_fields=['is_active'])
        inactive=self.booking()
        self.complete(inactive)
        self.assertFalse(DeviceSessionSurvey.objects.filter(booking=inactive).exists())

    def test_fail_closed_conflicting_ownership_including_explicit_wrong_link(self):
        wrong=VisitAppointment.objects.create(branch=self.branch,full_name='Wrong',phone=self.other.phone,
                             appointment_date=timezone.localdate(),appointment_time=time(11))
        mismatch=self.booking(appointment=wrong)
        self.complete(mismatch);self.assertFalse(DeviceSessionSurvey.objects.filter(booking=mismatch).exists())
        linked=self.booking()
        CustomerServiceRequest.objects.create(member=self.other,kind='device',status='booked',branch=self.branch,device_session=linked)
        self.complete(linked);self.assertFalse(DeviceSessionSurvey.objects.filter(booking=linked).exists())
        good=self.booking();self.complete(good)
        survey=DeviceSessionSurvey.objects.get(booking=good)
        CustomerServiceRequest.objects.create(member=self.other,kind='device',status='booked',branch=self.branch,device_session=good)
        self.assertEqual(self.rate(self.member_client,survey,4).status_code,404)
        self.assertNotContains(self.member_client.get(self.url),'چقدر از تجربه این جلسه رضایت داشتید؟')

    def test_reopened_void_keeps_history_and_no_second_survey(self):
        b=self.booking();self.complete(b);s=DeviceSessionSurvey.objects.get(booking=b)
        self.assertEqual(self.rate(self.member_client,s,2).status_code,302)
        s.refresh_from_db();self.assertEqual(candidate_amount_toman(s),-71)
        self.assertEqual(self.staff_client.post(reverse('device_booking_status',args=[b.pk,'booked'])).status_code,302)
        s.refresh_from_db();self.assertIsNotNone(s.voided_at);self.assertEqual(s.score,2)
        self.assertEqual(candidate_amount_toman(s),0);self.assertEqual(self.rate(self.member_client,s,2).status_code,404)
        self.complete(b);self.assertEqual(DeviceSessionSurvey.objects.filter(booking=b).count(),1)
        self.assertNotContains(self.member_client.get(self.url),'امتیاز ثبت‌شده')
        c=self.booking();self.complete(c);sc=DeviceSessionSurvey.objects.get(booking=c)
        self.staff_client.post(reverse('device_booking_status',args=[c.pk,'cancelled']))
        sc.refresh_from_db();self.assertIsNotNone(sc.voided_at);self.assertEqual(self.rate(self.member_client,sc,5).status_code,404)

    def test_no_backfill_no_operator_change_and_invalid_score(self):
        old=self.booking(status='completed')
        self.complete(old);self.assertFalse(DeviceSessionSurvey.objects.filter(booking=old).exists())
        b=self.booking();self.complete(b);s=DeviceSessionSurvey.objects.get(booking=b)
        for val in (0,6,'x','05'):
            self.assertEqual(self.rate(self.member_client,s,val).status_code,400)
        b.operator=self.other_operator;b.save(update_fields=['operator'])
        self.assertEqual(self.rate(self.member_client,s,4).status_code,404)
        self.assertEqual(candidate_amount_toman(s),0)

    def test_customer_can_join_after_completion_without_old_backfill_or_phone_reassignment(self):
        patient=PatientProfile.objects.create(full_name='New synthetic member',phone='09001111113',home_branch=self.branch)
        b=self.booking(patient=patient,appointment=None,farsicom_id='synthetic-import-session')
        self.complete(b);survey=DeviceSessionSurvey.objects.get(booking=b);self.assertIsNone(survey.member_id)
        new=CustomerPortalMember.objects.create(phone='09001111113',referral_code='SYNTH-THREE')
        c=self.auth_client(new)
        self.assertContains(c.get(self.url),'چقدر از تجربه این جلسه رضایت داشتید؟')
        self.assertNotContains(self.other_client.get(self.url),'چقدر از تجربه این جلسه رضایت داشتید؟')
        self.assertEqual(self.rate(c,survey,3).status_code,302)
        survey.refresh_from_db();self.assertEqual(survey.member_id,new.pk);self.assertEqual(candidate_amount_toman(survey),0)
        patient.phone='09001111112';patient.save(update_fields=['phone'])
        self.assertEqual(self.rate(self.other_client,survey,5).status_code,404)
        self.assertEqual(self.rate(c,survey,3).status_code,404)
        self.assertEqual(candidate_amount_toman(survey),0)

    def test_manager_day_candidate_totals_all_scores_and_no_response(self):
        from datetime import datetime
        from core.jalali import format_jalali
        start=timezone.make_aware(datetime.combine(timezone.localdate(),time(10)))
        expected={1:-113,2:-71,3:0,4:71,5:113}
        bookings=[]
        for i,score in enumerate((1,2,3,4,5,None)):
            at=start+timedelta(minutes=40*i)
            b=self.booking(starts_at=at,treatment_ends_at=at+timedelta(minutes=30),blocked_until=at+timedelta(minutes=40))
            self.complete(b);survey=DeviceSessionSurvey.objects.get(booking=b);bookings.append(b)
            if score is not None:self.assertEqual(self.rate(self.member_client,survey,score).status_code,302)
            self.assertEqual(candidate_amount_toman(survey),expected.get(score,0))
        missing=self.booking(operator=None,starts_at=start+timedelta(hours=5),treatment_ends_at=start+timedelta(hours=5,minutes=30),blocked_until=start+timedelta(hours=5,minutes=40))
        self.complete(missing)
        page=self.staff_client.get(reverse('device_booking_schedule'),{'branch':self.branch.pk,'day':format_jalali(timezone.localdate(),persian_digits=False)})
        self.assertEqual(page.status_code,200)
        report=page.context['device_survey_manager_summary']
        self.assertEqual(report['missing_operator'],1)
        self.assertEqual(report['operators'][0]['rated'],5)
        self.assertEqual(report['operators'][0]['unanswered'],1)
        self.assertNotIn('candidate_toman',report['operators'][0])
        with override_settings(PAYROLL_VIEW_USERNAMES={'synthetic-survey-staff'}):
            authorized=self.staff_client.get(reverse('device_booking_schedule'),{'branch':self.branch.pk,'day':format_jalali(timezone.localdate(),persian_digits=False)})
            self.assertEqual(authorized.context['device_survey_manager_summary']['operators'][0]['candidate_toman'],0)
        self.assertContains(page,'اپراتور نامشخص؛ نیازمند پیگیری مدیریت')
        self.assertContains(page,'اپراتور انجام‌دهنده جلسه را هنگام تکمیل انتخاب کنید')
        self.assertNotContains(page,self.other_operator.username)

    @override_settings(DEVICE_SESSION_SURVEY_ENABLED=False)
    def test_disabled_has_no_fact(self):
        b=self.booking();self.complete(b)
        self.assertEqual(DeviceSessionSurvey.objects.count(),0)
        self.assertContains(self.member_client.get(self.url),'این بخش هنوز فعال نشده است.')

    def test_payroll_preview_requires_matching_effective_survey_rates(self):
        from datetime import date,datetime
        from zoneinfo import ZoneInfo
        from decimal import Decimal as D
        from core.models import PayrollSnapshot
        from core.payroll_review_models import PayrollReviewVersion
        from core.payroll_month_preview import preview
        start=date(2026,12,22);end=date(2027,1,21)
        slot=datetime(2026,12,23,10,tzinfo=ZoneInfo('Asia/Tehran'))
        b=self.booking(status='completed',starts_at=slot,treatment_ends_at=slot+timedelta(minutes=30),blocked_until=slot+timedelta(minutes=40))
        s=DeviceSessionSurvey.objects.create(booking=b,member=self.member,owner_phone=self.member.phone,operator=self.operator,branch=self.branch,completed_at=slot,score=2,submitted_at=slot)
        DeviceSessionSurvey.objects.filter(pk=s.pk).update(completed_at=slot,submitted_at=slot)
        employee=PayrollReviewVersion.objects.create(profile=self.operator.profile,effective_month=start,values={'base_mode':'fixed','fixed':'12345','sales_mode':'none','insured':'no'},created_by=self.staff)
        historic=PayrollSnapshot.objects.create(profile=self.operator.profile,month_start=date(2026,11,22),net_salary_toman=1234,closed_by=self.staff)
        def candidate(raw):
            v=PayrollReviewVersion.objects.create(effective_month=start,values={'survey2':raw},created_by=self.staff)
            return preview(self.operator.profile,start,end,v,employee)
        self.assertEqual(candidate('71').amounts['survey'],-D(710))
        for raw in ('72',''):
            c=candidate(raw);self.assertIsNone(c.amounts['survey']);self.assertTrue(any('تعرفه نظرسنجی جلسه' in x for x in c.blockers))
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON=''):
            c=candidate('71');self.assertIsNone(c.amounts['survey']);self.assertTrue(any('تعرفه نظرسنجی جلسه' in x for x in c.blockers))
        with override_settings(PAYROLL_CLINICAL_RATE_POLICY_JSON='[{"effective_from":"2000-01-01","approved":true,"survey_toman":{"1":-113,"2":-71,"3":0,"4":71,"5":113}},{"effective_from":"2026-12-23","approved":true,"survey_toman":{"1":-113,"2":-72,"3":0,"4":71,"5":113}}]'):
            self.assertIsNone(candidate('71').amounts['survey']);self.assertEqual(candidate('72').amounts['survey'],-D(720))
        historic.refresh_from_db();self.assertEqual(historic.net_salary_toman,1234);self.assertEqual(PayrollSnapshot.objects.filter(profile=self.operator.profile).count(),1)
