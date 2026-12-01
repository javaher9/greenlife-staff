"""Short, multilingual reception conversations. Store selections, never chat transcripts."""
import re
import unicodedata
from datetime import timedelta
from urllib.parse import urlencode

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import Branch, Country, TelegramConsultationContext
from .social_consultation import COPY, MARKETS, VIDEO_ID

ALIASES = {
    'istanbul': 'استانبول|استانبل|istanbul',
    'niavaran': 'نیاوران|niavaran|niyavaran',
    'pounak': 'پونک|punak|pounak|poonak',
    'isfahan': 'اصفهان|isfahan|esfahan',
}
INTENTS = {
    'address': 'آدرسش|آدرستون|ادرسشو|نشونیش|کدوم شعبه|چه شعبه|کجا هستین|کجا هستید|locations|near me|address of|subeniz|adresiniz|آدرس|ادرس|نشانی|کجاست|کجای|کجایید|کجاین|کجاس|لوکیشن|شعبه ها|شعبات|مراکزی|where|location|directions|address|branches|adres|nerede|konum|subeler',
    'price': 'قیمتاتون|هزینه ش|هزینش|پولش|چقدره|چقد|prices|pricing|charge|rates|fiyatlar|fiyatlari|ucreti|قیمت|قیمتش|هزینه|هزینش|چنده|چقدر|تومن|تومان|تعرفه|هزینه اش|cost|price|pricing|how much|fees|fiyat|fiyati|ucret|ne kadar',
    'hours': 'ساعت|ساعتی|ساعتهایی|کی باز|چه زمانی باز|تا کی باز|hours|open|close|saat|kacta|acik',
    'phone': 'شماره تماستون|شمارتون چنده|شماره مرکز|شماره مطب|telephone number|شماره تماس|شمارتون|شماره تلفن|تلفن|چطور تماس|phone|telephone|call you|telefon|arayabilirim',
    'booking': 'نوبتی|نوبتتون|بیام مطب|میخوام بیام|بهم زنگ|یکی باهام تماس|reach me|booking a visit|see a doctor|randevusu|نوبت|وقت|رزرو|ویزیت|مشاوره|تماس بگیر|تماس بگیرید|زنگ بزنید|زنگ بزنن|appointment|book|booking|consultation|call me|callback|randevu|danismanlik|beni arayin',
    'services': 'لاغر شم|لاغر بشم|کاهش وزن|وزن کم|تغذیه|برنامه غذایی|چربی موضعی|lose weight|nutrition|beslenme|kilo vermek|خدمات|دستگاه|دستگاهی|لاغری|رژیم|هیپنوتیزم|دابل دیفاین|double define|weight loss|devices|services|diet|zayiflama|cihaz|hizmet|kilo vermek',
    'thanks': 'ممنون|مرسی|متشکرم|thanks|thank you|tesekkur|tesekkurler',
    'greet': 'سلام|درود|hello|hi|hey|good morning|merhaba|selam|gunaydin',
}
# Match reception goals separately from mentions of symptoms.
METHODS = 'لاغر|لاغرم|روش لاغری|روش کارتون|چطوری وزن کم|slimming|lose weight|weight loss|zayiflamak|nasil zayiflat|nasil zayiflarim|kilo vermek'
AREA = 'شکم|شکمم|شکممو|شکمم رو|پهلو|پهلوهام|پهلوهامو|دور کمر|سایز شکم|belly|waist|belly fat|love handles|gobek|gobegim|bel cevrem|karin bolgesi'
OVERALL = 'وزن کلی|وزن کل|کل بدن|اضافه وزن|اضافه وزن دارم|کاهش وزن کلی|overall weight|whole body|genel kilo|tum vucut'
SYMPTOMS = 'درد|دردم|درد میکنه|درد می کنه|درد دارم|دل درد|نفخ|ورم|باردار|pain|hurts|swollen|pregnant|agri|agriyor|hamile'
VISIT = 'توی ویزیت|ویزیت چطوره|ویزیت اول|جلسه اول|ارزیابی|اسکن|first visit|assessment|ilk gorusme|ilk muayene'
FOLLOW_UP = 'چطور|چجوری|چطوری|بله|آره|اره|اولی|توضیح بده|اول توضیح بده|چطوره|بگو|yes|tell me more|how|evet|anlat|nasil'
GUIDE = {
    'fa': {
        'overview': 'در گرین‌لایف اول هدفتان را می‌پرسیم و در ویزیت، پزشک نتیجهٔ آنالیز بدن را با شما بررسی می‌کند. بعد دربارهٔ برنامهٔ غذایی یا روش‌های دیگر متناسب با شرایطتان صحبت می‌کنید. بیشتر می‌خواهید وزنتان کم شود یا سایز ناحیه‌ای مثل شکم و پهلو؟',
        'area': 'متوجه‌ام؛ بیشتر سایز شکم و پهلو برایتان مهم است. در مراجعهٔ اول، بعد از آنالیز بدن، پزشک بررسی می‌کند چه گزینه‌هایی برای هدفتان مناسب است. دوست دارید بدانید ویزیت اول چطور می‌گذرد یا برایتان مسیر گرفتن نوبت را بفرستم؟',
        'overall': 'پس دغدغه‌تان کاهش وزن کلی است. در ویزیت اول دربارهٔ روند وزنتان و عادت‌های غذایی صحبت می‌کنید و پزشک آنالیز بدن را بررسی می‌کند. مایلید مراحل ویزیت را بدانید یا نوبت بخواهید؟',
        'visit': 'در اولین مراجعه، منشی پذیرشتان می‌کند و فرم اولیه را پر می‌کنید. بعد از اسکن و آنالیز بدن، پزشک نتیجه را با شما مرور می‌کند و مشاور مراحل بعدی را توضیح می‌دهد. اگر مایل به مراجعه‌اید، نام شعبهٔ دلخواهتان را بنویسید.',
        'symptom': 'برای سؤال دربارهٔ علائم، بهتر است با پزشک صحبت کنید. اگر می‌خواهید برای ویزیت هماهنگ کنیم، بگویید کدام شعبه برایتان مناسب‌تر است.',
        'locations': 'می‌توانید به این مراکز مراجعه کنید: {cities}. نشانی کدام مرکز را می‌خواهید؟',
    },
    'en': {
        'overview': 'At your first visit we ask about your goals and a physician reviews your body analysis with you. Then you can discuss nutrition and other options suited to you. Are you mainly interested in overall weight loss or a specific area such as your waist?',
        'area': 'It sounds like your waist or belly is your main concern. At the first visit, the doctor reviews your measurements and discusses the options with you. Would you like to know what the visit involves or how to book?',
        'overall': 'So your goal is overall weight loss. At the first visit you can discuss your weight history and eating habits, and the doctor will review your body analysis. Would you like the visit details or help booking?',
        'visit': 'Reception helps you complete an intake form. After the body scan, a physician reviews the results with you, then a consultant explains the next steps. If you would like a visit, tell me your preferred clinic.',
        'symptom': 'A clinician can discuss symptoms with you. If you would like help arranging a visit, which clinic would work for you?',
        'locations': 'The clinics available on our form are {cities}. Which clinic address would you like?',
    },
    'tr': {
        'overview': 'İlk görüşmede hedefinizi konuşuruz. Hekim vücut analizinizi sizinle değerlendirir ve beslenme programı gibi seçenekleri konuşursunuz. Amacınız genel olarak kilo vermek mi, yoksa bel veya karın çevreniz mi sizi daha çok ilgilendiriyor?',
        'area': 'Anladım, özellikle bel veya karın çevrenizle ilgileniyorsunuz. İlk görüşmede hekim ölçümlerinizi değerlendirip seçenekleri sizinle konuşur. İlk görüşmenin nasıl geçtiğini mi, randevu almayı mı anlatayım?',
        'overall': 'Hedefiniz genel olarak kilo vermek. İlk görüşmede kilo geçmişinizi ve beslenme alışkanlıklarınızı konuşabilir, vücut analizinizi hekimle inceleyebilirsiniz. Görüşmenin adımlarını mı öğrenmek istersiniz, randevu mu almak istersiniz?',
        'visit': 'Resepsiyonda ilk görüşme formunu doldurursunuz. Vücut analizinden sonra hekim sonuçları sizinle değerlendirir. Ardından danışman sonraki adımları anlatır. Randevu isterseniz tercih ettiğiniz şubeyi yazabilirsiniz.',
        'symptom': 'Şikâyetlerinizi bir hekimle görüşebilirsiniz. Randevu için hangi şubeyi tercih edersiniz?',
        'locations': 'Formda seçebileceğiniz şubeler: {cities}. Hangisinin adresini öğrenmek istersiniz?',
    },
}

