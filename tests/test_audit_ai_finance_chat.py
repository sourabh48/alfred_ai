"""Finance chat with many loans (AI-03) and with a loan still waiting for review (AI-07). Made-up records only."""
from datetime import date
import json
from unittest.mock import patch

from django.test import TestCase

from apps.loans.models import Loan
from apps.ml_engine.services import assistant_tools, canonical_evidence
from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
from tests import test_canonical_grounding as fixtures


class FinanceChatTests(TestCase):
    def setUp(self):
        fixtures.CanonicalGroundingTests.setUp(self)

    def loans(self, count, **changes):
        return [Loan.objects.create(user=self.owner, **(dict(loan_type='personal', lender=f'Made-up Bank {number}', principal='100000',
            interest_rate=10, emi='5000', tenure_months=24, remaining_balance='80000', start_date=date(2026, 1, 1),
            verification_status='confirmed') | changes)) for number in range(count)]

    def ask(self, query='Explain my spending pattern'):
        return hybrid_answer(self.store, self.owner, query, scope='finance', local=self.local)

    def sent(self):
        return self.local.reason.call_args.args[0]['sources']

    def test_the_tool_answers_with_three_and_with_twenty_loans(self):
        Loan.objects.filter(user=self.owner).delete()
        for add, expected in ((3, 4), (17, 21)):  # the baseline and one source per loan: 1+3, then 1+20
            self.loans(add)
            result = assistant_tools.execute_tool(self.owner, 'finance.baseline', {}, consent=True)
            self.assertEqual(len(result), expected)
        self.assertEqual(assistant_tools.tool_catalog()[0]['output_schema']['maxItems'], 21)

    def test_a_question_that_needs_the_model_is_answered_with_twenty_loans(self):
        Loan.objects.filter(user=self.owner).delete()
        self.loans(20)
        result = self.ask('Explain my spending pattern in detail')
        self.assertEqual(result['provider'], 'ollama')
        self.assertEqual(self.sent()[0]['ref'], 'canonical-finance')
        self.assertEqual(len(result['sources']), 21)
        left_out = 21 - len(self.sent())
        self.assertEqual(f'{left_out} more' in result['answer'], left_out > 0)

    def test_a_loan_waiting_for_review_is_named_and_left_out(self):
        self.loans(1, lender='Waiting Bank', verification_status='estimated', emi='4321')
        result = self.ask()
        self.assertEqual(result['provider'], 'ollama')
        self.assertIn('Waiting Bank', result['answer'])
        self.assertNotIn('4321', json.dumps(self.sent()))
        waiting = Loan.objects.get(lender='Waiting Bank')
        self.assertNotIn(f'canonical-loan-{waiting.pk}', [source['ref'] for source in self.sent()])
        self.assertIn(f'canonical-loan-{self.loan.pk}', [source['ref'] for source in self.sent()])

    def test_nothing_is_answered_when_the_snapshot_itself_is_unavailable(self):
        real = canonical_evidence.baseline_source
        with patch.object(canonical_evidence, 'baseline_source', side_effect=lambda user: real(user) | {'available': False}):
            self.assertEqual(self.ask()['grounding'], 'insufficient_evidence')
        self.local.reason.assert_not_called()
