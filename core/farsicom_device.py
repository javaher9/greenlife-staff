"""Reconcile reviewed CRM reservations into the native device calendar."""
from datetime import datetime, timedelta

from django.contrib import admin
from django.contrib.auth.models import User
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.template.response import TemplateResponse
from django.utils import timezone
from django.views.decorators.debug import sensitive_post_parameters

from .farsicom_admin import may_manage_patients
from .models import AuditLog, Branch, BranchDeviceTypeStatus, DeviceCabin, DeviceSessionBooking, PatientProfile, PhysicalDevice, lead_phone_variants


def parse(raw):
    rows = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split('|')]
        if len(parts) != 8:
            raise ValueError('هر سطر باید هشت ستون داشته باشد.')
        ref, crm, device, start, end, status, operator, creator = parts
        begin, finish = (datetime.strptime(t, '%Y-%m-%d %H:%M') for t in (start, end))
        if (not ref.isascii() or not ref.isdecimal() or len(ref)>30 or not crm or len(crm)>120 or
                begin.date()!=finish.date() or finish<=begin or status not in ('انجام','رزرو','کنسل','غیبت')):
            raise ValueError('شناسه، وضعیت یا بازه نوبت نامعتبر است.')
        rows.append(parts)
    if not 1<=len(rows)<=100 or len({r[0] for r in rows})!=len(rows):
        raise ValueError('یک تا صد نوبت با شناسه مبدأ یکتا وارد کنید.')
    return rows


def match(row, branch, pending):
    ref,crm,device_name,start_raw,end_raw,status_raw,operator_raw,creator_raw=row
    result={'ref':ref,'crm':crm,'from':start_raw,'source_end':end_raw,'result':'بررسی'}
    start=timezone.make_aware(datetime.strptime(start_raw,'%Y-%m-%d %H:%M'))
    status={'انجام':'completed','رزرو':'booked','کنسل':'cancelled','غیبت':'no_show'}[status_raw]
    key=f'{branch.pk}:{ref}'
    patients=list(PatientProfile.objects.filter(crm_id=crm)[:2])
    if len(patients)!=1:
        return result|{'result':'کد مشتری یکتا نیست'},None
    patient=patients[0]
    result['patient']=patient.full_name
    result['patient_pk']=patient.pk
    devices=list(PhysicalDevice.objects.filter(branch=branch,name=device_name,is_active=True,device_type__is_active=True)
                 .select_related('device_type','cabin')[:2])
    if len(devices)!=1 or (devices[0].cabin_id and not devices[0].cabin.is_active) or BranchDeviceTypeStatus.objects.filter(
        branch=branch,device_type=devices[0].device_type,is_active=False).exists():
        return result|{'result':'دستگاه یا کابین فعال پیدا نشد'},None
    device=devices[0]
    result['device']=device.name
    operator=None
    if operator_raw:
        operator=User.objects.filter(username__iexact=operator_raw,is_active=True).first()
        if not operator:
            return result|{'result':'حساب اپراتور پیدا نشد'},None
    identity=Q(patient=patient)|Q(appointment__phone__in=lead_phone_variants(patient.phone))
    related=DeviceSessionBooking.objects.filter(branch=branch,starts_at__date=start.date()).filter(identity)
    previous=DeviceSessionBooking.objects.filter(farsicom_id=key).first()
    if previous:
        stored=previous.farsicom_details or {}
        same=previous.patient_id==patient.pk and previous.device_id==device.pk and stored.get('row')==row
        return result|{'result':'از قبل وارد شده' if same else 'شناسه مبدأ متعارض است','booking':previous.pk},None
    candidates=list(related.filter(Q(device=device)|Q(secondary_device=device)))
    if candidates:
        source_end=timezone.make_aware(datetime.strptime(end_raw,'%Y-%m-%d %H:%M'))
        same=[b for b in candidates if b.starts_at==start and b.treatment_ends_at==source_end
              and b.status==status and (not operator or b.operator_id==operator.pk)]
        return result|{'result':'از قبل موجود' if len(same)==1 and len(candidates)==1 else 'نوبت مشابه نیازمند بررسی',
                       'booking':same[0].pk if len(same)==1 and len(candidates)==1 else None},None
    if status=='booked' and start<=timezone.now():
        return result|{'result':'رزرو آینده نیست'},None
    duration=device.device_type.treatment_minutes
    preparation=device.device_type.preparation_minutes
    step=timedelta(minutes=max(10,duration+preparation))
    current=timezone.make_aware(datetime.combine(start.date(),device.work_start))
    last=timezone.make_aware(datetime.combine(start.date(),device.last_start))
    allowed=[]
    while current<=last:
        if abs(current-start)<=timedelta(minutes=30) and (status!='booked' or current>timezone.now()):
            allowed.append(current)
        current+=step
    if not allowed:
        return result|{'result':'خانه مجاز تا ۳۰ دقیقه نزدیک نوبت نیست'},None
    busy=DeviceSessionBooking.objects.filter(branch=branch,status__in=['booked','arrived','late','completed']).filter(
        identity|Q(device=device)|Q(secondary_device=device)|(Q(operator=operator) if operator else Q(pk__in=[])))
    for slot in sorted(allowed,key=lambda t:(abs(t-start),t)):
        treatment_end=slot+timedelta(minutes=duration)
        end=treatment_end+timedelta(minutes=preparation)
        if busy.filter(starts_at__lt=end,blocked_until__gt=slot).exists() or any(
                n.starts_at<end and n.blocked_until>slot and
                (n.device_id==device.pk or n.patient_id==patient.pk or (operator and n.operator_id==operator.pk))
                for n in pending):
            continue
        booking=DeviceSessionBooking(branch=branch,patient=patient,device=device,cabin=device.cabin,operator=operator,
             starts_at=slot,treatment_ends_at=treatment_end,blocked_until=end,treatment_minutes_snapshot=duration,
             preparation_minutes_snapshot=preparation,status=status,farsicom_id=key,
             farsicom_details={'row':row,'creator':creator_raw})
        return result|{'result':'آماده ثبت','start':slot.isoformat(),'end':treatment_end.isoformat(),
                       'until':end.isoformat(),'operator':operator.pk if operator else None},booking
    return result|{'result':'تداخل ظرفیت دستگاه، بیمار یا اپراتور'},None


