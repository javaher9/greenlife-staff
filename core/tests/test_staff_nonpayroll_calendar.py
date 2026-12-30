"""Actual non-payroll Staff routes; synthetic rows only, canonical dates unchanged."""
from datetime import date, datetime, time, timezone as utc
from decimal import Decimal
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import Branch,Country,EmployeeProfile,PatientProfile,VisitAppointment,FinancialTransaction,Attendance,LeaveRequest
from core.customer_portal_models import CustomerPortalMember,CustomerServiceRequest
from core.staff_dates import format_staff_date
from payments.models import PaymentRequest

DAY=date(2026,12,22)
STAMP=datetime(2026,12,21,20,45,tzinfo=utc.utc)

@override_settings(EXECUTIVE_USERNAMES={'calendar-executive-synthetic'})
class StaffNonPayrollCalendarTests(TestCase):
    def setUp(self):
        self.ir=Country.objects.get(code='IR');self.tr=Country.objects.get(code='TR')
        self.iran=Branch.objects.create(name='Synthetic Iran calendar',country=self.ir)
        self.turkey=Branch.objects.create(name='Synthetic Turkey calendar',country=self.tr)
        self.admin=self.user('calendar-executive-synthetic','admin',self.iran)
    def user(self,name,role,branch):
        u=User.objects.create_user(name,password='unused-synthetic')
        EmployeeProfile.objects.update_or_create(user=u,defaults={'role':role,'branch':branch,'country':branch.country,'is_active':True})
        return u
    def patient_record(self,branch,phone):
        user=self.user('calendar-consultant-'+branch.country.code,'consultant',branch)
        patient=PatientProfile.objects.create(full_name='Synthetic date patient '+branch.country.code,phone=phone,home_branch=branch)
        appt=VisitAppointment.objects.create(branch=branch,full_name=patient.full_name,phone=phone,appointment_date=DAY,appointment_time=time(10),status='arrived',source='receptionist',created_by=user,notes='Synthetic clinical visit')
        row=FinancialTransaction.objects.create(source='manual',branch=branch,appointment=appt,occurred_at=STAMP,amount=Decimal('12000'),entry_type='inc',review_status='approved',recorded_by=user)
        return user,patient,appt,row
    def test_patient360_country_calendar_actual_money_and_visit(self):
        for branch,phone in [(self.iran,'09129990011'),(self.turkey,'09129990012')]:
            with self.subTest(country=branch.country.code):
                user,p,a,r=self.patient_record(branch,phone)
                self.client.force_login(user);response=self.client.get(reverse('patient_360',args=[p.pk]))
                self.assertEqual(response.status_code,200)
                code=branch.country.code
                self.assertContains(response,'class="p360-visit-date">'+format_staff_date(DAY,code))
                self.assertContains(response,format_staff_date(STAMP,code,with_time=True))
                a.refresh_from_db();r.refresh_from_db();self.assertEqual(a.appointment_date,DAY);self.assertEqual(r.occurred_at,STAMP)
                self.assertEqual(r.amount,Decimal('12000'))
    def test_attendance_and_leave_display_both_country_scopes(self):
        for branch in (self.iran,self.turkey):
            with self.subTest(country=branch.country.code):
                user=self.user('calendar-employee-'+branch.country.code,'employee',branch)
                a=Attendance.objects.create(user=user,branch=branch,date=DAY,status='present')
                leave=LeaveRequest.objects.create(user=user,request_type='mission',start_date=DAY,end_date=DAY,status='pending')
                self.client.force_login(user);r=self.client.get(reverse('attendance'))
                self.assertEqual(r.status_code,200);self.assertContains(r,format_staff_date(DAY,branch.country.code))
                r=self.client.get(reverse('leave_list'));self.assertEqual(r.status_code,200);self.assertContains(r,format_staff_date(DAY,branch.country.code))
                a.refresh_from_db();leave.refresh_from_db();self.assertEqual(a.date,DAY);self.assertEqual(leave.start_date,DAY)
    def test_expenses_mixed_row_country_and_iso_filter_preserved(self):
        rows=[]
        for branch in (self.iran,self.turkey):
            row=PaymentRequest.objects.create(kind='payment',amount_toman=222,description='Synthetic date '+branch.country.code,requester=self.admin,branch=branch)
            PaymentRequest.objects.filter(pk=row.pk).update(created_at=STAMP);rows.append(row)
        self.client.force_login(self.admin)
        r=self.client.get(reverse('payments_expenses'),{'from':'2026-12-21','to':'2026-12-22'})
        self.assertEqual(r.status_code,200)
        self.assertContains(r,format_staff_date(STAMP,'IR'));self.assertContains(r,format_staff_date(STAMP,'TR'))
        self.assertContains(r,'value="2026-12-21"');self.assertContains(r,'value="2026-12-22"')
        for row in rows:
            row.refresh_from_db();self.assertEqual(row.created_at,STAMP);self.assertEqual(row.amount_toman,222);self.assertEqual(row.state,'pending')
    def test_staff_customer_requests_mixed_country_and_blank_date(self):
        for branch,phone in [(self.iran,'09129990021'),(self.turkey,'09129990022')]:
            member=CustomerPortalMember.objects.create(phone=phone,full_name='Synthetic portal',referral_code='SYNTH'+branch.country.code)
            req=CustomerServiceRequest.objects.create(member=member,kind='visit',branch=branch,preferred_date=DAY)
            CustomerServiceRequest.objects.filter(pk=req.pk).update(created_at=STAMP)
        member=CustomerPortalMember.objects.create(phone='09129990023',full_name='Synthetic portal blank',referral_code='SYNTHBLANK')
        CustomerServiceRequest.objects.create(member=member,kind='visit',branch=self.iran)
        self.client.force_login(self.admin);r=self.client.get(reverse('staff_customer_requests'))
        self.assertEqual(r.status_code,200)
        for code in ('IR','TR'):
            self.assertContains(r,format_staff_date(DAY,code));self.assertContains(r,format_staff_date(STAMP,code,with_time=True))
        self.assertContains(r,'بدون ترجیح')
        self.assertEqual(CustomerServiceRequest.objects.filter(preferred_date=DAY).count(),2)
