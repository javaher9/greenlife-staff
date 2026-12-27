from datetime import timedelta
from django.contrib.auth import get_user_model
from django.utils import timezone
from core.jalali import format_jalali
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import Branch, Country, CreativeIdea, CreativeIdeaDailyMeeting, MeetingActionItem, MeetingMinute, Task, StaffNotification


@override_settings(EXECUTIVE_USERNAMES={"drjavaherian", "admin"})
class CreativeIdeasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ir = Country.objects.get_or_create(code="IR", defaults={"name_english":"Iran","name_local":"ایران"})[0]
        cls.tr = Country.objects.get_or_create(code="TR", defaults={"name_english":"Turkey","name_local":"ترکیه"})[0]
        cls.branch = Branch.objects.create(name="Fixture A", country=cls.ir)
        cls.other = Branch.objects.create(name="Fixture B", country=cls.ir)
        cls.foreign = Branch.objects.create(name="Fixture C", country=cls.tr)
        cls.staff = cls.user("idea_staff", "employee", cls.branch)
        cls.colleague = cls.user("idea_other", "consultant", cls.other)
        cls.manager = cls.user("idea_manager", "manager", cls.branch)
        cls.admin = cls.user("admin", "admin", cls.branch)
        cls.internal = cls.user("idea_internal", "internal_manager", cls.branch)
        cls.foreign_staff = cls.user("idea_foreign", "employee", cls.foreign)
        cls.referrer = cls.user("idea_referrer", "referrer", cls.branch)
        cls.scan = cls.user("idea_scan", "scan_station", cls.branch)
        cls.inactive = cls.user("idea_disabled", "employee", cls.branch)
        cls.inactive.profile.is_active = False
        cls.inactive.profile.save(update_fields=["is_active"])

    @classmethod
    def user(cls, name, role, branch):
        u = get_user_model().objects.create_user(username=name)
        u.profile.role, u.profile.branch, u.profile.country = role, branch, branch.country
        u.profile.save()
        return u

    def add(self, user, title):
        return CreativeIdea.objects.create(author=user, branch=user.profile.branch, country=user.profile.country,
                                           category="sales", title=title, description=title)

    def test_employee_submits_and_sees_own_only(self):
        self.add(self.colleague, "Colleague private fixture")
        self.client.force_login(self.staff)
        url = reverse("creative_idea_submit")
        self.assertContains(self.client.get(url), "ایده من")
        self.assertContains(self.client.get(url), "همکاران")
        self.assertContains(self.client.get(url), "رفاه و محیط کار")
        response = self.client.post(url, {"category":"sales", "title":"Example idea", "description":"Example idea",
                                          "author":self.colleague.pk,"branch":self.other.pk,"status":"implemented"})
        self.assertRedirects(response, url)
        idea = CreativeIdea.objects.get(title="Example idea")
        self.assertEqual((idea.author,idea.branch,idea.status), (self.staff,self.branch,"new"))
        res = self.client.get(url)
        self.assertContains(res,"Example idea")
        self.assertNotContains(res,"Colleague private fixture")
        self.assertNotContains(res, reverse("creative_ideas_inbox"))

    def test_validation_and_csrf(self):
        self.client.force_login(self.staff)
        url = reverse("creative_idea_submit")
        self.assertEqual(self.client.post(url, {"category":"bad", "title":"", "description":"x"*3001}).status_code,200)
        self.assertFalse(CreativeIdea.objects.exists())
        client=Client(enforce_csrf_checks=True)
        client.force_login(self.staff)
        self.assertEqual(client.post(url, {"category":"sales","description":"x"}).status_code,302)
        self.assertFalse(CreativeIdea.objects.exists())  # custom CSRF handler safely redirects

    def test_roles_and_review_permissions(self):
        own=self.add(self.staff, "Owned branch fixture")
        other=self.add(self.colleague,"Other branch fixture")
        foreign=self.add(self.foreign_staff,"Foreign fixture")
        submit=reverse("creative_idea_submit");inbox=reverse("creative_ideas_inbox")
        review=lambda row:reverse("creative_idea_review",args=[row.pk])
        self.assertEqual(self.client.get(submit).status_code,302)
        for outsider in (self.referrer,self.scan,self.inactive):
            self.client.force_login(outsider)
            self.assertEqual(self.client.get(submit).status_code,403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(inbox).status_code,403)
        self.assertEqual(self.client.post(review(own),{"status":"selected"}).status_code,403)
        self.client.force_login(self.manager)
        response=self.client.get(inbox)
        self.assertContains(response,"Owned branch fixture")
        self.assertNotContains(response,"Other branch fixture")
        self.assertNotContains(response,"Foreign fixture")
        self.assertNotContains(self.client.get(inbox+f"?author={self.colleague.pk}"),"Other branch fixture")
        self.assertEqual(self.client.post(review(other),{"status":"selected"}).status_code,404)
        self.assertEqual(self.client.get(review(own)).status_code,405)
        self.assertRedirects(self.client.post(review(own),{"status":"selected"}),inbox)
        own.refresh_from_db()
        self.assertEqual((own.status,own.reviewed_by),("selected",self.manager))
        self.client.force_login(self.internal)
        response=self.client.get(inbox)
        self.assertContains(response,"Other branch fixture")
        self.assertNotContains(response,"Foreign fixture")
        self.client.force_login(self.admin)
        response=self.client.get(inbox)
        self.assertContains(response,"Foreign fixture")
        self.assertContains(response,"ایده‌های خلاقانه پرسنل")
        self.assertContains(response,"idea-row-summary")
        self.assertContains(response,"همه ایده‌های این همکار")
        filtered=self.client.get(inbox+f"?author={self.staff.pk}")
        self.assertContains(filtered,"Owned branch fixture")
        self.assertNotContains(filtered,"Other branch fixture")
        self.assertNotContains(self.client.get(inbox+"?status=selected"),"Other branch fixture")
        self.assertEqual(self.client.post(review(own),{"status":"bogus"}).status_code,302)
        own.refresh_from_db()
        self.assertEqual(own.status,"selected")

    def test_user_sees_review_progress_and_escaped_text(self):
        row=self.add(self.staff,"<script>alert(1)</script>")
        row.status="implemented";row.save(update_fields=["status"])
        self.client.force_login(self.staff)
        response=self.client.get(reverse("creative_idea_submit"))
        self.assertContains(response,"اجرا شده")
        self.assertNotContains(response,"<script>alert(1)</script>")
        self.assertContains(response,"&lt;script&gt;alert(1)&lt;/script&gt;")


    def test_filters_center_and_jalali_dates(self):
        today = timezone.localdate()
        current = self.add(self.staff, "Current branch idea")
        old = self.add(self.staff, "Earlier old idea")
        CreativeIdea.objects.filter(pk=old.pk).update(created_at=timezone.now()-timedelta(days=2))
        self.add(self.colleague, "Other center idea")
        self.client.force_login(self.admin)
        url=reverse("creative_ideas_inbox")
        res = self.client.get(url, {"branch":self.branch.pk, "from_date":format_jalali(today), "to_date":format_jalali(today)})
        self.assertContains(res, "Current branch idea")
        self.assertNotContains(res, "Earlier old idea")
        self.assertNotContains(res, "Other center idea")
        self.assertContains(self.client.get(url, {"from_date":format_jalali(today), "to_date":format_jalali(today-timedelta(days=1))}),"تاریخ شروع")
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(url, {"branch":self.other.pk}),"Other center idea")

    def test_daily_meeting_transfer_is_authorized_and_idempotent(self):
        first=self.add(self.staff,"Idea referral one")
        second=self.add(self.colleague,"Idea referral two")
        url=lambda idea:reverse("creative_idea_refer",args=[idea.pk])
        payload={"assignee":self.internal.pk,"due_date":format_jalali(timezone.localdate()+timedelta(days=3))}
        for actor in (self.staff,self.manager):
            self.client.force_login(actor)
            self.assertEqual(self.client.get(url(first)).status_code,403)
            self.assertEqual(self.client.post(url(first),payload).status_code,403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(url(first)), "ارجاع ایده")
        self.assertFalse(CreativeIdeaDailyMeeting.objects.exists())
        self.assertEqual(self.client.post(url(first),dict(payload,assignee=self.staff.pk)).status_code,200)
        self.assertFalse(CreativeIdeaDailyMeeting.objects.exists())
        response=self.client.post(url(first),payload)
        self.assertEqual(response.status_code,302)
        first.refresh_from_db()
        self.assertIsNotNone(first.meeting_action_id)
        self.assertEqual(first.meeting_action.assigned_to,self.internal)
        self.assertEqual(first.meeting_action.task.assigned_to,self.internal)
        self.assertEqual(first.status,"selected")
        self.assertEqual(first.meeting_action.meeting.meeting_date,timezone.localdate())
        self.assertEqual(first.meeting_action.meeting.attendees.count(),0)
        self.assertEqual(self.client.post(url(first),payload).status_code,302)
        self.client.force_login(self.internal)
        self.assertEqual(self.client.post(url(second),payload).status_code,302)
        second.refresh_from_db()
        self.assertEqual(first.meeting_action.meeting_id,second.meeting_action.meeting_id)
        self.assertEqual(CreativeIdeaDailyMeeting.objects.count(),1)
        self.assertEqual(MeetingActionItem.objects.filter(meeting=first.meeting_action.meeting).count(),2)
        self.assertEqual(Task.objects.filter(assigned_to=self.internal,title__startswith="[مصوبه]").count(),2)
        self.assertEqual(StaffNotification.objects.filter(user=self.internal,notification_type="meeting_action").count(),2)
        third=self.add(self.staff,"Third idea")
        meeting=first.meeting_action.meeting
        meeting.status="closed";meeting.save(update_fields=["status"])
        self.assertRedirects(self.client.post(url(third),payload),reverse("meeting_minute_detail",args=[meeting.pk]))
        third.refresh_from_db();self.assertIsNone(third.meeting_action_id)
        self.assertEqual(CreativeIdeaDailyMeeting.objects.count(),1)

    def test_every_active_personnel_role_has_secondary_idea_entry(self):
        roles=('employee','call_center','consultant','receptionist','doctor',
               'quality_control','manager','internal_manager','referral_supervisor')
        url=reverse('creative_idea_submit')
        for idx,role in enumerate(roles):
            with self.subTest(role=role):
                user=self.user('idea-entry-role-'+str(idx),role,self.branch)
                self.client.force_login(user)
                page=self.client.get(url)
                self.assertEqual(page.status_code,200)
                self.assertContains(page,'class="gl-idea-quick"')
                self.assertContains(page,'class="gl-idea-bulb"')
                self.assertContains(page,'aria-label="ایده من" title="ایده من"')
                self.assertNotContains(page,'<span aria-hidden="true">💡</span><span>ایده من</span>')
                self.assertContains(page,url)
        for outsider in (self.referrer,self.scan,self.inactive):
            self.client.force_login(outsider)
            self.assertEqual(self.client.get(url).status_code,403)

    def test_mobile_navigation_is_role_scoped_and_keeps_consultant_finance(self):
        import re
        submit=reverse('creative_idea_submit')
        for role in ('employee','consultant','call_center','receptionist','doctor','quality_control','referral_supervisor'):
            person=self.user('mobile_nav_'+role,role,self.branch)
            self.client.force_login(person)
            response=self.client.get(submit)
            self.assertEqual(response.status_code,200)
            html=response.content.decode()
            nav=re.search(r'<nav class="staff-mobile-nav".*?</nav>',html,re.S).group(0)
            self.assertEqual(nav.count('data-staff-mobile-more'),1)
            self.assertEqual(nav.count('data-slot='),2 if role=='referral_supervisor' else 4)
            self.assertNotIn('creative-ideas/',nav)
            self.assertEqual('href="/finance/entry/"' in nav,role=='consultant')
            self.assertIn('staffMobileMore',html)
            self.assertIn('class="app-sidebar',html)
        for person in (self.manager,self.admin,self.internal):
            self.client.force_login(person)
            self.assertNotContains(self.client.get(submit),'class="staff-mobile-nav"')
