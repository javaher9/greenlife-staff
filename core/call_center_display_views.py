"""Number-free wall display, served only by the dedicated Afseriyeh LAN backend."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
import ipaddress
from io import BytesIO

from django.conf import settings
from django.db.models import Sum, Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from PIL import Image, ImageOps, UnidentifiedImageError

from .call_center_identity import call_center_display_name, FLOWER_NAME_RULES
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .models import EmployeeProfile, Branch, VisitAppointment
from .sales_target_models import SalesTargetBand, TargetPercentPolicy
from .sales_target_views import (_period_receipts, _deposit_filter, _attributed_flower_receipts,
                                 _verified_pilot, _branch_credit_deltas)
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


def appointment_curves(start,today,branches):
    """Shared scale, distinct booked leads per scheduled day; no counts in payload."""
    colors={'نیاوران':'mint','پونک':'cyan','اصفهان':'plum'}
    series={}
    for name in colors:
        ids=[b.pk for b in branches if name in b.name]
        series[name]={row['appointment_date']:row['n'] for row in
            VisitAppointment.objects.filter(branch_id__in=ids,source='call_center',lead__isnull=False,
                 appointment_date__gte=start,appointment_date__lte=today).exclude(status='cancelled')
                 .values('appointment_date').annotate(n=Count('lead_id',distinct=True))}
    days=(today-start).days+1
    peak=max((n for data in series.values() for n in data.values()),default=0)
    result=[]
    for name,color in colors.items():
        points=[]
        if peak>0:
            for i in range(days):
                x=round(988-(976*i/max(1,days-1)),2)
                y=round(130-118*series[name].get(start+timedelta(days=i),0)/peak,2)
                points.append(f'{x},{y}')
        result.append({'name':name,'color':color,'points':' '.join(points)})
    return result


def display_branches():
    return Branch.objects.filter(is_active=True,country__code='IR').exclude(
        name__icontains='ارومیه').exclude(name__icontains='افسریه')


def center_staff():
    return EmployeeProfile.objects.filter(branch__in=display_branches(),is_active=True,
        user__is_active=True,role__in=('manager','doctor','consultant','receptionist','employee','quality_control')
    ).exclude(avatar='').exclude(avatar__isnull=True).order_by('branch_id','role','user_id')


def operators():
    return EmployeeProfile.objects.filter(role='call_center',is_active=True,
            user__is_active=True,country__code='IR').select_related('user').order_by('user_id')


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
    aliases={name for _,name in FLOWER_NAME_RULES}
    people={}
    generic=iter('الف ب پ ت ث ج چ ح خ د ذ ر ز ژ س ش ص ض ط ظ ع غ ف ق ک گ ل م ن و ه ی'.split())
    for operator in operators():
        name=call_center_display_name(operator.user)
        people[operator.user_id]={'name':name if name in aliases else 'گل '+next(generic,'دیگر'),
                                   'photo':photo_url(operator, management)}
    monthly=defaultdict(lambda:ZERO); daily=defaultdict(lambda:ZERO); deposits=defaultdict(lambda:ZERO); daily_deposits=defaultdict(lambda:ZERO)
    active=_verified_pilot(start)
    if active:
        receipts=_period_receipts(start,end).filter(branch__country__code='IR')
        for receipt,owner,phone,reason in classify_flower_receipts(receipts).values():
            if owner and owner.pk in people:
                monthly[owner.pk]+=receipt.amount
                if timezone.localtime(receipt.occurred_at).date()==today:
                    daily[owner.pk]+=receipt.amount
    for uid,amount,occurred in _attributed_flower_receipts(_period_receipts(start,end).filter(
             _deposit_filter(),review_status='approved')).filter(flower_id__in=people).values_list('flower_id','amount','occurred_at'):
        deposits[uid]+=amount
        if timezone.localtime(occurred).date()==today:
            daily_deposits[uid]+=amount
    policy=TargetPercentPolicy.objects.filter(period_year=y,period_month=m).first() or TargetPercentPolicy(period_year=y,period_month=m)
    limits={r.employee_id:tuple(v*Decimal('10000000') for v in policy.bands(r.sales_floor))
            for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='flower',employee_id__in=people)}
    bands={pk:vals[2] for pk,vals in limits.items()}
    flowers=[{**p,'progress':step(monthly[pk]+deposits[pk],bands.get(pk)) if active else 'unset',
              'percent':percentage(monthly[pk]+deposits[pk],bands.get(pk)) if active else '—',
              'track':target_track(monthly[pk]+deposits[pk],limits.get(pk)) if active else None}
             for pk,p in sorted(people.items(),key=lambda p:p[1]['name'])]
    team_target=sum(bands.values(),ZERO) if people and set(bands)==set(people) and active else None
    team_value=sum(monthly.values(),ZERO)+sum(deposits.values(),ZERO)
    day_target=team_target/Decimal((end-start).days) if team_target else None
    day_value=sum(daily.values(),ZERO)+sum(daily_deposits.values(),ZERO)
    team=step(team_value,team_target)
    due=VisitAppointment.objects.filter(appointment_date=today,source='call_center',lead__isnull=False,
                                         branch__country__code='IR').exclude(status='cancelled')
    booked=due.values('lead_id').distinct().count()
    arrived=due.filter(status__in=('arrived','completed')).values('lead_id').distinct().count()
    branches=list(display_branches().order_by('name'))
    branch_receipts={row['branch_id']:row['amount'] for row in _period_receipts(start,end).filter(
        branch__in=branches,review_status='approved').values('branch_id').annotate(amount=Sum('amount'))}
    credits,_=_branch_credit_deltas(start,end)
    branch_bands={r.branch_id:policy.bands(r.sales_floor)[2]*Decimal('10000000')
        for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='branch',branch__in=branches)}
    photos_by_branch=defaultdict(list)
    for person in center_staff():
        photos_by_branch[person.branch_id].append(photo_url(person, management))
    branch_gauges=[]
    for b in branches:
        value=branch_receipts.get(b.pk,ZERO)+credits.get(b.pk,ZERO)*Decimal('10000000')
        target=branch_bands.get(b.pk)
        branch_gauges.append({'name':b.name,'progress':step(value,target),
                             'percent':percentage(value,target),'photos':photos_by_branch[b.pk]})
    return {'doctor_photo':photo_url(doctor_profile(), management),'flowers':flowers,'daily':leaders(daily,people),
            'monthly':leaders(monthly,people),'branches':branch_gauges,'team':team,
            'team_percent':percentage(team_value,team_target),'team_day':step(day_value,day_target),
            'team_day_percent':percentage(day_value,day_target),'curves':appointment_curves(start,today,branches),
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
    profile=operators().filter(pk=pk).first() or center_staff().filter(pk=pk).first()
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
