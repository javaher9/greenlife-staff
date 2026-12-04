from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from core.animated_agents import executive_agent_cards
from core.animated_channel_details import SEARCH_REPORT


@override_settings(EXECUTIVE_USERNAMES=['owner'])
class ExecutiveAgentCardsTests(SimpleTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        self.leads = MagicMock()
        self.scope = self.leads.exclude.return_value.exclude.return_value
        self.scope.aggregate.return_value = {'overdue': 7, 'today': 3}

    @patch('core.animated_agents.FinancialTransaction.objects')
    def test_nonexecutive_never_queries_finance(self, ledger):
        request = SimpleNamespace(user=SimpleNamespace(username='manager'))
        cards = executive_agent_cards(request, self.leads, self.now)
        self.assertEqual([c['key'] for c in cards], ['sales', 'seo'])
        self.assertEqual(cards[0]['value'], 7)
        ledger.filter.assert_not_called()
        self.assertEqual(cards[1]['checked'], SEARCH_REPORT['checked'])
        self.assertIn('نه اتصال زنده', cards[1]['status'])

    @patch('core.animated_agents.FinancialTransaction.objects')
    def test_executive_finance_uses_approved_receipts(self, ledger):
        request = SimpleNamespace(user=SimpleNamespace(username='owner'))
        scope = ledger.filter.return_value
        scope.filter.return_value.aggregate.side_effect = [
            {'v': 25000000}, {'v': 10000000, 'n': 2},
        ]
        cards = executive_agent_cards(request, self.leads, self.now)
        self.assertEqual([c['key'] for c in cards], ['sales', 'finance', 'seo'])
        self.assertEqual(str(cards[1]['value']), '2.50')
        calls = scope.filter.call_args_list
        self.assertEqual(calls[0].kwargs['review_status'], 'approved')
        self.assertEqual(calls[1].kwargs['review_status'], 'pending')
