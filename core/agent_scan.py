"""Observe actionable queues independently of UI traffic. Never modify a lead."""
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from .agent_worklists import classified_leads
from .models import AgentOpportunity, AgentScanPulse, ReferralLead


@transaction.atomic
def scan_opportunities():
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '1s'")
            cursor.execute("SET LOCAL statement_timeout = '12s'")

    started = timezone.localtime()
    pulse, created = AgentScanPulse.objects.select_for_update().get_or_create(
        pk=1, defaults={'checked_at': started})
    # Multiple workers or a restart during cutover share a single observation.
    if not created and pulse.checked_at > started - timedelta(minutes=4):
        return

    candidates = classified_leads(ReferralLead.objects.all(), started).order_by()
    unseen = candidates.filter(agent_opportunity__isnull=True).values_list('pk', 'desk')
    batch = []
    for lead_id, desk in unseen.iterator(chunk_size=500):
        batch.append(AgentOpportunity(lead_id=lead_id, desk=desk, detected_at=started))
        if len(batch) == 500:
            AgentOpportunity.objects.bulk_create(batch, ignore_conflicts=True)
            batch.clear()
    if batch:
        AgentOpportunity.objects.bulk_create(batch, ignore_conflicts=True)

    # A continuously overdue promise must not become a new detection every 60 days.
    expired = AgentOpportunity.objects.filter(detected_at__lt=started - timedelta(days=60))
    if expired.exists():
        expired.exclude(lead_id__in=candidates.values('pk')).delete()

    pulse.checked_at = timezone.now()
    pulse.save(update_fields=['checked_at'])
