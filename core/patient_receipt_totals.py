"""Patient payment history is not the current-period revenue ledger.

Keep unmatched CRM history separate from confirmed/payable payment totals;
it remains outside current revenue by crm_income_archive. Never infer a duplicate
from equal amounts, names or dates alone. Reconcile only an unambiguous exact
tracking number, same linked patient (caller groups before invoking), branch,
amount, Tehran date and review status across sources.
"""
from collections import defaultdict
from decimal import Decimal
from zoneinfo import ZoneInfo
from .crm_income_archive import CRM_INCOME_CUTOVER, enabled

FIELDS=('id','source','amount','entry_type','review_status','occurred_at','branch_id','tracking_number')
TEHRAN=ZoneInfo('Asia/Tehran')


def patient_receipt_totals(entries):
    rows=list(entries)
    archive=[];active=[]
    for row in rows:
        if enabled() and row['source']=='crm' and row['entry_type']=='inc' and row['occurred_at']>=CRM_INCOME_CUTOVER:
            archive.append(row)
        else:
            active.append(row)

    def match_key(row):
        # Deliberately do not infer a duplicate from phone/name or amount/date.
        tracking=(row['tracking_number'] or '').strip()
        if not tracking or not row['branch_id'] or row['amount']<=0:
            return None
        return (tracking,row['branch_id'],row['amount'],row['occurred_at'].astimezone(TEHRAN).date(),row['review_status'])

    known=defaultdict(list); historic=defaultdict(list)
    for row in active:
        key=match_key(row)
        if key and row['source']!='crm':known[key].append(row)
    for row in archive:
        key=match_key(row)
        if key:historic[key].append(row)
    duplicate_ids={items[0]['id'] for key,items in historic.items()
                   if len(items)==1 and len(known.get(key,()))==1}
    included=[r for r in rows if r['id'] not in duplicate_ids]
    def total(items,status):
        return sum((r['amount'] for r in items if r['review_status']==status),Decimal(0))
    return {'approved':total(active,'approved'),'pending':total(active,'pending'),
            'historical_gross_approved':total(included,'approved'),'historical_gross_pending':total(included,'pending'),
            'included_ids':{r['id'] for r in included},'confirmed_ids':{r['id'] for r in active},'duplicate_ids':duplicate_ids,
            'crm_archive_approved':total(archive,'approved'),
            'crm_archive_unmatched':total([r for r in archive if r['id'] not in duplicate_ids],'approved'),
            'crm_archive_unmatched_pending':total([r for r in archive if r['id'] not in duplicate_ids],'pending')}
