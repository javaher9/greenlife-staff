from urllib.parse import urlencode
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from django.db.models import Count, Sum
from decimal import Decimal
from .models import EmployeeProfile, Branch, PayrollSnapshot, PayrollRule, PayrollMonthlyAdjustment, LipolyticPerformedSession
from .family_benefits import can_manage_global, can_export_bank_instruction
from .family_benefits_models import FamilyBenefitRate
from .payroll_views import _payroll_admin, _month_bounds, _previous_month, _money, MONTH_NAMES
from .jalali import gregorian_to_jalali
from .payroll_review_models import PayrollReviewVersion,PayrollBankAccount,PayrollEvidenceReview
from .payroll_review_forms import GlobalForm, EmployeeForm, PayrollBankForm, PayrollEvidenceForm, normalize_iban, START
from .payroll_catalog_rates import lipolytic_catalog_rows
from .payroll_calendar import calendar_code
from .payroll_month_preview import preview as calculate_preview, current_facts
from .payroll_review_charts import chart_data
from django.db import transaction
from .credential_security import encrypt_secret, decrypt_secret
from .payroll_participation import participating_profiles, participation_at
from .payroll_review_models import PayrollParticipation
from django import forms

def scope(request):
    qs=EmployeeProfile.objects.all().exclude(role__in=('referrer','scan_station'))
    if getattr(request,'country_scope',None):qs=qs.filter(country=request.country_scope)
    return qs

def period(request):
    now=timezone.localdate()
    y,m,_=gregorian_to_jalali(now.year,now.month,now.day)
    try:
        selected=request.GET.get('period','')
        if selected:
            jy,jm=map(int,selected.split('-'))
        else:
            jy,jm=int(request.GET.get('jy',y)),int(request.GET.get('jm',m))
        if 1390<=jy<=1500 and 1<=jm<=12:y,m=jy,jm
    except (ValueError,TypeError):pass
    return y,m,*_month_bounds(y,m)

def review_query(request,y,m,unit=None):
    """Preserve only the existing list filters and presentation setting."""
    params={'jy':y,'jm':m}
    for key in ('branch','role','payment','group'):
        value=request.GET.get(key,'')
        if value:params[key]=value
    chosen=unit if unit is not None else request.GET.get('unit','million')
    if chosen=='rial':params['unit']='rial'
    return urlencode(params)


def version(profile,month):
    return PayrollReviewVersion.objects.filter(profile=profile,effective_month__lte=month).first()

def save(request,form,profile=None):
    if not can_manage_global(request.user):raise PermissionDenied
    month=form.cleaned_data['effective_month']
    locked=PayrollSnapshot.objects.filter(month_start__gte=month)
    if profile:locked=locked.filter(profile=profile)
    if locked.exists():
        form.add_error('effective_month','برای حفظ فیش بسته، ماه اثر باید پس از آخرین فیش قطعی باشد.')
        return False
    with transaction.atomic():
        PayrollReviewVersion.objects.create(profile=profile,effective_month=month,values=form.serial(),created_by=request.user)
        if profile is None and form.cleaned_data.get('family_rates_confirmed'):
            # Explicit accountant/owner attestation, version retained in general draft audit.
            FamilyBenefitRate.objects.update_or_create(effective_month=month,defaults={
                'marriage_rial':form.cleaned_data['marriage']*Decimal('10'),
                'child_rial':form.cleaned_data['child']*Decimal('10'),
                'approved_by':request.user,'note':'نرخ تأییدشده از تنظیمات حقوق؛ فیش بسته دست‌نخورده.'})

    messages.success(request,'نسخه تنظیمات پیش‌نمایش، با تاریخ اثر ذخیره شد؛ هیچ فیش یا پرداختی تغییر نکرد.')
    return True

