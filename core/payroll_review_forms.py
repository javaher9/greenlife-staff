from datetime import date
from django import forms
from .jalali import gregorian_to_jalali

from .family_benefits import START

# Technical schema only. All organization-specific amounts, classifications,
# names and assignments are entered through authorized private runtime settings.
MATERIAL_SLOTS=tuple('material_'+str(i) for i in range(1,9))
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
 ] + [(slot+'_'+key,'ماده '+str(i)+' · '+label,'',kind)
      for i,slot in enumerate(MATERIAL_SLOTS,1)
      for key,label,kind in [('name','نام/کد کاتالوگ خصوصی','text'),('rx','تجویز پزشک','money'),('other','پیشنهاد سایر پرسنل','money')]]),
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
class MonthForm(forms.Form):
    effective_month=forms.DateField(label='تاریخ اثر (میلادی؛ روز اول ماه شمسی)',widget=forms.DateInput(attrs={'type':'date'}))
    def clean_effective_month(self):
        value=self.cleaned_data['effective_month']
        if value<START or gregorian_to_jalali(value.year,value.month,value.day)[2]!=1:
            raise forms.ValidationError('روز اول ماه شمسی از دی ۱۴۰۵ به بعد انتخاب شود.')
        return value
    def serial(self):
        return {key: (str(val) if val is not None else '') for key,val in self.cleaned_data.items() if key !='effective_month'}

class GlobalForm(MonthForm):
    family_rates_confirmed=forms.BooleanField(label='پس از بررسی قانونی، نرخ حق تأهل و اولاد همین نسخه را برای محاسبه تأیید می‌کنم (بدون تغییر فیش بسته)',required=False)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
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
    def clean(self):
        data=super().clean()
        if data.get('family_rates_confirmed'):
            for k in ('marriage','child'):
                value=data.get(k)
                if value is None or value*10!=(value*10).to_integral_value():self.add_error(k,'برای نرخ تأییدشده، مبلغ با دقت ریال لازم است.')
        return data
    def grouped(self):
        return [(label,[self[name] for name,_,_,_ in fields]) for label,fields in GROUPS]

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
 ('meso_rx','تجویز تأییدشده (material_1 تا material_8)'),
 ('meso_sale','پیشنهاد فروش تأییدشده (material_1 تا material_8)'),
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
    def clean(self):
        from decimal import Decimal
        data=super().clean()
        if data.get('decision')=='void':return data
        kind,value=data.get('kind'),str(data.get('value','')).strip()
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
                   'coverage':('confirmed',),'super_payment':('single',),'workday':('regular',),'meso_rx':MATERIAL_SLOTS,
                   'meso_sale':MATERIAL_SLOTS}
            if value not in codes.get(kind,()):self.add_error('value','کد معتبر مطابق عنوان نوع رویداد لازم است.')
        return data
