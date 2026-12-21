import re
from collections import defaultdict
from functools import wraps

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .models import TelephoneBill, TelephoneLine, TelephoneLineChange
from .views import _is_executive_user

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_AUDIT = ("custodian", "custodian_center", "handover_receipt", "sim_returned", "accounts_returned")


def owner_only(view):
    @never_cache
    @login_required
    @wraps(view)
    def protected(request, *args, **kwargs):
        if request.user.get_username() != "drjavaherian" or not _is_executive_user(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return protected


class LineForm(forms.ModelForm):
    class Meta:
        model = TelephoneLine
        exclude = ("updated_at",)
        widgets = {"tested_on": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def clean_number(self):
        value = re.sub(r"[\s()-]", "", self.cleaned_data["number"].translate(_DIGITS))
        if not re.fullmatch(r"\+?[0-9]{5,15}", value):
            raise forms.ValidationError("شمارهٔ معتبر وارد کنید.")
        return value

    def clean(self):
        data = super().clean()
        if data.get("owner") == TelephoneLine.Owner.PERSONAL:
            if not data.get("personal_owner"):
                self.add_error("personal_owner", "نام مالک حقیقی را وارد کنید.")
        else:
            data["personal_owner"] = ""
        if data.get("custodian") and data.get("sim_returned"):
            self.add_error("sim_returned", "برای ثبت برگشت، فیلد تحویل‌گیرندهٔ فعلی را پاک کنید.")
        if not data.get("custodian"):
            data["custodian_center"] = ""
        return data


class BillForm(forms.ModelForm):
    class Meta:
        model = TelephoneBill
        fields = ("lines", "reference", "payer", "amount", "due_on", "paid_on", "receipt")
        widgets = {k: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for k in ("due_on", "paid_on")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lines"].label_from_instance = lambda x: f"{x.number} | {x.owner_label}"

    def clean(self):
        data = super().clean()
        if data.get("paid_on") and not data.get("receipt"):
            self.add_error("receipt", "برای ثبت پرداخت، شمارهٔ پیگیری را وارد کنید.")
        if data.get("paid_on") and data["paid_on"] > timezone.localdate():
            self.add_error("paid_on", "تاریخ پرداخت در آینده نیست.")
        return data


@owner_only
@require_safe
def inventory(request):
    filters = {key: request.GET.get(key, "") for key in ("q", "center", "owner", "kind", "carrier", "group", "review")}
    filters["q"] = filters["q"].strip()[:120]
    if filters["group"] not in ("center", "owner", "type", "none"):
        filters["group"] = "center"
    qs = TelephoneLine.objects.order_by("number").prefetch_related("bills")
    for key in ("center", "owner", "kind", "carrier"):
        if filters[key]:
            qs = qs.filter(**{key: filters[key]})
    if filters["q"]:
        q = filters["q"]
        qs = qs.filter(Q(number__icontains=q.translate(_DIGITS)) | Q(custodian__icontains=q) | Q(personal_owner__icontains=q))
    groups = defaultdict(list)
    today = timezone.localdate()
    all_lines = list(qs)
    review_count = 0
    for line in all_lines:
        bills = list(line.bills.all())
        line.last_payment = max((x for x in bills if x.paid_on), key=lambda x: (x.paid_on, x.pk), default=None)
        line.next_bill = min((x for x in bills if not x.paid_on and x.due_on), key=lambda x: x.due_on, default=None)
        line.review = line.needs_review or bool(line.next_bill and line.next_bill.due_on < today)
        review_count += line.review
        if filters["review"] == "1" and not line.review:
            continue
        group = filters["group"]
        key = (line.get_center_display() if group == "center" else line.get_owner_display() if group == "owner"
               else ("حقیقی" if line.owner == TelephoneLine.Owner.PERSONAL else "حقوقی") if group == "type"
               else "همهٔ خطوط")
        groups[key].append(line)
    order = {}
    if filters["group"] == "center":
        order = {label: index for index, (_, label) in enumerate(TelephoneLine.Center.choices)}
    return render(request, "core/telephone_inventory.html", {
        "filters": filters, "groups": sorted(groups.items(), key=lambda x: (order.get(x[0], 99), x[0])),
        "centers": TelephoneLine.Center.choices, "owners": TelephoneLine.Owner.choices,
        "carriers": TelephoneLine._meta.get_field("carrier").choices, "kinds": TelephoneLine.Kind.choices, "total": len(all_lines), "review_count": review_count,
        "unassigned_count": sum(x.center == TelephoneLine.Center.UNASSIGNED for x in all_lines), "today": today,
    })


@owner_only
@require_http_methods(["GET", "POST"])
def line_form(request, pk=None):
    with transaction.atomic():
        queryset = TelephoneLine.objects.select_for_update() if request.method == "POST" else TelephoneLine.objects
        line = get_object_or_404(queryset, pk=pk) if pk else TelephoneLine()
        previous = {k: getattr(line, k) for k in _AUDIT}
        form = LineForm(request.POST if request.method == "POST" else None, instance=line)
        if request.method == "POST" and form.is_valid():
            line = form.save()
            current = {k: getattr(line, k) for k in _AUDIT}
            if not pk or previous != current:
                TelephoneLineChange.objects.create(line=line, actor_label=request.user.get_username(), previous=previous, current=current)
            return redirect("telephone_inventory")
    return render(request, "core/telephone_inventory.html", {
        "form": form, "line": line, "form_title": "جزئیات و ویرایش خط" if pk else "افزودن خط",
        "history": line.changes.order_by("-changed_at")[:30] if pk else (),
        "bills": line.bills.order_by("-created_at")[:30] if pk else (),
    })


@owner_only
@require_http_methods(["GET", "POST"])
def bill_form(request, pk=None):
    bill = get_object_or_404(TelephoneBill, pk=pk) if pk else None
    form = BillForm(request.POST if request.method == "POST" else None, instance=bill, initial={"lines": request.GET.getlist("line")})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
        return redirect("telephone_inventory")
    return render(request, "core/telephone_inventory.html", {"form": form, "form_title": "ثبت یا ویرایش سابقهٔ قبض"})