def bank_export_records(qs):
    """Only attested closed snapshots and verified direct accounts; no partial bank batch."""
    from .payroll_bank_export import BankExportBlocked, bank_payload, canonical_account
    import os
    bank_rows=[];bank_names=[]
    for snap in qs:
        if not snap.closed_by_id or not snap.closed_at:
            raise BankExportBlocked('closed snapshot approval missing')
        account=PayrollBankAccount.objects.filter(profile=snap.profile).first()
        if not account or not account.verified_by_id or not account.verified_at or account.bank=='unknown':
            raise BankExportBlocked('bank account verification missing')
        if account.bank!='sarmayeh':continue
        name=snap.profile.user.get_full_name().strip()
        if not name or not snap.profile.user.first_name.strip() or not snap.profile.user.last_name.strip():
            raise BankExportBlocked('employee name missing')
        bank_rows.append((decrypt_secret(account.direct_account_cipher),snap.net_salary_toman*Decimal('10')))
        bank_names.append(name)
    source=canonical_account(os.environ.get('PAYROLL_BANK_SOURCE_ACCOUNT',''))
    bank_payload(source,bank_rows)  # validates whole batch including count, duplicate accounts and Rial amounts
    return source,bank_rows,bank_names


def bank_export_ready(request,start):
    if not can_export_bank_instruction(request.user):return False
    from .payroll_bank_export import BankExportBlocked,private_template_config,private_font
    try:
        bank_export_records(PayrollSnapshot.objects.filter(profile__in=participating_profiles(scope(request),start),month_start=start).select_related('profile__user'))
        private_template_config()
        private_font()
        return True
    except BankExportBlocked:
        return False


