from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.middleware.csrf import _get_new_csrf_string
from openai import APIError

from core.country_workspace import COUNTRY_SCOPE_SESSION_KEY
from core.models import AuditLog, Country, EmployeeProfile


@override_settings(EXECUTIVE_USERNAMES={'test-group-executive'})
class CallCenterGroupAnalysisTests(TestCase):
    def setUp(self):
        self.url = reverse('call_center_group_ai_analysis')
        self.country, _ = Country.objects.get_or_create(code='IR')
        self.owner = self.staff('test-group-executive', 'admin')
        self.manager = self.staff('test-group-manager', 'internal_manager')
        self.env = {
            'OPENAI_API_KEY': 'synthetic',
            'OPENAI_ANALYSIS_MODEL': 'synthetic-model',
            'CALL_CENTER_GROUP_AI_ENABLED': '1',
        }
        self.report = {
            'groups': [
                SimpleNamespace(name='PRIVATE GROUP', guidance='PRIVATE NOTE', pk=135,
                    lead_count=30, contacted_count=12, waiting_count=18, booked_count=2, overdue_count=0),
                SimpleNamespace(name='PRIVATE SMALL GROUP', lead_count=3, contacted_count=3),
            ],
            'workspace_pulse': {'new_leads': 8, 'bookings': 1, 'contacts': 5, 'collected_million': 123456},
        }
        self.builder = self.enterContext(patch('core.call_center_group_analysis_views.build_group_report'))
        self.builder.return_value = self.report
        self.provider = self.enterContext(patch('core.call_center_group_analysis_views.OpenAI'))
        self.provider.return_value.responses.create.return_value = SimpleNamespace(output_text='پاسخ آزمایشی')

    def staff(self, username, role):
        user = get_user_model().objects.create_user(username)
        EmployeeProfile.objects.update_or_create(
            user=user, defaults={'country': self.country, 'is_active': True, 'role': role},
        )
        return user

    def test_permissions_country_post_and_csrf_before_report(self):
        with patch.dict('os.environ', self.env, clear=True):
            self.assertEqual(self.client.post(self.url).status_code, 403)
            self.client.force_login(self.manager)
            self.assertEqual(self.client.post(self.url).status_code, 403)
            self.client.force_login(self.owner)
            self.assertEqual(self.client.get(self.url).status_code, 405)
            session = self.client.session
            session[COUNTRY_SCOPE_SESSION_KEY] = 'ALL'
            session.save()
            self.assertEqual(self.client.post(self.url).status_code, 403)
            strict = Client(enforce_csrf_checks=True)
            strict.force_login(self.owner)
            # Staff's CSRF failure view redirects safely to a fresh GET, without executing the POST.
            group_page = reverse('call_center_group_create')
            rejected = strict.post(self.url, HTTP_REFERER=group_page)
            self.assertRedirects(rejected, group_page, fetch_redirect_response=False)
            self.assertEqual(rejected['Cache-Control'], 'no-store')
            self.assertFalse(AuditLog.objects.filter(action='group_ai_attempt').exists())
            self.builder.assert_not_called()
            self.provider.assert_not_called()
            csrf = _get_new_csrf_string()
            strict.cookies[settings.CSRF_COOKIE_NAME] = csrf
            with patch.dict('os.environ', {'CALL_CENTER_GROUP_AI_ENABLED': '0'}):
                self.assertEqual(strict.post(self.url, HTTP_X_CSRFTOKEN=csrf).json()['status'], 'not_configured')

    def test_only_approved_aggregate_goes_out_and_second_click_is_throttled(self):
        self.client.force_login(self.owner)
        with patch.dict('os.environ', self.env, clear=True):
            result = self.client.post(self.url, {'prompt': 'UNTRUSTED EXTERNAL PROMPT'}, content_type='application/json')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['analysis'], 'پاسخ آزمایشی')
            self.assertEqual(self.client.post(self.url).json()['status'], 'rate_limited')
        self.builder.assert_called_with(show_collections=False, iran_only=True)
        self.provider.assert_called_once_with(api_key='synthetic', timeout=20, max_retries=0)
        request = self.provider.return_value.responses.create
        request.assert_called_once()
        self.assertFalse(request.call_args.kwargs['store'])
        self.assertEqual(request.call_args.kwargs['max_output_tokens'], 450)
        prompt = request.call_args.kwargs['input']
        for forbidden in ('PRIVATE', 'EXTERNAL PROMPT', '123456', '135', 'collected_million'):
            self.assertNotIn(forbidden, prompt)
        self.assertIn('"booked_count": null', prompt)
        self.assertIn('"overdue_count": 0', prompt)
        self.assertNotIn('"display_position": 2', prompt)
        self.assertEqual(AuditLog.objects.filter(action='group_ai_attempt').count(), 1)

    def test_missing_setup_no_call_and_insufficient_credit_is_not_generic_rate_limit(self):
        self.client.force_login(self.owner)
        with patch.dict('os.environ', {}, clear=True):
            self.assertEqual(self.client.post(self.url).json()['status'], 'not_configured')
        self.builder.assert_not_called()
        self.provider.assert_not_called()
        error = APIError('provider details not for browser', request=None, body={'code': 'insufficient_quota'})
        self.provider.return_value.responses.create.side_effect = error
        with patch.dict('os.environ', self.env, clear=True):
            response = self.client.post(self.url)
        self.assertEqual(response.status_code, 402)
        self.assertEqual(response.json()['status'], 'insufficient_credit')
        self.assertNotContains(response, 'provider details', status_code=402)
