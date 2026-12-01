import getpass
import json
import os
import re
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from django.core.management.base import BaseCommand, CommandError

from core.consultation_bot import webhook_secret


class Command(BaseCommand):
    help = 'Connect the Green Life consultation bot to Staff. Retains queued updates and refuses to replace another webhook.'

    def handle(self, *args, **options):
        secret = webhook_secret()
        if not secret:
            raise CommandError('Configure TELEGRAM_CONSULTATION_WEBHOOK_SECRET or a strong production SECRET_KEY.')
        token = (os.environ.get('TELEGRAM_BOT_TOKEN') or getpass.getpass('Greenlifeclinicsbot token: ')).strip()
        if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+', token):
            raise CommandError('Token format is invalid. Copy the full BotFather API Token.')

        endpoint = 'https://app.greenlifeclinics.com/integrations/telegram/consultation/'

        def api(method, **data):
            request = Request(f'https://api.telegram.org/bot{token}/{method}', data=json.dumps(data).encode(),
                              headers={'Content-Type': 'application/json'})
            try:
                with urlopen(request, timeout=12) as response:
                    result = json.load(response)
            except HTTPError as exc:
                # Never display the request URL or a proxy's response body: either may contain credentials.
                try:
                    error = json.loads(exc.read(4096))
                except (ValueError, OSError):
                    error = None
                if (method == 'getMe' and exc.code in (401, 404) and isinstance(error, dict)
                        and error.get('ok') is False and error.get('error_code') == exc.code):
                    raise CommandError(f'Telegram rejected the bot token (HTTP {exc.code}). Check the BotFather token.') from None
                raise CommandError(f'Telegram {method}: HTTP {exc.code}.') from None
            except OSError as exc:
                reason = exc.reason if isinstance(exc, URLError) else exc
                if isinstance(reason, socket.gaierror):
                    issue = 'DNS lookup failed'
                elif isinstance(reason, TimeoutError):
                    issue = 'connection timed out'
                elif isinstance(reason, ssl.SSLError):
                    issue = 'TLS handshake failed'
                else:
                    issue = 'network connection failed'
                raise CommandError(f'Telegram {method}: {issue} reaching api.telegram.org from Staff.') from None
            except ValueError:
                raise CommandError(f'Telegram {method}: received an invalid JSON response.') from None
            if not isinstance(result, dict) or not result.get('ok') or 'result' not in result:
                raise CommandError(f'Telegram {method}: unexpected API response.')
            return result['result']

        bot = api('getMe')
        if not isinstance(bot, dict) or str(bot.get('username', '')).lower() != 'greenlifeclinicsbot':
            raise CommandError('This token does not identify @Greenlifeclinicsbot.')
        current = api('getWebhookInfo')['url']
        if current and current != endpoint:
            raise CommandError('This bot already delivers updates elsewhere; that integration needs a consultation handler.')
        api('setWebhook', url=endpoint, secret_token=secret, allowed_updates=['message'], drop_pending_updates=False)
        if api('getWebhookInfo')['url'] != endpoint:
            raise CommandError('Webhook registration could not be verified.')
        self.stdout.write(self.style.SUCCESS('Consultation webhook configured for @Greenlifeclinicsbot.'))
