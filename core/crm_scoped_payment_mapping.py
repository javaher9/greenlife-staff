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
COMBINED_RULE='owner-reviewed-crm-pos-s-cc-g-v2'
CC_SOURCE_TOKEN='کارت به کارت'
CC_TARGET='CC G'
# Only this exact Persian word and normal Persian/Arabic keyboard spacing.
# Generic Latin POS, پوز, suffixes, punctuation and other methods never match.
_TRANSLATION=str.maketrans('يك','یک',' \t\r\n\u00a0\u200c\u200d')


def _configured_pairs(name):
    configured=getattr(settings,name,os.getenv(name,''))
    if not isinstance(configured,str):return None
    pairs=[s.strip() for s in configured.split(',') if s.strip()]
    return set(pairs) if all(PAIR_RE.fullmatch(s) for s in pairs) else None


def approved_pair(profile_raw,finance_raw):
    p=sha256(profile_raw).hexdigest();f=sha256(finance_raw).hexdigest()
    pair=f'{p}:{f}'
    pos=_configured_pairs('CRM_HISTORICAL_POS_S_SHA_PAIRS')
    cc=_configured_pairs('CRM_HISTORICAL_CC_G_SHA_PAIRS')
    # CC-G is separately enabled, only for a pair already approved for POS-S.
    # Malformed configuration is not permission. Prior POS-only manifests keep v1.
    if pos is None or cc is None or pair not in pos:return None
    if pair in cc:
        return {'rule':COMBINED_RULE,'profile_sha256':p,'finance_sha256':f,'mappings':[
            {'source_token':SOURCE_TOKEN,'target_code':TARGET},
            {'source_token':CC_SOURCE_TOKEN,'target_code':CC_TARGET}]}
    return {'rule':RULE,'profile_sha256':p,'finance_sha256':f,'source_token':SOURCE_TOKEN,'target_code':TARGET}


def resolve_historical_method(raw,rule=None):
    if isinstance(rule,dict) and isinstance(raw,str):
        token=raw.translate(_TRANSLATION)
        if rule.get('rule') in (RULE,COMBINED_RULE) and token==SOURCE_TOKEN:
            return TARGET,True
        if rule.get('rule')==COMBINED_RULE and token==CC_SOURCE_TOKEN.translate(_TRANSLATION):
            return CC_TARGET,True
    return canonical_payment_method(raw),False


def has_cc_g_mapping(rule):
    return bool(rule and rule.get('rule')==COMBINED_RULE)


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
