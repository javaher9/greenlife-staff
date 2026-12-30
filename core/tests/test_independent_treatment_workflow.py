"""Safety regression: true out-of-cycle proposals cannot fake clinical visits."""
from datetime import timedelta, time
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Branch, ConsultationPlan, DeviceBaseTariff, DeviceTypeSchedule, EmployeeProfile,
    IndependentTreatmentRequest, IndependentTreatmentItem, PatientProfile,
    ReferralLead, ReferralProfile, FinancialTransaction, ReferralSale, VisitAppointment,
)


class IndependentTreatmentWorkflowTests(TestCase):
    def setUp(self):
        self.branch=Branch.objects.create(name='Independent testing branch')
        self.other_branch=Branch.objects.create(name='Other independent branch')
        self.consultant=User.objects.create_user('independent-consultant',password='test')
        self.doctor=User.objects.create_user('independent-doctor',password='test')
        self.other=User.objects.create_user('independent-other',password='test')
        self.admin=User.objects.create_superuser('independent-admin','admin@example.test','test')
        for user,role,branch in (
            (self.consultant,'consultant',self.branch),
            (self.doctor,'doctor',self.branch),
            (self.other,'consultant',self.other_branch),
            (self.admin,'admin',self.branch),
        ):
            EmployeeProfile.objects.update_or_create(
                user=user,defaults={'role':role,'branch':branch,'is_active':True},
            )
        self.patient=PatientProfile.objects.create(
            full_name='بیمار مستقل تست',phone='09120004512',
            home_branch=self.branch,
        )
        # Independent services use the real shared branch tariff, never a
        # price invented by the test or accepted from the client.
        DeviceBaseTariff.objects.update_or_create(
            pk=1,defaults={'price_toman':Decimal('3000000')},
        )
        self.device=DeviceTypeSchedule.objects.create(
            code='IND-DEVICE-1',name='Independent Device A',is_active=True,
        )
        self.home=reverse('independent_treatment_home')

    def make_request(self):
        self.client.force_login(self.consultant)
        response=self.client.post(self.home,{'patient_id':str(self.patient.pk)})
        self.assertEqual(response.status_code,302)
        case=IndependentTreatmentRequest.objects.get(patient=self.patient)
        self.assertEqual(case.status,'draft')
        return case

    def add_device(self, case):
        response=self.client.post(reverse('independent_treatment_detail',args=[case.pk]),{
            'action':'add_item','kind':'device','title':self.device.name,
            'area':'شکم و پهلو','quantity':'3','units_per_session':'1',
        })
        self.assertEqual(response.status_code,302)
        self.assertEqual(case.items.count(),1)

    def test_existing_patient_creates_no_fake_visit(self):
        case=self.make_request()
        self.assertEqual(VisitAppointment.objects.count(),0)
        self.add_device(case)
        self.assertEqual(VisitAppointment.objects.count(),0)
        self.assertEqual(ConsultationPlan.objects.count(),0)

    def test_doctor_only_approval_then_book_real_visit(self):
        case=self.make_request()
        self.add_device(case)
        page=reverse('independent_treatment_detail',args=[case.pk])
        self.client.post(page,{'action':'submit','consultant_note':'مراجع درخواست بررسی دارد'})
        case.refresh_from_db()
        self.assertEqual(case.status,'pending_review')
        self.assertEqual(VisitAppointment.objects.count(),0)

        denied=self.client.post(page,{
            'action':'approve','medical_note':'ارزیابی بالینی انجام شد و منع شناخته‌شده ندارد.',
            'clinical_review_attested':'1',
        })
        self.assertEqual(denied.status_code,403)
        self.client.force_login(self.admin)
        denied_admin=self.client.post(page,{
            'action':'approve','medical_note':'مدیر اداری مجاز به تصمیم پزشکی نیست.',
            'clinical_review_attested':'1',
        })
        self.assertEqual(denied_admin.status_code,403)
        self.client.force_login(self.doctor)
        response=self.client.post(page,{
            'action':'approve','medical_note':'سوابق بررسی شد، مانع درمانی در ارزیابی فعلی مشخص نیست.',
            'clinical_review_attested':'1',
        })
        self.assertEqual(response.status_code,302)
        case.refresh_from_db()
        self.assertEqual(case.status,'approved')
        self.assertEqual(case.medical_reviewed_by,self.doctor)
        self.assertEqual(VisitAppointment.objects.count(),0)

        self.client.force_login(self.consultant)
        day=timezone.localdate()+timedelta(days=1)
        while day.weekday()==4:day+=timedelta(days=1)
        from core.staff_dates import format_staff_date
        bad=self.client.post(page,{'action':'schedule','appointment_date_local':'bad','appointment_date':day.isoformat(),'appointment_time':'09:15'})
        self.assertEqual(bad.status_code,302)
        self.assertEqual(VisitAppointment.objects.count(),0)
        response=self.client.post(page,{
            'action':'schedule','appointment_date_local':format_staff_date(day,self.branch.country.code),
            'appointment_time':'09:15',
        })
        self.assertEqual(response.status_code,302)
        case.refresh_from_db()
        self.assertEqual(case.status,'scheduled')
        appt=case.actual_appointment
        self.assertEqual(appt.appointment_date,day)
        self.assertEqual(appt.source,'independent')
        self.assertEqual(appt.status,'booked')
        self.assertEqual(appt.care_stage,'payment')
        self.assertIsNone(appt.doctor_completed_by_id)
        self.assertIsNone(appt.doctor_completed_at)
        self.assertEqual(ConsultationPlan.objects.filter(appointment=appt).count(),1)
        plan=appt.consultation_plan
        self.assertEqual(plan.status,'finalized')
        self.assertEqual(plan.items.count(),1)
        self.assertTrue(plan.final_amount_toman>0)
        self.assertFalse(plan.items.first().doctor_snapshot['is_doctor_visit'])
        self.assertEqual(self.client.post(page,{
            'action':'schedule','appointment_date':day.isoformat(),
            'appointment_time':'09:15',
        }).status_code,302)
        self.assertEqual(VisitAppointment.objects.count(),1)

        # A nonpaid independent proposal must not expose a ready device slot.
        calendar=self.client.get(reverse('device_booking_schedule'),{
            'appointment':appt.pk,
        })
        self.assertEqual(calendar.status_code,200)
        self.assertFalse(calendar.context['plan_ready'])

    def test_medical_approval_requires_real_attestation(self):
        case=self.make_request();self.add_device(case)
        page=reverse('independent_treatment_detail',args=[case.pk])
        self.client.post(page,{'action':'submit'})
        self.client.force_login(self.doctor)
        self.client.post(page,{'action':'approve','medical_note':'نظر پزشکی برای بیمار ثبت گردید.'})
        case.refresh_from_db()
        self.assertEqual(case.status,'pending_review')
        self.assertEqual(VisitAppointment.objects.count(),0)

    def test_other_consultant_cannot_view_or_change_case(self):
        case=self.make_request();self.add_device(case)
        self.client.force_login(self.other)
        response=self.client.get(reverse('independent_treatment_detail',args=[case.pk]))
        self.assertEqual(response.status_code,403)
        self.assertEqual(IndependentTreatmentItem.objects.count(),1)

    def test_patient360_and_consultant_have_entrypoints(self):
        case=self.make_request()
        p=self.client.get(reverse('patient_360',args=[self.patient.pk]))
        self.assertEqual(p.status_code,200)
        self.assertContains(p,'خدمات خارج از چرخه')
        self.assertContains(p,reverse('independent_treatment_detail',args=[case.pk]))
        consultant_page=self.client.get(reverse('consultant_sales_outcomes'))
        self.assertEqual(consultant_page.status_code,200)
        self.assertContains(consultant_page,reverse('independent_treatment_home'))

    def test_rejected_case_returned_to_consultant_without_visit(self):
        case=self.make_request();self.add_device(case)
        page=reverse('independent_treatment_detail',args=[case.pk])
        self.client.post(page,{'action':'submit'})
        self.client.force_login(self.doctor)
        response=self.client.post(page,{
            'action':'reject','medical_note':'بدون معاینه تکمیلی امکان تأیید درخواست درمان وجود ندارد.',
        })
        self.assertEqual(response.status_code,302)
        case.refresh_from_db()
        self.assertEqual(case.status,'rejected')
        self.assertFalse(VisitAppointment.objects.exists())

    def _existing_flower(self, *, booked=False, assigned=True):
        flower=User.objects.create_user('independent-flower',password='test')
        EmployeeProfile.objects.update_or_create(
            user=flower,defaults={'role':'call_center','branch':self.branch,'is_active':True},
        )
        source_user=User.objects.create_user('independent-source',password='test')
        source=ReferralProfile.objects.create(
            user=source_user,referral_code='IND-FLOWER-ATTR-1',
        )
        lead=ReferralLead.objects.create(
            referrer=source,phone=self.patient.phone,
            full_name=self.patient.full_name,
            first_appointment_by=flower if booked else None,
            assigned_to=flower.profile if assigned else None,
        )
        return flower,lead

    def _book_approved_case(self, case):
        self.client.force_login(self.consultant)
        self.add_device(case)
        page=reverse('independent_treatment_detail',args=[case.pk])
        self.client.post(page,{'action':'submit'})
        self.client.force_login(self.doctor)
        response=self.client.post(page,{
            'action':'approve',
            'medical_note':'ارزیابی بالینی مورد نیاز ثبت و شرایط بیمار بررسی شد.',
            'clinical_review_attested':'1',
        })
        self.assertEqual(response.status_code,302)
        self.client.force_login(self.consultant)
        day=timezone.localdate()+timedelta(days=1)
        while day.weekday()==4:day+=timedelta(days=1)
        response=self.client.post(page,{
            'action':'schedule','appointment_date':day.isoformat(),
            'appointment_time':'09:15',
        })
        self.assertEqual(response.status_code,302)
        case.refresh_from_db()
        self.assertEqual(case.status,'scheduled')
        return case.actual_appointment

    def test_existing_booked_flower_wins_over_different_assigned_flower(self):
        old_flower,lead=self._existing_flower(booked=True)
        other_flower=User.objects.create_user('independent-new-owner',password='test')
        EmployeeProfile.objects.update_or_create(
            user=other_flower,defaults={'role':'call_center','branch':self.branch,'is_active':True},
        )
        lead.assigned_to=other_flower.profile
        lead.save(update_fields=['assigned_to'])
        case=self.make_request()
        self.assertEqual(case.attributed_lead_id,lead.pk)
        self.assertEqual(case.call_center_owner_id,old_flower.pk)
        appt=self._book_approved_case(case)
        self.assertEqual(appt.lead_id,lead.pk)
        self.assertEqual(case.call_center_owner_id,old_flower.pk)
        self.assertNotEqual(case.call_center_owner_id,other_flower.pk)

    def test_assigned_only_flower_is_preserved_in_real_finance_and_sales(self):
        flower,lead=self._existing_flower(booked=False)
        case=self.make_request()
        self.assertEqual(case.attributed_lead_id,lead.pk)
        self.assertEqual(case.call_center_owner_id,flower.pk)
        appt=self._book_approved_case(case)
        self.assertEqual(appt.lead_id,lead.pk)
        self.assertIsNone(lead.first_appointment_by_id)
        # Real consultant financial entry, not a synthetic attribution mock:
        self.client.force_login(self.consultant)
        from core.jalali import format_jalali
        receipt=SimpleUploadedFile(
            'independent-test.gif',
            b'GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00ccc,'
            b'\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;',
            content_type='image/gif',
        )
        response=self.client.post(reverse('finance_entry'),{
            'date':format_jalali(timezone.localdate()),
            'entry_type':'inc','appointment':str(appt.pk),
            'person_name':self.patient.full_name,'amount':'1000000',
            'sale_reason':'device_package','sale_origin':'branch_walk_in',
            'payment_method':'Pos S','service':'پکیج دستگاه مستقل',
            'tracking_number':'FLOWER-REC-1',
            'terminal_or_payee':'نیاوران','description':'تست ثبت دریافت واقعی',
            'receipt_image':receipt,
        })
        self.assertEqual(response.status_code,302)
        tx=FinancialTransaction.objects.get(
            appointment=appt,tracking_number='FLOWER-REC-1',
        )
        self.assertEqual(tx.call_center_owner_id,flower.pk)
        self.assertEqual(tx.sale_origin,'branch_walk_in')
        self.assertNotEqual(tx.call_center_owner_id,self.consultant.pk)
        self.assertIsNone(ReferralSale.objects.filter(lead=lead).first())
        tx.review_status='approved'
        tx.save(update_fields=['review_status'])
        sale=ReferralSale.objects.get(lead=lead)
        self.assertEqual(sale.amount,Decimal('1000000'))
        self.assertEqual(sale.recorded_by_id,flower.pk)

    def test_no_prior_flower_never_credits_the_consultant(self):
        case=self.make_request()
        self.assertIsNone(case.attributed_lead_id)
        self.assertIsNone(case.call_center_owner_id)
        appt=self._book_approved_case(case)
        self.assertIsNone(appt.lead_id)
        # Finance UI still permits branch-direct payment without inventing a flower.
        self.client.force_login(self.consultant)
        response=self.client.get(
            reverse('independent_treatment_detail',args=[case.pk]),
        )
        self.assertContains(response,'هنوز گل مرتبط معتبری شناسایی نشده')
