"""Synthetic review-before-write, stale/replay and source preservation acceptance."""
from copy import deepcopy
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import Client, TestCase, override_settings

from apps.expenses.models import BankAccount, Expense, StatementTransactionEvidence, StatementUpload
from apps.expenses.services.statement_lifecycle import apply_parsed_statement_upload, retry_statement_upload
from apps.expenses.services.statement_review import confirm_statement, statement_preview
from apps.expenses.services.statement_review import StatementReviewConflict
from apps.expenses.services.transaction_intelligence import build_transaction_fingerprint
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
from tests.test_expense_money_identity import parsed_fixture


class StatementReviewTests(TestCase):
    def test_null_retry_metadata_does_not_block_owner_corrections(self):
        from apps.expenses.services.statement_review import edit_statement_preview
        upload = self.stage()
        upload.extracted_payload['background_retry'] = None
        upload.save(update_fields=['extracted_payload'])
        edit_statement_preview(upload, revision=0, edits=[{'index': 0, 'amount': '12.34'}])
        upload.refresh_from_db()
        self.assertEqual(statement_preview(upload)['rows'][0]['amount'], '12.34')

    def test_edit_during_running_worker_is_preserved_and_retry_is_superseded(self):
        from apps.expenses.services.statement_review import edit_statement_preview
        from apps.expenses.tasks import retry_statement_upload_task
        upload = self.stage()
        def parsed_after_owner_edit(*args, **kwargs):
            current = StatementUpload.objects.get(pk=upload.pk)
            self.assertEqual(current.extracted_payload['background_retry']['state'], 'running')
            edit_statement_preview(current, revision=0, edits=[{'index': 0, 'amount': '12.34'}])
            return parsed_fixture()
        with patch('apps.expenses.services.statement_lifecycle.parse_bank_statement', side_effect=parsed_after_owner_edit):
            self.assertEqual(retry_statement_upload_task.run(upload.pk)['status'], 'superseded')
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload['background_retry']['state'], 'superseded')
        self.assertEqual(statement_preview(upload)['rows'][0]['amount'], '12.34')
        self.assertFalse(Expense.objects.exists())

    def test_queueing_a_stale_instance_cannot_erase_a_newer_owner_edit(self):
        from apps.expenses.services.statement_lifecycle import queue_statement_retry
        from apps.expenses.services.statement_review import edit_statement_preview
        upload = self.stage()
        stale = StatementUpload.objects.get(pk=upload.pk)
        edit_statement_preview(upload, revision=0, edits=[{'index': 0, 'amount': '12.34'}])
        upload.refresh_from_db()
        before = deepcopy(upload.extracted_payload)
        with self.assertRaises(StatementReviewConflict):
            queue_statement_retry(stale)
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload, before)

    def test_owner_edit_supersedes_queued_worker_and_does_not_starve_other_retries(self):
        from apps.expenses.services.statement_lifecycle import queue_statement_retry
        from apps.expenses.services.statement_review import edit_statement_preview
        from apps.expenses.tasks import retry_statement_upload_task, retry_low_confidence_statement_uploads
        upload = self.stage()
        upload.parser_status = 'needs_review'; upload.save(update_fields=['parser_status'])
        queue_statement_retry(upload)
        edit_statement_preview(upload, revision=0, edits=[{'index': 0, 'amount': '12.34'}])
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload['background_retry']['state'], 'superseded')
        eligible = self.stage()
        eligible.parser_status = 'needs_review'; eligible.save(update_fields=['parser_status'])
        with patch('apps.expenses.services.statement_lifecycle.parse_bank_statement', return_value=parsed_fixture()) as parser:
            self.assertEqual(retry_statement_upload_task.run(upload.pk)['status'], 'superseded')
            batch = retry_low_confidence_statement_uploads.run()
            self.assertEqual(batch['processed'], 1)
            eligible.refresh_from_db()
            self.assertEqual(batch['results'][0]['imported_count'], 0)
            self.assertEqual(batch['results'][0]['parser_status'], eligible.parser_status)
        parser.assert_called_once()
        upload.refresh_from_db()
        self.assertEqual(statement_preview(upload)['rows'][0]['amount'], '12.34')
        self.assertFalse(Expense.objects.exists())

    def test_missing_or_changed_retained_source_cannot_confirm(self):
        for action in ('replace', 'delete', 'unverified'):
            with self.subTest(action=action):
                upload = self.stage()
                token = statement_preview(upload)['token']
                if action == 'replace': Path(upload.original_file.path).write_bytes(b'%PDF changed synthetic source')
                elif action == 'delete': Path(upload.original_file.path).unlink()
                else:
                    upload.extracted_payload.pop('source_sha256')
                    upload.save(update_fields=['extracted_payload'])
                self.assertFalse(statement_preview(upload)['can_confirm'])
                self.assertEqual(self.confirm(upload, token).status_code, 409)
                self.assertFalse(Expense.objects.exists())

    def test_document_center_retry_conflict_preserves_edited_statement(self):
        from copy import deepcopy
        from apps.expenses.services.statement_review import edit_statement_preview
        upload = self.stage()
        edit_statement_preview(upload, revision=0, edits=[{'index':0,'amount':'12.34'}])
        upload.refresh_from_db()
        before = deepcopy(upload.extracted_payload)
        response = self.client.post('/api/documents/review-queue/retry/',
            {'scope':'statement_document','id':upload.pk}, content_type='application/json')
        self.assertEqual(response.status_code, 409)
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload, before)
        self.assertFalse(Expense.objects.exists())

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-statement-review-synthetic-')))
        self.enterContext(override_settings(MEDIA_ROOT=root/'media', ALFRED_ABUSE_THROTTLE_DIR=str(root/'limits')))
        self.enterContext(_offline_fixture_patches())
        self.owner = get_user_model().objects.create_user(username='synthetic-review-owner')
        self.other = get_user_model().objects.create_user(username='synthetic-review-other')
        self.client.force_login(self.owner)

    def stage(self):
        return apply_parsed_statement_upload(user=self.owner, parsed=parsed_fixture(), statement_kind='bank_statement',
            statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF-1.4 synthetic retained source')).upload

    def confirm(self, upload, token=None):
        return self.client.post(f'/api/expenses/uploads/{upload.pk}/confirm/', {
            'token': token or statement_preview(upload)['token'], 'confirm': True}, content_type='application/json')

    def test_preview_and_source_persist_without_canonical_writes_then_confirmation_is_idempotent(self):
        upload = self.stage()
        self.assertEqual((BankAccount.objects.count(), Expense.objects.count()), (0, 0))
        self.assertTrue(Path(upload.original_file.path).exists())
        preview = statement_preview(upload)
        self.assertTrue(preview['can_confirm'])
        response = self.confirm(upload, preview['token'])
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['imported_count'], len(parsed_fixture().transactions))
        before = list(Expense.objects.values())
        again = self.confirm(upload, preview['token'])
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.json()['replayed'])
        self.assertEqual(list(Expense.objects.values()), before)
        upload.refresh_from_db()
        self.assertTrue(Path(upload.original_file.path).exists())
        self.assertEqual(upload.extracted_payload['import_review']['state'], 'confirmed')

    def test_corrections_preserve_original_and_invalidate_old_review(self):
        upload = self.stage()
        preview = statement_preview(upload)
        original = preview['rows'][0]['original']['amount']
        response = self.client.patch(f'/api/expenses/uploads/{upload.pk}/preview/', {
            'revision': 0, 'edits': [{'index': 0, 'amount': '123.45'}]}, content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['rows'][0]['original']['amount'], original)
        self.assertEqual(self.confirm(upload, preview['token']).status_code, 409)
        upload.refresh_from_db()
        self.assertEqual(self.confirm(upload).status_code, 200)
        self.assertEqual(Expense.objects.order_by('pk').first().amount, Decimal('123.45'))

    def test_owner_csrf_expiry_and_current_account_binding(self):
        upload = self.stage()
        token = statement_preview(upload)['token']
        outsider = Client(); outsider.force_login(self.other)
        self.assertEqual(outsider.get(f'/api/expenses/uploads/{upload.pk}/preview/').status_code, 404)
        self.assertEqual(outsider.post(f'/api/expenses/uploads/{upload.pk}/confirm/', {'token': token, 'confirm': True}, content_type='application/json').status_code, 404)
        guarded = Client(enforce_csrf_checks=True); guarded.force_login(self.owner)
        self.assertEqual(guarded.post(f'/api/expenses/uploads/{upload.pk}/confirm/', {'token': token, 'confirm': True}, content_type='application/json').status_code, 403)
        BankAccount.objects.create(user=self.owner, account_number=parsed_fixture().account_number, current_balance='999.00')
        self.assertEqual(self.confirm(upload, token).status_code, 409)
        self.assertEqual(Expense.objects.count(), 0)
        with patch('django.core.signing.time.time', return_value=0):
            expired_token = statement_preview(upload)['token']
        self.assertEqual(self.confirm(upload, expired_token).status_code, 409)

    def test_overlapping_statement_confirmed_after_review_makes_the_other_preview_stale(self):
        # WEALTH2-002: a preview depends on the account's existing rows; another source posting them invalidates it.
        BankAccount.objects.create(user=self.owner, account_number=parsed_fixture().account_number, current_balance='0.00')
        first, second = self.stage(), self.stage()
        stale = statement_preview(second)
        self.assertEqual(stale['duplicate_count'], 0)
        self.assertEqual(self.confirm(first).status_code, 200)
        posted = Expense.objects.count()
        self.assertEqual(self.confirm(second, stale['token']).status_code, 409)
        self.assertEqual(Expense.objects.count(), posted)
        second.refresh_from_db()
        fresh = statement_preview(second)
        self.assertEqual((fresh['duplicate_count'], fresh['new_count']), (posted, 0))
        response = self.confirm(second, fresh['token'])
        self.assertEqual((response.status_code, response.json()['imported_count']), (200, 0))
        self.assertEqual(Expense.objects.count(), posted)

    def test_provenance_failure_rolls_back_account_rows_and_confirmation_claim(self):
        upload = self.stage()
        token = statement_preview(upload)['token']
        with patch('apps.expenses.services.statement_evidence.StatementTransactionEvidence.objects.bulk_create',
                   side_effect=OperationalError('Synthetic receipt failure')):
            self.assertEqual(self.confirm(upload, token).status_code, 409)
        self.assertFalse(Expense.objects.exists())
        self.assertFalse(BankAccount.objects.exists())
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload['import_review']['state'], 'pending')
        self.assertEqual(self.confirm(upload, token).status_code, 200)

    def test_retry_only_replaces_preview_and_never_posts(self):
        upload = self.stage()
        old_id = upload.extracted_payload['import_review']['id']
        with patch('apps.expenses.services.statement_lifecycle.parse_bank_statement', return_value=parsed_fixture()):
            result = retry_statement_upload(upload)
        self.assertEqual(result.new_import_count, 0)
        self.assertNotEqual(result.upload.extracted_payload['import_review']['id'], old_id)
        self.assertFalse(BankAccount.objects.exists())
        self.assertFalse(Expense.objects.exists())

    def test_duplicate_reimport_is_reported_and_retains_both_sources(self):
        first = self.stage(); self.assertEqual(self.confirm(first).status_code, 200)
        second = self.stage()
        preview = statement_preview(second)
        self.assertEqual(preview['duplicate_count'], preview['row_count'])
        before = Expense.objects.count()
        response = self.confirm(second)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['imported_count'], 0)
        self.assertEqual(Expense.objects.count(), before)
        self.assertEqual(StatementUpload.objects.count(), 2)
        for source in (first, second): self.assertTrue(Path(source.original_file.path).exists())

    def test_confirmation_preserves_legacy_identity_and_canonical_cent_rounding(self):
        upload = self.stage()
        self.assertEqual(self.confirm(upload).status_code, 200)
        row = Expense.objects.get(statement_upload=upload)
        original = parsed_fixture().transactions[0]
        expected = build_transaction_fingerprint(bank_account=row.bank_account, **{
            field: getattr(original, field) for field in ('transaction_date', 'amount', 'direction',
                'external_reference', 'raw_description', 'closing_balance')})
        self.assertEqual(row.transaction_fingerprint, expected)
        self.assertEqual(row.amount, Decimal('2.68'))
        self.assertEqual(row.bank_account.current_balance, Decimal('10.01'))

    def test_a_card_statement_without_a_balance_keeps_the_cards_debt_and_still_finds_old_duplicates(self):
        """Audit 2026-12-22 (F17): the import saved 0 as the card's balance, so its debt left net worth."""
        from apps.expenses.services.financial_intelligence import build_financial_intelligence
        from apps.expenses.services.statement_import import _parse_credit_card_transactions
        def card(rows):
            parsed = parsed_fixture()
            parsed.transactions, parsed.statement_kind = rows, 'credit_card_statement'
            return apply_parsed_statement_upload(user=self.owner, parsed=parsed, statement_kind='credit_card_statement',
                statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF synthetic card')).upload
        account = BankAccount.objects.create(user=self.owner, bank_name='Synthetic', account_type='credit',
            account_number=parsed_fixture().account_number, current_balance=Decimal('-30000'))
        lines = ['01/03/2026| 10:15 SYNTHETIC GROCER 250.00', '02/03/2026| 11:15 SYNTHETIC FUEL 900.00']
        old_form = _parse_credit_card_transactions(lines[:1])
        for row in old_form: row.closing_balance = Decimal('0')  # how imports before this fix saved the first purchase
        self.assertEqual(self.confirm(card(old_form)).status_code, 200)
        BankAccount.objects.filter(pk=account.pk).update(current_balance=Decimal('-30000'))

        upload = card(_parse_credit_card_transactions(lines))
        preview = statement_preview(upload)
        self.assertEqual((preview['duplicate_count'], preview['new_count'], preview['proposed_closing_balance']), (1, 1, None))
        self.assertEqual(self.confirm(upload).status_code, 200)
        account.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal('-30000'))
        self.assertEqual(sorted(Expense.objects.values_list('amount', 'closing_balance')), [(Decimal('250.00'), Decimal('0.00')), (Decimal('900.00'), None)])
        self.assertEqual(build_financial_intelligence(self.owner)['balance_sheet']['total_liabilities'], 30000)

    def test_an_older_statement_does_not_replace_a_newer_balance(self):
        """Audit 2026-12-28: importing September after October put September's closing balance on the account."""
        def statement(day, closing, reference):
            parsed = parsed_fixture(closing=closing, reference=reference)
            parsed.transactions[0].transaction_date = day
            parsed.statement_start = parsed.statement_end = day
            return apply_parsed_statement_upload(user=self.owner, parsed=parsed, statement_kind='bank_statement',
                statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF synthetic ' + reference.encode())).upload
        self.assertEqual(self.confirm(statement(date(2026, 10, 20), Decimal('900.00'), 'OCT-1')).status_code, 200)
        older = statement(date(2026, 9, 20), Decimal('400.00'), 'SEP-1')
        self.assertIsNone(statement_preview(older)['proposed_closing_balance'])
        self.assertEqual(self.confirm(older).status_code, 200)
        account = BankAccount.objects.get(user=self.owner)
        self.assertEqual((account.current_balance, Expense.objects.count()), (Decimal('900.00'), 2))
        typed = self.client.post('/api/expenses/', {'bank_account': account.pk, 'amount': '10', 'closing_balance': '5',
            'transaction_date': '2026-08-01', 'description': 'Synthetic older entry'}, content_type='application/json')
        self.assertEqual(typed.status_code, 201, typed.content)
        account.refresh_from_db()
        self.assertEqual(account.current_balance, Decimal('900.00'))

    def test_two_equal_card_purchases_on_one_day_are_both_kept_and_still_found_again(self):
        """Audit 2026-12-28: two metro rides at the same fare printed without a balance were saved as one."""
        from apps.expenses.services.statement_import import _parse_credit_card_transactions
        def card():
            parsed = parsed_fixture()
            parsed.transactions, parsed.statement_kind = _parse_credit_card_transactions(
                ['01/09/2026| 10:15 SYNTHETIC RIDE 40.00', '01/09/2026| 18:40 SYNTHETIC RIDE 40.00']), 'credit_card_statement'
            return apply_parsed_statement_upload(user=self.owner, parsed=parsed, statement_kind='credit_card_statement',
                statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF synthetic card')).upload
        first = card()
        self.assertEqual((statement_preview(first)['duplicate_count'], statement_preview(first)['new_count']), (0, 2))
        self.assertEqual(self.confirm(first).status_code, 200)
        self.assertEqual(Expense.objects.count(), 2)
        for row in Expense.objects.all():  # a new category must not make a row look new or doubled
            self.assertEqual(self.client.patch(f'/api/expenses/{row.pk}/', {'category': 'travel'}, content_type='application/json').status_code, 200)
        self.assertEqual(len(set(Expense.objects.values_list('transaction_fingerprint', flat=True))), 2)
        self.assertEqual(statement_preview(card())['duplicate_count'], 2)

    def test_a_category_the_owner_corrected_is_used_for_the_next_statement(self):
        """Audit 2026-12-28: corrections on imported rows were ignored, because the category was guessed again from the bank's text."""
        def statement(day, reference):
            parsed = parsed_fixture(category='other', description='SYNTHETIC CORNER TRADERS', reference=reference)
            parsed.transactions[0].transaction_date = day
            parsed.transactions[0].merchant = parsed.transactions[0].company_name = parsed.transactions[0].counterparty = 'Synthetic Corner Traders'
            parsed.statement_start = parsed.statement_end = day
            upload = apply_parsed_statement_upload(user=self.owner, parsed=parsed, statement_kind='bank_statement',
                statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF synthetic ' + reference.encode())).upload
            self.assertEqual(self.confirm(upload).status_code, 200)
            return Expense.objects.get(statement_upload=upload)
        rows = [statement(date(2026, 9, day), f'TRADER-{day}') for day in (1, 8)]
        self.assertEqual({row.category for row in rows}, {'other'})
        for row in rows:
            self.client.patch(f'/api/expenses/{row.pk}/', {'category': 'groceries'}, content_type='application/json')
        self.assertEqual(statement(date(2026, 9, 15), 'TRADER-15').category, 'groceries')

    def test_retry_cannot_overwrite_confirmation_during_parsing(self):
        upload = self.stage()
        def finish_parsing(*args, **kwargs):
            self.assertEqual(self.confirm(upload).status_code, 200)
            return parsed_fixture()
        with patch('apps.expenses.services.statement_lifecycle.parse_bank_statement', side_effect=finish_parsing):
            with self.assertRaises(StatementReviewConflict):
                retry_statement_upload(upload)
        upload.refresh_from_db()
        self.assertEqual(upload.extracted_payload['import_review']['state'], 'confirmed')
        self.assertEqual(Expense.objects.filter(statement_upload=upload).count(), 1)

    def test_invalid_corrections_and_edited_preview_retry_preserve_draft(self):
        upload = self.stage()
        for value in ('NaN', 'Infinity', '-1', '1e40'):
            response = self.client.patch(f'/api/expenses/uploads/{upload.pk}/preview/', {
                'revision': 0, 'edits': [{'index': 0, 'amount': value}]}, content_type='application/json')
            self.assertEqual(response.status_code, 400)
        response = self.client.patch(f'/api/expenses/uploads/{upload.pk}/preview/', {
            'revision': 0, 'edits': [{'index': 0, 'amount': '12.34'}]}, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        upload.refresh_from_db()
        with self.assertRaises(StatementReviewConflict): retry_statement_upload(upload)
        self.assertEqual(statement_preview(upload)['rows'][0]['amount'], '12.34')
        self.assertFalse(Expense.objects.exists())

    def test_a_statement_with_no_account_number_offers_the_only_bank_account(self):
        # Audit V2: every row showed as New until the account was typed, though the owner had one account.
        upload = apply_parsed_statement_upload(user=self.owner, parsed=parsed_fixture(account=''), statement_kind='bank_statement',
            statement_file=SimpleUploadedFile('synthetic.pdf', b'%PDF-1.4 synthetic retained source')).upload
        BankAccount.objects.create(user=self.other, account_number='OTHER0001', current_balance='0.00')  # not the owner's
        page = self.client.get(f'/expenses/uploads/{upload.pk}/review/').content.decode()
        self.assertNotIn('statementSuggestedAccount', page)  # no account of the owner's own: nothing to offer
        BankAccount.objects.create(user=self.owner, account_number='TEST0001', current_balance='0.00')
        page = self.client.get(f'/expenses/uploads/{upload.pk}/review/').content.decode()
        self.assertIn('value="TEST0001"', page)
        self.assertIn('filled in your only bank account', page)
        self.assertFalse(statement_preview(upload)['can_confirm'])  # offered, not saved: the person saves, then confirms
        self.assertFalse(Expense.objects.exists())
        BankAccount.objects.create(user=self.owner, account_number='TEST0002', current_balance='0.00')
        page = self.client.get(f'/expenses/uploads/{upload.pk}/review/').content.decode()
        self.assertNotIn('statementSuggestedAccount', page)  # two accounts: ALFRED does not guess
