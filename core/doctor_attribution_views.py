from django import forms
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404,redirect,render
from django.urls import reverse
from urllib.parse import urlsplit
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods,require_GET
from .models import FinancialTransaction,DoctorAttributionDecision,AuditLog
from .doctor_receipt_attribution import (clinical_doctor,attribution_edit_allowed,manual_doctor_only_allowed,doctor_choices,snapshot,version,
    annotate_doctor_rows,INLINE_NAME_EVIDENCE)
from .flower_attribution_views import is_approver,is_consultant
from .crm_income_archive import CRM_INCOME_CUTOVER

class DoctorForm(forms.Form):
    doctor=forms.ModelChoiceField(queryset=User.objects.none(),label='پزشک پیشنهادی / منتسب')
    own_patient=forms.ChoiceField(choices=[('', 'انتخاب کنید'),('yes','بیمار اختصاصی پزشک'),('no','بیمار اختصاصی نیست')],label='نوع انتساب')
    evidence=forms.CharField(max_length=500,label='مرجع مستند انتساب (بدون اطلاعات بالینی)',widget=forms.Textarea(attrs={'rows':2}))
    version=forms.CharField(widget=forms.HiddenInput)
    def __init__(self,receipt,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['doctor'].queryset=doctor_choices(receipt)
        self.fields['doctor'].label_from_instance=lambda u:u.get_full_name() or u.username
        if manual_doctor_only_allowed(receipt):
            self.fields['own_patient'].choices=[('', 'انتخاب کنید'),('no','فقط نام پزشک؛ اختصاصی‌بودن هنوز نامشخص است')]

def actors(request,r):
    if request.session.get('impersonator_user_id'):raise PermissionDenied
    a=is_approver(request.user);c=is_consultant(request.user,r)
    if not (a or c) or not attribution_edit_allowed(r):raise PermissionDenied
    return a,c

def result_location(request,approve):
    default=reverse('finance_dashboard')+'#finance-ledger' if approve else reverse('doctor_attribution_mine')
    value=request.POST.get('next','')
    allowed={reverse('finance_dashboard')} if approve else {reverse('doctor_attribution_mine'),reverse('finance_entry')}
    if value.startswith('/') and not value.startswith('//') and url_has_allowed_host_and_scheme(value,allowed_hosts=set()) and urlsplit(value).path in allowed:
        return value.split('#')[0]+('#finance-ledger' if approve else '#today-finance-entries' if urlsplit(value).path==reverse('finance_entry') else '')
    return default

def state(d):
    return {} if d is None else {'doctor_id':d.doctor_id,'own_patient':d.own_patient,'status':d.status,'evidence':d.evidence,
        'receipt_snapshot':d.receipt_snapshot,'proposed_by_id':d.proposed_by_id,'reviewed_by_id':d.reviewed_by_id}

@never_cache
@login_required
@csrf_protect
@require_http_methods(['GET','POST'])
def doctor_attribution(request,pk):
    qs=FinancialTransaction.objects.select_related('branch__country','appointment__doctor_completed_by__profile')
    r=get_object_or_404(qs,pk=pk)
    approve,consultant=actors(request,r)
    d=DoctorAttributionDecision.objects.filter(receipt=r).first()
    clinical,reason=clinical_doctor(r)
    manual_only=manual_doctor_only_allowed(r)
    if consultant and not approve and d and d.status=='approved':raise PermissionDenied
    initial={'doctor':d.doctor_id if d else (clinical.pk if clinical else None),
             'own_patient':'yes' if d and d.own_patient else ('no' if d else ''),
             'evidence':d.evidence if d else '', 'version':version(r,d)}
    form=DoctorForm(r,initial=initial)
    if request.method=='POST':
        with transaction.atomic():
            r=get_object_or_404(qs.select_for_update(of=('self',)),pk=pk)
            approve,consultant=actors(request,r)
            manual_only=manual_doctor_only_allowed(r)
            clinical,reason=clinical_doctor(r)
            d=DoctorAttributionDecision.objects.select_for_update().filter(receipt=r).first()
            if consultant and not approve and d and d.status=='approved':raise PermissionDenied
            action=request.POST.get('action')
            if action not in (('approve','reject') if approve else ('propose',)):raise PermissionDenied
            before=state(d)
            if action=='reject':
                if not d:raise PermissionDenied
                # Idempotent rejection may repeat the exact old request.
                if d.status=='rejected':return redirect(result_location(request,approve))
                if request.POST.get('version')!=version(r,d):return HttpResponse('اطلاعات تغییر کرده است؛ صفحه را تازه‌سازی کنید.',status=409)
                d.status='rejected';d.reviewed_by=request.user;d.reviewed_at=timezone.now()
                d.save(update_fields=['status','reviewed_by','reviewed_at','updated_at'])
            else:
                post=request.POST
                if post.get('inline_name_only')=='1':
                    # A dropdown records only the doctor's name. It may not silently
                    # replace prior documentary evidence or enable own-patient status.
                    if d and d.status!='rejected' and d.evidence!=INLINE_NAME_EVIDENCE:
                        return HttpResponse('این انتساب مستند است؛ بررسی جزئیات لازم است.',status=409)
                    post=post.copy()
                    post['own_patient']='no'
                    post['evidence']=INLINE_NAME_EVIDENCE
                form=DoctorForm(r,post)
                if not form.is_valid():return render(request,'core/doctor_attribution.html',{'form':form,'receipt':r,'approver':approve,'decision':d,'clinical':clinical,'clinical_reason':reason,'manual_only':manual_only},status=400)
                if approve and r.review_status!='approved':return HttpResponse('ابتدا رسید مالی تأیید شود.',status=409)
                values={'doctor':form.cleaned_data['doctor'],'own_patient':form.cleaned_data['own_patient']=='yes',
                    'evidence':form.cleaned_data['evidence'].strip(),'receipt_snapshot':snapshot(r)}
                status='approved' if approve else 'pending'
                if (d and d.status==status and d.doctor_id==values['doctor'].pk
                    and d.own_patient==values['own_patient'] and d.evidence==values['evidence'] and d.receipt_snapshot==values['receipt_snapshot']):
                    return redirect(result_location(request,approve))
                if form.cleaned_data['version']!=version(r,d):return HttpResponse('اطلاعات تغییر کرده است؛ صفحه را تازه‌سازی کنید.',status=409)
                # Own patient requires explicit choice and documentary reason,
                # not just the clinical doctor's completion marker.
                values.update(status=status,proposed_by=request.user,reviewed_by=request.user if approve else None,
                              reviewed_at=timezone.now() if approve else None)
                if d and approve and d.status=='pending' and d.doctor_id==values['doctor'].pk and d.own_patient==values['own_patient'] and d.evidence==values['evidence']:
                    values['proposed_by']=d.proposed_by
                d,_=DoctorAttributionDecision.objects.update_or_create(receipt=r,defaults=values)
            AuditLog.objects.create(actor=request.user,action='doctor_attribution_review' if approve else 'doctor_attribution_proposal',
                path=request.path,method='POST',object_type='DoctorAttributionDecision',object_id=str(r.pk),
                summary='تصمیم پزشک مستقل از گل و مبلغ؛ بدون تغییر مالی',metadata={'before':before,'after':state(d),'identity_missing_manual_only':manual_only})
            return redirect(result_location(request,approve))
    return render(request,'core/doctor_attribution.html',{'form':form,'receipt':r,'approver':approve,'decision':d,'clinical':clinical,'clinical_reason':reason,'manual_only':manual_only})

@never_cache
@login_required
@require_GET
def doctor_attribution_mine(request):
    p=getattr(request.user,'profile',None)
    if not p or not p.is_active or not request.user.is_active or p.role!='consultant' or not p.branch_id or request.session.get('impersonator_user_id'):
        raise PermissionDenied
    qs=FinancialTransaction.objects.filter(recorded_by=request.user,branch_id=p.branch_id,source='manual',entry_type='inc',
        occurred_at__gte=CRM_INCOME_CUTOVER,review_status__in=('approved','pending')).select_related(
        'branch__country','appointment__doctor_completed_by__profile').order_by('-occurred_at','-pk')
    entries=annotate_doctor_rows(qs[:100],request.user)
    return render(request,'core/doctor_attribution_mine.html',{'entries':[r for r in entries if r.doctor_can_edit or r.doctor_decision]})
