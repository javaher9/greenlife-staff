"""Consultants propose, the configured executive approves/corrects; no receipt writes."""
import hashlib

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.http import JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from django.contrib.auth.models import User
from .call_center_identity import finance_flower_display_name, active_finance_flower_users
from .models import AuditLog, FinancialTransaction, FlowerAttributionDecision, normalize_lead_phone
from .verified_flower_sales import monthly_classification, receipt_snapshot, REASONS, pilot_start

from .crm_dey_attribution import crm_month_rows, source_flower, source_users
from .crm_income_archive import is_archived_income
from .verified_flower_sales import decision_valid
BLOCKED = {'duplicate', 'chronology', 'visit', 'crm_inconsistent', 'crm_duplicate'}
PROPOSABLE = {'direct', 'missing'}


def is_approver(user):
    profile=getattr(user,'profile',None)
    return bool(user.is_authenticated and user.is_active and
                user.username.lower() in settings.EXECUTIVE_USERNAMES
                and (profile is None or profile.is_active))


def is_consultant(user, receipt):
    p=getattr(user,'profile',None)
    return bool(user.is_authenticated and user.is_active and p and p.is_active
                and p.role=='consultant' and p.branch_id and p.branch_id==receipt.branch_id
                and receipt.recorded_by_id==user.pk)


def active_flowers():
    return active_finance_flower_users()


def inline_version(receipt, decision):
    # Prevent a stale tab from overwriting a newer decision or edited receipt.
    value = receipt_snapshot(receipt) + ':' + (
        str(decision.pk) + ':' + decision.updated_at.isoformat() if decision else '-')
    return hashlib.sha256(value.encode()).hexdigest()


def classify(row):
    if (not settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED
            or row.occurred_at < pilot_start() or not row.branch_id
            or not row.branch.country_id or row.branch.country.code != 'IR'):
        return None
    day=timezone.localtime(row.occurred_at).date()
    if row.source=='crm': return crm_month_rows(day).get(row.pk)
    return monthly_classification(day).get(row.pk)


