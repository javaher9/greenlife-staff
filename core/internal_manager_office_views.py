"""Operational notebook for the internal-manager role.

This is intentionally separate from the owner's executive workspace. The
notebook is a read-only launcher plus a bounded summary of already-authorized
work records. All editing stays in the existing task/meeting/management views.
"""
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import MeetingActionItem, StaffNotification, Task


def can_open_office(request):
    user = request.user
    profile = getattr(user, 'profile', None)
    return bool(
        user.is_authenticated
        and user.is_active
        and not user.is_superuser
        and (user.username or '').lower() not in settings.EXECUTIVE_USERNAMES
        and profile
        and profile.is_active
        and profile.role == 'internal_manager'
        and profile.preferred_theme == 'light'
        and not request.session.get('impersonator_user_id')
    )


@never_cache
@login_required
@require_GET
def office(request):
    user = request.user
    if not can_open_office(request):
        raise PermissionDenied('دسترسی به دفتر مدیریت داخلی مجاز نیست.')

    today = timezone.localdate()

    # Tasks are the same records available in “کارهای من”. Never pull the
    # owner's own tasks, notes, payments, salary, or executive-office context.
    my_tasks = Task.objects.filter(assigned_to=user).exclude(status='done')
    task_counts = my_tasks.aggregate(
        open=Count('pk'),
        today=Count('pk', filter=Q(due_date=today)),
        overdue=Count('pk', filter=Q(due_date__lt=today)),
    )
    important_tasks = list(
        my_tasks.annotate(
            urgency=Case(
                When(due_date__lt=today, then=Value(0)),
                When(due_date=today, then=Value(1)),
                When(priority='high', then=Value(2)),
                default=Value(3),
                output_field=IntegerField(),
            ),
        ).order_by('urgency', F('due_date').asc(nulls_last=True), 'pk')[:5]
    )

    # Matches the existing meeting dashboard's manager scope; no new
    # cross-role access. Limit rows and avoid loading descriptions or notes.
    active_actions = MeetingActionItem.objects.exclude(status='done')
    meeting_counts = active_actions.aggregate(
        open=Count('pk'),
        awaiting=Count('pk', filter=Q(status='awaiting_approval')),
        overdue=Count('pk', filter=Q(due_date__lt=today)),
    )
    meeting_items = list(
        active_actions.filter(Q(status='awaiting_approval') | Q(due_date__lte=today))
        .select_related('meeting', 'assigned_to')
        .annotate(
            urgency=Case(
                When(status='awaiting_approval', then=Value(0)),
                When(due_date__lt=today, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
        ).order_by('urgency', F('due_date').asc(nulls_last=True), 'pk')[:5]
    )

    return render(request, 'core/internal_manager_office.html', {
        'today': today,
        'task_counts': task_counts,
        'important_tasks': important_tasks,
        'meeting_counts': meeting_counts,
        'meeting_items': meeting_items,
        'unread_notifications': StaffNotification.objects.filter(user=user, is_read=False).count(),
    })
