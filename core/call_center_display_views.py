"""Privacy-preserving wall display: sales percentages and aggregate today appointment counts."""
from collections import defaultdict
from datetime import datetime, timedelta, time
from decimal import Decimal
import ipaddress
import unicodedata
from io import BytesIO

from django import forms
from django.conf import settings
from django.db import transaction
from django.db.models import Sum, Count, Q, Exists, OuterRef
from types import SimpleNamespace
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods
from PIL import Image, ImageOps, UnidentifiedImageError

from .call_center_identity import call_center_display_name, arghavan_profile
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .models import EmployeeProfile, Branch, VisitAppointment, ReferralLead, LeadCallSession, LeadFollowUpLog, CallCenterDisplayPhotoPreference, CallCenterDisplayMessage, AuditLog
from .sales_target_models import SalesTargetBand, TargetPercentPolicy
from .sales_target_views import (_period_receipts, _deposit_filter, _attributed_flower_receipts,
                                 _verified_pilot, _call_center_gauge, _monthly_target_plans, _pending_flower_branch_sales)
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


def target_track(value, limits, pending=ZERO):
    """CSS positions only; no financial amounts cross the monitor boundary."""
    if not limits:
        return None
    heavy,floor,one,two=limits
    scale=two*Decimal('1.20')
    if scale<=0:
        return None
    pos=lambda v: str(round(max(ZERO,min(v/scale*100,Decimal('100'))),2))+'%'
    return {'heavy':pos(heavy),'floor':pos(floor),'one':pos(one),'two':pos(two),'pointer':pos(value),'pending_pointer':pos(value+pending) if pending>ZERO else None}


def flower_stage(value, limits):
    """Positive, exact milestones only; never encode a shortfall as red."""
    if not limits or not (ZERO < limits[1] <= limits[2] <= limits[3]):
        return ('unset', 'هدف تنظیم نشده')
    _,floor,one,two=limits
    if value>=two: return ('two', 'تارگت دوم محقق شد')
    if value>=one: return ('one', 'تارگت اول محقق شد')
    if value>=floor: return ('floor', 'کف فروش محقق شد')
    return ('neutral', 'در مسیر هدف')


def month_comparison_window(today, start, year,month):
    """Match elapsed Jalali days, including 29/30/31-day boundaries."""
    py,pm=(year-1,12) if month==1 else (year,month-1)
    prev=datetime(*jalali_to_gregorian(py,pm,1)).date()
    days=min((today-start).days+1,(start-prev).days)
    return py,pm,prev,days,start+timedelta(days=days),prev+timedelta(days=days)


def flower_comparison(current, previous, current_target, previous_target, days):
    """Only coarse percentages, with a percentage-point (not monetary) change."""
    missing={'current':'—','previous':'—','delta':'—','tone':'unset','day':str(days)}
    if previous is None or not current_target or not previous_target or min(current_target,previous_target)<=0:
        return missing
    a=max(0,int(current/current_target*100));b=max(0,int(previous/previous_target*100));d=a-b
    return {'current':f'{a}%','previous':f'{b}%','delta':f'{abs(d)}',
            'tone':'up' if d>0 else 'down' if d<0 else 'equal','day':str(days)}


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


def wall_dial(amount,plan,pending=ZERO):
    """Exactly the employee SVG geometry, but strip every monetary field.
    Daily levels are guidance, never disciplinary labels.
    """
    g=_call_center_gauge('wall','',amount,{'wall':plan} if plan else {},pending_amount=pending)
    return {'percent':g.get('progress_text','—'), 'segments':[{'color':color,'dash':dash} for color,dash in g.get('segments',[])],
            'needle':g.get('needle_angle',''), 'level':g['level'],'pending_needle':g.get('pending_needle_angle',''),'pending_percent':g.get('pending_progress_text','')}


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


