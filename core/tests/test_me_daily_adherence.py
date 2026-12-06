from datetime import timedelta

from django.test import TestCase, Client
from django.urls import reverse

from core.me_diet_models import MeDietDayReport
from core.me_diet_views import today
from core.me_sync_models import MeDailyAward
from core.models import CustomerPortalMember, Branch, PatientProfile, PatientDietProgram
from core.tests import test_me_adherence, test_me_diet


class DailyAdherenceTests(TestCase):
    setUp = test_me_diet.MeDietTests.setUp
    post = test_me_diet.MeDietTests.post
    programme = test_me_adherence.MealAdherenceTests.programme

    def record(self, score=0, revision=0, **changes):
        body = {'action':'daily_adherence', 'day':str(today()), 'program':self.program.pk,
                'adherence_percent':score, 'revision':revision}
        body.update(changes)
        return self.post(**body)

    def test_explicit_zero_is_persisted_and_awarded_once(self):
        self.programme()
        first = self.client.get(self.url).json()['daily_adherence']
        self.assertTrue(first['can_record'])
        self.assertIsNone(first['record'])
        self.assertEqual(len(first['week']), 7)
        self.assertFalse(any(d['recorded'] for d in first['week']))
        r = self.record()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['daily_adherence']['record'], {'percent':0, 'revision':1})
        self.assertEqual(sum(d['recorded'] for d in r.json()['daily_adherence']['week']), 1)
        self.assertTrue(r.json()['daily_just_recorded'])
        self.assertEqual(self.record(63, 0).status_code,409)
        r = self.record(100,1)
        self.assertFalse(r.json()['daily_just_recorded'])
        self.assertEqual(self.client.get(self.url).json()['daily_adherence']['record'], {'percent':100, 'revision':2})
        self.assertEqual(MeDietDayReport.objects.count(),1)
        self.assertEqual(MeDailyAward.objects.count(),1)
        self.assertIn(str(today()),self.member.me_state.values['greenlife-heart-v1']['awards'])

    def test_bad_input_wrong_prescription_and_unauthorized(self):
        self.programme()
        for score in [None,True,-1,101,'0',0.25]:
            self.assertEqual(self.record(score).status_code,400)
        self.assertEqual(self.record(program=self.program.pk+1).status_code,409)
        self.assertEqual(self.record(day=str(today()-timedelta(days=1))).status_code,409)
        self.assertEqual(Client().post(self.url, '{}', content_type='application/json').status_code,401)
        self.assertFalse(MeDietDayReport.objects.exists())
        self.assertFalse(MeDailyAward.objects.exists())

    def test_owned_prescription_surface_and_existing_award(self):
        self.programme()
        self.assertContains(self.client.get(reverse('customer_diet',args=[self.program.pk])),'data-diet-day')
        MeDailyAward.objects.create(member=self.member,day=today())
        self.assertEqual(self.record(42).status_code,200)
        self.assertEqual(MeDailyAward.objects.count(),1)
        self.program.status='paused';self.program.save()
        self.assertNotContains(self.client.get(reverse('customer_diet',args=[self.program.pk])),'data-diet-day')

    def test_executive_stats_distinguish_missing_from_zero(self):
        self.programme()
        other = CustomerPortalMember.objects.create(phone='09123451234',referral_code='diet-other')
        patient = PatientProfile.objects.create(phone=other.phone,full_name='عضو دوم',home_branch=self.branch)
        PatientDietProgram.objects.create(patient=patient,diet_name='نسخه دیگر',catalog_item=self.program.catalog_item)
        response = self.record()
        self.assertEqual(response.status_code,200)
        old = today()-timedelta(days=1)
        MeDietDayReport.objects.create(member=self.member,program=self.program,day=old,adherence_percent=80)
        staff=Client();staff.force_login(self.user)
        url=reverse('me_members')
        self.assertEqual(staff.get(url).status_code,403)
        self.staff.role='admin';self.staff.save()
        dashboard=staff.get(url)
        self.assertEqual(dashboard.status_code,200)
        k=dashboard.context['adherence']
        self.assertEqual((k['active'],k['registered'],k['coverage'],k['average']),(2,1,50,40))
        self.assertContains(dashboard,'0%')
        different=Branch.objects.create(name='شعبه دیگر')
        filtered=staff.get(url,{'branch':different.pk}).context['adherence']
        self.assertEqual(filtered['active'],0)
        self.assertIsNone(filtered['average'])

    def test_physician_can_see_own_branch_360_reception_cannot_see_scores(self):
        self.programme()
        self.assertEqual(self.record(0).status_code, 200)
        url=reverse('patient_360',args=[self.patient.pk])
        staff=Client();staff.force_login(self.user)
        self.staff.role='doctor';self.staff.save()
        response=staff.get(url)
        self.assertContains(response,'p360-diet-adherence')
        self.assertEqual(response.context['me_daily_rows'][-1]['percent'],0)
        self.assertIsNone(response.context['me_daily_rows'][-2]['percent'])
        self.assertIn('no-store',response['Cache-Control'])
        self.staff.role='receptionist';self.staff.save()
        self.assertNotContains(staff.get(url),'p360-diet-adherence')
        self.staff.role='doctor';self.staff.branch=Branch.objects.create(name='مرکز جدا');self.staff.save()
        self.assertEqual(staff.get(url).status_code,403)
