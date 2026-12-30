"""Read-only payroll candidates, all monetary values Rial. No finalized net from incomplete sources."""
from datetime import datetime,time,timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from zoneinfo import ZoneInfo
from django.utils import timezone
from django.db.models import Q
from .models import FinancialTransaction,DoctorAttributionDecision,LipolyticPerformedSession,DeviceSessionBooking,DeviceSessionSurvey,Attendance,PayrollMonthlyAdjustment,PayrollSnapshot,PayrollRule
from .payroll_review_models import PayrollEvidenceReview,PayrollMissionDay
from .doctor_receipt_attribution import own_patient_candidate, decision_valid
from .crm_income_archive import reportable_income_rows
from .device_session_survey import validate_snapshot,operator_title_allowed,configured_operator_titles
from .lipolytic_session_views import approved_candidate_toman
from .private_payroll_policy import survey_toman as private_survey_toman, injection_toman as private_injection_toman
from .payroll_catalog_rates import material_record, LEGACY_SLOTS
from .family_benefits import family_allowance, START
from .payroll_attendance_review import attendance_review_rows,attendance_evidence

ZERO=D(0)
TEHRAN=ZoneInfo('Asia/Tehran')
KEYS=('paid_known','base','sales','refund','sales_commission','refund_deduction','super_package','injection','meso_rx','meso_sale','device','survey','target','scheduled_ot','optional_ot','holiday','mission','family','bonus','attendance','deduction','insurance','net_known')
COSTS=('refund_deduction','attendance','deduction','insurance')
MONEY=('sales','refund','paid_known')
class Candidate:
    def __init__(self):
        self.amounts={key:None for key in KEYS}
        self.lines=[];self.blockers=[]
    def issue(self,text):
        if text not in self.blockers:self.blockers.append(text)
    def add(self,key,value,source):
        d=D(value)
        if not d.is_finite():raise ValueError('invalid currency')
        self.amounts[key]=(self.amounts[key] or ZERO)+d
        self.lines.append({'component':key,'rial':d,'source':source})
    def finish(self):
        groups={}
        for line in self.lines:
            if line['component'] not in ('injection','meso_rx','meso_sale') or not line.get('material'):continue
            key=(line['component'],line.get('material_id') or line['material'],line['rial'])
            row=groups.setdefault(key,{'kind':key[0],'material':line['material'],'material_id':line.get('material_id'),'rate_rial':key[2],'count':0,'subtotal_rial':ZERO})
            row['count']+=1;row['subtotal_rial']+=line['rial']
        self.meso_summary=list(groups.values())
        self.amounts['net_known']=sum((v for k,v in self.amounts.items() if k not in (*MONEY,'net_known') and v is not None),ZERO)
        self.amounts['net_known']=self.amounts['net_known'].quantize(D('1'),rounding=ROUND_HALF_UP)
        return self

def rate(cfg,key,c,percent=False):
    value=cfg.get(key)
    if value in ('',None):
        c.issue('تعرفه تعیین نشده: '+key);return None
    d=D(str(value))
    if not d.is_finite() or d<0 or percent and d>100:
        c.issue('تعرفه نامعتبر: '+key);return None
    return d if percent else d*10

def attendance_minutes(actual, scheduled, base, optional):
    """Mandatory and optional minutes separated; unworked time never inferred."""
    if not all(type(v) is int and 0<=v<=1440 for v in (actual,scheduled,base)):raise ValueError
    return max(0,min(scheduled,actual)-base), max(0,actual-max(base,scheduled)) if optional else 0

def current_facts(profile,start,end):
    facts={}
    for x in PayrollEvidenceReview.objects.filter(profile=profile,event_date__gte=start,event_date__lt=end):
        key=(x.kind,x.source_ref)
        if x.kind in ('attendance','attendance_minutes','mission','holiday','workday','target','insurance','coverage'):
            key=(x.kind,x.event_date)  # one approved decision per person/day
        facts.setdefault(key,x)
    return [v for v in facts.values() if v.decision=='approved']

