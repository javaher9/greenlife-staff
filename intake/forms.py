from django import forms


LIMITED_CHOICES = {
    'conditions': ['دیابت', 'کم‌کاری تیروئید', 'پرکاری تیروئید', 'فشار خون', 'بیماری قلبی',
                   'تشنج', 'بیماری کبد یا کلیه', 'زخم معده', 'مشکلات معده و گوارش', 'ریزش موی شدید',
                   'سابقه لخته خون در پا یا ریه (DVT/PE)', 'جراحی مهم', 'سایر'],
    'safety_flags': ['بارداری', 'شیردهی', 'ضربان‌ساز قلب', 'سابقه واکنش شدید به درمان', 'سایر'],
}


def select(label, choices):
    return forms.ChoiceField(label=label, choices=[('', 'انتخاب کنید'), *((v, v) for v in choices)])


def checkboxes(label, choices, required=False):
    return forms.MultipleChoiceField(
        label=label, choices=[(v, v) for v in choices], required=required,
        widget=forms.CheckboxSelectMultiple,
    )


def note(label):
    return forms.CharField(label=label, max_length=1000, required=False, widget=forms.Textarea(attrs={'rows': 2}))


def status(label):
    return forms.BooleanField(label=label, required=False, widget=forms.CheckboxInput(attrs={'value': 'yes'}))


class WeightField(forms.DecimalField):
    def __init__(self, label):
        super().__init__(label=label, min_value=20, max_value=350,
                         widget=forms.TextInput(attrs={'inputmode': 'decimal', 'dir': 'ltr', 'maxlength': 8}))

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace('٫', '.').replace(',', '.')
        return super().to_python(value)


class ConfirmationInput(forms.CheckboxInput):
    def value_from_datadict(self, data, files, name):
        return data.get(name) == 'on'


class ScreeningForm(forms.Form):
    conditions = checkboxes('کدام بیماری‌ها یا جراحی‌ها را در سابقهٔ خود داشته‌اید؟', LIMITED_CHOICES['conditions'])
    safety_flags = checkboxes('کدام‌یک از این موارد دربارهٔ شما صدق می‌کند؟', LIMITED_CHOICES['safety_flags'])
    medications = note('نام داروهای مصرفی')
    allergies = note('حساسیت‌های دارویی، غذایی یا موارد مهم دیگر')
    comments = note('توضیحات دیگر (اختیاری)')
    screening_confirmed = forms.BooleanField(label='سوابق بیماری و موارد ایمنی را بررسی کردم.', widget=ConfirmationInput)
    consent = forms.BooleanField(label='با ثبت این اطلاعات برای بررسی توسط تیم درمانی مجاز گرین‌لایف موافقم.',
                                 help_text='این تأیید جایگزین رضایت درمان نیست.', widget=ConfirmationInput)
    dependencies = {}

    def sections(self):
        for title, image, alt, names in self.layout:
            fields = []
            for name in names.split():
                controller, value = self.dependencies.get(name, ('', ''))
                fields.append({'field': self[name], 'controller': controller, 'when': value})
            yield {'title': title, 'image': image, 'alt': alt, 'fields': fields}

    def common_answers(self):
        data = self.cleaned_data
        return {**{name: data[name] for name in ('conditions', 'safety_flags', 'medications', 'allergies', 'comments')},
                'required_screening_complete': True}


class GeneralIntakeForm(ScreeningForm):
    reasons = checkboxes('برای چه خدمتی مراجعه می‌کنید؟',
                         ('کاهش وزن', 'کاهش سایز', 'افزایش وزن', 'خدمات پوستی'), required=True)
    layout = (
        ('علت مراجعه', '', '', 'reasons'),
        ('سوابق بیماری و جراحی', '', '', 'conditions'),
        ('موارد مهم ایمنی', '', '', 'safety_flags screening_confirmed'),
        ('داروها و حساسیت‌ها', '', '', 'medications allergies comments'),
        ('تأیید و ثبت فرم', '', '', 'consent'),
    )

    def answers(self):
        return {**self.common_answers(), 'reasons': self.cleaned_data['reasons']}


