from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .family_benefits import can_finalize_payroll, START as FAMILY_START, family_allowance, profile_scope, can_manage_global, can_view_payroll
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .models import (
    Attendance, Branch, EmployeeProfile, FinancialTransaction, PayrollMonthlyAdjustment,
    PayrollRule, PayrollSnapshot, ReferralSale,
)

MONTH_NAMES=[
    'فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور',
    'مهر','آبان','آذر','دی','بهمن','اسفند',
]
ZERO=Decimal('0')


def _payroll_admin(view):
    @wraps(view)
    @login_required
    def wrapper(request,*args,**kwargs):
        if getattr(request,'session',{}).get('impersonator_user_id') or not can_view_payroll(request.user):
            raise PermissionDenied('Payroll access denied.')
        if request.method=='POST' and not can_manage_global(request.user):
            raise PermissionDenied('Payroll is view-only.')
        return view(request,*args,**kwargs)
    return wrapper


def _decimal(value, default=ZERO):
    if value is None:
        return default
    text=str(value).translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    text=text.replace(',','').replace('٬','').strip()
    if not text:
        return default
    try:
        return Decimal(text)
    except (InvalidOperation,ValueError,TypeError):
        return default


def _money(value):
    try:
        if value is None:return '—'
        d=Decimal(value)
        return f'{d:,.1f}' if d!=d.to_integral_value() else f'{d:,.0f}'
    except Exception:
        return '0'


def _month_bounds(jy,jm):
    gy,gm,gd=jalali_to_gregorian(jy,jm,1)
    start=date(gy,gm,gd)
    njy,njm=(jy+1,1) if jm==12 else (jy,jm+1)
    egy,egm,egd=jalali_to_gregorian(njy,njm,1)
    end=date(egy,egm,egd)
    return start,end


def _previous_month(jy,jm,steps=1):
    for _ in range(steps):
        if jm==1:
            jy,jm=jy-1,12
        else:
            jm-=1
    return jy,jm


def _sale_total_toman(profile,rule,start,end):
    source=(rule.commission_source if rule else 'auto') or 'auto'
    if source=='auto':
        if profile.role=='call_center':
            source='call_center'
        elif profile.role=='consultant':
            source='recorded_sale'
        else:
            source='none'
    if source=='none':
        return ZERO

    if source=='call_center':
        start_dt=timezone.make_aware(datetime.combine(start,time.min))
        end_dt=timezone.make_aware(datetime.combine(end,time.min))
        rial=FinancialTransaction.objects.filter(
            entry_type='inc',review_status='approved',
            call_center_owner=profile.user,
            occurred_at__gte=start_dt,occurred_at__lt=end_dt,
        ).aggregate(total=Sum('amount'))['total'] or ZERO
        return (Decimal(rial)/Decimal('10')).quantize(Decimal('1'),rounding=ROUND_HALF_UP)

    total=ReferralSale.objects.filter(
        recorded_by=profile.user,
        status__in=('approved','paid'),
        sale_date__gte=start,sale_date__lt=end,
    ).aggregate(total=Sum('amount'))['total'] or ZERO
    return Decimal(total).quantize(Decimal('1'),rounding=ROUND_HALF_UP)


