from django import forms
from django.contrib.auth.decorators import login_required
from django.db.models import F, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from django.contrib import messages

from .private_event_models import PrivateCallCenterEvent, PrivateCallCenterGuest


def events_for(user):
    if not user.is_authenticated or not user.is_active:
        return PrivateCallCenterEvent.objects.none()
    return PrivateCallCenterEvent.objects.filter(active=True, editors__pk=user.pk, editors__is_active=True, editors__profile__is_active=True, editors__profile__role="call_center")


class GuestForm(forms.ModelForm):
    revision = forms.IntegerField(min_value=0)

    class Meta:
        model = PrivateCallCenterGuest
        fields = ("name", "phone", "confirmed", "present", "companions", "note")
        widgets = {"phone": forms.TextInput(attrs={"inputmode": "tel", "dir": "ltr"})}

    def clean_phone(self):
        import re
        from .models import normalize_lead_phone
        raw = self.cleaned_data["phone"]
        if not raw:
            return ""
        if not re.fullmatch(r"[0-9۰-۹٠-٩+()\s-]+", raw):
            raise forms.ValidationError("رقم‌های شماره را بررسی کنید.")
        clean = normalize_lead_phone(raw)
        if not re.fullmatch(r"09[0-9]{9}", clean or ""):
            raise forms.ValidationError("شماره موبایل را کامل وارد کنید یا خالی بگذارید.")
        return clean


@login_required
@never_cache
@csrf_protect
@require_http_methods(["GET", "POST"])
def private_call_center_event(request, slug):
    event = get_object_or_404(events_for(request.user), slug=slug)
    query = (request.POST.get("q") if request.method == "POST" else request.GET.get("q")) or ""
    query = query.strip()[:100]
    if request.method == "POST":
        guest_id = request.POST.get("guest", "")
        if not guest_id.isascii() or not guest_id.isdigit() or len(guest_id) > 18:
            return HttpResponse("ردیف معتبر نیست.", status=400)
        guest = get_object_or_404(event.guests, pk=int(guest_id))
        form = GuestForm(request.POST, instance=guest)
        if not form.is_valid():
            messages.error(request, "ذخیره نشد. نام، شماره و تعداد همراه را بررسی کنید.")
        else:
            form_data = dict(form.cleaned_data)
            revision = form_data.pop("revision")
            updated = PrivateCallCenterGuest.objects.filter(
                pk=guest.pk, event_id__in=events_for(request.user), revision=revision,
            ).update(**form_data, revision=F("revision") + 1, updated_at=timezone.now(), updated_by=request.user)
            if not updated:
                messages.error(request, "این ردیف در این فاصله تغییر کرده یا دسترسی ویرایش پایان یافته است.")
            else:
                messages.success(request, "ذخیره شد.")
        from urllib.parse import urlencode
        suffix = "?" + urlencode({"q": query}) if query else ""
        return redirect(f'{reverse("private_call_center_event", args=[event.slug])}{suffix}#guest-{guest.pk}')

    roster = event.guests.all()
    guests = roster.filter(Q(name__icontains=query) | Q(phone__icontains=query) | Q(introducer__icontains=query)) if query else roster
    return render(request, "core/call_center/private_event.html", {
        "event": event, "guests": guests, "q": query,
        "confirmed_total": roster.filter(confirmed=True).count(),
        "present_total": roster.filter(present=True).count(),
    })
