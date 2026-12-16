"""Recorded milestones for leads attributed to a single source in the executive room."""
from django.db.models import CharField, Count, Exists, Min, OuterRef, Q
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce
from django.urls import reverse

from .all_leads_views import HAS_BOOKING
from .call_center_identity import call_center_display_name
from .call_plaque_models import LeadCallSession
from .models import FinancialTransaction, LeadFollowUpLog
from .sales_target_views import _deposit_filter


def recorded_contact():
    history = LeadFollowUpLog.objects.filter(lead_id=OuterRef('pk')).filter(
        Q(action='attempt') | ~Q(result=''))
    final = LeadCallSession.objects.filter(lead_id=OuterRef('pk'), state='final')
    return Q(status='contacted') | ~Q(contact_result='') | Q(Exists(history)) | Q(Exists(final))


def awaiting_first_call():
    return (Q(status='new', assigned_to__isnull=False) & ~recorded_contact() & ~HAS_BOOKING
            & ~Q(call_profile__do_not_contact=True))


def flower_waits(leads, staff, now):
    waiting = leads.filter(awaiting_first_call(), assigned_to_id__in=staff.values('pk'))
    groups = waiting.order_by().values('assigned_to_id').annotate(
        size=Count('pk'), oldest=Min(Coalesce('assigned_at', 'created_at')))
    return {g['assigned_to_id']: {
        'count': g['size'], 'oldestMinutes': max(0, int((now - g['oldest']).total_seconds() // 60)),
    } for g in groups}


def receipt_leads(status):
    # A direct receipt retains its original lead ID when later linked at reception.
    return (FinancialTransaction.objects.filter(source='manual', entry_type='inc', review_status=status)
            .filter(_deposit_filter()).order_by().annotate(origin=Coalesce(
                Cast(KeyTextTransform('lead_id', 'raw_data'), CharField()),
                Cast('appointment__lead_id', CharField()))).filter(origin__isnull=False).values('origin'))


def source_journey(leads, *, since, before, finance):
    if since is not None:
        leads = leads.filter(created_at__gte=since)
    leads = leads.annotate(contact=recorded_contact(), has_booking=HAS_BOOKING)
    counts = dict(total=Count('pk'), assigned=Count('assigned_to_id'),
                  waiting=Count('pk', filter=awaiting_first_call()),
                  contacted=Count('pk', filter=Q(contact=True)), booked=Count('pk', filter=Q(has_booking=True)))
    if finance:
        leads = leads.alias(lead_key=Cast('pk', CharField())).annotate(
            has_approved=Q(lead_key__in=receipt_leads('approved')),
            has_pending=Q(lead_key__in=receipt_leads('pending')),
        )
        counts.update(approved=Count('pk', filter=Q(has_approved=True)),
                      pending=Count('pk', filter=Q(has_pending=True)))
    totals = leads.aggregate(**counts)
    if before:
        leads = leads.filter(pk__lt=before)
    page_size = 12
    page = list(leads.select_related('assigned_to__user').order_by('-pk')[:page_size + 1])
    rows = [{
        'name': lead.full_name, 'flower': call_center_display_name(lead.assigned_to) or 'بدون مسئول',
        'contact': lead.contact, 'booked': lead.has_booking,
        'url': reverse('referral_lead_manage', args=[lead.pk]),
        **({'approved': lead.has_approved, 'pending': lead.has_pending} if finance else {}),
    } for lead in page[:page_size]]
    return {'totals': totals, 'rows': rows,
            'next': page[page_size - 1].pk if len(page) > page_size else None}
