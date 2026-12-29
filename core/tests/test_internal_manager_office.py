from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Branch, EmployeeProfile, ExecutiveFutureIdea, MeetingActionItem, MeetingMinute, StaffNotification, Task


@override_settings(EXECUTIVE_USERNAMES={'executive-qa', 'executive-light-qa'})
class InternalManagerOfficeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        branch = Branch.objects.create(name='Synthetic branch')
        for username, role, theme, active, is_superuser in (
            ('manager-light-qa', 'internal_manager', 'light', True, False),
            ('manager-default-qa', 'internal_manager', 'default', True, False),
            ('manager-inactive-qa', 'internal_manager', 'light', False, False),
            ('staff-qa', 'employee', 'light', True, False),
            ('executive-qa', 'admin', 'default', True, False),
            ('executive-light-qa', 'internal_manager', 'light', True, False),
            ('supermanager-qa', 'internal_manager', 'light', True, True),
        ):
            user = User.objects.create_user(username=username, password='synthetic-example-123', is_superuser=is_superuser)
            EmployeeProfile.objects.update_or_create(user=user, defaults={'role': role,'preferred_theme': theme, 'is_active': active, 'branch': branch})
        cls.manager = User.objects.get(username='manager-light-qa')
        cls.owner = User.objects.get(username='executive-qa')
        cls.staff = User.objects.get(username='staff-qa')
        today = timezone.localdate()
        cls.task_due = Task.objects.create(title='Due QA task', assigned_to=cls.manager, created_by=cls.manager, due_date=today)
        cls.task_overdue = Task.objects.create(title='Overdue QA task', assigned_to=cls.manager, created_by=cls.manager, due_date=today-timedelta(days=1))
        Task.objects.create(title='Owner QA private task', assigned_to=cls.owner, created_by=cls.owner)
        Task.objects.create(title='Done QA task', assigned_to=cls.manager, created_by=cls.manager, status='done')
        ExecutiveFutureIdea.objects.create(owner=cls.owner, title='Owner QA private idea', private_details='Owner QA private note')
        cls.meeting = MeetingMinute.objects.create(title='QA meeting', created_by=cls.manager)
        cls.action = MeetingActionItem.objects.create(meeting=cls.meeting,title='QA waiting approval',assigned_to=cls.staff,status='awaiting_approval',due_date=today)
        MeetingActionItem.objects.create(meeting=cls.meeting,title='QA overdue meeting action',assigned_to=cls.staff,status='doing',due_date=today-timedelta(days=1))
        MeetingActionItem.objects.create(meeting=cls.meeting,title='QA done meeting action',assigned_to=cls.staff,status='done')
        StaffNotification.objects.create(user=cls.manager,title='QA notification',message='QA message')
        StaffNotification.objects.create(user=cls.owner,title='Owner QA notification',message='Owner QA message')

    def test_role_gate_and_owner_exclusion(self):
        target = reverse('internal_manager_office')
        self.assertEqual(self.client.get(target).status_code,302)
        for username in ['manager-default-qa','manager-inactive-qa','staff-qa','executive-qa','executive-light-qa','supermanager-qa']:
            with self.subTest(username=username):
                self.client.force_login(User.objects.get(username=username))
                self.assertEqual(self.client.get(target).status_code,403)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(target).status_code,200)
        session = self.client.session
        session['impersonator_user_id']=self.owner.pk
        session.save()
        self.assertEqual(self.client.get(target).status_code,403)

    def test_today_summary_and_privacy(self):
        self.client.force_login(self.manager)
        page = self.client.get(reverse('internal_manager_office'))
        self.assertContains(page, 'دفتر من')
        self.assertEqual(page.context['task_counts'],{'open':2,'today':1,'overdue':1})
        self.assertEqual(list(page.context['important_tasks']), [self.task_overdue,self.task_due])
        self.assertEqual(page.context['meeting_counts'],{'open':2,'awaiting':1,'overdue':1})
        self.assertEqual(page.context['unread_notifications'],1)
        self.assertContains(page, 'QA waiting approval')
        self.assertContains(page, 'Overdue QA task')
        self.assertNotContains(page, 'Owner QA private task')
        self.assertNotContains(page, 'Owner QA private idea')
        self.assertNotContains(page, 'Owner QA private note')
        self.assertNotContains(page, 'Owner QA notification')
        self.assertNotContains(page, 'Done QA task')
        self.assertNotContains(page, 'QA done meeting action')
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertEqual(self.client.post(reverse('internal_manager_office'),{'action':'anything'}).status_code,405)

    def test_existing_actions_are_reachable(self):
        self.client.force_login(self.manager)
        page = self.client.get(reverse('internal_manager_office'))
        routes = ('my_task_list','task_create','task_list','meeting_minute_create','meeting_minute_list','meeting_dashboard','management_all_leads','management_follow_up_agenda','employee_list','attendance_team','report_list','action_center','internal_requests','branch_live_dashboard','notifications','internal_messages','report_create','lead_management_dashboard')
        for name in routes:
            with self.subTest(name=name):
                url = reverse(name)
                self.assertContains(page,f'href="{url}')
                self.assertEqual(self.client.get(url).status_code,200)
        self.assertEqual(self.client.get(reverse('task_update',args=[self.task_due.pk])).status_code,200)
        self.assertEqual(self.client.get(reverse('meeting_action_update',args=[self.action.pk])).status_code,200)
        # New notebook does not relax old financial or owner-only endpoints.
        self.assertEqual(self.client.get('/finance/').status_code,302)
        self.assertEqual(self.client.get('/api/management/finance/summary/').status_code,403)
        self.assertEqual(self.client.get(reverse('executive_workspace')).status_code,403)

    def test_notebook_links_open_the_matching_filtered_records(self):
        self.client.force_login(self.manager)
        office=self.client.get(reverse('internal_manager_office'))
        for scope,expected in [('open',{self.task_due.pk,self.task_overdue.pk}),('today',{self.task_due.pk}),('overdue',{self.task_overdue.pk})]:
            url=reverse('my_task_list')+'?scope='+scope
            self.assertContains(office,f'href="{url}"')
            result=self.client.get(url)
            self.assertEqual(result.status_code,200)
            self.assertEqual({task.pk for task in result.context['tasks']},expected)
            self.assertContains(result,f'href="{reverse("internal_manager_office")}"')
        for scope,count in [('open',2),('awaiting_approval',1),('overdue',1)]:
            url=reverse('meeting_dashboard')+'?status='+scope
            self.assertContains(office,f'href="{url}"')
            self.assertEqual(len(self.client.get(url).context['actions']),count)
