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


    def test_instagram_page_links_and_first_touch(self):
        from .careers import channel_report
        link = f'/careers/{self.ad.pk}/?utm_source=instagram&'
        for i, slug in enumerate(('greenlifeclinics', 'drjavaherian')):
            path = link + 'utm_content=' + slug
            listing = self.client.get(f'/careers/?utm_source=instagram&utm_content={slug}')
            self.assertContains(listing, path.replace('&', '&amp;'))
            form = self.client.get(path)
            self.assertContains(form, f'action="{path.replace("&", "&amp;")}"')
            self.assertContains(form, 'https://greenlifeclinics.com/representation-request/')
            data = dict(self.data, phone=f'0912000000{i}')
            self.assertContains(self.client.post(path, data), 'دریافت شد')
            app = Application.objects.get(candidate__phone=f'+98912000000{i}')
            self.assertEqual(app.source, 'instagram')
            self.assertEqual(app.source_detail, f'instagram / ad-{self.ad.pk} / page-{slug}')
            # A later visit through another channel never rewrites first touch.
            self.client.post(f'/careers/{self.ad.pk}/?utm_source=website', data)
            app.refresh_from_db()
            self.assertTrue(app.source_detail.endswith('page-' + slug))

        # Untagged or invalid content stays in the legacy Instagram bucket.
        path = link + 'utm_content=untrusted-free-text'
        self.assertNotContains(self.client.get(path), 'untrusted-free-text')
        self.client.post(path, dict(self.data, phone='09120000002'))
        self.assertEqual(Application.objects.get(candidate__phone='+989120000002').source_detail,
                         f'instagram / ad-{self.ad.pk}')
        self.client.post(f'/careers/{self.ad.pk}/?utm_source=website&utm_content=drjavaherian',
                         dict(self.data, phone='09120000003'))
        self.assertEqual(Application.objects.get(candidate__phone='+989120000003').source_detail,
                         f'website / ad-{self.ad.pk}')

        rows = channel_report(Application.objects.all())
        instagram = next(row for row in rows if row['key'] == 'instagram')
        self.assertEqual(len(rows), 8)
        self.assertEqual(instagram['stats']['total'], 3)
        self.assertEqual({row['key']: row['stats']['total'] for row in instagram['page_breakdown']},
                         dict(greenlifeclinics=1, drjavaherian=1, unspecified=1))
        scoped = channel_report(Application.objects.filter(candidate__phone='+989120000000'))
        instagram = next(row for row in scoped if row['key'] == 'instagram')
        self.assertEqual(instagram['stats']['total'], 1)
        self.assertEqual(instagram['page_breakdown'][0]['stats']['total'], 1)
        self.assertIsNone(instagram['page_breakdown'][1]['stats'])
        self.assertIsNone(instagram['page_breakdown'][2]['stats'])

    def test_franchise_link_when_no_public_ads(self):
        self.ad.external_id = ''
        self.ad.save()
        page = self.client.get('/careers/?utm_source=instagram&utm_content=greenlifeclinics')
        self.assertContains(page, 'در حال حاضر آگهی فعالی')
        self.assertContains(page, 'https://greenlifeclinics.com/representation-request/')
        self.assertNotContains(page, 'PublicTitle')
        self.assertFalse(Application.objects.exists())
