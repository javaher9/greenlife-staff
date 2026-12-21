import json
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.agent_worklists import PAGE_SIZE, TEHRAN, classified_leads, worklists
from core.assistant_queue_models import AssistantCallJob, AssistantCallQueue
from core.call_plaque_models import LeadCallProfile, LeadCallSession
from core.models import (
    Branch, EmployeeProfile, FinancialTransaction, LeadFollowUpLog, ReferralLead, ReferralProfile,
    ReferralSale, VisitAppointment,
)


class AgentWorklistsTests(TestCase):
    now = datetime(2026, 12, 17, 12, 30, tzinfo=TEHRAN)
    today = now.date()

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user('agent-worklist-user')
        cls.flower, _ = EmployeeProfile.objects.update_or_create(
            user=cls.user, defaults={'role': 'call_center', 'is_active': True})
        cls.referrer = ReferralProfile.objects.create(user=cls.user, referral_code='worklist-test')

    def lead(self, *, minutes=30, **fields):
        fields.setdefault('assigned_to', self.flower)
        fields.setdefault('phone', '0912300%04d' % ReferralLead.objects.count())
        fields.setdefault('full_name', 'آزمون')
        lead = ReferralLead.objects.create(referrer=self.referrer, **fields)
        stamp = self.now - timedelta(minutes=minutes)
        ReferralLead.objects.filter(pk=lead.pk).update(created_at=stamp, updated_at=stamp)
        return lead

    def attempt(self, lead, hours, **fields):
        event = LeadFollowUpLog.objects.create(lead=lead, action='attempt', result='no_answer', **fields)
        LeadFollowUpLog.objects.filter(pk=event.pk).update(created_at=self.now - timedelta(hours=hours))

    def board(self, selected='auto', **kwargs):
        return worklists(ReferralLead.objects.all(), self.now, selected=selected, **kwargs)

    def test_disjoint_desks_match_scan_and_promise_clock(self):
        fresh = self.lead(assigned_to=None)
        waiting = self.lead()
        old_date = self.lead(next_follow_up=self.today - timedelta(days=1))
        timed = self.lead(next_follow_up=self.today, next_follow_up_time=time(12, 20))
        self.lead(next_follow_up=self.today, next_follow_up_time=time(12, 31))
        self.lead(next_follow_up=self.today + timedelta(days=1))
        retry = self.lead(status='contacted', contact_result='no_answer', minutes=1800)
        self.attempt(retry, 24)
        board = self.board()
        self.assertEqual(board['counts'], dict(first=1, unassigned=1, retry=1, due=2))
        self.assertEqual(board['selected'], 'auto')
        self.assertEqual([row['desk'] for row in board['rows']], ['first', 'due', 'unassigned', 'retry', 'due'])
        self.assertEqual([row['id'] for row in board['rows']], [waiting.pk, timed.pk, fresh.pk, retry.pk, old_date.pk])
        due = self.board('due')
        self.assertEqual([row['ageMinutes'] for row in due['rows']], [None, 10])
        self.assertIn('بدون ساعت', due['rows'][0]['reason'])
        self.assertEqual(self.board('retry')['rows'][0]['ageMinutes'], 1440)
        scans = classified_leads(ReferralLead.objects.all(), self.now).values_list('pk', 'desk')
        self.assertEqual(dict(scans), {
            fresh.pk: 'unassigned', waiting.pk: 'first', old_date.pk: 'due', timed.pk: 'due', retry.pk: 'retry',
        })

    def test_terminal_blocked_and_paid_records_never_produce_tasks(self):
        for outcome in ('not_interested', 'wrong_number', 'sale_lost', 'won', 'appointment'):
            self.lead(contact_result=outcome, next_follow_up=self.today)
        self.lead(status='lost')
        self.lead(status='visited')
        self.lead(phone='')
        self.lead(first_appointment_by=self.user)
        VisitAppointment.objects.create(
            lead=self.lead(), branch=Branch.objects.create(name='Worklist test'), appointment_date=self.today,
            appointment_time=time(14), full_name='test', phone='09000000000')
        ReferralSale.objects.create(lead=self.lead(), status='paid', amount=100)
        for status in ('pending', 'approved'):
            FinancialTransaction.objects.create(
                source='manual', entry_type='inc', review_status=status, occurred_at=self.now, amount=100,
                raw_data={'payment_kind': 'call_center_deposit', 'lead_id': self.lead().pk})
        LeadCallProfile.objects.create(lead=self.lead(), do_not_contact=True)
        LeadCallProfile.objects.create(lead=self.lead(), data={'followup_consent': 'no'})
        drafting = self.lead()
        draft = LeadCallSession.objects.create(lead=drafting, state='draft', revision=1)
        LeadCallProfile.objects.create(lead=drafting, draft=draft)
        LeadCallSession.objects.create(lead=self.lead(), state='final', revision=1)
        queued = self.lead(next_follow_up=self.today)
        AssistantCallJob.objects.create(
            lead=queued, queue=AssistantCallQueue.objects.get_or_create(assistant='rose')[0],
            consent_session=LeadCallSession.objects.create(lead=queued, state='final', revision=1),
            scheduled_for=self.now)
        self.assertEqual(sum(self.board()['counts'].values()), 0)

    def test_no_immediate_repeat_or_stale_imports(self):
        self.lead(minutes=8 * 1440)
        self.lead(minutes=8 * 1440, assigned_to=None)
        self.lead(contact_result='no_answer')
        self.attempt(self.lead(), 25)
        self.attempt(self.lead(contact_result='no_answer'), 8 * 24)
        recent = self.lead(contact_result='no_answer')
        self.attempt(recent, 30)
        self.attempt(recent, 1)
        self.attempt(self.lead(contact_result='no_answer', next_follow_up=self.today + timedelta(days=1)), 35)
        for hour in [None, time(10)]:
            answered = self.lead(next_follow_up=self.today, next_follow_up_time=hour)
            session = LeadCallSession.objects.create(
                lead=answered, state='final', revision=1, data={'outcome': 'answered'})
            LeadCallSession.objects.filter(pk=session.pk).update(created_at=self.now)
            LeadCallProfile.objects.create(lead=answered, latest_session=session)
            done = self.lead(contact_result='no_answer', next_follow_up=self.today, next_follow_up_time=hour)
            self.attempt(done, 1, previous_date=self.today, previous_time=hour)
        self.assertEqual(sum(self.board()['counts'].values()), 0)

    def test_paging_scope_routing_and_links_are_read_only(self):
        fresh = self.lead(assigned_to=None)
        leads = [self.lead(minutes=i + 2, full_name='نام 09122223333') for i in range(PAGE_SIZE + 1)]
        with self.assertNumQueries(2):
            board = self.board('first')
        self.assertEqual(len(board['rows']), PAGE_SIZE)
        self.assertEqual(board['pages'], 2)
        self.assertEqual(board['rows'][0]['id'], leads[-1].pk)
        self.assertNotIn('0912', json.dumps(board))
        self.assertEqual(board['rows'][0]['url'], reverse('management_lead_follow_up', args=[leads[-1].pk]))
        self.assertEqual(self.board('first', page=999)['rows'][0]['id'], leads[0].pk)
        scoped = worklists(ReferralLead.objects.filter(pk=leads[0].pk), self.now, operator=True)
        self.assertEqual(scoped['counts']['first'], 1)
        self.assertEqual(scoped['rows'][0]['url'], reverse('call_center_lead', args=[leads[0].pk]))
        self.assertEqual(self.board('unassigned', operator=True)['counts']['unassigned'], 0)
        held = worklists(ReferralLead.objects.all(), self.now.replace(hour=21), selected='unassigned')
        self.assertFalse(held['routingOpen'])
        self.assertEqual(held['rows'], [])
        fresh.refresh_from_db()
        self.assertIsNone(fresh.assigned_to_id)
        self.assertFalse(LeadFollowUpLog.objects.exists())

    def test_auto_interleaves_across_pages_without_duplicates_or_starvation(self):
        old = [self.lead(minutes=400) for _ in range(7)]
        overdue = [self.lead(next_follow_up=self.today - timedelta(days=25)) for _ in range(10)]
        fresh = [self.lead(minutes=age) for age in (5, 70)]
        timed = [self.lead(next_follow_up=self.today, next_follow_up_time=time(h)) for h in (11, 10)]
        ownerless = self.lead(assigned_to=None)
        retry = self.lead(contact_result='no_answer', minutes=1900)
        self.attempt(retry, 27)
        with self.assertNumQueries(2):
            board = self.board()
        self.assertEqual(board['pages'], 4)
        self.assertEqual([r['id'] for r in board['rows']],
                         [fresh[1].pk, timed[1].pk, ownerless.pk, retry.pk, fresh[0].pk, timed[0].pk])
        all_rows = [r for page in range(1, 5) for r in self.board(page=page)['rows']]
        self.assertEqual([r['id'] for r in all_rows[PAGE_SIZE:]], [
            pk for pair in zip(old, overdue) for pk in (pair[0].pk, pair[1].pk)
        ] + [lead.pk for lead in overdue[7:]])
        self.assertEqual(len({r['id'] for r in all_rows}), sum(board['counts'].values()))
        self.assertEqual(self.board('first')['rows'][0]['id'], old[0].pk)
        self.assertEqual(self.board('due')['rows'][0]['id'], overdue[0].pk)
        operator = self.board(operator=True)
        self.assertEqual(operator['selected'], 'auto')
        self.assertEqual([r['desk'] for r in operator['rows']], ['first', 'due', 'retry', 'first', 'due', 'first'])
        self.assertEqual(operator['counts']['unassigned'], 0)