LEXICON = {
    'en': 'i the is my a are weight lose services devices hours open prices clinic address located belly waist whole body assessment nutrition fees for what how can would please need want do you hi hello thanks appointment price address where book english much in branch can cost',
    'tr': 'bir sube subeler subeniz fiyatlar saatlerde saat kacta beslenme cihazlar icin mi istiyorum istiyorum fiyat ne kadar merhaba selam gobek gobegim bolgesi kilo randevu var hangi adres nerede nasil almak turkce musunuz alabilir miyim tesekkurler ucret ulasabilirim',
}
WORDS = {
    'fa': dict(greet='سلام، به گرین‌لایف خوش آمدید. من دستیار پذیرشم. دوست دارید دربارهٔ روش‌های کاهش وزن بدانید، یا برای مراجعه راهنمایی می‌خواهید؟',
               choose='کدام شعبه را در نظر دارید؟ {cities}؟', address='{city} — نشانی ثبت‌شدهٔ مرکز:\n{address}',
               no_address='نشانی دقیق {city} در فهرست پذیرش من ثبت نشده. برای گرفتن لوکیشن می‌توانید درخواست تماس بگذارید.',
               price='تعرفهٔ قطعی {city} را اینجا ندارم. اگر درخواست تماس بگذارید، مشاور می‌تواند هزینهٔ خدمت موردنظرتان را پیش از رزرو بررسی کند.',
               booking='برای {city} می‌توانید از دکمهٔ زیر درخواست تماس بگذارید. شعبه را برایتان انتخاب کرده‌ام. زمان نوبت را همکار پذیرش با شما هماهنگ می‌کند.',
               hours='ساعت پذیرش مراجعانِ {city} را باید خود مرکز تأیید کند. برای هماهنگی روز و ساعت دلخواه می‌توانید درخواست تماس بگذارید.',
               services='دنبال برنامهٔ غذایی هستید یا می‌خواهید دربارهٔ لاغری با دستگاه بدانید؟',
               diet='برای برنامهٔ غذایی می‌توانم شما را به مشاور وصل کنم. کدام شعبه برایتان مناسب است؟',
               device='برای مشاورهٔ دستگاه می‌توانید شعبه‌تان را بگویید تا لینک همان مرکز را بدهم.',
               phone='شمارهٔ تماس مراکز ایران 02134247 است. از خارج ایران می‌توانید با ‎+98 21 34247 تماس بگیرید.',
               thanks='خواهش می‌کنم. اگر دربارهٔ نشانی شعبه یا گرفتن نوبت سؤالی دارید، همین‌جا بنویسید.',
               other='می‌توانید بگویید دقیقاً چه چیزی می‌خواهید بدانید؟ من دربارهٔ نشانی شعبه‌ها، تماس و مراحل نوبت‌گیری راهنمایی می‌کنم. برای سؤال شخصی هم می‌توانید درخواست تماس با مشاور بگذارید.',
               callback='درخواست تماس با مشاور', none='فعلاً شعبه‌ای برای ثبت درخواست در دسترس نیست.'),
    'en': dict(greet="Hello! I’m Green Life’s virtual receptionist. How can I help? Would you like to hear how a weight-management visit works, or arrange a visit?",
               choose='Which clinic works for you: {cities}?', address='{city} — the address on file is:\n{address}',
               no_address="I don’t have a verified street address for {city}. Request a call and reception can share the location.",
               price="I don’t have a confirmed price list for {city}. A consultant can check the fee for the service you want before you book.",
               booking="I’ve selected {city} on the callback form below. Send your request there and reception will contact you to agree on a time.",
               hours="Reception at {city} can confirm visiting hours for your preferred day. Use the callback button to arrange this.",
               services='Are you interested in a nutrition plan or a consultation about device-based weight management?',
               diet='I can help you request a nutrition consultation. Which clinic would you prefer?',
               device='Which clinic would you like to speak to about device-based services?',
               phone='For our clinics in Iran, call 02134247, or +98 21 34247 from abroad.',
               thanks='You’re welcome. Let me know if you need a clinic address or help arranging a visit.',
               other='What would you like to find out? I can look up a clinic address, explain how to book, or help you request a call for a personal question.',
               callback='Request a call', none='No clinics are currently available for a callback request.'),
    'tr': dict(greet='Merhaba! Ben Green Life’ın sanal danışma asistanıyım. Size nasıl yardımcı olabilirim? Kilo yönetimi görüşmesinin nasıl geçtiğini mi öğrenmek istersiniz, yoksa randevu konusunda mı yardımcı olayım?',
               choose='Hangi şubeyi tercih edersiniz: {cities}?', address='{city} için kayıtlı adres:\n{address}',
               no_address='{city} için doğrulanmış bir sokak adresim yok. Aranma talebi bırakırsanız ekip konumu paylaşabilir.',
               price='{city} için elimde güncel bir fiyat listesi yok. Randevu almadan önce ilgilendiğiniz hizmetin ücretini danışmanımızdan öğrenebilirsiniz.',
               booking='Aşağıdaki formda {city} şubesini sizin için seçtim. Talebinizi gönderdiğinizde ekip sizi arayıp randevu saatini birlikte belirleyecek.',
               hours='{city} şubesinin ziyaret saatlerini seçtiğiniz gün için danışma ekibi teyit edebilir. Aşağıdan aranma talebi bırakabilirsiniz.',
               services='Beslenme programı mı, yoksa cihazla kilo yönetimi hakkında bilgi mi almak istersiniz?',
               diet='Beslenme danışmanlığı için hangi şubeyi tercih edersiniz?', device='Cihazlar hakkında hangi şubeyle görüşmek istersiniz?',
               phone='İran’daki kliniklerimize 02134247, yurt dışından ise +98 21 34247 numarasıyla ulaşabilirsiniz.',
               thanks='Rica ederim. Bir şubenin adresini veya randevu sürecini öğrenmek isterseniz buradayım.',
               other='Tam olarak neyi öğrenmek istersiniz? Şube adresini bulabilir, randevu sürecini anlatabilir veya bir danışmanın sizi aramasına yardımcı olabilirim.',
               callback='Beni arayın', none='Şu anda aranma talebi için uygun bir şube bulunmuyor.'),
}


