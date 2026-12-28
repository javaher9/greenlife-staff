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
from .farsicom_import import COLUMNS, SourceRow, Evidence, match, name_key, archive_key
from .lead_contacts import valid_phone
from .models import Branch, EmployeeProfile, FinancialTransaction, PatientProfile, ReferralLead
from .call_center_identity import active_finance_flower_users, finance_flower_display_name
from .forms import ConsultantFinanceEntryForm
from .treatment_excel_weekly_import import NS, _col_index, _text

FINANCE = ('CustomerId','کلینیک','تاریخ پرداخت','مبلغ فیش پرداختی','نحوه پرداخت فیش','تاریخ فیش پرداختی','پرداخت خدمات مرتبط','مشتری','پزشک','گل','ورودی سرنخ')
REQUIRED = ('تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش')
MAX_FILE=2_000_000
MAX_ROWS=500

def present(v):
    return bool(v and v.strip() and v.strip().upper()!='NULL')

def read_rows(raw, columns):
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
            if any(len(headers[x])!=1 for x in columns):
                raise ValueError('ستون‌های مجاز فایل ناقص یا تکراری‌اند.')
            indexes={headers[x][0]:x for x in columns}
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

def build_preview(profile_raw,finance_raw):
    profiles=read_rows(profile_raw,COLUMNS); finance=read_rows(finance_raw,FINANCE)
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
    decisions={r.number:match(r,evidence) for r in src}
    for row in pre:
        if row['number'] in decisions:
            d=decisions[row['number']];row['action']=d.label;row['issues'].append(d.reason)
            if d.landline_note:row['issues'].append(d.landline_note)
    ids={v['CustomerId'] for _,v,_ in finance if present(v['CustomerId'])}; patient_counts=Counter(PatientProfile.objects.filter(crm_id__in=ids).values_list('crm_id',flat=True));lead_counts=Counter(ReferralLead.objects.filter(crm_id__in=ids).values_list('crm_id',flat=True));branches=Counter(Branch.objects.values_list('name',flat=True));existing=defaultdict(list)
    for e in FinancialTransaction.objects.filter(patient_ref__in=ids,entry_type='inc').exclude(review_status='cancelled').select_related('branch').only('patient_ref','amount','occurred_at','person_name','payment_method','service','branch__name'):
        existing[e.patient_ref].append(e)
    doctors=Counter(name_key((u.user.get_full_name() or u.user.username).removeprefix('دکتر ').strip()) for u in EmployeeProfile.objects.filter(role='doctor',is_active=True,user__is_active=True).select_related('user'))
    flowers=Counter(name_key(finance_flower_display_name(u)) for u in active_finance_flower_users())
    methods={k for k,_ in ConsultantFinanceEntryForm.PAYMENT_METHODS}
    reasons={name_key(x):k for k,x in FinancialTransaction.SALE_REASON}
    sig=lambda v:tuple(v[k] for k in ('CustomerId','تاریخ پرداخت','تاریخ فیش پرداختی','مبلغ فیش پرداختی','نحوه پرداخت فیش','پرداخت خدمات مرتبط','کلینیک'))
    dups=Counter(sig(v) for _,v,_ in finance); result=[]; eligible=0;total=Decimal(0)
    for n,v,issues in finance:
        issues=list(issues);code=v['CustomerId'];is_eligible=all(present(v[k]) for k in REQUIRED);eligible+=int(is_eligible);amount=None
        try:
            amount=Decimal(v['مبلغ فیش پرداختی'].replace(',',''))
            if not amount.is_finite() or amount<=0:raise InvalidOperation
            if is_eligible:total+=amount
        except (InvalidOperation,ValueError):issues.append('مبلغ نامعتبر');amount=None
        if not is_eligible:issues.append('سه شرط فیش کامل نیست')
        if not present(v['تاریخ پرداخت']):issues.append('تاریخ پرداخت نامشخص')
        if not present(v['پرداخت خدمات مرتبط']):issues.append('علت دریافت نامشخص')
        if branches[v['کلینیک']]!=1:issues.append('شعبه یکتا تطبیق نشد')
        doctor_key=name_key(v['پزشک'].removeprefix('دکتر ').strip())
        if not doctor_key or doctors[doctor_key]!=1:issues.append('حساب پزشک فعال یکتا تطبیق نشد')
        if not present(v['گل']) or flowers[name_key(v['گل'])]!=1:issues.append('گل فعال یکتا تطبیق نشد')
        method=v['نحوه پرداخت فیش']
        if method not in methods and method!='نقدی':issues.append('روش کلی پرداخت، حساب مقصد قطعی نیست')
        if present(v['پرداخت خدمات مرتبط']) and name_key(v['پرداخت خدمات مرتبط']) not in reasons:issues.append('علت دریافت با دسته‌های فعلی تطبیق قطعی ندارد')
        if not present(v['ورودی سرنخ']):issues.append('ورودی سرنخ خالی است')
        if code in by_code and (code_count[code]!=1 or name_key(v['مشتری'])!=name_key(by_code[code]['نام'])):issues.append('نام/شناسه با پرونده منبع مغایرت دارد')
        if dups[sig(v)]>1:issues.append('احتمال تکرار در فایل مالی')
        try:receipt_day=date.fromisoformat(v['تاریخ فیش پرداختی'])
        except ValueError:receipt_day=None;issues.append('تاریخ فیش نیازمند بررسی')
        possible=sum(1 for e in existing.get(code,[]) if receipt_day and timezone.localtime(e.occurred_at).date()==receipt_day and amount is not None and e.amount in (amount,amount*10))
        if possible:issues.append(f'{possible} دریافت موجود با تاریخ و مبلغ احتمالی مشابه')
        exact=sum(1 for e in existing.get(code,[]) if receipt_day and timezone.localtime(e.occurred_at).date()==receipt_day and amount is not None and e.amount in (amount,amount*10) and e.branch and e.branch.name==v['کلینیک'] and name_key(e.person_name)==name_key(v['مشتری']) and e.payment_method==method and e.service==v['پرداخت خدمات مرتبط'])
        if exact:issues.append(f'{exact} دریافت با تمام فیلدهای قابل مقایسه همسان؛ بازبینی الزامی')
        if code in by_code:identity='در فایل مشتری؛ پرونده استاف '+str(patient_counts[code])+' / لید '+str(lead_counts[code])
        elif patient_counts[code]==1:identity='مشتری موجود بر اساس کد؛ بررسی نام لازم است'
        elif patient_counts[code]==0 and lead_counts[code]==1:identity='لید موجود بر اساس کد؛ بررسی نام لازم است'
        elif not (patient_counts[code] or lead_counts[code]):identity='فاقد کد موجود؛ ایجاد خودکار ممنوع'
        else:identity='تعارض چند پرونده؛ متوقف'
        issues.append('نگاشت قطعی روش، پزشک، گل، علت و تبدیل مبلغ نیازمند تأیید؛ ثبت ممنوع')
        result.append({'number':n,'data':[v[k] for k in FINANCE],'code':code,'eligible':is_eligible,'identity':identity,'issues':issues})
    return {'profiles':pre,'finance':result,'finance_columns':FINANCE,'eligible':eligible,'total':total,'profile_count':len(pre),'finance_count':len(result),'common_count':len(set(by_code)&ids)}
