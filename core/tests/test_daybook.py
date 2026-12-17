import json
from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from core.daybook import build_digest, capture_night, _start, UNIT
from core.models import (
    Attendance, Branch, DailyReport, EmployeeProfile, ExecutiveDigest,
    FinancialTransaction, LeadFollowUpLog, LeaveRequest, ReferralLead, ReferralProfile,
    ShiftAssignment, Task, VisitAppointment, WorkShift,
)


@override_settings(EXECUTIVE_USERNAMES={'qa-owner'})
class ExecutiveDaybookTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.branch = Branch.objects.create(name='Test branch')
        cls.owner = cls.person('qa-owner', 'admin')
        cls.day = date(2026, 12, 16)

    @classmethod
    def person(cls, username, role, **kwargs):
        u = User.objects.create_user(username=username, first_name='همکار')
        EmployeeProfile.objects.update_or_create(user=u, defaults={
            'role':role, 'is_active':True, 'branch':cls.branch, **kwargs})
        return u

    def test_owner_surface_and_safe_draft(self):
        self.client.force_login(self.owner)
        res = self.client.get('/live/')
        self.assertTemplateUsed(res, 'core/daybook.html')
        self.assertContains(res, 'daybook.js')
        self.assertIn('no-store', res.headers['Cache-Control'])
        self.assertContains(res, 'href="/live/" class="nav-main')
        self.assertTemplateUsed(self.client.get('/live/?classic=1'), 'core/branch_live.html')
        self.assertContains(self.client.get('/my-office/?focus=leads'), 'تعیین مسئول و پیگیری')
        self.assertFalse(Task.objects.filter(created_by=self.owner).exists())
        self.assertEqual(self.client.get('/live/?day=2099-01-01').status_code, 404)
        self.assertEqual(self.client.get('/live/?edition=night').status_code, 404)
        self.assertEqual(self.client.get('/live/?day=invalid').status_code, 404)

    def test_scope_and_impersonation(self):
        self.assertEqual(self.client.get('/live/?format=json').status_code, 302)
        for role in ('admin','manager','internal_manager','employee'):
            self.client.force_login(self.person('ordinary-'+role, role))
            self.assertIn(self.client.get('/live/?format=json').status_code, (302,403))
            self.assertIn(self.client.post('/live/', {'consent':'aggregate'}).status_code, (302,403))
        self.client.force_login(self.owner)
        session = self.client.session
        session['impersonator_user_id'] = self.owner.pk
        session.save()
        self.assertEqual(self.client.get('/live/?format=json').status_code, 403)

    def test_dates_money_pending_and_no_patient_fields(self):
        now = _start(self.day)
        for state,kind,value,h in [('approved','inc',12,0),('approved','exp',3,4),
                                   ('pending','inc',2,5),('needs_correction','inc',11,6),
                                   ('cancelled','inc',17,12),('approved','inc',50,24)]:
            FinancialTransaction.objects.create(branch=self.branch, entry_type=kind, review_status=state,
                person_name='private-patient', amount=value*UNIT, occurred_at=now+timedelta(hours=h),
                payment_method='Pos S',sale_reason='device_package')
        for delta,status in [(0,'completed'), (1,'booked'), (1,'cancelled')]:
            a=VisitAppointment.objects.create(branch=self.branch, full_name='private-patient',phone='12345678901',
                appointment_date=self.day+timedelta(days=delta),appointment_time=time(10 if status!='cancelled' else 11),
                source='receptionist',status=status)
            VisitAppointment.objects.filter(pk=a.pk).update(created_at=now-timedelta(hours=1) if not delta else now)
        d=build_digest(self.day)
        b=next(b for b in d['branches'] if b['id']==self.branch.id)
        self.assertEqual([b['income'][-1],b['expense'],b['pending'],b['counts'][-1]], [12,3,2,1])
        self.assertEqual(b['payments']['POS-S']['amount'],12)
        self.assertEqual([b['due'][-1],b['arrived'][-1],b['tomorrow'],b['created']], [1,1,1,2])
        self.assertEqual(d['bookingTrend'][-2:],[1,2])
        self.assertNotIn('private-patient',json.dumps(d))
        self.assertNotIn('12345678901',json.dumps(d))

    def test_replay_uses_tehran_occurrence_time_and_excludes_future_and_pending(self):
        start = _start(self.day)
        for minutes, amount, status in (
            (-1, 15, 'approved'), (0, 3, 'approved'), (49, 2, 'approved'),
            (60, 9, 'pending'), (180, 7, 'approved'), (181, 6, 'approved'),
        ):
            FinancialTransaction.objects.create(branch=self.branch, review_status=status,
                occurred_at=start + timedelta(minutes=minutes), amount=amount * UNIT)
        d = build_digest(self.day, start + timedelta(hours=3))
        b = next(b for b in d['branches'] if b['id'] == self.branch.id)
        self.assertEqual((d['lastHour'], d['through']), (3, '03:00'))
        self.assertEqual(b['hourly'], [5, 0, 0, 7]+[0]*20)
        self.assertEqual(b['receipts'], [2, 0, 0, 1]+[0]*20)
        self.assertEqual(sum(b['hourly']), b['income'][-1])
        self.assertEqual(sum(b['receipts']), b['counts'][-1])
        self.assertEqual(sum(v['amount'] for v in b['payments'].values()), 12)

    def test_doctors_by_id_not_name_and_no_branch_default_penalty(self):
        now=_start(self.day)+timedelta(hours=21)
        people=[self.person('doctor'+str(i),'doctor',start_date=self.day) for i in range(5)]
        self.person('future','doctor',start_date=self.day+timedelta(days=2))
        shift=WorkShift.objects.create(name='work',branch=self.branch,start_time=time(9),end_time=time(17))
        for u in people[:4]:
            ShiftAssignment.objects.create(user=u,shift=shift,date=self.day)
        EmployeeProfile.objects.filter(user=people[3]).update(start_date=None)
        LeaveRequest.objects.create(user=people[2],status='approved',start_date=self.day,end_date=self.day)
        r=DailyReport.objects.create(user=people[0],audio='voice.ogg')
        DailyReport.objects.filter(pk=r.pk).update(created_at=now)
        Attendance.objects.create(user=people[1],date=self.day,check_in=now)
        def states(moment):
            return [p['doctor'] for p in build_digest(self.day,moment)['people'] if 'doctor' in p]
        self.assertEqual(states(now),['sent','open','exempt','unknown','unknown'])
        self.assertEqual(states(now+timedelta(days=1)),['sent','missing','exempt','unknown','unknown'])
        shift.report_required=False
        shift.save()
        self.assertNotIn('missing',states(now+timedelta(days=1)))

    def test_attempts_not_calls_and_report_text_private(self):
        u=self.person('phone-team','call_center')
        ref=ReferralProfile.objects.create(user=self.person('ref-only','referrer'),referral_code='demo')
        lead=ReferralLead.objects.create(referrer=ref, full_name='private-patient', phone='09000000001')
        LeadFollowUpLog.objects.create(lead=lead,actor=u,action='attempt')
        LeadFollowUpLog.objects.create(lead=lead,actor=u,action='scheduled')
        DailyReport.objects.create(user=u,text='۱۰۰ تماس داشتم، ۲ نوبت رزرو کردم private-patient')
        d=build_digest(timezone.localdate())
        f=next(f for f in d['flowers'] if f['attempts'])
        self.assertEqual([f['calls'],f['claimed'],f['attempts'],f['bookings']],[100,2,1,0])
        self.assertNotIn('private-patient',json.dumps(d))
        self.assertGreaterEqual(d['referrers'],1)

    def test_night_is_frozen_and_retries_idempotent(self):
        now=_start(self.day)+timedelta(hours=20,minutes=30)
        with patch('core.daybook.timezone.localtime',return_value=now-timedelta(minutes=1)):
            capture_night()
        self.assertFalse(ExecutiveDigest.objects.exists())
        with patch('core.daybook.timezone.localtime',return_value=now):
            capture_night()
            FinancialTransaction.objects.create(branch=self.branch,amount=10*UNIT,occurred_at=now)
            capture_night()
        self.assertEqual(ExecutiveDigest.objects.count(),1)
        self.client.force_login(self.owner)
        with patch('core.daybook_views.timezone.localdate',return_value=self.day):
            night=self.client.get('/live/?format=json&edition=night').json()['digest']
            self.assertEqual(sum(b['income'][-1] for b in night['branches']),0)
            self.assertEqual(sum(b['income'][-1] for b in self.client.get('/live/?format=json').json()['digest']['branches']),10)

    @patch.dict('os.environ',OPENAI_API_KEY='test-placeholder')
    @patch('openai.OpenAI')
    def test_optional_analysis_needs_consent_and_no_raw_prompt(self, client):
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post('/live/',{}).status_code,403)
        client.assert_not_called()
        client.return_value.responses.create.return_value.output_text='تحلیل'
        res=self.client.post('/live/',{'consent':'aggregate','question':'secret-question'})
        self.assertEqual(res.json()['text'],'تحلیل')
        kwargs=client.return_value.responses.create.call_args.kwargs
        self.assertFalse(kwargs['store'])
        for word in ('secret-question',self.owner.username,self.branch.name):
            self.assertNotIn(word, kwargs['input'])
