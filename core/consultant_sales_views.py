from datetime import timedelta
from decimal import Decimal, InvalidOperation

# Consultant workspace deployment marker: force a clean application image build.

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .call_center_identity import call_center_display_name
from .call_center_deposit_views import DEPOSIT_MARKER
from .consultation_deposits import DepositAllocationForm, appointment_deposits, deposit_summary
from .patient_ui import attach_patient_photos, patient_photo_url_for_phone
from .daya_catalog import DAYA_KIND, daya_complimentary_sessions, daya_tariff
from .device_bundle_checkout import checkout_offer, pending_promo, quote_device_identity
from .device_pricing import device_unit_price, draft_device_tariff_review, from_toman_to_million, to_toman_from_million
from .doctor_views import _catalog_options, BODY_AREAS, DEVICE_OPTIONS
from .independent_treatment_models import IndependentTreatmentRequest
from .sales_target_models import SalesTargetBand, TargetPercentPolicy
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from datetime import datetime, time
from .models import (
    AuditLog, ConsultationPlan, ConsultationPlanItem, DeviceSessionBooking, EmployeeProfile, FinancialTransaction,
    PatientProfile, ReferralLead, StaffNotification, Task, TreatmentCatalogItem,
    VisitAppointment, normalize_lead_phone,
)



def _consultant_branch_target(profile):
    """Only the authenticated consultant's branch; no client-selected branch."""
    today=timezone.localdate()
    jy,jm,_=gregorian_to_jalali(today.year,today.month,today.day)
    start=datetime(*jalali_to_gregorian(jy,jm,1)).date()
    ny,nm=(jy+1,1) if jm==12 else (jy,jm+1)
    end=datetime(*jalali_to_gregorian(ny,nm,1)).date()
    saved=SalesTargetBand.objects.filter(key=f'{jy}-{jm:02d}:branch:{profile.branch_id}',scope='branch',branch_id=profile.branch_id).first()
    if not saved:
        return {'configured':False,'branch':profile.branch.name}
    policy=TargetPercentPolicy.objects.filter(period_year=jy,period_month=jm).first()
    if policy is None:
        policy=TargetPercentPolicy(period_year=jy,period_month=jm)
    heavy,floor,one,two=policy.bands(saved.sales_floor)
    base=FinancialTransaction.objects.filter(
        branch_id=profile.branch_id,source='manual',entry_type='inc',
        review_status='approved',occurred_at__gte=timezone.make_aware(datetime.combine(start,time.min)),
        occurred_at__lt=timezone.make_aware(datetime.combine(end,time.min)),
    )
    monthly=Decimal(base.aggregate(total=Sum('amount'))['total'] or 0)/Decimal('10000000')
    daily=Decimal(base.filter(occurred_at__date=today).aggregate(total=Sum('amount'))['total'] or 0)/Decimal('10000000')
    days=Decimal((end-start).days)
    def gauge(amount, divisor):
        # Use the same five target levels as the executive dashboard.
        # The daily thresholds are indicative; no penalty is finalized daily.
        thresholds=[x/divisor for x in (heavy,floor,one,two)]
        if amount<thresholds[0]: status,color='جریمه سنگین','red'
        elif amount<thresholds[1]: status,color='جریمه سبک','yellow'
        elif amount<thresholds[2]: status,color='کف فروش','green'
        elif amount<thresholds[3]: status,color='تارگت ۱','blue'
        else: status,color='تارگت ۲','purple'
        return {'percent':min(999,int(amount*100/thresholds[2])) if thresholds[2]>0 else 0,
                'status':status,'color':color}
    # Relative thresholds only: no financial amount is sent to the consultant HTML.
    # ASCII decimal strings: Django's Persian locale must not turn gauge data
    # into localized decimals that JavaScript Number() cannot parse.
    # This is percentage-only: raw sales amounts never leave this view.
    bands={
        'heavy':format(heavy*Decimal('100')/one,'.8f'),
        'floor':format(floor*Decimal('100')/one,'.8f'),
        'one':'100',
        'two':format(two*Decimal('100')/one,'.8f'),
    }
    return {'configured':True,'branch':profile.branch.name,'bands':bands,
            'daily':gauge(daily,days),'monthly':gauge(monthly,Decimal('1'))}



