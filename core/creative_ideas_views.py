from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.db import transaction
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
from .forms import JalaliDateField
from .meeting_forms import PersianStaffChoiceField
from .meeting_views import _audit, _notify_assignee, _sync_task
from .models import Branch, CreativeIdea, CreativeIdeaDailyMeeting, MeetingActionItem, MeetingMinute

STAFF_ROLES = {"admin", "internal_manager", "manager", "employee", "call_center",
               "consultant", "doctor", "receptionist", "quality_control", "referral_supervisor"}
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
    rows = CreativeIdea.objects.select_related("author", "branch", "country", "meeting_action__meeting")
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


def can_refer_to_meeting(user):
    profile = _profile(user)
    # Existing meeting workspace is restricted to these two roles.
    return bool(profile and profile.role in {"admin", "internal_manager"})


class IdeaFilterForm(forms.Form):
    branch = forms.ModelChoiceField(queryset=Branch.objects.none(), required=False, label="مرکز", empty_label="همه مراکز")
    from_date = JalaliDateField(label="از تاریخ", required=False)
    to_date = JalaliDateField(label="تا تاریخ", required=False)

    def __init__(self, *args, rows, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["branch"].queryset = Branch.objects.filter(pk__in=rows.order_by().values_list("branch_id", flat=True).distinct()).order_by("name")

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("from_date") and cleaned.get("to_date") and cleaned["from_date"] > cleaned["to_date"]:
            raise forms.ValidationError("تاریخ شروع باید قبل از تاریخ پایان باشد.")
        return cleaned


class IdeaMeetingForm(forms.Form):
    assignee = PersianStaffChoiceField(queryset=get_user_model().objects.none(), label="مدیر داخلی مسئول")
    due_date = JalaliDateField(label="مهلت پیگیری")

    def __init__(self, *args, idea, actor, **kwargs):
        super().__init__(*args, **kwargs)
        options = get_user_model().objects.filter(is_active=True, profile__is_active=True,
                                                    profile__role="internal_manager")
        if idea.country_id:
            options = options.filter(profile__country_id=idea.country_id)
        else:
            options = options.none()
        options = options.order_by("first_name", "last_name", "pk")
        self.fields["assignee"].queryset = options
        if not self.is_bound:
            if options.filter(pk=actor.pk).exists():
                self.fields["assignee"].initial = actor.pk
            elif options.count() == 1:
                self.fields["assignee"].initial = options.first().pk
            self.fields["due_date"].initial = timezone.localdate() + timedelta(days=7)

    def clean_due_date(self):
        due = self.cleaned_data["due_date"]
        if due < timezone.localdate():
            raise forms.ValidationError("مهلت پیگیری نباید گذشته باشد.")
        return due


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
    filter_form = IdeaFilterForm(request.GET, rows=rows)
    if filter_form.is_valid():
        selected = filter_form.cleaned_data
        if selected["branch"]:
            rows = rows.filter(branch=selected["branch"])
        if selected["from_date"]:
            rows = rows.filter(created_at__date__gte=selected["from_date"])
        if selected["to_date"]:
            rows = rows.filter(created_at__date__lte=selected["to_date"])
    else:
        rows = rows.none()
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
    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "core/creative_ideas.html", {
        "filter_form": filter_form, "filter_query": query.urlencode(),
        "can_refer_to_meeting": can_refer_to_meeting(request.user),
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



@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def refer_to_meeting(request, pk):
    if not can_refer_to_meeting(request.user):
        raise PermissionDenied
    idea = get_object_or_404(_management_queryset(request), pk=pk)
    if idea.meeting_action_id:
        return redirect("meeting_action_update", pk=idea.meeting_action_id)
    form = IdeaMeetingForm(request.POST if request.method == "POST" else None, idea=idea, actor=request.user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Lock the idea only; nullable joined relations cannot be locked by PostgreSQL.
            locked = get_object_or_404(CreativeIdea.objects.select_for_update().filter(
                pk__in=_management_queryset(request).values("pk")), pk=pk)
            if locked.meeting_action_id:
                return redirect("meeting_action_update", pk=locked.meeting_action_id)
            assignee = form.cleaned_data["assignee"]
            # This is an explicitly opened follow-up, not minutes of a meeting that occurred.
            today = timezone.localdate()
            batch, _ = CreativeIdeaDailyMeeting.objects.get_or_create(date=today)
            batch = CreativeIdeaDailyMeeting.objects.select_for_update().get(pk=batch.pk)
            if batch.meeting_id:
                meeting = MeetingMinute.objects.select_for_update().get(pk=batch.meeting_id)
                if meeting.status == "closed":
                    messages.error(request, "صورت‌جلسه پیگیری ایده‌های امروز بسته شده است؛ ابتدا آن را باز کنید.")
                    return redirect("meeting_minute_detail", pk=meeting.pk)
            else:
                meeting = MeetingMinute.objects.create(
                    title="پیگیری ایده‌های پرسنل",
                    meeting_date=today, created_by=request.user,
                    summary="ارجاع‌های اجرایی روز از ایده من برای بررسی و پیگیری؛ این رکورد گزارش جلسه برگزارشده نیست.",
                )
                batch.meeting = meeting
                batch.save(update_fields=["meeting"])
            action = MeetingActionItem.objects.create(
                meeting=meeting, title=f"بررسی و پیگیری ایده #{locked.pk}",
                description=locked.description, assigned_to=assignee,
                due_date=form.cleaned_data["due_date"], status="todo",
            )
            _sync_task(action, request.user)
            _notify_assignee(action)
            _audit(request, "creative_idea_refer", action, "ارجاع ایده به صورت‌جلسه برای پیگیری",
                   {"idea_id": locked.pk, "meeting_id": meeting.pk, "assignee_id": assignee.pk})
            locked.meeting_action = action
            if locked.status in (CreativeIdea.Status.NEW, CreativeIdea.Status.REVIEW):
                locked.status = CreativeIdea.Status.SELECTED
            locked.save(update_fields=["meeting_action", "status"])
        messages.success(request, "ایده به صورت‌جلسه و کارهای مدیر داخلی ارجاع شد.")
        return redirect("meeting_action_update", pk=action.pk)
    return render(request, "core/creative_idea_refer.html", {"form": form, "idea": idea})
