import getpass
import os
import json
from urllib.request import Request, urlopen
from django.core.management.base import BaseCommand, CommandError

from core.consultation_bot import webhook_secret


class Command(BaseCommand):
    help = 'Connect the Green Life consultation bot to Staff. Retains queued updates and refuses to replace another webhook.'

    def handle(self, *args, **options):
        secret = webhook_secret()
        if not secret:
            raise CommandError('Configure TELEGRAM_CONSULTATION_WEBHOOK_SECRET or a strong production SECRET_KEY.')
        token = os.environ.get('TELEGRAM_BOT_TOKEN') or getpass.getpass('Greenlifeclinicsbot token: ')
        endpoint = 'https://app.greenlifeclinics.com/integrations/telegram/consultation/'

        def api(method, **data):
            try:
                request = Request(f'https://api.telegram.org/bot{token}/{method}', data=json.dumps(data).encode(),
                                  headers={'Content-Type': 'application/json'})
                with urlopen(request, timeout=12) as response:
                    result = json.load(response)
            except (OSError, ValueError):
                raise CommandError(f'Telegram {method} did not return a usable result.') from None
            if not result.get('ok'):
                raise CommandError(f'Telegram {method} failed.')
            return result['result']

        if api('getMe')['username'].lower() != 'greenlifeclinicsbot':
            raise CommandError('This token belongs to a different bot.')
        current = api('getWebhookInfo')['url']
        if current and current != endpoint:
            raise CommandError('This bot already delivers updates elsewhere; that integration needs a consultation handler.')
        api('setWebhook', url=endpoint, secret_token=secret, allowed_updates=['message'], drop_pending_updates=False)
        if api('getWebhookInfo')['url'] != endpoint:
            raise CommandError('Webhook registration could not be verified.')
        self.stdout.write(self.style.SUCCESS('Consultation webhook configured for @Greenlifeclinicsbot.'))
