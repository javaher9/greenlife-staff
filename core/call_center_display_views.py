"""Number-free wall display, served only by the dedicated Afseriyeh LAN backend."""
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import ipaddress
from io import BytesIO

from django.conf import settings
from django.db.models import Sum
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


def operators():
    return EmployeeProfile.objects.filter(role='call_center',is_active=True,
            user__is_active=True,country__code='IR').select_related('user').order_by('user_id')


def doctor_profile():
    # Never substitute an unrelated administrator's photo.
    return EmployeeProfile.objects.filter(user__username__iexact='drjavaherian',is_active=True,
          user__is_active=True).exclude(avatar='').exclude(avatar__isnull=True).first()


def photo_url(profile):
    return reverse('call_center_display_photo',args=[profile.pk]) if profile and profile.avatar else ''


def leaders(totals,profiles):
    vals=sorted({v for k,v in totals.items() if k in profiles and v>0},reverse=True)[:3]
    return [{'members':[profiles[k] for k,v in sorted(totals.items(),key=lambda p:profiles.get(p[0],{}).get('name',''))
                        if k in profiles and v==level],
             'tone':('leading','following','following')[i]} for i,level in enumerate(vals)]


def wall_payload(today=None):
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
                                   'photo':photo_url(operator)}
    monthly=defaultdict(lambda:ZERO); daily=defaultdict(lambda:ZERO); deposits=defaultdict(lambda:ZERO)
    active=_verified_pilot(start)
    if active:
        receipts=_period_receipts(start,end).filter(branch__country__code='IR')
        for receipt,owner,phone,reason in classify_flower_receipts(receipts).values():
            if owner and owner.pk in people:
                monthly[owner.pk]+=receipt.amount
                if timezone.localtime(receipt.occurred_at).date()==today:
                    daily[owner.pk]+=receipt.amount
    for uid,amount in _attributed_flower_receipts(_period_receipts(start,end).filter(
             _deposit_filter(),review_status='approved')).filter(flower_id__in=people).values_list('flower_id','amount'):
        deposits[uid]+=amount
    policy=TargetPercentPolicy.objects.filter(period_year=y,period_month=m).first() or TargetPercentPolicy(period_year=y,period_month=m)
    bands={r.employee_id:policy.bands(r.sales_floor)[2]*Decimal('10000000')
           for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='flower',employee_id__in=people)}
    flowers=[{**p,'progress':step(monthly[pk]+deposits[pk],bands.get(pk)) if active else 'unset'}
             for pk,p in sorted(people.items(),key=lambda p:p[1]['name'])]
    team=step(sum(monthly.values(),ZERO)+sum(deposits.values(),ZERO),sum(bands.values(),ZERO)) if people and set(bands)==set(people) and active else 'unset'
    due=VisitAppointment.objects.filter(appointment_date=today,source='call_center',lead__isnull=False,
                                         branch__country__code='IR').exclude(status='cancelled')
    booked=due.values('lead_id').distinct().count()
    arrived=due.filter(status__in=('arrived','completed')).values('lead_id').distinct().count()
    branches=list(Branch.objects.filter(is_active=True,country__code='IR').exclude(
        name__icontains='ارومیه').exclude(name__icontains='افسریه').order_by('name'))
    branch_receipts={row['branch_id']:row['amount'] for row in _period_receipts(start,end).filter(
        branch__in=branches,review_status='approved').values('branch_id').annotate(amount=Sum('amount'))}
    credits,_=_branch_credit_deltas(start,end)
    branch_bands={r.branch_id:policy.bands(r.sales_floor)[2]*Decimal('10000000')
        for r in SalesTargetBand.objects.filter(period_year=y,period_month=m,scope='branch',branch__in=branches)}
    branch_gauges=[{'name':b.name,'progress':step(branch_receipts.get(b.pk,ZERO)+credits.get(b.pk,ZERO)*Decimal('10000000'),branch_bands.get(b.pk))}
                  for b in branches]
    return {'doctor_photo':photo_url(doctor_profile()),'flowers':flowers,'daily':leaders(daily,people),
            'monthly':leaders(monthly,people),'branches':branch_gauges,'team':team,
            'appointments':step(Decimal(arrived),Decimal(booked)) if booked else 'unset',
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
    profile=operators().filter(pk=pk).first()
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
