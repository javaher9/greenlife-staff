from datetime import date
from decimal import Decimal
from django import forms
from .jalali import gregorian_to_jalali

from .family_benefits import START
from .payroll_calendar import configure_date

# Technical schema only. All organization-specific amounts, classifications,
# names and assignments are entered through authorized private runtime settings.
from .payroll_catalog_rates import LEGACY_SLOTS as MATERIAL_SLOTS, catalog_label, existing_rates, legacy_match
RATE_GROUPS=(('group_a','گروه A'),('group_b','گروه B'),('group_c','گروه C'))
GROUPS = [
 ('حقوق پایه، ساعت و پورسانت', [
  ('base_hours','ساعت پایه روزانه','','hours'),
  ('doctor_three','پزشک سه روز در هفته','','money'),
  ('doctor_full','پزشک هفته کامل','','money'),
  ('cc_base','پایه کال‌سنتر','','money'),
  ('consultant_base','پایه مشاور','','money'),
  ('operator_base','پایه اپراتور','','money'),
  ('employee_base','پایه منشی/اسکن/خدمات','','money'),
  ('overtime','مبلغ هر ساعت اضافه‌کاری','','money'),
  ('attendance_hourly','نرخ کسر هر ساعت پایه','','money'),
  ('doctor_refund','عودت پزشک','','percent'),
  ('doctor_tax','کسری مالیات داخلی پزشک (پس از بررسی قانونی)','','percent'),
  ('cc_sales','فروش کال‌سنتر','','percent'),
  ('cc_refund','عودت کال‌سنتر','','percent'),
  ('consultant_refund','عودت مشاور','','percent'),
  ('large_package','آستانه تک پرداخت پکیج (مشاور)','','money'),
  ('large_percent','نرخ مازاد پکیج','','percent'),
 ] + [(role+'_'+key,role_name+' · '+label,'','percent')
       for role,role_name in (('doctor','فروش پزشک'),('consultant','فروش مشاور')) for key,label in RATE_GROUPS]),
 ('مزو / لیپولیتیک و دستگاه', [
  ('injection','هر جلسه تزریق تأییدشده پزشک','','money'),
  ('device_minute','دقیقه استاندارد دستگاه غیرثابت','','money'),
  ('fixed_devices','دستگاه ثابت (نام/کد دقیق)','','text'),
  ('nonfixed_devices','دستگاه غیرثابت (نام/کد دقیق و تأییدشده)','','text'),
  ('nonfixed_default_minutes','مدت پیش‌فرض دستگاه غیرثابت','','hours_minutes'),
 ]),
 ('مأموریت، تعطیل، مزایا', [
  ('mission','مأموریت عادی روزانه','','money'),
  ('mission_driver','مأموریت همراه رانندگی روزانه','','money'),
  ('holiday_cc','تعطیل کاری کال‌سنتر (روز واقعی)','','money'),
  ('holiday_other','تعطیل کاری سایرین (روز واقعی)','','money'),
  ('marriage','حق تأهل پیشنهادی (مرجع جداگانه)','','money'),
  ('child','حق اولاد پیشنهادی (هر واجد شرایط)','','money'),
  ('insurance','مبلغ پایه بیمه','','money'),
  ('monthly_bonus','پرسنل برتر ماه','','money'),
  ('monthly_cc','پاداش ماهانه کال‌سنتر (دستی)','','money'),
  ('monthly_consultant','پاداش ماهانه مشاور (دستی)','','money'),
 ]),
 ('تارگت روزانه و نظرسنجی',[
  ('target_consultant_zero','جریمه صفر مشاور','','money'),
  ('target_consultant_red','جریمه قرمز مشاور','','money'),
  ('target_consultant_blue','پاداش آبی مشاور','','money'),
  ('target_consultant_endblue','پاداش انتهای آبی مشاور','','money'),
  ('target_cc_penalty_enabled','کسر عمومی تارگت کال‌سنتر (تنظیم پایه؛ تارگت روزانه فعال فرد استثناست)','','switch'),
  ('target_cc_zero','جریمه صفر کال‌سنتر','','money'),
  ('target_cc_red','جریمه قرمز کال‌سنتر','','money'),
  ('target_cc_blue','پاداش آبی کال‌سنتر','','money'),
  ('target_cc_endblue','پاداش انتهای آبی کال‌سنتر','','money'),
  ('survey1','جریمه یک ستاره','','money'),('survey2','جریمه دو ستاره','','money'),
  ('survey3','تغییر سه ستاره','','money'),('survey4','پاداش چهار ستاره','','money'),
  ('survey5','پاداش پنج ستاره','','money'),
 ]),
]
# Payroll money values are persisted in exact Toman decimals for compatibility.
# Only this human-facing entry form uses integer Rials; no generic browser-side
# scaling or binary floating point conversion is permitted.
RIAL_ENTRY_MODE='rial-exact-v1'

