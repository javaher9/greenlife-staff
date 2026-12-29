from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404,redirect,render
from django.views.decorators.cache import never_cache
from django.utils import timezone
from .forms import JalaliDateField
from .jalali import gregorian_to_jalali
from .models import EmployeeProfile,PayrollSnapshot
from .family_benefits import START,profile_scope
from .family_benefits_models import EmployeeFamilyBenefit

class FamilyBenefitForm(forms.Form):
    effective_month=JalaliDateField(label='تاریخ اثر (اول ماه شمسی)')
    marital_status=forms.ChoiceField(label='وضعیت تأهل',choices=EmployeeFamilyBenefit.MARITAL)
    marriage_eligible=forms.TypedChoiceField(label='مشمول حق تأهل (پس از بررسی استحقاق)',choices=[('','نامعلوم'),('yes','بله'),('no','خیر')],required=False,coerce=lambda v:v=='yes',empty_value=None)
    eligible_children=forms.IntegerField(label='تعداد فرزندان واجد شرایط حق اولاد',min_value=0,max_value=30,required=False,help_text='برای والد مجرد هم مستقل است؛ اگر احراز نشده خالی بگذارید، صفر یعنی بدون فرزند واجد شرایط.')
    separate_from_base=forms.BooleanField(label='تأیید می‌کنم حق تأهل و حق اولاد در حقوق ثابت لحاظ نشده است',required=False)
    def clean_effective_month(self):
        value=self.cleaned_data['effective_month']
        if value<START or gregorian_to_jalali(value.year,value.month,value.day)[2]!=1:
            raise forms.ValidationError('تاریخ اثر باید اول ماه شمسی و از 1405/10/01 باشد.')
        return value
    def clean(self):
        d=super().clean()
        if d.get('marriage_eligible') is True and d.get('marital_status')!='married':
            self.add_error('marriage_eligible','برای حق تأهل، وضعیت متأهل تأییدشده لازم است.')
        return d

@login_required
@never_cache
def employee_family_benefit(request,pk):
    qs=profile_scope(request.user,EmployeeProfile.objects.select_related('user','branch','country'),getattr(request,'country_scope',None)).exclude(role__in=('referrer','scan_station'))
    employee=get_object_or_404(qs,pk=pk)
    if employee.user_id==request.user.pk:raise PermissionDenied('Self-approval forbidden')
    versions=EmployeeFamilyBenefit.objects.filter(profile=employee)
    latest=versions.filter(effective_month__lte=timezone.localdate()).first()
    init=dict(effective_month=START,marital_status='unknown')
    if latest:
        init.update(marital_status=latest.marital_status,marriage_eligible={True:'yes',False:'no',None:''}[latest.marriage_eligible],eligible_children=latest.eligible_children,separate_from_base=latest.separate_from_base)
    form=FamilyBenefitForm(request.POST or None,initial=init)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            locked=get_object_or_404(qs.select_for_update(of=('self',)),pk=pk)
            if PayrollSnapshot.objects.filter(profile=locked,month_start=form.cleaned_data['effective_month']).exists():
                form.add_error('effective_month','این ماه بسته شده است؛ تغییر از ماه باز بعدی ثبت شود.')
            else:
                EmployeeFamilyBenefit.objects.create(profile=locked,verified_by=request.user,**form.cleaned_data)
                messages.success(request,'اطلاعات خانوادگی با تاریخ اثر ثبت شد؛ فیش بسته‌شده تغییر نکرد.')
                return redirect('employee_family_benefit',pk=pk)
    return render(request,'core/family_benefit_form.html',dict(employee=employee,form=form,versions=versions[:12]))
