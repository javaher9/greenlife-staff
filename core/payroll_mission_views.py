from datetime import timedelta
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError,transaction
from django.shortcuts import get_object_or_404,redirect,render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods,require_POST
from .models import LeaveRequest,EmployeeProfile,PayrollSnapshot
from .payroll_review_models import PayrollMissionDay
from .family_benefits import can_manage_global
from .payroll_review_forms import START
from .payroll_views import _month_bounds
from .jalali import gregorian_to_jalali

def active_profile(request):
    p=getattr(request.user,'profile',None)
    if not request.user.is_active or not p or not p.is_active or not p.branch_id or p.role in ('scan_station','referrer') or request.session.get('impersonator_user_id'):
        raise PermissionDenied
    if getattr(request,'country_scope',None) and p.country_id!=getattr(request.country_scope,'pk',request.country_scope):
        raise PermissionDenied
    return p

def can_review_mission(user,profile,row):
    return bool(user.is_active and profile.is_active and row.profile.user_id!=user.pk and
        (can_manage_global(user) or profile.role=='manager' and profile.branch_id==row.branch_id))

def valid_mission_day(row):
    q=row.request
    return bool(row.status=='approved' and row.reviewed_by_id and row.reviewed_by_id!=row.profile.user_id and row.reviewed_at
        and q.request_type=='mission' and q.status=='approved' and q.reviewed_by_id and q.reviewed_by_id!=row.profile.user_id
        and q.user_id==row.profile.user_id and q.start_date<=row.day<=q.end_date and row.day<=timezone.localdate())

def locked(profile,day):
    y,m,_=gregorian_to_jalali(day.year,day.month,day.day)
    start,_=_month_bounds(y,m)
    return PayrollSnapshot.objects.filter(profile=profile,month_start=start).exists()

class MissionForm(forms.Form):
    request=forms.ModelChoiceField(label='درخواست مأموریت تأییدشده',queryset=LeaveRequest.objects.none(),empty_label='انتخاب درخواست')
    day=forms.DateField(label='تاریخ واقعی انجام (میلادی)',widget=forms.DateInput(attrs={'type':'date'}))
    driving=forms.BooleanField(label='در این روز رانندگی کردم',required=False)
    destination=forms.CharField(label='مقصد',max_length=140)
    completion_note=forms.CharField(label='شرح انجام / شناسه مدرک',max_length=500,widget=forms.Textarea(attrs={'rows':2}))
    def __init__(self,*args,profile,**kwargs):
        super().__init__(*args,**kwargs);self.profile=profile
        self.fields['request'].label_from_instance=lambda r:f'ماموریت {r.start_date} تا {r.end_date} · {r.reason[:60]}'
        self.fields['request'].queryset=LeaveRequest.objects.filter(user=profile.user,request_type='mission',
            status='approved',reviewed_by__isnull=False,end_date__gte=START).exclude(reviewed_by=profile.user).order_by('-start_date')
    def clean(self):
        d=super().clean();q,day=d.get('request'),d.get('day')
        if q and day and not max(START,q.start_date)<=day<=min(timezone.localdate(),q.end_date):
            self.add_error('day','فقط روز انجام شده در بازه مأموریت تأییدشده ثبت شود.')
        return d

@login_required
@never_cache
@require_http_methods(['GET','POST'])
def mission_workspace(request):
    p=active_profile(request)
    form=MissionForm(request.POST if request.method=='POST' else None,profile=p)
    if request.method=='POST' and form.is_valid():
        data=form.cleaned_data;day=data['day']
        try:
            with transaction.atomic():
                EmployeeProfile.objects.select_for_update().get(pk=p.pk)
                q=LeaveRequest.objects.select_for_update().get(pk=data['request'].pk)
                # Revalidate approved plan after the lock.
                if q.request_type!='mission' or q.status!='approved' or q.user_id!=p.user_id or not q.reviewed_by_id or q.reviewed_by_id==p.user_id or not q.start_date<=day<=q.end_date or locked(p,day):
                    form.add_error('request','درخواست یا ماه بسته است؛ روز جدید ثبت نشد.')
                elif PayrollMissionDay.objects.filter(profile=p,day=day).exists():
                    form.add_error('day','برای این روز رکورد وجود دارد؛ دوباره ثبت نکنید.')
                else:
                    PayrollMissionDay.objects.create(profile=p,branch=p.branch,**data)
                    messages.success(request,'ثبت انجام مأموریت برای بررسی مدیر ارسال شد.')
                    return redirect('payroll_mission_workspace')
        except IntegrityError:form.add_error('day','برای این روز رکورد از قبل ثبت شده است.')
    rows=PayrollMissionDay.objects.filter(profile=p).select_related('request','reviewed_by')[:100]
    queue=PayrollMissionDay.objects.none()
    if can_manage_global(request.user):
        queue=PayrollMissionDay.objects.filter(status='pending').exclude(profile=p)
        if getattr(request,'country_scope',None):queue=queue.filter(profile__country=request.country_scope)
    elif p.role=='manager':
        queue=PayrollMissionDay.objects.filter(status='pending',branch=p.branch).exclude(profile=p)
    queue=queue.select_related('profile__user','branch','request')[:100]
    return render(request,'core/payroll_mission_workspace.html',dict(form=form,rows=rows,queue=queue))

@login_required
@never_cache
@require_POST
def mission_review(request,pk):
    p=active_profile(request)
    with transaction.atomic():
        row=get_object_or_404(PayrollMissionDay.objects.select_for_update().select_related('profile__user','request'),pk=pk)
        if not can_review_mission(request.user,p,row):raise PermissionDenied
        if getattr(request,'country_scope',None) and row.profile.country_id!=getattr(request.country_scope,'pk',request.country_scope):raise PermissionDenied
        action=request.POST.get('decision','')
        note=(request.POST.get('note','') or '').strip()
        if action not in ('approved','rejected') or not note or len(note)>500 or row.status!='pending':
            messages.error(request,'نتیجه یا توضیح بررسی نامعتبر است.');return redirect('payroll_mission_workspace')
        if locked(row.profile,row.day) or row.day>timezone.localdate() or row.request.status!='approved':
            messages.error(request,'مأموریت یا ماه قابل تأیید نیست.');return redirect('payroll_mission_workspace')
        row.status=action;row.reviewed_by=request.user;row.reviewed_at=timezone.now();row.review_note=note
        row.save(update_fields=['status','reviewed_by','reviewed_at','review_note'])
    messages.success(request,'نتیجه بررسی مأموریت ثبت شد؛ هیچ فیش یا پرداختی نهایی نشده است.')
    return redirect('payroll_mission_workspace')
