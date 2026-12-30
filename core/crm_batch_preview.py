"""Read-only two-workbook reconciliation. No import or apply capability."""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
from zipfile import ZipFile, BadZipFile
from xml.etree import ElementTree as ET
import re

from django.core.exceptions import ValidationError
from django.utils import timezone
from .farsicom_import import COLUMNS, SourceRow, Evidence, name_key, archive_key, normalized
from .lead_contacts import valid_phone
from .models import normalize_lead_phone, Branch, EmployeeProfile, FinancialTransaction, PatientProfile, ReferralLead
from .call_center_identity import active_finance_flower_users, finance_flower_display_name
from .forms import ConsultantFinanceEntryForm
from .finance_payment_methods import canonical_payment_method
from .staff_dates import format_staff_date, normalize_calendar_country
from .crm_scoped_payment_mapping import approved_pair, resolve_historical_method, has_cc_g_mapping, COMBINED_RULE
import csv
from io import StringIO
from .treatment_excel_weekly_import import NS, _col_index, _text

FINANCE = ('CustomerId','کلینیک','تاریخ پرداخت','مبلغ فیش پرداختی','نحوه پرداخت فیش','تاریخ فیش پرداختی','پرداخت خدمات مرتبط','مشتری','پزشک','گل','ورودی سرنخ')
REQUIRED = ('تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش')
MAX_FILE=2_000_000
MAX_ROWS=500

def present(v):
    return bool(v and v.strip() and v.strip().upper()!='NULL')