def _rial_initial(value):
    rial=Decimal(str(value))*10
    return str(int(rial)) if rial == rial.to_integral_value() else format(rial,'f')

class RialEntryField(forms.DecimalField):
    def clean(self,value):
        rial=super().clean(value)
        return rial / Decimal('10') if rial is not None else None


def configure_exact_payroll_entry(form,money_names,*,enabled,units=None):
    if not enabled:
        return
    units=units or {}
    for key,field in form.fields.items():
        # Bypass the legacy global money heuristic for ALL fields, including
        # percentages whose labels happen to include فروش or پورسانت.
        field.widget.attrs['data-money-exempt']='1'
        if key in units and key not in money_names:
            field.label=f'{field.label} ({units[key]})'
    for key in money_names:
        old=form.fields[key]
        label=old.label.replace('(تومان)','').strip()+' (ریال دقیق)'
        if key.startswith('archived_'):
            old.label=label
            initial=form.initial.get(key,old.initial)
            if initial not in ('',None):
                form.initial[key]=_rial_initial(initial)
            continue
        initial=form.initial.get(key,old.initial)
        if initial not in ('',None):
            # Keep even a legacy fractional Rial visible, never round. The
            # integer field refuses it on save until separately reviewed.
            form.initial[key]=_rial_initial(initial)
        attrs={**old.widget.attrs,'data-money-exempt':'1','step':'1','inputmode':'numeric'}
        form.fields[key]=RialEntryField(label=label,required=old.required,
            min_value=Decimal('0'),max_value=old.max_value*10,
            max_digits=18,decimal_places=0,widget=forms.NumberInput(attrs=attrs))
    form.fields['currency_entry_mode']=forms.ChoiceField(
        choices=[(RIAL_ENTRY_MODE,RIAL_ENTRY_MODE)],initial=RIAL_ENTRY_MODE,
        widget=forms.HiddenInput,required=True,
        error_messages={'required':'واحد ورود مبالغ تغییر کرده؛ صفحه را تازه‌سازی کنید.'})

class MonthForm(forms.Form):
    effective_month=forms.DateField(label='تاریخ اثر (میلادی؛ روز اول ماه شمسی)',widget=forms.DateInput(attrs={'type':'date'}))
    def __init__(self,*args,calendar_code="IR",**kwargs):
        super().__init__(*args,**kwargs)
        configure_date(self,"effective_month","تاریخ اثر (شمسی؛ روز اول ماه)",calendar_code)
    def clean_currency_entry_mode(self):
        if hasattr(self.data,'getlist') and len(self.data.getlist('currency_entry_mode'))!=1:
            raise forms.ValidationError('واحد ورود مبالغ باید دقیقاً یک بار مشخص شود.')
        return self.cleaned_data['currency_entry_mode']
    def clean_effective_month(self):
        value=self.cleaned_data['effective_month']
        if value<START or gregorian_to_jalali(value.year,value.month,value.day)[2]!=1:
            raise forms.ValidationError('روز اول ماه شمسی از دی ۱۴۰۵ به بعد انتخاب شود.')
        return value
    def serial(self):
        return {key: (str(val) if val is not None else '') for key,val in self.cleaned_data.items() if key not in ('effective_month','currency_entry_mode')}

