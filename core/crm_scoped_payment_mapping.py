"""Owner-verified, exact source-pair historical receipt mapping, never a global alias.

Private runtime opt-in pairs are SHA256(profile XLSX):SHA256(finance XLSX),
comma-separated. Empty or malformed configuration fails closed. Source files
remain unmodified; no automatic approval or accounting dispatch is introduced.
"""
from hashlib import sha256
import os,re
from django.conf import settings
from .finance_payment_methods import canonical_payment_method

PAIR_RE=re.compile(r'[a-f0-9]{64}:[a-f0-9]{64}\Z')
EVIDENCE_RE=re.compile(r'[A-Za-z0-9._:-]{1,100}\Z')
RULE='owner-reviewed-crm-kartkhan-pos-s-v1'
SOURCE_TOKEN='کارتخوان'
TARGET='Pos S'
# Only this exact Persian word and normal Persian/Arabic keyboard spacing.
# Generic Latin POS, پوز, suffixes, punctuation and other methods never match.
_TRANSLATION=str.maketrans('يك','یک',' \t\r\n\u00a0\u200c\u200d')


def approved_pair(profile_raw,finance_raw):
    p=sha256(profile_raw).hexdigest();f=sha256(finance_raw).hexdigest()
    configured=getattr(settings,'CRM_HISTORICAL_POS_S_SHA_PAIRS',os.getenv('CRM_HISTORICAL_POS_S_SHA_PAIRS',''))
    if not isinstance(configured,str):return None
    pairs=[s.strip() for s in configured.split(',') if s.strip()]
    if not pairs or any(not PAIR_RE.fullmatch(s) for s in pairs):return None
    if f'{p}:{f}' not in pairs:return None
    return {'rule':RULE,'profile_sha256':p,'finance_sha256':f,'source_token':SOURCE_TOKEN,'target_code':TARGET}


def resolve_historical_method(raw,rule=None):
    if rule and isinstance(raw,str) and raw.translate(_TRANSLATION)==SOURCE_TOKEN:
        return TARGET,True
    return canonical_payment_method(raw),False


def manifest_rule(manifest,profile_raw,finance_raw):
    """Strictly require the exact runtime-approved rule if present in preview."""
    expected=approved_pair(profile_raw,finance_raw)
    provided=manifest.get('historical_payment_mapping')
    if expected is None:
        if 'historical_payment_mapping' in manifest:raise ValueError('نگاشت تاریخی روش پرداخت برای همین دو فایل مجاز نیست.')
        return None
    if not isinstance(provided,dict) or set(provided)!=set(expected)|{'owner_approved','evidence_ref'}:
        raise ValueError('نگاشت تاریخی تأییدشده همین دو فایل در مانیفست لازم است.')
    if any(provided.get(k)!=v for k,v in expected.items()) or provided.get('owner_approved') is not True or not isinstance(provided.get('evidence_ref'),str) or not EVIDENCE_RE.fullmatch(provided['evidence_ref']):
        raise ValueError('نگاشت تاریخی، اثر انگشت فایل یا مرجع تأیید مالک با طرح بررسی‌شده یکسان نیست.')
    return {**expected,'owner_approved':True,'evidence_ref':provided['evidence_ref']}