@_payroll_admin
@never_cache
@require_http_methods(['GET','POST'])
def payroll_review(request):
    y,m,start,end=period(request)
    cfg=version(None,start)
    code=calendar_code(request)
    unit='rial' if request.GET.get('unit')=='rial' else 'million'
    if request.method=='POST' and unit!='rial':raise PermissionDenied('Exact Rial settings mode required.')
    form=GlobalForm(request.POST if request.method=='POST' else None,calendar_code=code,exact_rial=(unit=='rial'),catalog_items=lipolytic_catalog_rows(),initial={**(cfg.values if cfg else {}),'effective_month':max(start,START),'family_rates_confirmed':False})
    if request.method=='POST' and form.is_valid() and save(request,form):
        return redirect(reverse('payroll_review')+'?'+review_query(request,y,m))
    branch=request.GET.get('branch','')
    role=request.GET.get('role','')
    payment=request.GET.get('payment','')
    group=request.GET.get('group','')
    employees=participating_profiles(scope(request),start).filter(is_active=True,user__is_active=True).select_related('branch','user')
    if branch.isdigit():employees=employees.filter(branch_id=int(branch))
    if role in dict(EmployeeProfile.ROLE_CHOICES):employees=employees.filter(role=role)
    prev_start,_=_month_bounds(*_previous_month(y,m))
    rows=[]
    for p in employees.order_by('branch__name','role','user__last_name','user__first_name'):
        v=version(p,start)
        vals=v.values if v else {}
        pay=vals.get('payment','unknown')
        if payment in ('company','other','unknown') and pay!=payment:continue
        row=dict(profile=p,values=vals,pay=pay,insurance=vals.get('insured','yes' if p.is_insured is True else 'no' if p.is_insured is False else 'unknown'),
                 prior=PayrollSnapshot.objects.filter(profile=p,month_start=prev_start).first(),
                 current=PayrollSnapshot.objects.filter(profile=p,month_start=start).first(),
                 legacy=PayrollRule.objects.filter(profile=p).first(),
                 adjustment=PayrollMonthlyAdjustment.objects.filter(profile=p,month_start=start).first(),
                 group=str(p.branch or 'بدون شعبه') if group=='branch' else p.get_role_display() if group=='role' else '')
        if start>=START and not row['current']:
            candidate=calculate_preview(p,start,end,cfg,v)
            row['candidate']=candidate.amounts
            row['candidate_toman']={k:(v/Decimal('10') if v is not None else None) for k,v in candidate.amounts.items()}
            row['candidate_blockers']=len(candidate.blockers)
        rows.append(row)
    if group in ('branch','role'):rows.sort(key=lambda r:r['group'])
    totals={}
    for row in rows:
        agg=totals.setdefault(row['group'],{'closed':Decimal(0),'closed_count':0,'pending_count':0,'known':Decimal(0)})
        if row['current']:
            agg['closed']+=row['current'].net_salary_toman;agg['closed_count']+=1
        else:
            agg['pending_count']+=1
            if row.get('candidate_toman'):agg['known']+=row['candidate_toman']['net_known']
    for row in rows:row['group_total']=totals[row['group']]
    combined={key:sum((v[key] for v in totals.values()),Decimal(0)) for key in ('closed','closed_count','pending_count','known')}

    periods=[]
    now=timezone.localdate();ty,tm,_=gregorian_to_jalali(now.year,now.month,now.day)
    for offset in range(18):
        hy,hm=_previous_month(ty,tm,offset)
        periods.append({'year':hy,'month':hm,'label':f'{MONTH_NAMES[hm-1]} {hy}'})
    if not any((o['year'],o['month'])==(y,m) for o in periods):
        periods.insert(0,{'year':y,'month':m,'label':f'{MONTH_NAMES[m-1]} {y}'})
    prev_y,prev_m=_previous_month(y,m)
    next_y,next_m=(y+1,1) if m==12 else (y,m+1)
    last_y,last_m=_previous_month(ty,tm)
    return render(request,'core/payroll_review.html',dict(periods=periods,form=form,cfg=cfg,payroll_calendar_code=code,rows=rows,y=y,m=m,branch=branch,role=role,payment=payment,group=group,
       payroll_workspace_light=True,summary=combined,roles=EmployeeProfile.ROLE_CHOICES,branches=Branch.objects.filter(is_active=True),can_edit=can_manage_global(request.user),can_bank_export=bank_export_ready(request,start),
       unit=unit,unit_label='ریال' if unit=='rial' else 'میلیون تومان',current_query=review_query(request,y,m),
       rial_query=review_query(request,y,m,'rial'),million_query=review_query(request,y,m,'million'),settings_open=request.GET.get('settings')=='1',
       prior_query=review_query(request,prev_y,prev_m) if prev_y>=1390 else '',
       next_query=review_query(request,next_y,next_m) if next_y<=1500 else '',
       this_month_query=review_query(request,ty,tm),last_month_query=review_query(request,last_y,last_m),
       toggle_query=review_query(request,y,m,'million' if unit=='rial' else 'rial')))