def _personal_consultant_performance(profile):
    """Current Jalali-month consultation funnel, scoped to THIS consultant and branch.

    Count actual consultation outcomes, not drafts, appointments belonging to
    colleagues, or all branch receipts. A sale means a fully paid plan.
    """
    from .models import ConsultationPlan

    today = timezone.localdate()
    jy, jm, _ = gregorian_to_jalali(today.year, today.month, today.day)
    start = datetime(*jalali_to_gregorian(jy, jm, 1)).date()
    ny, nm = (jy + 1, 1) if jm == 12 else (jy, jm + 1)
    end = datetime(*jalali_to_gregorian(ny, nm, 1)).date()

    plans = ConsultationPlan.objects.filter(
        consultant_id=profile.user_id,
        appointment__branch_id=profile.branch_id,
        appointment__appointment_date__gte=start,
        appointment__appointment_date__lt=end,
    ).exclude(appointment__status__in=('cancelled', 'no_show'))

    # Merely opening a consultation page creates a draft; it is NOT a
    # completed consultation. Only recorded outcomes count in the denominator.
    outcome_states = ('no_sale', 'finalized', 'payment_pending', 'partial_paid', 'paid')
    consultations = plans.filter(status__in=outcome_states).count()
    proposals = plans.filter(
        Q(finalized_at__isnull=False) |
        Q(status__in=('finalized', 'payment_pending', 'partial_paid', 'paid'))
    ).count()
    sales = plans.filter(status='paid').count()

    rate = round(sales * 100 / consultations) if consultations else None
    scale = consultations or 1
    return {
        'consultations': consultations,
        'proposals': proposals,
        'sales': sales,
        'conversion': rate,
        'consultations_width': 100 if consultations else 0,
        'proposals_width': round(proposals * 100 / scale),
        'sales_width': round(sales * 100 / scale),
        'has_data': bool(consultations),
    }



def _consultant(request):
    profile=getattr(request.user,'profile',None)
    return profile if profile and profile.role=='consultant' and profile.branch_id else None


def _queue(profile):
    return (
        VisitAppointment.objects
        .filter(branch_id=profile.branch_id)
        .filter(Q(care_stage__in=('consultant','payment')) | Q(consultation_plan__status='paid'))
        .exclude(status='cancelled')
        .select_related('lead','doctor_completed_by','branch')
        .prefetch_related('diet_programs','device_programs','lipolytic_programs','care_notes')
        .order_by('doctor_completed_at','appointment_time','id')
    )


def _catalog_price(branch,kind,name):
    if kind=='device':
        return device_unit_price(name,branch)
    qs=TreatmentCatalogItem.objects.filter(category=kind,name__iexact=(name or '').strip(),is_active=True)
    if branch:
        local=qs.filter(branch=branch).order_by('sort_order','id').first()
        if local and local.price_toman is not None:
            return local.price_toman
    global_item=qs.filter(branch__isnull=True).order_by('sort_order','id').first()
    if global_item and global_item.price_toman is not None:
        return global_item.price_toman
    return Decimal('0')


def _doctor_name(program):
    user=getattr(program,'prescribed_by',None)
    if not user:
        return ''
    return user.get_full_name() or user.username


def _doctor_treatment_quote_row(plan, appointment, item, order, kind):
    """Snapshot a prescribed device or lipolytic in a separate sales row."""
    title = item.device_name if kind == 'device' else item.protocol_name
    qty = max(1, item.sessions_prescribed or 1)
    price = _catalog_price(appointment.branch, kind, title)
    device_code, device_unit = quote_device_identity(title) if kind == 'device' else ('', '')
    return ConsultationPlanItem(
        plan=plan, kind=kind, source='doctor', source_pk=item.pk,
        title=title, area=item.area or '', quantity=qty, unit_price_toman=price,
        catalog_tariff_toman=price if kind == 'device' else None,
        device_schedule_code=device_code, device_quote_unit=device_unit,
        note=item.note or '', sort_order=order,
        doctor_snapshot={
            'title':title, 'area':item.area, 'quantity':qty,
            'note':item.note, 'doctor':_doctor_name(item),
        },
    )


def _missing_doctor_treatments(appointment, plan):
    # Include excluded rows in this check. A consultant can restore rather than re-import.
    imported = set(plan.items.filter(kind__in=('device','lipolytic'),source='doctor').values_list('kind','source_pk'))
    return [
        {'kind': kind, 'pk': item.pk, 'title': getattr(item, field), 'area': item.area, 'record': item}
        for kind, programs, field in (
            ('device', appointment.device_programs, 'device_name'),
            ('lipolytic', appointment.lipolytic_programs, 'protocol_name'),
        )
        for item in programs.all()
        if (kind, item.pk) not in imported
    ]


