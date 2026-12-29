"""Read-only local manifest draft. Never invent official receipt IDs or approvals."""
from pathlib import Path
from hashlib import sha256
from datetime import date
import json
from django.core.management.base import BaseCommand,CommandError
from core.crm_batch_preview import read_rows,COLUMNS,FINANCE,REQUIRED,MAX_FILE,present
from core.farsicom_approved_batch import receipt_row_digest

class Command(BaseCommand):
    help='Prepare an EMPTY, non-approved manifest from exact source workbooks; no database write.'
    def add_arguments(self,p):
        p.add_argument('--profiles',required=True)
        p.add_argument('--finance',required=True)
        p.add_argument('--output',required=True)
    def handle(self,*args,**opts):
        profile=Path(opts['profiles']);finance=Path(opts['finance']);out=Path(opts['output'])
        if out.exists():raise CommandError('Refusing to overwrite any existing manifest.')
        if profile.stat().st_size>MAX_FILE or finance.stat().st_size>MAX_FILE:raise CommandError('Workbooks exceed preview limit.')
        p=profile.read_bytes();f=finance.read_bytes()
        read_rows(p,COLUMNS,required_columns=COLUMNS[:-1])
        rows=read_rows(f,FINANCE,required_columns=('CustomerId','کلینیک',*REQUIRED))
        days=[]
        for _,v,errors in rows:
            if all(present(v[k]) for k in REQUIRED):
                try:days.append(date.fromisoformat(v['تاریخ فیش پرداختی']))
                except ValueError:pass
        draft={'schema':1,'profile_sha256':sha256(p).hexdigest(),'finance_sha256':sha256(f).hexdigest(),
            'amount_unit':'TOMAN','source_ids_authorized':False,'selected_customer_ids':[],'profile_home_branches':{},
            'receipt_date_start':min(days).isoformat() if days else '', 'receipt_date_end':max(days).isoformat() if days else '',
            'receipts':[{'row':n,'row_sha256':receipt_row_digest(v),'external_id':'','evidence_ref':'',
                         'source_id_verified':False,'identity_reviewed':False,'method_reviewed':False,
                         'duplicate_resolution':'UNREVIEWED'} for n,v,_ in rows]}
        with out.open('x',encoding='utf-8') as fp:json.dump(draft,fp,ensure_ascii=False,indent=2)
        out.chmod(0o600)
        self.stdout.write(f'Draft rows: {len(rows)}; no IDs, selected customers, or approvals filled. No import performed.')
