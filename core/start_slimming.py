"""Versioned intake for the Tehran NEW lead pilot, not the legacy webhook."""
import json
import logging
import re
from urllib.parse import urlparse

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse

from .agent_intake import valid_phone
from .lead_contacts import lock_numbers
from .lead_ingest_views import _source_profile, _utm_from_url
from .lead_routing import assign_external_lead
from .models import DuplicateLeadError, LeadContactPhone, PatientProfile, ReferralLead, StartSlimmingIntake, VisitAppointment

FORM_ID = 'greenlife-start-slimming-v2'
BRANCHES = {'niavaran': 'نیاوران', 'pounak': 'پونک'}
UTM_KEYS = ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term')
logger = logging.getLogger(__name__)


def _text(data, key, limit):
    value = data.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ''


def _page(value):
    try:
        parsed = urlparse(value)
        if parsed.scheme == 'https' and parsed.hostname in ('greenlifeclinics.com', 'www.greenlifeclinics.com'):
            return value
    except ValueError:
        pass
    return ''


def _history_pattern(phone):
    # Whole number, including legacy Persian/Arabic digits and punctuation.
    gap = r'[ ()+.\t\n\r-]*'
    classes = [f'[{a}{b}{c}]' for a, b, c in zip('0123456789', '۰۱۲۳۴۵۶۷۸۹', '٠١٢٣٤٥٦٧٨٩')]
    def digits(value):
        return gap.join(classes[int(d)] for d in value)
    prefix = '|'.join(digits(p) for p in ('0', '98', '0098'))
    return f'^{gap}({prefix})?{gap}{digits(phone[1:])}{gap}$'


def _has_history(phone):
    pattern = _history_pattern(phone)
    return (
        ReferralLead.objects.filter(Q(phone__regex=pattern) | Q(alternate_phone__regex=pattern)).exists()
        or LeadContactPhone.objects.filter(phone__regex=pattern).exists()
        or PatientProfile.objects.filter(phone__regex=pattern).exists()
        or VisitAppointment.objects.filter(phone__regex=pattern).exists()
    )


def _error(code, status=400):
    return JsonResponse({'ok': False, 'error': code}, status=status)


def _receipt_response(receipt, duplicate=False):
    return JsonResponse({
        'ok': True, 'lead_id': receipt.lead_id, 'duplicate': duplicate,
        'assigned': receipt.lead.assigned_to_id is not None,
    }, status=200 if duplicate else 201)


def ingest(data):
    phone = valid_phone(_text(data, 'mobile', 30))
    branch = _text(data, 'branch', 20)
    external_id = _text(data, 'external_id', 81)
    name = _text(data, 'name', 140)
    if not re.fullmatch(r'09[0-9]{9}', phone or ''):
        return _error('valid_phone_required')
    if branch not in BRANCHES:
        return _error('invalid_branch')
    if data.get('contact_consent') is not True:
        return _error('contact_consent_required')
    if not re.fullmatch(r'[A-Za-z0-9-]{10,80}', external_id):
        return _error('invalid_external_id')
    if not name:
        return _error('name_required')
    page = _page(_text(data, 'page_url', 500))
    utm = _utm_from_url(page)
    attribution = {key: _text(data, key, 120) or utm.get(key, '') for key in UTM_KEYS}
    attribution['campaign_id'] = 'start-slimming-tehran'
    attribution['source'] = 'website'
    attribution['page_url'] = page
    attribution['landing_page'] = _page(_text(data, 'landing_page', 500))
    attribution['cta_label'] = _text(data, 'cta_label', 180)
    attribution['form_id'] = FORM_ID
    service = 'مشاوره لاغری'
    notes = f'[channel:website] [campaign:start-slimming-tehran]\nشعبه منتخب: {BRANCHES[branch]} | رضایت تماس: بله\n[attribution]' + json.dumps(attribution, ensure_ascii=False)
    try:
        with transaction.atomic():
            lock_numbers([phone])
            existing = StartSlimmingIntake.objects.select_related('lead').filter(external_id=external_id).first()
            if existing:
                if existing.lead.phone == phone and existing.branch == branch:
                    return _receipt_response(existing, duplicate=True)
                return _error('request_conflict', 409)
            if _has_history(phone):
                # No old lead identifier, reactivation, notification or mutation.
                return _error('request_conflict', 409)
            lead = ReferralLead(referrer=_source_profile('website'), full_name=name, phone=phone,
                                interested_service=service, source='link', source_url=page, notes=notes)
            lead.skip_new_lead_sms = True
            lead.save()
            receipt = StartSlimmingIntake.objects.create(
                lead=lead, external_id=external_id, branch=branch, attribution=attribution,
                contact_consent=True,
            )
            try:
                with transaction.atomic():
                    assign_external_lead(lead, 'website')
            except Exception as exc:
                logger.warning('Start slimming request queued after routing error (%s)', type(exc).__name__)
            lead.refresh_from_db()
            return _receipt_response(receipt)
    except DuplicateLeadError:
        return _error('request_conflict', 409)
    except IntegrityError:
        # External-ID collision racing another phone: rollback the losing lead.
        if StartSlimmingIntake.objects.filter(external_id=external_id).exists():
            return _error('request_conflict', 409)
        raise
