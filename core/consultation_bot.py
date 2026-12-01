"""Answer private consultation messages through Telegram's webhook response."""
import json
import os
from secrets import compare_digest

from django.conf import settings
from django.utils.crypto import salted_hmac
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .telegram_dialogue import answer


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
    locale = (msg.get('from', {}).get('language_code') or 'fa').lower().split('-')[0]
    reply = answer(msg['chat']['id'], msg.get('message_id', 0), text, locale)
    return JsonResponse(reply) if reply else HttpResponse()
