import json
from unittest.mock import patch
from uuid import uuid4

from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from core.models import ReferralLead
from core.website_story import BODY_LIMIT, PREVIEW_ORIGIN, SOURCE_TITLE


class WebsiteStoryTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.url = reverse('website_story_lead')
        self.payload = {
            'full_name': 'مراجع آزمایشی', 'phone': '۰۹۱۲۱۲۳۴۵۶۷',
            'message': 'متن کامل داستان من', 'idempotency_key': str(uuid4()),
        }
        cache.clear()
        self.addCleanup(cache.clear)

    def send(self, data=None, origin=PREVIEW_ORIGIN):
        return self.client.post(self.url, json.dumps(self.payload if data is None else data),
                                content_type='application/json', HTTP_ORIGIN=origin)

    def test_readiness_and_preflight_never_create_records(self):
        response = self.client.get(self.url, HTTP_ORIGIN=PREVIEW_ORIGIN)
        self.assertEqual(response.json(), {'kind': 'greenlife-story-lead', 'ready': True})
        self.assertEqual(response['Access-Control-Allow-Origin'], PREVIEW_ORIGIN)
        options = self.client.options(self.url, HTTP_ORIGIN=PREVIEW_ORIGIN,
                                      HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST')
        self.assertEqual(options.status_code, 204)
        self.assertIn('POST', options['Access-Control-Allow-Methods'])
        self.assertFalse(ReferralLead.objects.exists())

    @patch('core.website_story._assign_lead')
    def test_stores_and_routes_full_story_with_fixed_provenance(self, assign):
        note = 'ک' * 2500
        self.payload.update(message=note, source='instagram', source_url='https://example.test/')
        response = self.send()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {'ok': True, 'saved': True})
        lead = ReferralLead.objects.get()
        self.assertEqual(lead.phone, '09121234567')
        self.assertEqual(lead.interested_service, SOURCE_TITLE)
        self.assertEqual(lead.notes.splitlines()[-1], note)
        self.assertEqual(lead.source_url, PREVIEW_ORIGIN + '/sketch.html')
        assign.assert_called_once_with(lead, 'website')
        self.assertEqual(self.send().json(), {'ok': True, 'saved': True, 'replayed': True})
        conflict = self.send({**self.payload, 'message': 'یک یادداشت متفاوت'})
        self.assertEqual(conflict.status_code, 409)
        self.assertFalse(conflict.json()['saved'])
        self.assertEqual(ReferralLead.objects.get().notes, lead.notes)
        self.assertEqual(assign.call_count, 1)

    def test_rejects_bad_origin_content_and_invalid_data(self):
        for origin in ('https://unrelated.test', '', 'null'):
            result = self.send(origin=origin)
            self.assertEqual(result.status_code, 403)
            self.assertNotIn('Access-Control-Allow-Origin', result)
        self.assertEqual(self.client.post(self.url, self.payload, HTTP_ORIGIN=PREVIEW_ORIGIN).status_code, 415)
        for override in ({'phone': ''}, {'message': ' '}, {'message': 'م' * 2501},
                         {'message': ['invalid']}, {'message': '\udfff'}, {'website_hp': 'bot'}):
            with self.subTest(fields=list(override)):
                self.assertEqual(self.send({**self.payload, **override}).status_code, 400)
        huge = self.client.post(self.url, b' ' * (BODY_LIMIT + 1), content_type='application/json',
                                HTTP_ORIGIN=PREVIEW_ORIGIN)
        self.assertEqual(huge.status_code, 413)
        self.assertFalse(ReferralLead.objects.exists())

    @patch('core.website_story.MAX_ATTEMPTS', 1)
    def test_invalid_submissions_are_throttled(self):
        self.assertEqual(self.send({}).status_code, 400)
        response = self.send({})
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertFalse(ReferralLead.objects.exists())
