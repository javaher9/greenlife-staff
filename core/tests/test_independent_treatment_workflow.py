"""Safety regression: true out-of-cycle proposals cannot fake clinical visits."""
from datetime import timedelta, time

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Branch, ConsultationPlan, DeviceTypeSchedule, EmployeeProfile,
    IndependentTreatmentRequest, IndependentTreatmentItem, PatientProfile,
    VisitAppointment,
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
        response=self.client.post(page,{
            'action':'schedule','appointment_date':day.isoformat(),
            'appointment_time':'09:15',
        })
        self.assertEqual(response.status_code,302)
        case.refresh_from_db()
        self.assertEqual(case.status,'scheduled')
        appt=case.actual_appointment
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
