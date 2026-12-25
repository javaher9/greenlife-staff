from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from core.models import Country
from .models import Advertisement, Application, Job


@override_settings(ALLOWED_HOSTS=['testserver'])
class CareersTests(TestCase):
    def setUp(self):
        country, _ = Country.objects.get_or_create(code='IR', defaults={
            'name_local': 'ایران', 'name_english': 'Iran'})
        user = get_user_model().objects.create_user(username='test-hiring')
        get_user_model().objects.create_user(username='careers-intake', is_active=False)
        self.job = Job.objects.create(owner=user, created_by=user, title='PrivateTitle',
                                      country=country, status='open')
        self.ad = Advertisement.objects.create(job=self.job, created_by=user, title='PublicTitle',
                                               body='Text', source='website', status='active',
                                               external_id='public-careers')
        self.path = f'/careers/{self.ad.pk}/?utm_source=jobvision'
        self.data = dict(name='Test', phone='۰۹۱۲۱۲۳۴۵۶۷', city='Test', start='Now',
                         experience='Example', consent='on')

    def test_visibility(self):
        page = self.client.get('/careers/')
        self.assertContains(page, 'PublicTitle')
        self.assertNotContains(page, 'PrivateTitle')
        self.ad.external_id = ''
        self.ad.save()
        self.assertEqual(self.client.get(self.path).status_code, 404)

    def test_submission(self):
        self.client.post(self.path, dict(self.data, consent=''))
        self.assertFalse(Application.objects.exists())
        for _ in range(2):
            self.assertContains(self.client.post(self.path, self.data), 'دریافت شد')
        app = Application.objects.get()
        self.assertIn('jobvision', app.source_detail)
        self.assertEqual(app.owner, self.job.owner)
        self.assertEqual(app.candidate.phone, '+989121234567')

    def test_closed(self):
        self.job.status = 'closed'
        self.job.save()
        self.assertEqual(self.client.post(self.path, self.data).status_code, 404)
        self.assertFalse(Application.objects.exists())


    def test_channel_report(self):
        from .careers import channel_report
        self.client.post(self.path, self.data)
        rows = channel_report(Application.objects.all())
        self.assertEqual(len(rows), 8)
        row = next(r for r in rows if r['key'] == 'jobvision')
        self.assertEqual(row['stats']['pending'], 1)
        self.assertFalse(any(r['stats'] for r in channel_report(Application.objects.none())))