def _ensure_plan(appointment,consultant):
    plan,created=ConsultationPlan.objects.get_or_create(
        appointment=appointment,
        defaults={'consultant':consultant},
    )
    if not plan.consultant_id:
        plan.consultant=consultant
        plan.save(update_fields=['consultant','updated_at'])
    if not created or plan.items.exists():
        return plan

    rows=[]
    order=10
    for item in appointment.diet_programs.all():
        rows.append(ConsultationPlanItem(
            plan=plan,kind='diet',source='doctor',source_pk=item.pk,
            title=item.diet_name,area='',quantity=1,
            unit_price_toman=_catalog_price(appointment.branch,'diet',item.diet_name),
            note=item.note or '',sort_order=order,
            doctor_snapshot={
                'title':item.diet_name,'area':'','quantity':1,
                'recommendation_pack':item.recommendation_pack,
                'print_template':item.print_template,'note':item.note,
                'doctor':_doctor_name(item),
            },
        )); order+=10
    for item in appointment.device_programs.all():
        rows.append(_doctor_treatment_quote_row(plan, appointment, item, order, 'device')); order+=10
    for item in appointment.lipolytic_programs.all():
        rows.append(_doctor_treatment_quote_row(plan, appointment, item, order, 'lipolytic')); order+=10
    if rows:
        ConsultationPlanItem.objects.bulk_create(rows)
    _recalculate(plan)
    return plan


def _recalculate(plan,discount=None):
    subtotal=Decimal('0')
    for item in plan.items.filter(included=True):
        subtotal += item.line_total_toman
    if discount is None:
        discount=plan.discount_toman or Decimal('0')
    discount=max(Decimal('0'),min(Decimal(discount),subtotal))
    plan.subtotal_toman=subtotal
    plan.discount_toman=discount
    plan.final_amount_toman=max(Decimal('0'),subtotal-discount)
    plan.save(update_fields=['subtotal_toman','discount_toman','final_amount_toman','updated_at'])
    return plan