def annotate_income_rows(entries, actor):
    """Only attach view metadata to already authorized receipt rows."""
    entries=list(entries)
    classifications={}
    approver=is_approver(actor)
    active=list(active_flowers()) if approver else []
    choices=[(u.pk,finance_flower_display_name(u)) for u in active]
    historical=[]; crm_labels={}
    if approver and any(r.source=='crm' for r in entries):
        from .crm_dey_attribution import norm
        historical=list(User.objects.filter(profile__role='call_center',profile__country__code='IR').select_related('profile'))
        crm_labels={u.pk:norm(finance_flower_display_name(u)) for u in historical+active}
    decisions={d.receipt_id:d for d in FlowerAttributionDecision.objects.filter(
        receipt_id__in=[r.pk for r in entries]).select_related('flower','proposed_by')}
    for r in entries:
        # Keep historical accounting display unchanged. Only pilot receipts are actionable.
        if not settings.CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED or r.occurred_at < pilot_start():
            owner=r.call_center_owner or (r.appointment.lead.first_appointment_by if r.appointment_id and r.appointment.lead_id else None)
            r.flower_label=finance_flower_display_name(owner) if owner else ''
            r.flower_state='انتساب قبلی' if owner else 'بدون انتساب'
            r.flower_action=r.flower_can_review=False
            continue
        if r.branch_id and r.branch.country_id and r.branch.country.code=='IR':
            day=timezone.localtime(r.occurred_at).date()
            from .jalali import gregorian_to_jalali
            month=gregorian_to_jalali(day.year,day.month,day.day)[:2]
            if month not in classifications:
                classifications[month]=monthly_classification(day)
                classifications[month].update(crm_month_rows(day))
            classified=classifications[month].get(r.pk)
        else:
            classified=None
        d=decisions.get(r.pk)
        owner=classified[1] if classified else None
        code=classified[3] if classified else ''
        r.flower_label=finance_flower_display_name(owner) if owner else ''
        r.flower_state=('خودکار' if code=='automatic' else 'تأیید مدیریت' if code=='manual'
                        else REASONS.get(code,'بدون انتساب'))
        row_choices=choices
        crm_match=None
        if r.source=='crm' and classified:
            r.flower_crm_source=source_flower(r)
            r.flower_state={
                'crm_source':'پیشنهاد از CRM؛ منتظر تأیید مدیریت',
                'crm_approved':'انتساب CRM تأیید مدیریت؛ خارج از تارگت مستند',
                'crm_inconsistent':'مغایرت مبلغ یا تاریخ با CRM؛ نیازمند بررسی',
                'crm_duplicate':'احتمال ثبت تکراری با ثبت اپ؛ نیازمند تطبیق مالی',
            }.get(code,r.flower_state)
            if approver and code not in BLOCKED:
                crm_users,crm_match=source_users(r,active,historical,crm_labels)
                row_choices=[(u.pk,crm_labels[u.pk]) for u in crm_users]

        r.flower_pending=bool(d and d.status=='pending' and r.review_status in ('pending','approved')
                              and d.receipt_snapshot==receipt_snapshot(r,expected_approved=True))
        if r.flower_pending and not owner:
            r.flower_state='در انتظار تأیید'
            r.flower_label=finance_flower_display_name(d.flower)
        if not classified:
            if r.review_status!='approved':
                r.flower_state=('گل پیشنهادی؛ در انتظار تأیید مالی' if r.flower_pending else 'در انتظار تأیید مالی') if r.review_status=='pending' else 'فاقد اعتبار مالی'
            elif (r.raw_data or {}).get('payment_kind')=='call_center_deposit':
                r.flower_label=finance_flower_display_name(r.call_center_owner) if r.call_center_owner_id else ''
                r.flower_state='بیعانه'
            else:
                r.flower_state='خارج از انتساب فروش'
        r.flower_action=bool(classified and ((is_approver(actor) and code not in BLOCKED) or
            (is_consultant(actor,r) and code in PROPOSABLE and not d)))
        r.flower_can_review=bool(r.flower_pending and is_approver(actor) and classified and code not in BLOCKED)
        r.flower_inline=bool(approver and r.flower_action and row_choices)
        if r.flower_inline:
            r.flower_inline_options=row_choices
            r.flower_inline_selected=(d.flower_id if r.flower_pending else owner.pk if owner else crm_match.pk if crm_match else None)
            r.flower_inline_version=inline_version(r,d)
        r.flower_evidence=d.evidence if r.flower_can_review else ''
        r.flower_proposer=d.proposed_by.get_full_name() or d.proposed_by.username if r.flower_can_review else ''
        # The archived row is never current revenue. Preserve its previously
        # approved flower in the history even when a matching manual receipt
        # now correctly blocks a second financial attribution.
        if is_archived_income(r) and d and d.status == 'approved' and d.reviewed_by_id and d.reviewed_at:
            r.flower_crm_source = source_flower(r)
            if decision_valid(d, r):
                r.flower_label = finance_flower_display_name(d.flower)
                r.flower_state = 'انتساب تاریخی تأییدشده؛ بایگانی و خارج از درآمد'
                r.flower_pending = False
                r.flower_inline = r.flower_action = r.flower_can_review = False
            else:
                r.flower_archived_previous = finance_flower_display_name(d.flower)
                r.flower_state = 'سابقه انتساب قبلی؛ سند بعد از تأیید تغییر کرده است'
    return entries


class ProposalForm(forms.Form):
    flower=forms.ModelChoiceField(queryset=User.objects.none(),label='گل')
    phone=forms.CharField(max_length=30,label='شماره موبایل مراجعه‌کننده')
    evidence=forms.CharField(max_length=500,label='دلیل و مرجع سابقه تماس یا نوبت',
                             widget=forms.Textarea(attrs={'rows':2}))

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['flower'].queryset=active_flowers()
        self.fields['flower'].label_from_instance=finance_flower_display_name

    def clean_phone(self):
        value=normalize_lead_phone(self.cleaned_data['phone'])
        if len(value)!=11 or not value.startswith('09'):
            raise forms.ValidationError('شماره موبایل معتبر لازم است.')
        return value


def audit(request,r,action,old,new):
    AuditLog.objects.create(actor=request.user,action=action,path=request.path,method='POST',
        object_type='FlowerAttributionDecision',object_id=str(r.pk),
        summary='تغییر انتساب فروش؛ بدون تغییر سند مالی',
        metadata={'before':old,'after':new})


def state(d):
    if not d: return {}
    return {'flower_id':d.flower_id,'status':d.status,'proposed_by_id':d.proposed_by_id,
            'reviewed_by_id':d.reviewed_by_id,'receipt_snapshot':d.receipt_snapshot,
            'evidence':d.evidence,'phone':d.phone}