def wall_team_pulse(today, operator_ids, *, now=None):
    """Only aggregate Iranian operational data; no lead identity crosses the wall.

    Conversion = distinct leads with a completed contact recorded today and
    a valid call-center booking created today. Not a count of dial attempts.
    Legacy call logs and final call plaques are deduplicated by lead.
    """
    from .call_center_group_reporting import VALID_BOOKING_STATUSES, CLOSED_STATUSES, CLOSED_RESULTS
    local_now=timezone.localtime(now or timezone.now())
    start=timezone.make_aware(datetime.combine(today,time.min))
    end=timezone.make_aware(datetime.combine(today+timedelta(days=1),time.min))
    cutoff=min(local_now,end) if local_now.date()==today else end
    window=dict(created_at__gte=start,created_at__lt=end,created_at__lte=cutoff)
    leads=ReferralLead.objects.filter(country__code='IR',school_enrollment__isnull=True)
    bookings=VisitAppointment.objects.filter(lead_id=OuterRef('pk'),branch__country__code='IR',status__in=VALID_BOOKING_STATUSES)
    completed=LeadCallSession.objects.filter(lead_id=OuterRef('pk'),actor_id__in=operator_ids,
        state='final',data__outcome__in=('answered','follow_up','not_interested','do_not_contact'),**window)
    logs=LeadFollowUpLog.objects.filter(lead_id=OuterRef('pk'),actor_id__in=operator_ids,
        result__in=('follow_up','appointment','won','sale_lost','not_interested'),**window)
    contacted=leads.alias(contact=Exists(completed)|Exists(logs)).filter(contact=True)
    denominator=contacted.count()
    booked=contacted.alias(booked_today=Exists(bookings.filter(source='call_center',created_by_id__in=operator_ids,**window))).filter(booked_today=True).count()
    overdue=leads.filter(assigned_to__user_id__in=operator_ids).alias(has_booking=Exists(bookings)).filter(has_booking=False).exclude(
        status__in=CLOSED_STATUSES).exclude(contact_result__in=CLOSED_RESULTS).exclude(call_profile__do_not_contact=True)
    due=Q(next_follow_up__lt=today)
    if local_now.date()==today:
        due|=Q(next_follow_up=today,next_follow_up_time__lt=local_now.time())
    return {'overdue':str(overdue.filter(due).count()),
            'conversion':percentage(Decimal(booked),Decimal(denominator)) if denominator else '—'}


def center_staff():
    return EmployeeProfile.objects.filter(branch__in=display_branches(),is_active=True,
        user__is_active=True,role__in=('manager','doctor','consultant','receptionist','employee','quality_control')
    ).exclude(avatar='').exclude(avatar__isnull=True).order_by('branch_id','role','user_id')


def operators():
    return EmployeeProfile.objects.filter(role='call_center',is_active=True,
            user__is_active=True,country__code='IR').select_related('user').order_by('user_id')


# The wall shows the seven requested human-facing flower aliases.
# Do not change operational roles, lead ownership, targets or finance totals.
WALL_ALIASES=('بنفشه','خورشیدی','نرگس','لاله','گندم','یاسمن','ارغوان')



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



def gandom_photo_candidates():
    # Only a photograph already eligible for the internal wallboard, from a
    # consultant in the requested center. No staff name or id is in source.
    return center_staff().filter(role='consultant',branch__name__icontains='نیاوران').select_related('user')


def gandom_photo_profile():
    selected=CallCenterDisplayPhotoPreference.objects.filter(alias='gandom').values_list('profile_id',flat=True).first()
    return gandom_photo_candidates().filter(pk=selected).first() if selected else None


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


def current_wall_message():
    return CallCenterDisplayMessage.objects.filter(pk='main').values_list('text', flat=True).first() or ''


