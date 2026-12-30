from dataclasses import asdict
from hashlib import sha256

from django import forms
from django.contrib import admin
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.debug import sensitive_post_parameters

from .farsicom_import import SourceRow, apply_review, parse_source, preview, seal
from .lead_contacts import valid_phone
from .models import FarsicomReviewCase, PatientProfile


def may_manage_patients(user):
    if not user.is_active or not user.is_staff:
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    return bool(profile and profile.is_active and profile.role == 'admin'
                and user.has_perm('core.change_patientprofile'))


class PatientContactForm(forms.ModelForm):
    class Meta:
        model = PatientProfile
        fields = ('case_number', 'landline', 'email')

    def clean_landline(self):
        raw = self.cleaned_data.get('landline')
        if not raw:
            return raw
        value = valid_phone(raw)
        if value.startswith('09'):
            raise ValidationError('تلفن ثابت را همراه کد شهر وارد کنید.')
        return value


@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):
    form = PatientContactForm
    change_list_template = 'admin/core/patientprofile/change_list.html'
    search_fields = ('full_name', 'phone', 'crm_id', 'case_number')
    list_display = ('full_name', 'crm_id', 'case_number', 'farsicom_status', 'profile_link')
    list_filter = ('farsicom_status',)
    fields = ('full_name', 'phone', 'crm_id', 'case_number', 'landline', 'email',
              'farsicom_status', 'profile_link')
    readonly_fields = ('full_name', 'phone', 'crm_id', 'farsicom_status', 'profile_link')

    @admin.display(description='پرونده ۳۶۰')
    def profile_link(self, patient):
        return format_html('<a href="{}">باز کردن پرونده</a>', reverse('patient_360', args=[patient.pk]))

    def has_module_permission(self, request):
        return may_manage_patients(request.user)

    def has_view_permission(self, request, obj=None):
        return may_manage_patients(request.user)

    def has_change_permission(self, request, obj=None):
        return may_manage_patients(request.user)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        changed = [field for field in PatientContactForm.Meta.fields if field in form.changed_data]
        if changed:
            obj.save(update_fields=[*changed, 'updated_at'])

    def get_urls(self):
        from .farsicom_reconcile import reconcile_view
        from .farsicom_device import device_import_view
        from .farsicom_approved_batch_admin import approved_batch_view
        from .crm_profiles_only_admin import profiles_only_view
        return [path('farsicom/profiles-only/', self.admin_site.admin_view(profiles_only_view), name='core_farsicom_profiles_only'),
                path('farsicom/approved-batch/', self.admin_site.admin_view(approved_batch_view), name='core_farsicom_approved_batch'),
                path('farsicom/batch-preview/', self.admin_site.admin_view(self.batch_preview_view), name='core_farsicom_batch_preview'),
                path('farsicom/devices/', self.admin_site.admin_view(device_import_view), name='core_farsicom_devices'),
                path('farsicom/reconcile/', self.admin_site.admin_view(reconcile_view), name='core_farsicom_reconcile'),
                path('farsicom/', self.admin_site.admin_view(self.import_view), name='core_farsicom_pilot'),
                *super().get_urls()]

    def batch_preview_view(self, request):
        from .crm_batch_preview import build_preview, review_summary_csv, MAX_FILE
        user=request.user
        allowed=user.is_active and user.is_staff and (
            user.is_superuser or user.groups.filter(name='crm_import_preview').exists()
            or (may_manage_patients(user) and user.has_perm('core.view_financialtransaction')))
        if not allowed or request.session.get('impersonator_user_id'):
            raise PermissionDenied
        context={**self.admin_site.each_context(request), 'title':'مرکز بررسی فایل‌های CRM', 'opts':PatientProfile._meta}
        if request.method == 'POST':
            if request.POST.get('action') not in ('preview','summary') or set(request.FILES)!= {'profiles','finance'} or any(len(request.FILES.getlist(k))!=1 for k in request.FILES):
                context['error']='فقط پیش‌نمایش دو فایل مجاز است؛ ثبت نهایی در این صفحه وجود ندارد.'
            else:
                try:
                    choice=request.POST.getlist('simulate_historical')
                    if choice not in ([],['1']):raise ValueError('invalid preview mode')
                    context['report']=build_preview(request.FILES['profiles'].read(MAX_FILE+1),request.FILES['finance'].read(MAX_FILE+1),simulate_historical=choice==['1'])
                    if request.POST.get('action')=='summary':
                        from django.http import HttpResponse
                        response=HttpResponse(review_summary_csv(context['report']),content_type='text/csv; charset=utf-8')
                        response['Content-Disposition']='attachment; filename=crm-review-summary.csv'
                        response['Cache-Control']='no-store'
                        return response
                except ValueError:
                    context['error']='ساختار، ستون‌ها، شیت‌ها یا اندازه فایل معتبر نیست؛ فایل‌های اصلی XLSX مورد انتظار را بررسی کنید.'
        return TemplateResponse(request,'admin/core/patientprofile/batch_preview.html',context, status=400 if 'error' in context else 200)

    def import_view(self, request):
        if not may_manage_patients(request.user):
            raise PermissionDenied
        return import_view(request, self.admin_site)


