from datetime import time
from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.farsicom_import import COLUMNS, SourceRow, apply_review, parse_source, preview, seal
from core.models import (
    AuditLog, Branch, FinancialTransaction, LeadContactPhone, PatientProfile, ReferralLead,
    ReferralProfile, SmsMessageLog, VisitAppointment,
)
from core.patient_360_views import _hydrate_from_siblings


class FarsicomPurchaseTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('pilot-admin', password='test-only')
        self.source = ReferralProfile.objects.create(user=self.admin, referral_code='PILOT-TEST')
        self.branch = Branch.objects.create(name='شعبه نمونه')
        self.row = SourceRow(1, '00021', 'نام آزمایشی', 'UNIT-0003', '09120000123', '12345678')
        self.url = reverse('admin:core_farsicom_pilot')

    def receipt(self, name=None):
        return FinancialTransaction.objects.create(
            source='crm', patient_ref=self.row.code, person_name=name or self.row.name, entry_type='inc',
            occurred_at=timezone.now(), amount=150, branch=self.branch, review_status='approved',
        )

    def patient(self, **changes):
        fields = {'full_name': self.row.name, 'phone': self.row.phone}
        return PatientProfile.objects.create(**{**fields, **changes})

    def lead(self, **changes):
        args = {'referrer': self.source, 'full_name': self.row.name, 'phone': self.row.phone}
        return ReferralLead.objects.create(**{**args, **changes})

    def execute(self, reviewed=None):
        decisions = reviewed or preview([self.row])
        expected = [[d.action, seal(d)] for d in decisions]
        return apply_review([self.row], expected, actor=self.admin, batch='unit-digest')[0]

    def test_finance_only_creates_one_profile_without_contact_or_finance_events(self):
        self.receipt()
        approved = self.execute()
        self.assertEqual(approved.action, 'created')
        patient = PatientProfile.objects.get()
        self.assertEqual((patient.crm_id, patient.case_number, patient.home_branch, patient.farsicom_status),
                         ('00021', 'UNIT-0003', self.branch, 'won'))
        self.assertFalse(patient.landline)
        self.assertFalse(patient.email)
        self.assertEqual(self.execute().action, 'unchanged')
        self.assertEqual(AuditLog.objects.filter(action='farsicom_purchase').count(), 1)
        self.assertFalse(ReferralLead.objects.exists())
        self.assertEqual(FinancialTransaction.objects.count(), 1)
        self.assertFalse(VisitAppointment.objects.exists())
        self.assertFalse(SmsMessageLog.objects.exists())

    def test_existing_profile_fills_blanks_only_preserves_legacy_phone_and_credit(self):
        existing = self.patient(phone='+98'+self.row.phone[1:], crm_id=self.row.code, email='old@example.test',
                                address_summary='نشانی موجود', landline='02112345678')
        lead = self.lead()
        self.assertEqual(self.execute().action, 'updated')
        existing.refresh_from_db()
        self.assertEqual([existing.phone, existing.email, existing.address_summary, existing.landline],
                         ['+98'+self.row.phone[1:], 'old@example.test', 'نشانی موجود', '02112345678'])
        self.assertEqual(PatientProfile.objects.count(), 1)
        lead.refresh_from_db()
        self.assertEqual(lead.status, 'new')

    def test_multiple_leads_including_alternate_are_held_even_with_finance(self):
        self.lead()
        other = self.lead(phone='09120000456')
        LeadContactPhone.objects.create(lead=other, phone='+98'+self.row.phone[1:])
        self.receipt()
        self.assertEqual(self.execute().action, 'review')
        self.assertFalse(PatientProfile.objects.exists())

    def test_code_mobile_split_and_conflicting_finance_do_not_link(self):
        self.patient()
        self.patient(phone='09120000456', crm_id=self.row.code)
        self.assertEqual(self.execute().action, 'review')
        PatientProfile.objects.all().delete()
        self.receipt(name='فرد دیگر')
        self.assertEqual(self.execute().action, 'review')
        self.assertFalse(PatientProfile.objects.exists())

    def test_namesake_with_another_phone_cannot_create_a_second_patient(self):
        existing = self.patient(phone='09120000456')
        self.receipt()
        result = self.execute()
        self.assertEqual(result.action, 'review')
        self.assertIn('نام کامل', result.reason)
        self.assertEqual(list(PatientProfile.objects.values_list('pk', flat=True)), [existing.pk])
        existing.delete()
        self.lead(phone='09120000456')
        self.assertEqual(self.execute().action, 'review')
        self.assertFalse(PatientProfile.objects.exists())

    def test_needs_real_corroboration_then_real_visit_is_recognized(self):
        self.assertEqual(self.execute().action, 'review')
        lead = self.lead()
        self.assertEqual(self.execute().action, 'review')
        VisitAppointment.objects.create(lead=lead, phone=self.row.phone, full_name=self.row.name,
                                        branch=self.branch, appointment_date=timezone.localdate(),
                                        appointment_time=time(10), status='arrived')
        self.assertEqual(self.execute().action, 'created')

    def test_changed_preview_never_creates_or_converts_newly_eligible_record(self):
        held = preview([self.row])
        self.receipt()
        self.assertEqual(self.execute(held).action, 'review')
        ready = preview([self.row])
        self.patient(full_name='مالک دیگر')
        self.assertEqual(self.execute(ready).action, 'review')
        self.assertFalse(PatientProfile.objects.filter(farsicom_status='won').exists())

    def test_archived_code_is_not_copied_to_similar_mobile(self):
        old = self.patient(crm_id=self.row.code, farsicom_status='won')
        other = self.patient(phone='+98'+self.row.phone[1:])
        _hydrate_from_siblings(other, [old, other])
        other.refresh_from_db()
        self.assertFalse(other.crm_id)

    def test_input_formats_leading_zero_and_duplicate_validation(self):
        data = [list(COLUMNS), [self.row.code, self.row.name, self.row.case, self.row.phone, self.row.landline]]
        as_tsv = '\n'.join('\t'.join(r) for r in data)
        self.assertEqual(parse_source(as_tsv.encode(), pasted=True), [self.row])
        with self.assertRaises(ValueError):
            parse_source((as_tsv+'\n'+'\t'.join(data[1])).encode(), pasted=True)
        ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        ws = ET.Element('worksheet', xmlns=ns)
        sheet = ET.SubElement(ws, 'sheetData')
        for ri, values in enumerate(data, 1):
            row = ET.SubElement(sheet, 'row', r=str(ri))
            for ci,v in enumerate(values):
                cell = ET.SubElement(row, 'c', r=f'{chr(65+ci)}{ri}', t='inlineStr')
                ET.SubElement(ET.SubElement(cell, 'is'), 't').text = v
        stream = BytesIO()
        with ZipFile(stream, 'w') as book:
            book.writestr('xl/worksheets/sheet1.xml', ET.tostring(ws, encoding='utf-8'))
        self.assertEqual(parse_source(stream.getvalue()), [self.row])

    def test_private_browser_preview_apply_repeat_and_redacted_audit(self):
        self.receipt()
        user = User.objects.create_user('pilot-staff', is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_login(self.admin)
        paste = '\n'.join(('\t'.join(COLUMNS), '\t'.join([self.row.code, self.row.name, self.row.case,
                                                             self.row.phone, self.row.landline])))
        resp = self.client.post(self.url, {'pilot_rows': paste})
        token = resp.context['token']
        self.assertFalse(PatientProfile.objects.exists())
        resp = self.client.post(self.url, {'action':'apply', 'token':token})
        self.assertContains(resp, 'ایجاد شد')
        self.assertContains(self.client.post(self.url, {'action':'apply', 'token':token}), 'قبلاً ثبت شده')
        self.assertNotIn(self.row.phone, str(list(AuditLog.objects.values_list('metadata',flat=True))))
        self.assertContains(self.client.get(reverse('patient_360',args=[PatientProfile.objects.get().pk])),
                            'مشتری با خرید قبلی')
