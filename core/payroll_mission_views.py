from datetime import timedelta
from urllib.parse import urlencode
from django.urls import reverse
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
    user=getattr(request,'user',None)
    p=getattr(user,'profile',None)
    if not user or not user.is_authenticated or not user.is_active or not p or not p.is_active or not p.branch_id or p.role in ('scan_station','referrer') or getattr(request,'session',{}).get('impersonator_user_id'):
        raise PermissionDenied
    if getattr(request,'country_scope',None) and p.country_id!=getattr(request.country_scope,'pk',request.country_scope):
        raise PermissionDenied
    return p

def mission_workspace_allowed(request):
    # Navigation and direct URL share precisely the original active profile gate.
    try:
        active_profile(request)
    except PermissionDenied:
        return False
    return True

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

from .payroll_calendar import calendar_code, configure_date, display_date

class MissionForm(forms.Form):
    request=forms.ModelChoiceField(label='درخواست مأموریت تأییدشده',queryset=LeaveRequest.objects.none(),empty_label='انتخاب درخواست')
    day=forms.DateField(label='تاریخ واقعی انجام (میلادی)',widget=forms.DateInput(attrs={'type':'date'}))
    driving=forms.BooleanField(label='در این روز رانندگی کردم',required=False)
    destination=forms.CharField(label='مقصد',max_length=140)
    completion_note=forms.CharField(label='شرح انجام / شناسه مدرک',max_length=500,widget=forms.Textarea(attrs={'rows':2}))
    def __init__(self,*args,profile,**kwargs):
        super().__init__(*args,**kwargs);self.profile=profile
        code=calendar_code(None,profile)
        configure_date(self,"day","تاریخ واقعی انجام (شمسی)",code)
        self.fields['request'].label_from_instance=lambda r:f'ماموریت {display_date(r.start_date,code)} تا {display_date(r.end_date,code)} · {r.reason[:60]}'
        self.fields['request'].queryset=LeaveRequest.objects.filter(user=profile.user,request_type='mission',
            status='approved',reviewed_by__isnull=False,end_date__gte=START).exclude(reviewed_by=profile.user).order_by('-start_date')
    def clean(self):
        d=super().clean();q,day=d.get('request'),d.get('day')
        if q and day and not max(START,q.start_date)<=day<=min(timezone.localdate(),q.end_date):
            self.add_error('day','فقط روز انجام شده در بازه مأموریت تأییدشده ثبت شود.')
        return d

class MissionFilterForm(forms.Form):
    from_day=forms.DateField(label='از تاریخ انجام (میلادی)',required=False,input_formats=['%Y-%m-%d'],widget=forms.DateInput(format='%Y-%m-%d',attrs={'type':'date'}))
    to_day=forms.DateField(label='تا تاریخ انجام (میلادی)',required=False,input_formats=['%Y-%m-%d'],widget=forms.DateInput(format='%Y-%m-%d',attrs={'type':'date'}))
    status=forms.ChoiceField(label='وضعیت روزهای من',required=False,choices=[('', 'همه'),*PayrollMissionDay._meta.get_field('status').choices])
    def __init__(self,*args,calendar_code="IR",**kwargs):
        super().__init__(*args,**kwargs)
        configure_date(self,"from_day","از تاریخ انجام (شمسی)",calendar_code)
        configure_date(self,"to_day","تا تاریخ انجام (شمسی)",calendar_code)
    def clean(self):
        d=super().clean()
        if d.get('from_day') and d.get('to_day') and d['from_day']>d['to_day']:
            self.add_error('to_day','تاریخ پایان نباید قبل از شروع باشد.')
        return d

def mission_filters(request):
    form=MissionFilterForm(request.GET,calendar_code=calendar_code(request,getattr(request.user,"profile",None)))
    values=form.cleaned_data if form.is_valid() else {}
    params={k:(v.isoformat() if hasattr(v,'isoformat') else v) for k,v in values.items() if v}
    return form,values,urlencode(params)

def mission_redirect(request):
    _,_,query=mission_filters(request)
    return redirect(reverse('payroll_mission_workspace')+('?' + query if query else ''))

def date_filter(qs,values):
    if values.get('from_day'):qs=qs.filter(day__gte=values['from_day'])
    if values.get('to_day'):qs=qs.filter(day__lte=values['to_day'])
    return qs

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
                    return mission_redirect(request)
        except IntegrityError:form.add_error('day','برای این روز رکورد از قبل ثبت شده است.')
    filters,values,current_query=mission_filters(request)
    rows=date_filter(PayrollMissionDay.objects.filter(profile=p),values)
    if values.get('status'):rows=rows.filter(status=values['status'])
    rows=rows.select_related('request','reviewed_by','profile__country','branch__country')[:100]
    queue=PayrollMissionDay.objects.none()
    if can_manage_global(request.user):
        queue=PayrollMissionDay.objects.filter(status='pending').exclude(profile=p)
    elif p.role=='manager':
        queue=PayrollMissionDay.objects.filter(status='pending',branch=p.branch).exclude(profile=p)
    # Display must not include a row the existing country-scope review guard denies.
    if getattr(request,'country_scope',None):queue=queue.filter(profile__country=request.country_scope)
    can_review=can_manage_global(request.user) or p.role=='manager'
    pending_total=queue.count() if can_review else 0
    queue=date_filter(queue,values).select_related('profile__user','profile__country','branch__country','request')[:100]
    return render(request,'core/payroll_mission_workspace.html',dict(form=form,rows=rows,queue=queue,
                  filters=filters,current_query=current_query,can_review=can_review,pending_total=pending_total))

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
            messages.error(request,'نتیجه یا توضیح بررسی نامعتبر است.');return mission_redirect(request)
        if locked(row.profile,row.day) or row.day>timezone.localdate() or row.request.status!='approved':
            messages.error(request,'مأموریت یا ماه قابل تأیید نیست.');return mission_redirect(request)
        row.status=action;row.reviewed_by=request.user;row.reviewed_at=timezone.now();row.review_note=note
        row.save(update_fields=['status','reviewed_by','reviewed_at','review_note'])
    messages.success(request,'نتیجه بررسی مأموریت ثبت شد؛ هیچ فیش یا پرداختی نهایی نشده است.')
    return mission_redirect(request)