SALT = 'core.farsicom.purchases.v1'


@sensitive_post_parameters('token', 'pilot_rows')
def import_view(request, site):
    context = {**site.each_context(request), 'title': 'انتقال مشتریان فارسیکام',
               'opts': PatientProfile._meta}
    if request.method == 'POST':
        try:
            if request.POST.get('action') == 'apply':
                data = signing.loads(request.POST.get('token', ''), salt=SALT, max_age=1800)
                if data['user'] != request.user.pk:
                    raise PermissionDenied
                rows = [SourceRow(**r) for r in data['rows']]
                context['decisions'] = apply_review(rows, data['decisions'], actor=request.user, batch=data['batch'])
                context['completed'] = True
            else:
                upload = request.FILES.get('workbook')
                paste = request.POST.get('pilot_rows', '').strip()
                if bool(upload) == bool(paste):
                    raise ValueError('فقط یک فایل یا یک جدول کپی‌شده وارد کنید.')
                raw = upload.read(300_001) if upload else paste.encode()
                rows = parse_source(raw, pasted=not upload)
                decisions = preview(rows)
                context['decisions'] = decisions
                if any(d.action in ('create', 'fill') for d in decisions):
                    context['token'] = signing.dumps({
                        'user': request.user.pk, 'batch': sha256(raw).hexdigest(),
                        'rows': [asdict(r) for r in rows],
                        'decisions': [[d.action, seal(d)] for d in decisions],
                    }, compress=True, salt=SALT)
        except signing.BadSignature:
            context['error'] = 'پیش‌نمایش منقضی یا نامعتبر است. فایل را دوباره بررسی کنید.'
        except (ValueError, UnicodeError) as exc:
            context['error'] = str(exc)
        except OperationalError as exc:
            cause = exc.__cause__
            if getattr(cause, 'sqlstate', None) not in ('40001', '40P01', '55P03'):
                raise
            context['error'] = 'ثبت به‌دلیل ویرایش هم‌زمان برگشت داده شد. پیش‌نمایش تازه بگیرید.'
    return TemplateResponse(request, 'admin/core/patientprofile/farsicom.html', context)


@admin.register(FarsicomReviewCase)
class FarsicomReviewAdmin(admin.ModelAdmin):
    list_display = ('crm_id', '__str__', 'resolved', 'created_at')
    search_fields = ('crm_id',)
    readonly_fields = ('crm_id', 'source_record', 'reason', 'created_at')
    def has_module_permission(self, request):
        return may_manage_patients(request.user)
    def has_view_permission(self, request, obj=None):
        return may_manage_patients(request.user)
    def has_change_permission(self, request, obj=None):
        return may_manage_patients(request.user) and request.user.has_perm('core.change_farsicomreviewcase')
    def has_add_permission(self, request):
        return False
    def has_delete_permission(self, request, obj=None):
        return False
