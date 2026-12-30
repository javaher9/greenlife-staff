"""Short-lived owner-authorized profile-only permits, minted on the trusted host.
No source rows, file uploads, secrets, or persistent enabling configuration are
needed to mint. The exact manifest digest binds all reviewed rows. No public
mint endpoint. Permit is a bearer capability bound to a real Staff actor.
"""
from hashlib import sha256
import re,secrets
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.views.decorators.debug import sensitive_variables
from .farsicom_approved_batch import apply_enabled as receipt_apply_enabled

PERMIT_SALT='core.farsicom.profiles_only.permit.v1'
PERMIT_TTL=900
PERMIT_ACTION='farsicom_profiles_permit_consumed'
HEX=re.compile(r'[a-f0-9]{64}\Z')
REF=re.compile(r'[A-Za-z0-9._:-]{1,100}\Z')
FIELDS={'manifest_sha256','profile_sha256','finance_sha256','approval_ref'}


def permit_actor(actor):
    return bool(actor and actor.is_authenticated and actor.is_active and actor.is_staff and
        actor.has_perms(['core.add_patientprofile','core.change_patientprofile','core.add_financialtransaction']))


def _shape(facts):
    if not isinstance(facts,dict) or set(facts)!=FIELDS or any(not isinstance(facts[k],str) for k in FIELDS):
        raise ValueError('مرجع مجوز نامعتبر است.')
    if any(not HEX.fullmatch(facts[k]) for k in FIELDS-{'approval_ref'}) or not REF.fullmatch(facts['approval_ref']):
        raise ValueError('مرجع یا اثر انگشت مجوز نامعتبر است.')


def mint_permit(actor,facts):
    # Trusted local host operator must independently verify owner approval for
    # those exact digests and actor. Never callable from an HTTP mint route.
    if not permit_actor(actor) or receipt_apply_enabled():raise PermissionDenied
    _shape(facts)
    return signing.dumps({'schema':1,'scope':'profiles_only','actor':actor.pk,'nonce':secrets.token_hex(32),**facts},salt=PERMIT_SALT,compress=True)


@sensitive_variables()
def decode_permit(token,actor):
    if not permit_actor(actor) or receipt_apply_enabled():raise PermissionDenied
    if not isinstance(token,str) or not 1<=len(token)<=4096:raise PermissionDenied
    try:payload=signing.loads(token,salt=PERMIT_SALT,max_age=PERMIT_TTL)
    except signing.BadSignature:raise PermissionDenied from None
    if (not isinstance(payload,dict) or set(payload)!=FIELDS|{'schema','scope','actor','nonce'} or
        type(payload['schema']) is not int or payload['schema']!=1 or payload['scope']!='profiles_only' or
        payload['actor']!=actor.pk or not isinstance(payload['nonce'],str) or not HEX.fullmatch(payload['nonce'])):
        raise PermissionDenied
    try:_shape({k:payload[k] for k in FIELDS})
    except ValueError:raise PermissionDenied from None
    return payload


def verify_permit_files(payload,files):
    # Match raw bytes before parsing the supplied source files or manifest.
    from .crm_batch_preview import MAX_FILE
    from .farsicom_approved_batch import MANIFEST_LIMIT
    if (len(files)!=3 or any(not isinstance(raw,bytes) or not 1<=len(raw)<=limit or sha256(raw).hexdigest()!=payload[k]
          for raw,k,limit in zip(files,('profile_sha256','finance_sha256','manifest_sha256'),(MAX_FILE,MAX_FILE,MANIFEST_LIMIT)))):
        raise PermissionDenied
    from .crm_profiles_only import validate_manifest
    m,_=validate_manifest(*files)
    if m['approval_ref']!=payload['approval_ref']:raise PermissionDenied
    return payload


def permit_consumed(payload):
    from .models import AuditLog
    return AuditLog.objects.filter(action=PERMIT_ACTION,object_type='CRMProfilesPermit',object_id=payload['nonce']).exists()
