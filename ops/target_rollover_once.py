"""One-time, operator-authorized monthly target rollover. No patient records."""
from decimal import Decimal, ROUND_DOWN
from django.db import transaction, connection
from django.db.models import Q
from core.models import Branch, EmployeeProfile, AuditLog
from core.sales_target_models import SalesTargetBand, TargetPercentPolicy
from django.core.exceptions import ValidationError
from collections import Counter
import time,traceback,inspect

def check(condition):
    if not condition:
        raise RuntimeError("TARGET_PRECONDITION_FAILED_LINE_"+str(inspect.currentframe().f_back.f_lineno))

def rollover(a):
    check(set(a)=={"y","s","t","n","p","i0","i","d","e"})
    check(type(a["e"]) is int and 0 < a["e"]-time.time() <=300)
    y,s,t=a["y"],a["s"],a["t"]
    check(1300<=y<=1500 and 1<=s<t<=12 and t==s+1)
    D=lambda n:Decimal(str(n))
    with transaction.atomic():
        with connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '4s'")
            # Prevent application saves from racing the empty-month precondition.
            cur.execute("LOCK TABLE core_salestargetband, core_targetpercentpolicy IN SHARE ROW EXCLUSIVE MODE")
        check(not SalesTargetBand.objects.filter(period_year=y,period_month=t).exists())
        check(not TargetPercentPolicy.objects.filter(period_year=y,period_month=t).exists())
        source=TargetPercentPolicy.objects.get(period_year=y,period_month=s)
        policy=TargetPercentPolicy(period_year=y,period_month=t,heavy_percent=source.heavy_percent,
            target_one_percent=source.target_one_percent,target_two_percent=source.target_two_percent)
        policy.full_clean(exclude=["updated_by"]) # Nullable system actor; all other fields validated.
        old=list(SalesTargetBand.objects.filter(period_year=y,period_month=s).select_related("branch").order_by("key"))
        branches={r.branch.name:r for r in old if r.scope=="branch"}
        check(set(branches)=={"نیاوران","پونک","اصفهان"})
        active_branches=set(Branch.objects.filter(is_active=True).filter(Q(country__code="IR")|Q(country__isnull=True)).exclude(name__icontains="ارومیه").exclude(name__icontains="افسریه").values_list("pk",flat=True))
        check(active_branches=={r.branch_id for r in branches.values()})
        check(branches["نیاوران"].sales_floor==D(a["n"]) and branches["پونک"].sales_floor==D(a["p"]) and branches["اصفهان"].sales_floor==D(a["i0"]))
        active=set(EmployeeProfile.objects.filter(role="call_center",is_active=True,user__is_active=True).values_list("user_id",flat=True))
        deps=[r for r in old if r.scope=="flower_deposit"]; flowers=[r for r in old if r.scope=="flower"]
        check({r.employee_id for r in deps}==active=={r.employee_id for r in flowers} and len(deps)==len(active)==len(flowers))
        source_total=sum(r.sales_floor for r in deps)
        check(source_total>0 and all(r.sales_floor>0 for r in deps))
        check(len([r for r in old if r.scope=="overall"])==1 and all(r.scope in {"overall","branch","flower","flower_deposit","call_center"} for r in old))
        # Largest remainder allocation: retain relative share and exact team floor.
        cent=D("0.01"); raw={r.pk:r.sales_floor*D(a["d"])/source_total for r in deps}
        amounts={k:v.quantize(cent,rounding=ROUND_DOWN) for k,v in raw.items()}
        remainder=int((D(a["d"])-sum(amounts.values()))/cent)
        check(0<=remainder<len(deps))
        for k in sorted(raw,key=lambda k:(-(raw[k]-amounts[k]),k))[:remainder]: amounts[k]+=cent
        check(sum(amounts.values())==D(a["d"]))
        desired=[]
        prefix=f"{y}-{s:02d}:"; dest=f"{y}-{t:02d}:"
        for row in old:
            if row.scope=="call_center": continue # team is derived from individual deposits, never create deprecated override
            check(row.key.startswith(prefix))
            floor=row.sales_floor
            if row.scope=="branch" and row.branch.name=="اصفهان": floor=D(a["i"])
            if row.scope=="overall": floor=D(a["n"])+D(a["p"])+D(a["i"])
            if row.scope=="flower_deposit": floor=amounts[row.pk]
            limits=policy.bands(floor)
            target=SalesTargetBand(key=dest+row.key[len(prefix):],period_year=y,period_month=t,
                scope=row.scope,branch_id=row.branch_id,employee_id=row.employee_id,
                heavy_limit=limits[0],sales_floor=limits[1],target_one=limits[2],target_two=limits[3])
            target.full_clean(exclude=["updated_by"]) # Nullable system actor.
            desired.append(target)
        check(len(desired)==4+2*len(active))
        policy.save(force_insert=True)
        SalesTargetBand.objects.bulk_create(desired)
        fresh=list(SalesTargetBand.objects.filter(period_year=y,period_month=t))
        check(len(fresh)==len(desired) and sum(r.sales_floor for r in fresh if r.scope=="flower_deposit")==D(a["d"]))
        check(sum(r.sales_floor for r in fresh if r.scope=="branch")==D(a["n"])+D(a["p"])+D(a["i"]))
        check(next(r.sales_floor for r in fresh if r.scope=="overall")==sum(r.sales_floor for r in fresh if r.scope=="branch"))
        check({r.employee_id:r.sales_floor for r in fresh if r.scope=="flower"}=={r.employee_id:r.sales_floor for r in flowers})
        AuditLog.objects.create(actor=None,action="authorized_target_rollover",method="SYSTEM",path="/sales-targets/",object_type="SalesTargetBand",object_id=f"{y}-{t:02d}",summary="Owner-directed monthly target setup; previous month preserved.",metadata={"source_month":s,"new_month":t,"year":y,"rows":len(fresh),"team_derived":True})
    print("TARGET_ROLLOVER_COMMITTED_VERIFIED",len(desired),flush=True)

def checked_rollover(a):
    try:
        rollover(a)
    except Exception as exc:
        # Do not publish exception contents, SQL, or employee/financial values.
        frames=traceback.extract_tb(exc.__traceback__)
        here=[f.lineno for f in frames if f.filename=="<string>"]
        print("TARGET_FAILURE_CLASS",type(exc).__name__,"SCRIPT_LINES",here,flush=True)
        if isinstance(exc,ValidationError) and hasattr(exc,"message_dict"):
            print("TARGET_VALIDATION_FIELDS",sorted(exc.message_dict),flush=True)
        if isinstance(exc,RuntimeError) and str(exc).startswith("TARGET_PRECONDITION_FAILED_LINE_"):
            print(str(exc),flush=True)
        raise SystemExit(1)
