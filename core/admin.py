from django.contrib import admin
from .models import Country,Branch,EmployeeProfile,Task,Announcement,DailyReport,SOPDocument,LeaveRequest,Attendance, JobDutyTemplate, Guideline, GuidelineAcknowledgement, DeviceIssue
@admin.register(Country)
class CountryAdmin(admin.ModelAdmin):
    list_display=('flag_emoji','code','name_local','name_english','primary_language','currency_code','timezone','is_active','sort_order')
    list_filter=('is_active','primary_language','currency_code')
    search_fields=('code','name_local','name_english')
    list_editable=('is_active','sort_order')


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display=('name','country','is_active','geofence_enabled','attendance_radius_m','latitude','longitude')
    list_filter=('country','is_active','geofence_enabled')
    list_editable=('geofence_enabled','attendance_radius_m')

@admin.register(EmployeeProfile)
class EmployeeProfileAdmin(admin.ModelAdmin):
    list_display=('user','country','branch','role','preferred_language','preferred_theme','job_title','shift_group','can_register_instagram_dm_lead','remote_attendance_enabled','can_record_skin_care','can_use_sales_network','is_active')
    list_filter=('country','branch','role','preferred_language','preferred_theme','shift_group','can_register_instagram_dm_lead','remote_attendance_enabled','can_record_skin_care','can_use_sales_network','is_active')
    search_fields=('user__username','user__first_name','user__last_name','job_title','employee_code')
    autocomplete_fields=('user',)

admin.site.register(Task); admin.site.register(Announcement); admin.site.register(SOPDocument); admin.site.register(LeaveRequest)
@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display=('user','branch','date','check_in','check_out','status','check_in_location_status','check_in_distance_m')
    list_filter=('branch','date','status','check_in_location_status')
    search_fields=('user__username','user__first_name','user__last_name')
@admin.register(DailyReport)
class DailyReportAdmin(admin.ModelAdmin):
    list_display=('user','branch','process_status','created_at'); list_filter=('branch','process_status','created_at'); search_fields=('user__username','user__first_name','user__last_name','text','transcript','ai_summary')

from .models import KPIRecord, ScoreEvent
admin.site.register(KPIRecord)
admin.site.register(ScoreEvent)

from .models import FinancialTransaction, IntegrationSyncLog
admin.site.register(FinancialTransaction)
admin.site.register(IntegrationSyncLog)

from .models import WorkShift, ShiftAssignment, ShiftGroup, BranchWorkSchedule, EmployeeWorkSchedule, AttendanceCorrectionRequest, StaffNotification
@admin.register(WorkShift)
class WorkShiftAdmin(admin.ModelAdmin):
    list_display=('name','branch','start_time','end_time','grace_minutes','report_required','is_active')
    list_filter=('branch','is_active','report_required')
    search_fields=('name','branch__name')

@admin.register(ShiftGroup)
class ShiftGroupAdmin(admin.ModelAdmin):
    list_display=('name','branch','default_shift','is_active')
    list_filter=('branch','is_active')
    search_fields=('name',)
    autocomplete_fields=('default_shift',)

@admin.register(ShiftAssignment)
class ShiftAssignmentAdmin(admin.ModelAdmin):
    list_display=('user','shift','date','created_by')
    list_filter=('shift__branch','date','shift')
    search_fields=('user__username','user__first_name','user__last_name')
@admin.register(BranchWorkSchedule)
class BranchWorkScheduleAdmin(admin.ModelAdmin):
    list_display=('branch','weekday','is_working','start_time','end_time','effective_from','effective_until')
    list_filter=('branch','weekday','is_working')

@admin.register(EmployeeWorkSchedule)
class EmployeeWorkScheduleAdmin(admin.ModelAdmin):
    list_display=('user','weekday','is_working','start_time','end_time','effective_from','effective_until')
    list_filter=('weekday','is_working','user__profile__branch')
    search_fields=('user__username','user__first_name','user__last_name')
admin.site.register(AttendanceCorrectionRequest)
admin.site.register(StaffNotification)

from .models import (
    CampSite, CampMembership, CampPurchaseRequest, CampInvoice,
    CampInventoryItem, CampInventoryMovement, CampWorker, CampWorkerAttendance,
    CampProject, CampDailyTask, CampFoodPlan, CampDailyPhoto, CampCommanderCheck
)
admin.site.register(CampSite)
admin.site.register(CampMembership)
admin.site.register(CampPurchaseRequest)
admin.site.register(CampInvoice)
admin.site.register(CampInventoryItem)
admin.site.register(CampInventoryMovement)
admin.site.register(CampWorker)
admin.site.register(CampWorkerAttendance)
admin.site.register(CampProject)
admin.site.register(CampDailyTask)
admin.site.register(CampFoodPlan)
admin.site.register(CampDailyPhoto)
admin.site.register(CampCommanderCheck)


@admin.register(JobDutyTemplate)
class JobDutyTemplateAdmin(admin.ModelAdmin):
    list_display=('title','branch','job_title','is_active')
    list_filter=('branch','is_active')
    search_fields=('title','job_title','description')

