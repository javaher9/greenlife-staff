"""Single-use owner-directed target credit transaction. No raw data in logs."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import time as clock
from django.db import transaction, connection
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from core.models import Branch, EmployeeProfile, FinancialTransaction, AuditLog
from core.sales_target_models import SalesTargetBand, BranchTargetCredit
from core.jalali import gregorian_to_jalali,jalali_to_gregorian
from core.sales_target_views import _branch_credit_deltas, _period_receipts, _millions

def check(flag,code):
    if not flag:raise RuntimeError(code)

def norm(s):
    return " ".join(s.replace("ي","ی").replace("ك","ک").split())

def apply(a):
    check(set(a)=={"branch","recipient","source","dest","expiry"},"BAD_SCOPE")
    check(type(a["expiry"]) is int and 0<a["expiry"]-clock.time()<=300,"STALE_AUTH")
    day=date.fromisoformat(a["source"])
    check(day<=timezone.localdate() and day>=timezone.localdate()-timedelta(days=31),"BAD_DATE")
    sy,sm,_=gregorian_to_jalali(day.year,day.month,day.day)
    dy,dm=(sy-1,12) if sm==1 else (sy,sm-1)
    check(a["dest"]==[dy,dm],"BAD_DEST")
    with transaction.atomic():
        with connection.cursor() as cur:cur.execute("SET LOCAL lock_timeout = '4s'")
        branches=list(Branch.objects.select_for_update().filter(is_active=True,name=a["branch"]))
        check(len(branches)==1,"BRANCH_NOT_UNIQUE")
        branch=branches[0]
        people=[p for p in EmployeeProfile.objects.filter(branch=branch,is_active=True,user__is_active=True,role="consultant").select_related("user") if (norm(p.user.last_name)==norm(a["recipient"]) or norm(p.user.get_full_name()).split()[-1:]==[norm(a["recipient"])])]
        check(len(people)==1,"RECIPIENT_NOT_UNIQUE")
        recipient=people[0].user
        check(not BranchTargetCredit.objects.filter(branch=branch,source_date=day).exists(),"ALREADY_EXISTS_VERIFY_READ_ONLY")
        bands=SalesTargetBand.objects.filter(scope="branch",branch=branch)
        check(bands.filter(period_year=sy,period_month=sm).exists() and bands.filter(period_year=dy,period_month=dm).exists(),"TARGETS_MISSING")
        actual=_period_receipts(day,day+timedelta(days=1)).filter(review_status="approved",branch=branch)
        def rows():
            return list(actual.annotate(seller=Coalesce("appointment__consultation_plan__consultant_id","recorded_by_id")).order_by("pk").values_list("pk","amount","occurred_at","seller"))
        before=rows()
        check(bool(before),"NO_APPROVED_RECEIPTS")
        check(all(row[3]==recipient.pk for row in before),"SELLER_ATTRIBUTION_MISMATCH")
        total=_millions(sum((row[1] for row in before),Decimal("0")))
        check(total>0,"NONPOSITIVE_TOTAL")
        old_start=date(*jalali_to_gregorian(dy,dm,1))
        new_start=date(*jalali_to_gregorian(sy,sm,1))
        ny,nm=(sy+1,1) if sm==12 else (sy,sm+1)
        new_end=date(*jalali_to_gregorian(ny,nm,1))
        old_b,old_p=_branch_credit_deltas(old_start,new_start)
        new_b,new_p=_branch_credit_deltas(new_start,new_end)
        credit=BranchTargetCredit.objects.create(branch=branch,recipient=recipient,source_date=day,created_by=None,reason="Owner-authorized target-only prior-month credit")
        AuditLog.objects.create(actor=None,action="target_credit_transfer",path="/sales-targets/",method="SYSTEM",object_type="BranchTargetCredit",object_id=str(credit.pk),summary="Owner-directed target-only credit; financial receipts unchanged")
        ob,op=_branch_credit_deltas(old_start,new_start)
        nb,np=_branch_credit_deltas(new_start,new_end)
        check(ob.get(branch.pk,0)-old_b.get(branch.pk,0)==total and nb.get(branch.pk,0)-new_b.get(branch.pk,0)==-total,"BRANCH_VERIFY_FAILED")
        check(op.get(recipient.pk,0)-old_p.get(recipient.pk,0)==total and np.get(recipient.pk,0)-new_p.get(recipient.pk,0)==-total,"RECIPIENT_VERIFY_FAILED")
        check(rows()==before,"FINANCIAL_SOURCE_CHANGED")
    print("TARGET_CREDIT_COMMITTED_VERIFIED",flush=True)

def checked(a):
    try:apply(a)
    except RuntimeError as e:
        code=str(e)
        if code.isupper() and code.replace("_","").isalnum():print("TARGET_CREDIT_BLOCKED",code,flush=True)
        raise SystemExit(1)
    except Exception as e:
        print("TARGET_CREDIT_FAILURE_CLASS",type(e).__name__,flush=True)
        raise SystemExit(1)
