"""Private executive task capture/board, using synthetic people and tasks."""
from datetime import timedelta
import os
from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.jalali import format_jalali
from core.models import AuditLog, EmployeeProfile, ScoreEvent, StaffNotification, Task


@override_settings(EXECUTIVE_USERNAMES={'synthetic-office-owner'},PAYROLL_OWNER_USERNAMES={'synthetic-office-owner'})
class ExecutiveWorkspaceTests(TestCase):
    def setUp(self):
        self.owner = self.person('synthetic-office-owner', 'admin', 'مدیر نمونه')
        self.colleague = self.person('synthetic-office-colleague', 'employee', 'همکار نمونه')
        self.other = self.person('synthetic-office-other', 'manager', 'مدیر دیگر نمونه')
        self.today = timezone.localdate()
        self.url = reverse('executive_workspace')
        self.client.force_login(self.owner)

    def person(self, username, role, name, *, active=True):
        user = User.objects.create_user(username, first_name=name, is_active=active)
        EmployeeProfile.objects.filter(user=user).update(role=role,is_active=active)
        return User.objects.get(pk=user.pk)

    def task(self, title, **fields):
        data = {'title':title,'assigned_to':self.owner,'created_by':self.owner}
        data.update(fields)
        return Task.objects.create(**data)

    def post(self, action, **fields):
        return self.client.post(self.url, {'action':action, **fields})

    def capture(self, filename, response):
        directory = os.environ.get('OFFICE_UI_QA_DIR')
        if directory:
            folder=Path(directory);folder.mkdir(parents=True,exist_ok=True)
            (folder/filename).write_bytes(response.content)

    def test_deployed_photo_picker_and_staff_options_are_preserved(self):
        inactive = self.person('synthetic-office-inactive', 'employee', 'غیرفعال', active=False)
        referrer = self.person('synthetic-office-referrer', 'referrer', 'معرف')
        scanner = self.person('synthetic-office-scanner', 'scan_station', 'ایستگاه')
        EmployeeProfile.objects.filter(user=self.colleague).update(avatar='avatars/synthetic.jpg')
        self.task('واگذاری نمونه')
        response = self.client.get(self.url+'?tab=tasks')
        ids = {p.pk for p in response.context['future_assignees']}
        self.assertIn(self.colleague.pk, ids)
        self.assertTrue(ids.isdisjoint({inactive.pk, referrer.pk, scanner.pk, self.owner.pk}))
        self.assertContains(response, 'id="office-people"')
        self.assertContains(response, 'grid-template-columns:repeat(2,minmax(0,1fr))')
        self.assertContains(response, 'select[name=assigned_to]')
        self.assertContains(response, 'name="assigned_to"')
        self.assertContains(response, 'synthetic.jpg')
        self.assertNotContains(response, 'data-office-person-picker')

    def test_empty_is_compact_and_focus_is_draft_only(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code,200)
        self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertTemplateUsed(response,'core/executive_workspace.html')
        self.assertTemplateNotUsed(response,'core/executive_dashboard_summary.html')
        self.assertNotContains(response,'class="gxhero"')
        self.assertNotContains(response,'داشبورد مدیریتی')
        self.assertContains(response,'ثبت سریع کار')
        self.assertContains(response,'کار زمان‌دار یا عقب‌افتاده‌ای برای خودتان ندارید.')
        self.assertContains(response,'هنوز کار بازی به همکاران واگذار نکرده‌اید.')
        self.assertNotContains(response,'class="office-count">0')
        self.capture('empty.html',response)
        before=StaffNotification.objects.count()
        draft=self.client.get(self.url,{'focus':'leads','action':'create'})
        self.assertContains(draft,'پیش‌نویس «امروز چه خبر»')
        self.assertContains(draft,'تعیین مسئول و پیگیری لیدهای باز')
        self.assertFalse(Task.objects.exists())
        self.assertEqual(StaffNotification.objects.count(),before)

    def test_board_lists_only_own_tasks_with_accurate_groups_dates_and_statuses(self):
        overdue = self.task('کار قدیمی نمونه',due_date=self.today-timedelta(days=3),priority='high',description='یادداشت ساختگی')
        due = self.task('کار امروز نمونه',due_date=self.today,status='doing')
        inbox = self.task('کار بدون مهلت نمونه',description='یادداشت قابل مشاهده')
        later = self.task('کار آینده نمونه',due_date=self.today+timedelta(days=7))
        waiting = self.task('پیگیری واگذارشده نمونه',assigned_to=self.colleague,due_date=self.today-timedelta(days=1),status='doing')
        self.task('کار تکمیل‌شده نمونه',status='done')
        self.task('کار خارج از دفتر',created_by=self.other,assigned_to=self.owner,due_date=self.today)
        self.task('کار مدیر دیگر',created_by=self.other,assigned_to=self.other)
        before=Task.objects.count()
        response=self.client.get(self.url)
        self.assertEqual([t.pk for t in response.context['overdue_tasks']],[overdue.pk])
        self.assertEqual([t.pk for t in response.context['due_today_tasks']],[due.pk])
        self.assertEqual([t.pk for t in response.context['inbox_tasks']],[inbox.pk])
        self.assertEqual([t.pk for t in response.context['later_tasks']],[later.pk])
        self.assertEqual([t.pk for t in response.context['delegated']],[waiting.pk])
        self.assertEqual(response.context['delegated_overdue'],1)
        self.assertEqual(response.context['done_today'],1)
        for task in (overdue,due,inbox,later,waiting):
            self.assertContains(response,task.title)
            if task.due_date:
                self.assertContains(response,format_jalali(task.due_date))
        self.assertContains(response,'در حال انجام')
        self.assertContains(response,'مسئول: همکار نمونه')
        self.assertContains(response,'بازگشت به من')
        self.assertContains(response,'تأیید واگذاری')
        self.assertNotContains(response,'کار خارج از دفتر')
        self.assertNotContains(response,'کار مدیر دیگر')
        self.assertNotContains(response,'کار تکمیل‌شده نمونه')
        self.assertEqual(Task.objects.count(),before)
        self.assertFalse(AuditLog.objects.filter(action__startswith='executive_').exists())
        self.capture('populated.html',response)
        from payments.models import PaymentRequest
        for title, amount, desc in [('گیرنده نمونه ۱',196000000,'تسویه حساب نمونه · درخواست ۱'),('گیرنده نمونه ۲',146600000,'تسویه حساب نمونه · درخواست ۲')]:
            PaymentRequest.objects.create(kind='payment',requester=self.owner,amount_toman=amount,
                description=desc,recipient_name=title,state='pending',due_date=self.today)
        self.capture('mockup.html',self.client.get(self.url))

    def test_action_tray_shows_only_pending_payments_and_keeps_review_in_finance(self):
        from payments.models import PaymentRequest, PaymentEvent
        def payment(name, amount, state='pending', **kwargs):
            return PaymentRequest.objects.create(kind='payment',requester=self.owner,
                amount_toman=amount,description='هزینه نمونه',recipient_name=name,state=state,
                recipient_iban='IR000000000000000000000000',recipient_card='0000000000000000',**kwargs)
        late=payment('گیرنده عقب‌افتاده',196000000,due_date=self.today-timedelta(days=1))
        due=payment('گیرنده امروز',146600000,due_date=self.today)
        future=payment('گیرنده آینده',37000000,due_date=self.today+timedelta(days=2))
        payment('پرداخت انجام‌شده',42000000,state='paid')
        payment('پرداخت تأیید‌شده',10000000,state='approved')
        payment('پرداخت حذف‌شده',20000000,deleted_at=timezone.now())
        before=PaymentEvent.objects.count()
        response=self.client.get(self.url)
        self.assertEqual(response.context['pending_payment_count'],3)
        self.assertEqual([x['pk'] for x in response.context['pending_payments']],[late.pk,due.pk])
        for item in (late,due):
            self.assertContains(response,reverse('payments_admin')+'#approval-'+str(item.pk))
        self.assertContains(response,'منتظر تصمیم شما')
        self.assertContains(response,'196,000,000')
        self.assertContains(response,'146,600,000')
        for private in ('IR000000000000000000000000','0000000000000000','پرداخت انجام‌شده','پرداخت تأیید‌شده','پرداخت حذف‌شده','گیرنده آینده'):
            self.assertNotContains(response,private)
        self.assertEqual(PaymentEvent.objects.count(),before)
        self.assertEqual(PaymentRequest.objects.get(pk=late.pk).state,'pending')
        self.assertIsNone(PaymentRequest.objects.get(pk=late.pk).assigned_to)
        finance=self.client.get(reverse('payments_admin'))
        self.assertContains(finance,'id="approval-'+str(late.pk)+'"')
        self.capture('decisions.html',response)
        self.client.force_login(self.colleague)
        self.assertEqual(self.client.get(self.url).status_code,403)

    def test_reschedule_preserves_identity_owner_and_notifies_only_assignee(self):
        own=self.task('کار قابل تغییر',due_date=self.today)
        new_due=self.today+timedelta(days=3)
        before=StaffNotification.objects.count()
        self.assertRedirects(self.post('reschedule',task_id=own.pk,due_date=format_jalali(new_due)),self.url,fetch_redirect_response=False)
        own.refresh_from_db(); self.assertEqual(own.due_date,new_due)
        self.assertEqual(StaffNotification.objects.count(),before)
        self.assertRedirects(self.post('reschedule',task_id=own.pk,due_date=''),self.url,fetch_redirect_response=False)
        own.refresh_from_db(); self.assertIsNone(own.due_date)
        delegated=self.task('کار واگذارشده',assigned_to=self.colleague,due_date=self.today)
        self.post('reschedule',task_id=delegated.pk,due_date=format_jalali(new_due));delegated.refresh_from_db()
        self.assertEqual((delegated.assigned_to_id,delegated.due_date),(self.colleague.pk,new_due))
        self.assertTrue(StaffNotification.objects.filter(user=self.colleague,title='تغییر مهلت کار از دفتر دکتر',related_date=new_due).exists())
        self.post('reschedule',task_id=delegated.pk,due_date='1405/12/31');delegated.refresh_from_db()
        self.assertEqual(delegated.due_date,new_due)
        outsider=self.task('کار خصوصی دیگر',created_by=self.other)
        self.assertEqual(self.post('reschedule',task_id=outsider.pk,due_date=format_jalali(new_due)).status_code,404)
        done=self.task('کار تمام‌شده',status='done');self.assertEqual(self.post('reschedule',task_id=done.pk,due_date='').status_code,404)

    def test_notebook_calendar_and_meetings_use_source_records_without_duplicates(self):
        from core.models import MeetingMinute, MeetingActionItem, ManagementEvent
        from payments.models import PaymentRequest
        task=self.task('کار شخصی برنامه',due_date=self.today)
        twin=self.task('مصوبه کپی‌شده',due_date=self.today)
        meeting=MeetingMinute.objects.create(title='جلسه نمونه',meeting_date=self.today,created_by=self.owner)
        action=MeetingActionItem.objects.create(meeting=meeting,title='مصوبه واقعی',assigned_to=self.colleague,due_date=self.today,task=twin)
        ManagementEvent.objects.create(title='رویداد خودم',date=self.today,created_by=self.owner)
        ManagementEvent.objects.create(title='رویداد خصوصی دیگر',date=self.today,created_by=self.other)
        payment=PaymentRequest.objects.create(kind='payment',requester=self.owner,recipient_name='دریافت‌کننده نمونه',description='نمونه',state='pending',amount_toman=1000,due_date=self.today)
        resp=self.client.get(self.url,{'tab':'calendar','day':self.today.isoformat()})
        titles=[e['title'] for e in resp.context['office_day_events']]
        self.assertEqual(titles.count('مصوبه واقعی'),1)
        self.assertNotIn('مصوبه کپی‌شده',titles)
        self.assertNotIn('رویداد خصوصی دیگر',titles)
        for title in ('کار شخصی برنامه','جلسه نمونه','رویداد خودم','دریافت‌کننده نمونه'):self.assertIn(title,titles)
        self.assertContains(resp,reverse('meeting_action_update',args=[action.pk]))
        self.assertEqual(self.post('done',task_id=twin.pk).status_code,404)
        self.assertEqual(self.post('reschedule',task_id=twin.pk,due_date='').status_code,404)
        self.assertEqual(self.post('delegate',task_id=twin.pk,assigned_to=self.colleague.pk).status_code,404)
        self.assertEqual(MeetingActionItem.objects.get(pk=action.pk).status,'todo')
        resp=self.client.get(self.url,{'tab':'meetings'})
        self.assertContains(resp,'جلسه نمونه')
        self.assertEqual(Task.objects.count(),2)

    def test_payroll_unknown_is_not_zero(self):
        from core.models import PayrollSnapshot
        from core.executive_office_context import month_bounds
        resp=self.client.get(self.url,{'tab':'salary'})
        self.assertFalse(resp.context['office_salary']['closed'])
        self.assertIsNone(resp.context['office_salary']['net'])
        self.assertIsNone(resp.context['office_salary']['remaining'])
        self.assertContains(resp,'تطبیق نشده')
        _,_,start,_=month_bounds(self.today)
        PayrollSnapshot.objects.create(profile=self.colleague.profile,month_start=start,net_salary_toman=25000000,closed_by=self.owner)
        resp=self.client.get(self.url,{'tab':'salary'})
        self.assertTrue(resp.context['office_salary']['closed'])
        self.assertEqual(resp.context['office_salary']['net'],'25,000,000')
        self.assertIsNone(resp.context['office_salary']['paid'])
        self.assertIsNone(resp.context['office_salary']['remaining'])

    def test_private_future_ideas_safe_once_and_existing_staff_referral(self):
        from core.models import ExecutiveFutureIdea, CreativeIdea
        staff=CreativeIdea.objects.create(author=self.colleague,title='پیشنهاد نمونه پرسنل',description='نمونه',category='other')
        other=ExecutiveFutureIdea.objects.create(owner=self.other,title='ایده خصوصی دیگر',private_details='نباید دیده شود')
        self.assertRedirects(self.post('future_idea_create',title='ایده شخصی نمونه',private_details='متن خصوصی نباید منتقل شود',horizon='quarter',topic='business'),self.url+'?tab=ideas',fetch_redirect_response=False)
        idea=ExecutiveFutureIdea.objects.get(owner=self.owner)
        resp=self.client.get(self.url,{'tab':'ideas'})
        self.assertContains(resp,idea.title);self.assertContains(resp,reverse('creative_idea_refer',args=[staff.pk]))
        self.assertNotContains(resp,other.title)
        self.assertFalse(Task.objects.exists())
        data={'idea_id':idea.pk,'shared_title':'عنوان عمومی نمونه','shared_description':'توضیح مجاز','assigned_to':self.colleague.pk,'due_date':format_jalali(self.today)}
        self.post('future_idea_convert',**data);self.post('future_idea_convert',**data)
        idea.refresh_from_db();self.assertEqual(Task.objects.count(),1)
        self.assertEqual(idea.converted_task.assigned_to,self.colleague)
        self.assertEqual(idea.converted_task.description,'توضیح مجاز')
        self.assertEqual(StaffNotification.objects.filter(user=self.colleague,title='وظیفه جدید از دفتر دکتر').count(),1)
        self.assertEqual(self.post('future_idea_convert',**{**data,'idea_id':other.pk}).status_code,404)
        self.client.force_login(self.colleague)
        self.assertEqual(self.client.get(self.url,{'tab':'ideas'}).status_code,403)
        self.assertNotContains(self.client.get(reverse('my_task_list')),'متن خصوصی نباید منتقل شود')

    def test_private_notes_are_distinct_from_ideas_and_tasks(self):
        from core.models import ExecutiveFutureIdea
        other=ExecutiveFutureIdea.objects.create(owner=self.other,kind='note',title='یادداشت مدیر دیگر')
        self.assertRedirects(self.post('future_note_create',title='یادداشت شخصی نمونه',private_details='محرمانه نمونه'),self.url+'?tab=notes',fetch_redirect_response=False)
        note=ExecutiveFutureIdea.objects.get(owner=self.owner,kind='note')
        self.assertContains(self.client.get(self.url,{'tab':'notes'}),'یادداشت شخصی نمونه')
        self.assertNotContains(self.client.get(self.url,{'tab':'notes'}),other.title)
        self.assertNotContains(self.client.get(self.url,{'tab':'ideas'}),'یادداشت شخصی نمونه')
        self.assertEqual(self.post('future_idea_convert',idea_id=note.pk,shared_title='تبدیل غیرمجاز',assigned_to=self.colleague.pk).status_code,404)
        self.assertFalse(Task.objects.exists())

    def test_all_notebook_tabs_render_with_consistent_source_links(self):
        from core.models import ExecutiveFutureIdea, CreativeIdea, MeetingMinute, MeetingActionItem, PayrollSnapshot
        from core.executive_office_context import TABS, month_bounds
        from payments.models import PaymentRequest, PaymentEvent
        self.task('کار نمونه امروز',due_date=self.today)
        self.task('کار مانده نمونه',due_date=self.today-timedelta(days=1))
        self.task('کار بدون مهلت نمونه')
        self.task('کار آینده نمونه',due_date=self.today+timedelta(days=5))
        self.task('کار واگذار شده نمونه',assigned_to=self.colleague,due_date=self.today)
        meeting=MeetingMinute.objects.create(title='جلسه نمونه آزمایشی',meeting_date=self.today,created_by=self.owner)
        MeetingActionItem.objects.create(meeting=meeting,title='مصوبه نمونه',assigned_to=self.colleague,due_date=self.today)
        CreativeIdea.objects.create(author=self.colleague,title='ایده پرسنل نمونه',description='متن نمونه',category='other')
        ExecutiveFutureIdea.objects.create(owner=self.owner,title='ایده آینده نمونه',private_details='یادداشت آزمایشی خصوصی')
        _,_,start,_=month_bounds(self.today)
        PayrollSnapshot.objects.create(profile=self.colleague.profile,month_start=start,net_salary_toman=25000000,closed_by=self.owner)
        for amount in (196000000,146600000):
            PaymentRequest.objects.create(kind='payment',amount_toman=amount,description='تسویه نمونه',requester=self.owner,recipient_name='گیرنده نمونه',due_date=self.today)
        before=(Task.objects.count(),PaymentEvent.objects.count(),StaffNotification.objects.count(),ExecutiveFutureIdea.objects.count())
        for slug,label in TABS:
            response=self.client.get(self.url,{'tab':slug,'day':self.today.isoformat()})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.context['office_tab'],slug)
            self.assertContains(response,'aria-current="page"')
            self.assertIn('no-store',response.headers['Cache-Control'])
            self.capture('tab-'+slug+'.html',response)
        self.assertEqual(before,(Task.objects.count(),PaymentEvent.objects.count(),StaffNotification.objects.count(),ExecutiveFutureIdea.objects.count()))

    def test_create_defaults_today_and_explicit_due_not_automatic_delegation(self):
        before=StaffNotification.objects.count()
        self.assertRedirects(self.post('create',title='نمونه امروز',bucket='today'),self.url,fetch_redirect_response=False)
        today_task=Task.objects.get(title='نمونه امروز')
        self.assertEqual((today_task.assigned_to,today_task.due_date,today_task.status),(self.owner,self.today,'todo'))
        self.assertRedirects(self.post('create',title='نمونه صندوق',bucket='inbox'),self.url,fetch_redirect_response=False)
        self.assertIsNone(Task.objects.get(title='نمونه صندوق').due_date)
        future=self.today+timedelta(days=6)
        self.assertRedirects(self.post('create',title='نمونه زمان‌دار',bucket='today',
                                      due_date=format_jalali(future),priority='high'),self.url,fetch_redirect_response=False)
        self.assertEqual(Task.objects.get(title='نمونه زمان‌دار').due_date,future)
        self.assertEqual(StaffNotification.objects.count(),before)
        self.assertRedirects(self.post('create',title='نمونه واگذاری',assigned_to=self.colleague.pk,bucket='inbox'),
                              self.url,fetch_redirect_response=False)
        assigned=Task.objects.get(title='نمونه واگذاری')
        self.assertEqual((assigned.created_by,assigned.assigned_to),(self.owner,self.colleague))
        self.assertTrue(StaffNotification.objects.filter(user=self.colleague,notification_type='task',message=assigned.title).exists())
        self.client.force_login(self.colleague)
        self.assertContains(self.client.get(reverse('my_task_list')),assigned.title)

    def test_delegate_reclaim_and_done_keep_existing_record_and_notifications(self):
        task=self.task('کار نمونه برای واگذاری',due_date=self.today)
        original_id=task.pk
        post=self.post('delegate',task_id=task.pk,assigned_to=self.colleague.pk)
        self.assertRedirects(post,self.url,fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual(task.assigned_to,self.colleague)
        self.assertEqual(task.pk,original_id)
        self.assertEqual(Task.objects.count(),1)
        self.assertTrue(StaffNotification.objects.filter(user=self.colleague,notification_type='task',message=task.title).exists())
        self.assertContains(self.client.get(self.url),task.title)
        # The executive cannot mark a currently delegated task done unless
        # reclaimed. The assignee retains their existing staff cartable.
        self.assertEqual(self.post('done',task_id=task.pk).status_code,404)
        self.client.force_login(self.colleague)
        self.assertContains(self.client.get(reverse('my_task_list')),task.title)
        self.assertRedirects(self.client.post(reverse('task_update',args=[task.pk]),{'status':'doing'}),
                              reverse('task_list'),fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual(task.status,'doing')
        self.assertTrue(StaffNotification.objects.filter(user=self.owner,notification_type='task_update').exists())
        self.client.force_login(self.owner)
        self.assertRedirects(self.post('reclaim',task_id=task.pk),self.url,fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual((task.assigned_to,task.status),(self.owner,'doing'))
        self.assertRedirects(self.post('done',task_id=task.pk),self.url,fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual((task.pk,task.status),(original_id,'done'))
        self.assertEqual(Task.objects.count(),1)
        self.assertEqual(ScoreEvent.objects.filter(user=self.owner,reason='task',description=f'TASK#{task.pk}').count(),1)
        self.assertEqual(set(AuditLog.objects.filter(object_type='Task',object_id=str(task.pk),action__startswith='executive_')
                             .values_list('action',flat=True)),{'executive_delegate','executive_reclaim','executive_done'})

    def test_self_complete_preserves_task_removes_both_active_lists_and_never_credits_assignee(self):
        task=self.task('کار را مدیر شخصاً انجام داد',assigned_to=self.colleague,
            status='doing',due_date=self.today,description='شرح ثابت نمونه',priority='high')
        before=self.client.get(self.url,{'tab':'tasks'})
        self.assertContains(before,'خودم انجام دادم')
        self.assertContains(before,'name="expected_assignee" value="%s"' % self.colleague.pk)
        colleague_client=Client();colleague_client.force_login(self.colleague)
        self.assertContains(colleague_client.get(reverse('my_task_list')),task.title)
        self.assertRedirects(self.post('self_complete',task_id=task.pk,expected_assignee=self.colleague.pk),
                             self.url,fetch_redirect_response=False)
        task.refresh_from_db()
        self.assertEqual(Task.objects.count(),1)
        self.assertEqual((task.assigned_to_id,task.created_by_id,task.status),
                         (self.owner.pk,self.owner.pk,'done'))
        self.assertEqual((task.description,task.due_date,task.priority),('شرح ثابت نمونه',self.today,'high'))
        after=self.client.get(self.url,{'tab':'tasks'})
        self.assertNotContains(after,task.title)
        self.assertEqual(after.context['done_today'],1)
        self.assertNotContains(colleague_client.get(reverse('my_task_list')),task.title)
        self.assertNotContains(colleague_client.get(reverse('task_list')),task.title)
        audit=AuditLog.objects.get(action='executive_self_complete',object_type='Task',object_id=str(task.pk))
        self.assertEqual(audit.actor_id,self.owner.pk)
        self.assertEqual(audit.metadata['previous_assignee_id'],self.colleague.pk)
        self.assertEqual(audit.metadata['previous_assignee_username'],self.colleague.username)
        self.assertEqual(audit.metadata['previous_status'],'doing')
        self.assertEqual(audit.metadata['completed_by_id'],self.owner.pk)
        self.assertFalse(audit.metadata['score_awarded'])
        self.assertFalse(ScoreEvent.objects.filter(reason='task',description=f'TASK#{task.pk}').exists())
        self.assertFalse(Task.objects.filter(assigned_to=self.colleague,pk=task.pk).exists())
        notice=StaffNotification.objects.get(user=self.colleague,title='کار توسط مدیر انجام و بسته شد')
        self.assertIn(task.title,notice.message)
        # Repeated form submissions, stale staff POST and stale delegate/reclaim
        # forms cannot recreate or undo the closure or inflate score.
        timestamp=task.updated_at
        self.assertEqual(self.post('self_complete',task_id=task.pk,expected_assignee=self.colleague.pk).status_code,302)
        self.assertEqual(colleague_client.post(reverse('task_update',args=[task.pk]),{'status':'done'}).status_code,404)
        self.assertEqual(self.post('reclaim',task_id=task.pk).status_code,404)
        self.assertEqual(self.post('delegate',task_id=task.pk,assigned_to=self.colleague.pk).status_code,404)
        task.refresh_from_db()
        self.assertEqual(task.updated_at,timestamp)
        self.assertEqual(AuditLog.objects.filter(action='executive_self_complete').count(),1)
        self.assertEqual(StaffNotification.objects.filter(user=self.colleague,title='کار توسط مدیر انجام و بسته شد').count(),1)
        self.assertFalse(ScoreEvent.objects.filter(reason='task',description=f'TASK#{task.pk}').exists())

    def test_self_complete_rejects_foreign_meeting_stale_owner_and_already_done_tasks(self):
        from core.models import MeetingMinute, MeetingActionItem
        foreign=self.task('کار مدیر دیگر',created_by=self.other,assigned_to=self.colleague)
        own=self.task('کار شخصی مدیر')
        stale=self.task('مسئول تغییر کرده',assigned_to=self.other)
        complete=self.task('همکار قبلاً انجام داده',assigned_to=self.colleague,status='done')
        meeting_task=self.task('مصوبه جلسه',assigned_to=self.colleague)
        meeting=MeetingMinute.objects.create(title='جلسه نمونه',meeting_date=self.today,created_by=self.owner)
        action=MeetingActionItem.objects.create(meeting=meeting,title='مصوبه واقعی',assigned_to=self.colleague,task=meeting_task)
        for task in (foreign,meeting_task):
            self.assertEqual(self.post('self_complete',task_id=task.pk,expected_assignee=self.colleague.pk).status_code,404)
        for task in (own,stale,complete):
            self.assertEqual(self.post('self_complete',task_id=task.pk,expected_assignee=self.colleague.pk).status_code,409)
        self.assertEqual(self.post('self_complete',task_id='invalid',expected_assignee=self.colleague.pk).status_code,404)
        self.assertEqual(self.post('self_complete',task_id=meeting_task.pk,expected_assignee='invalid').status_code,404)
        self.assertEqual(self.client.get(self.url,{'action':'self_complete','task_id':stale.pk}).status_code,200)
        stale.refresh_from_db();complete.refresh_from_db();action.refresh_from_db()
        self.assertEqual(stale.assigned_to_id,self.other.pk);self.assertEqual(stale.status,'todo')
        self.assertEqual(complete.assigned_to_id,self.colleague.pk);self.assertEqual(complete.status,'done')
        self.assertEqual(action.status,'todo')
        self.assertFalse(AuditLog.objects.filter(action='executive_self_complete').exists())
        self.assertFalse(StaffNotification.objects.filter(title='کار توسط مدیر انجام و بسته شد').exists())
        self.client.force_login(self.colleague)
        self.assertEqual(self.post('self_complete',task_id=stale.pk,expected_assignee=self.other.pk).status_code,403)
        self.client.force_login(self.owner)
        csrf_client=Client(enforce_csrf_checks=True);csrf_client.force_login(self.owner)
        self.assertIn(csrf_client.post(self.url,{'action':'self_complete','task_id':stale.pk,
            'expected_assignee':self.other.pk}).status_code,(302,403))
        self.assertFalse(AuditLog.objects.filter(action='executive_self_complete').exists())

    def test_self_complete_rolls_back_if_required_audit_fails(self):
        from unittest.mock import patch
        task=self.task('کار نیازمند سابقه',assigned_to=self.colleague,status='doing')
        with patch('core.views.AuditLog.objects.create',side_effect=RuntimeError('synthetic audit failure')):
            with self.assertRaises(RuntimeError):
                self.post('self_complete',task_id=task.pk,expected_assignee=self.colleague.pk)
        task.refresh_from_db()
        self.assertEqual((task.assigned_to_id,task.status),(self.colleague.pk,'doing'))
        self.assertFalse(StaffNotification.objects.filter(title='کار توسط مدیر انجام و بسته شد').exists())
        self.assertFalse(ScoreEvent.objects.filter(description=f'TASK#{task.pk}',reason='task').exists())

    def test_permissions_inactive_invalid_input_and_other_task_mutation_fail_closed(self):
        foreign=self.task('کار مدیر دیگر',created_by=self.other,assigned_to=self.other)
        own=self.task('کار خود مدیر نمونه')
        for action in ('delegate','reclaim','done'):
            self.assertEqual(self.post(action,task_id=foreign.pk,assigned_to=self.colleague.pk).status_code,404)
        inactive=self.person('synthetic-inactive-colleague','employee','همکار غیرفعال',active=False)
        self.assertEqual(self.post('delegate',task_id=own.pk,assigned_to=inactive.pk).status_code,404)
        self.assertEqual(self.post('create',title='نباید ایجاد شود',assigned_to='invalid').status_code,404)
        self.assertEqual(self.post('done',task_id='invalid').status_code,404)
        self.post('create',title='نباید ایجاد شود',due_date='1405/13/01')
        self.post('create',title='x'*201)
        own.refresh_from_db();foreign.refresh_from_db()
        self.assertEqual((own.assigned_to,own.status),(self.owner,'todo'))
        self.assertEqual((foreign.assigned_to,foreign.status),(self.other,'todo'))
        self.assertEqual(Task.objects.count(),2)
        self.assertEqual(self.client.get(self.url,{'action':'done','task_id':own.pk}).status_code,200)
        own.refresh_from_db();self.assertEqual(own.status,'todo')
        self.assertEqual(self.client.put(self.url).status_code,405)
        csrf_client=Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        rejected=csrf_client.post(self.url,{'action':'done','task_id':own.pk})
        self.assertIn(rejected.status_code,(302,403))
        own.refresh_from_db();self.assertEqual(own.status,'todo')
        self.client.logout();self.assertEqual(self.client.get(self.url).status_code,302)
        for user in (self.colleague,self.other,self.person('synthetic-unlisted-admin','admin','مدیر نمونه دیگر')):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code,403)
            self.assertEqual(self.post('done',task_id=own.pk).status_code,403)
        self.client.force_login(self.owner)
        session=self.client.session;session['impersonator_user_id']=self.other.pk;session.save()
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.post('done',task_id=own.pk).status_code,403)
        session=self.client.session;del session['impersonator_user_id'];session.save()
        EmployeeProfile.objects.filter(user=self.owner).update(is_active=False)
        self.assertIn(self.client.get(self.url).status_code,(302,403))
        own.refresh_from_db();self.assertEqual(own.status,'todo')
