from django.conf import settings
from .call_center_identity import FlowerUserProxy
from .phone_center_views import can_access_phone_center
from .phone_lock.gate import eligible as phone_inventory_eligible
from .follow_up_views import can_access_management_follow_ups


def recruitment_access(request):
    from recruitment.permissions import can_manage
    return {'recruitment_access': can_manage(getattr(request, 'user', None))}

def executive_access(request):
    user=getattr(request,'user',None)
    allowed=bool(user and getattr(user,'is_authenticated',False) and (user.username or '').lower() in settings.EXECUTIVE_USERNAMES)
    from .creative_ideas_views import can_submit, can_manage
    from .family_benefits import can_view_payroll
    from .payroll_mission_views import mission_workspace_allowed
    data={'mission_workspace_access':mission_workspace_allowed(request),'payroll_view_access':can_view_payroll(user),'executive_access':allowed,'phone_center_access':can_access_phone_center(user),
          'creative_idea_access':can_submit(user),'creative_idea_manage_access':can_manage(user)}
    if data['phone_center_access']:
        data['phone_inventory_access']=phone_inventory_eligible(user)
        data['phone_follow_up_access']=can_access_management_follow_ups(user)
    if allowed and request.path.startswith('/executive/'):
        try:
            from .executive_dashboard_context import build_executive_summary
            data['exec_summary']=build_executive_summary(user)
        except Exception:
            data['exec_summary']={}
    return data

def call_center_flower_user(request):
    user=getattr(request,'user',None)
    if not user or not getattr(user,'is_authenticated',False): return {}
    if not request.path.startswith('/call-center/'): return {}
    profile=getattr(user,'profile',None)
    if not profile or profile.role!='call_center': return {}
    return {'user':FlowerUserProxy(user)}


def country_workspace(request):
    """Expose the resolved country scope to shared Staff templates."""
    return {
        'country_scope': getattr(request, 'country_scope', None),
        'country_scope_code': getattr(request, 'country_scope_code', ''),
        'country_scope_can_switch': getattr(request, 'country_scope_can_switch', False),
        'country_scope_countries': getattr(request, 'country_scope_countries', ()),
    }


def staff_language(request):
    """Expose the active UI language independently from the country workspace."""
    return {
        'ui_language': getattr(request, 'ui_language', 'fa'),
        'ui_direction': getattr(request, 'ui_direction', 'rtl'),
        'ui_languages': getattr(request, 'ui_languages', (('fa','FA','فارسی'),('tr','TR','Türkçe'),('en','EN','English'))),
    }
