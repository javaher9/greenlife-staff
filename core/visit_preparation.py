"""Readiness is derived from exact visit data; no intake data is copied."""
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from intake.models import IntakeInvitation
from .models import BodyAnalysisRecord, VisitAppointment, VisitPreparation


@dataclass(frozen=True)
class Readiness:
    state: str = 'legacy'
    intake_at: object = None
    waiver_reason: str = ''

    @property
    def routine_ready(self):
        return self.state in ('legacy', 'ready', 'waived')


def enroll_new_arrival(appointment, patient, *, actor, arrived_at):
    """Called under the receptionist's existing appointment row lock."""
    if (
        appointment.reception_arrived_at is not None
        or appointment.visit_mode != 'in_person'
        or appointment.appointment_date != timezone.localdate()
        or appointment.branch_id not in getattr(settings, 'CLINICAL_VISIT_PREP_BRANCH_IDS', ())
    ):
        return
    VisitPreparation.objects.get_or_create(
        appointment=appointment,
        defaults={'canonical_patient': patient, 'enrolled_at': arrived_at, 'enrolled_by': actor},
    )


def readiness_for(appointments):
    by_id = {visit.pk: visit for visit in appointments if visit.pk}
    result = {pk: Readiness() for pk in by_id}
    preparations = {
        item.appointment_id: item
        for item in VisitPreparation.objects.filter(appointment_id__in=by_id)
    }
    if not preparations:
        return result
    completed = dict(
        IntakeInvitation.objects.filter(
            appointment_id__in=preparations, completed_at__isnull=False,
        ).values_list('appointment_id', 'completed_at')
    )
    candidates = {
        pk: prep for pk, prep in preparations.items()
        if pk in completed and prep.canonical_patient_id
    }
    exact_scanned = set()
    if candidates:
        patient_ids = {prep.canonical_patient_id for prep in candidates.values()}
        for patient_id, measured_at, measurement in BodyAnalysisRecord.objects.filter(
            patient_id__in=patient_ids, measurements__scan_appointment_id__in=list(candidates),
        ).values_list('patient_id', 'recorded_at', 'measurements'):
            if not isinstance(measurement, dict):
                continue
            appointment_id = measurement.get('scan_appointment_id')
            branch_id = measurement.get('scan_branch_id')
            if type(appointment_id) is not int or type(branch_id) is not int:
                continue
            prep = candidates.get(appointment_id)
            if (
                prep and patient_id == prep.canonical_patient_id
                and branch_id == by_id[appointment_id].branch_id
                and measured_at >= max(prep.enrolled_at, completed[appointment_id])
            ):
                exact_scanned.add(appointment_id)
    for pk, prep in preparations.items():
        intake_at = completed.get(pk)
        if pk in exact_scanned:
            result[pk] = Readiness('ready', intake_at)
        elif prep.waived_at and prep.waiver_reason in VisitPreparation.Waiver.values:
            result[pk] = Readiness('waived', intake_at, prep.get_waiver_reason_display())
        else:
            result[pk] = Readiness('scan_pending' if intake_at else 'intake_pending', intake_at)
    return result


def record_waiver(appointment, *, doctor, reason):
    profile = getattr(doctor, 'profile', None)
    if not (
        doctor.is_active and profile and profile.is_active and profile.role == 'doctor'
        and profile.branch_id and profile.branch_id == appointment.branch_id
    ):
        raise PermissionDenied('ثبت استثنا فقط برای پزشک فعال همان شعبه مجاز است.')
    if reason not in VisitPreparation.Waiver.values:
        raise ValidationError('دلیل استثنا را از فهرست انتخاب کنید.')
    with transaction.atomic():
        current = VisitAppointment.objects.select_for_update().filter(
            pk=appointment.pk, branch_id=profile.branch_id, status='arrived',
            care_stage='doctor', appointment_date=timezone.localdate(),
        ).first()
        if not current:
            raise ValidationError('ویزیت پذیرش‌شدهٔ امروز پیدا نشد.')
        prep = VisitPreparation.objects.filter(appointment=current).first()
        if not prep or prep.waived_at:
            raise ValidationError('برای این ویزیت استثنای جدید قابل ثبت نیست.')
        readiness = readiness_for([current])[current.pk]
        if readiness.routine_ready:
            raise ValidationError('پرونده برای ویزیت آماده است و به استثنا نیاز ندارد.')
        if not readiness.intake_at and reason != VisitPreparation.Waiver.URGENT:
            raise ValidationError('ابتدا فرم اولیه تکمیل شود؛ برای رسیدگی فوری استثنای فوری را ثبت کنید.')
        prep.waiver_reason = reason
        prep.waived_at = timezone.now()
        prep.waived_by = doctor
        prep.save(update_fields=['waiver_reason', 'waived_at', 'waived_by'])
