"""Resolve an existing call-center flower for an out-of-cycle patient.

Only actual lead ownership counts. No inferred owner from the consultant,
payment recorder, or a patient's name; the first booking owner is immutable.
"""
from django.db.models import Q

from .models import ReferralLead, lead_phone_variants


def existing_flower_for_patient(patient):
    """Return (existing_lead, real_flower_user_id), or (None, None).

    Priority: an established first call-center appointment owner, then an
    assigned call-center operator. Multiple leads can have the same patient
    telephone; the first booked lead gets priority, and without a booking the
    most recent lead with a real assigned operator wins.
    """
    phones = lead_phone_variants(patient.phone)
    if not phones:
        return None, None
    leads = list(
        ReferralLead.objects.filter(
            Q(phone__in=phones) |
            Q(alternate_phone__in=phones) |
            Q(extra_phones__phone__in=phones)
        ).select_related(
            'first_appointment_by__profile', 'assigned_to__user',
        ).distinct().order_by('created_at', 'pk')
    )
    booked = [
        lead for lead in leads
        if lead.first_appointment_by_id
        and getattr(getattr(lead.first_appointment_by, 'profile', None), 'role', None) == 'call_center'
    ]
    if booked:
        lead = booked[0]
        return lead, lead.first_appointment_by_id
    assigned = [
        lead for lead in leads
        if lead.assigned_to_id and lead.assigned_to.role == 'call_center'
        and lead.assigned_to.user_id
    ]
    if assigned:
        lead = assigned[-1]
        return lead, lead.assigned_to.user_id
    return None, None