def preview(rows,branch):
    results=[]
    pending=[]
    for row in rows:
        result,booking=match(row,branch,pending)
        results.append(result)
        if booking:
            pending.append(booking)
    return results,pending


@transaction.atomic
def apply(rows,expected,actor):
    branch=Branch.objects.select_for_update().get(name='نیاوران',is_active=True)
    results,bookings=preview(rows,branch)
    if results!=expected:
        raise ValueError('تقویم یا داده‌ها تغییر کرده‌اند. پیش‌نمایش تازه بگیرید.')
    for booking in bookings:
        if not booking.cabin_id:
            cabin, _ = DeviceCabin.objects.get_or_create(branch=branch,name=f'__DEV_{booking.device_id}',
                                                        defaults={'is_active':True})
            if not cabin.is_active:
                raise ValueError('کابین دستگاه غیرفعال است.')
            PhysicalDevice.objects.filter(pk=booking.device_id,cabin__isnull=True).update(cabin=cabin)
            booking.cabin=cabin
        booking.save()
        result=next(r for r in results if booking.farsicom_id.endswith(':'+r['ref']))
        result.update(result='ثبت شد',booking=booking.pk)
        AuditLog.objects.create(actor=actor,action='farsicom_device_import',object_type='DeviceSessionBooking',
                                object_id=str(booking.pk),method='POST',path='/admin/core/patientprofile/farsicom/devices/')
    return results


@sensitive_post_parameters('rows','token')
def device_import_view(request):
    if not (may_manage_patients(request.user) and request.user.has_perm('core.add_devicesessionbooking')):
        raise PermissionDenied
    ctx={**admin.site.each_context(request),'title':'انتقال نوبت دستگاه فارسیکام · نیاوران'}
    if request.method=='POST':
        try:
            if request.POST.get('token'):
                data=signing.loads(request.POST['token'],salt='farsicom-devices',max_age=1800)
                if data['actor']!=request.user.pk:
                    raise PermissionDenied
                ctx['results']=apply(data['rows'],data['results'],request.user)
            else:
                branch=Branch.objects.get(name='نیاوران',is_active=True)
                rows=parse(request.POST.get('rows',''))
                results,pending=preview(rows,branch)
                ctx['results']=results
                if pending:
                    ctx['token']=signing.dumps({'rows':rows,'results':results,'actor':request.user.pk},
                                               salt='farsicom-devices',compress=True)
        except (ValueError,signing.BadSignature,Branch.DoesNotExist) as exc:
            ctx['error']=str(exc)
    return TemplateResponse(request,'admin/core/patientprofile/device_import.html',ctx)
