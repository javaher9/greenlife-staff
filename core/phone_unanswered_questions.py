"""Privacy-minimized capture of generalized business questions only.

The call adapter must first obtain learning consent and rewrite the question in
general terms (not a transcript). This restrictive Persian vocabulary is a
fail-closed second guard; unknown vocabulary, names, digits, contact details,
personal statements and raw/extra fields are never persisted. Expand vocabulary
only through an explicit privacy review. No recording or medical chart is read.
"""
import hashlib
import re
import unicodedata

# A narrowly scoped business/clinic vocabulary. In particular there are no
# personal pronouns, person names, diagnoses, numbers, or addresses.
_SAFE_WORDS = frozenset("""
آیا ایا چه چی چطور چگونه چرا کجا کدام چند چقدر کی زمان مدت ساعت روز هفته ماه
است هست هستند باشد می شود میشه میشود امکان امکانش ممکن دارد دارند دارید
داشتن وجود برای در از به با بدون و یا را رو هم همچنین مورد درباره
مجموعه کلینیک گرین لایف مرکز شعبه شعب تهران اصفهان شهر مراکز نزدیک
تماس تلفن شماره عمومی ارتباط واتساپ پیامک پیام سایت لینک عکس فیلم اطلاعات
دستیار کارشناسی کارشناس همکار مشاور مشاوره پزشک دکتر ویزیت اولیه ارزیابی
وقت نوبت نوبتدهی نوبت دهی برنامه ثبت رزرو تغییر لغو هماهنگی حضوری آنلاین
هزینه قیمت تعرفه مبلغ پرداخت نقدی اقساط قسطی قسط کارت تخفیف بیمه پوشش شرایط
بسته پکیج شامل خدمات جلسه جلسات اول آغاز شروع پایان قبل بعد درمان درمانی
دستگاه دستگاهها دستگاههای روش روشها روشهای جدید قدیمی متنوع پیشرفته تکنولوژی
وزن کاهش لاغری تناسب اندام رژیم غذایی تغذیه برنامه ورزشی ورزش ورزشکاران
نتیجه نتایج اثر تاثیر مدتزمان زمانبندی استاندارد مناسب ایمنی عوارض خطر
جراحی غیرجراحی غیر تهاجمی بی تهاجم بدن سلامتی سلامت ارزیابی اندازه گیری
تفاوت فرق کار استفاده انتخاب توصیه مراجعه مراجعان مشتریان مراجعهکننده
بزرگسالان کودکان بانوان خانمها آقایان خانواده سالمندان مناسبترین بهترین
عملکرد توضیح معرفی تجربه تخصصی سابقه رایگان رایگانه انجام فعال اعتبار
پذیرش پذیرفته قبول دریافت ارسال ارجاع دسترسی ساعات تعطیل تعطیلات روزها
مدل مدلها دستگاهی دستگاههایی دستگاهه روشهایی نوع انواع کیفیت کاربرد نحوه کاربردی
محل مکان مسیر دسترسی پارکینگ آسانسور ساختمان طبقه محله نشانی آدرس شعبهها
مجموعهها مراکزها باز بازه بسته بازگشایی بازدید حرارت سرما رادیوفرکانسی
مرخصی فاصله تعداد پذیرشها امکانات لازم ضروری ممکنه میشه قابل
معمولا تقریبا حدود دقیق مشروط احتمالی فقط تضمین گارانتی تضمینی هستش
کنید کنین میدهید میدین دهید دین میگیرند میگیرید بگیریم گرفته میشود
قابل انتخاب بررسی سنجش هزینهها قیمتها ویزیتها انجامش امکانپذیر دیگر متفاوت
""".split())

# Restrict characters before normalization as normalization can turn unsupported
# characters into apparently acceptable text.
_ARABIC_LETTERS = re.compile(r"^[\u0621-\u063a\u0641-\u064a\u067e\u0686\u0698\u06a9\u06af\u06cc\u064b-\u0652\u200c\s؟?!،,.]+$")
_TRANSLATE = str.maketrans({'ي':'ی','ك':'ک','ى':'ی','ؤ':'و','ئ':'ی','أ':'ا','إ':'ا'})
_DIACRITICS = re.compile(r'[\u064b-\u0652]')
_PUNCT = re.compile(r'[؟?!،,.]')

def normalize(question):
    text = unicodedata.normalize('NFKC', question).translate(_TRANSLATE)
    text = _DIACRITICS.sub('',text).replace('\u200c',' ')
    return ' '.join(_PUNCT.sub(' ',text).split())

def safe_question(question):
    if not isinstance(question,str) or not 5 <= len(question) <= 220:
        raise ValueError('invalid generalized question')
    if not _ARABIC_LETTERS.fullmatch(question):
        raise ValueError('invalid characters')
    canonical=normalize(question)
    if len(canonical)+1>220:
        raise ValueError('generalized question too long')
    words=canonical.split()
    if not 2 <= len(words) <= 24 or any(word not in _SAFE_WORDS for word in words):
        raise ValueError('unsupported or potentially private wording')
    if not any(w in words for w in ('آیا','ایا','چه','چی','چطور','چگونه','چرا','کجا','کدام','چند','چقدر','کی')) and not question.rstrip().endswith(('؟','?')):
        raise ValueError('not a question')
    return canonical+'؟'

def capture_key(assistant,canonical):
    return hashlib.sha256((assistant+'\x00'+normalize(canonical)).encode('utf-8')).hexdigest()
