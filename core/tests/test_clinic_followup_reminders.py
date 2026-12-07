from datetime import datetime, time, timedelta, timezone as utc
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from core.clinic_followup_models import ClinicFollowupReminderEvent, ClinicFollowupReminderPreference
from core.clinic_followup_reminders import TEHRAN, consultant_counts, run_reminders
from core.models import (
    Branch, ConsultationPlan, CustomerPortalMember, FinancialTransaction,
    PatientDietProgram, PatientProfile, SmsScheduledMessage, StaffNotification, VisitAppointment,
)


class ClinicFollowupReminderTests(TestCase):
    def setUp(self):
        # Tehran is already on Dec 8 even though UTC is still on Dec 7.
        self.now = datetime(2026, 12, 7, 21, 0, tzinfo=utc.utc)
        self.today = timezone.localdate(self.now, TEHRAN)
        self.branch = Branch.objects.create(name="شعبه آزمایش")
        self.other_branch = Branch.objects.create(name="شعبه دیگر")
        self.first = self.consultant("first", self.branch)
        self.second = self.consultant("second", self.branch)
        self.outside = self.consultant("outside", self.other_branch)

    def consultant(self, name, branch):
        user = User.objects.create_user(name)
        user.profile.role = "consultant"
        user.profile.branch = branch
        user.profile.save(update_fields=["role", "branch"])
        return user

    def add_case(self, n, ago, **opts):
        phone = "0932345" + str(n).zfill(4)
        CustomerPortalMember.objects.create(phone=phone, full_name="عضو آزمایش", referral_code=f"followup-{n}")
        patient = PatientProfile.objects.create(phone=phone, full_name="پروندهٔ آزمایش", home_branch=self.branch)
        day = self.today - timedelta(days=ago)
        visit = VisitAppointment.objects.create(
            branch=self.branch, phone="98"+phone[1:], full_name="ویزیت آزمایش",
            status=opts.get("visit_status", "completed"), appointment_date=day,
            appointment_time=time(9 + n // 4 % 8, n * 15 % 60),
            doctor_completed_at=self.now - timedelta(days=ago),
        )
        ConsultationPlan.objects.create(
            appointment=visit, consultant=opts.get("owner", self.first), status=opts.get("plan_status", "paid"),
        )
        PatientDietProgram.objects.create(
            appointment=visit, patient=patient, diet_name="نمونه", status=opts.get("program_status", "active"),
        )
        return visit, patient

    def add_successor(self, patient, *, booked):
        return VisitAppointment.objects.create(
            branch=self.branch, phone="+98"+patient.phone[1:], full_name="نوبت بعدی",
            status="booked" if booked else "completed", appointment_date=self.today,
            appointment_time=time(15, 0 if booked else 15), doctor_completed_at=None if booked else self.now,
        )

    def test_dry_run_default_and_disabled_runtime_never_write(self):
        self.add_case(1, 14)
        self.assertEqual(self.today.day, 8)
        self.assertEqual(run_reminders(now=self.now), {
            "eligible": {"due": 1, "overdue": 0}, "capped": {"due": 1, "overdue": 0},
        })
        call_command("clinic_followup_reminders")
        with self.assertRaises(CommandError):
            call_command("clinic_followup_reminders", apply=True)
        self.assertFalse(ClinicFollowupReminderEvent.objects.exists())
        self.assertFalse(StaffNotification.objects.exists())
        self.assertFalse(SmsScheduledMessage.objects.exists())
        self.assertFalse(FinancialTransaction.objects.exists())

    @override_settings(CLINIC_FOLLOWUP_REMINDERS_ENABLED=True)
    def test_one_event_per_phase_and_reassign_sends_no_duplicate(self):
        visit, _ = self.add_case(1, 14)
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":1, "overdue":0})
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":0, "overdue":0})
        ConsultationPlan.objects.filter(appointment=visit).update(consultant=self.second)
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":0, "overdue":0})
        self.assertEqual(run_reminders(now=self.now+timedelta(days=1), apply=True), {"due":0, "overdue":1})
        self.assertEqual(run_reminders(now=self.now+timedelta(days=2), apply=True), {"due":0, "overdue":0})
        events={e.phase:e for e in ClinicFollowupReminderEvent.objects.select_related("notification")}
        self.assertEqual(set(events), {"due","overdue"})
        self.assertEqual(events["due"].notification.user_id,self.first.pk)
        self.assertEqual(events["overdue"].notification.user_id,self.second.pk)
        self.assertEqual(events["due"].due_on,self.today)
        for event in events.values():
            self.assertNotIn(visit.phone,event.notification.message)
            self.assertNotIn(visit.full_name,event.notification.message)
        self.assertFalse(SmsScheduledMessage.objects.exists())
        self.assertFalse(FinancialTransaction.objects.exists())

    @override_settings(CLINIC_FOLLOWUP_REMINDERS_ENABLED=True)
    def test_booked_completed_closed_and_wrong_branch_are_excluded(self):
        _, booked = self.add_case(1, 14)
        self.add_successor(booked,booked=True)
        _, progressed = self.add_case(2, 14)
        self.add_successor(progressed,booked=False)
        self.add_case(3, 14, program_status="completed")
        self.add_case(4, 14, owner=self.outside)
        self.add_case(5, 14, plan_status="no_sale")
        self.add_case(6, 14, visit_status="cancelled")
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":0, "overdue":0})
        self.assertEqual(consultant_counts(self.first, self.now), {"due":0, "overdue":0})
        self.assertFalse(StaffNotification.objects.exists())

    @override_settings(CLINIC_FOLLOWUP_REMINDERS_ENABLED=True)
    def test_mute_and_counts_in_same_inbox_keep_owner_scope(self):
        self.add_case(1, 14, owner=self.first)
        self.add_case(2, 16, owner=self.second)
        self.assertEqual(consultant_counts(self.first, self.now), {"due":1, "overdue":0})
        self.assertEqual(consultant_counts(self.second, self.now), {"due":0, "overdue":1})
        self.client.force_login(self.first)
        url="/notifications/"
        self.assertContains(self.client.get(url), "پیگیری ویزیت‌های کلینیک")
        self.assertRedirects(self.client.post(url,{"action":"clinic_reminder_preference","choice":"mute","user":self.second.pk}),url)
        self.assertTrue(ClinicFollowupReminderPreference.objects.get(consultant=self.first).opted_out)
        self.assertFalse(ClinicFollowupReminderPreference.objects.filter(consultant=self.second).exists())
        self.assertEqual(consultant_counts(self.first, self.now), {"due":1, "overdue":0})
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":0, "overdue":1})
        self.assertFalse(StaffNotification.objects.filter(user=self.first).exists())
        self.assertEqual(StaffNotification.objects.filter(user=self.second).count(),1)
        self.assertNotContains(self.client.get(url),"1 پروندهٔ فعال در صف پیگیری شماست.")
        self.assertRedirects(self.client.post(url,{"action":"clinic_reminder_preference","choice":"unmute"}),url)
        self.assertEqual(run_reminders(now=self.now, apply=True), {"due":1, "overdue":0})
        self.assertEqual(self.client.get("/greenlife-me/members/").status_code,403)
        ordinary=User.objects.create_user("ordinary-inbox")
        self.client.force_login(ordinary)
        self.assertNotContains(self.client.get(url),"پیگیری ویزیت‌های کلینیک")
        self.assertEqual(self.client.post(url,{"action":"clinic_reminder_preference","choice":"mute"}).status_code,403)

    @override_settings(CLINIC_FOLLOWUP_REMINDERS_ENABLED=True)
    def test_due_today_precedes_more_than_one_full_batch_of_overdue(self):
        for n in range(1, 102):
            self.add_case(n, 15 + n)
        due_visit, _ = self.add_case(102, 14)
        muted_visit, _ = self.add_case(103, 14, owner=self.second)
        ClinicFollowupReminderPreference.objects.create(consultant=self.second, opted_out=True)

        expected = {"eligible": {"due": 1, "overdue": 101}, "capped": {"due": 1, "overdue": 99}}
        self.assertEqual(run_reminders(now=self.now, limit=100), expected)
        out = StringIO()
        with patch("core.clinic_followup_reminders.timezone.now", return_value=self.now):
            call_command("clinic_followup_reminders", stdout=out)
        self.assertEqual(out.getvalue().splitlines(), [
            "Dry run; nothing written", "Eligible pending: due=1, overdue=101",
            "Batch preview (limit=100): due=1, overdue=99",
        ])
        self.assertFalse(ClinicFollowupReminderEvent.objects.exists())
        self.assertFalse(StaffNotification.objects.exists())

        self.assertEqual(run_reminders(now=self.now, apply=True, limit=100), expected["capped"])
        self.assertTrue(ClinicFollowupReminderEvent.objects.filter(source_visit_id=due_visit.pk, phase="due").exists())
        self.assertFalse(ClinicFollowupReminderEvent.objects.filter(source_visit_id=muted_visit.pk).exists())
        self.assertEqual(ClinicFollowupReminderEvent.objects.count(), 100)
        self.assertEqual(run_reminders(now=self.now), {
            "eligible": {"due": 0, "overdue": 2}, "capped": {"due": 0, "overdue": 2},
        })
        self.assertFalse(SmsScheduledMessage.objects.exists())