class GlobalForm(MonthForm):
    family_rates_confirmed=forms.BooleanField(label='پس از بررسی قانونی، نرخ حق تأهل و اولاد همین نسخه را برای محاسبه تأیید می‌کنم (بدون تغییر فیش بسته)',required=False)
    def __init__(self,*args,catalog_items=(),exact_rial=False,**kwargs):
        super().__init__(*args,**kwargs)
        self.catalog_items=list(catalog_items)
        self.active_items=[item for item in self.catalog_items if item.is_active]
        self.previous_material_values=dict(self.initial)
        self.material_rates=existing_rates(self.previous_material_values)
        self.material_groups=[]
        for group, items in GROUPS:
            for name,label,default,kind in items:
                if kind=='switch':
                    self.fields[name]=forms.ChoiceField(label=label,required=False,choices=[('','تعیین نشده'),('no','غیرفعال'),('yes','فعال')])
                elif kind=='text':
                    self.fields[name]=forms.CharField(label=label,required=False,max_length=500)
                else:
                    maximum={'percent':100,'hours':24,'hours_minutes':1440,'money':1000000000000}[kind]
                    self.fields[name]=forms.DecimalField(label=label,required=False,min_value=0,max_value=maximum,max_digits=17,decimal_places=3)
                self.fields[name].initial=default
        for item in self.active_items:
            key=str(item.pk)
            saved=self.material_rates.get(key,{})
            if not isinstance(saved,dict):saved={}
            slot=legacy_match(item,self.catalog_items,self.previous_material_values) if not saved else None
            fields=[]
            for kind,label in [('rx','پورسانت تجویز پزشک'),('other','پورسانت پیشنهاد فروش سایر پرسنل')]:
                field=f'catalog_{key}_{kind}'
                initial=saved.get(kind,'') if saved else ''
                # Exact legacy match is evidence for a suggestion, not approval to
                # move a rate into a new material ID. Require explicit entry.
                suggested=self.previous_material_values.get(slot+'_'+kind,'') if slot else ''
                if suggested not in ('',None):label+=' (نرخ قبلی پیشنهادی: '+str(suggested)+' تومان؛ بررسی و وارد کنید)'
                self.fields[field]=forms.DecimalField(label=label,required=False,min_value=0,max_value=1000000000000,max_digits=17,decimal_places=3,initial=initial)
                fields.append(field)
            label=catalog_label(item)
            if saved.get('name') and saved['name']!=item.name:label+=' (نام نسخه پیشین: '+str(saved['name'])+')'
            self.material_groups.append((label,fields,slot))
        active_ids={str(item.pk) for item in self.active_items}
        for key,record in sorted(self.material_rates.items()):
            if key in active_ids or not isinstance(record,dict) or not record.get('name'):continue
            fields=[]
            for kind,label in [('rx','پورسانت تجویز پزشک'),('other','پورسانت پیشنهاد فروش سایر پرسنل')]:
                field=f'archived_{key}_{kind}'
                self.fields[field]=forms.CharField(label=label,required=False,disabled=True,initial=record.get(kind,''))
                fields.append(field)
            self.material_groups.append((str(record['name'])+' (نسخه تاریخی؛ غیرفعال در کاتالوگ فعلی)',fields,None))
        money_names={name for _,items in GROUPS for name,_,_,kind in items if kind=='money'}
        money_names.update(name for name in self.fields if name.startswith(('catalog_','archived_')))
        units={name: {'percent':'درصد','hours':'ساعت','hours_minutes':'دقیقه'}[kind]
            for _,items in GROUPS for name,_,_,kind in items if kind in ('percent','hours','hours_minutes')}
        configure_exact_payroll_entry(self,money_names,enabled=exact_rial,units=units)
    def serial(self):
        values={k:v for k,v in super().serial().items() if not k.startswith('archived_')}
        for slot in MATERIAL_SLOTS:
            for suffix in ('name','rx','other'):
                key=slot+'_'+suffix
                if key in self.previous_material_values:values[key]=self.previous_material_values[key]
        rates=existing_rates(self.previous_material_values)
        for item in self.active_items:
            key=str(item.pk);record={'name':item.name,'branch_id':item.branch_id}
            for kind in ('rx','other'):
                field=f'catalog_{key}_{kind}'
                record[kind]=values.pop(field,'')
            rates[key]=record
        values['catalog_rates']=rates
        return values
    def clean(self):
        data=super().clean()
        if data.get('family_rates_confirmed'):
            for k in ('marriage','child'):
                value=data.get(k)
                if value is None or value*10!=(value*10).to_integral_value():self.add_error(k,'برای نرخ تأییدشده، مبلغ با دقت ریال لازم است.')
        return data
    def display_groups(self):
        """Unbound canonical Toman values, for presentation-only million mode."""
        kinds={name:kind for _,items in GROUPS for name,_,_,kind in items}
        groups=[]
        for title,fields in self.grouped():
            rows=[]
            for field in fields:
                kind=kinds.get(field.name,'money' if field.name.startswith(('catalog_','archived_')) else 'text')
                value=field.value()
                label=field.label.split(' (نرخ قبلی پیشنهادی:')[0]
                if kind=='switch':value=dict(field.field.choices).get(value,'تعیین نشده')
                rows.append({'label':label,'value':value,'money':kind=='money',
                    'suffix':{'percent':'٪','hours':' ساعت','hours_minutes':' دقیقه'}.get(kind,'')})
            groups.append((title,rows))
        return groups
    def grouped(self):
        groups=[(label,[self[name] for name,_,_,_ in fields]) for label,fields in GROUPS]
        groups[2:2]=[(label + (' (تطبیق دقیق نرخ قدیمی؛ بررسی شود)' if slot else ''),[self[name] for name in names]) for label,names,slot in self.material_groups]
        return groups

