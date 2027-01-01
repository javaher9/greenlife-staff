from datetime import timedelta
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from core.models import MeetingMinute, MeetingActionItem, MeetingActionStep, MeetingActionUpdate, EmployeeProfile

@override_settings(EXECUTIVE_USERNAMES={'office-meetings-owner'})
class OfficeMeetingDashboardTests(TestCase):
    def setUp(self):
        self.owner=User.objects.create_user('office-meetings-owner',first_name='مدیر',last_name='نمونه')
        EmployeeProfile.objects.filter(user=self.owner).update(role='admin',is_active=True)
        self.staff=User.objects.create_user('office-meetings-employee',first_name='همکار',last_name='نمونه')
        self.today=timezone.localdate()
        self.url=reverse('executive_workspace')
        self.client.force_login(self.owner)
        self.old=MeetingMinute.objects.create(title='جلسه قدیمی باز',meeting_date=self.today-timedelta(days=70))
        self.new=MeetingMinute.objects.create(title='جلسه امروز',meeting_date=self.today)
        self.closed=MeetingMinute.objects.create(title='جلسه آرشیو',status='closed',meeting_date=self.today-timedelta(days=80))
        self.closed_open=MeetingMinute.objects.create(title='جلسه بسته دارای مصوبه باز',status='closed')
        self.old.attendees.add(self.owner,self.staff)
        self.overdue=self.item(self.old,'مصوبه عقب افتاده',status='doing',due_date=self.today-timedelta(days=2))
        self.blocked=self.item(self.new,'مصوبه متوقف',status='blocked')
        self.done=self.item(self.closed,'مصوبه انجام شده',status='done')
        self.open_closed=self.item(self.closed_open,'مصوبه باز در جلسه بسته')
        self.today_item=self.item(self.new,'مصوبه موعد امروز',due_date=self.today)
        MeetingActionStep.objects.create(action=self.overdue,title='گام اول',is_done=True)
        MeetingActionStep.objects.create(action=self.overdue,title='گام دوم',is_done=False)
        MeetingActionUpdate.objects.create(action=self.overdue,user=self.owner,new_status='doing',note='یادداشت ساختگی')
    def item(self,meeting,title,**kwargs):
        return MeetingActionItem.objects.create(meeting=meeting,title=title,assigned_to=self.staff,**kwargs)
    def get(self,**params): return self.client.get(self.url,{'tab':'meetings',**params})
    def test_counts_progress_archive_from_existing_records(self):
        r=self.get();self.assertEqual(r.status_code,200)
        self.assertEqual(r.context['office_meeting_counts'],{'open':4,'done':1,'overdue':1,'cancelled':0})
        self.assertEqual([x.pk for x in r.context['office_archived_meetings']],[self.closed.pk])
        self.assertEqual(r.context['office_active_meetings'][0].pk,self.old.pk)
        self.assertEqual(r.context['office_active_meetings'][0].office_attendee_count,2)
        self.assertEqual(r.context['office_active_meetings'][0].office_progress,50)
        self.assertIn(self.closed_open.pk,[x.pk for x in r.context['office_active_meetings']])
        self.assertContains(r,'جلسه بسته دارای مصوبه باز')
        self.assertContains(r,'آخرین تغییر')
        self.assertContains(r,'همکار نمونه')
        self.assertContains(r,'توقف با دلیل')
        self.assertNotContains(r,'لغو با دلیل')
        self.assertEqual(MeetingActionItem.objects.count(),5)
    def test_filters_keep_due_separate_from_execution_status(self):
        for filter_,expected in [('overdue',{self.overdue.pk}),('blocked',{self.blocked.pk}),('no_due',{self.blocked.pk,self.open_closed.pk}),('done',{self.done.pk})]:
            r=self.get(meeting_filter=filter_)
            ids={x.pk for x in r.context['office_focus_actions']+r.context['office_more_actions']}
            self.assertEqual(ids,expected)
        r=self.get(meeting_filter='garbage')
        self.assertEqual(r.context['office_meeting_filter'],'priority')
        item=r.context['office_focus_actions'][0]
        self.assertEqual(item.pk,self.overdue.pk)
        self.assertEqual(item.status,'doing')
        self.assertTrue(item.office_overdue)
    def test_disclosure_contains_all_other_items(self):
        r=self.get();self.assertEqual(len(r.context['office_focus_actions']),3);self.assertEqual(len(r.context['office_more_actions']),1)
        self.assertContains(r,'مصوبه دیگر')
    def test_non_owner_cannot_use_notebook(self):
        self.client.force_login(self.staff)
        r=self.get();self.assertNotEqual(r.status_code,200)
    def test_notebook_geometry_and_flip_contract_unchanged(self):
        r=self.get();body=r.content.decode()
        for literal in ('height:clamp(510px,calc(100dvh - 235px),720px)','height:clamp(820px,calc(200dvh - 620px),980px)','grid-template-rows:repeat(2,minmax(0,1fr))','perspective:1200px','prefers-reduced-motion: reduce'):
            self.assertIn(literal,body)
        self.assertEqual(body.count('class="nb-book"'),1)
        self.assertEqual(body.count('class="nb-page"'),1)
        self.assertEqual(body.count('class="nb-page left"'),1)
        self.assertLess(body.index('class="nb-meeting-focus"') if 'class="nb-meeting-focus"' in body else body.index('nb-section nb-meeting-focus'),body.index('nb-section nb-meeting-index'))
        self.assertContains(r,'name="return_to" value="office"')
        self.assertContains(r,'name="action" value="complete_item"')
        self.assertContains(r,'name="action" value="block_item"')
    def test_manager_inline_actions_redirect_to_notebook_and_audit(self):
        from core.jalali import format_jalali
        from core.models import AuditLog
        route=reverse('meeting_minute_detail',args=[self.old.pk])
        response=self.client.post(route,{'action':'block_item','item_id':self.overdue.pk,'note':'منتظر نتیجه ساختگی','return_to':'office'})
        self.assertRedirects(response,self.url+'?tab=meetings',fetch_redirect_response=False)
        self.overdue.refresh_from_db();self.assertEqual(self.overdue.status,'blocked')
        self.assertTrue(AuditLog.objects.filter(action='meeting_action_blocked',object_id=str(self.overdue.pk)).exists())
        future=self.today+timedelta(days=7)
        response=self.client.post(route,{'action':'change_due_date','item_id':self.overdue.pk,'due_date':format_jalali(future),'return_to':'office'})
        self.assertRedirects(response,self.url+'?tab=meetings',fetch_redirect_response=False)
        self.overdue.refresh_from_db();self.assertEqual(self.overdue.due_date,future)
        response=self.client.post(route,{'action':'complete_item','item_id':self.overdue.pk,'return_to':'office'})
        self.assertRedirects(response,self.url+'?tab=meetings',fetch_redirect_response=False)
        self.overdue.refresh_from_db();self.assertEqual(self.overdue.status,'done')
        self.assertEqual(self.get().context['office_meeting_counts']['done'],2)
        self.assertEqual(self.get().context['office_meeting_counts']['overdue'],0)
        self.assertTrue(MeetingActionUpdate.objects.filter(action=self.overdue,new_status='done',user=self.owner).exists())

    def test_inline_assignee_obeys_same_active_people_as_picker(self):
        from core.models import AuditLog
        route=reverse('meeting_minute_detail',args=[self.old.pk])
        hidden=User.objects.create_user('excluded-synthetic',first_name='مریم',last_name='نمونه')
        profile=EmployeeProfile.objects.get(user=hidden)
        profile.is_active=False;profile.save(update_fields=['is_active'])
        station=User.objects.create_user('scan-synthetic',first_name='ایستگاه',last_name='نمونه')
        EmployeeProfile.objects.filter(user=station).update(role='scan_station',is_active=True)
        self.assertNotContains(self.get(),'مریم نمونه')
        for person in (hidden,station):
            response=self.client.post(route,{'action':'change_assignee','item_id':self.overdue.pk,'assigned_to':person.pk,'return_to':'office'})
            self.assertEqual(response.status_code,404)
            self.overdue.refresh_from_db()
            self.assertEqual(self.overdue.assigned_to_id,self.staff.pk)
        self.assertFalse(AuditLog.objects.filter(action='meeting_action_assignee',object_id=str(self.overdue.pk)).exists())
        self.assertContains(self.get(),reverse('meeting_minute_list')+'?status=all')
