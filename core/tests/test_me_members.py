import uuid
from datetime import timedelta
from django.test import TestCase,Client
from django.contrib.auth.models import User
from django.utils import timezone
from core.models import CustomerPortalMember
from core.me_diet_models import MeMealReport
from core.me_members_models import MeMemberAction,MeMemberCare
class MemberTests(TestCase):
 def setUp(self):
  self.u=User.objects.create_superuser('member-owner','x@example.com','test');self.client.force_login(self.u)
  self.m=CustomerPortalMember.objects.create(phone='09123456789',full_name='عضو آزمایش',referral_code='one')
  self.other=CustomerPortalMember.objects.create(phone='09123456780',full_name='عضو دوم',referral_code='two')
  self.url=f'/greenlife-me/members/{self.m.pk}/'
 def data(self,kind='note',**kw):
  d=dict(kind=kind,body='متن نمونه',token=str(uuid.uuid4()),revision=0,reviewed_through=timezone.now().isoformat());d.update(kw);return d
 def test_dashboard_all_members_and_detail(self):
  r=self.client.get('/greenlife-me/members/');self.assertEqual(r.status_code,200);self.assertEqual(r.context['counts']['total'],2);self.assertContains(r,'عضو دوم')
  self.assertContains(self.client.get(self.url),'ثبت پاسخ به عضو');self.assertFalse(MeMemberCare.objects.exists())
 def test_permissions(self):
  u=User.objects.create_user('ordinary');self.client.force_login(u);self.assertEqual(self.client.get(self.url).status_code,403)
  u.profile.role='internal_manager';u.profile.save();r=self.client.get(self.url);self.assertEqual(r.status_code,200);self.assertNotContains(r,self.m.phone)
  self.assertNotContains(self.client.get('/greenlife-me/members/?q='+self.m.phone),'عضو آزمایش')
  u.profile.is_active=False;u.profile.save();self.assertEqual(self.client.get(self.url).status_code,403)
 def test_points_idempotency_and_conflict(self):
  d=self.data('points',points=7);self.assertEqual(self.client.post(self.url,d).status_code,200);self.assertEqual(self.client.post(self.url,d).status_code,200);self.assertEqual(MeMemberAction.objects.count(),1)
  self.assertEqual(self.client.post(self.url,self.data()).status_code,400)
  self.assertEqual(self.client.post(self.url,self.data('points',points=101,revision=1)).status_code,400)
 def test_inbox_isolation(self):
  self.client.post(self.url,self.data('note',body='سرّ داخلی'))
  self.client.post(self.url,self.data('reply',revision=1,body='پاسخ عمومی'))
  c=Client();s=c.session;s['gl_customer_member_id']=self.m.pk;s['gl_customer_auth_at']=timezone.now().timestamp();s.save();r=c.get('/customer/me/messages/');self.assertContains(r,'پاسخ عمومی');self.assertNotContains(r,'سرّ داخلی')
  s=c.session;s['gl_customer_member_id']=self.other.pk;s.save();self.assertNotContains(c.get('/customer/me/messages/'),'پاسخ عمومی')
 def test_review_then_new_report(self):
  meal=MeMealReport.objects.create(member=self.m,day=timezone.localdate(),meal_key='lunch',label='ناهار',status='reported',note='کمک')
  self.assertEqual(self.client.get('/greenlife-me/members/').context['counts']['notes'],1)
  self.assertEqual(self.client.post(self.url,self.data('review')).status_code,200)
  self.assertEqual(self.client.get('/greenlife-me/members/').context['counts']['notes'],0)
  meal.note='دوباره';meal.save();self.assertEqual(self.client.get('/greenlife-me/members/').context['counts']['notes'],1)
 def test_followup_validation(self):
  self.assertEqual(self.client.post(self.url,self.data('followup',followup_at=(timezone.now()-timedelta(days=1)).isoformat())).status_code,400)
  self.assertFalse(MeMemberAction.objects.exists())
 def test_jalali_followup_roundtrip(self):
  from core.jalali import format_jalali
  due=timezone.localtime(timezone.now()+timedelta(days=2)).replace(second=0,microsecond=0)
  raw=format_jalali(due,with_time=True,persian_digits=False)
  r=self.client.post(self.url,self.data('followup',followup_calendar='jalali',followup_at=raw))
  self.assertEqual(r.status_code,200);self.assertEqual(MeMemberCare.objects.get(member=self.m).followup_at,due)
  self.assertContains(r,raw);self.assertNotContains(r,'datetime-local')
  r=self.client.post(self.url,self.data('followup',revision=1,followup_calendar='jalali',followup_at='1405/13/01 12:30'))
  self.assertEqual(r.status_code,400)
 def test_counts_and_real_attendance(self):
  from datetime import time
  from core.models import Branch,VisitAppointment
  b=Branch.objects.create(name='آزمون')
  a=VisitAppointment.objects.create(branch=b,full_name='آزمون',phone='+989123456789',appointment_date=timezone.localdate(),appointment_time=time(10),status='booked')
  for key in ('a','b'):
   MeMealReport.objects.create(member=self.m,day=timezone.localdate(),meal_key=key,label=key,status='reported')
  r=self.client.get('/greenlife-me/members/');self.assertEqual(r.context['counts']['total'],2);self.assertEqual(r.context['counts']['visited'],0)
  a.status='arrived';a.save();r=self.client.get('/greenlife-me/members/');self.assertEqual(r.context['counts']['visited'],1);self.assertEqual(r.context['counts']['unvisited'],1)
 def test_payments_units_status_and_no_double_count(self):
  from decimal import Decimal
  from datetime import time
  from core.models import Branch,VisitAppointment,FinancialTransaction,PatientProfile
  b=Branch.objects.create(name='پرداخت آزمون')
  a=VisitAppointment.objects.create(branch=b,full_name='آزمون',phone=self.m.phone,appointment_date=timezone.localdate(),appointment_time=time(10))
  def receipt(amount,**kw):
   return FinancialTransaction.objects.create(amount=amount,occurred_at=timezone.now(),source='manual',patient_ref=self.m.phone,**kw)
  receipt(100000000,appointment=a)
  receipt(100000000) # equal-sized separate receipts must both count
  receipt(100000000,review_status='pending')
  receipt(100000000,review_status='cancelled')
  receipt(100000000,entry_type='exp')
  PatientProfile.objects.create(full_name='آزمون',phone=self.m.phone,crm_id='MEMBER-CRM')
  from core.crm_income_archive import CRM_INCOME_CUTOVER
  FinancialTransaction.objects.create(source='crm',amount=100000000,occurred_at=CRM_INCOME_CUTOVER-timedelta(seconds=1),patient_ref='MEMBER-CRM')
  r=self.client.get('/greenlife-me/members/');row=next(x for x in r.context['rows'] if x.pk==self.m.pk)
  self.assertEqual(row.paid_total,Decimal('300000000'));self.assertContains(r,'>30</strong>');self.assertContains(r,'میلیون تومان')
  self.assertEqual(next(x for x in r.context['rows'] if x.pk==self.other.pk).paid_total,0)
  self.assertContains(self.client.get(self.url),'>30</strong>')
 def test_payment_privacy_and_authoritative_appointment(self):
  from datetime import time
  from core.models import Branch,VisitAppointment,FinancialTransaction
  b=Branch.objects.create(name='آزمون مالی')
  a=VisitAppointment.objects.create(branch=b,full_name='آزمون',phone=self.other.phone,appointment_date=timezone.localdate(),appointment_time=time(10))
  FinancialTransaction.objects.create(source='manual',amount=300000000,occurred_at=timezone.now(),patient_ref=self.m.phone,appointment=a)
  r=self.client.get('/greenlife-me/members/');paid={x.pk:x.paid_total for x in r.context['rows']}
  self.assertEqual(paid[self.m.pk],0);self.assertEqual(paid[self.other.pk],300000000)
  u=User.objects.create_user('limited-finance');u.profile.role='internal_manager';u.profile.save();self.client.force_login(u)
  r=self.client.get('/greenlife-me/members/');self.assertFalse(any(hasattr(x,'paid_total') for x in r.context['rows']));self.assertNotContains(r,'>30</strong>');self.assertNotContains(self.client.get(self.url),'کل پرداختی تأییدشده')
 def test_member_history_after_cutover_preserves_only_unmatched_crm_and_no_inferred_duplicates(self):
  from decimal import Decimal
  from core.crm_income_archive import CRM_INCOME_CUTOVER
  from core.models import Branch,FinancialTransaction,PatientProfile
  b=Branch.objects.create(name='Synthetic member entitlement')
  other_b=Branch.objects.create(name='Synthetic other branch')
  PatientProfile.objects.create(full_name='Synthetic member',phone=self.m.phone,crm_id='SYNTH-CRM-HISTORY')
  def receipt(source,amount,tracking='',**kw):
   v=dict(source=source,amount=amount,branch=b,tracking_number=tracking,patient_ref=self.m.phone,occurred_at=CRM_INCOME_CUTOVER)
   v.update(kw);return FinancialTransaction.objects.create(**v)
  receipt('crm',100000000,'unique-crm-only',patient_ref='SYNTH-CRM-HISTORY')
  receipt('crm',200000000,'exact-cross-source',patient_ref='SYNTH-CRM-HISTORY')
  receipt('manual',200000000,'exact-cross-source')
  receipt('manual',100000000,'another-distinct')
  receipt('crm',300000000,'same-track-different-branch',branch=other_b)
  receipt('manual',300000000,'same-track-different-branch')
  receipt('crm',400000000,'pending-crm',review_status='pending')
  previous=receipt('crm',50000000,'previous-month',occurred_at=CRM_INCOME_CUTOVER-timedelta(seconds=1))
  page=self.client.get('/greenlife-me/members/')
  row=next(x for x in page.context['rows'] if x.pk==self.m.pk)
  self.assertEqual(row.paid_total,Decimal('650000000'))
  self.assertEqual(row.payment_history_gross,Decimal('1050000000'))
  self.assertEqual(row.crm_archive_unmatched,Decimal('400000000'))
  self.assertEqual(row.crm_archive_total,Decimal('600000000'))
  self.assertContains(page,'سابقه CRM؛ خارج از جمع تأییدشده، نیازمند تطبیق')
  self.assertContains(page,'مجموع اسناد تاریخی:')
  self.assertContains(self.client.get(self.url),'سابقه CRM؛ خارج از جمع تأییدشده، نیازمند تطبیق')
  # Current finance totals are still manual only after the cutover.
  from core.crm_income_archive import reportable_income_rows
  self.assertEqual(set(reportable_income_rows(FinancialTransaction.objects.all()).values_list('source',flat=True)),{'manual','crm'})
  self.assertEqual(reportable_income_rows(FinancialTransaction.objects.filter(occurred_at__gte=CRM_INCOME_CUTOVER)).filter(source='crm').count(),0)
  self.assertEqual(FinancialTransaction.objects.count(),8)
 def test_visit_modes_and_name(self):
  from datetime import time
  from core.models import Branch,VisitAppointment,PatientProfile
  b=Branch.objects.create(name='mode');self.m.full_name='';self.m.save();PatientProfile.objects.create(full_name='نام پرونده',phone=self.m.phone)
  a=VisitAppointment.objects.create(branch=b,full_name='name',phone=self.m.phone,appointment_date=timezone.localdate(),appointment_time=time(10),visit_mode='online',status='booked')
  r=self.client.get('/greenlife-me/members/');m=next(x for x in r.context['rows'] if x.pk==self.m.pk);self.assertIsNone(m.last_mode);self.assertEqual(m.display_name,'نام پرونده')
  a.status='completed';a.save();r=self.client.get('/greenlife-me/members/');m=next(x for x in r.context['rows'] if x.pk==self.m.pk);self.assertEqual(m.last_mode,'online')
  VisitAppointment.objects.create(branch=b,full_name='name',phone=self.m.phone,appointment_date=timezone.localdate(),appointment_time=time(11),visit_mode='in_person',status='arrived')
  r=self.client.get('/greenlife-me/members/');m=next(x for x in r.context['rows'] if x.pk==self.m.pk);self.assertEqual(m.last_mode,'in_person');self.assertTrue(m.has_online and m.has_in_person)
 def test_clinic_cohorts_and_fourteen_day_read_only_queue(self):
  from datetime import datetime,time
  from core.models import Branch,VisitAppointment,PatientProfile,PatientDietProgram,ConsultationPlan,StaffNotification
  b=Branch.objects.create(name='شعبه نمونه');other_branch=Branch.objects.create(name='شعبه دیگر')
  consultant=User.objects.create_user('visit-followup-consultant',first_name='مشاور',last_name='آزمون')
  consultant.profile.role='consultant';consultant.profile.branch=b;consultant.profile.save()
  today=timezone.localdate()
  def member(suffix):
   return CustomerPortalMember.objects.create(phone='093999990'+suffix,full_name='عضو '+suffix,referral_code='clinic-'+suffix)
  def visit(m,ago,status='completed',owner=consultant,program='active',ambiguous=False,owner_branch=b,hour=10):
   day=today-timedelta(days=ago)
   if not PatientProfile.objects.filter(phone=m.phone).exists():
    patient=PatientProfile.objects.create(full_name='پرونده '+m.full_name,phone=m.phone,home_branch=b)
   else:
    patient=PatientProfile.objects.get(phone=m.phone)
   if ambiguous:
    PatientProfile.objects.create(full_name='نسخه تکراری',phone='+98'+m.phone[1:],home_branch=b)
   appt=VisitAppointment.objects.create(branch=b,full_name=m.full_name,phone='98'+m.phone[1:],appointment_date=day,
      appointment_time=time(hour),status=status,doctor_completed_at=timezone.make_aware(datetime.combine(day,time(hour))))
   if owner:
    if owner.profile.branch_id!=owner_branch.pk:
     owner.profile.branch=owner_branch;owner.profile.save()
    ConsultationPlan.objects.create(appointment=appt,consultant=owner)
   if program:
    PatientDietProgram.objects.create(patient=patient,appointment=appt,diet_name='نمونه',status=program)
   return appt
  due=member('01');late=member('02');closed=member('03');away=member('04');ambiguous=member('05')
  not_visited=member('06');ownerless=member('07');reset=member('08');wrong_branch=member('09');no_sale=member('10')
  outsider=User.objects.create_user('wrong-branch-consultant');outsider.profile.role='consultant';outsider.profile.branch=other_branch;outsider.profile.save()
  visit(due,14);visit(late,16);visit(closed,17,program='completed');visit(away,18,status='no_show')
  visit(ambiguous,19,ambiguous=True);visit(ownerless,20,owner=None);visit(reset,21);visit(reset,1,program=None)
  visit(wrong_branch,22,owner=outsider,owner_branch=other_branch)
  no_sale_visit=visit(no_sale,23);ConsultationPlan.objects.filter(appointment=no_sale_visit).update(status='no_sale')
  url='/greenlife-me/members/'
  r=self.client.get(url)
  self.assertEqual(r.status_code,200)
  self.assertEqual(r.context['counts']['clinic_due'],1)
  self.assertEqual(r.context['counts']['clinic_late'],1)
  self.assertEqual({x.pk for x in self.client.get(url,{'group':'clinic_due'}).context['rows']},{due.pk})
  self.assertEqual({x.pk for x in self.client.get(url,{'group':'clinic_late'}).context['rows']},{late.pk})
  clinic={x.pk for x in self.client.get(url,{'group':'clinic'}).context['rows']}
  self.assertEqual(clinic,{due.pk,late.pk,closed.pk,ownerless.pk,reset.pk,wrong_branch.pk,no_sale.pk})
  app_only={x.pk for x in self.client.get(url,{'group':'app_only'}).context['rows']}
  self.assertEqual(app_only,{self.m.pk,self.other.pk,not_visited.pk})
  rows={x.pk:x for x in r.context['rows']}
  self.assertEqual(rows[due.pk].clinic_followup_due,today)
  self.assertEqual(rows[due.pk].clinic_followup_owner,'مشاور آزمون')
  self.assertEqual(rows[reset.pk].clinic_followup_due,today+timedelta(days=13))
  self.assertIsNone(rows[wrong_branch.pk].clinic_followup_due)
  self.assertIsNone(rows[ownerless.pk].clinic_followup_due)
  self.assertIsNone(rows[no_sale.pk].clinic_followup_due)
  # GET-only indicators must not create a follow-up, purchase, or notification.
  self.assertFalse(MeMemberCare.objects.exists())
  self.assertFalse(StaffNotification.objects.filter(user=consultant).exists())
  self.client.force_login(consultant)
  self.assertEqual(self.client.get(url,{'group':'clinic_due'}).status_code,403)