def _live_payroll_row(profile,start,end):
    rule=PayrollRule.objects.filter(profile=profile).first()
    adjustment=PayrollMonthlyAdjustment.objects.filter(profile=profile,month_start=start).first()

    base=Decimal(rule.base_salary_toman) if rule else ZERO
    percent=Decimal(rule.commission_percent) if rule else ZERO
    sales=_sale_total_toman(profile,rule,start,end)
    returned=Decimal(adjustment.returned_sales_toman) if adjustment else ZERO
    effective_return=min(max(returned,ZERO),max(sales,ZERO))
    commission=(sales*percent/Decimal('100')).quantize(Decimal('1'),rounding=ROUND_HALF_UP)
    return_deduction=(effective_return*percent/Decimal('100')).quantize(Decimal('1'),rounding=ROUND_HALF_UP)

    mission=Decimal(adjustment.mission_toman) if adjustment else ZERO
    bonus=Decimal(adjustment.bonus_toman) if adjustment else ZERO
    absence_deduction=Decimal(adjustment.absence_deduction_toman) if adjustment else ZERO
    late_deduction=Decimal(adjustment.late_deduction_toman) if adjustment else ZERO
    salary_deduction=Decimal(adjustment.salary_deduction_toman) if adjustment else ZERO
    advance=Decimal(adjustment.advance_toman) if adjustment else ZERO
    insurance=Decimal(adjustment.insurance_toman) if adjustment else ZERO

    attendance=Attendance.objects.filter(user=profile.user,date__gte=start,date__lt=end)
    absence_count=attendance.filter(status='absent').count()
    late_count=attendance.filter(status='late').count()
    deductions=return_deduction+absence_deduction+late_deduction+salary_deduction+advance+insurance
    family=family_allowance(profile,start,adjustment)
    net=base+commission+mission+bonus+family['total']-deductions

    return {
        'profile':profile,'rule':rule,'adjustment':adjustment,'closed':False,
        'base':base,'sales':sales,'returned_sales':returned,'percent':percent,
        'commission':commission,'return_deduction':return_deduction,
        'mission':mission,'bonus':bonus,'absence_count':absence_count,'late_count':late_count,
        'absence_deduction':absence_deduction,'late_deduction':late_deduction,
        'salary_deduction':salary_deduction,'advance':advance,'insurance':insurance,
        'deductions':deductions,'net':net,'family_marriage':family['marriage'],'family_child':family['child'],'family_total':family['total'],'family_needs_review':family['needs_review'],'family_fact_id':family.get('fact_id'),'family_rate_id':family.get('rate_id'),
    }


def _payroll_row(profile,start,end,force_live=False):
    if not force_live:
        snap=PayrollSnapshot.objects.filter(profile=profile,month_start=start).first()
        if snap:
            returned=Decimal(snap.returned_sales_toman)
            sales=Decimal(snap.sales_toman)
            percent=Decimal(snap.commission_percent)
            return_deduction=(min(max(returned,ZERO),max(sales,ZERO))*percent/Decimal('100')).quantize(Decimal('1'),rounding=ROUND_HALF_UP)
            deductions=(
                return_deduction+Decimal(snap.absence_deduction_toman)+Decimal(snap.late_deduction_toman)+
                Decimal(snap.salary_deduction_toman)+Decimal(snap.advance_toman)+Decimal(snap.insurance_toman)
            )
            return {
                'profile':profile,'rule':PayrollRule.objects.filter(profile=profile).first(),
                'adjustment':PayrollMonthlyAdjustment.objects.filter(profile=profile,month_start=start).first(),
                'closed':True,'closed_at':snap.closed_at,
                'base':Decimal(snap.base_salary_toman),'sales':sales,'returned_sales':returned,
                'percent':percent,'commission':Decimal(snap.commission_toman),
                'return_deduction':return_deduction,'mission':Decimal(snap.mission_toman),
                'bonus':Decimal(snap.bonus_toman),'absence_count':snap.absence_count,'late_count':snap.late_count,
                'absence_deduction':Decimal(snap.absence_deduction_toman),
                'late_deduction':Decimal(snap.late_deduction_toman),
                'salary_deduction':Decimal(snap.salary_deduction_toman),
                'advance':Decimal(snap.advance_toman),'insurance':Decimal(snap.insurance_toman),
                'deductions':deductions,'net':Decimal(snap.net_salary_toman),
                'family_marriage':Decimal(snap.family_marriage_rial)/10 if snap.family_marriage_rial is not None else None,
                'family_child':Decimal(snap.family_child_rial)/10 if snap.family_child_rial is not None else None,
                'family_total':(Decimal(snap.family_marriage_rial or 0)+Decimal(snap.family_child_rial or 0))/10,
                'family_needs_review':False,
            }
    return _live_payroll_row(profile,start,end)


