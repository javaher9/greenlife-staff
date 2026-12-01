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
LEXICON = {
    'en': 'i the is my a are weight lose services devices hours open prices clinic address located nutrition fees for what how can would please need want do you hi hello thanks appointment price address where book english much in branch can cost',
    'tr': 'bir sube subeler subeniz fiyatlar saatlerde saat kacta beslenme cihazlar icin mi istiyorum istiyorum fiyat ne kadar merhaba selam randevu var hangi adres nerede nasil almak turkce musunuz alabilir miyim tesekkurler ucret ulasabilirim',
}
WORDS = {
    'fa': dict(greet='سلام، من دستیار پذیرش گرین‌لایفم. چه کمکی از دستم برمی‌آید؟ مثلاً می‌توانید بپرسید «پونک کجاست؟» یا بگویید «برای نیاوران نوبت می‌خواهم».',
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
    'en': dict(greet="Hello! I’m Green Life’s virtual receptionist. How can I help? You can ask where a clinic is or tell me which branch you’d like to visit.",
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
    'tr': dict(greet='Merhaba! Ben Green Life’ın sanal danışma asistanıyım. Size nasıl yardımcı olabilirim? Bir şubenin adresini sorabilir veya hangi şubeden randevu almak istediğinizi yazabilirsiniz.',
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
    topic = next((name for name, terms in INTENTS.items() if matches(phrase, terms)), '')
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
    if topic in ('booking', 'price', 'address', 'hours', 'diet', 'device', 'services'):
        state.topic = topic
    clinic = cities.get(state.clinic, '')
    label = topic or 'other'
    address = ''
    if not cities:
        label = 'none'
    elif topic in ('booking', 'price', 'address', 'hours') and not clinic:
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
    reply = words[label].format(city=clinic, cities=('، ' if lang == 'fa' else ', ').join(cities.values()), address=address)
    params = {'lang': lang}
    if clinic:
        params['clinic'] = state.clinic
    if state.video:
        params['v'] = state.video
    route = reverse('youtube_consultation' if state.video else 'telegram_consultation')
    button = {'text': words['callback'], 'url': 'https://app.greenlifeclinics.com' + route + '?' + urlencode(params)}
    result = {'method': 'sendMessage', 'chat_id': chat_id, 'text': reply}
    if cities:
        result['reply_markup'] = {'inline_keyboard': [[button]]}
    return result
