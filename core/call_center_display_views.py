"""Privacy-preserving wall display: sales percentages and aggregate today appointment counts."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import ipaddress
import re
from io import BytesIO

from django.conf import settings
from django.db.models import Sum, Count, Q
from types import SimpleNamespace
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from PIL import Image, ImageOps, UnidentifiedImageError

from .call_center_identity import call_center_display_name, _normalize
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .models import EmployeeProfile, Branch, VisitAppointment
from .sales_target_models import SalesTargetBand, TargetPercentPolicy
from .sales_target_views import (_period_receipts, _deposit_filter, _attributed_flower_receipts,
                                 _verified_pilot, _call_center_gauge, _monthly_target_plans)
from .verified_flower_sales import classify_flower_receipts

ZERO=Decimal('0')
STEPS=('empty','bud','sprout','rising','low-mid','half','growing','strong','near','almost','complete','exceeded')


def require_lan(request):
    # Separate public app explicitly runs with LAN_MODE False; Host cannot
    # enable it. LAN nginx overwrites X-Real-IP using the socket address.
    if not settings.LAN_MODE or request.get_host().split(':')[0]!='192.168.40.96':
        raise Http404
    try:
        ip=ipaddress.ip_address(request.META.get('HTTP_X_REAL_IP') or request.META.get('REMOTE_ADDR',''))
        networks=[ipaddress.ip_network(n.strip()) for n in
            getattr(settings,'CALL_CENTER_DISPLAY_NETWORKS','192.168.40.0/24,127.0.0.1/32').split(',') if n.strip()]
        if not any(ip in network for network in networks):
            raise Http404
    except ValueError:
        raise Http404


def step(value,target):
    if target is None or target<=0:
        return 'unset'
    if value<=0:
        return 'empty'
    if value>=target:
        return 'complete' if value==target else 'exceeded'
    i=int(value/target*Decimal('10'))
    return STEPS[max(1,min(i,9))]


def percentage(value,target):
    if target is None or target<=0:
        return '—'
    return str(max(0,int(value/target*100)))+'%'


def target_track(value, limits):
    """CSS positions only; no financial amounts cross the monitor boundary."""
    if not limits:
        return None
    heavy,floor,one,two=limits
    scale=two*Decimal('1.20')
    if scale<=0:
        return None
    pos=lambda v: str(round(max(ZERO,min(v/scale*100,Decimal('100'))),2))+'%'
    return {'heavy':pos(heavy),'floor':pos(floor),'one':pos(one),'two':pos(two),'pointer':pos(value)}


def appointment_curves(start,end,branches):
    """All real visit appointments (all sources, including direct), by scheduled day.

    Keep the same normalized scale for the individual centers and the total.
    Future days contain only already-booked appointments, not a projection.
    """
    colors={'نیاوران':'mint','پونک':'cyan','اصفهان':'plum'}
    visits=VisitAppointment.objects.filter(branch__in=branches,appointment_date__gte=start,
        appointment_date__lt=end).exclude(status='cancelled')
    by_branch=defaultdict(dict);total=defaultdict(int)
    for row in visits.values('branch_id','appointment_date').annotate(n=Count('pk')):
        day=row['appointment_date'];by_branch[row['branch_id']][day]=row['n'];total[day]+=row['n']
    days=(end-start).days
    peak=max(total.values(),default=0)
    series=[]
    for name,color in colors.items():
        selected=[b.pk for b in branches if name in b.name]
        if selected:
            series.append((name,color,{start+timedelta(days=i):sum(by_branch[pk].get(start+timedelta(days=i),0) for pk in selected) for i in range(days)}))
    series.append(('کل مراکز','gold',total))
    result=[]
    for name,color,data in series:
        points=[]
        if peak:
            for i in range(days):
                x=round(12+976*i/max(1,days-1),2)
                y=round(130-118*data.get(start+timedelta(days=i),0)/peak,2)
                points.append(f'{x},{y}')
        result.append({'name':name,'color':color,'points':' '.join(points)})
    return result


def display_branches():
    # Same active Iranian treatment-center scope as the management target page.
    return Branch.objects.filter(is_active=True).filter(Q(country__code='IR')|Q(country__isnull=True)).exclude(
        name__icontains='ارومیه').exclude(name__icontains='افسریه')


def daily_plan(plan,days):
    if not plan:return None
    return SimpleNamespace(**{name:getattr(plan,name)/Decimal(days) for name in ('heavy_limit','sales_floor','target_one','target_two')})


def wall_dial(amount,plan):
    """Exactly the employee SVG geometry, but strip every monetary field.
    Daily levels are guidance, never disciplinary labels.
    """
    g=_call_center_gauge('wall','',amount,{'wall':plan} if plan else {})
    return {'percent':g.get('progress_text','—'), 'segments':[{'color':color,'dash':dash} for color,dash in g.get('segments',[])],
            'needle':g.get('needle_angle',''), 'level':g['level']}


def actual_appointments_today(today,branches):
    due=VisitAppointment.objects.filter(branch__in=branches,appointment_date=today)
    counts={row['status']:row['n'] for row in due.values('status').annotate(n=Count('pk'))}
    total_due=sum(counts.values())
    cancelled=counts.get('cancelled',0)
    arrived=counts.get('arrived',0)+counts.get('completed',0)
    no_show=counts.get('no_show',0)
    booked=total_due-cancelled
    # Only an explicit no-show is red. Unresolved bookings (including future
    # or past-time bookings without an outcome) remain yellow, never inferred.
    pending=booked-arrived-no_show
    breakdown=[
        {'key':'arrived','label':'مراجعه کرده','count':str(arrived)},
        {'key':'no_show','label':'عدم مراجعه','count':str(no_show)},
        {'key':'pending','label':'در انتظار نتیجه','count':str(pending)},
        {'key':'cancelled','label':'لغوشده','count':str(cancelled)},
    ]
    # Booking contribution is based on the creation date, across all sources;
    # attendance is based on scheduled date. These are not interchangeable.
    created=VisitAppointment.objects.filter(branch__in=branches,created_at__date=today).exclude(status='cancelled')
    total=created.count();shares=[]
    for branch in branches:
        n=created.filter(branch=branch).count()
        shares.append({'name':branch.name,'percent':percentage(Decimal(n),Decimal(total)) if total else '—'})
    return booked,arrived,shares,breakdown


def center_staff():
    return EmployeeProfile.objects.filter(branch__in=display_branches(),is_active=True,
        user__is_active=True,role__in=('manager','doctor','consultant','receptionist','employee','quality_control')
    ).exclude(avatar='').exclude(avatar__isnull=True).order_by('branch_id','role','user_id')


def operators():
    return EmployeeProfile.objects.filter(role='call_center',is_active=True,
            user__is_active=True,country__code='IR').select_related('user').order_by('user_id')


# The wall shows only the six requested human-facing flower aliases.
# Do not change operational roles, lead ownership, targets or finance totals.
WALL_ALIASES=('بنفشه','خورشیدی','نرگس','لاله','گندم','ارغوان')


def arghavan_profile():
    candidates=list(EmployeeProfile.objects.filter(branch__in=display_branches().filter(name__icontains='پونک'),
        is_active=True,user__is_active=True).select_related('user').order_by('user_id'))
    def identity(p):
        return _normalize(' '.join((p.user.first_name,p.user.last_name,p.user.username)))
    def alias(p):
        return any(a in identity(p) for a in ('ارغوان','arghavan','arqavan','arghawan'))
    def surname(p):
        return bool(re.search(r'(?<!\w)حسینی(?!\w)',identity(p))) or any(a in identity(p) for a in ('hosseini','hoseini','hossaini','hosaini','husseini','huseini','hosseni','hoseni'))
    explicit=[p for p in candidates if alias(p)]
    if len(explicit)==1:return explicit[0]
    if explicit:return None
    matches=[p for p in candidates if surname(p)]
    human_operators=[p for p in matches if p.role=='call_center']
    if len(human_operators)==1:return human_operators[0]
    return matches[0] if len(matches)==1 else None


def wall_roster():
    roster={}
    profiles=list(operators())
    for name in WALL_ALIASES[:-1]:
        matches=[p for p in profiles if call_center_display_name(p.user)==name]
        if len(matches)==1:roster[name]=matches[0]
    arghavan=arghavan_profile()
    if arghavan and arghavan.user_id not in {p.user_id for p in roster.values()}:
        roster['ارغوان']=arghavan
    return roster


def doctor_profile():
    # Never substitute an unrelated administrator's photo.
    return EmployeeProfile.objects.filter(user__username__iexact='drjavaherian',is_active=True,
          user__is_active=True).exclude(avatar='').exclude(avatar__isnull=True).first()


def photo_url(profile, management=False):
    view = "management_call_center_display_photo" if management else "call_center_display_photo"
    return reverse(view,args=[profile.pk]) if profile and profile.avatar else ""


def leaders(totals,profiles):
    vals=sorted({v for k,v in totals.items() if k in profiles and v>0},reverse=True)[:3]
    return [{'members':[profiles[k] for k,v in sorted(totals.items(),key=lambda p:profiles.get(p[0],{}).get('name',''))
                        if k in profiles and v==level],
             'tone':('leading','following','following')[i]} for i,level in enumerate(vals)]


def wall_payload(today=None, *, management=False):
    today=today or timezone.localdate()
    y,m,_=gregorian_to_jalali(today.year,today.month,today.day)
    ny,nm=(y+1,1) if m==12 else (y,m+1)
    start=datetime(*jalali_to_gregorian(y,m,1)).date()
    end=datetime(*jalali_to_gregorian(ny,nm,1)).date()
    # Finance aggregation retains every genuine operational operator including
    # hidden ones; only the visible roster and rankings are narrowed.
    all_ids=set(operators().values_list('user_id',flat=True))
    roster=wall_roster()
    people={p.user_id:{'name':name,'photo':photo_url(p,management)}
            for name,p in roster.items()}
    monthly=defaultdict(lambda:ZERO); daily=defaultdict(lambda:ZERO); deposits=defaultdict(lambda:ZERO); daily_deposits=defaultdict(lambda:ZERO)
    active=_verified_pilot(start)
    if active:
        receipts=_period_receipts(start,end).filter(branch__country__code='IR')
        for receipt,owner,phone,reason in classify_flower_receipts(receipts).values():
            if owner and owner.pk in all_ids:
                monthly[owner.pk]+=receipt.amount
                if timezone.localtime(receipt.occurred_at).date()==today:
                    daily[owner.pk]+=receipt.amount
    for uid,amount,occurred in _attributed_flower_receipts(_period_receipts(start,end).filter(
             _deposit_filter(),review_status='approved')).filter(flower_id__in=all_ids).values_list('flower_id','amount','occurred_at'):
        deposits[uid]+=amount
        if timezone.localtime(occurred).date()==today:
            daily_deposits[uid]+=amount
    policy=TargetPercentPolicy.objects.filter(period_year=y,period_month=m).first() or TargetPercentPolicy(period_year=y,period_month=m)
    limits={r.employee_id:tuple(v*Decimal('10000000') for v in policy.bands(r.sales_floor))
            for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='flower',employee_id__in=all_ids)}
    bands={pk:vals[2] for pk,vals in limits.items()}
    flowers=[{**p,'progress':step(monthly[pk]+deposits[pk],bands.get(pk)) if active else 'unset',
              'percent':percentage(monthly[pk]+deposits[pk],bands.get(pk)) if active else '—',
              'track':target_track(monthly[pk]+deposits[pk],limits.get(pk)) if active else None,
              'day_percent':percentage(daily[pk]+daily_deposits[pk],bands[pk]/Decimal((end-start).days)) if active and pk in bands else '—'}
             for pk,p in sorted(people.items(),key=lambda p:p[1]['name'])]
    if 'ارغوان' not in roster:
        flowers.append({'name':'ارغوان','photo':'','progress':'unset','percent':'—','track':None,'day_percent':'—'})
    team_target=sum(bands.values(),ZERO) if all_ids and set(bands)==all_ids and active else None
    team_value=sum(monthly.values(),ZERO)+sum(deposits.values(),ZERO)
    day_target=team_target/Decimal((end-start).days) if team_target else None
    day_value=sum(daily.values(),ZERO)+sum(daily_deposits.values(),ZERO)
    team=step(team_value,team_target)
    branches=list(display_branches().order_by('name'))
    booked,arrived,booking_shares,appointment_breakdown=actual_appointments_today(today,branches)
    # Daily income follows today’s approved manual receipts, exactly like the
    # management finance target numerator without month-only courtesy credits.
    today_income=_period_receipts(today,today+timedelta(days=1)).filter(review_status='approved')
    branch_receipts={row['branch_id']:row['amount'] for row in today_income.filter(
        branch__in=branches).values('branch_id').annotate(amount=Sum('amount'))}
    plans=_monthly_target_plans(policy,all_ids)
    days=(end-start).days
    photos_by_branch=defaultdict(list)
    for person in center_staff():
        photos_by_branch[person.branch_id].append(photo_url(person, management))
    branch_gauges=[]
    for b in branches:
        value=branch_receipts.get(b.pk,ZERO)
        plan=daily_plan(plans.get(f'branch:{b.pk}'),days)
        dial=wall_dial(value,plan)
        branch_gauges.append({'name':b.name,'progress':step(value,plan.target_one*Decimal('10000000') if plan else None),
                             'percent':dial['percent'],'dial':dial,'photos':photos_by_branch[b.pk],'caption':'فروش امروز مرکز' if plan or not value else 'فروش ثبت شده؛ هدف تعیین نشده'})
    # Afseriyeh has its own approved deposit metric, separate from the verified
    # branch sales attributed to flowers. Reuse the existing staff team deposit
    # target and do not silently include a branch sale a second time.
    cc_plan=daily_plan(plans.get('call_center'),days)
    cc_amount=sum(daily_deposits.values(),ZERO)
    cc_dial=wall_dial(cc_amount,cc_plan)
    branch_gauges.append({'name':'افسریه · کال‌سنتر','progress':step(cc_amount,cc_plan.target_one*Decimal('10000000') if cc_plan else None),
                         'percent':cc_dial['percent'],'dial':cc_dial,'photos':[p['photo'] for p in people.values() if p['photo']],
                         'caption':'بیعانه تأییدشده امروز' if cc_plan or not cc_amount else 'بیعانه ثبت شده؛ هدف تعیین نشده'})
    return {'doctor_photo':photo_url(doctor_profile(), management),'flowers':flowers,'daily':leaders(daily,people),
            'monthly':leaders(monthly,people),'branches':branch_gauges,'team':team,
            'team_percent':percentage(team_value,team_target),'team_day':step(day_value,day_target),
            'team_day_percent':percentage(day_value,day_target),'curves':appointment_curves(start,end,branches),'today_marker':str(round(12+976*(today-start).days/max(1,(end-start).days-1),2)),
            'month_days':str((end-start).days),'today_day':str((today-start).days+1),
            'booking_shares':booking_shares,
            'appointment_total':str(sum(int(x['count']) for x in appointment_breakdown)),
            'appointment_breakdown':appointment_breakdown,
            # Explicitly resolved consultations only. Cancelled and unresolved
            # appointments are not successes or failures.
            'resolved_arrival_percent':percentage(Decimal(arrived),Decimal(arrived+next(int(x['count']) for x in appointment_breakdown if x['key']=='no_show'))),
            'appointments':step(Decimal(arrived),Decimal(booked)) if booked else 'unset',
            'appointments_percent':percentage(Decimal(arrived),Decimal(booked)) if booked else '—',
            'appointments_status':'نوبت‌ها در جریان' if booked else 'هنوز نوبتی ثبت نشده',
            'sale_status':'به‌روز' if active else 'در انتظار فعال‌سازی انتساب فروش'}


@never_cache
@require_GET
def display(request):
    require_lan(request)
    return render(request,'core/call_center_display.html',{'payload':wall_payload()})


@never_cache
@require_GET
def display_data(request):
    require_lan(request)
    return JsonResponse(wall_payload(),json_dumps_params={'ensure_ascii':False})


@never_cache
@require_GET
def display_photo(request,pk):
    require_lan(request)
    return _photo_response(pk)


def _photo_response(pk):
    profile=next((p for p in wall_roster().values() if p.pk==pk),None) or center_staff().filter(pk=pk).first()
    doctor=doctor_profile()
    if not profile and doctor and doctor.pk==pk:
        profile=doctor
    if not profile or not profile.avatar:
        raise Http404
    try:
        with profile.avatar.open('rb') as source:
            image=ImageOps.exif_transpose(Image.open(source)).convert('RGB')
            image.thumbnail((180,180))
            buffer=BytesIO()
            image.save(buffer,format='WEBP',quality=85)
            return HttpResponse(buffer.getvalue(),content_type='image/webp')
    except (OSError,ValueError,UnidentifiedImageError):
        raise Http404


def require_management(request):
    # The public management path always requires an active configured executive.
    user=request.user
    profile=getattr(user,'profile',None)
    if not (user.is_authenticated and user.is_active and profile and profile.is_active
            and not request.session.get('impersonator_user_id')
            and user.username.lower() in {str(n).lower() for n in settings.EXECUTIVE_USERNAMES}):
        raise Http404


@never_cache
@require_GET
def management_display(request):
    require_management(request)
    return render(request,'core/call_center_display.html',{'payload':wall_payload(management=True),'management_mode':True})


@never_cache
@require_GET
def management_display_data(request):
    require_management(request)
    return JsonResponse(wall_payload(management=True),json_dumps_params={'ensure_ascii':False})


@never_cache
@require_GET
def management_display_photo(request,pk):
    require_management(request)
    return _photo_response(pk)
