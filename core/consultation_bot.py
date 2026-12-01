"""Respond to private /start and /consult events through Telegram's webhook response."""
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
    command, _, payload = str(msg.get('text', '')).strip().partition(' ')
    if command.lower() not in ('/start', '/consult', '/start@greenlifeclinicsbot', '/consult@greenlifeclinicsbot'):
        return HttpResponse()
    video = payload.removeprefix('yt_') if payload.startswith('yt_') else ''
    is_youtube = bool(VIDEO_ID.fullmatch(video))
    route = reverse('youtube_consultation' if is_youtube else 'telegram_consultation')
    endpoint = 'https://app.greenlifeclinics.com' + route
    keyboard = [[{'text': label, 'url': endpoint + '?' + urlencode(
        {'lang': code, **({'v': video} if is_youtube else {})})}] for code, label in LANGUAGES.items()]
    return JsonResponse({'method': 'sendMessage', 'chat_id': msg['chat']['id'],
                         'text': 'Choose your consultation language.\nGörüşme dilinizi seçin.\nزبان مشاوره را انتخاب کنید.',
                         'reply_markup': {'inline_keyboard': keyboard}})