class EmployeeForm(MonthForm):
    # Modes distinguish explicit blank (none), inheritance and unresolved.
    base_mode=forms.ChoiceField(label='نوع حقوق ثابت',choices=[('unknown','نیازمند تعیین'),('inherit','پیش‌فرض سمت'),('fixed','مبلغ اختصاصی')])
    base_plan=forms.ChoiceField(required=False,label='گروه پایه در نرخ عمومی',choices=[('unknown','نیازمند تعیین'),('doctor_three','پزشک سه روز'),('doctor_full','پزشک تمام هفته'),('cc_base','کال‌سنتر'),('consultant_base','مشاور'),('operator_base','اپراتور'),('employee_base','پایه سایر پرسنل')])
    rate_branch=forms.ChoiceField(required=False,label='گروه تعرفه شعبه (فروش)',choices=[('unknown','نیازمند تعیین'),*RATE_GROUPS])
    fixed=forms.DecimalField(label='حقوق ثابت اختصاصی (تومان)',min_value=0,max_value=1000000000000,max_digits=17,decimal_places=3,required=False)
    sales_mode=forms.ChoiceField(label='پورسانت فروش',choices=[('unknown','نیازمند تعیین'),('inherit','پیش‌فرض سمت/شعبه'),('none','بدون پورسانت (خالی)'),('specific','درصد اختصاصی')])
    percent=forms.DecimalField(label='درصد اختصاصی',required=False,min_value=0,max_value=100,max_digits=7,decimal_places=3)
    payment=forms.ChoiceField(label='مسیر پرداخت',choices=[('unknown','نامشخص'),('company','شرکتی'),('other','غیرشرکتی')])
    insured=forms.ChoiceField(label='وضعیت بیمه',choices=[('unknown','نامشخص'),('yes','دارد'),('no','ندارد')])
    overtime_override=forms.DecimalField(label='نرخ اختصاصی اضافه‌کاری هر ساعت (خالی = تعرفه عمومی)',required=False,min_value=0,max_value=1000000000,max_digits=14,decimal_places=3)
    deduction_override=forms.DecimalField(label='نرخ اختصاصی کسر هر ساعت پایه (خالی = تعرفه عمومی)',required=False,min_value=0,max_value=1000000000,max_digits=14,decimal_places=3)
    shift_minutes=forms.IntegerField(label='مدت شیفت برنامه روزانه (دقیقه، مستقل از ساعت پایه)',required=False,min_value=0,max_value=1440)
    optional_overtime=forms.ChoiceField(label='محاسبه خودکار اضافه‌کاری اختیاری',choices=[('off','غیرفعال / بررسی دستی'),('on','فعال')])
    attendance_deduction=forms.ChoiceField(label='کسر خودکار حضور و غیاب',choices=[('off','غیرفعال / بررسی دستی'),('on','فعال')])
    daily_target=forms.ChoiceField(label='تارگت روزانه (فعال = پاداش و جریمه با هم، مستقل از تنظیم پایه)',choices=[('off','غیرفعال'),('on','فعال')])
    memo=forms.CharField(label='یادداشت قرارداد (بدون اطلاعات بانکی)',required=False,max_length=500,widget=forms.Textarea(attrs={'rows':2}))
    def __init__(self,*args,exact_rial=False,**kwargs):
        super().__init__(*args,**kwargs)
        configure_exact_payroll_entry(self,{'fixed','overtime_override','deduction_override'},
            enabled=exact_rial,units={'percent':'درصد','shift_minutes':'دقیقه'})
    def clean(self):
        data=super().clean()
        if data.get('base_mode')=='fixed' and data.get('fixed') is None:
            self.add_error('fixed','مبلغ اختصاصی لازم است.')
        if data.get('base_mode')!='fixed' and data.get('fixed') is not None:
            self.add_error('fixed','برای این حالت مبلغ باید خالی بماند.')
        if data.get('sales_mode')=='specific' and data.get('percent') is None:
            self.add_error('percent','درصد اختصاصی لازم است.')
        if data.get('sales_mode')!='specific' and data.get('percent') is not None:
            self.add_error('percent','برای این حالت درصد را خالی بگذارید.')
        return data

