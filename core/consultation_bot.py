"""Answer private consultation messages through Telegram's webhook response."""
import json
import os
from secrets import compare_digest
from urllib.parse import urlencode

from django.conf import settings
from django.utils.crypto import salted_hmac
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .social_consultation import LANGUAGES, VIDEO_ID


CALLBACK_GUIDE = {
    'fa': 'سلام، به گرین‌لایف خوش آمدید. این پاسخ خودکار است. برای صحبت با مشاور، زبان فرم را از دکمه‌های زیر انتخاب کنید و درخواست تماس را بفرستید. تیم گرین‌لایف با شماره‌ای که در فرم می‌گذارید تماس می‌گیرد.',
    'en': 'Hello from Green Life Clinics. This is an automatic reply. To speak with a consultant, choose a form language below and request a call. Our team will call the number you provide.',
    'tr': 'Green Life Kliniklerine hoş geldiniz. Bu otomatik bir yanıttır. Bir danışmanla görüşmek için aşağıdan form dilini seçip aranma talebi gönderin. Ekibimiz formda verdiğiniz numaradan sizi arayacaktır.',
}


def webhook_secret():
    configured = os.environ.get('TELEGRAM_CONSULTATION_WEBHOOK_SECRET', '')
    if configured:
        return configured
    if settings.DEBUG or not settings.SECRET_KEY or len(settings.SECRET_KEY) < 32:
        return ''
    return salted_hmac('greenlife.consultation-bot.webhook', 'Greenlifeclinicsbot', algorithm='sha256').hexdigest()


@csrf_exempt
@require_POST
def consultation_bot(request):
    secret = webhook_secret()
    supplied = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
    if not secret or not compare_digest(secret.encode(), supplied.encode()):
        return HttpResponse(status=403)
    try:
        event = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        return HttpResponse(status=400)
    msg = event.get('message') if isinstance(event, dict) else None
    if not isinstance(msg, dict) or msg.get('chat', {}).get('type') != 'private':
        return HttpResponse()
    text = (msg.get('text') or '').strip()
    if not text or msg.get('from', {}).get('is_bot'):
        return HttpResponse()
    command, _, payload = text.partition(' ')
    is_entry = command.lower() in ('/start', '/consult', '/start@greenlifeclinicsbot', '/consult@greenlifeclinicsbot')
    video = payload[3:] if is_entry and payload.startswith('yt_') else ''
    language = (msg.get('from', {}).get('language_code') or 'fa').lower().split('-')[0]
    if any('\u0600' <= char <= '\u06ff' for char in text):
        language = 'fa'
    reply = ('Choose your consultation language.\nGörüşme dilinizi seçin.\nزبان مشاوره را انتخاب کنید.'
             if is_entry else CALLBACK_GUIDE.get(language, CALLBACK_GUIDE['en']))
    is_youtube = bool(VIDEO_ID.fullmatch(video))
    route = reverse('youtube_consultation' if is_youtube else 'telegram_consultation')
    endpoint = 'https://app.greenlifeclinics.com' + route
    keyboard = [[{'text': label, 'url': endpoint + '?' + urlencode(
        {'lang': code, **({'v': video} if is_youtube else {})})}] for code, label in LANGUAGES.items()]
    return JsonResponse({'method': 'sendMessage', 'chat_id': msg['chat']['id'],
                         'text': reply,
                         'reply_markup': {'inline_keyboard': keyboard}})
