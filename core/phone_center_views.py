from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from .follow_up_views import can_access_management_follow_ups, management_follow_up_agenda
from .models import PhoneVoiceSample
from .phone_lock.gate import eligible


PHONE_ASSISTANTS = (
    {
        'id': 'rose', 'name': 'رز',
        'role': 'تماس اول خروجی، معرفی مجموعه و نوبت‌دهی',
        'greeting': 'سلام، وقتتون بخیر. من رز هستم، دستیار صوتی گرین‌لایف. اگه اجازه بدید خیلی کوتاه مجموعه‌مون رو معرفی کنم.',
    },
    {
        'id': 'yasaman', 'name': 'نیلوفر', 'sample_id': 'niloufar',
        'role': 'پیگیری درخواست‌های باز و هماهنگی نوبت',
        'greeting': 'سلام، من نیلوفرم، دستیار صوتی گرین‌لایف. برای پیگیری درخواستتون تماس گرفتم.',
    },
    {
        'id': 'camellia', 'name': 'کاملیا',
        'role': 'هپی‌کال و پیگیری پس از مراجعه',
        'greeting': 'سلام، من کاملیا هستم، دستیار صوتی گرین‌لایف. برای پیگیری تجربه مراجعه‌تون تماس گرفتم.',
    },
    {
        'id': 'davoodi', 'name': 'داوودی',
        'role': 'تماس اول خروجی، معرفی مجموعه و نوبت‌دهی',
        'greeting': 'سلام، وقتتون بخیر. من داوودی هستم، دستیار صوتی گرین‌لایف. اگه اجازه بدید خیلی کوتاه مجموعه‌مون رو معرفی کنم.',
    },
)


def can_access_phone_center(user):
    if not getattr(user, 'is_authenticated', False) or not user.is_active:
        return False
    if user.is_superuser or user.username.lower() in settings.EXECUTIVE_USERNAMES:
        return True
    profile = getattr(user, 'profile', None)
    return bool(profile and profile.is_active and profile.role in ('admin', 'internal_manager'))


@login_required
@require_safe
@never_cache
def phone_center(request):
    if not can_access_phone_center(request.user):
        raise PermissionDenied
    installed = set(PhoneVoiceSample.objects.values_list('assistant', flat=True))
    assistants = []
    for item in PHONE_ASSISTANTS:
        # The legacy recording may introduce the old name. Do not present it
        # as the renamed assistant's current audition; retain the archive.
        sample_id = item.get('sample_id', item['id'])
        assistants.append({**item, 'sample_url': reverse('phone_voice_sample', args=[sample_id])}
                          if sample_id in installed else item)
    return render(request, 'core/phone_center.html', {
        'phone_assistants': assistants,
        'show_phone_inventory': (
            eligible(request.user)
        ),
        'phone_follow_ups': (
            reverse('phone_center_follow_ups') if can_access_management_follow_ups(request.user) else ''
        ),
    })


@login_required
@never_cache
def phone_center_follow_ups(request):
    if not can_access_phone_center(request.user):
        raise PermissionDenied
    return management_follow_up_agenda(request)