import re
def normalize_iban(value):
    value=re.sub(r'[\s-]','',value or '').upper().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩','01234567890123456789'))
    if not re.fullmatch('IR[0-9]{24}',value):return ''
    number=value[4:]+'1827'+value[2:4]
    return value if int(number)%97==1 else ''

from .payroll_bank_export import DEST_RE,canonical_account
BANK_CHOICES=[('unknown','نامشخص'),('sarmayeh','سرمایه'),('mellat','ملت'),('melli','ملی'),('sepah','سپه'),('resalat','رسالت'),('tejarat','تجارت'),('saman','سامان'),('pasargad','پاسارگاد'),('saderat','صادرات'),('other','سایر بانک‌ها')]
class PayrollBankForm(forms.Form):
    bank=forms.ChoiceField(label='بانک',choices=BANK_CHOICES,initial='unknown')
    direct_account=forms.CharField(label='شماره حساب مستقیم (بانک سرمایه: ۴-۳-۷-۱ رقم)',max_length=40,required=False,widget=forms.PasswordInput(render_value=False,attrs={'autocomplete':'off','dir':'ltr'}))
    iban=forms.CharField(label='شماره شبا',max_length=40,required=False,widget=forms.PasswordInput(render_value=False,attrs={'autocomplete':'off','dir':'ltr','placeholder':'IR…'}))
    verified=forms.BooleanField(label='مدرک بانکی را با هویت همین پرسنل بررسی کرده‌ام؛ این ثبت به معنای ارسال وجه نیست.')
    def clean_iban(self):
        raw=self.cleaned_data['iban']
        value=normalize_iban(raw)
        if raw and not value:raise forms.ValidationError('شبا معتبر نیست.')
        return value
    def clean_direct_account(self):
        raw=canonical_account(self.cleaned_data['direct_account'])
        if raw and not re.fullmatch('[0-9-]{4,40}',raw):raise forms.ValidationError('شماره حساب معتبر نیست.')
        return raw
    def clean(self):
        data=super().clean()
        direct=data.get('direct_account')
        if data.get('bank')=='sarmayeh' and not DEST_RE.fullmatch(direct or ''):
            self.add_error('direct_account','شماره حساب مستقیم سرمایه لازم است.')
        if data.get('bank')=='unknown':self.add_error('bank','بانک را تعیین کنید.')
        if not direct and not data.get('iban'):self.add_error('iban','شبا یا شماره حساب مستقیم ثبت شود.')
        return data

