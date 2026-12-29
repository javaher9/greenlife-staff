"""Read-only payroll attendance suggestions with source-revision fingerprints."""
from decimal import Decimal as D
from datetime import timezone as dt_timezone
import hashlib
from django.utils import timezone
from .models import Attendance, AttendanceCorrectionRequest

def attendance_evidence(attendance):
    """Only exact approved correction and valid interval/break; never infer absent from missing stamps."""
    a=attendance
    if not a.check_in or not a.check_out or a.check_in.tzinfo is None or a.check_out.tzinfo is None:return None,None,'ورود/خروج ناقص'
    seconds=(a.check_out-a.check_in).total_seconds()
    if seconds<0 or seconds>24*3600 or a.break_started_at or (a.break_total_minutes or 0)>seconds//60:return None,None,'زمان یا استراحت نامعتبر'
    if a.correction_requests.filter(status='pending').exists():return None,None,'اصلاح در انتظار بررسی'
    reviewed=a.correction_requests.filter(status='approved',reviewed_by__isnull=False,reviewed_at__isnull=False,
          requested_check_in=a.check_in,requested_check_out=a.check_out).exclude(reviewed_by=a.user).order_by('-reviewed_at','-pk').first()
    if not reviewed:return None,None,'ورود/خروج تأییدشده کامل نیست'
    digest=hashlib.sha256('|'.join([str(a.pk),a.updated_at.astimezone(dt_timezone.utc).isoformat(),a.check_in.astimezone(dt_timezone.utc).isoformat(),a.check_out.astimezone(dt_timezone.utc).isoformat(),str(a.break_total_minutes),str(reviewed.pk),reviewed.reviewed_at.astimezone(dt_timezone.utc).isoformat()]).encode()).hexdigest()[:20]
    return int(seconds//60)-(a.break_total_minutes or 0),'attendance:'+str(a.pk)+':'+digest,''

def attendance_review_rows(profile,start,end,cfg,p,facts):
    """Calculate proposals, their explicit approved adjustment and source freshness."""
    data=[]
    regular={f.event_date for f in facts if f.kind=='workday' and f.value=='regular'}
    holiday={f.event_date for f in facts if f.kind=='holiday'}
    eligible={f.event_date:f for f in facts if f.kind=='attendance_minutes'}
    approved={f.event_date:f for f in facts if f.kind=='attendance'}
    actual_records=Attendance.objects.filter(user=profile.user,date__gte=start,date__lt=end)
    days=set(regular)|set(holiday)|set(eligible)|set(approved)
    records={a.date:a for a in actual_records}
    days|=set(records)
    base=cfg.get('base_hours');scheduled=p.get('shift_minutes')
    try:
        base=int(D(base)*60);scheduled=int(scheduled)
        if not 0<base<=1440 or not 0<scheduled<=1440:raise ValueError
    except (ValueError,TypeError,ArithmeticError):base=scheduled=None
    raw=p.get('deduction_override') or cfg.get('attendance_hourly')
    try:
        hourly=D(raw)*10
        if not hourly.is_finite() or hourly<0:raise ValueError
    except (ValueError,TypeError,ArithmeticError):hourly=None
    for day in sorted(days):
        row={'day':day,'source_ref':'','actual_minutes':None,'scheduled_minutes':scheduled,
             'shortfall_minutes':None,'eligible_minutes':None,'suggestion_rial':None,'apply_rial':None,'status':'نیازمند بررسی','mode':'','manual':approved.get(day)}
        data.append(row)
        if day in holiday:
            row['status']='تعطیل؛ کسر حضور عادی اعمال نمی‌شود';continue
        if day not in regular:
            row['status']='روز کاری عادی هنوز تأیید نشده';continue
        a=records.get(day)
        if not a:row['status']='سند حضور موجود نیست';continue
        actual,ref,error=attendance_evidence(a)
        if actual is None:row['status']=error;continue
        row.update(actual_minutes=actual,source_ref=ref)
        if scheduled is None or base is None:row['status']='ساعت استاندارد و شیفت تعیین نشده';continue
        shortfall=max(0,min(scheduled,base)-actual);row['shortfall_minutes']=shortfall
        fact=eligible.get(day)
        if not fact:row['status']='دقایق مجاز کسر هنوز تأیید نشده';continue
        if fact.source_ref!=ref:row['status']='سند حضور تغییر کرده؛ مجدد بررسی شود';continue
        try:minutes=int(fact.value)
        except (ValueError,TypeError):row['status']='دقایق تأییدشده نامعتبر';continue
        if not 0<=minutes<=shortfall:row['status']='دقایق کسر بیش از کسری پایه مستند است';continue
        row['eligible_minutes']=minutes
        suggestion=hourly*minutes/60 if hourly is not None else None
        row['suggestion_rial']=suggestion
        decision=approved.get(day)
        if decision:
            if decision.source_ref!=ref or decision.reviewed_at<fact.reviewed_at:row['status']='تأیید مبلغ منقضی؛ دوباره بررسی شود';continue
            val=D(decision.value)*10
            if val<0 or not val.is_finite() or minutes==0 and val>0 or suggestion is not None and val>suggestion:
                row['status']='مبلغ تأییدشده بیشتر از کسری مجاز یا نامعتبر است';continue
            row.update(apply_rial=-val,status='مبلغ دستی بررسی و تأیید شد',mode='manager')
        elif suggestion is not None and p.get('attendance_deduction')=='on':
            row.update(apply_rial=-suggestion,status='پیشنهاد خودکار با دقایق تأییدشده',mode='auto')
        elif suggestion is not None:
            row['status']='پیشنهاد آماده؛ تا تأیید مبلغ اعمال نمی‌شود'
        else:
            row['status']='نرخ کسر هنوز تعیین نشده؛ مبلغ فقط پس از بررسی دستی'
    return data
