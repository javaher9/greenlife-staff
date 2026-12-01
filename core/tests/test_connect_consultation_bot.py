from io import BytesIO, StringIO
from socket import gaierror
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.core.management import call_command, CommandError
from django.test import SimpleTestCase

TARGET = 'core.management.commands.connect_consultation_bot'
TOKEN = '888:example-test-token'


class ConnectionDiagnosticsTests(SimpleTestCase):
    def call(self, *, problem=None, token=TOKEN):
        with (patch.dict('os.environ', TELEGRAM_BOT_TOKEN=''),
              patch(TARGET + '.getpass.getpass', return_value=token),
              patch(TARGET + '.webhook_secret', return_value='fixture'),
              patch(TARGET + '.urlopen', side_effect=problem) as request,
              self.assertRaises(CommandError) as raised):
            call_command('connect_consultation_bot', stdout=StringIO())
        self.assertNotIn(TOKEN, str(raised.exception))
        return str(raised.exception), request

    def test_network_errors_are_distinct_from_rejected_credentials(self):
        for cause, label in [(gaierror(), 'DNS'), (TimeoutError(), 'timed out')]:
            with self.subTest(label=label):
                message, request = self.call(problem=URLError(cause))
                self.assertIn(label, message)
                self.assertEqual(request.call_count, 1)

    def test_api_and_proxy_errors(self):
        for body, authorized_error in [(b'{"ok":false,"error_code":401}', True), (b'gateway error', False)]:
            problem = HTTPError('https://example.invalid/' + TOKEN, 401, '', {}, BytesIO(body))
            message, _ = self.call(problem=problem, token=' ' + TOKEN + '\n')
            self.assertIn('401', message)
            self.assertEqual('rejected the bot token' in message, authorized_error)

    def test_incomplete_paste_stays_local(self):
        message, request = self.call(token='@Greenlifeclinicsbot')
        self.assertIn('format', message)
        request.assert_not_called()
