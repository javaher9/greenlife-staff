from datetime import time, timedelta
import json

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from core.animated_agent_operations import clinic_snapshot
from core.jalali import format_jalali
from core.models import Branch, ConsultationPlan, ConsultationPlanItem, DeviceBaseTariff, DeviceTypeSchedule, EmployeeProfile, FinancialTransaction, PatientCareNote, PatientDeviceProgram, PatientProfile, StaffNotification, TreatmentCatalogItem, VisitAppointment


class ClinicJourneyTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='مسیر آزمایشی')
        self.other = Branch.objects.create(name='شعبه دیگر آزمایشی')
        self.today = timezone.localdate()
        self.request = RequestFactory().get('/')
        self.request.user = self.staff('manager')

    def staff(self, role):
        user = User.objects.create_user('journey-' + role)
        EmployeeProfile.objects.update_or_create(user=user, defaults={'role': role, 'branch': self.branch})
        user.refresh_from_db()
        return user

    def visit(self, minute=0, branch=None, **fields):
        return VisitAppointment.objects.create(
            appointment_date=self.today, appointment_time=time(9, minute * 15), branch=branch or self.branch,
            full_name='نمونه مسیر', phone='09000000000', **fields,
        )

    def current(self, now=None):
        snapshot = clinic_snapshot(self.request, now or timezone.now())
        self.assertEqual([b['id'] for b in snapshot['branches']], [self.branch.pk])
        self.assertNotIn('09000000000', json.dumps(snapshot))
        return snapshot['branches'][0]

    def at(self, stage):
        branch = self.current()
        self.assertEqual([s['key'] for s in branch['stages'] if s['count']], [stage])
        return branch['events']

    def test_patient_moves_through_the_actual_staff_desks(self):
        secretary = self.staff('receptionist')
        doctor = self.staff('doctor')
        consultant = self.staff('consultant')
        appointment = self.visit()
        self.assertEqual(self.current(timezone.localtime().replace(hour=12))['stages'][0]['count'], 1)

        self.client.force_login(secretary)
        arrive = reverse('receptionist_appointment_status', args=[appointment.pk, 'arrived'])
        self.assertEqual(self.client.post(arrive).status_code, 302)
        self.assertEqual(self.at('scan')[-1]['source'], 'booked')
        appointment.refresh_from_db()
        first = appointment.reception_arrived_at
        self.client.post(arrive)
        appointment.refresh_from_db()
        self.assertEqual(appointment.reception_arrived_at, first)
        self.assertEqual(len(self.current()['events']), 1)

        self.client.post(reverse('scan_station'), dict(
            appointment_id=appointment.pk, operator_id=secretary.profile.pk, weight_kg='75', inbody_score='80',
            skeletal_muscle_kg='30', fat_kg='20', whr='0.8', visceral_fat='8',
        ))
        self.assertEqual(self.at('doctor')[-1]['source'], 'scan')

        self.client.force_login(doctor)
        PatientCareNote.objects.create(appointment=appointment, patient=PatientProfile.objects.get(phone=appointment.phone),
                                       author=doctor, body='یادداشت آزمایشی')
        self.client.post(reverse('doctor_dashboard'), {'appointment_id':appointment.pk, 'action':'send_to_consultant'})
        self.assertEqual(self.at('consultant')[-1]['source'], 'doctor')

        self.client.force_login(consultant)
        ConsultationPlan.objects.update_or_create(appointment=appointment, defaults={'status':'finalized', 'consultant':consultant})
        handoff = {'appointment_id':appointment.pk, 'action':'send_to_reception'}
        self.client.post(reverse('consultant_sales_outcomes'), handoff)
        self.assertEqual(self.at('payment')[-1]['source'], 'consultant')
        events = self.current()['events']
        self.client.post(reverse('consultant_sales_outcomes'), handoff)
        self.assertEqual(self.current()['events'], events)
        self.assertEqual([e['target'] for e in events], ['scan','doctor','consultant','payment'])

    def test_online_skips_scan_and_other_branches_do_not_leak(self):
        now = timezone.now()
        self.visit(status='arrived', visit_mode='online', reception_arrived_at=now)
        self.visit(branch=self.other, status='arrived', care_stage='payment')
        self.visit(1, status='cancelled')
        self.visit(2, status='no_show')
        result = self.current(now)
        self.assertEqual([s['count'] for s in result['stages']], [0,0,1,0,0])
        self.assertEqual([(e['source'], e['target']) for e in result['events']], [('booked','doctor')])
        self.assertEqual(result['no_shows_today'], 1)
        self.request.user.profile.role = 'internal_manager'
        self.request.user.profile.branch_id = None
        self.assertFalse(clinic_snapshot(self.request, now)['available'])

    def test_existing_visits_have_counts_without_invented_handoffs(self):
        now = timezone.localtime().replace(hour=12)
        self.visit(status='arrived')
        self.visit(1, status='arrived', care_stage='consultant', doctor_completed_at=now-timedelta(minutes=10))
        self.visit(2, status='completed', care_stage='closed')
        VisitAppointment.objects.create(branch=self.branch, appointment_date=self.today, appointment_time=time(18), full_name='نمونه مسیر', phone='09000000000')
        branch = self.current(now)
        self.assertEqual([s['count'] for s in branch['stages']], [0,1,0,1,0])
        self.assertEqual(branch['closed'], 1)
        self.assertEqual(branch['events'], [])

    def test_consultant_quote_edits_and_two_payment_paths(self):
        consultant = self.staff('consultant')
        receptionist = self.staff('receptionist')
        visit = self.visit(status='arrived', care_stage='consultant')
        plan = ConsultationPlan.objects.create(appointment=visit, consultant=consultant)
        originally = {'title': 'مرجع آزمایشی', 'quantity': 10}
        item = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', source='doctor', title='مرجع آزمایشی',
            quantity=10, unit_price_toman=500000, doctor_snapshot=originally,
        )
        self.client.force_login(consultant)
        desk = reverse('consultant_sales_outcomes')
        payload = {'appointment_id':visit.pk, 'action':'update_item', 'item_id':item.pk,
                   'quantity':20, 'included':'1', 'units_per_session':'1'}
        self.client.post(desk, payload)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 20)
        self.assertEqual(item.doctor_snapshot, originally)
        treatment = TreatmentCatalogItem.objects.create(category='lipolytic', branch=self.branch, name='آیتم آزمایشی')
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'add_item', 'kind':'lipolytic',
                                'title':treatment.name, 'quantity':1, 'unit_price_million':'5.5'})
        proposal = plan.items.get(source='consultant')
        self.assertEqual(proposal.unit_price_toman, 5_500_000)
        self.client.post(desk, dict(payload, included='0'))
        item.refresh_from_db()
        self.assertFalse(item.included)
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'finalize'})
        page = self.client.get(desk, {'appointment':visit.pk})
        self.assertContains(page, reverse('finance_entry') + f'?appointment={visit.pk}')
        handoff = {'appointment_id':visit.pk, 'action':'send_to_reception'}
        self.client.post(desk, handoff)
        self.client.post(desk, handoff)
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'payment_pending')
        receipt_alerts = StaffNotification.objects.filter(user=receptionist, notification_type='consultant_payment')
        self.assertEqual(receipt_alerts.count(), 1)
        self.assertIn('5.5 میلیون تومان', receipt_alerts.get().message)
        plan.status = 'paid'
        plan.save(update_fields=['status'])
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'update_item', 'item_id':proposal.pk,
                                'included':'1', 'quantity':10, 'unit_price_million':'999'})
        proposal.refresh_from_db()
        self.assertEqual(proposal.quantity, 1)
        self.assertEqual(proposal.unit_price_toman, 5_500_000)

    def test_package_cannot_fall_below_pending_or_approved_receipt(self):
        consultant = self.staff('consultant')
        visit = self.visit(status='arrived', care_stage='payment')
        plan = ConsultationPlan.objects.create(
            appointment=visit, consultant=consultant, status='payment_pending',
            subtotal_toman=5_500_000, final_amount_toman=5_500_000,
        )
        snapshot = {'title':'نمونه دستگاه', 'quantity':1}
        item = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', source='doctor', title='نمونه دستگاه',
            quantity=1, unit_price_toman=5_500_000, doctor_snapshot=snapshot,
        )
        receipt = FinancialTransaction.objects.create(
            source='manual', appointment=visit, branch=self.branch, entry_type='inc',
            amount=30_000_000, review_status='pending', occurred_at=timezone.now(),
        )
        self.client.force_login(consultant)
        desk = reverse('consultant_sales_outcomes')
        for status in ('pending', 'approved'):
            FinancialTransaction.objects.filter(pk=receipt.pk).update(review_status=status)
            self.client.post(desk, {
                'appointment_id':visit.pk, 'action':'update_item', 'item_id':item.pk,
                'included':'1', 'quantity':1, 'unit_price_million':'2',
            })
            self.client.post(desk, {
                'appointment_id':visit.pk, 'action':'finalize', 'discount_million':'3.5',
            })
            item.refresh_from_db()
            plan.refresh_from_db()
            self.assertEqual(item.unit_price_toman, 5_500_000)
            self.assertEqual(item.doctor_snapshot, snapshot)
            self.assertEqual(plan.final_amount_toman, 5_500_000)
        self.client.post(desk, {
            'appointment_id':visit.pk, 'action':'update_item', 'item_id':item.pk,
            'included':'1', 'quantity':1, 'unit_price_million':'4',
        })
        plan.refresh_from_db()
        receipt.refresh_from_db()
        self.assertEqual(plan.final_amount_toman, 4_000_000)
        self.assertEqual(receipt.amount, 30_000_000)

    def test_new_device_quote_snapshots_shared_base_and_preserves_older_package(self):
        consultant = self.staff('consultant')
        # A new quote must use the active device from the same dropdown as the doctor.
        define, _ = DeviceTypeSchedule.objects.update_or_create(
            code='DIF70', defaults={'name': 'DEFINE', 'price_unit': 'cup', 'is_active': True},
        )
        first = self.visit(status='arrived', care_stage='consultant')
        patient, _ = PatientProfile.objects.get_or_create(
            phone=first.phone, defaults={'full_name': first.full_name},
        )
        self.client.force_login(consultant)
        desk = reverse('consultant_sales_outcomes')
        DeviceBaseTariff.objects.update_or_create(pk=1, defaults={'price_toman': 6_000_000})
        PatientDeviceProgram.objects.create(appointment=first, patient=patient, device_name='EM')
        response = self.client.get(desk, {'appointment': first.pk})
        self.assertEqual(response.status_code, 200)
        original = ConsultationPlanItem.objects.get(plan__appointment=first, kind='device')
        self.assertEqual(original.unit_price_toman, 6_000_000)

        DeviceBaseTariff.objects.filter(pk=1).update(price_toman=7_000_000)
        second = self.visit(minute=1, status='arrived', care_stage='consultant')
        self.client.post(desk, {
            'appointment_id': second.pk, 'action': 'add_item', 'kind': 'device',
            'title': define.name, 'unit_price_million': '1',
            'quantity': 2, 'units_per_session': 3,
        })
        added = ConsultationPlanItem.objects.get(plan__appointment=second, kind='device')
        self.assertEqual(added.unit_price_toman, 14_000_000)
        self.assertEqual(added.line_total_toman, 84_000_000)
        self.assertEqual(added.plan.final_amount_toman, 84_000_000)
        self.client.get(desk, {'appointment': first.pk})
        original.refresh_from_db()
        self.assertEqual(original.unit_price_toman, 6_000_000)
        self.assertEqual(original.plan.final_amount_toman, 6_000_000)


    def test_part_paid_package_keeps_twenty_million_due_after_new_visit_tariff(self):
        consultant = self.staff('consultant')
        # A new quote must use the active device from the same dropdown as the doctor.
        define, _ = DeviceTypeSchedule.objects.update_or_create(
            code='DIF70', defaults={'name': 'DEFINE', 'price_unit': 'cup', 'is_active': True},
        )
        first = self.visit(status='arrived', care_stage='payment')
        plan = ConsultationPlan.objects.create(
            appointment=first, consultant=consultant, status='partial_paid',
            subtotal_toman=50_000_000, final_amount_toman=50_000_000,
        )
        item = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', title='DEFINE', quantity=5,
            unit_price_toman=10_000_000, catalog_tariff_toman=10_000_000,
        )
        receipt = FinancialTransaction.objects.create(
            source='manual', appointment=first, branch=self.branch, entry_type='inc',
            amount=300_000_000, review_status='approved', occurred_at=timezone.now(),
        )
        DeviceBaseTariff.objects.update_or_create(pk=1, defaults={'price_toman': 7_000_000})
        self.client.force_login(consultant)
        finance = self.client.get(reverse('finance_entry'), {'appointment': first.pk})
        self.assertEqual(finance.context['form'].initial['amount'], 200_000_000)
        desk = reverse('consultant_sales_outcomes')
        second = self.visit(minute=1, status='arrived', care_stage='consultant')
        self.assertEqual(second.phone, first.phone)
        self.client.post(desk, {'appointment_id': second.pk, 'action':'add_item',
                                'kind':'device', 'title':define.name, 'quantity':'1'})
        newer = ConsultationPlanItem.objects.get(plan__appointment=second)
        self.assertEqual(newer.unit_price_toman, 14_000_000)
        plan.refresh_from_db()
        item.refresh_from_db()
        receipt.refresh_from_db()
        self.assertEqual(plan.final_amount_toman, 50_000_000)
        self.assertEqual(item.unit_price_toman, 10_000_000)
        self.assertEqual(receipt.amount, 300_000_000)

    def test_only_proven_stale_unpaid_draft_requires_explicit_refresh(self):
        consultant = self.staff('consultant')
        visit = self.visit(status='arrived', care_stage='consultant')
        plan = ConsultationPlan.objects.create(
            appointment=visit, consultant=consultant, subtotal_toman=21_000_000,
            final_amount_toman=21_000_000,
        )
        inherited = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', title='DEFINE', unit_price_toman=12_000_000,
            catalog_tariff_toman=12_000_000,
        )
        negotiated = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', title='Cryo', unit_price_toman=5_000_000,
            catalog_tariff_toman=6_000_000,
        )
        legacy = ConsultationPlanItem.objects.create(
            plan=plan, kind='device', title='EM', unit_price_toman=4_000_000,
        )
        DeviceBaseTariff.objects.update_or_create(pk=1, defaults={'price_toman': 7_000_000})
        self.client.force_login(consultant)
        desk = reverse('consultant_sales_outcomes')
        response = self.client.get(desk, {'appointment': visit.pk})
        self.assertEqual([row.pk for row,_ in response.context['stale_tariffs']], [inherited.pk])
        self.assertEqual([row.pk for row,_ in response.context['untracked_tariffs']], [legacy.pk])
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'finalize'})
        plan.refresh_from_db()
        self.assertEqual(plan.status, 'draft')

        finance = self.client.post(reverse('finance_entry'), {
            'date':format_jalali(self.today), 'appointment':visit.pk, 'entry_type':'inc',
            'amount':'10000000', 'sale_reason':'device_package', 'sale_origin':'afsariyeh',
            'payment_method':'Cash', 'cash_currency':'IRR', 'person_name':visit.full_name,
        })
        self.assertRedirects(finance, reverse('finance_entry') + f'?appointment={visit.pk}',
                             fetch_redirect_response=False)
        self.assertFalse(FinancialTransaction.objects.filter(appointment=visit).exists())

        pending = FinancialTransaction.objects.create(
            source='manual', appointment=visit, branch=self.branch, entry_type='inc',
            amount=10_000_000, review_status='pending', occurred_at=timezone.now(),
        )
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'refresh_device_tariffs'})
        inherited.refresh_from_db()
        self.assertEqual(inherited.unit_price_toman, 12_000_000)
        pending.review_status='rejected'
        pending.save(update_fields=['review_status'])
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'refresh_device_tariffs'})
        for row in (inherited, negotiated, legacy):
            row.refresh_from_db()
        self.assertEqual(inherited.unit_price_toman, 14_000_000)
        self.assertEqual(inherited.catalog_tariff_toman, 14_000_000)
        self.assertEqual(negotiated.unit_price_toman, 5_000_000)
        self.assertEqual(legacy.unit_price_toman, 4_000_000)
        self.client.post(desk, {'appointment_id':visit.pk, 'action':'finalize'})
        plan.refresh_from_db()
        self.assertEqual(plan.status,'finalized')
        self.assertEqual(plan.final_amount_toman, 23_000_000)
