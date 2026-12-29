"""Private deployment configuration for clinical payroll candidates.

No operational policy or amounts are seeded in source control. The authorized
deployment operator provides effective-dated JSON through private settings.
Malformed, missing or overlapping configurations cannot create a candidate.
"""
from datetime import date
import json
from django.conf import settings

def policy_for(day):
    raw=getattr(settings,'PAYROLL_CLINICAL_RATE_POLICY_JSON','')
    try:
        records=json.loads(raw)
        if not isinstance(records,list) or not records:return None
        values={}
        for record in records:
            effective=date.fromisoformat(record['effective_from'])
            if effective in values:return None
            if type(record.get('approved')) is not bool:return None
            values[effective]=record
        eligible=[effective for effective in values if effective<=day]
        if not eligible:return None
        row=values[max(eligible)]
        return row if row['approved'] else None
    except (ValueError,TypeError,KeyError,AttributeError):return None

def _amount(value,signed=False):
    if type(value) is not int or abs(value)>10**12 or (not signed and value<0):return None
    return value

def survey_toman(day,score):
    policy=policy_for(day)
    if not policy or score not in (1,2,3,4,5):return None
    mapping=policy.get('survey_toman',{})
    if not isinstance(mapping,dict) or set(mapping)!={'1','2','3','4','5'}:return None
    values=[_amount(mapping[k],True) for k in ('1','2','3','4','5')]
    if any(v is None for v in values):return None
    return values[score-1]

def _norm(name):
    return ''.join(c for c in str(name).casefold().replace('ي','ی').replace('ك','ک') if c.isalnum())

def injection_toman(day,protocol):
    policy=policy_for(day)
    if not policy:return None
    names=policy.get('injection_eligible_protocols')
    if not isinstance(names,list) or not names or any(not isinstance(n,str) or not _norm(n) for n in names):return None
    if _norm(protocol) not in {_norm(n) for n in names}:return None
    amount=_amount(policy.get('injection_toman'))
    return amount if amount and amount>0 else None
