import re

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_safe

from .models import ResearchCollaboration
from .views import _is_executive_user


class CollaborationForm(forms.ModelForm):
    consent = forms.BooleanField(label="موافقم فقط برای پیگیری این درخواست با من تماس گرفته شود.")
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    def clean_contact(self):
        contact = self.cleaned_data["contact"].translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        if "@" in contact:
            forms.EmailField().clean(contact)
        else:
            contact = re.sub(r"[ ()-]", "", contact)
            if not re.fullmatch(r"\+?[0-9]{8,15}", contact):
                raise forms.ValidationError("ایمیل یا شمارهٔ تماس معتبر وارد کنید.")
        return contact

    class Meta:
        model = ResearchCollaboration
        fields = ("name", "area", "experience", "contact")
        labels = {"name":"نام", "area":"زمینهٔ همکاری", "experience":"تجربهٔ مرتبط (اختیاری)", "contact":"ایمیل یا شمارهٔ تماس"}
        widgets = {"experience": forms.Textarea(attrs={"rows": 3, "maxlength": 500})}


@never_cache
@require_http_methods(["GET", "POST"])
def receive(request):
    form = CollaborationForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if not form.cleaned_data["website"]:
            form.save()
        return redirect("research_collaboration_thanks")
    return render(request, "core/research_collaboration.html", {"form": form})


@never_cache
@require_safe
def thanks(request):
    return render(request, "core/research_collaboration.html", {"thanks": True})


@never_cache
@require_safe
@login_required
def inbox(request):
    if request.user.get_username() != "drjavaherian" or not _is_executive_user(request.user):
        raise PermissionDenied
    page = Paginator(ResearchCollaboration.objects.order_by("-created_at", "-pk"), 25).get_page(request.GET.get("page"))
    return render(request, "core/research_collaboration.html", {"inbox": True, "page": page})
