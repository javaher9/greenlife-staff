from datetime import timedelta
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from core.jalali import format_jalali
from core.models import Branch, EmployeeProfile, MeetingMinute, MeetingActionItem, StaffNotification, Task


class LightMeetingUXTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='آزمایش')
        self.manager=self.user('manager-light','internal_manager','light')
        self.other=self.user('manager-legacy','internal_manager','default')
        self.staff=self.user('worker','employee','default')
        self.second=self.user('worker2','employee','default')
        self.today=timezone.localdate()
        self.meeting=MeetingMinute.objects.create(title='جلسه نمونه پیگیری',meeting_date=self.today,created_by=self.manager,location='آزمایشگاه')
        self.pending=MeetingActionItem.objects.create(meeting=self.meeting,title='تأیید فاکتور نمونه',assigned_to=self.staff,status='awaiting_approval',due_date=self.today)
        self.overdue=MeetingActionItem.objects.create(meeting=self.meeting,title='ارسال مدرک نمونه',assigned_to=self.second,status='doing',due_date=self.today-timedelta(days=1))
        self.done=MeetingActionItem.objects.create(meeting=self.meeting,title='کار نهایی',assigned_to=self.staff,status='done')
        self.client.force_login(self.manager)

    def user(self,name,role,theme):
        u=User.objects.create_user(name,first_name='آزمایشی',last_name=name)
        EmployeeProfile.objects.update_or_create(user=u,defaults={'role':role,'preferred_theme':theme,'branch':self.branch,'is_active':True})
        return u

    def test_archive_search_attention_and_pages(self):
        response=self.client.get('/meeting-minutes/',{'q':'آزمایشگاه','status':'attention'})
        self.assertTemplateUsed(response,'core/meetings/light/list.html')
        self.assertContains(response,self.meeting.title)
        self.assertEqual(response.context['page_obj'].paginator.count,1)
        for i in range(25):
            MeetingMinute.objects.create(title=f'جلسه دیگر {i}',created_by=self.manager)
        first=self.client.get('/meeting-minutes/')
        second=self.client.get('/meeting-minutes/',{'page':2})
        self.assertEqual(len(first.context['page_obj']),20)
        self.assertEqual(len(second.context['page_obj']),6)

    def test_queue_filters_real_statuses_and_owner(self):
        response=self.client.get('/meeting-minutes/dashboard/')
        self.assertTemplateUsed(response,'core/meetings/light/dashboard.html')
        self.assertEqual(list(response.context['actions']),[self.pending,self.overdue])
        self.assertEqual(response.context['counts'],{'open':2,'awaiting':1,'overdue':1,'doing':1,'done':1})
        r=self.client.get('/meeting-minutes/dashboard/',{'status':'overdue','owner':self.second.pk,'q':'ارسال'})
        self.assertEqual(list(r.context['actions']),[self.overdue])
        self.assertIn('owner=',r.context['pagination_query'])
        r=self.client.get('/meeting-minutes/dashboard/',{'status':'open'})
        self.assertNotContains(r,self.done.title)

    def test_all_queue_records_reachable_and_invalid_params_safe(self):
        for i in range(102):
            MeetingActionItem.objects.create(meeting=self.meeting,title=f'مصوبه دیگر {i}',assigned_to=self.staff)
        r=self.client.get('/meeting-minutes/dashboard/',{'status':'all','page':5})
        self.assertEqual(r.context['page_obj'].paginator.count,105)
        self.assertEqual(len(r.context['actions']),5)
        r=self.client.get('/meeting-minutes/dashboard/',{'status':'bad','owner':'bad'})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.context['selected_status'],'attention')

    def test_creation_and_native_checkbox_preserve_existing_workflow(self):
        r=self.client.get('/meeting-minutes/new/')
        self.assertTemplateUsed(r,'core/meetings/light/form.html')
        self.assertContains(r,'type="checkbox"')
        payload={'title':'جلسه جدید نمونه','meeting_date':format_jalali(self.today),'attendees':[self.staff.pk],
                 'actions-TOTAL_FORMS':'1','actions-INITIAL_FORMS':'0','actions-MIN_NUM_FORMS':'0','actions-MAX_NUM_FORMS':'12',
                 'actions-0-title':'رسیدگی نمونه','actions-0-assigned_to':str(self.staff.pk),'actions-0-priority':'high',
                 'actions-0-due_date':format_jalali(self.today)}
        r=self.client.post('/meeting-minutes/new/',payload)
        self.assertEqual(r.status_code,302)
        m=MeetingMinute.objects.get(title=payload['title']);a=m.action_items.get()
        self.assertEqual(list(m.attendees.all()),[self.staff])
        self.assertEqual(a.task.assigned_to,self.staff)
        self.assertTrue(StaffNotification.objects.filter(user=self.staff,notification_type='meeting_action').exists())
        self.assertEqual(a.task.priority,'high')

    def test_light_detail_action_approval_and_legacy_permission(self):
        r=self.client.get(f'/meeting-minutes/{self.meeting.pk}/')
        self.assertTemplateUsed(r,'core/meetings/light/detail.html')
        self.assertContains(r,'عقب‌افتاده')
        r=self.client.get(f'/meeting-actions/{self.pending.pk}/')
        self.assertTemplateUsed(r,'core/meetings/light/action_update.html')
        r=self.client.post(f'/meeting-actions/{self.pending.pk}/',{'action':'progress','progress-status':'done','progress-note':'تأیید آزمایشی'})
        self.assertEqual(r.status_code,302)
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.status,'done')
        self.assertEqual(self.pending.approved_by,self.manager)
        self.assertEqual(self.pending.task.status,'done')
        self.client.force_login(self.other)
        r=self.client.get('/meeting-minutes/dashboard/')
        self.assertTemplateUsed(r,'core/meetings/dashboard.html')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/meeting-minutes/').status_code,302)
        self.assertEqual(self.client.get(f'/meeting-actions/{self.overdue.pk}/').status_code,302)