class WallMessageForm(forms.Form):
    text = forms.CharField(max_length=100, error_messages={
        'required': 'برای نمایش، پیام کوتاهی وارد کنید؛ برای حذف، دکمه پاک کردن را بزنید.',
        'max_length': 'پیام باید حداکثر ۱۰۰ نویسه باشد.',
    })

    def clean_text(self):
        text = ' '.join(self.cleaned_data['text'].split())
        if not text:
            raise forms.ValidationError('پیام خالی است؛ برای حذف، دکمه پاک کردن را بزنید.')
        if any(unicodedata.category(c).startswith('C') and c not in ('\u200c', '\u200d') for c in text):
            raise forms.ValidationError('فقط متن معمولی و نویسه‌های مجاز را وارد کنید.')
        return text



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
    if "ارغوان" in roster:
        all_ids.add(roster["ارغوان"].user_id)
    gandom_photo=gandom_photo_profile() if 'گندم' in roster else None
    people={p.user_id:{'name':name,'photo':photo_url(gandom_photo if name=='گندم' and gandom_photo else p,management)}
            for name,p in roster.items()}
    monthly=defaultdict(lambda:ZERO); daily=defaultdict(lambda:ZERO); deposits=defaultdict(lambda:ZERO); daily_deposits=defaultdict(lambda:ZERO)
    active=_verified_pilot(start)
    py,pm,prev_start,compare_days,current_cut,prev_cut=month_comparison_window(today,start,y,m)
    comparable=defaultdict(lambda:ZERO); previous=defaultdict(lambda:ZERO)
    # Historical periods not covered by the verified attribution pilot are
    # not comparable. Do not display historical deposits as combined sales.
    previous_active=active and _verified_pilot(prev_start)
    previous_bands={}
    if previous_active:
        prev_policy=TargetPercentPolicy.objects.filter(period_year=py,period_month=pm).first() or TargetPercentPolicy(period_year=py,period_month=pm)
        previous_bands={r.employee_id:prev_policy.bands(r.sales_floor)[2]*Decimal('10000000')
            for r in SalesTargetBand.objects.filter(period_year=py,period_month=pm,scope='flower',employee_id__in=all_ids)}
        # Classify the full period before filtering by day: a later duplicate
        # must still exclude an earlier receipt under the existing rules.
        for receipt,owner,phone,reason in classify_flower_receipts(_period_receipts(prev_start,start).filter(branch__country__code='IR')).values():
            if owner and owner.pk in all_ids and timezone.localtime(receipt.occurred_at).date()<prev_cut:
                previous[owner.pk]+=receipt.amount
        for uid,amount,occurred in _attributed_flower_receipts(_period_receipts(prev_start,prev_cut).filter(
                _deposit_filter(),review_status='approved')).filter(flower_id__in=all_ids).values_list('flower_id','amount','occurred_at'):
            previous[uid]+=amount
    if active:
        receipts=_period_receipts(start,end).filter(branch__country__code='IR')
        for receipt,owner,phone,reason in classify_flower_receipts(receipts).values():
            if owner and owner.pk in all_ids:
                monthly[owner.pk]+=receipt.amount
                if timezone.localtime(receipt.occurred_at).date()<current_cut:
                    comparable[owner.pk]+=receipt.amount
                if timezone.localtime(receipt.occurred_at).date()==today:
                    daily[owner.pk]+=receipt.amount
    for uid,amount,occurred in _attributed_flower_receipts(_period_receipts(start,end).filter(
             _deposit_filter(),review_status='approved')).filter(flower_id__in=all_ids).values_list('flower_id','amount','occurred_at'):
        deposits[uid]+=amount
        if timezone.localtime(occurred).date()<current_cut:
            comparable[uid]+=amount
        if timezone.localtime(occurred).date()==today:
            daily_deposits[uid]+=amount
    policy=TargetPercentPolicy.objects.filter(period_year=y,period_month=m).first() or TargetPercentPolicy(period_year=y,period_month=m)
    limits={r.employee_id:tuple(v*Decimal('10000000') for v in policy.bands(r.sales_floor))
            for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='flower',employee_id__in=all_ids)}
    bands={pk:vals[2] for pk,vals in limits.items()}
    pending_flowers=defaultdict(lambda:ZERO,_pending_flower_branch_sales(start,end) if active else {})
    pending_daily_deposits=ZERO
    for uid,amount,occurred in _attributed_flower_receipts(_period_receipts(start,end).filter(_deposit_filter(),review_status='pending',amount__gt=0)).filter(flower_id__in=all_ids).values_list('flower_id','amount','occurred_at'):
        pending_flowers[uid]+=amount
        if timezone.localtime(occurred).date()==today:pending_daily_deposits+=amount
    flowers=[]
    for pk,p in sorted(people.items(),key=lambda p:p[1]['name']):
        value=monthly[pk]+deposits[pk]
        stage,label=flower_stage(value,limits.get(pk) if active else None)
        flowers.append({**p,'progress':step(value,bands.get(pk)) if active else 'unset',
              'percent':percentage(value,bands.get(pk)) if active else '—',
              'track':target_track(value,limits.get(pk),pending_flowers[pk]) if active else None,
              'pending_percent':percentage(value+pending_flowers[pk],bands.get(pk)) if active and pending_flowers[pk]>ZERO and pk in bands else '',
              'day_percent':percentage(daily[pk]+daily_deposits[pk],bands[pk]/Decimal((end-start).days)) if active and pk in bands else '—',
              'stage':stage,'stage_label':label,
              'comparison':flower_comparison(comparable[pk],previous[pk] if previous_active else None,bands.get(pk),previous_bands.get(pk),compare_days)})
    if 'ارغوان' not in roster:
        flowers.append({'name':'ارغوان','photo':'','progress':'unset','percent':'—','track':None,'day_percent':'—',
                        'stage':'unset','stage_label':'هدف تنظیم نشده','pending_percent':'','comparison':flower_comparison(ZERO,None,None,None,compare_days)})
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
    pending_branch={row['branch_id']:row['amount'] for row in _period_receipts(today,today+timedelta(days=1)).filter(review_status='pending',amount__gt=0,branch__in=branches).values('branch_id').annotate(amount=Sum('amount'))}
    plans=_monthly_target_plans(policy,all_ids)
    days=(end-start).days
    photos_by_branch=defaultdict(list)
    for person in center_staff():
        photos_by_branch[person.branch_id].append(photo_url(person, management))
    branch_gauges=[]
    for b in branches:
        value=branch_receipts.get(b.pk,ZERO)
        plan=daily_plan(plans.get(f'branch:{b.pk}'),days)
        dial=wall_dial(value,plan,pending_branch.get(b.pk,ZERO))
        branch_gauges.append({'name':b.name,'progress':step(value,plan.target_one*Decimal('10000000') if plan else None),
                             'percent':dial['percent'],'dial':dial,'photos':photos_by_branch[b.pk],'caption':'فروش امروز مرکز' if plan or not value else 'فروش ثبت شده؛ هدف تعیین نشده'})
    # Afseriyeh has its own approved deposit metric, separate from the verified
    # branch sales attributed to flowers. Reuse the existing staff team deposit
    # target and do not silently include a branch sale a second time.
    cc_plan=daily_plan(plans.get('call_center'),days)
    cc_amount=sum(daily_deposits.values(),ZERO)
    cc_dial=wall_dial(cc_amount,cc_plan,pending_daily_deposits)
    branch_gauges.append({'name':'افسریه · کال‌سنتر','progress':step(cc_amount,cc_plan.target_one*Decimal('10000000') if cc_plan else None),
                         'percent':cc_dial['percent'],'dial':cc_dial,'photos':[p['photo'] for p in people.values() if p['photo']],
                         'caption':'بیعانه تأییدشده امروز' if cc_plan or not cc_amount else 'بیعانه ثبت شده؛ هدف تعیین نشده'})
    return {'management_message':current_wall_message(),'doctor_photo':photo_url(doctor_profile(), management),'flowers':flowers,'daily':leaders(daily,people),
            'monthly':leaders(monthly,people),'branches':branch_gauges,'team':team,
            'team_pulse':wall_team_pulse(today,all_ids),'team_percent':percentage(team_value,team_target),'team_day':step(day_value,day_target),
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
def display_message(request):
    require_lan(request)
    return JsonResponse({'text': current_wall_message()}, json_dumps_params={'ensure_ascii':False})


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
@require_http_methods(['GET','POST'])
@csrf_protect
@sensitive_post_parameters('text')
def management_display(request):
    require_management(request)
    if request.method=='POST':
        action = request.POST.get('action')
        if action in {'wall_message_clear','wall_message_save'}:
            message_form = WallMessageForm(request.POST)
            if action == 'wall_message_clear' or message_form.is_valid():
                text = '' if action == 'wall_message_clear' else message_form.cleaned_data['text']
                with transaction.atomic():
                    message, _ = CallCenterDisplayMessage.objects.update_or_create(
                        key='main', defaults={'text':text, 'updated_by':request.user})
                    AuditLog.objects.create(actor=request.user, action='wall_message_clear' if not text else 'wall_message_save',
                        path=request.path, method='POST', object_type='CallCenterDisplayMessage', object_id=message.pk,
                        summary='پاک کردن پیام نمایشگر' if not text else 'انتشار پیام نمایشگر')
                return redirect('management_call_center_display')
            # Keep the active message unchanged; let the executive correct the draft.
            return _render_management_display(request, message_form=message_form, status=400)
        if action != 'gandom_photo':
            raise Http404
        selected=request.POST.get('profile','')
        if selected:
            if not selected.isascii() or not selected.isdigit() or len(selected)>18:
                raise Http404
            profile=gandom_photo_candidates().filter(pk=int(selected)).first()
            if profile is None: raise Http404
        else: profile=None
        pref,_=CallCenterDisplayPhotoPreference.objects.update_or_create(
            alias='gandom',defaults={'profile':profile,'updated_by':request.user})
        AuditLog.objects.create(actor=request.user,action='wall_photo_preference',path=request.path,method='POST',
            object_type='CallCenterDisplayPhotoPreference',object_id=pref.pk,summary='تغییر تصویر نمایشگر بدون تغییر فروش یا هویت')
        return redirect('management_call_center_display')
    return _render_management_display(request)


def _render_management_display(request, *, message_form=None, status=200):
    current=gandom_photo_profile()
    payload=wall_payload(management=True)
    return render(request,'core/call_center_display.html',{'payload':payload,'management_mode':True, 'message_form':message_form,
        'message_draft':message_form.data.get('text','')[:100] if message_form is not None else payload['management_message'],
        'gandom_photo_candidates':gandom_photo_candidates(),'gandom_photo_selected':current.pk if current else None}, status=status)


@never_cache
@require_GET
def management_display_data(request):
    require_management(request)
    return JsonResponse(wall_payload(management=True),json_dumps_params={'ensure_ascii':False})


@never_cache
@require_GET
def management_display_message(request):
    require_management(request)
    return JsonResponse({'text': current_wall_message()}, json_dumps_params={'ensure_ascii':False})


@never_cache
@require_GET
def management_display_photo(request,pk):
    require_management(request)
    return _photo_response(pk)
