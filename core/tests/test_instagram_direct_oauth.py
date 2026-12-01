from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from django.test import RequestFactory, SimpleTestCase

from core import instagram_api_views as api


class InstagramDirectOAuthTests(SimpleTestCase):
    def test_transport_probes_never_send_account_credentials(self):
        def meta_error(url, *, form=None, timeout):
            self.assertIn(url, (api.INSTAGRAM_TOKEN_URL, api.INSTAGRAM_GRAPH_BASE + '/me'))
            self.assertIn(form, ({}, None))
            raise HTTPError(url, 400, 'Bad Request', {}, BytesIO(b'{"error":{"type":"OAuthException"}}'))

        with patch.object(api, '_read_json', side_effect=meta_error) as fetch:
            self.assertEqual(api._available_oauth_route(), 'direct')
            self.assertEqual(fetch.call_count, 2)

    def test_invalid_html_or_blocked_meta_stops_before_login(self):
        with patch.dict('os.environ', {'INSTAGRAM_ENABLE_BRIDGE': ''}):
            with patch.object(api, '_read_json', side_effect=ValueError) as fetch:
                self.assertIsNone(api._available_oauth_route())
                self.assertEqual(fetch.call_count, 1)

    def test_consent_code_is_exchanged_only_once_and_long_token_is_used(self):
        replies = [
            {'data': [{'access_token': 'short', 'user_id': '123'}]},
            {'access_token': 'long', 'expires_in': 5000},
            {'user_id': '123', 'username': 'greenlifeclinics'},
        ]
        data = dict(code='once', app_id='client', app_secret='secret', redirect_uri='https://staff.example/callback')
        with patch.object(api, '_read_json', side_effect=replies) as calls:
            result = api._complete_instagram_oauth(data, 'direct')
        self.assertEqual(result['expires_in'], 5000)
        self.assertEqual(result['access_token'], 'long')
        self.assertEqual(len([c for c in calls.call_args_list if c.args == (api.INSTAGRAM_TOKEN_URL,)]), 1)
        self.assertEqual(calls.call_args_list[0].kwargs['form']['code'], 'once')

    def test_failed_exchange_cannot_fall_back_or_echo_credentials(self):
        factory = RequestFactory()
        user = SimpleNamespace(pk=19, is_authenticated=True)
        original = factory.get('/')
        original.user = user
        state = api._issue_oauth_state(original, route='direct')
        request = factory.get('/callback/', {'state': state, 'code': 'one-time'})
        request.user = user
        with patch.object(api.InstagramIntegrationSettings, 'load') as load_config, \
                patch.object(api, 'decrypt_secret', return_value='test-secret'), \
                patch.object(api, '_read_json', side_effect=ConnectionResetError('test-secret')) as fetch:
            response = api.instagram_oauth_callback(request)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(b'test-secret', response.content)
        self.assertNotIn(b'one-time', response.content)
        self.assertEqual(fetch.call_count, 1)
        load_config.return_value.save.assert_not_called()

    def test_failed_subscription_keeps_valid_token(self):
        config = Mock(app_id='12345', username='greenlifeclinics')
        factory = RequestFactory()
        original = factory.get('/')
        original.user = SimpleNamespace(pk=8, is_authenticated=True)
        state = api._issue_oauth_state(original, route='direct')
        request = factory.get('/callback/', {'state': state, 'code': 'once'})
        request.user = SimpleNamespace(is_authenticated=False)
        result = {'ok': True, 'access_token': 'test-token', 'user_id': '123', 'username': 'Greenlifeclinics',
                  'expires_in': 3600}
        with patch.object(api.InstagramIntegrationSettings, 'load', return_value=config), \
                patch.object(api, 'decrypt_secret', return_value='secret'), \
                patch.object(api, '_complete_instagram_oauth', return_value=result), \
                patch.object(api, 'encrypt_secret', return_value='ciphertext'), \
                patch.object(api, '_read_json', side_effect=ConnectionResetError()) as subscription:
            response = api.instagram_oauth_callback(request)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'test-token', response.content)
        self.assertEqual(config.access_token_cipher, 'ciphertext')
        self.assertEqual(config.username, 'Greenlifeclinics')
        config.save.assert_called_once()
        subscription.assert_called_once_with(api.INSTAGRAM_GRAPH_BASE + '/123/subscribed_apps',
                                            form={'access_token': 'test-token', 'subscribed_fields': 'messages'})