def _recorded_receipt_total_toman(appointment):
    # Call under the same appointment row lock used when finance records a
    # receipt; pending and approved income already count toward the balance.
    total_rial = FinancialTransaction.objects.filter(
        appointment=appointment, source='manual', entry_type='inc',
        review_status__in=('pending', 'approved'),
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    return total_rial / Decimal('10')


def _daya_quote_editable(plan):
    if not plan or plan.status!='draft':
        return False
    linked_receipts=FinancialTransaction.objects.filter(
        appointment_id=plan.appointment_id, entry_type='inc', amount__gt=0,
        review_status__in=('pending','approved'),
    ).values_list('source','raw_data')
    for source, flags in linked_receipts:
        # The official marker identifies a consultation deposit, not a package
        # payment. Only a deposit not yet explicitly allocated is exempt.
        if (source=='manual' and isinstance(flags,dict)
                and flags.get('payment_kind')==DEPOSIT_MARKER
                and flags.get('service_allocations',[])==[]):
            continue
        return False
    return True


def _operator_user(lead):
    if not lead:
        return None
    if lead.first_appointment_by_id:
        return lead.first_appointment_by
    if lead.assigned_to_id:
        return lead.assigned_to.user
    return None


def _service_summary(plan):
    parts=[]
    for item in plan.items.filter(included=True).order_by('sort_order','id'):
        text=f'{item.title}'
        if item.area:
            text+=f' - {item.area}'
        if item.quantity:
            text+=f' × {item.quantity}'
        parts.append(text)
    return ' | '.join(parts)[:1500]



def _consultant_quote_items_for_display(plan, device_names, lipolytic_names, body_areas):
    """Keep legacy labels selectable without editing medical records."""
    rows=list(plan.items.all()) if plan else []
    for row in rows:
        if row.kind=='device':
            row.catalog_device_known=row.title in device_names
        elif row.kind=='lipolytic':
            row.catalog_lipolytic_known=row.title in lipolytic_names
        if row.kind in ('device','lipolytic'):
            row.catalog_area_known=not row.area or row.area in body_areas
    return rows


@login_required
@transaction.atomic
def consultant_sales_outcomes(request):
    profile=_consultant(request)
    if not profile:
        messages.error(request,'این بخش فقط برای مشاور فعال است.')
        return redirect('dashboard')

    # Reuse the doctor panel's exact active device list, including per-branch
    # disabled types. No second, drifting catalog for consultant sales rows.
    device_options=_catalog_options('device',profile.branch,DEVICE_OPTIONS)
    device_names={option['name'] for option in device_options}
    lipolytic_options=_catalog_options('lipolytic',profile.branch,('لیپولیتیک',))
    lipolytic_names={option['name'] for option in lipolytic_options}
    for option in device_options:
        price=device_unit_price(option['name'],profile.branch)
        option['price_million']=from_toman_to_million(price) if price>0 else ''
        option['price_label']=option['price'] if price>0 else 'تعرفه ثبت نشده'
    for option in lipolytic_options:
        # Use the same effective, branch-priority tariff as actual quotes,
        # not the price of the previously selected treatment.
        price=_catalog_price(profile.branch,'lipolytic',option['name'])
        option['price_million']=from_toman_to_million(price) if price>0 else ''
        suffix=option.get('price','').partition(' / ')[2]
        option['price_label']=(
            f"{option['price_million']} میلیون تومان" + (f" / {suffix}" if suffix else '')
            if price>0 else 'تعرفه ثبت نشده'
        )
    body_areas=BODY_AREAS
    appointments=_queue(profile)
    selection = appointments.select_for_update(of=('self',)) if request.method == 'POST' else appointments
    selected_id=(request.POST.get('appointment_id') if request.method=='POST' else request.GET.get('appointment')) or ''
    selected=selection.filter(pk=int(selected_id)).first() if str(selected_id).isdigit() else selection.first()
    plan=_ensure_plan(selected,request.user) if selected else None
    daya_quote_editable = _daya_quote_editable(plan)
    allocation_form = None
    deposits = appointment_deposits([selected.pk]) if selected else FinancialTransaction.objects.none()

    if request.method=='POST':
        if not selected or not plan:
            messages.error(request,'پرونده انتخاب‌شده در صف مشاوره شما نیست.')
            return redirect('consultant_sales_outcomes')
        action=(request.POST.get('action') or '').strip()
        if pending_promo(selected.pk):
            messages.error(request, 'رسید تسویهٔ آنی در انتظار بررسی است؛ تا تعیین تکلیف، مبلغ یا خدمات این پکیج تغییر نمی‌کند.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
        if plan.status == 'paid' and action in ('update_item', 'add_item', 'finalize'):
            messages.error(request, 'پکیج تسویه شده است؛ تغییر را از مسیر اصلاح مالی پیگیری کنید.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

        if action == 'import_doctor_treatment':
            back = f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}"
            if (
                not request.user.is_active or not profile.is_active
                or plan.status != 'draft' or deposits.exists()
                or _recorded_receipt_total_toman(selected) > 0
            ):
                messages.error(request, 'افزودن خدمات تازهٔ پزشک فقط در پیش‌نویس بدون رسید یا بیعانه ممکن است.')
                return redirect(back)
            source_id = request.POST.get('doctor_treatment_id', '')
            kind = request.POST.get('doctor_treatment_kind', '')
            item = next((
                row for row in _missing_doctor_treatments(selected, plan)
                if row['kind'] == kind and str(row['pk']) == source_id
            ), None)
            if item is None:
                messages.info(request, 'این خدمت در نسخهٔ این پرونده نیست یا قبلاً به پکیج اضافه شده است.')
                return redirect(back)
            order = (plan.items.order_by('-sort_order').values_list('sort_order',flat=True).first() or 0) + 10
            _doctor_treatment_quote_row(plan, selected, item['record'], order, kind).save()
            _recalculate(plan)
            messages.success(request, 'خدمت به پکیج اضافه شد و قابل ویرایش است؛ نسخهٔ پزشک تغییر نکرد.')
            return redirect(back)

        if action == 'refresh_device_tariffs':
            stale, _ = draft_device_tariff_review(
                plan, has_recorded_receipt=_recorded_receipt_total_toman(selected)>0,
            )
            if not stale:
                messages.info(request, 'تعرفه پیش‌نویس قابل به‌روزرسانی نیست یا به تغییر نیاز ندارد.')
            else:
                before = [{'item_id': row.pk, 'old_toman': str(row.unit_price_toman),
                           'new_toman': str(current)} for row, current in stale]
                for row, current in stale:
                    row.unit_price_toman = current
                    row.catalog_tariff_toman = current
                ConsultationPlanItem.objects.bulk_update(
                    [row for row, _ in stale], ['unit_price_toman', 'catalog_tariff_toman'],
                )
                _recalculate(plan)
                AuditLog.objects.create(
                    actor=request.user, action='consultant_refresh_device_tariffs',
                    path=request.path, method='POST', object_type='ConsultationPlan',
                    object_id=str(plan.pk), summary='به‌روزرسانی تعرفهٔ پیش‌نویس بدون پرداخت',
                    metadata={'changes': before},
                )
                messages.success(request, 'تعرفه‌های پیشنهادی دستگاه در این پیش‌نویس به‌روز شدند.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

        if action == 'allocate_deposit':
            if not request.user.is_active or not profile.is_active:
                from django.core.exceptions import PermissionDenied
                raise PermissionDenied('ثبت تخصیص برای این حساب فعال نیست.')
            receipts = list(deposits.filter(review_status='approved').select_for_update())
            allocation_form = DepositAllocationForm(request.POST, plan=plan, receipts=receipts)
            if not receipts:
                messages.error(request, 'برای این نوبت بیعانهٔ تأییدشده‌ای وجود ندارد.')
            elif allocation_form.is_valid():
                allocation_form.save(receipts, user=request.user, request_path=request.path)
                messages.success(request, 'تخصیص بیعانه به خدمات ثبت شد.')
            else:
                for errors in allocation_form.errors.values():
                    for error in errors:
                        messages.error(request, error)
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")


        if action=='update_item':
            item=get_object_or_404(plan.items,pk=request.POST.get('item_id'))
            is_daya=item.kind==DAYA_KIND
            if is_daya and not daya_quote_editable:
                messages.error(request,'این پکیج دایا ثبت شده است؛ تعرفه و تعداد آن تغییر نکرد.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            membership = request.POST.get('item_membership')
            if membership is not None:
                if item.kind not in ('device', 'lipolytic') or membership not in ('remove', 'restore'):
                    messages.error(request, 'درخواست تغییر وضعیت این ردیف معتبر نیست.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                item.included = membership == 'restore'
            else:
                if not is_daya:
                    original_title=item.title
                    new_title=(request.POST.get('title') or item.title).strip()[:180]
                    new_area=(request.POST.get('area') or '').strip()[:140]
                    if item.kind=='device':
                        # Old imported names remain valid while unchanged, but
                        # any newly chosen device/area must be from the same
                        # doctor panel dropdown for this branch.
                        if new_title!=item.title and new_title not in device_names:
                            messages.error(request,'دستگاه را فقط از فهرست دستگاه‌های فعال شعبه انتخاب کنید.')
                            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                        if new_area!=item.area and new_area and new_area not in body_areas:
                            messages.error(request,'ناحیه دستگاه را فقط از فهرست نواحی پزشک انتخاب کنید.')
                            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                        if new_title.casefold()!=item.title.casefold():
                            # Renaming an agreed line does not establish new bank/price provenance.
                            item.device_schedule_code=item.device_quote_unit=''
                    elif item.kind=='lipolytic':
                        if new_title!=item.title and new_title not in lipolytic_names:
                            messages.error(request,'لیپولیتیک را فقط از فهرست خدمات فعال پزشک انتخاب کنید.')
                            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                        if new_area!=item.area and new_area and new_area not in body_areas:
                            messages.error(request,'ناحیه لیپولیتیک را فقط از فهرست نواحی پزشک انتخاب کنید.')
                            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                    item.title=new_title
                    item.area=new_area
                previous_quantity=item.quantity
                try:
                    item.quantity=max(1,min(99,int(request.POST.get('quantity') or 1)))
                except (TypeError,ValueError):
                    item.quantity=1
                if is_daya and item.quantity!=previous_quantity:
                    item.complimentary_sessions=daya_complimentary_sessions(item.quantity)
                try:
                    amount = None if is_daya else to_toman_from_million(request.POST.get('unit_price_million'))
                    # On changing a device/lipolytic, ignore stale submitted
                    # prices from the previously selected item. The server,
                    # not browser JavaScript, determines the actual tariff.
                    changing_treatment=(
                        not is_daya and item.kind in ('device','lipolytic')
                        and new_title!=original_title
                    )
                    if changing_treatment:
                        effective=_catalog_price(selected.branch,item.kind,new_title)
                        if effective>0:
                            amount=effective
                            if item.kind=='device':
                                item.catalog_tariff_toman=effective
                        elif amount is None or amount<=0:
                            messages.error(request,'این خدمت تعرفه ثبت‌شده ندارد؛ ابتدا قیمت واحد معتبر را وارد کنید.')
                            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                        elif item.kind=='device':
                            item.catalog_tariff_toman=None
                    if amount is not None:
                        item.unit_price_toman = amount
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                try:
                    item.units_per_session=1 if is_daya else max(1,min(12,int(request.POST.get('units_per_session') or 1)))
                except (TypeError,ValueError):
                    item.units_per_session=1
                item.included=request.POST.get('included')=='1'
                if 'item_note' in request.POST:
                    item.note=(request.POST.get('item_note') or '').strip()[:2000]
            allocation = deposit_summary(deposits)['by_item'].get(item.pk, 0)
            if allocation > item.line_total_toman:
                messages.error(request, 'ابتدا مبلغ بیعانهٔ تخصیص‌یافته به این خدمت را اصلاح کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            prospective_subtotal = sum(
                row.line_total_toman for row in plan.included_items.exclude(pk=item.pk)
            ) + item.line_total_toman
            prospective_total = max(0, prospective_subtotal - (plan.discount_toman or 0))
            if prospective_total < _recorded_receipt_total_toman(selected):
                messages.error(request, 'مبلغ پکیج نمی‌تواند از رسیدهای ثبت‌شده کمتر شود؛ ابتدا با مالی هماهنگ کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            item.save()
            _recalculate(plan)
            messages.success(request,'پکیج نهایی به‌روزرسانی شد؛ نسخه پزشک دست‌نخورده باقی ماند.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

        if action=='add_item':
            kind=(request.POST.get('kind') or 'other').strip()
            if kind not in dict(ConsultationPlanItem.KIND):
                kind='other'
            is_daya=kind==DAYA_KIND
            daya=None
            if is_daya:
                if not daya_quote_editable:
                    messages.error(request,'افزودن دایا فقط در پیش‌نویس بدون پرداخت مجاز است.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                if plan.items.filter(kind=DAYA_KIND).exists():
                    messages.info(request,'دایا در این پکیج ثبت شده؛ تعداد جلسات را در همان ردیف ویرایش کنید.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                daya=daya_tariff()
                if not daya:
                    messages.error(request,'تعرفهٔ مصوب دایا در تنظیمات موجود نیست.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            title=daya.name if daya else (request.POST.get('title') or '').strip()
            if not title:
                messages.error(request,'نام خدمت جدید را وارد کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            if kind in ('device','lipolytic'):
                allowed_names=device_names if kind=='device' else lipolytic_names
                if title not in allowed_names:
                    label='دستگاه' if kind=='device' else 'لیپولیتیک'
                    messages.error(request,f'{label} جدید باید از فهرست خدمات فعال پزشک انتخاب شود.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
                if (request.POST.get('area') or '').strip() not in ('', *body_areas):
                    messages.error(request,'ناحیه درمان باید از فهرست نواحی پزشک انتخاب شود.')
                    return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            try:
                qty=max(1,min(99,int(request.POST.get('quantity') or 1)))
            except (TypeError,ValueError):
                qty=1
            try:
                if daya:
                    price = daya.price_toman
                elif kind in ('device','lipolytic'):
                    price = _catalog_price(selected.branch,kind,title)
                    if price<=0:
                        # Unpriced treatments require a consciously entered
                        # unit price; never reuse an unrelated catalog value.
                        price = to_toman_from_million(request.POST.get('unit_price_million'))
                        if price is None or price<=0:
                            raise ValueError('تعرفه این خدمت ثبت نشده است؛ قیمت واحد را وارد کنید.')
                elif 'unit_price_million' in request.POST:
                    price = to_toman_from_million(request.POST.get('unit_price_million'))
                    if price is None:
                        raise ValueError('قیمت خدمت جدید را وارد کنید.')
                else:
                    # Older already-open forms submit tomans, not millions.
                    price = Decimal((request.POST.get('unit_price_toman') or '0').replace(',', '').strip())
                    if not price.is_finite() or price < 0 or price != price.to_integral_value() or price >= Decimal('1e18'):
                        raise ValueError('مبلغ معتبر نیست.')
            except (InvalidOperation, ValueError):
                messages.error(request, 'قیمت معتبر وارد کنید؛ واحد قیمت میلیون تومان است.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            device_code, device_unit = quote_device_identity(title) if kind=='device' else ('','')
            ConsultationPlanItem.objects.create(
                plan=plan,kind=kind,source='consultant',title=title[:180],
                area='' if is_daya else (request.POST.get('area') or '').strip()[:140],
                quantity=qty,complimentary_sessions=daya_complimentary_sessions(qty) if is_daya else 0,
                units_per_session=1 if is_daya else max(1,min(12,int(request.POST.get('units_per_session') or 1))) if str(request.POST.get('units_per_session') or '1').isdigit() else 1,unit_price_toman=price,
                catalog_tariff_toman=price if kind=='device' else None,
                device_schedule_code=device_code,device_quote_unit=device_unit,
                note=(request.POST.get('item_note') or '').strip()[:2000],
                sort_order=(plan.items.order_by('-sort_order').values_list('sort_order',flat=True).first() or 0)+10,
            )
            _recalculate(plan)
            messages.success(request,'خدمت جدید به پکیج مشاور اضافه شد.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

        if action=='finalize':
            stale, _ = draft_device_tariff_review(
                plan, has_recorded_receipt=_recorded_receipt_total_toman(selected)>0,
            )
            if stale:
                messages.error(request, 'ابتدا تعرفه‌های جدید دستگاه در پیش‌نویس را بررسی و اعمال کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            raw_discount=(request.POST.get('discount_million') or '').replace(',','').strip()
            try:
                discount=max(Decimal('0'),Decimal(raw_discount or '0') * Decimal('1000000'))
            except InvalidOperation:
                discount=Decimal('0')
            subtotal = sum(item.line_total_toman for item in plan.included_items)
            minimum_total = max(deposit_summary(deposits)['applied'], _recorded_receipt_total_toman(selected))
            if minimum_total > max(0, subtotal - discount):
                messages.error(request, 'مبلغ پکیج نمی‌تواند از رسیدهای ثبت‌شده کمتر شود؛ ابتدا با مالی هماهنگ کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            plan.note=(request.POST.get('plan_note') or '').strip()[:3000]
            _recalculate(plan,discount)
            if not plan.items.filter(included=True).exists():
                messages.error(request,'حداقل یک خدمت باید در پکیج نهایی باقی بماند.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            plan.status='finalized'
            plan.finalized_at=timezone.now()
            plan.consultant=request.user
            plan.save(update_fields=['status','finalized_at','consultant','note','updated_at'])
            approved_deposit = deposits.filter(review_status='approved').first()
            if approved_deposit:
                from .finance_amount_correction import _reconcile_appointment_finance
                _reconcile_appointment_finance(approved_deposit, approved_deposit.reviewed_by)
                plan.refresh_from_db(fields=['status'])
            if plan.status == 'paid':
                messages.success(request, 'پکیج با بیعانهٔ تأییدشده تسویه شد.')
            else:
                messages.success(request, 'پکیج نهایی شد. ماندهٔ پرداخت را ثبت کنید یا پرونده را برای منشی بفرستید.')
            return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

        if action=='send_to_reception':
            if plan.status not in ('finalized','payment_pending','partial_paid'):
                messages.error(request,'ابتدا پکیج را نهایی کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            if selected.care_stage == 'payment' and plan.sent_to_reception_at is not None:
                messages.info(request, 'این پرونده قبلاً در صف پرداخت پذیرش قرار گرفته است.')
                return redirect('consultant_sales_outcomes')
            with transaction.atomic():
                if plan.status!='partial_paid':
                    plan.status='payment_pending'
                plan.sent_to_reception_at = timezone.now()
                plan.save(update_fields=['status','sent_to_reception_at','updated_at'])
                selected.care_stage='payment'
                selected.save(update_fields=['care_stage','updated_at'])
                receptionists=User.objects.filter(
                    is_active=True,profile__is_active=True,profile__role='receptionist',
                    profile__branch=selected.branch,
                )
                amount=from_toman_to_million(plan.final_amount_toman)
                for user in receptionists:
                    StaffNotification.objects.create(
                        user=user,title='پرداخت جدید از مشاور',
                        message=f'{selected.full_name} · مبلغ نهایی {amount} میلیون تومان · آماده دریافت',
                        notification_type='consultant_payment',related_date=timezone.localdate(),
                    )
            messages.success(request,'پرونده برای منشی ارسال شد و در صف «در انتظار پرداخت» قرار گرفت.')
            return redirect('consultant_sales_outcomes')

        if action=='no_sale':
            if plan.status in ('partial_paid','paid'):
                messages.error(request,'پس از دریافت وجه، وضعیت خرید نکرد ثبت نمی‌شود؛ اصلاح مالی را پیگیری کنید.')
                return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")
            reason=(request.POST.get('failure_reason') or 'more_review').strip()
            reason_labels={
                'financial':'مشکل مالی','side_effects':'نگرانی از عوارض',
                'more_review':'نیاز به بررسی بیشتر','other':'سایر',
            }
            if reason not in reason_labels:
                reason='other'
            note=(request.POST.get('failure_note') or '').strip()
            detail=f"فعلاً خرید نکرد - {reason_labels[reason]}"
            if note:
                detail+=f' | {note}'
            operator=_operator_user(selected.lead)
            tomorrow=timezone.localdate()+timedelta(days=1)
            with transaction.atomic():
                plan.status='no_sale'
                plan.note=((plan.note or '')+'\n'+detail).strip()
                plan.save(update_fields=['status','note','updated_at'])
                selected.care_stage='closed'
                selected.status='completed'
                selected.save(update_fields=['care_stage','status','updated_at'])
                if selected.lead_id:
                    selected.lead.status='contacted'
                    selected.lead.next_follow_up=tomorrow
                    selected.lead.notes=((selected.lead.notes or '')+f'\n[{timezone.localdate()}] {detail}').strip()
                    selected.lead.save(update_fields=['status','next_follow_up','notes','updated_at'])
                if operator:
                    Task.objects.create(
                        title=f'پیگیری پس از مشاوره: {selected.full_name}',
                        description=f'{detail}\nتلفن: {selected.phone}',
                        assigned_to=operator,created_by=request.user,due_date=tomorrow,
                        priority='high',status='todo',
                    )
                    StaffNotification.objects.create(
                        user=operator,title='پیگیری بیمار پس از مشاوره',
                        message=f'{selected.full_name} · {reason_labels[reason]} · {selected.phone}',
                        notification_type='lead_follow_up',related_date=tomorrow,
                    )
            messages.success(request,'نتیجه ثبت شد و پیگیری بعدی به کال‌سنتر برگشت.')
            return redirect('consultant_sales_outcomes')

        messages.error(request,'اقدام انتخاب‌شده معتبر نیست.')
        return redirect(f"{reverse('consultant_sales_outcomes')}?appointment={selected.pk}")

    pending=attach_patient_photos(list(appointments[:80]))
    if selected:
        attach_patient_photos([selected])
    recent_paid=FinancialTransaction.objects.filter(
        source='manual',recorded_by=request.user,entry_type='inc'
    ).exclude(review_status='cancelled').select_related('appointment').order_by('-created_at')[:12]

    today=timezone.localdate()
    kpis={
        'appointments_today':appointments.filter(appointment_date=today).count(),
        'awaiting_consultation':appointments.filter(care_stage='consultant').count(),
        'awaiting_payment':appointments.filter(care_stage='payment').count(),
        'finalized_today':appointments.filter(
            consultation_plan__status='paid',
            consultation_plan__updated_at__date=today,
        ).count(),
        'device_bookings_today':DeviceSessionBooking.objects.filter(
            branch_id=profile.branch_id,
            starts_at__date=today,
            status__in=('booked','completed'),
        ).count(),
        'expenses_pending':FinancialTransaction.objects.filter(
            source='manual',
            entry_type='exp',
            recorded_by=request.user,
            review_status='pending',
        ).count(),
    }

    doctor_notes=[]
    if selected:
        doctor_notes=list(selected.care_notes.filter(note_type='clinical')[:8])

    receipts = list(deposits)
    deposit_credit = deposit_summary(receipts) if receipts else None
    if deposit_credit and deposit_credit['approved'] and plan:
        allocation_form = DepositAllocationForm(plan=plan, receipts=receipts)

    stale_tariffs, untracked_tariffs = draft_device_tariff_review(
        plan, has_recorded_receipt=bool(
            selected and plan and plan.status=='draft' and _recorded_receipt_total_toman(selected)>0
        ),
    )
    instant_pending = bool(selected and plan and pending_promo(selected.pk))
    instant_offer = checkout_offer(plan) if plan else None
    late_doctor_treatments = (
        _missing_doctor_treatments(selected, plan)
        if selected and plan and request.user.is_active and profile.is_active
        and plan.status == 'draft' and not instant_pending and not receipts and _recorded_receipt_total_toman(selected) == 0
        else []
    )
    return render(request,'core/consultant_sales_outcomes.html',{
        'late_doctor_treatments': late_doctor_treatments,
        'instant_pending': instant_pending, 'instant_offer': instant_offer,
        'package_locked': bool(instant_pending or (plan and plan.status=='paid')),
        'stale_tariffs': stale_tariffs, 'untracked_tariffs': untracked_tariffs,
        'deposit_credit': deposit_credit, 'deposit_allocation_form': allocation_form,
        'pending':pending,'selected':selected,'plan':plan,
        'plan_items':_consultant_quote_items_for_display(plan,device_names,lipolytic_names,body_areas),
        'package_paid': bool(plan and plan.status == 'paid'),
        'doctor_notes':doctor_notes,'recent_paid':recent_paid,'kpis':kpis,
        'branch_target':_consultant_branch_target(profile),
        'personal_performance':_personal_consultant_performance(profile),
        'independent_requests':list(
            IndependentTreatmentRequest.objects.filter(
                branch_id=profile.branch_id,consultant=request.user,
            ).select_related('patient','branch','call_center_owner').order_by('-created_at')[:8]
        ),
        'item_kinds':[(key,label) for key,label in ConsultationPlanItem.KIND if key!=DAYA_KIND],
        'device_options':device_options,
        'lipolytic_options':lipolytic_options,
        'body_areas':body_areas,
        'daya_quote_editable':daya_quote_editable,
        'daya_tariff':daya_tariff() if daya_quote_editable and not plan.items.filter(kind=DAYA_KIND).exists() else None,
        'failure_reasons':[
            ('financial','مشکل مالی'),('side_effects','نگرانی از عوارض'),
            ('more_review','نیاز به بررسی بیشتر'),('other','سایر'),
        ],
        'payment_url':(
            f"{reverse('finance_entry')}?appointment={selected.pk}"
            if selected and plan and plan.status in ('finalized','payment_pending','partial_paid') else ''
        ),
    })