def _decorate(row):
    row=row.copy()
    for key in (
        'base','sales','returned_sales','commission','return_deduction','mission','bonus',
        'absence_deduction','late_deduction','salary_deduction','advance','insurance','deductions','net','family_marriage','family_child',
    ):
        row[key+'_display']=_money(row[key])
    pct=row.get('percent') or ZERO
    row['percent_display']=f'{pct.normalize()}' if pct else '0'
    return row


def _redirect_period(jy,jm,employee=None,branch=None,anchor=''):
    params={'jy':jy,'jm':jm}
    if employee:
        params['employee']=employee
    if branch:
        params['branch']=branch
    url=reverse('payroll_dashboard')+'?'+urlencode(params)
    return redirect(url+(anchor or ''))


@_payroll_admin
@never_cache
def payroll_dashboard(request):
    from .payroll_participation import participating_profiles
    today=timezone.localdate()
    current_jy,current_jm,_=gregorian_to_jalali(today.year,today.month,today.day)
    try:
        jy=int(request.GET.get('jy') or request.POST.get('jy') or current_jy)
        jm=int(request.GET.get('jm') or request.POST.get('jm') or current_jm)
    except (TypeError,ValueError):
        jy,jm=current_jy,current_jm
    if jm<1 or jm>12 or jy<1390 or jy>1500:
        jy,jm=current_jy,current_jm
    start,end=_month_bounds(jy,jm)

    branch_id=(request.GET.get('branch') or request.POST.get('branch') or '').strip()
    employee_id=(request.GET.get('employee') or request.POST.get('profile_id') or '').strip()

    scope_qs=EmployeeProfile.objects.all()
    if getattr(request,'country_scope',None):scope_qs=scope_qs.filter(country=request.country_scope)
    scope_qs=participating_profiles(scope_qs,start)
    if request.method=='POST':
        action=(request.POST.get('action') or '').strip()
        if action in ('save_rule','save_adjustment') and PayrollSnapshot.objects.filter(month_start=start).exists():
            messages.error(request,'این ماه بسته شده است. برای تغییر حقوق، ابتدا ماه را بازگشایی کنید.')
            return _redirect_period(jy,jm,employee_id or None,branch_id,'#person-detail')
        if action=='save_rule':
            profile=get_object_or_404(scope_qs,pk=request.POST.get('profile_id'),is_active=True)
            rule,_=PayrollRule.objects.get_or_create(profile=profile)
            rule.base_salary_toman=max(_decimal(request.POST.get('base_salary_toman')),ZERO)
            percent=max(_decimal(request.POST.get('commission_percent')),ZERO)
            rule.commission_percent=min(percent,Decimal('100'))
            source=(request.POST.get('commission_source') or 'auto').strip()
            if source not in dict(PayrollRule.COMMISSION_SOURCE):
                source='auto'
            rule.commission_source=source
            rule.note=(request.POST.get('rule_note') or '').strip()[:500]
            rule.updated_by=request.user
            rule.save()
            insured=(request.POST.get('insured') or '').strip()
            profile.is_insured=True if insured=='yes' else False if insured=='no' else None
            profile.save(update_fields=['is_insured'])
            messages.success(request,f'تنظیمات حقوق {profile} ذخیره شد.')
            return _redirect_period(jy,jm,profile.pk,branch_id,'#person-detail')

        if action=='save_adjustment':
            profile=get_object_or_404(scope_qs,pk=request.POST.get('profile_id'),is_active=True)
            adjustment,_=PayrollMonthlyAdjustment.objects.get_or_create(profile=profile,month_start=start)
            fields=(
                'mission_toman','returned_sales_toman','absence_deduction_toman','late_deduction_toman',
                'bonus_toman','salary_deduction_toman','advance_toman','insurance_toman',
            )
            for field in fields:
                setattr(adjustment,field,max(_decimal(request.POST.get(field)),ZERO))
            adjustment.family_benefits_excluded_from_bonus=(profile.user_id!=request.user.pk and request.POST.get('family_benefits_excluded_from_bonus')=='yes')
            adjustment.note=(request.POST.get('adjustment_note') or '').strip()
            adjustment.updated_by=request.user
            adjustment.save()
            messages.success(request,f'اقلام حقوق {MONTH_NAMES[jm-1]} برای {profile} ذخیره شد.')
            return _redirect_period(jy,jm,profile.pk,branch_id,'#person-detail')

        if action=='close_month':
            if start>=FAMILY_START:
                messages.error(request,'محاسبات جدید حقوق از دی در انتظار تطبیق منابع است؛ بستن فیش جدید غیرفعال است.')
                return _redirect_period(jy,jm,None,branch_id)
            if not can_finalize_payroll(request.user):raise PermissionDenied('Payroll finalization restricted')
            if PayrollSnapshot.objects.filter(month_start=start).exists():
                messages.error(request,'این ماه قبلا بسته شده و فیش‌های قطعی تغییر نمی‌کنند.')
                return _redirect_period(jy,jm,None,branch_id)
            profiles=participating_profiles(EmployeeProfile.objects.filter(is_active=True,user__is_active=True).exclude(role='referrer').select_related('user','branch'),start)
            with transaction.atomic():
                rows_to_close=[_live_payroll_row(p,start,end) for p in profiles.select_for_update(of=('self',))]
                if PayrollSnapshot.objects.filter(month_start=start).exists():
                    messages.error(request,'ماه قبلا بسته شده است.')
                    return _redirect_period(jy,jm,None,branch_id)
                if any(r['family_needs_review'] for r in rows_to_close):
                    messages.error(request,'حق تأهل یا اولاد برخی افراد نیازمند احراز است؛ فیش قطعی ثبت نشد.')
                    return _redirect_period(jy,jm,None,branch_id)
                for row in rows_to_close:
                    profile=row['profile']
                    PayrollSnapshot.objects.update_or_create(
                        profile=profile,month_start=start,
                        defaults={
                            'base_salary_toman':row['base'],'sales_toman':row['sales'],
                            'returned_sales_toman':row['returned_sales'],'commission_percent':row['percent'],
                            'commission_toman':row['commission'],'mission_toman':row['mission'],
                            'bonus_toman':row['bonus'],'absence_count':row['absence_count'],
                            'late_count':row['late_count'],'absence_deduction_toman':row['absence_deduction'],
                            'late_deduction_toman':row['late_deduction'],
                            'salary_deduction_toman':row['salary_deduction'],'advance_toman':row['advance'],
                            'insurance_toman':row['insurance'],'net_salary_toman':row['net'],
                            'closed_by':request.user,
                            'family_marriage_rial':row['family_marriage']*10 if row['family_marriage'] is not None else None,
                            'family_child_rial':row['family_child']*10 if row['family_child'] is not None else None,
                            'family_fact_id':row.get('family_fact_id'),'family_rate_id':row.get('family_rate_id'),
                        },
                    )
            messages.success(request,f'حقوق {MONTH_NAMES[jm-1]} {jy} برای همه پرسنل بسته و ثابت شد.')
            return _redirect_period(jy,jm,None,branch_id)

        if action=='reopen_month':
            if not can_finalize_payroll(request.user):raise PermissionDenied('Payroll reopening restricted')
            if start>=FAMILY_START:
                messages.error(request,'فیش قطعی از دی به بعد فقط با نسخه اصلاحی قابل اصلاح است؛ حذف نمی‌شود.')
                return _redirect_period(jy,jm,None,branch_id)
            deleted,_=PayrollSnapshot.objects.filter(month_start=start).delete()
            messages.success(request,f'ماه {MONTH_NAMES[jm-1]} {jy} باز شد ({deleted} رکورد بسته‌شده حذف شد).')
            return _redirect_period(jy,jm,None,branch_id)

    profiles=scope_qs.filter(
        is_active=True,user__is_active=True,
    ).exclude(role='referrer').select_related('user','branch')
    if branch_id.isdigit():
        profiles=profiles.filter(branch_id=int(branch_id))
    profiles=list(profiles.order_by('branch__name','user__last_name','user__first_name','user__username'))

    rows=[_decorate(_payroll_row(profile,start,end)) for profile in profiles]
    total_base=sum((row['base'] for row in rows),ZERO)
    total_commission=sum((row['commission'] for row in rows),ZERO)
    total_bonus=sum((row['bonus']+row['mission']+row['family_total'] for row in rows),ZERO)
    total_deductions=sum((row['deductions'] for row in rows),ZERO)
    total_net=sum((row['net'] for row in rows),ZERO)
    total_sales=sum((row['sales'] for row in rows),ZERO)

    selected=None
    if employee_id.isdigit():
        selected=get_object_or_404(
            scope_qs.select_related('user','branch'),
            pk=int(employee_id),is_active=True,user__is_active=True,
        )
    selected_row=_decorate(_payroll_row(selected,start,end)) if selected else None
    history=[]
    cumulative=None
    if selected:
        for offset in range(0,6):
            hy,hm=_previous_month(jy,jm,offset)
            hs,he=_month_bounds(hy,hm)
            hrow=_decorate(_payroll_row(selected,hs,he)) if PayrollSnapshot.objects.filter(profile=selected,month_start=hs).exists() else {'net':None,'net_display':'—','commission_display':'—','closed':False}
            history.append({
                'jy':hy,'jm':hm,'label':f'{MONTH_NAMES[hm-1]} {hy}',
                'net':hrow['net'],'net_display':hrow['net_display'],
                'commission_display':hrow['commission_display'],'closed':hrow['closed'],
            })
        agg=PayrollMonthlyAdjustment.objects.filter(profile=selected).aggregate(
            bonus=Sum('bonus_toman'),deduction=Sum('salary_deduction_toman'),
            advance=Sum('advance_toman'),insurance=Sum('insurance_toman'),
        )
        cumulative={
            'bonus':_money(agg['bonus'] or 0),'deduction':_money(agg['deduction'] or 0),
            'advance':_money(agg['advance'] or 0),'insurance':_money(agg['insurance'] or 0),
            'absence':Attendance.objects.filter(user=selected.user,status='absent').count(),
            'late':Attendance.objects.filter(user=selected.user,status='late').count(),
        }

    month_options=[]
    for offset in range(0,18):
        oy,om=_previous_month(current_jy,current_jm,offset)
        month_options.append({'jy':oy,'jm':om,'label':f'{MONTH_NAMES[om-1]} {oy}'})

    is_closed=PayrollSnapshot.objects.filter(month_start=start).exists()
    prev_jy,prev_jm=_previous_month(jy,jm,1)
    next_jy,next_jm=(jy+1,1) if jm==12 else (jy,jm+1)

    context={
        'rows':rows,'branches':Branch.objects.filter(is_active=True).order_by('name'),
        'selected_branch':branch_id,'selected':selected,'selected_row':selected_row,
        'history':history,'cumulative':cumulative,'month_options':month_options,
        'jy':jy,'jm':jm,'month_name':MONTH_NAMES[jm-1],'is_closed':is_closed,
        'prev_jy':prev_jy,'prev_jm':prev_jm,'next_jy':next_jy,'next_jm':next_jm,
        'current_jy':current_jy,'current_jm':current_jm,
        'commission_sources':PayrollRule.COMMISSION_SOURCE,
        'payroll_workspace_light':True,'can_manage_global':can_manage_global(request.user),'can_finalize':can_finalize_payroll(request.user) and start<FAMILY_START,'family_reopen_allowed':start<FAMILY_START,'family_review_count':sum(r['family_needs_review'] for r in rows),
        'summary':{
            'base':_money(total_base),'commission':_money(total_commission),
            'extras':_money(total_bonus),'deductions':_money(total_deductions),
            'net':_money(total_net),'sales':_money(total_sales),'count':len(rows),
        },
    }
    return render(request,'core/payroll_dashboard.html',context)