@never_cache
@login_required
@require_http_methods(['GET','POST'])
def flower_attribution(request, pk):
    r=get_object_or_404(FinancialTransaction.objects.select_related('branch__country','appointment'),pk=pk)
    approver=is_approver(request.user)
    if r.source=='crm': raise PermissionDenied
    if not (approver or is_consultant(request.user,r)):
        raise PermissionDenied
    classified=classify(r)
    if not classified:
        raise PermissionDenied('فقط دریافت تأییدشده در پایلوت قابل بررسی است.')
    d=FlowerAttributionDecision.objects.filter(receipt=r).first()
    code=classified[3]
    allowed=code not in BLOCKED and (approver or (code in PROPOSABLE and not d))
    if not allowed:
        raise PermissionDenied('این سند نیازمند بررسی مالی است یا انتساب معتبر دارد.')
    action=request.POST.get('action','propose')
    initial={'phone':normalize_lead_phone(r.appointment.phone) if r.appointment_id else '',
             'flower':d.flower_id if d else classified[1].pk if classified[1] else None,
             'evidence':d.evidence if d else ''}
    form=ProposalForm(request.POST if request.method=='POST' and action in ('propose','correct') else None,initial=initial)
    if request.method=='POST':
        with transaction.atomic():
            r=FinancialTransaction.objects.select_for_update(of=("self",)).select_related('branch__country','appointment').get(pk=pk)
            if not (approver or is_consultant(request.user,r)): raise PermissionDenied
            current=classify(r)
            if not current or current[3] in BLOCKED: raise PermissionDenied
            d=FlowerAttributionDecision.objects.select_for_update().filter(receipt=r).first()
            old=state(d)
            if action in ('approve','reject'):
                if not approver or not d or d.status!='pending': raise PermissionDenied
                if d.receipt_snapshot!=receipt_snapshot(r):
                    messages.error(request,'سند مالی تغییر کرده است؛ مجدداً بررسی کنید.')
                    return redirect('flower_attribution',pk=pk)
                if action=='approve' and r.appointment_id and normalize_lead_phone(r.appointment.phone)!=d.phone:
                    messages.error(request,'شماره مراجعه‌کننده تغییر کرده است؛ ابتدا پیشنهاد را اصلاح کنید.')
                    return redirect('flower_attribution',pk=pk)
                if action=='approve' and not active_flowers().filter(pk=d.flower_id).exists():
                    raise PermissionDenied
                d.status='approved' if action=='approve' else 'rejected'
                d.reviewed_by=request.user
                d.reviewed_at=timezone.now()
                d.save(update_fields=['status','reviewed_by','reviewed_at','updated_at'])
                audit(request,r,'flower_attribution_review',old,state(d))
                messages.success(request,'نتیجه بررسی انتساب ثبت شد.')
                return redirect(reverse('finance_dashboard')+'#finance-ledger')
            if action not in ('propose','correct') or (not approver and (action!='propose' or d or current[3] not in PROPOSABLE)):
                raise PermissionDenied
            if form.is_valid():
                phone=form.cleaned_data['phone']
                if r.appointment_id and normalize_lead_phone(r.appointment.phone)!=phone:
                    form.add_error('phone','این شماره با نوبت مربوط به دریافت مطابقت ندارد.')
                else:
                    d,_=FlowerAttributionDecision.objects.update_or_create(receipt=r,defaults=dict(
                        flower=form.cleaned_data['flower'],phone=phone,evidence=form.cleaned_data['evidence'],
                        receipt_snapshot=receipt_snapshot(r),proposed_by=request.user,
                        status='approved' if approver else 'pending',
                        reviewed_by=request.user if approver else None,
                        reviewed_at=timezone.now() if approver else None))
                    audit(request,r,'flower_attribution_proposal',old,state(d))
                    messages.success(request,'انتساب تأیید شد.' if approver else 'پیشنهاد برای تأیید مدیریت ثبت شد.')
                    return redirect(reverse('finance_dashboard')+'#finance-ledger' if approver else 'finance_entry')
    return render(request,'core/flower_attribution.html',{'receipt':r,'form':form,'approver':approver,'decision':d})

