import tempfile
from io import BytesIO
from unittest.mock import Mock, patch
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image, ImageDraw

from core.device_bundle_checkout import OFFER_KEY, checkout_offer
from core.finance import finance_summary
from core.jalali import format_jalali
from core.models import AuditLog, Branch, ConsultationPlan, ConsultationPlanItem, DeviceTypeSchedule, EmployeeProfile, FinancialTransaction, ReferralLead, ReferralProfile, VisitAppointment, SkinCareSettlement
from core.templatetags.jalali_tags import en_number, million_toman


@override_settings(ROOT_URLCONF='greenlife.urls')
class ConsultantFinanceEntryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_dir=tempfile.TemporaryDirectory(prefix='greenlife-finance-test-')
        cls.media_override=override_settings(MEDIA_ROOT=cls.media_dir.name)
        cls.media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.media_override.disable()
        cls.media_dir.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.env_patcher=patch.dict('os.environ',{'OPENAI_API_KEY':''},clear=False)
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)
        self.branch=Branch.objects.create(name='نیاوران')
        self.other_branch=Branch.objects.create(name='پونک')
        self.consultant=self.make_user('consultant', 'consultant', self.branch, 'نازنین', 'مرادی')
        self.employee=self.make_user('employee', 'employee', self.branch, 'کارمند', 'نمونه')
        self.admin=self.make_user('admin', 'admin', self.branch, 'مدیر', 'سیستم')
        self.manager=self.make_user('manager', 'manager', self.other_branch, 'مدیر', 'پونک')

    @staticmethod
    def make_user(username, role, branch, first_name, last_name):
        user=User.objects.create_user(
            username=username,password='test-password',first_name=first_name,last_name=last_name,
        )
        EmployeeProfile.objects.update_or_create(
            user=user,
            defaults={'role':role,'branch':branch,'job_title':'مشاور' if role=='consultant' else '', 'is_active':True},
        )
        return User.objects.get(pk=user.pk)

    @staticmethod
    def receipt(name='receipt.gif'):
        # A valid 1x1 GIF. The form validates image content, not only its extension.
        content=(
            b'GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00ccc,'
            b'\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
        )
        return SimpleUploadedFile(name, content, content_type='image/gif')

    @staticmethod
    def large_receipt():
        image=Image.new('RGB',(2600,1900),'white')
        draw=ImageDraw.Draw(image)
        for y in range(50,1850,45):
            draw.line((80,y,2520,y),fill=(80+(y%120),90,100),width=3)
        output=BytesIO()
        image.save(output,format='JPEG',quality=96)
        return SimpleUploadedFile('large-receipt.jpg',output.getvalue(),content_type='image/jpeg')

    def valid_payload(self, **overrides):
        data={
            'date':format_jalali(timezone.localdate()),
            'entry_type':'inc',
            'person_name':'مشتری نمونه',
            'amount':'1234567',
            'sale_reason':'device_package',
            'sale_origin':'branch_walk_in',
            'payment_method':'Pos S',
            'service':'پکیج مشاوره',
            'account_heading':'فروش پکیج',
            'terminal_or_payee':'کارتخوان نیاوران',
            'tracking_number':'998877',
            'destination_card':'',
            'description':'ثبت آزمایشی',
            'receipt_image':self.receipt(),
        }
        data.update(overrides)
        return data

    def _device_checkout_plan(self, *, mixed=False):
        visit = VisitAppointment.objects.create(
            branch=self.branch, appointment_date=timezone.localdate(), appointment_time=time(9),
            full_name="نمونه تسویه", phone="09001234567", status="arrived", care_stage="payment",
        )
        plan = ConsultationPlan.objects.create(
            appointment=visit, consultant=self.consultant, status="payment_pending",
            subtotal_toman=68_000_000 if mixed else 30_000_000,
            final_amount_toman=68_000_000 if mixed else 30_000_000,
        )
        self._device_line(plan, "UT-EM30", "EM checkout test")
        if mixed:
            self._device_line(plan, "UT-MIX-CRYO", "Cryo body variant")
            ConsultationPlanItem.objects.create(
                plan=plan, kind="daya_package", title="دایا", quantity=5,
                complimentary_sessions=1, unit_price_toman=2_000_000,
            )
        return visit, plan

    @staticmethod
    def _device_line(plan, code, name, **overrides):
        registered_unit = overrides.pop("registered_unit", "session")
        device = DeviceTypeSchedule.objects.create(code=code, name=name, price_unit=registered_unit)
        values = dict(kind="device", title=device.name, quantity=5, units_per_session=1,
                      device_schedule_code=device.code, device_quote_unit=registered_unit,
                      unit_price_toman=6_000_000, catalog_tariff_toman=6_000_000)
        return ConsultationPlanItem.objects.create(plan=plan, **(values | overrides))

    def _checkout_cash(self, visit, amount, mode):
        return self.client.post(reverse("finance_entry"), {
            "date": format_jalali(timezone.localdate()), "entry_type": "inc",
            "appointment": str(visit.pk), "person_name": visit.full_name,
            "amount": str(amount), "sale_reason": "device_package", "sale_origin": "afsariyeh",
            "payment_method": "Cash", "cash_currency": "IRR", "checkout_mode": mode,
        })

    def test_instant_mixed_checkout_is_full_pending_then_exact_and_frozen_on_approval(self):
        visit, plan = self._device_checkout_plan(mixed=True)
        receptionist = self.make_user("checkout-reception", "receptionist", self.branch, "منشی", "آزمایشی")
        for actor in (self.consultant, receptionist):
            self.client.force_login(actor)
            page = self.client.get(reverse("finance_entry"), {
                "appointment":visit.pk, "checkout_mode":"instant",
            })
            self.assertEqual(page.context["form"].initial["amount"], 620_000_000)
            self.assertContains(page, "تخفیف بعد از تأیید تسویه")
            self.assertEqual(self._checkout_cash(visit, 240_000_000, "instant").status_code, 302)
            self.assertFalse(FinancialTransaction.objects.filter(appointment=visit).exists())
        self.assertEqual(self._checkout_cash(visit, 620_000_000, "instant").status_code, 302)
        receipt = FinancialTransaction.objects.get(appointment=visit)
        self.assertEqual(receipt.review_status, "pending")
        self.assertEqual(len(receipt.raw_data[OFFER_KEY]["eligible"]), 1)
        self.assertEqual(receipt.raw_data[OFFER_KEY]["eligible"][0]["device_code"], "UT-EM30")
        plan.refresh_from_db()
        self.assertEqual(plan.final_amount_toman, 68_000_000)
        self.assertEqual(plan.discount_toman, 0)
        self.assertEqual(self._checkout_cash(visit, 60_000_000, "normal").status_code, 302)
        self.assertEqual(FinancialTransaction.objects.filter(appointment=visit).count(), 1)

        self.client.force_login(self.consultant)
        self.client.post(reverse("consultant_sales_outcomes"), {
            "appointment_id":visit.pk, "action":"add_item", "kind":"other",
            "title":"در حال بررسی", "quantity":1, "unit_price_million":"1",
        })
        self.assertEqual(plan.items.count(), 3)
        # Changing tomorrow's bank configuration does not alter this receipt's
        # already captured current checkout and verified device eligibility.
        DeviceTypeSchedule.objects.filter(code="UT-EM30").update(is_active=False)
        self.client.force_login(self.admin)
        self.client.post(reverse("finance_entry_review", args=[receipt.pk, "approve"]))
        receipt.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(receipt.review_status, "approved")
        self.assertEqual(plan.status, "paid")
        self.assertEqual(plan.final_amount_toman, 62_000_000)
        self.assertEqual(plan.discount_toman, 6_000_000)
        self.assertEqual(plan.items.get(device_schedule_code="UT-EM30").quantity, 5)
        self.assertEqual(plan.items.get(kind="daya_package").complimentary_sessions, 1)
        for action in ("correction", "cancel", "approve"):
            self.client.post(reverse("finance_entry_review", args=[receipt.pk, action]),
                             {"corrected_amount":"24"})
        self.client.post(reverse("finance_entry_delete", args=[receipt.pk]))
        receipt.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(receipt.review_status, "approved")
        self.assertEqual(receipt.amount, 620_000_000)
        self.assertEqual(plan.final_amount_toman, 62_000_000)

    def test_cancelled_instant_leaves_full_price_for_two_or_three_installments(self):
        visit, plan = self._device_checkout_plan()
        self.client.force_login(self.consultant)
        self.assertEqual(self._checkout_cash(visit, 240_000_000, "instant").status_code, 302)
        temporary = FinancialTransaction.objects.get(appointment=visit)
        self.client.force_login(self.admin)
        self.client.post(reverse("finance_entry_review", args=[temporary.pk, "cancel"]))
        self.client.post(reverse("finance_entry_review", args=[temporary.pk, "approve"]))
        temporary.refresh_from_db()
        plan.refresh_from_db()
        self.assertEqual(temporary.review_status, "cancelled")
        self.assertEqual(plan.final_amount_toman, 30_000_000)
        self.assertEqual(plan.discount_toman, 0)

        for i in (1, 2, 3):
            self.client.force_login(self.consultant)
            self._checkout_cash(visit, 100_000_000, "normal")
            newest = FinancialTransaction.objects.get(appointment=visit, review_status="pending")
            self.assertNotIn(OFFER_KEY, newest.raw_data)
            if i == 1:
                self._checkout_cash(visit, 240_000_000, "instant")
                self.assertEqual(FinancialTransaction.objects.filter(appointment=visit, review_status="pending").count(), 1)
            self.client.force_login(self.admin)
            self.client.post(reverse("finance_entry_review", args=[newest.pk, "approve"]))
            plan.refresh_from_db()
            self.assertEqual(plan.status, "paid" if i == 3 else "partial_paid")
            self.assertEqual(plan.final_amount_toman, 30_000_000)
            self.assertEqual(plan.discount_toman, 0)

    def test_regular_two_installments_preserve_nominal_total(self):
        visit, plan = self._device_checkout_plan()
        for split in ("150000000", "150000000"):
            self.client.force_login(self.consultant)
            self._checkout_cash(visit, split, "normal")
            pending = FinancialTransaction.objects.get(appointment=visit, review_status="pending")
            self.client.force_login(self.admin)
            self.client.post(reverse("finance_entry_review", args=[pending.pk, "approve"]))
            plan.refresh_from_db()
            self.assertEqual(plan.final_amount_toman, 30_000_000)
        self.assertEqual(plan.status, "paid")
        self.assertEqual(plan.discount_toman, 0)

    def test_checkout_offer_fails_closed_for_aliases_unknown_identity_and_ineligible_units(self):
        _, plan = self._device_checkout_plan()
        plan.items.all().delete()
        for code, label, overrides in (
            ("CRYO-ALT", "Renamed", {}),
            ("UT-X-03", "Double Define Plus", {}),
            ("DIF70A", "Renamed define device", {}),
            ("UT-FREEFORM", "Body quoted without identity", {"device_schedule_code":""}),
            ("UT-CUP", "Cups", {"registered_unit":"cup"}),
            ("UT-TWO-CUP", "Multiple units", {"units_per_session":2}),
            ("UT-SIX", "Six sessions", {"quantity":6}),
            ("UT-MANUAL", "Negotiated", {"unit_price_toman":5_500_000}),
            ("UT-LIP", "Nondevice", {"kind":"lipolytic"}),
        ):
            with self.subTest(code=code):
                item = self._device_line(plan, code, label, **overrides)
                plan.subtotal_toman = plan.final_amount_toman = item.line_total_toman
                plan.save(update_fields=["subtotal_toman","final_amount_toman"])
                self.assertIsNone(checkout_offer(plan))
                item.delete()

    def test_consultant_role_and_default_today_are_available(self):
        self.assertIn(('consultant','مشاور'), EmployeeProfile.ROLE_CHOICES)
        self.client.force_login(self.consultant)
        response=self.client.get('/finance/entry/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ثبت فروش شعبه')
        self.assertContains(response, format_jalali(timezone.localdate()))

    def test_finance_entry_has_single_submit_guard_and_today_summary(self):
        self.client.force_login(self.consultant)
        response=self.client.get('/finance/entry/')

        self.assertEqual(response.status_code,200)
        self.assertContains(response,'name="submission_token"')
        self.assertContains(response,'id="financeSubmitButton"')
        self.assertContains(response,'در حال ثبت…')
        self.assertContains(response,'ثبت‌های مالی امروز من')
        self.assertContains(response,'جمع · میلیون تومان')

    def test_skincare_inline_records_company_share_once_without_flower(self):
        haddad=self.make_user('skin-haddad-inline','employee',self.branch,'خانم','حداد')
        performer=haddad.profile
        performer.can_record_skin_care=True
        performer.save(update_fields=['can_record_skin_care'])
        self.client.force_login(self.consultant)
        response=self.client.get('/finance/entry/')
        self.assertContains(response,'کارشناس اسکین‌کر')
        data=self.valid_payload(
            sale_reason='skin_care',skin_care_performer=str(performer.pk),
            person_name='',amount='300000000',service='',
            tracking_number='SK-ONE-123',
        )
        response=self.client.post('/finance/entry/',data)
        self.assertEqual(response.status_code,302)
        receipt=FinancialTransaction.objects.get(source='manual')
        self.assertEqual(receipt.sale_reason,'skin_care')
        self.assertEqual(receipt.call_center_owner_id,None)
        self.assertIsNone(receipt.appointment_id)
        self.assertEqual(receipt.review_status,'pending')
        self.assertEqual(receipt.amount,Decimal('300000000'))
        self.assertEqual(SkinCareSettlement.objects.count(),1)
        settlement=SkinCareSettlement.objects.get()
        self.assertEqual(settlement.company_share_toman,Decimal('30000000'))
        self.assertEqual(settlement.gross_equivalent_toman,Decimal('60000000'))
        self.assertEqual(settlement.performer_id,performer.pk)
        self.assertEqual(settlement.finance_transaction_id,receipt.pk)
        self.assertEqual(finance_summary()['total'],0)

    def test_skincare_inline_rejects_performer_from_another_branch(self):
        haddad=self.make_user('other-skin-worker','employee',self.other_branch,'کارشناس','دیگر')
        performer=haddad.profile
        performer.can_record_skin_care=True
        performer.save(update_fields=['can_record_skin_care'])
        self.client.force_login(self.consultant)
        response=self.client.post('/finance/entry/',self.valid_payload(
            sale_reason='skin_care',skin_care_performer=str(performer.pk),
        ))
        self.assertEqual(response.status_code,200)
        self.assertFalse(FinancialTransaction.objects.exists())

    def test_duplicate_submission_token_creates_only_one_transaction(self):
        self.client.force_login(self.consultant)
        token='11111111111111111111111111111111'

        first=self.valid_payload(submission_token=token)
        response=self.client.post('/finance/entry/',data=first)
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)

        second=self.valid_payload(
            submission_token=token,
            receipt_image=self.receipt('duplicate-receipt.gif'),
        )
        response=self.client.post('/finance/entry/',data=second)
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)

        entries=FinancialTransaction.objects.filter(source='manual',recorded_by=self.consultant)
        self.assertEqual(entries.count(),1)
        self.assertEqual(entries.get().external_id,f'staff:{self.consultant.pk}:{token}')

    def test_finance_entry_history_shows_only_today(self):
        now=timezone.now()
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=now,amount=15000000,
            entry_type='inc',person_name='ثبت امروز',review_status='pending',
            recorded_by=self.consultant,
        )
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=now-timedelta(days=1),amount=22000000,
            entry_type='inc',person_name='ثبت دیروز',review_status='pending',
            recorded_by=self.consultant,
        )

        self.client.force_login(self.consultant)
        response=self.client.get('/finance/entry/')

        self.assertContains(response,'ثبت امروز')
        self.assertNotContains(response,'ثبت دیروز')
        self.assertContains(response,'1.5')

    def test_consultant_dashboard_has_prominent_finance_entry_and_stats(self):
        occurred=timezone.make_aware(datetime.combine(timezone.localdate(),time(10,0)))
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=500,
            person_name='مشتری',review_status='pending',recorded_by=self.consultant,
        )
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=700,
            person_name='مشتری دوم',review_status='needs_correction',recorded_by=self.consultant,
        )
        self.client.force_login(self.consultant)
        response=self.client.get('/')
        self.assertRedirects(
            response,
            reverse('consultant_sales_outcomes'),
            fetch_redirect_response=False,
        )
        workspace=self.client.get(reverse('consultant_sales_outcomes'))
        self.assertEqual(workspace.status_code,200)
        self.assertContains(workspace,'/finance/entry/')
        self.assertContains(workspace,'/consultant/expenses/')

    def test_finance_dashboard_has_consistent_premium_actions_and_aligned_ledger(self):
        occurred=timezone.make_aware(datetime.combine(timezone.localdate(),time(10,0)))
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=12345670,
            entry_type='inc',person_name='مشتری مالی',payment_method='Pos S',
            review_status='pending',analysis_status='skipped',recorded_by=self.consultant,
        )
        self.client.force_login(self.admin)
        response=self.client.get('/finance/')
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'class="fin-page"')
        self.assertContains(response,'class="stats fin-kpis"')
        self.assertContains(response,'میلیون تومان')
        self.assertContains(response,'1.235')
        self.assertContains(response,'class="fin-table"')
        self.assertContains(response,'table-layout:fixed')
        self.assertContains(response,'position:sticky;left:0')
        self.assertContains(response,'class="fin-actions"')
        self.assertContains(response,'fin-btn approve')
        self.assertContains(response,'fin-btn correction')
        self.assertContains(response,'fin-btn cancel')
        self.assertContains(response,'fin-btn analyze')
        self.assertContains(response,'linear-gradient(145deg,#377c65')
        self.assertContains(response,'linear-gradient(145deg,#91445f')

    def test_finance_amounts_use_compact_latin_millions(self):
        self.assertEqual(million_toman(1940000000),'194')
        self.assertEqual(million_toman(20000000),'2')
        self.assertEqual(million_toman(25000000),'2.5')
        self.assertEqual(million_toman(25025000),'2.503')
        self.assertEqual(en_number(34),'34')

    def test_admin_can_delete_duplicate_manual_transaction_with_audit_trail(self):
        entry=FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=timezone.now(),amount=25000000,
            person_name='ثبت تکراری',review_status='pending',recorded_by=self.consultant,
        )
        self.client.force_login(self.admin)
        page=self.client.get('/finance/')
        self.assertContains(page,f'/finance/entries/{entry.pk}/delete/')
        response=self.client.post(f'/finance/entries/{entry.pk}/delete/')
        self.assertRedirects(response,'/finance/',fetch_redirect_response=False)
        self.assertFalse(FinancialTransaction.objects.filter(pk=entry.pk).exists())
        log=AuditLog.objects.get(action='finance_delete',object_id=str(entry.pk))
        self.assertEqual(log.actor,self.admin)
        self.assertEqual(log.metadata['amount'],'25000000.00')
        self.assertEqual(log.metadata['person_name'],'ثبت تکراری')

    def test_manager_cannot_delete_manual_transaction(self):
        entry=FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=timezone.now(),amount=25000000,
            person_name='ثبت محفوظ',review_status='pending',recorded_by=self.consultant,
        )
        self.client.force_login(self.manager)
        page=self.client.get('/finance/')
        self.assertNotContains(page,f'/finance/entries/{entry.pk}/delete/')
        response=self.client.post(f'/finance/entries/{entry.pk}/delete/')
        self.assertEqual(response.status_code,403)
        self.assertTrue(FinancialTransaction.objects.filter(pk=entry.pk).exists())

    def test_consultant_sees_only_destination_codes_not_internal_meanings(self):
        self.client.force_login(self.consultant)
        response=self.client.get('/finance/entry/')
        for code in ('Pos S','Pos H','CC G','CC P','CC D','CC S'):
            self.assertContains(response,code)
        for internal_label in ('پوز اصلی','فیلم و هنر','دکتر جواهریان','ساره'):
            self.assertNotContains(response,internal_label)

    def test_company_card_to_card_ccg_can_be_recorded_as_pending(self):
        self.client.force_login(self.consultant)
        response=self.client.post(
            '/finance/entry/',
            data=self.valid_payload(payment_method='CC G', tracking_number='CCG-2026-01'),
        )
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)
        record=FinancialTransaction.objects.get(source='manual')
        self.assertEqual(record.payment_method,'CC G')
        self.assertEqual(record.review_status,'pending')
        self.assertEqual(record.amount,Decimal('1234567'))

    def test_consultant_submits_exact_manual_amount_name_and_receipt(self):
        self.client.force_login(self.consultant)
        response=self.client.post('/finance/entry/', data=self.valid_payload())
        self.assertRedirects(response, '/finance/entry/', fetch_redirect_response=False)
        entry=FinancialTransaction.objects.get(source='manual')
        self.assertEqual(entry.amount, Decimal('1234567'))
        self.assertEqual(entry.person_name, 'مشتری نمونه')
        self.assertEqual(entry.patient_ref, 'مشتری نمونه')
        self.assertEqual(entry.branch, self.branch)
        self.assertEqual(entry.recorded_by, self.consultant)
        self.assertEqual(entry.review_status, 'pending')
        self.assertEqual(entry.analysis_status, 'skipped')
        self.assertTrue(entry.receipt_image.name)
        self.assertTrue(entry.receipt_image.name.endswith('.webp'))
        self.assertGreater(entry.receipt_original_size,0)
        self.assertGreater(entry.receipt_compressed_size,0)
        self.assertEqual(entry.raw_data['entry_channel'], 'staff_consultant')
        self.assertEqual(entry.sale_reason,'device_package')
        self.assertEqual(entry.sale_origin,'branch_walk_in')
        self.assertTrue(AuditLog.objects.filter(action='finance_entry',object_id=str(entry.pk)).exists())

    def test_consultant_sees_only_own_branch_call_center_appointments_and_sale_is_attributed_to_afsariyeh(self):
        call_center=self.make_user('cc-agent','call_center',None,'کارشناس','افسریه')
        ref_user=self.make_user('referrer-user','referrer',None,'معرف','نمونه')
        referrer=ReferralProfile.objects.create(user=ref_user,referral_code='REF-TEST')
        lead=ReferralLead.objects.create(
            referrer=referrer,full_name='فروش افسریه',phone='09121112222',
            assigned_to=call_center.profile,status='appointment',
        )
        appointment=VisitAppointment.objects.create(
            lead=lead,branch=self.branch,full_name=lead.full_name,phone=lead.phone,
            service='دستگاه',appointment_date=timezone.localdate(),appointment_time=time(10,30),
            source='call_center',created_by=call_center,
        )
        VisitAppointment.objects.create(
            branch=self.other_branch,full_name='بیمار پونک',phone='09123334444',
            appointment_date=timezone.localdate(),appointment_time=time(11,0),
            source='call_center',created_by=call_center,
        )
        self.client.force_login(self.consultant)
        page=self.client.get('/finance/entry/')
        self.assertContains(page,'فروش افسریه')
        self.assertNotContains(page,'بیمار پونک')

        payload=self.valid_payload(
            appointment=str(appointment.pk),person_name='',sale_origin='afsariyeh',
            sale_reason='daya_package',
        )
        response=self.client.post('/finance/entry/',data=payload)
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)
        entry=FinancialTransaction.objects.get(source='manual')
        self.assertEqual(entry.appointment,appointment)
        self.assertEqual(entry.person_name,'فروش افسریه')
        self.assertEqual(entry.sale_origin,'afsariyeh')
        self.assertEqual(entry.sale_reason,'daya_package')
        self.assertEqual(entry.raw_data['call_center_user_id'],call_center.pk)
        self.assertEqual(entry.call_center_owner,call_center)
        appointment.refresh_from_db(); lead.refresh_from_db()
        self.assertEqual(appointment.status,'booked')
        self.assertEqual(appointment.care_stage,'payment')
        self.assertEqual(lead.status,'appointment')

    def test_first_call_center_appointment_owner_never_changes(self):
        first=self.make_user('flower-first','call_center',None,'گل','رز')
        second=self.make_user('flower-second','call_center',None,'گل','یاس')
        ref_user=self.make_user('owner-referrer','referrer',None,'معرف','مالکیت')
        referrer=ReferralProfile.objects.create(user=ref_user,referral_code='OWNER-TEST')
        lead=ReferralLead.objects.create(
            referrer=referrer,full_name='مراجعه مالکیت',phone='09120009999',assigned_to=first.profile,
        )
        VisitAppointment.objects.create(
            lead=lead,branch=self.branch,full_name=lead.full_name,phone=lead.phone,
            appointment_date=timezone.localdate(),appointment_time=time(9,0),
            source='call_center',created_by=first,
        )
        lead.refresh_from_db()
        self.assertEqual(lead.first_appointment_by,first)
        VisitAppointment.objects.create(
            lead=lead,branch=self.other_branch,full_name=lead.full_name,phone=lead.phone,
            appointment_date=timezone.localdate(),appointment_time=time(9,15),
            source='call_center',created_by=second,
        )
        lead.refresh_from_db()
        self.assertEqual(lead.first_appointment_by,first)

    def test_finance_dashboard_shows_flower_branch_category_and_smart_analysis(self):
        flower=self.make_user('flower-rose','call_center',None,'رز','افسریه')
        occurred=timezone.now()
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=1940000000,
            entry_type='inc',sale_reason='device_package',person_name='مراجع',
            review_status='approved',recorded_by=self.consultant,call_center_owner=flower,
        )
        self.client.force_login(self.admin)
        response=self.client.get('/finance/')
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'عملکرد گل‌های کال‌سنتر')
        self.assertContains(response,'گل رز افسریه')
        self.assertContains(response,'عملکرد شعب')
        self.assertContains(response,'دستگاه و خدمات')
        self.assertContains(response,'پکیج دستگاه')
        self.assertContains(response,'فروش بر اساس منشأ لید')
        self.assertContains(response,'مراجعه مستقیم شعبه')
        self.assertContains(response,'تحلیل هوشمند مالی')

    def test_receipt_and_positive_manual_amount_are_required(self):
        self.client.force_login(self.consultant)
        missing_receipt=self.valid_payload()
        missing_receipt.pop('receipt_image')
        response=self.client.post('/finance/entry/', data=missing_receipt)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'برای پرداخت غیرنقدی، تصویر تراکنش الزامی است.')
        self.assertFalse(FinancialTransaction.objects.exists())

        response=self.client.post('/finance/entry/', data=self.valid_payload(amount='0'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'مبلغ باید بیشتر از صفر باشد')
        self.assertFalse(FinancialTransaction.objects.exists())

    def test_large_receipt_is_resized_and_compressed(self):
        self.client.force_login(self.consultant)
        response=self.client.post(
            '/finance/entry/',data=self.valid_payload(receipt_image=self.large_receipt()),
        )
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)
        entry=FinancialTransaction.objects.get(source='manual')
        self.assertLess(entry.receipt_compressed_size,entry.receipt_original_size)
        entry.receipt_image.open('rb')
        try:
            stored=Image.open(entry.receipt_image)
            self.assertLessEqual(max(stored.size),2000)
            self.assertEqual(stored.format,'WEBP')
        finally:
            entry.receipt_image.close()


    def test_cc_p_requires_other_recipient_name(self):
        self.client.force_login(self.consultant)
        response=self.client.post('/finance/entry/',data=self.valid_payload(
            payment_method='CC P',terminal_or_payee='',
        ))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'برای CC P نام شخص دریافت‌کننده الزامی است')
        self.assertFalse(FinancialTransaction.objects.exists())

    def test_employee_cannot_open_or_submit_consultant_finance(self):
        self.client.force_login(self.employee)
        response=self.client.get('/finance/entry/')
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        response=self.client.post('/finance/entry/', data=self.valid_payload())
        self.assertRedirects(response, '/', fetch_redirect_response=False)
        self.assertFalse(FinancialTransaction.objects.exists())

    def test_pending_entry_is_excluded_until_admin_approves(self):
        self.client.force_login(self.consultant)
        self.client.post('/finance/entry/', data=self.valid_payload())
        entry=FinancialTransaction.objects.get(source='manual')
        summary=finance_summary(timezone.localdate())
        self.assertEqual(summary['total'], Decimal('0'))

        self.client.force_login(self.admin)
        response=self.client.post(f'/finance/entries/{entry.pk}/approve/')
        self.assertRedirects(response, '/finance/', fetch_redirect_response=False)
        entry.refresh_from_db()
        self.assertEqual(entry.review_status, 'approved')
        self.assertEqual(entry.reviewed_by, self.admin)
        summary=finance_summary(timezone.localdate())
        self.assertEqual(summary['total'], Decimal('1234567'))

    def test_manager_cannot_review_another_branch_entry(self):
        occurred=timezone.make_aware(datetime.combine(timezone.localdate(),time(10,0)))
        entry=FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=500,
            person_name='مشتری',review_status='pending',recorded_by=self.consultant,
        )
        self.client.force_login(self.manager)
        response=self.client.post(f'/finance/entries/{entry.pk}/approve/')
        self.assertRedirects(response, '/finance/', fetch_redirect_response=False)
        entry.refresh_from_db()
        self.assertEqual(entry.review_status, 'pending')

    def test_expense_is_separate_from_income_and_net(self):
        occurred=timezone.make_aware(datetime.combine(timezone.localdate(),time(10,0)))
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=1000,
            entry_type='inc',review_status='approved',person_name='مشتری',
        )
        FinancialTransaction.objects.create(
            source='manual',branch=self.branch,occurred_at=occurred,amount=250,
            entry_type='exp',review_status='approved',person_name='فروشنده',
        )
        summary=finance_summary(timezone.localdate())
        self.assertEqual(summary['total'], Decimal('1000'))
        self.assertEqual(summary['expense_total'], Decimal('250'))
        self.assertEqual(summary['net_total'], Decimal('750'))

    def test_ai_analysis_flags_mismatch_without_changing_manual_amount(self):
        client=Mock()
        client.responses.create.return_value.output_text='''{
          "readable": true,
          "document_type": "pos_receipt",
          "detected_amount": "999000",
          "currency_unit": "rial",
          "detected_date": "1405/06/10",
          "tracking_number": "12345",
          "destination_card_last4": null,
          "payer_or_payee": null,
          "confidence": "high",
          "warnings": []
        }'''
        self.client.force_login(self.consultant)
        with patch.dict('os.environ',{'OPENAI_API_KEY':'test-key'},clear=False), \
             patch('core.ai.OpenAI',return_value=client):
            response=self.client.post('/finance/entry/',data=self.valid_payload())
        self.assertRedirects(response,'/finance/entry/',fetch_redirect_response=False)
        entry=FinancialTransaction.objects.get(source='manual')
        self.assertEqual(entry.amount,Decimal('1234567'))
        self.assertEqual(entry.analysis_status,'processed')
        self.assertFalse(entry.receipt_analysis['manual_amount_match'])
        self.assertEqual(entry.receipt_analysis['tracking_number'],'12345')
        self.assertIn('اختلاف',entry.receipt_analysis['warnings'][0])
        client.responses.create.assert_called_once()
