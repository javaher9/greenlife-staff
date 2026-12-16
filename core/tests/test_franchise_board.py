import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.franchise_views import room_summary
from core.models import Branch, FranchiseProspect


@override_settings(EXECUTIVE_USERNAMES={'owner'})
class FranchiseBoardTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('owner')
        self.client.force_login(self.user)
        self.url = reverse('franchise_board')
        self.item = dict(
            phone='05100000001', name='مرکز نمونه', city='مشهد', topic='تغذیه',
            source='https://example.org/center', question='ظرفیت مرکز چقدر است؟',
            plan='Pro', fit='diet', draft='پیش‌نویس', checked=timezone.localdate().isoformat(),
        )

    def post(self, **data):
        return self.client.post(self.url, json.dumps(data), content_type='application/json')

    def test_restricted_to_active_executive_management(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.client.force_login(User.objects.create_superuser('another_admin'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post(action='import', rows=[self.item]).status_code, 403)
        self.assertFalse(FranchiseProspect.objects.exists())

    def test_reject_whole_mixed_batch_and_hide_active_branch_cities(self):
        for change in ({'city': 'تهران'}, {'city': 'اصفهان'}, {'city': 'ارومیه'},
                       {'source': 'javascript:alert(1)'}, {'phone': 'bad'}):
            response = self.post(action='import', rows=[self.item, {**self.item, **change}])
            self.assertEqual(response.status_code, 400)
            self.assertFalse(FranchiseProspect.objects.exists())
        self.post(action='import', rows=[self.item])
        Branch.objects.create(name='شعبه مشهد - آزمایشی')
        self.assertEqual(room_summary(timezone.localtime())['total'], 0)
        self.assertEqual(self.client.get(self.url).context['records'], [])

    def test_dedup_approval_concurrency_and_meeting(self):
        rows = [self.item, dict(self.item, name='دیگر'), dict(self.item, phone='05100000002')]
        self.assertEqual(self.post(action='import', rows=rows).json(), {'added': 1, 'skipped': 2})
        item = FranchiseProspect.objects.get()
        update = dict(action='update', id=item.pk, version=0)
        self.assertEqual(self.post(**update, stage='contacted').status_code, 400)
        self.assertEqual(self.post(**update, stage='qualified').status_code, 200)
        self.assertEqual(self.post(**update, stage='approved').status_code, 409)
        self.assertEqual(room_summary(timezone.localtime())['waiting'], 1)
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        update['version'] = 1
        self.assertEqual(self.post(**update, stage='approved', follow_up=yesterday).status_code, 200)
        self.assertEqual(room_summary(timezone.localtime())['due'], 1)
        update['version'] = 2
        self.assertEqual(self.post(**update, stage='meeting').status_code, 400)
        self.assertEqual(self.post(**update, stage='meeting', note='جلسه برگزار شد').status_code, 200)
        self.assertEqual(self.post(action='import', rows=rows).json()['added'], 0)
        item.refresh_from_db()
        self.assertEqual(item.stage, 'meeting')
        self.assertEqual(item.events.count(), 3)
        self.assertEqual(self.client.get(self.url).context['records'][0]['version'], 3)
