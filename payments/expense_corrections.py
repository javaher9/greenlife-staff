"""Admin expense maintenance; recorded transfers and receipts are immutable."""
from decimal import Decimal

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_http_methods

from .models import PaymentEvent, PaymentRequest

SALT = 'payments.expenses.correction.v1'
DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫', '01234567890123456789.')


def may_correct_expenses(user):
    profile = getattr(user, 'profile', None)
    return bool(
        user.is_authenticated and user.is_active
        and user.get_username().lower() in settings.EXECUTIVE_USERNAMES
        and (user.is_superuser or (getattr(profile, 'role', '') == 'admin' and profile.is_active))
    )


class CorrectionForm(forms.Form):
    version = forms.CharField(widget=forms.HiddenInput, max_length=512)
    action = forms.ChoiceField(choices=[('amount', 'مبلغ'), ('duplicate', 'تکراری'), ('restore', 'بازگرداندن')])
    amount_million = forms.DecimalField(
        required=False, min_value=Decimal('0.000001'), max_digits=19, decimal_places=6,
    )
    keep_id = forms.IntegerField(required=False, min_value=1, max_value=2**63-1)
    reason = forms.CharField(min_length=5, max_length=150)
    confirmed = forms.BooleanField()

    def clean(self):
        data = super().clean()
        if data.get('action') == 'amount':
            amount = data.get('amount_million')
            if amount is None or amount * 1000000 >= 2**63:
                self.add_error('amount_million', 'مبلغ معتبر را به میلیون تومان وارد کنید.')
        if data.get('action') == 'duplicate' and data.get('keep_id') is None:
            self.add_error('keep_id', 'شماره ردیفی را که باید بماند وارد کنید.')
        return data


def snapshot(expense):
    return [expense.pk, expense.state, expense.amount_toman,
            expense.expense_report_amount_toman, expense.expense_duplicate_of_id]


def _audit_values(expense):
    return (f'مبلغ ثبت: {expense.amount_toman}؛ مبلغ گزارش: '
            f'{expense.expense_report_amount_toman or "اصل"}؛ ردیف مرجع: '
            f'{expense.expense_duplicate_of_id or "ندارد"}')


@login_required
@require_http_methods(['GET', 'POST'])
def correct_expense(request, pk):
    if not may_correct_expenses(request.user):
        raise PermissionDenied()
    if request.method == 'GET':
        expense = get_object_or_404(PaymentRequest.objects.select_related('branch'), pk=pk, kind='payment')
        return _page(request, expense)

    submitted = request.POST.copy()
    for key in ('amount_million', 'keep_id'):
        submitted[key] = submitted.get(key, '').translate(DIGITS).strip()
    form = CorrectionForm(submitted)
    expense = get_object_or_404(PaymentRequest.objects.select_related('branch'), pk=pk, kind='payment')
    if not form.is_valid():
        return _page(request, expense, error='؛ '.join(str(e) for errs in form.errors.values() for e in errs), status=400)

    data = form.cleaned_data
    action = data['action']
    keep_id = data['keep_id'] if action == 'duplicate' else None
    with transaction.atomic():
        ids = [pk] if keep_id is None else [pk, keep_id]
        rows = {p.pk: p for p in PaymentRequest.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
        if pk not in rows:
            raise Http404()
        expense = rows[pk]
        try:
            old_snapshot = signing.loads(data['version'], salt=SALT, max_age=1800)
        except signing.BadSignature:
            old_snapshot = None
        if old_snapshot != snapshot(expense):
            return _page(request, expense, error='ردیف تغییر کرده یا فرم منقضی شده. مبلغ فعلی را دوباره بررسی کنید.', status=409)
        before = _audit_values(expense)
        old_state = expense.state
        if old_state != 'paid':
            if action != 'amount' or expense.has_payment_evidence:
                return _page(request, expense, error='این رکورد در این مسیر قابل اصلاح نیست.', status=400)
            new_amount = int(data['amount_million'] * 1000000)
            if new_amount == expense.amount_toman:
                return _page(request, expense, error='مبلغ جدید با مبلغ فعلی یکی است.', status=400)
            expense.amount_toman = new_amount
            fields = ['amount_toman']
            if old_state == 'approved':
                expense.state = 'pending'
                expense.assigned_to = None
                expense.approved_by = None
                expense.approved_at = None
                expense.channel = ''
                fields += ['state', 'assigned_to', 'approved_by', 'approved_at', 'channel']
            expense.save(update_fields=fields)
            event = 'expense_amount_fix'
        elif action == 'amount' and not expense.expense_duplicate_of_id:
            new_amount = int(data['amount_million'] * 1000000)
            if new_amount == (expense.expense_report_amount_toman or expense.amount_toman):
                return _page(request, expense, error='مبلغ جدید با مبلغ فعلی گزارش یکی است.', status=400)
            expense.expense_report_amount_toman = new_amount if new_amount != expense.amount_toman else None
            expense.save(update_fields=['expense_report_amount_toman'])
            event = 'expense_amount_fix'
        elif action == 'duplicate' and not expense.expense_duplicate_of_id:
            keep = rows.get(keep_id)
            if (not keep or keep.pk == pk or keep.kind != 'payment' or keep.state != 'paid'
                    or keep.branch_id != expense.branch_id or keep.expense_duplicate_of_id
                    or expense.expense_report_duplicates.exists()):
                return _page(request, expense, error='ردیف مرجع باید هزینهٔ پرداخت‌شدهٔ همین شعبه، فعال و غیرتکراری باشد.', status=400)
            if (keep.payment_reference and expense.payment_reference
                    and keep.payment_reference.strip().translate(DIGITS) != expense.payment_reference.strip().translate(DIGITS)):
                return _page(request, expense, error='دو شماره پیگیری متفاوت ثبت شده‌اند؛ قبل از کنارگذاری، بانک را تطبیق دهید.', status=400)
            expense.expense_duplicate_of = keep
            expense.save(update_fields=['expense_duplicate_of'])
            event = 'expense_duplicate'
        elif action == 'restore' and (expense.expense_duplicate_of_id or expense.expense_report_amount_toman):
            if expense.expense_duplicate_of_id:
                expense.expense_duplicate_of = None
                expense.save(update_fields=['expense_duplicate_of'])
            else:
                expense.expense_report_amount_toman = None
                expense.save(update_fields=['expense_report_amount_toman'])
            event = 'expense_restore'
        else:
            return _page(request, expense, error='این اقدام برای وضعیت فعلی هزینه مجاز نیست.', status=400)
        PaymentEvent.objects.create(
            payment=expense, actor=request.user, action=event,
            notes=f'{before} → {_audit_values(expense)}؛ {old_state} → {expense.state}؛ {data["reason"]}'[:250],
        )
    if old_state == 'approved' and expense.state == 'pending':
        messages.success(request, 'مبلغ اصلاح شد؛ درخواست برای تأیید دوباره به صف تأیید برگشت.')
    else:
        messages.success(request, 'تغییر ثبت شد؛ سابقه در جزئیات هزینه قابل مشاهده است.')
    return redirect('payments_expenses')


def _page(request, expense, error='', status=200):
    response = render(request, 'payments/expense_correction.html', {
        'expense': expense,
        'version': signing.dumps(snapshot(expense), salt=SALT),
        'amount_input': format((Decimal(expense.expense_report_amount_toman or expense.amount_toman)
                                / Decimal(1000000)).normalize(), 'f'),
        'error': error,
    }, status=status)
    add_never_cache_headers(response)
    return response
