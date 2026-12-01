import json
from unittest.mock import patch

from django.test import Client, TestCase
from django.urls import reverse

from core.animated_channel_details import detail
from core.lead_routing import _pending_destination
from core.models import Country, ReferralLead
from django.utils import timezone


class SocialConsultationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        for code in ('IR', 'TR'):
            Country.objects.get_or_create(code=code)

    def setUp(self):
        self.url = reverse('youtube_consultation') + '?v=PURjsP4zqs4&lang=tr'
        self.data = dict(full_name='Test Visitor', phone='+90 555 000 0001', clinic='istanbul',
                         preferred_language='en', consent='on')

    def test_language_and_video_persist_on_switch(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'Danışmanlık talebi')
        self.assertContains(response, 'lang=en&amp;v=PURjsP4zqs4')
        response = self.client.get(reverse('youtube_consultation'), HTTP_ACCEPT_LANGUAGE='tr-TR,en;q=0.5')
        self.assertContains(response, 'Danışmanlık talebi')
        self.assertContains(self.client.get(reverse('telegram_consultation') + '?lang=fa'), 'dir="rtl"')

    def test_lead_attribution_country_and_deduplication(self):
        for unused in range(2):
            self.assertContains(self.client.post(self.url, self.data), 'Talebiniz için teşekkürler')
        lead = ReferralLead.objects.get()
        self.assertEqual((lead.phone, lead.preferred_language, lead.country.code, lead.status),
                         ('+905550000001', 'en', 'TR', 'new'))
        self.assertIn('استانبول', lead.notes)
        self.assertEqual(lead.source_url, 'https://www.youtube.com/watch?v=PURjsP4zqs4')
        self.assertEqual(lead.referrer.referral_code, 'GLYOUTUBE')
        self.assertEqual(detail('یوتیوب', ReferralLead.objects.all(), timezone.localtime())['crm']['new'], 1)
        self.assertEqual(detail('تلگرام', ReferralLead.objects.all(), timezone.localtime())['crm']['new'], 0)

    def test_domestic_destination_regardless_of_call_language(self):
        self.client.post(self.url, dict(self.data, clinic='pounak', preferred_language='tr', phone='۰۹۱۲۳۴۵۶۷۸۹'))
        lead = ReferralLead.objects.get()
        self.assertEqual((lead.phone, lead.country.code), ('09123456789', 'IR'))
        self.assertEqual(_pending_destination(lead), ('وب سایت', 'لید جدید یوتیوب'))

    def test_contact_requires_consent_valid_number_active_market(self):
        for values in ({'consent': ''}, {'phone': 'wrong'}, {'clinic': 'invented'}, {'preferred_language': 'xx'}):
            self.client.post(self.url, dict(self.data, **values))
        Country.objects.filter(code='TR').update(is_active=False)
        self.client.post(self.url, self.data)
        self.assertFalse(ReferralLead.objects.exists())
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url, self.data).status_code, 403)

    def test_external_numbers_and_telegram_source(self):
        self.client.post(reverse('telegram_consultation'), dict(self.data, phone='003548765432'))
        lead = ReferralLead.objects.get()
        self.assertEqual((lead.phone, lead.referrer.referral_code), ('+3548765432', 'GLTELEGRAM'))
        self.assertEqual(detail('تلگرام', ReferralLead.objects.all(), timezone.localtime())['crm']['new'], 1)

    @patch.dict('os.environ', TELEGRAM_CONSULTATION_WEBHOOK_SECRET='testonly')
    def test_bot_links_keep_attribution(self):
        endpoint = reverse('telegram_consultation_webhook')
        msg = {'message': {'text': '/start yt_PURjsP4zqs4', 'chat': {'type': 'private', 'id': 12}}}
        self.assertEqual(self.client.post(endpoint, msg, content_type='application/json').status_code, 403)
        def post():
            return self.client.post(endpoint, json.dumps(msg), content_type='application/json',
                                    HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='testonly')
        self.assertIn('/youtube/consult/?lang=tr&v=PURjsP4zqs4', post().json()['reply_markup']['inline_keyboard'][1][0]['url'])
        msg['message']['text'] = '/consult'
        self.assertIn('/telegram/consult/?lang=en', post().json()['reply_markup']['inline_keyboard'][0][0]['url'])
        msg['message']['chat']['type'] = 'group'
        self.assertEqual(post().content, b'')
        self.assertFalse(ReferralLead.objects.exists())

    @patch.dict('os.environ', TELEGRAM_CONSULTATION_WEBHOOK_SECRET='testonly')
    def test_private_text_guides_to_callback_without_recording_a_lead(self):
        for text, locale, expected in [('سلام', 'en', 'پاسخ خودکار'), ('Merhaba', 'tr-TR', 'otomatik'),
                                       ('Hello yt_PURjsP4zqs4', 'en', 'automatic')]:
            msg = {'text': text, 'chat': {'type': 'private', 'id': 31}, 'from': {'language_code': locale}}
            result = self.client.post(reverse('telegram_consultation_webhook'), {'message': msg},
                                      content_type='application/json',
                                      HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN='testonly').json()
            self.assertEqual((result['method'], result['chat_id']), ('sendMessage', 31))
            self.assertIn(expected, result['text'])
            self.assertTrue(all('/telegram/consult/' in row[0]['url']
                                for row in result['reply_markup']['inline_keyboard']))
        self.assertFalse(ReferralLead.objects.exists())
