"""Synthetic original extraction, owner attestation and unchanged financial authority."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import F
from django.db import connection
from django.http import Http404
from django.test import Client, TestCase, override_settings

from apps.expenses.models import Expense, BankAccount
from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
from apps.investments.models import Investment, InvestmentImportDocument, InvestmentDocumentEvidence
from apps.investments.services import document_evidence as service
from alfred_ai.services.document_review import apply_correction, retry_review_item
from tests import test_canonical_evidence as fixtures


class InvestmentEvidenceTests(TestCase):
    def setUp(self):
        fixtures.CanonicalEvidenceTests.setUp(self)
        self.raw=dict(asset_name=self.investment.asset_name, institution='', asset_type='equity',account_number=self.investment.account_number,
            invested_amount='2000.0100',current_value='2345.6700',monthly_sip='123.4500')
        self.document=InvestmentImportDocument.objects.create(user=self.owner,file_name='synthetic-portfolio.pdf',
            uploaded_file=SimpleUploadedFile('synthetic-portfolio.pdf',b'%PDF-SYNTHETIC-PORTFOLIO'),
            parser_status='parsed',extracted_payload={'investments':[deepcopy(self.raw)],'ocr':'SYNTHETIC-DO-NOT-DISCLOSE'},
            extracted_text='SYNTHETIC-RAW-DOCUMENT-NOT-FOR-MODELS')
        self.document.linked_investments.add(self.investment)
        service.capture_import(self.document,[self.investment],extraction=[self.raw])

    def current(self): return service.evidence(self.owner,self.document.pk,self.investment.pk)

    def endpoint(self): return f'/api/ai/investment-evidence/{self.document.pk}/{self.investment.pk}/'

    def confirm(self, fields=None, *, method='post', revision=None, **values):
        return getattr(self.client,method)(self.endpoint(),json.dumps(dict(revision=revision or self.current()['revision'],
            fields=fields if fields is not None else ['current_value'],confirm=True)|values),content_type='application/json')

    def test_individual_confirmation_preserves_originals_and_all_financial_rows_and_baseline(self):
        models=(Investment,Expense,BankAccount,type(self.owner))
        before=[list(model.objects.order_by('pk').values()) for model in models]
        baseline=resolve_canonical_financial_baseline(self.owner,fresh=True)['decimal_amounts']
        self.assertEqual(self.current()['fields']['current_value']['original'],'2345.6700')
        response=self.confirm(); self.assertEqual(response.status_code,200)
        result=response.json(); self.assertEqual(result['fields']['current_value']['verification'],'owner_confirmed')
        self.assertEqual(result['fields']['monthly_sip']['verification'],'needs_owner_review')
        self.assertIsNone(result['fields']['current_value']['currency'])
        self.assertEqual([list(model.objects.order_by('pk').values()) for model in models],before)
        self.assertEqual(resolve_canonical_financial_baseline(self.owner,fresh=True)['decimal_amounts'],baseline)
        self.assertFalse(Path(settings.ALFRED_MEMORY_DIR).exists())
        self.assertIn('no-store',response['Cache-Control'])

    def test_a_holding_confirmed_before_value_dates_existed_stays_confirmed(self):
        """Audit 2026-12-22: the saved fingerprint covers every column, so a new blank one would undo each confirmation."""
        for recorded in (None,date(2026,3,31)):
            Investment.objects.filter(pk=self.investment.pk).update(value_date=recorded)
            with patch.object(service,'_digest',wraps=service._digest) as digest: self.current()
            record=next(call.args[0]['record'] for call in digest.call_args_list if isinstance(call.args[0],dict) and 'record' in call.args[0])
            self.assertEqual('value_date' in record,recorded is not None)

    def test_invalid_or_implicit_confirmation_is_rejected_without_any_receipt_mutation(self):
        before=list(InvestmentDocumentEvidence.objects.values())
        for fields in ([],['unknown'],['current_value','current_value'],True,[{}]):
            with self.subTest(fields=fields): self.assertEqual(self.confirm(fields).status_code,400)
        for value in (False,'true',1,None):
            self.assertEqual(self.confirm(confirm=value).status_code,400)
        self.assertEqual(list(InvestmentDocumentEvidence.objects.values()),before)

    def test_owner_only_api_citation_download_and_csrf(self):
        detail=self.current()
        self.assertEqual(self.client.get(detail['citation_url']).status_code,200)
        download=self.client.get(detail['source_download_url']); self.addCleanup(download.close)
        self.assertEqual(download.status_code,200)
        for actor in (None,self.other):
            client=Client()
            if actor: client.force_login(actor)
            for url in (self.endpoint(),detail['citation_url'],detail['source_download_url']):
                self.assertIn(client.get(url).status_code,(302,403,404))
            self.assertIn(client.post(self.endpoint(),dict(revision=detail['revision'],fields=['current_value'],confirm=True),content_type='application/json').status_code,(403,404))
        client=Client(enforce_csrf_checks=True); client.force_login(self.owner)
        data=dict(revision=detail['revision'],fields=['current_value'],confirm=True)
        self.assertEqual(client.post(self.endpoint(),data,content_type='application/json').status_code,403)
        client.get(detail['citation_url'])
        self.assertEqual(client.post(self.endpoint(),data,content_type='application/json',HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value).status_code,200)

    def test_no_raw_text_account_or_private_model_content_in_new_api(self):
        self.investment.account_number='SYNTHETIC-PRIVATE-ACCOUNT'; self.investment.save()
        response=self.client.get(self.endpoint()); self.assertEqual(response.status_code,200)
        for secret in ('SYNTHETIC-DO-NOT-DISCLOSE','SYNTHETIC-RAW-DOCUMENT','SYNTHETIC-PRIVATE-ACCOUNT'):
            self.assertNotIn(secret,response.content.decode())
        self.assertFalse(Path(settings.ALFRED_MEMORY_DIR).exists())

    def test_correction_uses_existing_workflow_current_precedence_and_immutable_parser_values(self):
        original=deepcopy(InvestmentDocumentEvidence.objects.get().source_values);before=list(Investment.objects.values())
        apply_correction(self.owner,scope='investment_document',document_id=self.document.pk,corrections={'current_value':'3456.78'})
        self.assertEqual(list(Investment.objects.values()),before)
        self.assertEqual(self.current()['fields']['current_value']['original'],'2345.6700')
        self.assertEqual(InvestmentDocumentEvidence.objects.get().source_values,original)
        self.document.refresh_from_db();self.assertEqual(self.document.extracted_payload['import_review']['candidate'][0]['current_value'],'3456.78')

    def test_retry_preserves_first_original_and_existing_accepted_correction(self):
        from apps.investments.services.import_review import InvestmentReviewConflict
        original=deepcopy(InvestmentDocumentEvidence.objects.get().source_values);before=list(Investment.objects.values())
        apply_correction(self.owner,scope='investment_document',document_id=self.document.pk,corrections={'current_value':'3456.78'})
        with patch('alfred_ai.services.document_review.portfolio_intelligence_service.parse_portfolio_document') as parser:
            with self.assertRaises(InvestmentReviewConflict):retry_review_item(self.owner,scope='investment_document',document_id=self.document.pk)
            parser.assert_not_called()
        self.assertEqual(list(Investment.objects.values()),before);self.assertEqual(InvestmentDocumentEvidence.objects.get().source_values,original)

    def test_record_edit_source_replacement_and_partial_parse_invalidate_receipts(self):
        self.confirm(); stale=self.current()['revision']
        Investment.objects.filter(pk=self.investment.pk).update(current_value='4567.89')
        self.assertEqual(self.current()['fields']['current_value']['verification'],'needs_owner_review')
        self.assertEqual(self.confirm(revision=stale).status_code,409)
        self.confirm(); stale=self.current()['revision']
        Path(self.document.uploaded_file.path).write_bytes(b'%PDF-SYNTHETIC-REPLACEMENT')
        self.assertEqual(self.confirm(revision=stale).status_code,409)
        self.document.extracted_payload['preview_only']=True; self.document.save()
        self.assertFalse(self.current()['review_allowed']); self.assertEqual(self.confirm().status_code,409)

    def test_missing_or_deleted_source_does_not_remain_confirmed(self):
        self.confirm(); Path(self.document.uploaded_file.path).unlink()
        self.assertFalse(self.current()['review_allowed'])
        self.assertEqual(self.current()['fields']['current_value']['verification'],'source_unavailable')
        self.assertEqual(self.confirm(method='delete').status_code,200)
        self.document.delete()
        self.assertEqual(self.client.get(self.endpoint()).status_code,404)
        self.assertEqual(InvestmentDocumentEvidence.objects.count(),0)

    def test_revocation_is_field_scoped_and_rejects_aba_reuse(self):
        self.confirm(list(service.FIELDS)); stale=self.current()['revision']
        result=self.confirm(['current_value'],method='delete').json()
        self.assertEqual(result['fields']['current_value']['verification'],'needs_owner_review')
        self.assertEqual(result['fields']['monthly_sip']['verification'],'owner_confirmed')
        self.assertEqual(self.confirm(revision=stale).status_code,409)
        self.assertEqual(self.confirm().status_code,200)

    def test_legacy_records_do_not_gain_invented_original_extraction(self):
        InvestmentDocumentEvidence.objects.all().delete()
        self.assertEqual(self.current()['fields']['current_value']['original_status'],'not_retained')
        self.assertEqual(self.confirm().status_code,200)
        self.assertEqual(InvestmentDocumentEvidence.objects.get().source_values,{})

    def test_reimport_and_ambiguous_rows_never_overwrite_first_snapshot(self):
        raw=deepcopy(self.raw); raw['current_value']='1.23'
        service.capture_import(self.document,[self.investment],extraction=[raw])
        self.assertEqual(self.current()['fields']['current_value']['original'],'2345.6700')
        InvestmentDocumentEvidence.objects.all().delete()
        service.capture_import(self.document,[self.investment],extraction=[self.raw,raw])
        self.assertEqual(self.current()['fields']['current_value']['original_status'],'not_retained')

    def test_parent_ownership_and_unlinked_or_deleted_holding_are_denied(self):
        foreign=Investment.objects.create(user=self.other,asset_type='equity',asset_name='SYNTHETIC-FOREIGN')
        self.document.linked_investments.add(foreign)
        self.assertEqual(self.client.get(self.endpoint()).status_code,404)
        self.document.linked_investments.remove(foreign)
        self.investment.delete()
        proof=InvestmentDocumentEvidence.objects.get(); self.assertIsNone(proof.investment_id)
        self.assertEqual(proof.source_values['current_value'],'2345.6700')
        with self.assertRaises(Http404): service.evidence(self.owner,self.document.pk,proof.original_investment_id)

    def test_generation_compare_and_swap_rejects_a_concurrent_confirmation(self):
        revision=self.current()['revision']; original=service._state
        def changed(*args):
            result=original(*args)
            InvestmentDocumentEvidence.objects.update(review_generation=F('review_generation')+1)
            return result
        with patch.object(service,'_state',side_effect=changed), self.assertRaises(service.EvidenceConflict):
            service.review(self.owner,self.document.pk,self.investment.pk,revision=revision,fields=['current_value'],confirm=True)
        self.assertEqual(InvestmentDocumentEvidence.objects.get().reviewed_fields,{})

    def test_revision_binds_displayed_snapshot_when_an_edit_races_the_initial_read(self):
        owned=service._owned
        def changed(*args,**kwargs):
            document,row=owned(*args,**kwargs)
            Investment.objects.filter(pk=row.pk).update(current_value='3456.78')
            return document,row
        with patch.object(service,'_owned',side_effect=changed): stale=self.current()
        self.assertEqual(stale['fields']['current_value']['current'],'2345.67')
        self.assertEqual(self.confirm(revision=stale['revision']).status_code,409)
        self.assertEqual(InvestmentDocumentEvidence.objects.get().reviewed_fields,{})

    def test_renamed_holding_retains_original_field_evidence_without_inheriting_confirmation(self):
        before=list(Investment.objects.values());original=deepcopy(InvestmentDocumentEvidence.objects.get().source_values)
        apply_correction(self.owner,scope='investment_document',document_id=self.document.pk,corrections={'asset_name':'SYNTHETIC-RENAMED-HOLDING'})
        self.assertEqual(list(Investment.objects.values()),before);self.assertEqual(InvestmentDocumentEvidence.objects.get().source_values,original)
        self.document.refresh_from_db();self.assertEqual(self.document.extracted_payload['import_review']['candidate'][0]['asset_name'],'SYNTHETIC-RENAMED-HOLDING')

    def test_failed_receipt_capture_rolls_back_new_imported_financial_records(self):
        from apps.investments.services.import_review import stage_investment_document,investment_preview
        from tests.investment_review_fixture import confirm_fixture
        raw=dict(asset_name='SYNTHETIC-ATOMIC-IMPORT',asset_type='equity',current_value='2.675')
        document=stage_investment_document(user=self.owner,parsed={'investments':[raw]},upload_file=SimpleUploadedFile('synthetic.pdf',b'%PDF synthetic'))
        before=list(Investment.objects.values())
        with patch('apps.investments.services.import_review.capture_import',side_effect=RuntimeError('synthetic-metadata-failure')):
            with self.assertRaises(RuntimeError):confirm_fixture(self.owner,document)
        self.assertEqual(list(Investment.objects.values()),before);document.refresh_from_db()
        self.assertEqual(document.extracted_payload['import_review']['state'],'pending')

    def test_new_upload_captures_exact_parser_value_without_automatic_confirmation(self):
        from alfred_ai.services.upload_limits import begin_upload_writes
        raw=dict(asset_name='SYNTHETIC-NEW-IMPORT',institution='',current_value='2.675')
        baseline=len(connection.atomic_blocks)
        def parsed(*args,**kwargs):
            self.assertEqual(len(connection.atomic_blocks),baseline)
            begin_upload_writes()
            return dict(investments=[raw],payload={'investments':[raw]})
        with patch('apps.investments.views.portfolio_intelligence_service.parse_portfolio_document',side_effect=parsed):
            response=self.client.post('/api/investments/import-pdf/',{'file':SimpleUploadedFile('synthetic.pdf',b'%PDF-SYNTHETIC',content_type='application/pdf')})
        self.assertEqual(response.status_code,201)
        self.assertFalse(Investment.objects.filter(asset_name=raw['asset_name']).exists())
        from tests.investment_review_fixture import confirm_fixture
        document=InvestmentImportDocument.objects.get(pk=response.json()['upload']['id']);confirm_fixture(self.owner,document)
        row=Investment.objects.get(asset_name=raw['asset_name'])
        proof=InvestmentDocumentEvidence.objects.get(investment=row)
        self.assertEqual(str(row.current_value),'2.68'); self.assertEqual(proof.source_values['current_value'],'2.675')
        self.assertEqual(proof.reviewed_fields,{})

    def test_oversized_or_failed_source_has_safe_html_and_api_errors(self):
        with override_settings(ALFRED_UPLOAD_FILE_BYTES=8):
            for url in (self.endpoint(),self.current_citation(),f'/ai/financial-records/investment/{self.investment.pk}/'):
                response=self.client.get(url); self.assertEqual(response.status_code,413)
                self.assertNotIn('SYNTHETIC-DO-NOT-DISCLOSE',response.content.decode())
        with patch.object(service,'evidence',side_effect=RuntimeError('SYNTHETIC-PRIVATE-ERROR C:/private/ocr.pdf')):
            response=self.client.get(self.current_citation())
        self.assertEqual(response.status_code,503); self.assertTrue(response.json()['error_id'])
        self.assertNotIn('SYNTHETIC-PRIVATE-ERROR',response.content.decode())

    def current_citation(self): return f'/documents/investments/{self.document.pk}/records/{self.investment.pk}/'

    def test_snapshot_capture_rejects_foreign_rows_atomically(self):
        other=Investment.objects.create(user=self.other,asset_type='equity',asset_name='SYNTHETIC-FOREIGN')
        second=Investment.objects.create(user=self.owner,asset_type='equity',asset_name='SYNTHETIC-SECOND')
        before=list(InvestmentDocumentEvidence.objects.values())
        with self.assertRaises(ValueError): service.capture_import(self.document,[second,other])
        self.assertEqual(list(InvestmentDocumentEvidence.objects.values()),before)
