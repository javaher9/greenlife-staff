from django import forms
from django.utils import timezone
from .models import SchoolProgram, Child, GrowthRecord, FamilyEnrollment
from core.staff_dates import StaffDateField,normalize_calendar_country

def localize_date_fields(form,country,fields):
    code=normalize_calendar_country(country)
    if not code:return
    label='شمسی' if code=='IR' else 'میلادی'
    for key in fields:
        old=form.fields[key]
        form.fields[key]=StaffDateField(country=code,allow_iso=True,required=old.required,
            label=(old.label or key).replace('(میلادی)','').strip()+' ('+label+')',
            help_text=old.help_text,validators=old.validators)



class ProgramForm(forms.ModelForm):
    school_name = forms.CharField(label='نام مدرسه', max_length=160)
    branch = forms.ModelChoiceField(label='شعبه', queryset=None)
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['school_name'].help_text = 'مثال: دبستان مهر نیاوران؛ نام کامل مدرسه را وارد کنید.'
        self.fields['title'].help_text = 'مثال: پایه سوم، پاییز ۱۴۰۵. نام مدرسه و این گروه در توضیحات لید گندم ثبت می‌شود.'
        self.fields['state'].help_text = 'برای استفاده والدین از لینک و QR، «ثبت‌نام فعال» را انتخاب کنید. نصب اپ لازم نیست.'
    class Meta:
        model = SchoolProgram
        fields = ['school_name', 'branch', 'title', 'contact_name', 'contact_phone', 'capacity', 'state', 'starts_on', 'ends_on', 'terms', 'recorded_cost']
        widgets = {'starts_on': forms.DateInput(attrs={'type': 'date'}), 'ends_on': forms.DateInput(attrs={'type': 'date'}), 'terms': forms.Textarea(attrs={'rows': 3})}

    def clean(self):
        data = super().clean()
        if data.get('starts_on') and data.get('ends_on') and data['starts_on'] > data['ends_on']:
            self.add_error('ends_on', 'پایان باید پس از شروع باشد.')
        return data


class ChildForm(forms.ModelForm):
    def __init__(self,*args,country=None,**kwargs):
        super().__init__(*args,**kwargs)
        localize_date_fields(self,country,('birth_date',))
    class Meta:
        model = Child
        fields = ['name', 'birth_date', 'sex']
        widgets = {'birth_date': forms.DateInput(attrs={'type': 'date'})}

    def clean_birth_date(self):
        value = self.cleaned_data['birth_date']
        age = (timezone.localdate() - value).days / 365.2425
        if not 2 <= age < 20:
            raise forms.ValidationError('این طرح ویژهٔ سنین ۲ تا ۱۹ سال است؛ تاریخ تولد را بررسی کنید.')
        return value


class EnrollmentForm(ChildForm):
    parent_name = forms.CharField(label='نام پدر، مادر یا سرپرست قانونی', max_length=140)
    consent = forms.BooleanField(label='سرپرست قانونی هستم؛ با ارزیابی فرزند، نگهداری محرمانهٔ نتیجه و تماس برای هماهنگی این طرح موافقم.')
    adult_opt_in = forms.BooleanField(label='برای سلامت یا تناسب‌اندام خودم مشاوره می‌خواهم و مایل به تماس هستم.', required=False)


class CoordinationForm(forms.ModelForm):
    class Meta:
        model = FamilyEnrollment
        fields = ['status', 'appointment_at', 'adult_outcome', 'staff_note', 'next_follow_up_at', 'contract_amount']
        labels = {'status': 'وضعیت مراجعه', 'appointment_at': 'زمان نوبت؛ تهران (تاریخ میلادی)', 'adult_outcome': 'نتیجهٔ مشاورهٔ والد', 'staff_note': 'یادداشت هماهنگی'}
        widgets = {'appointment_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'), 'next_follow_up_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'), 'staff_note': forms.Textarea(attrs={'rows': 2})}

    def clean(self):
        data = super().clean()
        state = data.get('status')
        if state == 'booked' and data.get('appointment_at'):
            at = data['appointment_at']
            if at <= timezone.now():
                self.add_error('appointment_at', 'نوبت جدید باید در آینده باشد.')
            if timezone.localtime(at).weekday() == 4:
                self.add_error('appointment_at', 'فعلاً برای روز جمعه نوبت‌گیری فعال نیست.')
        if state in ('booked', 'attended') and not data.get('appointment_at'):
            self.add_error('appointment_at', 'زمان نوبت را وارد کنید.')
        if state == 'attended' and data.get('appointment_at') and data['appointment_at'] > timezone.now():
            self.add_error('status', 'زمان مراجعه هنوز نرسیده است.')
        if data.get('adult_outcome') not in ('none', 'declined') and not self.instance.adult_opt_in:
            self.add_error('adult_outcome', 'والد درخواست مشاورهٔ شخصی نداده است.')
        if data.get('contract_amount') and (not self.instance.adult_opt_in or data.get('adult_outcome') != 'treatment'):
            self.add_error('contract_amount', 'مبلغ قرارداد فقط برای والدِ متقاضی با وضعیت شروع درمان ثبت شود.')
        return data


class GrowthForm(forms.ModelForm):
    def __init__(self,*args,country=None,**kwargs):
        super().__init__(*args,**kwargs)
        localize_date_fields(self,country,('measured_on','follow_up_on'))
    class Meta:
        model = GrowthRecord
        fields = ['measured_on', 'height_cm', 'weight_kg', 'interpretation', 'follow_up_on']
        widgets = {'measured_on': forms.DateInput(attrs={'type': 'date'}), 'follow_up_on': forms.DateInput(attrs={'type': 'date'}), 'interpretation': forms.Textarea(attrs={'rows': 4})}

    def clean(self):
        data = super().clean()
        measured = data.get('measured_on')
        if measured and measured > timezone.localdate():
            self.add_error('measured_on', 'تاریخ ارزیابی نمی‌تواند در آینده باشد.')
        if measured and data.get('follow_up_on') and data['follow_up_on'] < measured:
            self.add_error('follow_up_on', 'پیگیری باید پس از ارزیابی باشد.')
        return data