def preview(profile,start,end,global_version,individual_version):
    c=Candidate()
    cfg=global_version.values if global_version else {}
    p=individual_version.values if individual_version else {}
    if not global_version:c.issue('نسخه تعرفه عمومی هنوز ذخیره نشده است')
    if not individual_version:c.issue('قرارداد اختصاصی هنوز بررسی نشده است')
    if start < START:c.issue('محاسبه جدید فقط از تاریخ اثر سیاست');return c.finish()
    role=profile.role
    operator=role=='employee' and operator_title_allowed(profile.job_title)
    if role=='employee' and not configured_operator_titles():
        c.issue('تنظیم سمت‌های اپراتور دستگاه هنوز تأیید نشده است')
    if p.get('base_mode')=='fixed':
        fixed=rate(p,'fixed',c)
        if fixed is not None:c.add('base',fixed,'contract')
    elif p.get('base_mode')=='inherit':
        plan=p.get('base_plan')
        permitted={'doctor':('doctor_three','doctor_full'),'call_center':('cc_base',),'consultant':('consultant_base',)}
        allowed=permitted.get(role,('operator_base',) if operator else ('employee_base',))
        if plan not in allowed:c.issue('گروه حقوق پایه با سمت یا دستگاه تطبیق ندارد')
        else:
            r=rate(cfg,plan,c)
            if r is not None:c.add('base',r,'role policy')
    else:c.issue('مبلغ ثابت یا حالت قرارداد تعیین نشده')
    branch=p.get('rate_branch','unknown')
    mode=p.get('sales_mode')
    if mode=='none':percent=ZERO
    elif mode=='specific':percent=rate(p,'percent',c,True)
    elif mode=='inherit':
        key='cc_sales' if role=='call_center' else role+'_'+branch
        percent=rate(cfg,key,c,True)
    else:c.issue('وضعیت پورسانت فروش تعیین نشده');percent=None
    start_ts=datetime.combine(start,time.min,tzinfo=TEHRAN)
    end_ts=datetime.combine(end,time.min,tzinfo=TEHRAN)
    valid_receipts=reportable_income_rows(FinancialTransaction.objects.filter(occurred_at__gte=start_ts,occurred_at__lt=end_ts,
          entry_type='inc',review_status='approved',amount__gt=0,source__in=('manual','sheet'))).exclude(sale_reason='skin_care')
    if role=='doctor':
        decisions=DoctorAttributionDecision.objects.filter(doctor=profile.user,receipt__in=valid_receipts).select_related('doctor__profile','receipt__branch__country','receipt__appointment__doctor_completed_by__profile')
        receipts=[]
        for d in decisions:
            if own_patient_candidate(d.receipt,d):receipts.append(d.receipt)
            elif not decision_valid(d.receipt,d):c.issue('انتساب پزشک معلق یا منقضی است')
        c.issue('پوشش کامل انتساب فروش و عودت پزشک نیازمند تطبیق')
    elif role=='consultant':
        # The consultation plan explicitly names the seller; never assume recorded_by is the seller.
        receipts=valid_receipts.filter(appointment__consultation_plan__consultant=profile.user).select_related('branch')
        c.issue('پوشش کامل انتساب فروش مشاور و پرداخت‌های منفرد نیازمند تطبیق')
    elif role=='call_center':
        receipts=valid_receipts.filter(call_center_owner=profile.user).select_related('branch')
        c.issue('پوشش انتساب گل با ثبت‌نام و بازگشت وجه باید تطبیق داده شود')
    else:receipts=[]
    facts=current_facts(profile,start,end)
    # The personal switch is deliberately all-or-none. A configured personal ON
    # is the explicit exception to the general call-center penalty setting.
    # Do not apply partial color policies while any required rate is unknown.
    target_rates=None
    if p.get('daily_target')=='on':
        prefix={'call_center':'target_cc_','consultant':'target_consultant_'}.get(role)
        if not prefix:
            c.issue('سمت تارگت نامعتبر')
        else:
            proposed={color:rate(cfg,prefix+color,c) for color in ('zero','red','blue','endblue')}
            if all(value is not None for value in proposed.values()):target_rates=proposed
            else:c.issue('تعرفه کامل پاداش و جریمه تارگت روزانه لازم است')
    super_refs={f.source_ref:f for f in facts if f.kind=='super_payment'}
    for r in receipts:
        # Store only source PK, no patient name or identity in payroll.
        c.add('sales',r.amount,'receipt:'+str(r.pk))
        if percent is not None and (role=='call_center' or p.get('sales_mode')!='inherit' or r.branch_id==profile.branch_id):
            c.add('sales_commission',r.amount*percent/100,'receipt:'+str(r.pk))
        elif percent is not None:c.issue('شعبه رسید با تعرفه قرارداد تطبیق ندارد')
        if role=='consultant' and percent is not None and percent>0:
            threshold=rate(cfg,'large_package',c)
            # A receipt is not automatically a separate package payment; use explicit source field only if later attested.
            if threshold is not None and r.amount>threshold:
                proof=super_refs.get('receipt:'+str(r.pk))
                if not proof or proof.event_date!=r.occurred_at.astimezone(TEHRAN).date():
                    c.issue('پرداخت منفرد سوپرپکیج باید جداگانه احراز شود')
                elif PayrollEvidenceReview.objects.filter(kind='super_payment',source_ref=proof.source_ref).exclude(profile=profile).exists():
                    c.issue('پرداخت منفرد برای فرد دیگری هم ثبت شده؛ محاسبه نشد')
                else:
                    pct=rate(cfg,'large_percent',c,True)
                    if pct is not None:c.add('super_package',(r.amount-threshold)*pct/100,'receipt:'+str(r.pk))

    if role=='doctor':
        for s in LipolyticPerformedSession.objects.filter(performer=profile.user,performed_on__gte=start,performed_on__lt=end,status='confirmed'):
            approved=approved_candidate_toman(s)
            if approved>0:
                v=rate(cfg,'injection',c)
                clinical=private_injection_toman(s.performed_on,s.protocol_snapshot)
                # Never replace the separately approved clinical rate with an edited
                # payroll amount. Effective-day policy and reviewed snapshot must agree.
                if v is None or clinical is None or v!=D(clinical)*10 or v!=D(approved)*10:
                    c.issue('تعرفه تزریق جلسه با نسخه حقوق و نامزد بالینی تأییدشده تطبیق ندارد؛ مبلغ وارد نشد')
                else:
                    c.add('injection',v,'injection:'+str(s.pk));c.lines[-1]['material']=s.protocol_snapshot
            elif s.review_status!='rejected':c.issue('تزریق انجام شده هنوز تأیید حقوق یا تطبیق معتبر ندارد')
    if not operator and role=='employee' and (
            DeviceSessionBooking.objects.filter(operator=profile.user,starts_at__gte=start_ts,starts_at__lt=end_ts,status='completed').exists()
            or DeviceSessionSurvey.objects.filter(operator=profile.user,completed_at__gte=start_ts,completed_at__lt=end_ts,score__isnull=False).exists()):
        c.issue('جلسه دستگاه یا نظرسنجی به فردی با سمت اپراتور تأییدنشده منتسب است')
    if operator:
        # Exact classification uses explicitly configured codes; no fuzzy name.
        fixed={x.strip() for x in cfg.get('fixed_devices','').replace('،',',').split(',') if x.strip()}
        approved_nonfixed={x.strip() for x in cfg.get('nonfixed_devices','').replace('،',',').split(',') if x.strip()}
        for s in DeviceSessionBooking.objects.filter(operator=profile.user,starts_at__gte=start_ts,starts_at__lt=end_ts,status='completed').select_related('device__device_type'):
            types={s.device.device_type.name,s.device.device_type.code}
            if s.secondary_device_id:c.issue('جلسه دستگاه ترکیبی نیازمند بررسی؛ دقیقه خودکار اضافه نشده');continue
            if types&fixed:continue
            if not types&approved_nonfixed:c.issue('طبقه‌بندی دستگاه کامل نشده');continue
            v=rate(cfg,'device_minute',c)
            if v is not None and s.treatment_minutes_snapshot>0:c.add('device',v*s.treatment_minutes_snapshot,'booking:'+str(s.pk))
        for survey in DeviceSessionSurvey.objects.filter(operator=profile.user,completed_at__gte=start_ts,completed_at__lt=end_ts,score__isnull=False).select_related('booking__patient','booking__appointment','member'):
            if survey.member_id and survey.submitted_at and validate_snapshot(survey,survey.booking):
                v=rate(cfg,'survey'+str(survey.score),c)
                signed=None if v is None else (-v if survey.score in (1,2) else v)
                clinical=private_survey_toman(survey.completed_at.astimezone(TEHRAN).date(),survey.score)
                if signed is None or clinical is None or signed!=D(clinical)*10:
                    c.issue('تعرفه نظرسنجی جلسه با نسخه حقوق و تعرفه بالینی مؤثر تطبیق ندارد؛ مبلغ وارد نشد')
                else:c.add('survey',signed,'survey:'+str(survey.pk))
            else:c.issue('نظرسنجی مرتبط با جلسه نیازمند بررسی')
    from .payroll_mission_views import valid_mission_day
    missions={m.day:m for m in PayrollMissionDay.objects.filter(profile=profile,day__gte=start,day__lt=end).select_related('request','profile')}
    for day,mission in missions.items():
        if valid_mission_day(mission):
            val=rate(cfg,'mission_driver' if mission.driving else 'mission',c)
            if val is not None:c.add('mission',val,'mission_day:'+str(mission.pk))
        elif mission.status=='pending' or mission.status=='approved':
            c.issue('روز مأموریت در انتظار بررسی یا اعتبارسنجی')
    holidays={f.event_date:f for f in facts if f.kind=='holiday'}
    workdays={f.event_date for f in facts if f.kind=='workday' and f.value=='regular'}
    for f in facts:
        source=f.kind+':'+str(f.pk)
        if f.kind in ('return','meso_rx','meso_sale','salary_paid') and PayrollEvidenceReview.objects.filter(kind=f.kind,source_ref=f.source_ref).exclude(profile=profile).exists():
            c.issue('شناسه مدرک در پرونده فرد دیگری هم ثبت شده؛ محاسبه متوقف شد');continue
        if f.kind=='return':
            val=D(f.value)*10;c.add('refund',val,source)
            if percent is not None and mode!='none':
                pct=rate(cfg,{'doctor':'doctor_refund','call_center':'cc_refund','consultant':'consultant_refund'}.get(role,'unknown_refund'),c,True)
                if pct is not None:c.add('refund_deduction',-val*pct/100,source)
        elif f.kind=='mission':
            if f.event_date in missions:c.issue('مأموریت دستی و رکورد انجام تکراری هستند؛ قلم دستی وارد نشد');continue
            v=rate(cfg,'mission_driver' if f.value=='driver' else 'mission',c)
            if v is not None:c.add('mission',v,source)
        elif f.kind=='holiday' and f.value=='worked':
            v=rate(cfg,'holiday_cc' if role=='call_center' else 'holiday_other',c)
            if v is not None:c.add('holiday',v,source)
        elif f.kind=='target' and p.get('daily_target')=='on':
            if f.value=='normal':continue
            if target_rates is None:continue
            if f.value not in target_rates:c.issue('رنگ تارگت نامعتبر');continue
            v=target_rates[f.value]
            c.add('target',-v if f.value in ('zero','red') else v,source)
        elif f.kind=='salary_paid':c.add('paid_known',D(f.value)*10,source)
        elif f.kind=='bonus':c.add('bonus',D(f.value)*10,source)
        elif f.kind=='deduction':c.add('deduction',-D(f.value)*10,source)
        elif f.kind=='attendance':
            # Bound to a reviewed, exact source revision below; never free-form deductions.
            continue
        elif f.kind in ('meso_rx','meso_sale'):
            if f.kind=='meso_rx' and role!='doctor':c.issue('تجویز فقط برای پزشک');continue
            if f.kind=='meso_sale' and role=='doctor':c.issue('پیشنهاد دیگران برای پزشک قابل جمع نیست');continue
            kind='rx' if f.kind=='meso_rx' else 'other'
            if f.value.startswith('catalog:'):
                match=material_record(cfg,f.value)
                if not match:c.issue('نرخ تاریخ‌دار ماده کاتالوگ هنوز مشخص نشده؛ مبلغ وارد نشد');continue
                material_id,record=match;label=record['name']
                v=rate(record,kind,c)
            elif f.value in LEGACY_SLOTS:
                # Explicit old slot facts continue to use their historical version;
                # do not reinterpret a historic slot as a newly named product.
                label=cfg.get(f.value+'_name');material_id='legacy:'+f.value
                if not label:c.issue('ماده قدیمی بدون نام تأییدشده نیازمند تطبیق است');continue
                v=rate(cfg,f.value+'_'+kind,c)
            else:c.issue('شناسه ماده نامعتبر؛ مبلغ وارد نشد');continue
            if v is not None:
                c.add(f.kind,v,source);c.lines[-1].update(material=label,material_id=material_id)
    if p.get('daily_target')=='on':c.issue('روزهای مشمول تارگت باید تطبیق داده شوند')
    base=cfg.get('base_hours')
    scheduled=p.get('shift_minutes')
    if base not in ('',None) and scheduled not in ('',None):
        base_minutes=int(D(base)*60);scheduled_minutes=int(scheduled)
        hourly=rate(p,'overtime_override',c) if p.get('overtime_override') not in ('',None) else rate(cfg,'overtime',c)
        for a in Attendance.objects.filter(user=profile.user,date__gte=start,date__lt=end):
            if a.date in holidays:continue
            if a.date not in workdays:c.issue('نوع روز کاری (عادی یا تعطیل) باید بررسی شود؛ اضافه‌کاری حدسی ثبت نشد');continue
            # A verified check-in alone cannot prove checkout/worked minutes; exact approved correction required.
            actual,_,_=attendance_evidence(a)
            if actual is None:
                c.issue('حضور یا خروج برخی روزها تأیید کامل ندارد');continue
            mandatory,optional=attendance_minutes(actual,scheduled_minutes,base_minutes,p.get('optional_overtime')=='on')
            if hourly is not None:
                if mandatory:c.add('scheduled_ot',hourly*mandatory/60,'attendance:'+str(a.pk))
                if optional:c.add('optional_ot',hourly*optional/60,'attendance:'+str(a.pk))
    else:c.issue('ساعت پایه/شیفت اختصاصی کامل نیست')
    c.attendance_review=attendance_review_rows(profile,start,end,cfg,p,facts)
    for proposal in c.attendance_review:
        if proposal['apply_rial'] is not None:c.add('attendance',proposal['apply_rial'],proposal['source_ref']+':'+proposal['mode'])
        elif proposal['status']!='تعطیل؛ کسر حضور عادی اعمال نمی‌شود':c.issue('کسری حضور نیازمند بررسی/تأیید سند است')

    insured=p.get('insured','unknown')
    insurance=[f for f in facts if f.kind=='insurance']
    if insured=='yes':
        if len(insurance)==1:c.add('insurance',-D(insurance[0].value)*10,'insurance:'+str(insurance[0].pk))
        else:c.issue('بیمه سهم پرسنل نیازمند تعیین و تأیید است')
    elif insured!='no':c.issue('وضعیت بیمه هنوز تعیین نشده')
    else:c.add('insurance',ZERO,'not insured')
    old=PayrollMonthlyAdjustment.objects.filter(profile=profile,month_start=start).first()
    if old and any(v for v in [old.mission_toman,old.returned_sales_toman,old.bonus_toman,old.salary_deduction_toman,old.advance_toman,old.insurance_toman,old.absence_deduction_toman,old.late_deduction_toman]):
        c.issue('اقلام دستی قدیمی موجود است؛ تطبیق جلوگیری از دوباره‌شماری لازم است')
    family=family_allowance(profile,start,old)
    if family['needs_review']:c.issue('حق تأهل و اولاد نیازمند بررسی')
    if not family['needs_review']:c.add('family',family['total']*10,'family approved')
    else:
        if family['marriage'] is not None:c.add('family',family['marriage']*10,'marriage known')
        if family['child'] is not None:c.add('family',family['child']*10,'children known')
    c.issue('پوشش داده‌های ماه، تعطیلات، فیش‌های پرداخت‌شده و تکلیف قانونی هنوز تکمیل نشده؛ جمع فقط اقلام مستند است')
    return c.finish()