@never_cache
@login_required
@require_POST
def flower_attribution_inline(request, pk):
    """Executive-only, receipt-level selection from the finance ledger."""
    if not is_approver(request.user) or request.session.get('impersonator_user_id'):
        raise PermissionDenied
    def error(message, status=400):
        return JsonResponse({'ok': False, 'error': message}, status=status)
    with transaction.atomic():
        r=get_object_or_404(FinancialTransaction.objects.select_for_update(of=('self',))
                            .select_related('branch__country','appointment'), pk=pk)
        current=classify(r)
        if not current or current[3] in BLOCKED:
            return error('این دریافت قابل انتساب نیست.', 409)
        d=FlowerAttributionDecision.objects.select_for_update().filter(receipt=r).first()
        if request.POST.get('version') != inline_version(r,d):
            return error('اطلاعات تغییر کرده؛ صفحه را تازه‌سازی کنید.', 409)
        action=request.POST.get('action','save')
        if action=='reject':
            if not d or d.status!='pending' or d.receipt_snapshot!=receipt_snapshot(r):
                return error('پیشنهاد قابل رد نیست؛ صفحه را تازه‌سازی کنید.',409)
            old=state(d)
            d.status='rejected'
            d.reviewed_by=request.user
            d.reviewed_at=timezone.now()
            d.save(update_fields=['status','reviewed_by','reviewed_at','updated_at'])
            audit(request,r,'flower_attribution_inline_reject',old,state(d))
            return JsonResponse({'ok': True, 'flower': ''})
        if action!='save':
            return error('درخواست نامعتبر است.')
        selected=request.POST.get('flower','')
        if not selected.isascii() or not selected.isdigit() or len(selected)>18:
            return error('یک گل را انتخاب کنید.')
        if r.source=='crm':
            eligible,source_match=source_users(r)
            flower=next((u for u in eligible if u.pk==int(selected)),None)
        else:
            flower=active_flowers().filter(pk=int(selected)).first()
        if not flower:
            return error('این گل فعال نیست.', 409)
        old=state(d)
        # A matching proposal keeps its real evidence. Direct executive
        # assignment is explicitly recorded as such; never invent a phone.
        snapshot=receipt_snapshot(r)
        linked_phone=normalize_lead_phone(r.appointment.phone) if r.appointment_id else ''
        valid_previous=bool(d and d.receipt_snapshot==snapshot)
        phone=linked_phone or (d.phone if valid_previous else '')
        evidence='انتخاب مستقیم گل توسط مدیریت در گزارش درآمد'
        if r.source=='crm':
            evidence=('منبع CRM: '+(source_flower(r) or 'بدون گل در منبع')+
                '؛ '+('تأیید گل مطابق منبع توسط مدیریت' if source_match and flower.pk==source_match.pk
                      else 'اصلاح دستی با مسئولیت مدیریت'))
        keep_proposal=(valid_previous and d.flower_id==flower.pk
                       and (not linked_phone or linked_phone==d.phone))
        if keep_proposal:
            evidence=d.evidence
            phone=d.phone
        d,_=FlowerAttributionDecision.objects.update_or_create(receipt=r,defaults=dict(
            flower=flower,phone=phone,evidence=evidence,receipt_snapshot=snapshot,
            proposed_by=d.proposed_by if keep_proposal else request.user,
            status='approved',reviewed_by=request.user,reviewed_at=timezone.now()))
        audit(request,r,'flower_attribution_inline',old,state(d))
    return JsonResponse({'ok': True, 'flower': finance_flower_display_name(flower)})


@never_cache
@login_required
@require_http_methods(['GET'])
def my_unassigned_income(request):
    from datetime import timedelta
    profile=getattr(request.user,'profile',None)
    if not request.user.is_active or not profile or not profile.is_active or profile.role!='consultant' or not profile.branch_id:
        raise PermissionDenied
    # After a late financial approval, the consultant can still propose a flower
    # without seeing another consultant's receipts.
    receipts=FinancialTransaction.objects.filter(source='manual',entry_type='inc',
        recorded_by=request.user,branch_id=profile.branch_id,
        occurred_at__gte=max(pilot_start(),timezone.now()-timedelta(days=31))
    ).select_related('branch__country','appointment__lead__first_appointment_by','call_center_owner').order_by('-occurred_at','-pk')[:150]
    rows=[r for r in annotate_income_rows(receipts,request.user) if r.flower_action or getattr(r,'flower_pending',False)]
    return render(request,'core/my_unassigned_income.html',{'entries':rows})