EVIDENCE_KINDS=[
 ('attendance','مبلغ کسر حضور و غیاب بررسی‌شده (تومان، مثبت)'),
 ('attendance_minutes','دقایق کسری پایه مشمول کسر (تأیید مدیر)'),
 ('mission','مأموریت روزانه تأییدشده (normal/driver)'),
 ('holiday','تعطیل کاری تأییدشده (worked/off)'),
 ('workday','تأیید روز کاری عادی (regular)'),
 ('target','تارگت قطعی روز (zero/red/normal/blue/endblue)'),
 ('return','عودت فروش مستند (تومان)'),
 ('super_payment','تأیید پرداخت منفرد سوپرپکیج (single، شناسه receipt:شماره)'),
 ('bonus','پاداش دستی مصوب (تومان)'),
 ('deduction','کسری دستی مصوب (تومان، مثبت)'),
 ('insurance','سهم بیمه قطعی ماه (تومان، مثبت)'),
 ('salary_paid','دریافت حقوق تأییدشده (تومان)'),
 ('meso_rx','تجویز تأییدشده (ماده کاتالوگ)'),
 ('meso_sale','پیشنهاد فروش تأییدشده (ماده کاتالوگ)'),
 ('coverage','تطبیق کامل منابع ماه (confirmed)'),
]
class PayrollEvidenceForm(forms.Form):
    event_date=forms.DateField(label='تاریخ رویداد (میلادی)',widget=forms.DateInput(attrs={'type':'date'}))
    kind=forms.ChoiceField(label='نوع مدرک حقوق',choices=EVIDENCE_KINDS)
    source_ref=forms.CharField(label='شناسه یکتای سند/تأیید مدیر (بدون نام بیمار)',max_length=100)
    decision=forms.ChoiceField(label='تصمیم',choices=[('approved','تأیید و ثبت'),('void','لغو نسخه قبلی')])
    value=forms.CharField(label='مقدار یا کد (طبق نوع رویداد)',max_length=40,required=False)
    note=forms.CharField(label='شرح بررسی، نام/شناسه تأییدکننده اصلی (بدون اطلاعات بیمار)',max_length=500)
    attested=forms.BooleanField(label='سند را بررسی کرده‌ام و این مورد قبلاً در قلم دیگری شمرده نشده است.')
    def __init__(self,*args,catalog_items=(),calendar_code="IR",**kwargs):
        super().__init__(*args,**kwargs)
        configure_date(self,"event_date","تاریخ رویداد (شمسی)",calendar_code)
        self.fields['material']=forms.ChoiceField(label='ماده کاتالوگ؛ فقط برای تجویز/پیشنهاد',required=False,choices=[('','انتخاب ماده')]+[('catalog:'+str(item.pk),catalog_label(item)) for item in catalog_items if item.is_active])
    def clean(self):
        from decimal import Decimal
        data=super().clean()
        if data.get('decision')=='void':return data
        kind,value=data.get('kind'),str(data.get('value','')).strip()
        if kind in ('meso_rx','meso_sale'):
            material=data.get('material')
            if not material:self.add_error('material','ماده فعال کاتالوگ را انتخاب کنید.')
            elif value:self.add_error('value','برای ماده، کد دستی وارد نکنید.')
            else:data['value']=material
            return data
        if data.get('material'):self.add_error('material','انتخاب ماده فقط برای تجویز یا پیشنهاد است.')
        money=('attendance','return','bonus','deduction','insurance','salary_paid')
        if kind=='attendance_minutes':
            if not value.isascii() or not value.isdigit() or not 0<=int(value)<=1440:self.add_error('value','دقایق مجاز: عدد صحیح بین صفر و ۱۴۴۰.')
        elif kind in money:
            try:
                n=Decimal(value)
                if not n.is_finite() or n<0 or n>Decimal('1000000000000') or n*10 != (n*10).to_integral_value():raise ValueError
            except (ValueError,ArithmeticError):self.add_error('value','عدد تومان غیرمنفی با حداکثر یک رقم اعشار لازم است.')
        else:
            codes={'mission':('normal','driver'),'holiday':('worked','off'),'target':('zero','red','normal','blue','endblue'),
                   'coverage':('confirmed',),'super_payment':('single',),'workday':('regular',)}
            if value not in codes.get(kind,()):self.add_error('value','کد معتبر مطابق عنوان نوع رویداد لازم است.')
        return data
