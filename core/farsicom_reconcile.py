"""Admin-reviewed identity, lead provenance and existing receipt reconciliation."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal

from django import forms
from django.contrib import admin
from django.contrib.auth.models import User
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters

from .call_center_identity import call_center_display_name
from .farsicom_admin import may_manage_patients
from .farsicom_import import Evidence, SourceRow, archive_key, name_key, normalized
from .lead_contacts import lock_numbers, valid_phone
from .models import AuditLog, Branch, EmployeeProfile, FinancialTransaction, FarsicomReviewCase, PatientProfile, ReferralLead, ReferralProfile, normalize_lead_phone


class ArchiveForm(forms.Form):
    code = forms.RegexField(r'^[A-Za-z0-9._-]+$', max_length=120, label='کد مشتری فارسیکام')
    name = forms.CharField(max_length=140, label='نام کامل در فارسیکام')
    phone = forms.RegexField(r'^09[0-9]{9}$', label='موبایل')
    case = forms.CharField(max_length=64, label='شماره بایگانی')
    origin = forms.CharField(required=False, max_length=160, strip=False, label='ورودی سرنخ عین فایل')
    flower = forms.CharField(required=False, max_length=60, label='گل فایل')
    branch = forms.CharField(required=False, max_length=100, label='شعبه فایل')
    patient_id = forms.IntegerField(required=False, min_value=1, label='شناسه پرونده موجود')
    lead_id = forms.IntegerField(required=False, min_value=1, label='شناسه لید موجود')
    receipts = forms.CharField(required=False, max_length=8000, widget=forms.Textarea(attrs={'rows': 4}),
        label='رسیدهای بررسی‌شده', help_text='در هر سطر شماره رسید استاف | تاریخ میلادی | مبلغ تومان | روش ثبت‌شده در استاف | نام روی رسید')

    hold_reason = forms.CharField(required=False, max_length=600, label='علت مغایرت (برای نگهداری جداگانه)')

    def clean_receipts(self):
        result = []
        for text in self.cleaned_data['receipts'].splitlines():
            if not text.strip():
                continue
            parts = [p.strip() for p in text.split('|')]
            if len(parts) != 5 or not all(parts) or not re.fullmatch(r'[1-9][0-9]{0,14}', parts[2]):
                raise ValidationError('ستون‌های رسید یا مبلغ تومان نامعتبر است.')
            pk, day, amount, method, person = parts
            try:
                day = date.fromisoformat(day).isoformat()
                pk = int(pk)
            except ValueError as exc:
                raise ValidationError('تاریخ یا شماره رسید نامعتبر است.') from exc
            if pk <= 0 or any(row[0] == pk for row in result) or len(result) >= 50:
                raise ValidationError('شماره رسید نامعتبر یا تکراری است.')
            result.append([pk, day, amount, method, person])
        return result


def require(ok, message):
    if not ok:
        raise ValueError(message)


def archive_referrer():
    # Use the ordinary CRM import identity. It is an inactive technical account.
    user = User.objects.filter(username='lead-source-crm').first()
    if user is None:
        user = User.objects.create_user(username='lead-source-crm', password=None, is_active=False,
                                        first_name='CRM', last_name='Lead Hub')
    require(not user.is_active and not user.has_usable_password(), 'حساب سیستمی CRM نیاز به بررسی دارد.')
    profile, _ = ReferralProfile.objects.get_or_create(user=user, defaults={'referral_code':'GLCRM','is_active':False})
    require(profile.referral_code == 'GLCRM' and not profile.is_active, 'معرف سیستمی CRM تعارض دارد.')
    return profile


def plan(data):
    row = SourceRow(1, data['code'], data['name'], data['case'], valid_phone(data['phone']), '')
    ev = Evidence([row])
    patients, leads = ev.patients[1], ev.leads[1]
    require(len(patients) <= 1, 'چند پرونده با کد، بایگانی یا موبایل مشترک پیدا شد.')
    patient = patients[0] if patients else None
    if patient:
        require(normalize_lead_phone(patient.phone) == row.phone and
                (not patient.crm_id or patient.crm_id == row.code) and
                (not patient.case_number or archive_key(patient.case_number) == archive_key(row.case)),
                'شناسه، موبایل یا بایگانی پرونده تعارض دارد.')
        require(patient.pk == data['patient_id'] or patient.crm_id == row.code and not data['patient_id'],
                f'شناسه پرونده موجود را بررسی کنید ({patient.pk}).')
    else:
        require(not data['patient_id'] and 1 not in ev.other_name_matches,
                'شناسه پرونده یا یک رکورد هم‌نام با موبایل دیگر به بررسی نیاز دارد.')
    require(all(not l.school_enrollment_id and normalize_lead_phone(l.phone) == row.phone and
                (not l.crm_id or l.crm_id == row.code) for l in leads),
            'موبایل فرعی، پرونده مدرسه یا کد دیگری با این هویت تداخل دارد.')
    lead = next((l for l in leads if l.pk == data['lead_id']), None)
    if not lead and not data['lead_id'] and patient and patient.farsicom_lead_id:
        lead = next((l for l in leads if l.pk == patient.farsicom_lead_id), None)
    require((lead is not None or not leads) and (lead or not data['lead_id']),
            'لید موجود را با هویت و سابقه مراجعه تطبیق دهید: '+', '.join(str(l.pk) for l in leads))
    require(not any(l.crm_id for l in leads if l != lead), 'کد فارسیکام روی لید دیگری ثبت شده است.')
    origin = data['origin']
    if patient:
        require(not patient.farsicom_source or not origin or patient.farsicom_source == origin,
                'منبع ورود ثبت‌شده با فایل تعارض دارد.')
        require(not patient.farsicom_lead_id or (lead and patient.farsicom_lead_id == lead.pk),
                'پرونده از قبل به لید دیگری متصل است.')
        require(not patient.farsicom_name or name_key(patient.farsicom_name) == name_key(row.name),
                'نام قبلی فارسیکام با فایل تعارض دارد.')
    if lead:
        require(not PatientProfile.objects.filter(farsicom_lead=lead).exclude(pk=patient.pk if patient else None).exists(),
                'لید به پرونده دیگری متصل است.')
    make_lead = not lead and bool(origin.strip())
    owner = None
    if make_lead and data['flower']:
        owners = [e for e in EmployeeProfile.objects.filter(role='call_center', is_active=True, user__is_active=True)
                  .select_related('user') if call_center_display_name(e) == data['flower']]
        require(len(owners) == 1, 'گل فایل به یک حساب فعال و یکتا نرسید.')
        owner = owners[0]
    branch = None
    if data['branch']:
        branches = list(Branch.objects.filter(name=data['branch'], is_active=True))
        require(len(branches) == 1, 'شعبه فایل به یک شعبه فعال نرسید.')
        branch = branches[0]
    payments = []
    for pk, day, amount, method, person in data['receipts']:
        tx = FinancialTransaction.objects.select_related('appointment').filter(pk=pk).first()
        require(tx and tx.source == 'manual' and tx.review_status == 'approved' and tx.entry_type == 'inc'
                and branch and tx.branch_id == branch.pk and tx.amount == Decimal(amount)*10
                and timezone.localtime(tx.occurred_at).date().isoformat() == day
                and tx.payment_method == method and name_key(tx.person_name) == name_key(person),
                f'مشخصات رسید {pk} با سطر بررسی‌شده یکسان نیست.')
        require(not tx.appointment_id or normalize_lead_phone(tx.appointment.phone) == row.phone,
                f'نوبت رسید {pk} متعلق به موبایل دیگری است.')
        require(tx.patient_ref == row.code or (tx.patient_ref and name_key(tx.patient_ref) == name_key(tx.person_name)),
                f'مرجع فعلی رسید {pk} قابل جایگزینی نیست.')
        known_names = [row.name] + ([patient.full_name] if patient else []) + ([lead.full_name] if lead else [])
        require(any(name_key(person) in name_key(candidate) or name_key(candidate) == name_key(person)
                    for candidate in known_names), f'نام روی رسید {pk} با هویت بررسی‌شده تطبیق ندارد.')
        payments.append(tx)
    facts = {'patient': [patient.pk, patient.updated_at.isoformat()] if patient else None,
             'leads': sorted((l.pk,l.full_name,l.crm_id) for l in leads),
             'selected_lead': lead.pk if lead else None, 'owner': owner.pk if owner else None,
             'branch': branch.pk if branch else None,
             'receipts': [(t.pk,t.patient_ref,t.appointment_id,t.person_name,str(t.amount)) for t in payments]}
    version = hashlib.sha256(json.dumps(facts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return patient, lead, make_lead, owner, branch, payments, version


@transaction.atomic
def apply(data, version, actor):
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            if not connection.savepoint_ids:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext('greenlife-farsicom-purchases')::bigint)")
    lock_numbers([data['phone']])
    patient, lead, make_lead, owner, branch, payments, current = plan(data)
    require(version == current, 'از زمان پیش‌نمایش داده تغییر کرده است. دوباره بررسی کنید.')
    actions = []
    if make_lead:
        lead = ReferralLead(full_name=data['name'], phone=data['phone'], crm_id=data['code'], source='import',
                            status='won', assigned_to=owner, referrer=archive_referrer(), created_by=actor,
                            notes='ورودی سرنخ فارسیکام: '+data['origin'])
        lead.skip_new_lead_sms = True
        lead.save()
        actions.append('lead_created')
    elif lead and not lead.crm_id:
        require(ReferralLead.objects.filter(pk=lead.pk, crm_id=lead.crm_id).update(crm_id=data['code']) == 1,
                'لید هم‌زمان ویرایش شد.')
        actions.append('lead_linked')
    fields = dict(crm_id=data['code'], case_number=data['case'], farsicom_status='won', farsicom_name=data['name'],
                  farsicom_source=data['origin'], farsicom_lead_id=lead.pk if lead else None,
                  home_branch_id=branch.pk if branch else None)
    if patient:
        missing = {k:v for k,v in fields.items() if v and not getattr(patient,k)}
        if missing:
            require(PatientProfile.objects.filter(pk=patient.pk, updated_at=patient.updated_at).update(
                **missing, updated_at=timezone.now()) == 1, 'پرونده هم‌زمان ویرایش شد.')
            actions.append('patient_updated')
    else:
        patient = PatientProfile.objects.create(full_name=data['name'], phone=data['phone'], created_by=actor, **fields)
        actions.append('patient_created')
    changed = []
    for tx in payments:
        if tx.patient_ref != data['code']:
            require(FinancialTransaction.objects.filter(pk=tx.pk, patient_ref=tx.patient_ref,
                    review_status='approved',amount=tx.amount).update(patient_ref=data['code']) == 1,
                    'رسید هم‌زمان تغییر کرد.')
            changed.append(tx.pk)
    if actions or changed:
        AuditLog.objects.create(actor=actor, action='farsicom_reconcile', object_type='PatientProfile',
            object_id=str(patient.pk), method='POST', path='/admin/core/patientprofile/farsicom/reconcile/',
            metadata={'actions':actions,'lead':lead.pk if lead else None,'linked_receipts':changed})
    return patient, lead, changed


@transaction.atomic
def hold(data, actor):
    facts = {k:v for k,v in data.items() if k not in ('hold_reason','lead_id','patient_id')}
    record, created = FarsicomReviewCase.objects.get_or_create(crm_id=data['code'], defaults={
        'source_record':facts, 'reason':data['hold_reason']})
    require(record.source_record == facts and record.reason == data['hold_reason'] and not record.resolved,
            'برای این کد یک مورد بررسی متفاوت یا مختومه ثبت شده است.')
    if created:
        AuditLog.objects.create(actor=actor,action='farsicom_hold',object_type='FarsicomReviewCase',
            object_id=str(record.pk),method='POST',path='/admin/core/patientprofile/farsicom/reconcile/')
    return record


@sensitive_post_parameters('token','phone','name','receipts','hold_reason')
def reconcile_view(request):
    if not (may_manage_patients(request.user) and request.user.has_perms([
            'core.add_patientprofile','core.add_referrallead','core.change_referrallead','core.change_financialtransaction'])):
        raise PermissionDenied
    ctx = {**admin.site.each_context(request), 'title':'تطبیق پرونده، لید و رسید فارسیکام', 'form':ArchiveForm()}
    salt = 'core.farsicom.reconcile.v1'
    if request.method == 'POST':
        try:
            if request.POST.get('token'):
                review = signing.loads(request.POST['token'],salt=salt,max_age=1800)
                require(review['actor'] == request.user.pk, 'پیش‌نمایش برای کاربر دیگری است.')
                if review.get('hold'):
                    ctx['held'] = hold(review['data'],request.user)
                else:
                    patient, lead, changed = apply(review['data'],review['version'],request.user)
                    ctx.update(saved=True, patient=patient, lead=lead, changed=changed)
            else:
                form = ctx['form'] = ArchiveForm(request.POST)
                if form.is_valid():
                    data = form.cleaned_data
                    review = {'data':data,'actor':request.user.pk}
                    if request.POST.get('hold'):
                        require(bool(data['hold_reason']), 'علت مغایرت را وارد کنید.')
                        review['hold'] = ctx['hold'] = True
                    else:
                        patient,lead,make_lead,owner,branch,payments,version = plan(data)
                        ctx.update(patient=patient, lead=lead, make_lead=make_lead, payments=payments, owner=owner)
                        review['version'] = version
                    ctx.update(review=data, token=signing.dumps(review,salt=salt,compress=True))
        except (ValueError,ValidationError) as exc:
            ctx['error'] = str(exc)
        except signing.BadSignature:
            ctx['error'] = 'پیش‌نمایش منقضی است.'
        except IntegrityError:
            ctx['error'] = 'تعارض یکتایی. هیچ بخشی از این ثبت اعمال نشد.'
        except OperationalError as exc:
            if getattr(exc.__cause__,'sqlstate',None) not in ('40001','40P01','55P03'):
                raise
            ctx['error'] = 'ویرایش هم‌زمان. پیش‌نمایش را دوباره بگیرید.'
    return TemplateResponse(request,'admin/core/patientprofile/reconcile.html',ctx)
