"""The live top plaques report exactly the same scoped receipt states as HTML."""
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from core.finance_reporting import aware_start, strict_jalali_date
from core.models import Attendance, Branch, EmployeeProfile, FinancialTransaction
from core.templatetags.finance_intelligence import finance_intelligence, finance_live_summary


@override_settings(CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED=False)
class FinanceLiveSummaryTests(TestCase):
    def setUp(self):
        self.branch = Branch.objects.create(name='نیاوران')
        self.other_branch = Branch.objects.create(name='پونک')
        self.admin = self.user('live-finance-admin', 'admin', self.branch)
        self.flower = self.user('live-finance-flower', 'call_center')
        self.day = strict_jalali_date('1405/09/12')
        self.client.force_login(self.admin)
        self.factory = RequestFactory()

    def user(self, username, role, branch=None):
        user = User.objects.create_user(username)
        EmployeeProfile.objects.update_or_create(user=user, defaults={
            'role': role, 'branch': branch, 'is_active': True,
        })
        return User.objects.get(pk=user.pk)

    def receipt(self, amount='10000000', **overrides):
        values = {
            'source': 'manual', 'entry_type': 'inc', 'review_status': 'pending',
            'branch': self.branch, 'occurred_at': aware_start(self.day) + timedelta(hours=12),
            'amount': Decimal(amount), 'payment_method': 'Pos S',
            'sale_reason': 'device_package', 'person_name': 'Synthetic private receipt',
        }
        values.update(overrides)
        return FinancialTransaction.objects.create(**values)

    def summary(self, **params):
        return self.client.get('/finance/summary/', {
            'date': '1405/09/12', 'period': 'today', **params,
        })

    def report(self, **params):
        request = self.factory.get('/finance/', {
            'date': '1405/09/12', 'period': 'today', **params,
        })
        request.user = self.admin
        return finance_intelligence({'request': request})

    def test_registration_then_approval_moves_amount_between_plaques_once(self):
        before = self.summary().json()
        receipt = self.receipt('500000000')
        pending = self.summary().json()
        self.assertEqual(pending['totals']['unapproved_amount'], '50')
        self.assertEqual(pending['totals']['unapproved_count'], 1)
        self.assertEqual(pending['totals']['approved_amount'], '0')
        self.assertNotEqual(before['revision'], pending['revision'])

        receipt.review_status = 'approved'
        receipt.reviewed_at = timezone.now()
        receipt.save(update_fields=['review_status', 'reviewed_at', 'synced_at'])
        approved = self.summary().json()
        self.assertEqual(approved['totals']['unapproved_amount'], '0')
        self.assertEqual(approved['totals']['unapproved_count'], 0)
        self.assertEqual(approved['totals']['approved_amount'], '50')
        self.assertEqual(approved['totals']['approved_count'], 1)
        self.assertEqual(approved['totals']['average_amount'], '50')
        self.assertNotEqual(pending['revision'], approved['revision'])
        self.assertEqual(FinancialTransaction.objects.count(), 1)

    def test_unapproved_includes_corrections_but_not_cancelled_or_expenses(self):
        pending = self.receipt('20000000')
        correction = self.receipt('30000000', review_status='needs_correction')
        self.receipt('40000000', review_status='approved', source='crm')
        self.receipt('70000000', review_status='cancelled')
        self.receipt('90000000', entry_type='exp')
        data = self.summary().json()['totals']
        self.assertEqual(data['unapproved_amount'], '5')
        self.assertEqual(data['unapproved_count'], 2)
        self.assertEqual(data['pending_count'], 1)
        self.assertEqual(data['correction_count'], 1)
        self.assertEqual(data['approved_amount'], '4')

        report = self.report()
        self.assertEqual(report['unapproved_total'], Decimal('50000000'))
        target = urlsplit(report['unapproved_url'])
        request = self.factory.get(target.path + '?' + target.query)
        request.user = self.admin
        detail = finance_intelligence({'request': request})
        self.assertEqual(detail['ledger']['mode'], 'unapproved')
        self.assertEqual(detail['ledger']['total'], report['unapproved_total'])
        self.assertEqual({row.pk for row in detail['entries']}, {pending.pk, correction.pk})

    def test_all_report_filters_and_inclusive_date_edges_apply_to_live_totals(self):
        fields = {'call_center_owner': self.flower,
                  'raw_data': {'payment_kind': 'call_center_deposit', 'lead_source': 'link'}}
        self.receipt('20000000', **fields)
        self.receipt('30000000', review_status='approved', source='crm', **fields)
        self.receipt('40000000', review_status='approved', payment_method='POS-S',
                     occurred_at=aware_start(self.day + timedelta(days=1)) - timedelta(microseconds=1), **fields)
        self.receipt('60000000', occurred_at=aware_start(self.day + timedelta(days=1)), **fields)
        self.receipt('70000000', payment_method='CC G', **fields)
        self.receipt('80000000', sale_reason='other', **fields)
        self.receipt('90000000', call_center_owner=self.flower)
        filters = {'date': '۱۴۰۵/۰۹/۱۲', 'period': 'custom',
                   'start_date': '۱۴۰۵/۰۹/۱۲', 'end_date': '۱۴۰۵/۰۹/۱۲',
                   'branch': 'afsariyeh', 'flower': self.flower.pk,
                   'source': 'link', 'service': 'device_package', 'payment_method': 'POS-S'}
        response = self.summary(**filters)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        report = self.report(**filters)
        self.assertEqual(data['totals']['approved_amount'], '7')
        self.assertEqual(data['totals']['unapproved_amount'], '2')
        self.assertEqual(report['total'], Decimal('70000000'))
        self.assertEqual(data['revision'], report['live_revision'])

    def test_assigned_manager_cannot_override_branch_and_unassigned_manager_fails_closed(self):
        self.receipt('20000000', review_status='approved')
        self.receipt('90000000', review_status='approved', branch=self.other_branch)
        manager = self.user('live-finance-manager', 'manager', self.branch)
        self.client.force_login(manager)
        response = self.summary(branch=self.other_branch.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['totals']['approved_amount'], '2')
        self.client.force_login(self.user('live-finance-no-branch', 'manager'))
        response = self.summary(branch=self.branch.pk)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        self.assertEqual(response.json()['totals']['approved_count'], 0)

    def test_forbidden_role_and_anonymous_requests_do_not_receive_financial_json(self):
        self.receipt('500000000', review_status='approved')
        self.client.force_login(self.user('live-finance-internal-manager', 'internal_manager'))
        response = self.summary()
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('application/json', response.get('Content-Type', ''))
        self.assertIn('no-store', response['Cache-Control'])
        self.client.logout()
        response = self.summary()
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_invalid_scope_is_an_error_and_invalid_comparison_preserves_primary(self):
        self.receipt('20000000', review_status='approved')
        for params in ({'date': '1405/12/30'}, {'branch': '999999'},
                       {'source': 'not-a-source'}, {'service': 'not-a-service'}):
            with self.subTest(params=params):
                response = self.summary(**params)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.json()['scope_valid'])
                self.assertTrue(response.json()['errors'])
        valid_empty = self.summary(payment_method='unknown-channel')
        self.assertEqual(valid_empty.status_code, 200)
        self.assertEqual(valid_empty.json()['totals']['approved_count'], 0)
        bad_comparison = self.summary(compare='custom', compare_start='1405/08/20', compare_end='1405/08/01')
        self.assertEqual(bad_comparison.status_code, 200)
        self.assertTrue(bad_comparison.json()['ok'])
        self.assertEqual(bad_comparison.json()['totals']['approved_amount'], '2')

    def test_endpoint_is_read_only_uncached_and_contains_no_patient_details(self):
        self.receipt('123445000', review_status='approved')
        before = list(FinancialTransaction.objects.values())
        response = self.summary()
        self.assertEqual(response.status_code, 200)
        for directive in ('no-store', 'no-cache', 'private'):
            self.assertIn(directive, response['Cache-Control'])
        self.assertNotContains(response, 'Synthetic private receipt')
        self.assertEqual(response.json()['totals']['approved_amount'], '12.345')
        self.assertEqual(list(FinancialTransaction.objects.values()), before)
        self.assertEqual(self.client.post('/finance/summary/').status_code, 405)

    def test_revision_is_stable_until_receipts_change_even_if_sum_stays_equal(self):
        one = self.receipt('20000000', review_status='approved')
        two = self.receipt('30000000', review_status='approved')
        original = self.summary().json()
        self.assertEqual(self.summary().json()['revision'], original['revision'])
        one.amount, two.amount = Decimal('10000000'), Decimal('40000000')
        one.save(update_fields=['amount', 'synced_at'])
        two.save(update_fields=['amount', 'synced_at'])
        current = self.summary().json()
        self.assertEqual(current['totals'], original['totals'])
        self.assertNotEqual(current['revision'], original['revision'])

    def test_polling_uses_one_receipt_aggregate_and_ignores_ledger_only_filters(self):
        self.receipt('20000000', review_status='approved')
        self.receipt('30000000')
        request = self.factory.get('/finance/summary/', {
            'date': '1405/09/12', 'ledger': 'approved', 'ledger_payment': 'CC G',
        })
        request.user = self.admin
        # The request's role is resolved once by normal authentication.
        self.admin.profile
        with self.assertNumQueries(1):
            data = finance_live_summary(request)
        self.assertEqual(data['totals']['approved_amount'], '2')
        self.assertEqual(data['totals']['unapproved_amount'], '3')

    def clock_in(self, user, branch=None, **fields):
        now = timezone.now()
        defaults = {'date': timezone.localdate(now), 'check_in': now - timedelta(minutes=5)}
        return Attendance.objects.create(user=user, branch=branch, **{**defaults, **fields})

    def test_presence_is_current_not_a_receipt_filter_or_revision(self):
        desk = self.user('desk', 'receptionist', self.branch)
        original = self.summary().json()
        self.assertNotIn('presence', original)
        shift = self.clock_in(desk, self.other_branch, status='late')
        current = self.summary(presence='1', period='previous_month').json()
        self.assertEqual(current['presence']['desks'], {'نیاوران': False, 'پونک': True})
        shift.check_out = timezone.now()
        shift.save(update_fields=['check_out'])
        after = self.summary(presence='1', period='previous_month').json()
        self.assertFalse(after['presence']['desks']['پونک'])
        self.assertEqual(current['revision'], after['revision'])
        self.assertEqual(current['totals'], after['totals'])

    def test_desk_needs_a_local_working_receptionist(self):
        for i, fields in enumerate([
            {'check_in_location_status': 'remote'}, {'break_started_at': timezone.now()},
            {'status': 'leave'}, {'check_in': timezone.now() + timedelta(hours=1)},
            {'date': timezone.localdate() - timedelta(days=1)},
        ]):
            self.clock_in(self.user(f'desk-{i}', 'receptionist', self.branch), **fields)
        self.clock_in(self.user('other-role', 'doctor', self.branch))
        self.assertFalse(self.summary(presence='1').json()['presence']['desks']['نیاوران'])
        self.clock_in(self.user('cover', 'receptionist', self.branch))
        self.assertTrue(self.summary(presence='1').json()['presence']['desks']['نیاوران'])

    def test_team_and_control_are_independent_without_employee_details(self):
        operator = self.user('control', 'quality_control', self.other_branch)
        self.clock_in(operator)
        self.clock_in(self.flower, check_in_location_status='remote')
        self.clock_in(self.user('paused-flower', 'call_center'), break_started_at=timezone.now())
        inactive = self.user('inactive-flower', 'call_center')
        inactive.is_active = False
        inactive.save()
        self.clock_in(inactive)
        with override_settings(ANIMATED_PUMP_OPERATOR_ID=str(operator.pk)):
            data = self.summary(presence='1').json()['presence']
            self.assertEqual(data, {'desks': {'نیاوران': False, 'پونک': False},
                                    'team': {'present': 1, 'total': 2}, 'control': True})
            Attendance.objects.filter(user=operator).update(check_out=timezone.now())
            data = self.summary(presence='1').json()['presence']
            self.assertIs(data['control'], False)
            self.assertEqual(data['team']['present'], 1)
        with override_settings(ANIMATED_PUMP_OPERATOR_ID=''):
            User.objects.filter(pk__in=[operator.pk, self.admin.pk]).update(last_name='نادری')
            self.assertIsNone(self.summary(presence='1').json()['presence']['control'])

    def test_unconfigured_manual_routing_slot_does_not_inflate_team(self):
        slot, _ = User.objects.update_or_create(username='flower-gandom', defaults={'password': '!'})
        EmployeeProfile.objects.update_or_create(user=slot, defaults={'role': 'call_center', 'is_active': True})
        self.assertEqual(self.summary(presence='1').json()['presence']['team']['total'], 1)
        slot.set_password('configured-for-test')
        slot.save(update_fields=['password'])
        self.assertEqual(self.summary(presence='1').json()['presence']['team']['total'], 2)

    def test_presence_respects_manager_and_invalid_scope(self):
        self.clock_in(self.user('other-desk', 'receptionist', self.other_branch))
        self.client.force_login(self.user('restricted', 'manager', self.branch))
        response = self.summary(presence='1', branch=self.other_branch.pk)
        self.assertEqual(response.json()['presence'], {'desks': {'نیاوران': False}})
        self.assertNotIn('presence', self.summary(presence='1', date='1405/13/01').json())
