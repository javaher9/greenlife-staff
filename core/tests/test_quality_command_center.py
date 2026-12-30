from datetime import time, timedelta
from importlib import import_module
from types import SimpleNamespace

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.device_booking_models import DeviceTypeSchedule, PhysicalDevice
from core.models import Attendance, Branch, DeviceIssue, EmployeeProfile, LeaveRequest, ReferralLead, ReferralProfile, VisitAppointment
from core.quality_command_views import _physical_state


class QualityCommandCenterTests(TestCase):
    def setUp(self):
        self.niavaran = Branch.objects.create(name="نیاوران QC")
        self.punak = Branch.objects.create(name="پونک QC")
        self.admin = self.person("quality-admin", "admin", self.niavaran)
        self.manager = self.person("quality-manager", "manager", self.niavaran)
        self.employee = self.person("quality-employee", "employee", self.punak)
        self.naderi = self.person(
            "quality-naderi", "employee", self.niavaran, job_title="کنترل کیفیت"
        )
        device_type = DeviceTypeSchedule.objects.create(
            code="QC-CRYO", name="کرایو تست"
        )
        self.device = PhysicalDevice.objects.create(
            branch=self.niavaran, device_type=device_type, name="کرایو A"
        )
        self.punak_device = PhysicalDevice.objects.create(
            branch=self.punak, device_type=device_type, name="کرایو B"
        )
        self.niavaran_visit = self.visit(
            self.niavaran, "بیمار نیاوران", "arrived", time(9, 0)
        )
        self.punak_visit = self.visit(
            self.punak, "بیمار پونک", "booked", time(9, 15)
        )

    @staticmethod
    def person(name, role, branch, job_title=""):
        user = User.objects.create_user(username=name, password="pass-test-123")
        EmployeeProfile.objects.update_or_create(
            user=user, defaults={
                "role": role,
                "branch": branch,
                "is_active": True,
                "job_title": job_title,
            }
        )
        return User.objects.get(pk=user.pk)

    @staticmethod
    def visit(branch, name, status, slot):
        return VisitAppointment.objects.create(
            branch=branch, full_name=name, phone="09121111111",
            appointment_date=timezone.localdate(), appointment_time=slot,
            status=status, source="receptionist",
        )

    def test_unauthorized_employee_cannot_read_html_or_live_api(self):
        self.client.force_login(self.employee)
        for url in ("quality_command_center", "quality_command_data"):
            self.assertEqual(self.client.get(reverse(url)).status_code, 403)

    def test_naderi_job_title_can_read_live_multibranch_dashboard(self):
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "بیمار نیاوران")
        self.assertContains(response, "بیمار پونک")
        self.assertContains(response, "کرایو A")
        self.assertContains(response, "کرایو B")
        self.assertContains(response, "رادار کال‌سنتر")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        data = self.client.get(reverse("quality_command_data"))
        self.assertTrue(data.json()["ok"])
        self.assertIn("بیمار پونک", data.json()["html"])

    def test_only_active_assigned_clinic_staff_appear_in_branch_personnel(self):
        # Referral-network accounts can carry a branch FK for legacy reasons,
        # but they are not employees at that clinic.
        self.person("network-punak-ghost", "referrer", self.punak,
                    job_title="معرف مشتری")
        self.person("network-niavaran-ghost", "referrer", self.niavaran,
                    job_title="معرف مشتری")
        self.person("network-afsariyeh-ghost", "referral_supervisor",
                    self.punak, job_title="معرف مشتری")
        unassigned = self.person("qc-no-branch", "employee", self.punak)
        unassigned.profile.branch = None
        unassigned.profile.save(update_fields=["branch"])
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "network-punak-ghost")
        self.assertNotContains(response, "network-niavaran-ghost")
        self.assertNotContains(response, "network-afsariyeh-ghost")
        self.assertNotContains(response, "qc-no-branch")
        data = self.client.get(reverse("quality_command_data"))
        self.assertEqual(data.status_code, 200)
        self.assertNotIn("network-punak-ghost", data.json()["html"])
        self.assertIn("quality-employee", data.json()["html"])

    def test_call_center_radar_uses_flower_alias_and_small_staff_portrait(self):
        flower = self.person("radar-tavana", "call_center", self.niavaran)
        flower.first_name = "حدیث"
        flower.last_name = "توانا"
        flower.save(update_fields=["first_name", "last_name"])
        flower.profile.avatar.name = "avatars/radar-tavana.jpg"
        flower.profile.save(update_fields=["avatar"])
        unnamed = self.person("radar-unmapped", "call_center", self.niavaran)
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        row = next(x for x in response.context["snapshot"]["call_center"]
                   if x["name"] == "بنفشه")
        self.assertEqual(row["initial"], "ب")
        self.assertTrue(row["avatar_url"].endswith("avatars/radar-tavana.jpg"))
        self.assertIn("گل تعیین‌نشده",
                      [x["name"] for x in response.context["snapshot"]["call_center"]])
        page = response.content.decode("utf-8")
        radar = page.split('<section class="qc-panel qc-callcenter">', 1)[1].split("</section>", 1)[0]
        self.assertIn('qc-flower-operator', radar)
        self.assertIn('qc-flower-photo', radar)
        self.assertIn("radar-tavana.jpg", radar)
        self.assertIn("بنفشه", radar)
        self.assertNotIn("حدیث توانا", radar)
        self.assertNotIn("radar-unmapped", radar)
        fragment = self.client.get(reverse("quality_command_data")).json()["html"]
        self.assertIn("بنفشه", fragment)
        self.assertIn("radar-tavana.jpg", fragment)

    def test_manager_scope_does_not_leak_other_branch_patient(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "بیمار نیاوران")
        self.assertNotContains(response, "بیمار پونک")
        data = self.client.get(reverse("quality_command_data")).json()
        self.assertNotIn("بیمار پونک", data["html"])

    def test_qc_group_allows_authorized_employee_without_title(self):
        group = Group.objects.create(name="GreenLife QC")
        self.employee.groups.add(group)
        self.client.force_login(User.objects.get(pk=self.employee.pk))
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)

    def test_open_issue_is_reflected_in_device_state(self):
        DeviceIssue.objects.create(
            reporter=self.admin, branch=self.niavaran,
            device_name="کرایو A", description="تست هشدار",
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("quality_command_center"))
        self.assertContains(response, "گزارش خرابی باز")
        self.assertContains(response, "1 ایراد دستگاه")


    def test_qc_excludes_retired_urmia_and_temporarily_hides_istanbul(self):
        urmia = Branch.objects.create(name="ارومیه")
        istanbul, _ = Branch.objects.get_or_create(name="استانبول")
        self.visit(urmia, "بیمار ارومیه", "booked", time(9, 0))
        self.visit(istanbul, "بیمار استانبول", "booked", time(9, 0))
        self.client.force_login(self.naderi)
        for name in ("quality_command_center", "quality_command_data"):
            response = self.client.get(reverse(name))
            rendered = response.content.decode("utf-8")
            self.assertNotIn("بیمار ارومیه", rendered)
            self.assertNotIn("بیمار استانبول", rendered)
            self.assertIn("بیمار نیاوران", rendered)
            self.assertIn("بیمار پونک", rendered)

    def test_attendance_distinguishes_absence_leave_late_and_missing_checkin(self):
        today = timezone.localdate()
        late = self.person("qc-late", "employee", self.niavaran)
        absent = self.person("qc-absent", "employee", self.niavaran)
        leave = self.person("qc-on-leave", "employee", self.niavaran)
        missing = self.person("qc-unregistered", "employee", self.niavaran)
        Attendance.objects.create(
            user=late, branch=self.niavaran, date=today,
            check_in=timezone.now(), status="late",
        )
        Attendance.objects.create(
            user=absent, branch=self.niavaran, date=today,
            status="absent",
        )
        LeaveRequest.objects.create(
            user=leave, start_date=today, end_date=today,
            request_type="annual", status="approved",
        )
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        snapshot = response.context["snapshot"]
        center = next(b for b in snapshot["branches"] if b["id"] == self.niavaran.pk)
        states = {p["name"]: p["state"] for p in center["staff"]}
        self.assertEqual(states[late.username], "late")
        self.assertEqual(states[absent.username], "absent")
        self.assertEqual(states[leave.username], "leave")
        self.assertEqual(states[missing.username], "unregistered")
        self.assertEqual(center["staff_late"], 1)
        self.assertEqual(center["staff_absent"], 1)
        self.assertEqual(center["staff_leave"], 1)
        self.assertGreaterEqual(center["staff_unregistered"], 1)
        self.assertContains(response, "غیبت قطعی")
        self.assertContains(response, "مرخصی")
        self.assertContains(response, "بدون ثبت ورود")

    def test_closed_branch_migration_preserves_history(self):
        urmia = Branch.objects.create(name="ارومیه")
        migration = import_module("core.migrations.0083_hide_closed_urmia_branch")
        migration.deactivate_closed_urmia_branch(
            SimpleNamespace(get_model=lambda app, name: Branch), None
        )
        self.assertFalse(Branch.objects.get(pk=urmia.pk).is_active)
        self.assertTrue(Branch.objects.get(pk=self.niavaran.pk).is_active)
        self.assertTrue(VisitAppointment.objects.filter(
            pk=self.niavaran_visit.pk
        ).exists())


    def test_attention_card_opens_grounded_issue_and_overdue_lead_details(self):
        source_user = User.objects.create_user(username="qc-source-user")
        source = ReferralProfile.objects.create(
            user=source_user, referral_code="GLQCSOURCE", is_active=True,
        )
        operator = self.person("qc-call-one", "call_center", self.niavaran)
        ReferralLead.objects.create(
            referrer=source, full_name="پیگیری عقب‌افتاده نیاوران",
            phone="09121230011", assigned_to=operator.profile,
            next_follow_up=timezone.localdate()-timedelta(days=2),
            status="contacted",
        )
        DeviceIssue.objects.create(
            reporter=self.admin, branch=self.niavaran,
            device_name="کرایو A", description="قطعی برای بررسی",
        )
        self.client.force_login(self.naderi)
        response=self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code,200)
        self.assertContains(response, 'id="qcAttention"')
        self.assertContains(response, 'class="qc-stat pink qc-attention-trigger"')
        self.assertContains(response, "پیگیری عقب‌افتاده نیاوران")
        self.assertContains(response, "کرایو A")
        self.assertEqual(response.context["snapshot"]["overdue_followups"],1)
        self.assertEqual(response.context["snapshot"]["issue_count"],1)
        self.assertContains(response, "وضعیت پرسنل مرکز")
        self.assertContains(response, "qc-device-row")
        fragment=self.client.get(reverse("quality_command_data")).json()["html"]
        self.assertIn("qcAttention",fragment)

    def test_manager_attention_queue_is_branch_scoped(self):
        source_user=User.objects.create_user(username="qc-source-other")
        source=ReferralProfile.objects.create(
            user=source_user,referral_code="GLQCOTHER",is_active=True,
        )
        own=self.person("qc-local-cc","call_center",self.niavaran)
        other=self.person("qc-remote-cc","call_center",self.punak)
        for p, name, phone in (
            (own.profile,"پیگیری شعبه خود","09121230012"),
            (other.profile,"پیگیری شعبه دیگر","09121230013"),
        ):
            ReferralLead.objects.create(
                referrer=source,full_name=name,phone=phone,assigned_to=p,
                status="contacted",
                next_follow_up=timezone.localdate()-timedelta(days=1),
            )
        DeviceIssue.objects.create(
            reporter=self.employee, branch=self.punak,
            device_name="دستگاه شعبه دیگر",description="نباید در جزئیات مدیر دیده شود",
        )
        self.client.force_login(self.manager)
        response=self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,"پیگیری شعبه خود")
        self.assertNotContains(response,"پیگیری شعبه دیگر")
        self.assertNotContains(response,"دستگاه شعبه دیگر")
        self.assertEqual(response.context["snapshot"]["overdue_followups"],1)
        data=self.client.get(reverse("quality_command_data")).json()["html"]
        self.assertNotIn("پیگیری شعبه دیگر",data)

    def test_waiting_metric_precedes_arrived_and_staff_has_compact_style(self):
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode("utf-8")
        self.assertLess(html.index("<small>در انتظار</small>"),
                        html.index("<small>مراجعه</small>"))
        self.assertIn("qc-staff-grid", html)
        self.assertIn("qc-staff-chip", html)
        self.assertIn("grid-template-columns:repeat(2,minmax(0,1fr))", html)
        self.assertIn("min-height:0!important", html)
        self.assertIn("align-items:start!important", html)
        self.assertIn("max-height:170px!important", html)


    def test_dedicated_quality_control_role_has_command_center_and_limited_menu(self):
        self.naderi.profile.role = "quality_control"
        self.naderi.profile.job_title = "ناظر"
        self.naderi.profile.save(update_fields=["role", "job_title"])
        self.client.force_login(self.naderi)
        response = self.client.get(reverse("quality_command_center"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "بیمار نیاوران")
        self.assertContains(response, "بیمار پونک")
        self.assertNotContains(response, "مدیریت شرح وظایف")
        html = response.content.decode("utf-8")
        self.assertEqual(html.count('href="/quality-center/"'), 1)
        home = self.client.get("/", follow=False)
        self.assertEqual(home.status_code, 302)
        self.assertEqual(home["Location"], reverse("quality_command_center"))

    def test_quality_control_mobile_gets_personal_dashboard_and_attendance(self):
        self.naderi.profile.role = "quality_control"
        self.naderi.profile.save(update_fields=["role"])
        self.client.force_login(self.naderi)
        mobile = {"HTTP_USER_AGENT": "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Mobile Safari/537.36"}
        home = self.client.get("/", **mobile)
        self.assertEqual(home.status_code, 200)
        self.assertContains(home, 'href="/attendance/"')
        self.assertContains(home, "ثبت ورود و خروج")
        self.assertEqual(self.client.get("/attendance/", **mobile).status_code, 200)
        desktop = self.client.get("/", HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130")
        self.assertEqual(desktop.status_code, 302)
        self.assertEqual(desktop["Location"], reverse("quality_command_center"))

    def test_quality_control_mobile_has_separate_dm_and_personal_network_shortcuts(self):
        self.naderi.profile.role = "quality_control"
        self.naderi.profile.save(update_fields=["role"])
        self.assertTrue(self.naderi.profile.dm_lead_enabled)
        self.client.force_login(self.naderi)
        mobile = {"HTTP_USER_AGENT": "Mozilla/5.0 (Linux; Android 15; Pixel 9) Chrome/130 Mobile Safari/537.36"}
        page = self.client.get("/", **mobile)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, reverse("instagram_manual_lead"))
        self.assertContains(page, "ثبت لید دایرکت")
        self.assertContains(page, "شبکه فروش من")
        self.assertContains(page, 'href="/attendance/"')
        self.assertEqual(self.client.get(reverse("instagram_manual_lead"), **mobile).status_code, 200)
        self.assertEqual(self.client.get(reverse("referral_dashboard"), **mobile).status_code, 200)
        self.assertEqual(self.client.get("/", HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0; Win64; x64)").status_code, 302)

    def test_quality_control_dm_registration_is_attributed_and_not_personal_network_lead(self):
        self.naderi.profile.role = "quality_control"
        self.naderi.profile.save(update_fields=["role"])
        operator = self.person("qc-dm-test-cc", "call_center", self.niavaran)
        Attendance.objects.create(
            user=operator, branch=self.niavaran,
            date=timezone.localdate(), check_in=timezone.now(), status="present",
        )
        self.client.force_login(self.naderi)
        response = self.client.post(reverse("instagram_manual_lead"), {
            "full_name": "لید دایرکت تست QC",
            "phone": "09129872345",
            "interested_service": "مشاوره تخصصی",
            "instagram_page": "greenlifeclinics",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "لید ثبت شد")
        lead = ReferralLead.objects.get(phone="09129872345")
        self.assertEqual(lead.created_by_id, self.naderi.pk)
        self.assertNotEqual(lead.referrer.user_id, self.naderi.pk)
        # Live call-center routing can legitimately leave the lead unassigned
        # when no operator is eligible (e.g. presence-based Friday routing).
        # This is still a company Instagram DM lead, not Naderi's personal lead.
        self.assertIn("اینستاگرام - دستی", lead.notes)
        if lead.assigned_to_id is not None:
            self.assertEqual(lead.assigned_to.role, "call_center")
        self.assertNotEqual(lead.assigned_to_id, self.naderi.profile.pk)

    def test_unprivileged_personnel_cannot_register_dm_from_shortcut(self):
        self.client.force_login(self.employee)
        self.assertFalse(self.employee.profile.dm_lead_enabled)
        response = self.client.get(reverse("instagram_manual_lead"))
        self.assertEqual(response.status_code, 302)

    def test_role_is_selectable_for_staff_edit_form(self):
        from core.forms import EmployeeEditForm
        form = EmployeeEditForm(employee=self.naderi.profile)
        self.assertIn(("quality_control", "کنترل کیفیت"), list(form.fields["role"].choices))

    def test_booking_alone_is_not_reported_as_active_hardware(self):
        now = timezone.now()
        booked = SimpleNamespace(
            device_id=self.device.pk, secondary_device_id=None,
            status="booked", starts_at=now-timedelta(minutes=5),
            treatment_ends_at=now+timedelta(minutes=15),
            blocked_until=now+timedelta(minutes=30),
            appointment=SimpleNamespace(full_name="بیمار تست"),
        )
        state, label, _, _ = _physical_state(self.device, [booked], set(), now)
        self.assertEqual(state, "review")
        self.assertEqual(label, "نوبت شروع‌نشده")
        booked.status = "arrived"
        state, label, _, _ = _physical_state(self.device, [booked], set(), now)
        self.assertEqual(state, "busy")
        self.assertEqual(label, "جلسه ثبت‌شده")


    def test_quality_dates_follow_authoritative_country_without_changing_scope(self):
        from core.models import Country
        from core.staff_dates import format_staff_date
        ir=Country.objects.get(code='IR');tr=Country.objects.get(code='TR')
        self.niavaran.country=ir;self.niavaran.save(update_fields=['country'])
        self.punak.country=ir;self.punak.save(update_fields=['country'])
        hidden=Branch.objects.create(name='Synthetic Turkey QC',country=tr)
        issue=DeviceIssue.objects.create(reporter=self.admin,branch=self.niavaran,device_name='Synthetic date issue',description='Synthetic issue')
        DeviceIssue.objects.create(reporter=self.admin,branch=hidden,device_name='Synthetic hidden Turkey issue',description='Synthetic hidden')
        actor=self.person('qc-calendar-synthetic','call_center',self.niavaran)
        source_user=User.objects.create_user(username='qc-calendar-source-synthetic')
        source=ReferralProfile.objects.create(user=source_user,referral_code='SYNTHQCDATE')
        due=timezone.localdate()-timedelta(days=2)
        for country,phone in [(ir,'09129997901'),(tr,'09129997902')]:
            ReferralLead.objects.create(referrer=source,full_name='Synthetic due '+country.code,phone=phone,country=country,assigned_to=actor.profile,next_follow_up=due,status='contacted')
        self.client.force_login(self.naderi)
        response=self.client.get(reverse('quality_command_center'));self.assertEqual(response.status_code,200)
        snapshot=response.context['snapshot']
        self.assertEqual(snapshot['date_label'],format_staff_date(timezone.localdate(),'IR'))
        self.assertEqual(snapshot['issue_count'],1);self.assertEqual(snapshot['overdue_followups'],2)
        self.assertEqual(snapshot['attention_issues'][0]['date'],format_staff_date(issue.created_at,'IR'))
        dates={row['name']:row['due_date'] for row in snapshot['attention_overdue']}
        self.assertEqual(dates['Synthetic due IR'],format_staff_date(due,'IR'))
        self.assertEqual(dates['Synthetic due TR'],format_staff_date(due,'TR'))
        self.assertNotContains(response,'Synthetic hidden Turkey issue')
        fragment=self.client.get(reverse('quality_command_data')).json()['html']
        self.assertIn(format_staff_date(due,'IR'),fragment);self.assertIn(format_staff_date(due,'TR'),fragment)
        self.assertNotIn('Synthetic hidden Turkey issue',fragment)
        issue.refresh_from_db();self.assertEqual(issue.branch_id,self.niavaran.pk)
        self.assertEqual(ReferralLead.objects.filter(referrer=source,next_follow_up=due).count(),2)


from pathlib import Path
from django.template.loader import get_template
from django.test import SimpleTestCase


class QualityStaffChipReadabilityTests(SimpleTestCase):
    """Guard the dense staff-chip typography without touching live attendance."""

    def test_staff_status_text_is_not_eight_pixels(self):
        html = Path(get_template("core/quality_command_center.html").origin.name).read_text(encoding="utf-8")
        css = html.split("/* Dense two-up staff status:", 1)[1].split("</style>", 1)[0]
        for selector in (
            "body.gl-page-quality_command_center .qc-commander .qc-staff-person small",
            "body.gl-page-quality_command_center .qc-commander .qc-staff-presence .qc-status",
            "body.gl-page-quality_command_center .qc-commander .qc-staff-presence small",
        ):
            rule = css.rsplit(selector + "{", 1)[1].split("}", 1)[0]
            self.assertIn("font-size:10px!important", rule, selector)
            self.assertNotIn("font-size:8px", rule, selector)
        self.assertIn("grid-template-columns:repeat(2,minmax(0,1fr))!important", css)
        self.assertIn("@media(max-width:420px)", css)
        self.assertIn("grid-template-columns:minmax(0,1fr)!important", css)


class BranchLiveAccessTests(TestCase):
    def setUp(self):
        self.own = Branch.objects.create(name="Live own synthetic")
        self.other = Branch.objects.create(name="Live other synthetic")
        self.inactive = Branch.objects.create(name="Live inactive synthetic", is_active=False)
        self.manager = self.person("live-manager", "manager", self.own)
        self.other_employee = self.person("live-other", "employee", self.other)
        self.paths = ("branch_live_dashboard", "branch_live_api")

    @staticmethod
    def person(name, role, branch):
        user = User.objects.create_user(username=name)
        EmployeeProfile.objects.update_or_create(user=user, defaults={
            "role": role, "branch": branch, "is_active": True,
        })
        return user

    def test_manager_without_active_branch_is_denied_both_routes(self):
        for branch in (None, self.inactive):
            user = self.person(f"live-unscoped-{getattr(branch, 'pk', 'none')}", "manager", branch)
            self.client.force_login(user)
            for route in self.paths:
                with self.subTest(branch=branch, route=route):
                    self.assertEqual(self.client.get(reverse(route), {"branch": self.other.pk}).status_code, 403)

    def test_manager_cannot_widen_branch_by_query_parameter(self):
        self.client.force_login(self.manager)
        html = self.client.get(reverse(self.paths[0]), {"branch": self.other.pk})
        self.assertEqual(html.status_code, 200)
        self.assertEqual(html.context["selected_branch"], self.own)
        self.assertEqual(list(html.context["branches"]), [self.own])
        self.assertNotIn(self.other_employee.pk, {person["id"] for person in html.context["data"]["people"]})
        data = self.client.get(reverse(self.paths[1]), {"branch": self.other.pk}).json()
        self.assertEqual({person["id"] for person in data["people"]}, {self.manager.pk})

    def test_admin_and_internal_manager_keep_authorized_global_scope(self):
        for role in ("admin", "internal_manager"):
            user = self.person(f"live-global-{role}", role, None)
            self.client.force_login(user)
            html = self.client.get(reverse(self.paths[0]))
            self.assertEqual(html.status_code, 200)
            self.assertIsNone(html.context["selected_branch"])
            data = self.client.get(reverse(self.paths[1])).json()
            self.assertTrue({self.manager.pk, self.other_employee.pk}.issubset(
                {person["id"] for person in data["people"]}
            ))
            self.assertEqual("revenue_today" in data, role == "admin")
            self.assertEqual("revenue_today" in html.context["data"], role == "admin")
