SENSITIVE_KEYS={'password','password_confirm','new_password','csrfmiddlewaretoken','token','api_key','secret','authorization'}

def _safe_payload(request):
    if request.path.startswith('/admin/core/patientprofile/'):
        return {}  # Patient contacts and signed import previews stay out of the general request log.
    if request.path.startswith('/intake/preview/') or getattr(getattr(request, 'resolver_match', None), 'url_name', None) in {'intake_public_form', 'intake_questions'}:
        return {}  # Keep intake answers and phone verification out of general audit records.
    if request.path.startswith(('/schools/', '/customer/family/', '/customer/schools/')):
        return {}  # School audit stores events; child medical data stays in its protected record.
    if (getattr(getattr(request, 'resolver_match', None), 'url_name', None) == 'management_call_center_display'
            and request.POST.get('action') in {'wall_message_save', 'wall_message_clear'}):
        return {'action': request.POST.get('action')}  # Log the event, not historical message text.
    data={}
    try:
        for key in request.POST.keys():
            if key.lower() in SENSITIVE_KEYS:
                data[key]='***'
            else:
                vals=request.POST.getlist(key)
                value=vals if len(vals)>1 else (vals[0] if vals else '')
                data[key]=str(value)[:300]
    except Exception:
        pass
    return data

def _ip(request):
    forwarded=request.META.get('HTTP_X_FORWARDED_FOR','')
    return (forwarded.split(',')[0].strip() if forwarded else request.META.get('REMOTE_ADDR')) or None

class AuditLogMiddleware:
    """Append-only audit trail for authenticated write requests."""
    def __init__(self,get_response): self.get_response=get_response
    def __call__(self,request):
        response=self.get_response(request)
        if request.method in {'POST','PUT','PATCH','DELETE'} and getattr(request,'user',None) and request.user.is_authenticated:
            try:
                from .models import AuditLog
                path = '/intake/form/' if request.path.startswith('/intake/form/') else request.path
                AuditLog.objects.create(
                    actor=request.user,
                    action='write',
                    path=path[:255],
                    method=request.method,
                    summary=f'{request.method} {path}'[:250],
                    metadata={'status_code':response.status_code,'payload':_safe_payload(request)},
                    ip_address=_ip(request),
                )
            except Exception:
                # Audit logging must never break the business action.
                pass
        return response