class WeightIntakeForm(ScreeningForm):
    goal = select('هدف اصلی شما چیست؟', ('کاهش وزن', 'کاهش سایز', 'کاهش وزن و سایز'))
    body_area = select('کدام ناحیهٔ بدن برایتان مهم‌تر است؟', ('شکم و پهلو', 'ران و باسن', 'بازو', 'تمام بدن', 'سایر'))
    body_area_other = forms.CharField(label='ناحیهٔ مورد نظر', max_length=150, required=False)
    conditions_none = status('هیچ‌کدام از موارد بالا را نداشته‌ام')
    conditions_unknown = status('دربارهٔ سوابق بیماری مطمئن نیستم')
    surgery_type = forms.CharField(label='چه عمل جراحی داشته‌اید؟', max_length=250, required=False)
    surgery_when = forms.CharField(label='حدوداً چه زمانی عمل کرده‌اید؟', max_length=120, required=False)
    conditions_other = forms.CharField(label='بیماری دیگر را توضیح دهید', max_length=250, required=False)
    medication_status = select('در حال حاضر دارو مصرف می‌کنید؟', ('خیر', 'بله', 'اطلاع ندارم'))
    allergy_status = select('حساسیت دارویی یا غذایی دارید؟', ('خیر', 'بله', 'اطلاع ندارم'))
    safety_none = status('هیچ‌کدام از این شرایط را ندارم')
    safety_unknown = status('دربارهٔ این شرایط مطمئن نیستم')
    safety_other = forms.CharField(label='شرایط دیگر را توضیح دهید', max_length=250, required=False)
    appetite = select('اشتهای شما چگونه است؟', ('کم', 'معمولی', 'زیاد'))
    eating_habits = checkboxes('کدام عادت‌های غذایی را دارید؟',
                               ('ریزه‌خواری', 'شیرینی و کیک و قند', 'فست‌فود', 'غذاهای چرب و سرخ‌کردنی',
                                'پرخوری', 'هیچ‌کدام'), required=True)
    activity = select('میزان فعالیت بدنی شما چقدر است؟', ('کم', 'متوسط', 'زیاد'))
    sleep = select('وضعیت خواب شما چگونه است؟', ('کمتر از ۶ ساعت', '۶ تا ۸ ساعت', 'بیشتر از ۸ ساعت', 'نامنظم'))
    mental_state = select('حال روحی خود را چگونه توصیف می‌کنید؟',
                          ('حال روحی خوب', 'گاهی اضطراب یا غمگینی', 'غمگینی یا بی‌انگیزگی بیشتر روزها',
                           'ترجیح می‌دهم با پزشک مطرح کنم'))
    hopelessness = select('آیا نسبت به آینده احساس ناامیدی داشته‌اید؟', ('خیر', 'گاهی', 'بیشتر روزها', 'ترجیح می‌دهم پاسخ ندهم'))
    previous_treatments = select('قبلاً چه روشی برای کاهش وزن استفاده کرده‌اید؟',
                                 ('خیر', 'رژیم غذایی', 'دارو', 'دستگاه لاغری', 'جراحی', 'چند روش'))
    current_weight = WeightField('وزن فعلی (کیلوگرم)')
    target_weight = WeightField('وزن هدف (کیلوگرم)')
    target_weight.help_text = 'وزن هدف برای گفت‌وگو با پزشک ثبت می‌شود و نیازمند ارزیابی تخصصی است.'
    motivation = select('انگیزهٔ اصلی شما چیست؟', ('سلامتی', 'تناسب اندام و زیبایی', 'افزایش انرژی و تحرک', 'سایر'))
    motivation_other = forms.CharField(label='انگیزهٔ خود را بنویسید', max_length=250, required=False)
    layout = (
        ('هدف مراجعه', 'welcome-v3', 'مراجعه‌کننده با لباس سبز در باغ', 'goal body_area body_area_other'),
        ('سوابق بیماری و جراحی', 'history', 'گفت‌وگو دربارهٔ سوابق پزشکی',
         'conditions conditions_none conditions_unknown surgery_type surgery_when conditions_other'),
        ('داروها و حساسیت‌ها', 'medications', 'داروها در کنار یک لیوان آب',
         'medication_status medications allergy_status allergies'),
        ('شرایط پزشکی و ایمنی', 'safety', 'بررسی شرایط پزشکی همراه پزشک',
         'safety_flags safety_none safety_unknown safety_other screening_confirmed'),
        ('عادت‌های غذایی', 'food', 'آماده‌کردن سالاد تازه', 'appetite eating_habits'),
        ('تحرک و خواب', 'walking', 'پیاده‌روی در پارک', 'activity sleep'),
        ('حال روحی', 'meditation', 'تمرین آرامش', 'mental_state hopelessness'),
        ('سابقه و هدف کاهش وزن', 'goals', 'یادداشت اهداف سلامتی',
         'previous_treatments current_weight target_weight motivation motivation_other consent'),
    )
    dependencies = {
        'body_area_other': ('body_area', 'سایر'), 'surgery_type': ('conditions', 'جراحی مهم'),
        'surgery_when': ('conditions', 'جراحی مهم'), 'conditions_other': ('conditions', 'سایر'),
        'medications': ('medication_status', 'بله'), 'allergies': ('allergy_status', 'بله'),
        'safety_other': ('safety_flags', 'سایر'), 'motivation_other': ('motivation', 'سایر'),
    }

    def clean(self):
        data = super().clean()
        for group, none, unknown in (('conditions', 'conditions_none', 'conditions_unknown'),
                                     ('safety_flags', 'safety_none', 'safety_unknown')):
            if sum(map(bool, (data.get(group), data.get(none), data.get(unknown)))) != 1:
                self.add_error(group, 'یک یا چند مورد، یا یکی از دو گزینهٔ انتهای فهرست را انتخاب کنید.')
        habits = data.get('eating_habits', [])
        if 'هیچ‌کدام' in habits and len(habits) != 1:
            self.add_error('eating_habits', '«هیچ‌کدام» را به‌تنهایی انتخاب کنید.')
        for name, (parent, trigger) in self.dependencies.items():
            selection = data.get(parent)
            active = trigger in selection if isinstance(selection, list) else selection == trigger
            if active and not data.get(name) and not self.has_error(name):
                self.add_error(name, 'لطفاً این توضیح را وارد کنید.')
            elif not active:
                data[name] = ''
        return data

    def answers(self):
        data = self.cleaned_data
        answers = self.common_answers()
        for name in ('goal', 'body_area', 'medication_status', 'allergy_status', 'appetite', 'eating_habits',
                     'activity', 'sleep', 'mental_state', 'hopelessness', 'previous_treatments', 'motivation',
                     'body_area_other', 'surgery_type', 'surgery_when', 'conditions_other', 'safety_other', 'motivation_other'):
            answers[name] = data[name]
        for field, state in (('medications', 'medication_status'), ('allergies', 'allergy_status')):
            answers[field] = data[field] if data[state] == 'بله' else data[state]
        return {
            **answers, 'reasons': [data['goal']], 'current_weight': float(data['current_weight']),
            'target_weight': float(data['target_weight']), 'form_version': 'weight-loss-v2',
            'conditions_status': 'نامشخص' if data['conditions_unknown'] else ('ندارد' if data['conditions_none'] else 'ثبت شده'),
            'safety_status': 'نامشخص' if data['safety_unknown'] else ('ندارد' if data['safety_none'] else 'ثبت شده'),
        }
