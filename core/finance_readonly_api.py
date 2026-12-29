"""Dedicated bearer-authenticated financial totals; no per-transaction data or writes."""
import hashlib
import hmac
import os
import re
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo
from django.db.models import Case, CharField, Count, F, Q, Sum, Value, When
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from .crm_income_archive import archived_income_q
from .models import FinancialTransaction
from .jalali import gregorian_to_jalali, jalali_to_gregorian
from .sales_target_views import _deposit_filter


def _authorized(request):
    expected=os.getenv('FINANCE_TOTALS_READ_TOKEN_SHA256','')
    header=request.headers.get('Authorization','')
    if not re.fullmatch(r'[0-9a-f]{64}',expected) or not re.fullmatch(r'Bearer [0-9a-f]{64}',header):
        return False
    return hmac.compare_digest(hashlib.sha256(header[7:].encode('ascii')).hexdigest(),expected)


def totals_snapshot(now=None):
    tz=ZoneInfo('Asia/Tehran'); now=now or timezone.now(); day=now.astimezone(tz).date()
    jy,jm,_=gregorian_to_jalali(day.year,day.month,day.day)
    start=datetime.combine(day,time.min,tzinfo=tz)
    month_start=datetime(*jalali_to_gregorian(jy,jm,1),tzinfo=tz)
    manual=Q(source='manual')
    pending=manual & Q(review_status='pending')
    approved=manual & Q(review_status='approved')
    imported=~manual & Q(review_status='approved')
    today=Q(occurred_at__gte=start); month=Q(occurred_at__gte=month_start)
    scopes={'pending_all':pending,'pending_today':pending & today,'pending_month':pending & month,'approved_today_manual':approved & today,'approved_month_manual':approved & month,'approved_today_other_sources':imported & today,'approved_month_other_sources':imported & month}
    metrics={}
    for key,condition in scopes.items():
        metrics[key+'_rial']=Sum('amount',filter=condition)
        metrics[key+'_count']=Count('pk',filter=condition)
    relevant=(pending | ((approved|imported)&month))
    rows=FinancialTransaction.objects.filter(entry_type='inc',amount__gt=0,occurred_at__lte=now).exclude(archived_income_q()).filter(relevant).annotate(
        center=Case(When(_deposit_filter(),then=Value('کال‌سنتر')),When(branch__isnull=True,then=Value('بدون انتساب')),default=F('branch__name'),output_field=CharField())
    ).values('center').annotate(**metrics).order_by('center')
    totals={key:(Decimal(0) if key.endswith('_rial') else 0) for key in metrics}
    result=[]
    for row in rows:
        item={'center':row['center']}
        for key in metrics:
            v=row[key] or (Decimal(0) if key.endswith('_rial') else 0)
            totals[key]+=v;item[key]=str(v) if key.endswith('_rial') else v
        result.append(item)
    return {'schema':1,'as_of':now.isoformat(),'timezone':'Asia/Tehran','date':str(day),'jalali_month':f'{jy}-{jm:02d}','currency':'IRR','scope':'positive income receipts only; manual and other reportable sources separate; archived CRM receipts from Tehran 1405/10/01 excluded','centers':result,'total':{key:str(v) if key.endswith('_rial') else v for key,v in totals.items()}}


@never_cache
@require_GET
def finance_totals_readonly(request):
    if not _authorized(request):return JsonResponse({'error':'unauthorized'},status=401)
    if request.GET:return JsonResponse({'error':'no query parameters accepted'},status=400)
    return JsonResponse(totals_snapshot(),json_dumps_params={'ensure_ascii':False})