@_payroll_admin
@never_cache
@require_http_methods(['GET','POST'])
def payroll_review_employee(request,pk):
    p=get_object_or_404(scope(request).select_related('user','branch'),pk=pk)
    y,m,start,end=period(request)
    code=calendar_code(request,p)
    today=timezone.localdate()
    cy,cm,_=gregorian_to_jalali(today.year,today.month,today.day)
    current_start,_=_month_bounds(cy,cm)
    policy=participation_at(p,start)
    excluded=bool(policy and not policy.included)
    class ParticipationForm(forms.Form):
        included=forms.ChoiceField(label='حضور در فهرست حقوق',choices=[('yes','شامل'),('no','خارج از فهرست')])
        reason=forms.CharField(label='علت (بدون اطلاعات بانکی یا حساس)',max_length=500)
        attested=forms.BooleanField(label='تأیید می‌کنم فقط فهرست و خروجی حقوق تغییر می‌کند، نه حساب کاربری یا فیش قطعی')
    policy_action=request.method=='POST' and request.POST.get('action')=='payroll_participation'
    participation_form=ParticipationForm(request.POST if policy_action else None,initial={'included':'no' if excluded else 'yes'})
    if policy_action:
        if not can_manage_global(request.user) or start!=current_start:raise PermissionDenied
        if participation_form.is_valid():
            with transaction.atomic():
                EmployeeProfile.objects.select_for_update().get(pk=p.pk)
                included=participation_form.cleaned_data['included']=='yes'
                latest=participation_at(p,start)
                if included!=(latest.included if latest else True):
                    PayrollParticipation.objects.create(profile=p,effective_month=start,included=included,reason=participation_form.cleaned_data['reason'],created_by=request.user)
            messages.success(request,'وضعیت فهرست حقوق ذخیره شد؛ حساب کاربری، فیش قطعی و پرداخت تغییر نکرد.')
            return redirect(reverse('payroll_review_employee',args=[pk])+'?'+review_query(request,y,m))
    if excluded and request.method=='POST' and not policy_action:raise PermissionDenied('Excluded payroll profile is historical only.')
    v=version(p,start)
    init=dict(base_mode='unknown',base_plan='unknown',rate_branch='unknown',sales_mode='unknown',payment='unknown',insured='yes' if p.is_insured is True else 'no' if p.is_insured is False else 'unknown',
              attendance_deduction='off',optional_overtime='off',daily_target='off')
    if v:init.update(v.values)
    init['effective_month']=max(start,START)
    evidence_action=request.method=='POST' and request.POST.get('action')=='review_evidence'
    evidence_form=PayrollEvidenceForm(request.POST if evidence_action else None,calendar_code=code,catalog_items=lipolytic_catalog_rows(branch_id=p.branch_id),initial={'event_date':max(start,START)})
    if evidence_action and evidence_form.is_valid():
        if not can_manage_global(request.user) or p.user_id==request.user.pk:raise PermissionDenied
        data=evidence_form.cleaned_data
        day=data['event_date']
        if not start<=day<end or day<START or day>timezone.localdate():
            evidence_form.add_error('event_date','مدرک باید داخل ماه انتخابی و مربوط به روز گذشته یا امروز باشد.')
        else:
            with transaction.atomic():
                EmployeeProfile.objects.select_for_update().get(pk=p.pk)
                if PayrollSnapshot.objects.filter(profile=p,month_start=start).exists():
                    evidence_form.add_error('event_date','فیش این ماه بسته است؛ مدرک جدید ثبت نمی‌شود.')
                elif data['kind'] in ('attendance','attendance_minutes') and data['decision']=='approved' and not data['source_ref'].startswith('attendance:'):
                    evidence_form.add_error('source_ref','شناسه نسخه سند حضور را از جدول رسیدگی حضور پایین کپی کنید.')
                elif data['kind'] in ('return','super_payment','meso_rx','meso_sale','salary_paid') and PayrollEvidenceReview.objects.filter(kind=data['kind'],source_ref=data['source_ref']).exclude(profile=p).exists():
                    evidence_form.add_error('source_ref','این شناسه سند برای فرد دیگری ثبت شده؛ ابتدا مغایرت را بررسی کنید.')
                else:
                    PayrollEvidenceReview.objects.create(profile=p,reviewed_by=request.user,**{k:data[k] for k in ('event_date','kind','source_ref','decision','value','note')})
                    messages.success(request,'مدرک بررسی ثبت شد؛ هیچ فیش قطعی یا پرداختی ساخته نشد.')
                    return redirect(reverse('payroll_review_employee',args=[pk])+'?'+review_query(request,y,m))
    bank_action=request.method=='POST' and request.POST.get('action')=='verify_iban'
    bank=PayrollBankAccount.objects.filter(profile=p).first() if not excluded else None
    bank_form=PayrollBankForm(request.POST if bank_action else None,initial={'bank':bank.bank if bank else 'unknown'})
    if bank_action and bank_form.is_valid():
        if not can_manage_global(request.user) or p.user_id==request.user.pk:raise PermissionDenied
        iban=bank_form.cleaned_data['iban']
        direct=bank_form.cleaned_data['direct_account']
        PayrollBankAccount.objects.create(profile=p,bank=bank_form.cleaned_data['bank'],direct_account_cipher=encrypt_secret(direct),direct_account_last4=direct[-4:],iban_cipher=encrypt_secret(iban),last4=iban[-4:],verified_by=request.user)
        messages.success(request,'اطلاعات بانکی با تأیید شما ذخیره شد؛ هیچ وجهی انتقال داده نشد.')
        return redirect(reverse('payroll_review_employee',args=[pk])+'?'+review_query(request,y,m))
    bank=PayrollBankAccount.objects.filter(profile=p).first() if not excluded else None
    form=EmployeeForm(request.POST if request.method=='POST' and not bank_action and not evidence_action and not policy_action else None,calendar_code=code,exact_rial=True,initial=init)
    if request.method=='POST' and not bank_action and not evidence_action and not policy_action and form.is_valid() and save(request,form,p):
        return redirect(reverse('payroll_review_employee',args=[pk])+'?'+review_query(request,y,m))
    history=[]
    for offset in range(11,-1,-1):
        hy,hm=_previous_month(y,m,offset)
        hs,_=_month_bounds(hy,hm)
        snap=PayrollSnapshot.objects.filter(profile=p,month_start=hs).first()
        history.append(dict(label=f'{MONTH_NAMES[hm-1]} {hy}',snap=snap))
    # No receipt model has stable approved payroll-person bindings; don't infer payment by closed snapshots.
    # This verified clinical fact is shown as an injection commission candidate only.
    sessions=(LipolyticPerformedSession.objects.filter(performer=p.user,performed_on__gte=start,performed_on__lt=end,status='confirmed',review_status='approved')
              .values('protocol_snapshot','candidate_rate_toman').annotate(count=Count('pk'),subtotal=Sum('candidate_rate_toman')).order_by('protocol_snapshot'))
    candidate=calculate_preview(p,start,end,version(None,start),v) if not excluded and start>=START and not PayrollSnapshot.objects.filter(profile=p,month_start=start).exists() else None
    evidence=current_facts(p,start,end) if not excluded and start>=START else []
    if excluded:sessions=[];bank=None;form=None;evidence_form=None;bank_form=None
    return render(request,'core/payroll_review_employee.html',dict(p=p,form=form,v=v,payroll_calendar_code=code,history=history,charts=chart_data(history),sessions=sessions,y=y,m=m,candidate=candidate,evidence_form=evidence_form,evidence=evidence,
        current_query=review_query(request,y,m),payroll_workspace_light=True,legacy=PayrollRule.objects.filter(profile=p).first() if not excluded else None,can_edit=can_manage_global(request.user) and not excluded,bank_form=bank_form,bank=bank,bank_edit=not excluded and can_manage_global(request.user) and p.user_id!=request.user.pk,excluded=excluded,policy=policy,participation_form=participation_form,can_edit_participation=can_manage_global(request.user) and start==current_start))