def read_rows(raw, columns, *, required_columns=None):
    if not raw or len(raw)>MAX_FILE:
        raise ValueError('فایل باید XLSX و حداکثر ۲ مگابایت باشد.')
    try:
        with ZipFile(BytesIO(raw)) as z:
            members=z.infolist()
            if len(members)>150 or sum(x.file_size for x in members)>12_000_000:
                raise ValueError('حجم بازشده فایل بیش از حد مجاز است.')
            strings=[]
            if 'xl/sharedStrings.xml' in z.namelist():
                strings=[''.join(x.text or '' for x in s.findall('.//s:t',NS)) for s in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('s:si',NS)]
            root=ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            sheets=[m.filename for m in members if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',m.filename) and m.filename!='xl/worksheets/sheet1.xml']
            if any(ET.fromstring(z.read(s)).find('s:sheetData/s:row/s:c',NS) is not None for s in sheets):
                raise ValueError('شیت دیگری دارای داده است؛ فقط شیت نخست مجاز است.')
            rows=root.findall('s:sheetData/s:row',NS)
            if not rows or len(rows)>MAX_ROWS+1:
                raise ValueError('فایل خالی یا بیش از ۵۰۰ ردیف است.')
            headers=defaultdict(list)
            for cell in rows[0].findall('s:c',NS):
                headers[_text(cell,strings).strip()].append(_col_index(cell.get('r','')))
            if any(len(headers[x])!=1 for x in (required_columns or columns)) or any(len(headers[x])>1 for x in columns):
                raise ValueError('ستون‌های مجاز فایل ناقص یا تکراری‌اند.')
            indexes={headers[x][0]:x for x in columns if headers[x]}
            xfs=[]; custom={}; epoch=date(1899,12,30)
            if 'xl/styles.xml' in z.namelist():
                st=ET.fromstring(z.read('xl/styles.xml'))
                xfs=[int(x.get('numFmtId','0')) for x in st.findall('s:cellXfs/s:xf',NS)]
                custom={int(x.get('numFmtId')):x.get('formatCode','') for x in st.findall('s:numFmts/s:numFmt',NS)}
            if 'xl/workbook.xml' in z.namelist():
                prop=ET.fromstring(z.read('xl/workbook.xml')).find('s:workbookPr',NS)
                if prop is not None and prop.get('date1904') in ('1','true'):epoch=date(1904,1,1)
            result=[]
            for n,row in enumerate(rows[1:],2):
                values={x:'' for x in columns}; issues=[]; row_num=int(row.get('r',n))
                for cell in row.findall('s:c',NS):
                    col=indexes.get(_col_index(cell.get('r','')))
                    if col is None: continue  # Ignore unapproved columns, including formulas.
                    v=_text(cell,strings)
                    if cell.find('s:f',NS) is not None or cell.get('t')=='e':
                        issues.append(f'{col}: فرمول یا خطای اکسل'); continue
                    if col in ('CustomerId','کد مشتری') and cell.get('t','n')=='n':
                        style=int(cell.get('s','0')); fmt=xfs[style] if style<len(xfs) else 0
                        if fmt not in (0,1) or not re.fullmatch(r'[0-9]{1,15}',v):
                            issues.append('قالب عددی شناسه نیازمند بررسی')
                    if col in ('تاریخ پرداخت','تاریخ فیش پرداختی') and v and cell.get('t','n')=='n':
                        style=int(cell.get('s','0')); fmt=xfs[style] if style<len(xfs) else 0
                        is_date=(14<=fmt<=17) or (fmt in custom and bool(re.search(r'[dy]',custom[fmt],re.I)))
                        try:
                            serial=Decimal(v)
                            if not is_date or serial!=serial.to_integral_value() or not 1<=serial<=100000:raise ValueError
                            v=(epoch+timedelta(days=int(serial))).isoformat()
                        except (ValueError,InvalidOperation,OverflowError):issues.append(f'{col}: تاریخ عددی نامعتبر')
                    values[col]=v
                if any(present(v) for v in values.values()) or issues:result.append((row_num,values,issues))
            return result
    except (BadZipFile,ET.ParseError,KeyError,ValueError,IndexError,OverflowError) as e:
        if isinstance(e,ValueError) and not isinstance(e,(IndexError,)):raise
        raise ValueError('فایل XLSX قابل خواندن نیست.') from e

def profile_decision(row, evidence):
    """Preview only: use the source profile as authority, not prior purchase proof."""
    patients=evidence.patients[row.number]
    leads=evidence.leads[row.number]
    notes=[]
    if len(patients)>1:
        return 'نیازمند بررسی', ['کد، شماره پرونده یا موبایل به چند پرونده می‌رسد']
    if any((p.crm_id and normalized(p.crm_id)!=row.code)
           or (p.case_number and archive_key(p.case_number)!=archive_key(row.case))
           or (p.phone and normalize_lead_phone(p.phone)!=row.phone) for p in patients):
        return 'نیازمند بررسی', ['تعارض واقعی کد، بایگانی یا موبایل پرونده']
    if any(l.school_enrollment_id or (l.crm_id and normalized(l.crm_id)!=row.code)
           or (l.phone and normalize_lead_phone(l.phone)!=row.phone)
           for l in leads):
        return 'نیازمند بررسی', ['تعارض واقعی شناسه یا شماره لید']
    if len(leads)>1:
        return 'نیازمند بررسی', ['چند لید برای یک هویت؛ ادغام خودکار ممنوع']
    if patients and patients[0].full_name and name_key(patients[0].full_name)!=name_key(row.name):
        return 'نیازمند بررسی', ['نام پرونده موجود متفاوت است؛ بازنویسی ممنوع']
    if leads and leads[0].full_name and name_key(leads[0].full_name)!=name_key(row.name):
        if normalized(leads[0].crm_id)!=row.code:
            return 'نیازمند بررسی', ['نام لید متفاوت و کد CRM آن تأیید نشده است']
        notes.append('نام لید متفاوت است؛ کد و موبایل تطبیق دارند؛ نام موجود تغییر نکند')
    if row.number in evidence.other_name_matches and not patients and not leads:
        notes.append('نام مشابه با شناسه دیگر؛ بر اساس نام ادغام نمی‌شود')
    if any(name_key(m[1]) and name_key(m[1])!=name_key(row.name) for m in evidence.money[row.number]):
        notes.append('نام مرجع مالی متفاوت؛ فقط کد برای اتصال و کنترل ثانویه نام')
    if patients:
        p=patients[0]
        if p.landline and row.landline and normalize_lead_phone(p.landline)!=normalize_lead_phone(row.landline):
            notes.append('تلفن ثابت موجود حفظ شود')
        if not all((p.crm_id,p.case_number,p.full_name,p.phone,p.farsicom_status)):
            return 'قابل تکمیل', notes or ['هویت موجود بر اساس شناسه و موبایل؛ فقط تکمیل خالی‌ها']
        return 'قبلاً ثبت شده', notes or ['پرونده موجود؛ ایجاد مجدد ممنوع']
    # The workbook explicitly represents successful customers, not leads.
    # No prior Staff history is required to propose a genuinely new profile.
    return 'قابل ایجاد', notes or ['پرونده مشتری موفق منبع؛ سابقه قبلی شرط نیست']


_VISIBLE_FINANCE_DATES={'تاریخ پرداخت','تاریخ فیش پرداختی'}


def _display_finance_cell(column,value,country):
    """Display only; never feed this value into identity, receipt or source digests."""
    if column not in _VISIBLE_FINANCE_DATES:return value
    if not present(value):return '—'
    code=normalize_calendar_country(country)
    if not code:return f'تقویم نامشخص؛ متن منبع: {value}'
    try:
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):raise ValueError
        parsed=date.fromisoformat(value)
        if parsed.year<1900:raise ValueError
    except (ValueError,TypeError):return f'تاریخ نامعتبر/نامشخص؛ متن منبع: {value}'
    return format_staff_date(parsed,code)


