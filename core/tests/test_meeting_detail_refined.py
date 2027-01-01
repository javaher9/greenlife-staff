from datetime import timedelta
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from core.jalali import format_jalali
from core.models import AuditLog, EmployeeProfile, MeetingMinute, MeetingActionItem, MeetingActionUpdate, StaffNotification


class MeetingDetailRefinedTests(TestCase):
    def setUp(self):
        def user(name, role):
            u=User.objects.create_user(username=name,first_name='نام',last_name=name)
            EmployeeProfile.objects.update_or_create(user=u,defaults={'role':role,'is_active':True})
            return u
        self.manager=user('admin','admin')
        self.employee=user('employee','employee')
        self.other=user('other','employee')
        self.referrer=user('ref','referrer')
        self.old=MeetingMinute.objects.create(title='جلسه نمونه پیشین',meeting_date=timezone.localdate()-timedelta(days=3))
        self.next=MeetingMinute.objects.create(title='جلسه نمونه بعدی',meeting_date=timezone.localdate()+timedelta(days=3))
        self.item=MeetingActionItem.objects.create(meeting=self.old,title='کار آزمایشی',assigned_to=self.employee,status='doing',due_date=timezone.localdate()-timedelta(days=1))
        self.url=reverse('meeting_minute_detail',args=[self.old.pk])
        self.client.force_login(self.manager)

    def post(self, command, **extra):
        return self.client.post(self.url,{'action':command,'item_id':self.item.pk,**extra})

    def test_detail_actual_status_and_overdue_and_escaped_report(self):
        MeetingActionUpdate.objects.create(action=self.item,user=self.employee,previous_status='todo',new_status='doing',note='<script>bad</script>')
        r=self.client.get(self.url)
        self.assertEqual(r.status_code,200)
        self.assertContains(r,'در حال انجام')
        self.assertContains(r,'عقب‌افتاده')
        self.assertContains(r,'&lt;script&gt;bad&lt;/script&gt;')
        self.assertEqual(r.context['open_count'],1)
        self.assertFalse(r.context['can_close'])

    def test_close_rejected_until_done_and_complete_preserves_history(self):
        self.post('toggle_close')
        self.old.refresh_from_db()
        self.assertEqual(self.old.status,'open')
        r=self.post('complete_item',note='انجام شد',return_to='office')
        self.assertEqual(r.url,reverse('executive_workspace')+'?tab=meetings')
        self.item.refresh_from_db()
        self.assertEqual(self.item.status,'done')
        self.assertEqual(self.item.approved_by,self.manager)
        self.assertEqual(self.item.task.status,'done')
        self.assertTrue(MeetingActionUpdate.objects.filter(action=self.item,new_status='done').exists())
        self.post('toggle_close')
        self.old.refresh_from_db()
        self.assertEqual(self.old.status,'closed')

    def test_pause_requires_reason_and_keeps_open(self):
        self.post('block_item',note=' ')
        self.item.refresh_from_db()
        self.assertEqual(self.item.status,'doing')
        self.post('block_item',note='انتظار تأیید')
        self.item.refresh_from_db()
        self.assertEqual(self.item.status,'blocked')
        self.assertEqual(self.item.task.status,'doing')
        r=self.client.get(self.url)
        self.assertContains(r,'انتظار تأیید')
        self.assertContains(r,'متوقف')
        self.assertContains(r,'عقب‌افتاده')
        self.assertFalse(r.context['can_close'])

    def test_due_date_jalali_and_staff_selection(self):
        self.post('change_due_date',due_date='1405/11/01')
        self.item.refresh_from_db()
        self.assertEqual(format_jalali(self.item.due_date,persian_digits=False),'1405/11/01')
        self.post('change_assignee',assigned_to=self.referrer.pk)
        self.item.refresh_from_db()
        self.assertEqual(self.item.assigned_to,self.employee)
        self.post('change_assignee',assigned_to=self.other.pk)
        self.item.refresh_from_db()
        self.assertEqual(self.item.assigned_to,self.other)
        self.assertEqual(self.item.task.assigned_to,self.other)
        self.assertTrue(AuditLog.objects.filter(action='meeting_action_assignee',metadata__before=self.employee.pk,metadata__after=self.other.pk).exists())

    def test_report_request_is_once_per_day_no_fake_report(self):
        self.post('request_report')
        self.post('request_report')
        self.assertEqual(StaffNotification.objects.filter(user=self.employee,title='درخواست گزارش مصوبه').count(),1)
        self.assertFalse(self.item.updates.exists())
        self.item.refresh_from_db()
        self.assertEqual(self.item.status,'doing')

    def test_wrong_item_and_employee_cannot_mutate(self):
        foreign=MeetingActionItem.objects.create(meeting=self.next,title='خارج',assigned_to=self.other)
        self.post('complete_item',item_id=foreign.pk)
        foreign.refresh_from_db()
        self.assertEqual(foreign.status,'todo')
        self.client.force_login(self.employee)
        self.post('complete_item')
        self.item.refresh_from_db()
        self.assertEqual(self.item.status,'doing')

    def test_carry_forward_preserves_owner_history_and_idempotency(self):
        self.post('carry_forward',target_id=self.next.pk,item_ids=[self.item.pk])
        self.post('carry_forward',target_id=self.next.pk,item_ids=[self.item.pk])
        self.item.refresh_from_db()
        self.assertEqual(self.item.meeting_id,self.old.pk)
        self.assertEqual(MeetingActionItem.objects.count(),1)
        self.assertEqual(AuditLog.objects.filter(action='meeting_followup_link').count(),1)
        r=self.client.get(reverse('meeting_minute_detail',args=[self.next.pk]))
        self.assertContains(r,'پیگیری از جلسات گذشته')
        self.assertContains(r,self.item.title)
        self.assertFalse(r.context['can_close'])

    def test_archive_defaults_to_open_and_searchable_closed(self):
        self.next.status='closed'
        self.next.save()
        r=self.client.get(reverse('meeting_minute_list'))
        self.assertContains(r,self.old.title)
        self.assertNotContains(r,self.next.title)
        r=self.client.get(reverse('meeting_minute_list'),{'status':'closed','q':'بعدی'})
        self.assertContains(r,self.next.title)