@admin.register(Guideline)
class GuidelineAdmin(admin.ModelAdmin):
    list_display=('title','audience','branch','job_title','is_required','is_active','published_at')
    list_filter=('audience','branch','is_required','is_active')
    search_fields=('title','body','job_title')

@admin.register(GuidelineAcknowledgement)
class GuidelineAcknowledgementAdmin(admin.ModelAdmin):
    list_display=('guideline','user','acknowledged_at')
    list_filter=('guideline','acknowledged_at')
    search_fields=('user__username','user__first_name','user__last_name','guideline__title')


@admin.register(DeviceIssue)
class DeviceIssueAdmin(admin.ModelAdmin):
    list_display=('device_name','reporter','branch','status','created_at','resolved_at')
    list_filter=('status','branch','created_at')
    search_fields=('device_name','description','reporter__username','reporter__first_name','reporter__last_name')


from .models import ReferralProfile, ReferralLead, ReferralSale

@admin.register(ReferralProfile)
class ReferralProfileAdmin(admin.ModelAdmin):
    list_display=('user','referral_code','sponsor','phone','is_active','sync_status','created_at')
    list_filter=('is_active','sync_status','created_at')
    search_fields=('user__first_name','user__last_name','user__username','phone','referral_code','crm_id')
    autocomplete_fields=('user','sponsor','created_by')

@admin.register(ReferralLead)
class ReferralLeadAdmin(admin.ModelAdmin):
    list_display=('full_name','country','preferred_language','phone','referrer','status','source','assigned_to','next_follow_up','sync_status','created_at')
    list_filter=('country','preferred_language','status','source','sync_status','created_at')
    search_fields=('full_name','phone','alternate_phone','referrer__referral_code','referrer__user__first_name','referrer__user__last_name','crm_id')
    autocomplete_fields=('referrer','assigned_to','created_by')

@admin.register(ReferralSale)
class ReferralSaleAdmin(admin.ModelAdmin):
    list_display=('lead','sale_date','amount','direct_commission','level_two_commission','status','sync_status')
    list_filter=('status','sync_status','sale_date')
    search_fields=('lead__full_name','lead__phone','crm_id')
    autocomplete_fields=('lead','recorded_by')


from .models import MeetingMinute, MeetingActionItem, MeetingActionStep, MeetingActionUpdate

admin.site.register(MeetingMinute)
admin.site.register(MeetingActionItem)
admin.site.register(MeetingActionStep)
admin.site.register(MeetingActionUpdate)

from . import farsicom_admin  # Register the restricted patient archive and import view.


from django.contrib.auth import get_user_model
from .private_event_models import PrivateCallCenterEvent


@admin.register(PrivateCallCenterEvent)
class PrivateCallCenterEventAdmin(admin.ModelAdmin):
    list_display = ("title", "slug", "active")
    filter_horizontal = ("editors",)

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "editors":
            kwargs["queryset"] = get_user_model().objects.filter(is_active=True, profile__is_active=True, profile__role="call_center")
        return super().formfield_for_manytomany(db_field, request, **kwargs)

from .family_benefits_models import FamilyBenefitRate
from .models import PayrollSnapshot
from .jalali import gregorian_to_jalali
from django import forms as django_forms
from datetime import date as _date

class FamilyRateForm(django_forms.ModelForm):
    class Meta:
        model=FamilyBenefitRate
        fields=('effective_month','marriage_rial','child_rial','note')
    def clean_effective_month(self):
        d=self.cleaned_data['effective_month']
        if d<_date(2026,12,22) or gregorian_to_jalali(d.year,d.month,d.day)[2]!=1:
            raise django_forms.ValidationError('تاریخ اثر باید اول ماه شمسی از دی 1405 باشد.')
        if PayrollSnapshot.objects.filter(month_start__gte=d).exists():
            raise django_forms.ValidationError('تعرفه با فیش قطعی تداخل دارد؛ تاریخ ماه باز بعدی را انتخاب کنید.')
        return d
    def clean(self):
        d=super().clean()
        for k in ('marriage_rial','child_rial'):
            if d.get(k) is not None and d[k]<0:self.add_error(k,'مبلغ منفی مجاز نیست.')
        return d

@admin.register(FamilyBenefitRate)
class FamilyBenefitRateAdmin(admin.ModelAdmin):
    form=FamilyRateForm
    list_display=('effective_month','marriage_rial','child_rial','approved_by','note')
    def has_module_permission(self,request):
        from .family_benefits import can_manage_global
        return can_manage_global(request.user)
    def has_view_permission(self,request,obj=None):return self.has_module_permission(request)
    def has_add_permission(self,request):return self.has_module_permission(request)
    def has_change_permission(self,request,obj=None):return False
    def has_delete_permission(self,request,obj=None):return False
    def save_model(self,request,obj,form,change):
        obj.approved_by=request.user
        super().save_model(request,obj,form,change)