def build_preview(profile_raw,finance_raw,*,simulate_historical=False):
    # Explicit read-only UI simulation. Never reused by approved receipt apply.
    if type(simulate_historical) is not bool:raise ValueError('حالت پیش‌نمایش نامعتبر است.')
    from .crm_income_archive import CRM_INCOME_CUTOVER
    mapping=None if simulate_historical else approved_pair(profile_raw,finance_raw); mapped_count=Counter()
    profiles=read_rows(profile_raw,COLUMNS,required_columns=COLUMNS[:-1]); finance=read_rows(finance_raw,FINANCE,required_columns=('CustomerId','کلینیک',*REQUIRED))
    if not profiles or not finance: raise ValueError('هر دو فایل باید داده داشته باشند.')
    code_count=Counter(v['کد مشتری'] for _,v,_ in profiles); cases=Counter(archive_key(v['شماره پرونده']) for _,v,_ in profiles)
    all_phones=Counter(); phones={}
    for n,v,_ in profiles:
        try:phone=valid_phone(v['موبایل']); phones[n]=phone if re.fullmatch(r'09[0-9]{9}',phone) else ''
        except ValidationError:phones[n]=''
        if phones[n]:all_phones[phones[n]]+=1
    src=[]; pre=[]; by_code={}
    for n,v,issues in profiles:
        issues=list(issues); code=v['کد مشتری']; name=v['نام']; case=v['شماره پرونده']; phone=phones[n]
        by_code[code]=v
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,120}',code):issues.append('شناسه نامعتبر')
        if not name or not case or len(name)>140 or len(case)>64:issues.append('نام یا پرونده ناقص')
        if not phone:issues.append('موبایل یکتا و معتبر نیست')
        if code_count[code]>1 or cases[archive_key(case)]>1 or (phone and all_phones[phone]>1):issues.append('شناسه، شماره یا پرونده تکراری')
        if not issues:src.append(SourceRow(n,code,name,case,phone,v['تلفن']))
        pre.append({'number':n,'code':code,'name':name,'case':case,'phone':v['موبایل'],'land':v['تلفن'],'issues':issues,'action':'نیازمند بررسی'})
    evidence=Evidence(src) if src else None
    decisions={r.number:profile_decision(r,evidence) for r in src}
    for row in pre:
        if row['number'] in decisions:
            action,notes=decisions[row['number']];row['action']=action;row['issues'].extend(notes)
    ids={v['CustomerId'] for _,v,_ in finance if present(v['CustomerId'])}; patient_counts=Counter(PatientProfile.objects.filter(crm_id__in=ids).values_list('crm_id',flat=True));lead_counts=Counter(ReferralLead.objects.filter(crm_id__in=ids).values_list('crm_id',flat=True));branch_rows=list(Branch.objects.values_list('name','country__code'));branches=Counter(n for n,_ in branch_rows);branch_countries={n:c for n,c in branch_rows if branches[n]==1};existing=defaultdict(list)
    for e in FinancialTransaction.objects.filter(patient_ref__in=ids,entry_type='inc').exclude(review_status='cancelled').select_related('branch').only('patient_ref','amount','occurred_at','person_name','payment_method','service','branch__name'):
        existing[e.patient_ref].append(e)
    doctors=Counter(name_key((u.user.get_full_name() or u.user.username).removeprefix('دکتر ').strip()) for u in EmployeeProfile.objects.filter(role='doctor',is_active=True,user__is_active=True).select_related('user'))
    flowers=Counter(name_key(finance_flower_display_name(u)) for u in active_finance_flower_users())
    methods={k for k,_ in ConsultantFinanceEntryForm.PAYMENT_METHODS}
    reasons={name_key(x):k for k,x in FinancialTransaction.SALE_REASON}
    sig=lambda v:tuple(v[k] for k in ('CustomerId','تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش','کلینیک'))
    dups=Counter(sig(v) for _,v,_ in finance); result=[]; eligible=0;total=Decimal(0); resolved_methods={}
    for n,v,issues in finance:
        notes=[i for i in issues if i.split(':',1)[0] in set(FINANCE)-{'CustomerId','کلینیک',*REQUIRED}];issues=[i for i in issues if i not in notes];code=v['CustomerId'];is_eligible=all(present(v[k]) for k in REQUIRED);eligible+=int(is_eligible);amount=None
        try:
            amount=Decimal(v['مبلغ فیش پرداختی'].replace(',',''))
            if not amount.is_finite() or amount<=0:raise InvalidOperation
            if is_eligible:total+=amount
        except (InvalidOperation,ValueError):issues.append('مبلغ نامعتبر');amount=None
        if not is_eligible:issues.append('سه شرط فیش کامل نیست')
        if not present(v['تاریخ پرداخت']):notes.append('تاریخ فیش مبناست؛ تاریخ پرداخت جداگانه خالی است')
        if not present(v['پرداخت خدمات مرتبط']):notes.append('علت دریافت در منبع خالی؛ بدون مقدار ساختگی')
        if branches[v['کلینیک']]!=1:issues.append('شعبه یکتا تطبیق نشد')
        doctor_key=name_key(v['پزشک'].removeprefix('دکتر ').strip())
        if not doctor_key or doctors[doctor_key]!=1:notes.append('پزشک تعیین نشده یا نیازمند نگاشت')
        if not present(v['گل']) or flowers[name_key(v['گل'])]!=1:notes.append('گل تعیین نشده یا نیازمند نگاشت')
        method=v['نحوه پرداخت فیش']
        row_mapping=mapping
        if simulate_historical:
            # Exact source receipt date, verified Iranian branch, before cutover.
            # Unknown or malformed source date cannot authorize a simulation.
            raw_day=v['تاریخ فیش پرداختی']
            try:
                if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',raw_day):raise ValueError
                historical_day=date.fromisoformat(raw_day)
                if historical_day.year<1900:raise ValueError
            except ValueError:historical_day=None
            if (historical_day and historical_day<CRM_INCOME_CUTOVER.date() and
                    normalize_calendar_country(branch_countries.get(v['کلینیک']))=='IR'):
                row_mapping={'rule':COMBINED_RULE}
        resolved, mapped=resolve_historical_method(method,row_mapping)
        resolved_methods[n]=resolved
        if mapped:
            mapped_count[resolved]+=1
            label='شبیه‌سازی تاریخی فقط در پیش‌نمایش: ' if simulate_historical else 'نگاشت مالک فقط برای همین فایل تاریخی: '
            notes.append(label+('کارتخوان → POS-S' if resolved=='Pos S' else 'کارت به کارت → CC-G')+'؛ متن اصلی حفظ می‌شود')
        if resolved not in methods:issues.append('روش کلی پرداخت، حساب مقصد قطعی نیست')
        if present(v['پرداخت خدمات مرتبط']) and name_key(v['پرداخت خدمات مرتبط']) not in reasons:notes.append('علت دریافت با دسته‌های فعلی تطبیق قطعی ندارد')
        if code not in by_code and not patient_counts[code] and not lead_counts[code] and not present(v['ورودی سرنخ']):issues.append('برای لید جدید ورودی سرنخ لازم است')
        if code in by_code and code_count[code]!=1:issues.append('شناسه مشتری در منبع تکراری است')
        if code in by_code and present(v['مشتری']) and name_key(v['مشتری'])!=name_key(by_code[code]['نام']):notes.append('اختلاف نام ثانویه؛ کد مشترک مبنا، نام پرونده بازنویسی نشود')
        if dups[sig(v)]>1:issues.append('احتمال تکرار در فایل مالی')
        try:receipt_day=date.fromisoformat(v['تاریخ فیش پرداختی'])
        except ValueError:receipt_day=None;issues.append('تاریخ فیش نیازمند بررسی')
        possible=sum(1 for e in existing.get(code,[]) if receipt_day and timezone.localtime(e.occurred_at).date()==receipt_day and amount is not None and e.amount in (amount,amount*10))
        if possible:issues.append(f'{possible} دریافت موجود با تاریخ و مبلغ احتمالی مشابه')
        exact=sum(1 for e in existing.get(code,[]) if receipt_day and timezone.localtime(e.occurred_at).date()==receipt_day and amount is not None and e.amount in (amount,amount*10) and e.branch and e.branch.name==v['کلینیک'] and name_key(e.person_name)==name_key(v['مشتری']) and (canonical_payment_method(e.payment_method)==resolved if mapped else e.payment_method==method) and e.service==v['پرداخت خدمات مرتبط'])
        if exact:issues.append(f'{exact} دریافت با تمام فیلدهای قابل مقایسه همسان؛ بازبینی الزامی')
        if code in by_code:
            profile_status=next((r['action'] for r in pre if r['code']==code),'نیازمند بررسی')
            identity='کد مشترک فایل مشتری؛ '+profile_status
            if profile_status=='نیازمند بررسی':issues.append('تعارض هویت پرونده مشتری باقی است')
        elif patient_counts[code]==1:identity='مشتری موجود بر اساس کد؛ بررسی نام لازم است'
        elif patient_counts[code]==0 and lead_counts[code]==1:identity='لید موجود بر اساس کد؛ بررسی نام لازم است'
        elif not (patient_counts[code] or lead_counts[code]):identity='فاقد کد موجود؛ ایجاد خودکار ممنوع'
        else:identity='تعارض چند پرونده؛ متوقف'
        notes.append('مبلغ منبع تومان؛ تبدیل و نگاشت قبل از تأیید ثبت کنترل شود')
        result.append({'number':n,'data':[v[k] for k in FINANCE],'display_data':[_display_finance_cell(k,v[k],branch_countries.get(v['کلینیک'])) for k in FINANCE],'proposed_method':('POS-S' if resolved=='Pos S' else 'CC-G' if resolved=='CC G' else '') if mapped else '', 'code':code,'eligible':is_eligible,'identity':identity,'issues':issues,'notes':notes})
    # Independent strict reconciliation diagnostic; never modifies legacy
    # preview issues, eligibility or the signed/import execution paths.
    from .crm_receipt_match_preview import candidate_preview,LABELS
    verified={}
    if evidence is not None:
        for row in src:
            matches=evidence.patients[row.number]
            if (decisions[row.number][0]!='نیازمند بررسی' and patient_counts[row.code]==1 and
                    len(matches)==1 and matches[0].crm_id==row.code and
                    normalize_lead_phone(matches[0].phone)==row.phone and
                    archive_key(matches[0].case_number)==archive_key(row.case)):
                verified[row.code]=matches[0]
    diagnostics,match_summary=candidate_preview(finance,verified=verified,
            branch_countries=branch_countries,resolved_methods=resolved_methods,known_methods=methods)
    for row,diagnostic in zip(result,diagnostics):
        row['match_diagnostic']=diagnostic
        row['match_label']=LABELS[diagnostic['status']]
    match_summary['status_labels']=[(LABELS[k],v) for k,v in match_summary['statuses'].items()]
    return {'profiles':pre,'finance':result,'finance_columns':FINANCE,'eligible':eligible,'total':total,'profile_count':len(pre),'finance_count':len(result),'common_count':len(set(by_code)&ids),'profile_actions':dict(Counter(r['action'] for r in pre)),'finance_clear':sum(1 for r in result if r['eligible'] and not r['issues']),
            'payment_match_summary':match_summary,'simulate_historical':simulate_historical,'scoped_pos_s_mapping':bool(mapping),'scoped_pos_s_rows':mapped_count['Pos S'],'scoped_cc_g_mapping':has_cc_g_mapping(mapping),'scoped_cc_g_rows':mapped_count['CC G']}