@_payroll_admin
@never_cache
@require_http_methods(['GET','POST'])
def payroll_review_export(request,kind):
    """Internal verified closed snapshots; bank instruction requires separate authorization. No transfer."""
    if not can_manage_global(request.user):raise PermissionDenied
    from django.http import HttpResponse
    from django.utils.html import escape
    from xml.sax.saxutils import escape as xescape
    from io import BytesIO
    from zipfile import ZipFile, ZIP_DEFLATED
    y,m,start,end=period(request)
    if (kind=='bank' and request.method!='POST') or (kind!='bank' and request.method!='GET'):
        return HttpResponse(status=405)
    qs=PayrollSnapshot.objects.filter(profile__in=participating_profiles(scope(request),start),month_start=start).select_related('profile__user','profile__branch').order_by('profile__branch__name','profile__user__last_name')
    if kind=='bank':
        if not can_export_bank_instruction(request.user):raise PermissionDenied('Bank instruction export restricted')
        from .payroll_bank_export import paired_zip, BankExportBlocked
        try:
            source,bank_rows,bank_names=bank_export_records(qs)
            today=timezone.localdate();dy,dm,dd=gregorian_to_jalali(today.year,today.month,today.day)
            data=paired_zip(source,bank_rows,f'{y}-{m:02d}',bank_names,f'{dy:04d}/{dm:02d}/{dd:02d}')
        except BankExportBlocked:
            return HttpResponse('فایل بانک ساخته نشد؛ فیش قطعی تأییدشده، حساب مستقیم، و قالب امضاشده خصوصی یا مبلغ‌ها را بررسی کنید.',status=409,content_type='text/plain; charset=utf-8')
        response=HttpResponse(data,content_type='application/zip')
        response['Content-Disposition']=f'attachment; filename="sarmayeh-payroll-{y}-{m:02d}.zip"'
        return response
    records=[]
    for s in qs:
        account=PayrollBankAccount.objects.filter(profile=s.profile).first()
        # Missing or corrupt/inaccessible encrypted account blocks any download, rather than a partial pay list.
        iban=normalize_iban(decrypt_secret(account.iban_cipher)) if account else ''
        if not iban:
            return HttpResponse('شبای تأییدشده برای همه پرسنل موجود نیست؛ فایل ناقص ساخته نشد.',status=409,content_type='text/plain; charset=utf-8')
        name=s.profile.user.get_full_name().strip()
        if not name or not s.profile.user.first_name.strip() or not s.profile.user.last_name.strip():
            return HttpResponse('نام و نام خانوادگی کامل پرسنل در پرونده ثبت نشده است.',status=409,content_type='text/plain; charset=utf-8')
        records.append((Decimal(len(records)+1),name,iban,s.net_salary_toman*Decimal('10')))

    if not records:
        return HttpResponse('برای این ماه هیچ فیش قطعی قابل خروجی نیست.',status=409,content_type='text/plain; charset=utf-8')
    headers=('ردیف','نام پرسنل','شماره شبا','حقوق خالص (ریال)')
    if kind=='pdf':
        # Actual internal PDF, never bank stamp/signature; validated private font.
        from .payroll_bank_export import ordinary_payroll_pdf,private_font,BankExportBlocked
        try:data=ordinary_payroll_pdf(records,f'{y}/{m:02d}',private_font())
        except BankExportBlocked:
            # Browser print page remains an explicitly labeled fallback only.
            return render(request,'core/payroll_review_print.html',{'headers':headers,'records':records,'y':y,'m':m,'fallback':True})
        response=HttpResponse(data,content_type='application/pdf')
        response['Content-Disposition']=f'attachment; filename="closed-payroll-{y}-{m:02d}.pdf"'
        return response
    if kind!='excel':return HttpResponse(status=404)
    parts=[]
    for i, row in enumerate([headers,*records],1):
        cells=[]
        for j,value in enumerate(row):
            ref=f'{chr(65+j)}{i}'
            if isinstance(value,Decimal):cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{xescape(str(value))}</t></is></c>')
        parts.append(f'<row r="{i}">{"".join(cells)}</row>')
    root='http://schemas.openxmlformats.org'
    main=root+'/spreadsheetml/2006/main'
    rel=root+'/officeDocument/2006/relationships'
    pack=root+'/package/2006/relationships'
    content=root+'/package/2006/content-types'
    out=BytesIO()
    with ZipFile(out,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',f'<Types xmlns="{content}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr('_rels/.rels',f'<Relationships xmlns="{pack}"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets><sheet name="فیش‌های قطعی (ریال)" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{pack}"><Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{main}"><sheetViews><sheetView workbookViewId="0" rightToLeft="1"/></sheetViews><sheetData>{"".join(parts)}</sheetData></worksheet>')
    resp=HttpResponse(out.getvalue(),content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition']=f'attachment; filename="closed-payroll-{y}-{m:02d}.xlsx"'
    return resp
