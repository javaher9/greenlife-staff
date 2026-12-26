from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from core.models import Branch, Country, CreativeIdea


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
