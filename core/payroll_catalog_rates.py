"""Private runtime catalog-backed payroll rate versions; no fixed product names or rates."""
from copy import deepcopy
from django.db.models import Q
from .models import TreatmentCatalogItem
LEGACY_SLOTS=tuple('material_'+str(i) for i in range(1,9))
def lipolytic_catalog_rows(branch_id=...):
    qs=TreatmentCatalogItem.objects.filter(category='lipolytic').select_related('branch')
    if branch_id is not ...:
        q=Q(branch__isnull=True)
        if branch_id is not None:q|=Q(branch_id=branch_id)
        qs=qs.filter(q)
    return list(qs.order_by('sort_order','name','pk'))
def catalog_label(item):
    return f"{item.name} · {str(item.branch) if item.branch_id else 'مشترک'}"
def existing_rates(values):
    raw=values.get('catalog_rates',{})
    return deepcopy(raw) if isinstance(raw,dict) else {}
def legacy_match(item,items,values):
    name=item.name.strip()
    if not name or sum(x.name.strip()==name for x in items)!=1:return None
    slots=[s for s in LEGACY_SLOTS if isinstance(values.get(s+'_name'),str) and values[s+'_name'].strip()==name]
    return slots[0] if len(slots)==1 else None
def material_record(values,code):
    if not isinstance(code,str) or not code.startswith('catalog:'):return None
    key=code.split(':',1)[1]
    if not key.isascii() or not key.isdigit() or key.startswith('0'):return None
    raw=values.get('catalog_rates',{});record=raw.get(key) if isinstance(raw,dict) else None
    if not isinstance(record,dict) or not isinstance(record.get('name'),str) or not record['name'].strip():return None
    return key,record