def normalize(text):
    text = text.casefold().translate(str.maketrans({'ي': 'ی', 'ك': 'ک', 'ı': 'i', '\u200c': ' '}))
    text = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return ' '.join(re.findall(r'[^\W_]+', text))


def matches(text, options):
    return any(' ' + normalize(option) + ' ' in ' ' + text + ' ' for option in options.split('|'))


def language_for(text, previous, locale):
    if text in ('english', 'فارسی', 'turkce'):
        return {'english': 'en', 'فارسی': 'fa', 'turkce': 'tr'}[text]
    if re.search('[ا-ی]', text):
        return 'fa'
    tokens = set(text.split())
    scores = {k: len(tokens.intersection(v.split())) for k, v in LEXICON.items()}
    if scores['tr'] != scores['en']:
        return max(scores, key=scores.get)
    return previous or (locale if locale in WORDS else 'en')


def conversation_topic(phrase, previous, branch):
    intent = next((name for name, terms in INTENTS.items() if matches(phrase, terms)), '')
    if matches(phrase, SYMPTOMS):
        return 'symptom'
    if matches(phrase, VISIT):
        return 'visit'
    if intent in ('address', 'price', 'phone', 'hours', 'booking'):
        return intent
    if matches(phrase, AREA):
        return 'area'
    if matches(phrase, OVERALL):
        return 'overall'
    if matches(phrase, METHODS) and not matches(phrase, 'دستگاه|رژیم|تغذیه|diet|device|cihaz|beslenme'):
        return 'overview'
    if previous in ('area', 'overall', 'overview') and matches(phrase, FOLLOW_UP):
        return 'visit'
    if branch and previous in ('visit', 'area', 'overall', 'overview', 'symptom'):
        return 'booking'
    return intent


