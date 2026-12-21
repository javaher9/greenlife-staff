"""Receive explicit website callback requests and preserve acquisition credit."""
import logging
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone

from .agent_campaigns import TAG
from .lead_contacts import lock_numbers, valid_phone as contact_phone
from .lead_ingest_views import _normalize_valid_lead_phone, _source_profile
from .lead_routing import assign_external_lead
from .models import AgentIntake, DuplicateLeadError, LEAD_DUPLICATE_WINDOW, LeadContactPhone, ReferralLead

logger = logging.getLogger(__name__)


def valid_phone(raw):
    """Reuse Staff contact normalization and the website's mobile-only policy."""
    if len(str(raw or '')) > 30:
        return ''
    try:
        return _normalize_valid_lead_phone(contact_phone(raw))
    except ValidationError:
        return ''


def _history(phone):
    # Older imports can contain Persian/Arabic digits and separators even in
    # alternate contacts. Match the entire number, never just a suffix or name.
    gap = '[ ()+.\t\n\r-]*'
    classes = [f'[{a}{b}{c}]' for a, b, c in zip('0123456789', '۰۱۲۳۴۵۶۷۸۹', '٠١٢٣٤٥٦٧٨٩')]

    def digits(value):
        return gap.join(classes[int(d)] for d in value)

    if phone.startswith('09'):
        prefix = '|'.join(digits(p) for p in ('0', '98', '0098'))
        pattern = f'^{gap}({prefix})?{gap}{digits(phone[1:])}{gap}$'
    else:
        pattern = f'^{gap}{digits(phone[1:])}{gap}$'

    others = LeadContactPhone.objects.filter(phone__regex=pattern).values('lead_id')
    matches = ReferralLead.objects.filter(school_enrollment__isnull=True).filter(
        Q(phone__regex=pattern) | Q(alternate_phone__regex=pattern) | Q(pk__in=others))
    refused = Q(call_profile__do_not_contact=True) | Q(call_profile__data__followup_consent='no')
    return matches.aggregate(latest=Max('created_at'), refused=Count('pk', filter=refused))


@transaction.atomic
def capture(data, agent, label, *, source_url=''):
    """Called for a validated form and a server-selected agent, never for a page view."""
    phone = valid_phone(data.get('phone'))
    name = (data.get('full_name') or '').strip()
    service = (data.get('interested_service') or '').strip()
    if (not phone or not name or len(name) > 140 or len(service) > 160
            or not re.fullmatch(r'[a-z0-9-]{1,32}', agent or '')):
        return None
    if source_url and (agent != 'event' or source_url != TAG + 'event-20261218'):
        return None

    # Use the same transaction lock as ReferralLead.save and contact updates.
    # An older request may be eligible again, but is never a new acquisition.
    lock_numbers([phone])
    history = _history(phone)
    if history['refused'] or (history['latest'] and history['latest'] >= timezone.now() - LEAD_DUPLICATE_WINDOW):
        return None

    lead = ReferralLead(
        referrer=_source_profile('website'), full_name=name, phone=phone,
        interested_service=service, source='link', source_url=source_url or TAG + 'acq-' + agent,
        notes=f'[channel:website] درخواست تماس با ثبت فرم وب‌سایت | {label}',
    )
    lead.skip_new_lead_sms = True
    try:
        lead.save()
    except DuplicateLeadError:
        return None
    AgentIntake.objects.create(lead=lead, agent=agent, fresh=history['latest'] is None)

    # Roll back only a failed assignment (including its internal notification).
    # Unassigned leads are retried by the regular call-center queue worker.
    try:
        with transaction.atomic():
            assign_external_lead(lead, 'website')
    except Exception as exc:
        logger.warning('Agent callback queued after routing error (%s)', type(exc).__name__)
        lead.refresh_from_db()
    return lead
