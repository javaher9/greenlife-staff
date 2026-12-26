from django.conf import settings
from django.db import models


class CreativeIdea(models.Model):
    class Category(models.TextChoices):
        SALES = "sales", "جذب مشتری و افزایش فروش"
        ORDER = "order", "بهبود روش‌های کاری"
        CUSTOMER = "customer", "رضایت مراجعه‌کننده"
        MORALE = "morale", "روابط بهتر و روحیه شادتر"
        WELLBEING = "wellbeing", "رفاه و محیط کار"
        OTHER = "other", "سایر ایده‌ها"

    class Status(models.TextChoices):
        NEW = "new", "ثبت شده"
        REVIEW = "review", "در حال بررسی"
        SELECTED = "selected", "انتخاب شده"
        IMPLEMENTED = "implemented", "اجرا شده"
        CLOSED = "closed", "بررسی تکمیل شد"

    author = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="creative_ideas")
    branch = models.ForeignKey("core.Branch", null=True, blank=True, on_delete=models.SET_NULL)
    country = models.ForeignKey("core.Country", null=True, blank=True, on_delete=models.SET_NULL)
    category = models.CharField(max_length=16, choices=Category.choices)
    title = models.CharField(max_length=120)
    description = models.TextField(max_length=3000)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.NEW)
    meeting_action = models.OneToOneField("core.MeetingActionItem", null=True, blank=True, on_delete=models.SET_NULL, related_name="creative_idea")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["country", "status", "-created_at"], name="idea_country_status_idx")]



class CreativeIdeaDailyMeeting(models.Model):
    """One explicitly opened follow-up record per local calendar day."""
    date = models.DateField(unique=True)
    meeting = models.OneToOneField("core.MeetingMinute", null=True, blank=True, on_delete=models.SET_NULL, related_name="creative_idea_batch")