@transaction.atomic
def answer(chat_id, message_id, text, locale):
    key = salted_hmac('telegram-consultation-context', str(chat_id), algorithm='sha256').hexdigest()
    state, created = TelegramConsultationContext.objects.select_for_update().get_or_create(chat_key=key)
    if message_id and message_id <= state.last_message_id:
        return {}
    command, _, payload = text.partition(' ')
    entry = command.lower() in ('/start', '/consult', '/start@greenlifeclinicsbot', '/consult@greenlifeclinicsbot')
    if entry or (not created and timezone.now() - state.updated_at > timedelta(hours=12)):
        state.language = state.topic = state.clinic = state.video = ''
    if entry and payload.startswith('yt_') and VIDEO_ID.fullmatch(payload[3:]):
        state.video = payload[3:]
    phrase = '' if entry else normalize(text)
    lang = state.language = language_for(phrase, state.language, locale)
    words = WORDS[lang]
    active = set(Country.objects.filter(is_active=True).values_list('code', flat=True))
    cities = {slug: label for (slug, country), label in zip(MARKETS.items(), COPY[lang]['cities']) if country in active}
    branch = next((slug for slug, aliases in ALIASES.items() if matches(phrase, aliases)), '')
    if branch:
        state.clinic = branch
    topic = conversation_topic(phrase, state.topic, branch)
    if branch and topic == 'greet':
        topic = ''
    if not topic and branch:
        topic = state.topic or 'booking'
    if entry or phrase in ('english', 'فارسی', 'turkce'):
        topic = 'greet'
    if topic == 'services' and matches(phrase, 'رژیم|برنامه غذایی|تغذیه|diet|nutrition|beslenme'):
        topic = 'diet'
    if topic == 'services' and matches(phrase, 'دستگاه|دستگاهی|دابل دیفاین|device|devices|double define|cihaz'):
        topic = 'device'
    if not topic and state.topic == 'services':
        if matches(phrase, 'غذایی|تغذیه|nutrition|beslenme'):
            topic = 'diet'
        elif matches(phrase, 'device|cihazla'):
            topic = 'device'
    if topic in ('booking', 'price', 'address', 'hours', 'diet', 'device', 'services', 'area', 'overview', 'overall', 'visit', 'symptom'):
        state.topic = topic
    clinic = cities.get(state.clinic, '')
    label = topic or 'other'
    address = ''
    if not cities:
        label = 'none'
    elif topic == 'address' and not clinic:
        label = 'locations'
    elif topic in ('booking', 'price', 'hours') and not clinic:
        label = 'choose'
    elif topic in ('diet', 'device') and clinic:
        label = 'booking'
    elif topic == 'address':
        address = (Branch.objects.filter(country__code=MARKETS[state.clinic], is_active=True,
                                         name__icontains=ALIASES[state.clinic].split('|')[0])
                   .exclude(address='').values_list('address', flat=True).first() or '').strip()
        label = 'address' if address else 'no_address'
    if message_id:
        state.last_message_id = message_id
    state.save()
    reply = (GUIDE[lang][label] if label in GUIDE[lang] else words[label]).format(city=clinic, cities=('، ' if lang == 'fa' else ', ').join(cities.values()), address=address)
    params = {'lang': lang}
    if clinic:
        params['clinic'] = state.clinic
    if state.video:
        params['v'] = state.video
    route = reverse('youtube_consultation' if state.video else 'telegram_consultation')
    button = {'text': words['callback'], 'url': 'https://app.greenlifeclinics.com' + route + '?' + urlencode(params)}
    result = {'method': 'sendMessage', 'chat_id': chat_id, 'text': reply}
    if cities and (entry or label not in ('overview', 'overall', 'area', 'locations', 'greet', 'thanks', 'choose')):
        result['reply_markup'] = {'inline_keyboard': [[button]]}
    return result
