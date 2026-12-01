"""Turn explicit callback requests from a verified Instagram webhook into Staff leads."""
import hashlib
import re
from datetime import datetime, timedelta, timezone as dt_timezone

from django.db import transaction
from django.utils import timezone

from .instagram_views import INSTAGRAM_PAGE_SOURCES, _instagram_source_profile
from .lead_ingest_views import _normalize_valid_lead_phone
from .lead_routing import assign_social_lead
from .models import DuplicateLeadError, InstagramWebhookEvent, ReferralLead

# Require a complete, affirmative request with a single contact number. General
# messages, quoted speech, opt-outs and ambiguous phone numbers stay in the inbox.
_PHONE = re.compile(r"(?<!\w)\+?\d(?:[ ()-]?\d){9,14}(?!\w)")
_REQUEST = re.compile(
    r"(?:سلام |hi |hello |merhaba )?(?:لطفا |please |lütfen )?"
    r"(?:برای مشاوره )?"
    r"(?:(?:با من )?تماس بگیر(?:ید|ین)?|بهم زنگ بزن(?:ید|ین)?|درخواست تماس دارم|"
    r"call me(?: back)?|beni arayın)"
    r"(?: لطفا| please| lütfen)?"
)
_TRANSLATION = str.maketrans("يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")


def callback_phone(text):
    if not isinstance(text, str):
        return ''
    text = text.translate(_TRANSLATION).replace('ً', '').replace('\u200c', ' ').casefold()
    numbers = _PHONE.findall(text)
    if len(numbers) != 1:
        return ''
    request = _PHONE.sub(' ', text).replace('شماره من', ' ').replace('شماره تماس من', ' ')
    request = ' '.join(re.sub('[،,.!:\\-]', ' ', request).split())
    if not _REQUEST.fullmatch(request):
        return ''
    phone = _normalize_valid_lead_phone(numbers[0])
    return '' if phone.startswith('+0') else phone


def dm_proof_key(account_id):
    return hashlib.sha256(f'instagram-inbound:{account_id}'.encode()).hexdigest()


def _inbound_messages(payload, account_id):
    if payload.get('object') != 'instagram' or not isinstance(payload.get('entry'), list):
        return
    for entry in payload['entry']:
        if not isinstance(entry, dict) or str(entry.get('id', '')) != account_id:
            continue
        messages = entry.get('messaging')
        if not isinstance(messages, list):
            continue
        for item in messages:
            if not isinstance(item, dict):
                continue
            recipient, sender, message = (item.get(key) for key in ('recipient', 'sender', 'message'))
            if not all(isinstance(value, dict) for value in (recipient, sender, message)):
                continue
            if str(recipient.get('id', '')) != account_id or not sender.get('id') or str(sender['id']) == account_id:
                continue
            mid = message.get('mid')
            if not isinstance(mid, str) or not mid or message.get('is_echo') or message.get('is_deleted'):
                continue
            if message.get('text') or message.get('attachments'):
                yield message, item.get('timestamp')


def _message_time(timestamp, now):
    if not isinstance(timestamp, int) or not 0 < timestamp <= (now + timedelta(minutes=5)).timestamp() * 1000:
        return None
    return min(datetime.fromtimestamp(timestamp / 1000, tz=dt_timezone.utc), now)


def _record_inbound_proof(account_id, seen_at):
    key = dm_proof_key(account_id)
    proof, _ = InstagramWebhookEvent.objects.get_or_create(
        event_hash=key, defaults={'payload': {}, 'processed_at': seen_at, 'status': 'processed'})
    InstagramWebhookEvent.objects.filter(pk=proof.pk, processed_at__lt=seen_at).update(processed_at=seen_at)


@transaction.atomic
def process_dm_delivery(event, config):
    event = InstagramWebhookEvent.objects.select_for_update().get(pk=event.pk)
    if event.status in ('processed', 'ignored'):
        return
    page = next((slug for slug, username in INSTAGRAM_PAGE_SOURCES.items()
                 if username.casefold() == config.username.lstrip('@').casefold()), '')
    processed = False
    newest = None
    now = timezone.now()
    if config.is_enabled and config.is_configured and config.instagram_user_id and page:
        for message, timestamp in _inbound_messages(event.payload, config.instagram_user_id):
            seen_at = _message_time(timestamp, now)
            if seen_at and (newest is None or seen_at > newest):
                newest = seen_at
            mid = message['mid']
            phone = callback_phone(message.get('text'))
            if not phone:
                continue
            # Meta can deliver one message in different envelopes and beyond
            # the CRM duplicate window. Claim its stable ID in the same transaction.
            digest = hashlib.sha256(f'instagram-dm:{config.instagram_user_id}:{mid}'.encode()).hexdigest()
            _, fresh = InstagramWebhookEvent.objects.get_or_create(
                event_hash=digest, defaults={'payload': {}, 'status': 'processed', 'processed_at': timezone.now()})
            if not fresh:
                continue
            lead = ReferralLead(
                referrer=_instagram_source_profile(), full_name='درخواست تماس از دایرکت',
                phone=phone, interested_service='درخواست تماس', status='new', source='link',
                notes=f'دایرکت اینستاگرام | [channel:instagram] [instagram_page:{page}]',
                source_url=f'https://www.instagram.com/{INSTAGRAM_PAGE_SOURCES[page]}/',
            )
            lead.skip_new_lead_sms = True
            try:
                lead.save()
            except DuplicateLeadError:
                continue
            assign_social_lead(lead)
            processed = True
    if newest:
        _record_inbound_proof(config.instagram_user_id, newest)
    event.status = 'processed' if processed or newest else 'ignored'
    event.processed_at = timezone.now()
    event.save(update_fields=['status', 'processed_at'])
