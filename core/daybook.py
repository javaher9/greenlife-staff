"""Read-only projections for the executive's daily dashboard.

The only writer is capture_night(), called off the request path. Do not copy
patient, receipt, lead or raw report content into a projection or snapshot.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import connection, transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate, TruncHour
from django.utils import timezone

from .call_center_identity import call_center_display_name
from .device_booking_models import DeviceSessionBooking
from .finance_payment_methods import canonical_payment_method, PAYMENT_LABELS
from .jalali import LATIN_DIGITS, format_jalali
from .crm_income_archive import archived_income_q
from .models import (
    Attendance, Branch, DailyReport, DeviceIssue, EmployeeProfile, ExecutiveDigest,
    FinancialTransaction, InternalRequest, LeadFollowUpLog, LeaveRequest,
    MeetingActionItem, ReferralLead, Task, VisitAppointment,
)
from .operations import shift_rule

DAY = timedelta(days=1)
UNIT = Decimal(10_000_000)
VISITED = ('arrived', 'completed')
TOPICS = {
    'اسکن و آنالیز': ('اسکن', 'آنالیز'), 'دستگاه': ('دستگاه', 'انجام رد', 'کرایو', 'دیفاین', 'انجام em'),
    'مالی': ('مالی', 'پرداخت', 'درآمد', 'واریز'), 'حسابداری': ('حسابداری', 'بیمه', 'بایگانی'),
    'پذیرش': ('پذیرش', 'تشکیل پرونده'), 'مشاوره': ('مشاور',), 'رژیم': ('رژیم',),
    'فروش': ('فروش',), 'تماس': ('تماس',), 'پیگیری': ('پیگیری', 'پی گیری'),
    'رزرو': ('نوبت', 'رزرو'), 'لید': ('لید',), 'تولید محتوا': ('استوری', 'ویدیو', 'کپشن', 'پست '),
    'دایرکت': ('دایرکت',), 'تبلیغات': ('تبلیغ',), 'جلسه': ('جلسه',), 'تعمیرات': ('تعمیر', 'خرابی'),
}


def _start(d):
    return timezone.make_aware(datetime.combine(d, time.min))


def _groups(qs, *keys):
    return qs.order_by().values(*keys).annotate(n=Count('pk'))


def _numbers(qs, key):
    return {r[key]: r['n'] for r in _groups(qs, key)}


def _summarize(reports):
    # Closed vocabulary only. Free text can contain names, phones and instructions.
    texts, topics, pending, failed = [], [], 0, 0
    for report in reports:
        raw = (report.text or report.transcript or '').strip()
        if report.audio and not report.transcript:
            if report.process_status == 'failed':
                failed += 1
            else:
                pending += 1
        if raw:
            texts.append(raw.translate(LATIN_DIGITS).replace('ي', 'ی').replace('ك', 'ک').replace('\u200c', ' ').lower())
    for topic, hints in TOPICS.items():
        if any(h in t for t in texts for h in hints):
            topics.append(topic)
    # Only unambiguous declarations, never add up repeated daily totals.
    def claim(pattern):
        found = [int(n) for t in texts for n in re.findall(pattern, t)]
        return found[0] if len(found) == 1 else None
    calls = claim(r'(?<![\d:])([0-9]{1,3})\s*(?:تا\s*)?تماس\b(?!\s*(?:موفق|ناموفق|بی پاسخ))')
    booked = claim(r'(?<![\d:])([0-9]{1,3})\s*(?:تا\s*)?نوبت\s*(?:برای روزهای آینده\s*)?(?:رزرو|ثبت)\s*کردم')
    if booked is None and len(texts) == 1 and re.search(r'نوبتی (?:ثبت نشد|نداشتم)', texts[0]):
        booked = 0
    if pending:
        topics.append('صوت دریافت شد، در صف پردازش')
    if failed:
        topics.append('خطای پردازش صوت')
    return dict(topics='، '.join(topics) or ('شرح کلی' if texts else 'بدون متن'),
                calls=calls, claimed=booked, audio=pending)


def _doctor(profile, received, leave, day, now):
    if received:
        return 'sent'
    if leave:
        return 'exempt'
    rule = shift_rule(profile.user, day)
    if rule['is_off'] or not rule['report_required']:
        return 'exempt'
    if (not profile.start_date or rule['source'] not in ('personal', 'employee_weekly', 'group')
            or not rule['start'] or not rule['end']):
        return 'unknown'
    # Daily reports are keyed by calendar day and evaluated the next day by
    # process_nightly_staff. Never infer a missed deadline at clock-out.
    if rule['end'] <= rule['start']:
        return 'unknown'  # no unambiguous post-midnight report attribution
    return 'open' if now < _start(day + DAY) else 'missing'


def _people(day, now, result, branch):
    profiles = list(EmployeeProfile.objects.filter(
        is_active=True, user__is_active=True,
    ).filter(Q(start_date__isnull=True) | Q(start_date__lte=day)).select_related(
        'user', 'branch', 'shift_group__default_shift').order_by('branch__name', 'user_id'))
    staff = {p.user_id: p for p in profiles if p.role not in ('referrer', 'scan_station')}
    result['referrers'] = sum(p.role == 'referrer' for p in profiles)
    leave = set(LeaveRequest.objects.filter(
        user_id__in=staff, status='approved', start_date__lte=day, end_date__gte=day
    ).values_list('user_id', flat=True))
    records = {r.user_id: r for r in Attendance.objects.filter(
        date=day, user_id__in=staff, check_in__isnull=False)}
    reports = defaultdict(list)
    for r in DailyReport.objects.filter(user_id__in=staff, created_at__gte=_start(day),
                                       created_at__lt=_start(day + DAY)).order_by('created_at'):
        reports[r.user_id].append(r)
    attempts = _numbers(LeadFollowUpLog.objects.filter(
        created_at__gte=_start(day), created_at__lt=_start(day + DAY), action='attempt'), 'actor_id')
    booked = _numbers(VisitAppointment.objects.filter(
        created_at__gte=_start(day), created_at__lt=_start(day + DAY), source='call_center'), 'created_by_id')
    people, flowers = [], []
    for uid, p in staff.items():
        rec = records.get(uid)
        received = uid in reports
        name = p.user.get_full_name() or f'حساب {p.pk}'
        summary = _summarize(reports[uid]) if received else {}
        entry = dict(name=name, branch=p.branch.name if p.branch else 'بدون شعبه',
                     entered=timezone.localtime(rec.check_in).strftime('%H:%M') if rec else '',
                     late=bool(rec and rec.status == 'late'), leave=uid in leave,
                     open=bool(rec and not rec.check_out), reports=len(reports[uid]), **summary)
        if p.role == 'doctor':
            entry['doctor'] = _doctor(p, received, uid in leave, day, now)
        people.append(entry)
        b = branch(p.branch_id)
        b['present'] += int(bool(rec))
        b['late'] += int(entry['late'])
        b['reporters'] += int(received)
        if p.role == 'call_center' or uid in booked or uid in attempts:
            alias = call_center_display_name(p)
            flowers.append(dict(name=alias if alias != p.user.username else name,
                                attempts=attempts.pop(uid, 0), bookings=booked.pop(uid, 0),
                                calls=summary.get('calls'), claimed=summary.get('claimed')))
    if booked or attempts:
        flowers.append(dict(name='سایر حساب‌ها', attempts=sum(attempts.values()),
                            bookings=sum(booked.values()), calls=None, claimed=None))
    result.update(people=people, flowers=sorted(flowers, key=lambda x: (-x['bookings'], -x['attempts'])))


def _periods(day, result, branch, now):
    start = day - 59 * DAY
    start_at, end_at = _start(start), _start(day + DAY)
    def series(qs, field, key):
        data = _numbers(qs.filter(**{field+'__gte': start_at, field+'__lt': end_at}).annotate(
            d=TruncDate(field)), 'd')
        result[key] = [data.get(start + i * DAY, 0) for i in range(60)]
    series(ReferralLead.objects, 'created_at', 'leadTrend')
    series(VisitAppointment.objects, 'created_at', 'bookingTrend')
    result['dates'] = [format_jalali(start + i * DAY) for i in range(60)]
    money = FinancialTransaction.objects.filter(occurred_at__gte=start_at, occurred_at__lt=end_at,
                                               occurred_at__lte=now).exclude(archived_income_q())
    approved = money.filter(review_status='approved', entry_type='inc')
    # Group by transaction time in Tehran. This is a replay of currently
    # approved income, not a reconstruction of past review decisions.
    result['lastHour'] = now.hour if day == now.date() else 23
    result['through'] = now.strftime('%H:%M') if day == now.date() else '24:00'
    for row in approved.filter(occurred_at__gte=_start(day)).annotate(
            hour=TruncHour('occurred_at')).order_by().values('branch_id', 'hour').annotate(
            total=Sum('amount'), n=Count('pk')):
        b = branch(row['branch_id'])
        hour = row['hour'].hour
        b['hourly'][hour] = float(row['total'] / UNIT)
        b['receipts'][hour] = row['n']
    for row in approved.annotate(d=TruncDate('occurred_at')).order_by().values(
            'branch_id', 'd').annotate(total=Sum('amount'), n=Count('pk')):
        b = branch(row['branch_id'])
        idx = (row['d'] - start).days
        b['income'][idx] = float(row['total'] / UNIT)
        b['counts'][idx] = row['n']
    ch = defaultdict(Counter)
    labels = dict(FinancialTransaction.SALE_REASON)
    for row in money.filter(occurred_at__gte=_start(day)).exclude(review_status='cancelled').order_by().values(
            'branch_id', 'entry_type', 'review_status', 'payment_method', 'sale_reason'
    ).annotate(total=Sum('amount'), n=Count('pk')):
        b, n, value = branch(row['branch_id']), row['n'], row['total']
        status = row['review_status']
        if status != 'approved':
            kind = 'income' if row['entry_type'] == 'inc' else 'expense'
            ch[(status, kind)]['amount'] += value
            ch[(status, kind)]['count'] += n
            b['pending'] += n
        elif row['entry_type'] == 'exp':
            b['expense'] += value
            b['expenseCount'] += n
        else:
            method = canonical_payment_method(row['payment_method'])
            for key, name in [('payments', PAYMENT_LABELS.get(method, 'سایر / نامشخص')),
                              ('services', labels.get(row['sale_reason'], 'نامشخص'))]:
                group = b[key].setdefault(name, dict(count=0, amount=0))
                group['amount'] += value
                group['count'] += n
    result['review'] = [dict(state=k, kind=t, count=v['count'], amount=float(v['amount'] / UNIT))
                        for (k, t), v in ch.items()]
    for b in result['branches']:
        b['expense'] = float(b['expense'] / UNIT)
        for key in ('payments', 'services'):
            for group in b[key].values():
                group['amount'] = float(group['amount'] / UNIT)


def build_digest(day, now=None):
    now = now or timezone.localtime()
    today = now.date()
    result = dict(day=day.isoformat(), date=format_jalali(day), tomorrow=format_jalali(day + DAY),
                  captured=format_jalali(now, with_time=True), branches=[])
    branches = {}
    names = {b.pk: b for b in Branch.objects.all()}
    def branch(pk):
        if pk not in branches:
            item = dict(id=pk or 0, name=names[pk].name if pk in names else 'بدون شعبه',
                        income=[0]*60, counts=[0]*60, hourly=[0]*24, receipts=[0]*24,
                        expense=0, expenseCount=0,
                        payments={}, services={}, pending=0, present=0, late=0, reporters=0,
                        visits={}, tomorrow=0, devices={}, created=0, arrived=[0]*60, due=[0]*60)
            branches[pk] = item
            result['branches'].append(item)
        return branches[pk]
    for b in names.values():
        if b.is_active:
            branch(b.pk)
    _people(day, now, result, branch)
    for row in _groups(VisitAppointment.objects.filter(appointment_date__range=(day - 59 * DAY, day + DAY)),
                       'branch_id', 'appointment_date', 'status'):
        b = branch(row['branch_id'])
        if row['appointment_date'] > day:
            if row['status'] != 'cancelled':
                b['tomorrow'] += row['n']
            continue
        idx = (row['appointment_date'] - day).days + 59
        b['due'][idx] += row['n']
        if row['status'] in VISITED:
            b['arrived'][idx] += row['n']
        if idx == 59:
            b['visits'][row['status']] = row['n']
    created = VisitAppointment.objects.filter(created_at__gte=_start(day), created_at__lt=_start(day + DAY))
    result['sources'] = _numbers(created, 'source')
    for pk, count in _numbers(created, 'branch_id').items():
        branch(pk)['created'] = count
    for row in _groups(DeviceSessionBooking.objects.filter(starts_at__gte=_start(day),
                       starts_at__lt=_start(day + DAY)), 'branch_id', 'status'):
        branch(row['branch_id'])['devices'][row['status']] = row['n']
    _periods(day, result, branch, now)
    leads = ReferralLead.objects.filter(created_at__gte=_start(day), created_at__lt=_start(day + DAY))
    result.update(leads=_numbers(leads, 'status'), unassigned=leads.filter(assigned_to=None).count(),
                  newFree=leads.filter(status='new', assigned_to=None).count())
    if day == today:
        result['openItems'] = dict(
            backlog=ReferralLead.objects.filter(status__in=['new', 'contacted'], next_follow_up__lt=day).count(),
            faults=DeviceIssue.objects.filter(status__in=('new', 'reviewing')).count(),
            requests=InternalRequest.objects.filter(status__in=('open', 'doing')).count(),
            tasks=Task.objects.filter(status__in=('todo', 'doing'), due_date__lt=day).count(),
            minutes=MeetingActionItem.objects.exclude(status='done').filter(due_date__lt=day).count())
    result['branches'].sort(key=lambda b: -b['income'][-1])
    return result


@transaction.atomic
def capture_night():
    """Called every five minutes by the existing isolated observer. No catch-up fiction."""
    now = timezone.localtime()
    if now.time() < time(20, 30) or ExecutiveDigest.objects.filter(day=now.date()).exists():
        return
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '1s'")
            cursor.execute("SET LOCAL statement_timeout = '10s'")
    ExecutiveDigest.objects.get_or_create(day=now.date(), defaults={
        'captured_at': now, 'payload': build_digest(now.date(), now),
    })
