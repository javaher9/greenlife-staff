from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .country_workspace import country_for_user
from .models import CreativeIdea

STAFF_ROLES = {"admin", "internal_manager", "manager", "employee", "call_center",
               "consultant", "doctor", "receptionist", "quality_control"}
MANAGER_ROLES = {"admin", "internal_manager", "manager"}


def _profile(user):
    if not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return None
    profile = getattr(user, "profile", None)
    return profile if profile and profile.is_active and profile.role in STAFF_ROLES else None


def can_submit(user):
    return _profile(user) is not None


def can_manage(user):
    profile = _profile(user)
    return bool(profile and (profile.role in MANAGER_ROLES or user.is_superuser
                            or user.username.lower() in settings.EXECUTIVE_USERNAMES))


def _management_queryset(request):
    if not can_manage(request.user):
        raise PermissionDenied
    profile = _profile(request.user)
    rows = CreativeIdea.objects.select_related("author", "branch", "country")
    if request.user.is_superuser or request.user.username.lower() in settings.EXECUTIVE_USERNAMES or profile.role == "admin":
        return rows
    if profile.role == "manager":
        return rows.filter(branch_id=profile.branch_id) if profile.branch_id else rows.none()
    # The internal manager can see organization-level ideas in the current
    # country workspace, but no unscoped fall-through on absent country.
    if getattr(request, "country_scope_code", "") == "ALL":
        return rows
    country = getattr(request, "country_scope", None)
    return rows.filter(country=country) if country else rows.none()


class IdeaForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        category = CreativeIdea.Category
        self.fields["category"].choices = [
            ("", "انتخاب موضوع"),
            ("گرین‌لایف", [(x.value, x.label) for x in
                 (category.SALES, category.ORDER, category.CUSTOMER, category.OTHER)]),
            ("همکاران", [(x.value, x.label) for x in (category.MORALE, category.WELLBEING)]),
        ]

    class Meta:
        model = CreativeIdea
        fields = ("category", "description")
        labels = {"category": "زمینه ایده", "description": "ایده‌ات را بنویس"}
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5, "maxlength": 3000, "placeholder": "پیشنهادتان را به زبان ساده بنویسید…"}),
        }


class ReviewForm(forms.Form):
    status = forms.ChoiceField(choices=CreativeIdea.Status.choices, label="وضعیت بررسی")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def submit(request):
    profile = _profile(request.user)
    if not profile:
        raise PermissionDenied
    form = IdeaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        idea = form.save(commit=False)
        idea.title = " ".join(idea.description.split())[:120]
        idea.author = request.user
        idea.branch = profile.branch
        idea.country = country_for_user(request.user)
        idea.save()
        messages.success(request, "ایده خلاقانه شما ثبت شد. ممنون از همراهی‌تان.")
        return redirect("creative_idea_submit")
    rows = CreativeIdea.objects.filter(author=request.user)
    page = Paginator(rows, 15).get_page(request.GET.get("page"))
    return render(request, "core/creative_ideas.html", {"form": form, "page": page})


@never_cache
@login_required
@require_http_methods(["GET"])
def inbox(request):
    rows = _management_queryset(request)
    status, category = request.GET.get("status", ""), request.GET.get("category", "")
    if status in CreativeIdea.Status.values:
        rows = rows.filter(status=status)
    if category in CreativeIdea.Category.values:
        rows = rows.filter(category=category)
    author_filter = request.GET.get("author", "")
    if author_filter.isascii() and author_filter.isdecimal() and 0 < len(author_filter) <= 18:
        rows = rows.filter(author_id=int(author_filter))
    else:
        author_filter = ""
    page = Paginator(rows, 20).get_page(request.GET.get("page"))
    return render(request, "core/creative_ideas.html", {
        "management": True, "page": page, "category_choices": CreativeIdea.Category.choices,
        "status_choices": CreativeIdea.Status.choices, "category": category, "status": status,
        "author_filter": author_filter,
    })


@never_cache
@login_required
@require_POST
def review(request, pk):
    idea = get_object_or_404(_management_queryset(request), pk=pk)
    form = ReviewForm(request.POST)
    if form.is_valid():
        idea.status = form.cleaned_data["status"]
        idea.reviewed_by = request.user
        idea.reviewed_at = timezone.now()
        idea.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        messages.success(request, "وضعیت بررسی به‌روز شد.")
    else:
        messages.error(request, "وضعیت معتبر انتخاب کنید.")
    return redirect("creative_ideas_inbox")
