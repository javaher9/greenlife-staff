from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .telegram_setup import public_setup_url
from .views import _is_executive_user
from .all_leads_views import management_required
from .call_center_identity import call_center_display_name
from .animated_channel_details import HANDLES, PROVIDER_RECEIPTS, SITES, detail
from .lead_management_views import _lead_hub_queryset
from .models import Attendance, EmployeeProfile, InstagramIntegrationSettings, ReferralLead, WebsiteLeadIntegrationSettings


@never_cache
@require_GET
@management_required
def room(request):
    now = timezone.localtime()
    leads = _lead_hub_queryset(request, ReferralLead.objects.all())
    if 'source' in request.GET:
        name = request.GET['source']
        if name not in {*SITES, *HANDLES, 'ورودی مشترک وب', 'یوتیوب', 'تلگرام', 'بله', 'واتساپ', 'پیامک', 'لینکدین', 'شبکه فروش', 'GreenLife ME', 'مدارس', 'کمپ'}:
            return JsonResponse({'error': 'unknown source'}, status=404)
        data = detail(name, leads, now)
        if name == 'تلگرام' and (request.user.is_superuser or _is_executive_user(request.user)):
            data['setup_url'] = public_setup_url()
        return JsonResponse(data)
    leads = leads.filter(status='new')
    counts = dict(leads.order_by().values('assigned_to_id').annotate(n=Count('pk')).values_list('assigned_to_id', 'n'))
    staff = EmployeeProfile.objects.filter(role='call_center', is_active=True, user__is_active=True)
    if request.user.profile.role == 'manager':
        staff = staff.filter(branch_id=request.user.profile.branch_id) if request.user.profile.branch_id else staff.none()
    present = set(Attendance.objects.filter(date=now.date(), user_id__in=staff.values('user_id'), check_in__lte=now, check_out__isnull=True, break_started_at__isnull=True).values_list('user_id', flat=True))
    flowers = [dict(name=call_center_display_name(f), online=f.user_id in present, assigned=counts.get(f.pk, 0),
                    held=None, url=reverse('management_all_leads') + '?state=open&flower=' + str(f.pk))
               for f in staff.select_related('user').order_by('pk')]
    website = WebsiteLeadIntegrationSettings.objects.filter(pk=1, is_enabled=True).exclude(api_key_cipher='').exists()
    ig = InstagramIntegrationSettings.objects.filter(pk=1, is_enabled=True, connected_at__isnull=False).filter(
        Q(token_expires_at__isnull=True) | Q(token_expires_at__gt=now)).exclude(access_token_cipher='').exclude(instagram_user_id='').values_list('username', flat=True).first()
    groups = []
    def group(label, names, enabled=()):
        groups.append({'label':label,'items':[{'name':n,'on':n in enabled} for n in names]})
    sites = list(SITES)
    group('وب‌سایت‌ها', ['ورودی مشترک وب'] + sites, ['ورودی مشترک وب'] if website else [])
    handles = list(HANDLES)
    enabled = ['@'+ig.lstrip('@').lower()] if ig else []
    group('اینستاگرام', handles, [n for n in handles if n.lower() in enabled])
    group('شبکه‌ها و پیام‌رسان‌ها',['یوتیوب','تلگرام','بله','واتساپ','پیامک','لینکدین'], PROVIDER_RECEIPTS)
    group('ورودی‌های دیگر',['شبکه فروش','GreenLife ME','مدارس','کمپ'])
    data = dict(groups=groups,newCount=sum(counts.values()),unassigned=counts.get(None,0),flowers=flowers,
                live=True,stamp=now.strftime('%H:%M:%S'))
    if request.GET.get('format') == 'json':
        return JsonResponse(data)
    return render(request,'core/animated_agents.html',{'room_data':data})