# Fixed category strings only. Never copy raw rows, messages, names, IDs,
# phone numbers, amounts, dynamic text or source filenames into a shared file.
def _reason_category(message):
    groups=(
        ('تکرار/دریافت موجود',('تکرار','دریافت موجود','همسان','قبلاً','موجود مشابه')),
        ('فرمول/ساختار',('فرمول','اکسل','قالب','ساختار')),
        ('شعبه',('شعبه',)),
        ('روش پرداخت',('روش','حساب مقصد','نگاشت مالک')),
        ('اطلاعات تکمیلی',('پزشک','گل','علت دریافت','ورودی سرنخ','تلفن ثابت')),
        ('تاریخ/مبلغ/شرط فیش',('تاریخ','مبلغ','سه شرط','شرط فیش')),
        ('شناسه/هویت',('هویت','شناسه','کد','نام','لید','پرونده','بایگانی','موبایل','شماره')),
    )
    for label,tokens in groups:
        if any(t in message for t in tokens):return label
    return 'بررسی/توضیح'

def review_summary_csv(report):
    out=StringIO(newline='')
    writer=csv.writer(out)
    writer.writerow(['نوع ردیف','شماره سطر فایل','نتیجه پیشنهادی','دسته مانع/دلیل','دسته اطلاعات تکمیلی','تطبیق دقیق (بررسی)','ردیف‌های گروه منبع','تعداد فیش منبع','تعداد دریافت موجود','تأییدشده','تأییدنشده','ابطال‌شده','اتصال متعارض','دریافت خارج ایران','دریافت کشور نامشخص','شعبه همسان','روش همسان'])
    profile_labels={'قابل ایجاد','قابل تکمیل','قبلاً ثبت شده','نیازمند بررسی'}
    def categories(values):return ' | '.join(sorted({_reason_category(v) for v in values}))
    for row in report['profiles']:
        status=row['action'] if row['action'] in profile_labels else 'نیازمند بررسی'
        writer.writerow(['مشتری',int(row['number']),status,categories(row['issues']),'',*(['']*12)])
    for row in report['finance']:
        status='مستثنی' if not row['eligible'] else 'نیازمند بررسی' if row['issues'] else 'واجد شرایط اولیه بدون مانع شناسایی‌شده'
        d=row.get('match_diagnostic',{})
        # Fixed labels; only row indices and counts, never candidate IDs or raw values.
        from .crm_receipt_match_preview import LABELS
        writer.writerow(['فیش',int(row['number']),status,categories(row['issues']),categories(row['notes']),
            LABELS.get(d.get('status'),''),
            ' | '.join(str(int(n)) for n in d.get('source_group_rows',[])),
            *[d.get(k,'') if d.get(k) is not None else '' for k in ('source_group_size','candidate_count','approved_count',
              'unapproved_count','cancelled_count','identity_conflict_count','candidate_non_ir_count',
              'candidate_unknown_country_count','branch_match_count','method_match_count')]])
    return '\ufeff'+out.getvalue()
