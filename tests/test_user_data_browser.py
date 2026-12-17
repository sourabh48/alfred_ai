"""Real-page acceptance of synthetic financial data and its explanations."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import threading
import time
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.cache import cache
from django.core.handlers.base import BaseHandler
from django.db import connection
from django.test import override_settings

from apps.expenses.models import Expense
from scripts.exercise_materialized_cache_traffic import _offline_fixture_patches
from tests import test_document_review_browser as browser_support
from tests.user_acceptance_scenario import PASSWORD, month_start, seed_acceptance_user


# History switched off on this PC (renamed from 'Unavailable · operator ...' on 2026-11-14) or not loaded ('Unavailable · reload').
HISTORY_OFF_OR_UNAVAILABLE = ('Switched off on this PC', 'Unavailable')
# WCAG text and control-boundary contrast of every visible text node under the given root ids (blended backgrounds).
CONTRAST_AUDIT = r'''const roots=arguments[0], failures=[], manual=[], checked=[];
            const rgba=s=>s.match(/[\d.]+/g).map(Number);
            const blend=(f,b)=>f.slice(0,3).map((v,i)=>v*(f[3]??1)+b[i]*(1-(f[3]??1)));
            const lum=c=>c.map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4}).reduce((s,v,i)=>s+v*[.2126,.7152,.0722][i],0);
            const ratio=(a,b)=>(Math.max(lum(a),lum(b))+.05)/(Math.min(lum(a),lum(b))+.05);
            if(Math.abs(ratio([0,0,0],[255,255,255])-21)>1e-9)throw Error('Contrast arithmetic');
            const seen=new Set();
            function inspect(e,text){
                const s=getComputedStyle(e);if(!e.getClientRects().length||s.visibility!=='visible'||!text.trim()||e.closest('details:not([open]) > :not(summary)'))return;  // closed details keep stale boxes
                const key=e; if(seen.has(key))return;seen.add(key);
                const placeholder=e.matches('input,textarea')&&!e.value&&e.placeholder;
                const ink=placeholder?getComputedStyle(e,'::placeholder'):s;
                let bg=[255,255,255], chain=[], reason='';
                for(let p=e;p;p=p.parentElement)chain.unshift(p);
                for(const p of chain){const c=getComputedStyle(p);
                    if(c.backgroundImage!=='none'||Number(c.opacity)!==1)reason='gradient/image/opacity';
                    bg=blend(rgba(c.backgroundColor),bg);}
                const record={panel:e.closest(roots.map(id=>'#'+id).join(','))?.id,
                    tag:e.tagName,id:e.id,text:text.trim().slice(0,100),color:ink.color,background:bg,placeholder:!!placeholder};
                if(reason){manual.push({...record,reason});return;}
                const minimum=parseFloat(s.fontSize)>=24||(parseFloat(s.fontSize)>=18.666&&Number(s.fontWeight)>=700)?3:4.5;
                const foreground=rgba(ink.color);if(placeholder)foreground[3]=(foreground[3]??1)*Number(ink.opacity);
                const value=ratio(blend(foreground,bg),bg);
                checked.push({...record,ratio:value,minimum});if(value+1e-6<minimum)failures.push(checked.at(-1));
                if(e.matches('input:not([type="checkbox"]):not([type="radio"]),select,textarea')&&!e.disabled){
                    const boundary=ratio(blend(rgba(s.borderTopColor),bg),bg);
                    const row={...record,kind:'control boundary',ratio:boundary,minimum:3};
                    checked.push(row);if(boundary+1e-6<3)failures.push(row);
                }
            }
            for(const id of roots){const root=document.getElementById(id);if(!root)continue;
                const walk=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);let n;
                while(n=walk.nextNode())if(!['SCRIPT','STYLE','OPTION'].includes(n.parentElement.tagName))inspect(n.parentElement,n.textContent);
                root.querySelectorAll('input,select,textarea').forEach(e=>inspect(e,e.value||e.placeholder||'[empty control]'));}
            return {checked,failures,manual};'''


@unittest.skipUnless(browser_support.RUN_BROWSER_TESTS, "Set ALFRED_RUN_BROWSER_TESTS=true to run browser acceptance.")
class UserDataBrowserTests(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.common.exceptions import StaleElementReferenceException
        cls.By = By
        cls.active_requests = 0
        cls.request_lock = threading.Lock()
        # Only legacy direct test runs share one memory connection; file-backed browser runs must stay concurrent.
        shared_memory = connection.vendor == 'sqlite' and connection.creation.is_in_memory_db(str(connection.settings_dict['NAME']))
        cls.request_turn = threading.Lock() if shared_memory else nullcontext()
        original_get_response = BaseHandler.get_response

        def tracked_response(handler, request):
            with cls.request_lock:
                cls.active_requests += 1
            try:
                with cls.request_turn:
                    return original_get_response(handler, request)
            finally:
                with cls.request_lock:
                    cls.active_requests -= 1

        tracker = patch.object(BaseHandler, "get_response", tracked_response)
        tracker.start()
        cls.addClassCleanup(tracker.stop)
        cls.browser = browser_support.DocumentReviewBrowserTests._create_driver(webdriver)
        cls.browser.set_window_size(1440, 1200)
        cls.wait = WebDriverWait(cls.browser, 20, ignored_exceptions=(StaleElementReferenceException,))

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "browser", None):
            cls.browser.quit()
        super().tearDownClass()

    def setUp(self):
        self.browser.set_window_size(1440, 1200)
        directory = self.enterContext(TemporaryDirectory(prefix="alfred-browser-invite-limits-", ignore_cleanup_errors=True))
        # Sibling stores, as in settings.py: the temporary parent is not private, so it cannot itself be a store.
        # No model engine, as in CI: a test that needs one must fake it, or it fails here too, not only in CI.
        self.enterContext(override_settings(ALFRED_FAMILY_INVITE_THROTTLE_DIR=str(Path(directory) / 'family-invites'),
            ALFRED_ABUSE_THROTTLE_DIR=str(Path(directory) / 'runtime-limits'), ALFRED_OLLAMA_PORT=9))
        self.browser.get("about:blank")
        cache.clear()
        self.offline = _offline_fixture_patches()
        self.addCleanup(self.offline.close)
        self.scenario = seed_acceptance_user(self.client)
        self.browser.delete_all_cookies()
        self.artifacts = Path(os.environ.get("ALFRED_BROWSER_ARTIFACT_DIR", "artifacts/browser")) / "user-data"
        self.artifacts.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        result = getattr(getattr(self, "_outcome", None), "result", None)
        if result and any(self in (test, getattr(test, "test_case", None)) for test, _ in result.failures + result.errors):  # Sub-test failures are recorded under the sub-test.
            browser_support.DocumentReviewBrowserTests._capture_browser_artifacts(self, self.browser, failed=True)
        self.browser.get("about:blank")
        # Drain real live-server requests before TransactionTestCase flushes
        # users and sessions; navigation can abort a fetch while its server
        # handler is still completing the response.
        from selenium.webdriver.support.ui import WebDriverWait
        WebDriverWait(self.browser, max(20, settings.ALFRED_UPLOAD_PARSER_SECONDS) + 10).until(
            lambda _: self.active_requests == 0)
        super().tearDown()

    def clear_cookies(self):
        # A request from the page just left (a keepalive client-log POST survives navigation) can answer after the cookies are
        # cleared, and the session is saved on every request, so it put the old sign-in back (CI #340, #341). Drain first, on a
        # same-site page with no scripts: cookies are deleted only for the site the browser is on, so not from about:blank.
        self.browser.get(self.live_server_url + "/static/synthetic-no-scripts.txt")
        self.settle_page()
        self.browser.delete_all_cookies()

    def settle_page(self):
        # Hosted runners took up to 20 s for /documents/ load calls (run 42008167396); a click made
        # meanwhile queued behind them and missed the 20 s wait.
        from selenium.webdriver.support.ui import WebDriverWait
        WebDriverWait(self.browser, max(20, settings.ALFRED_UPLOAD_PARSER_SECONDS) + 10).until(
            lambda _: self.active_requests == 0)

    def login(self, username="acceptance_demo"):
        self.browser.get(self.live_server_url + "/login/")
        self.browser.find_element(self.By.NAME, "username").send_keys(username)
        self.browser.find_element(self.By.NAME, "password").send_keys(PASSWORD)
        self.wait.until(lambda driver: driver.execute_script("return !document.getAnimations().some(a => a.playState === 'running' && a.effect?.target?.closest('.auth-panel'))"))
        self.memory_click('form.row.g-3 button[type="submit"]')
        self.wait.until(lambda driver: driver.find_elements(self.By.ID, "dashboardPeriodNote"))
        self.wait.until(lambda driver: self.text("dashboardPeriodNote") and "Loading" not in self.text("dashboardPeriodNote"))
        self.wait.until(lambda driver: self.text("dashboardSummaryCards"))

    def wait_outside_turn(self, event, seconds):
        # A request held open by a test gives up its turn while it waits, so the page's other requests still run
        # one at a time: two at once on the shared in-memory SQLite connection fail with "API misuse".
        turn = type(self).request_turn
        if not hasattr(turn, 'release'):
            return event.wait(seconds)
        turn.release()
        try:
            return event.wait(seconds)
        finally:
            turn.acquire()

    def lose_session(self):
        from django.contrib.sessions.models import Session
        cookie=self.browser.get_cookie(settings.SESSION_COOKIE_NAME)
        # A pending authorized response can renew a removed browser cookie, so end the session itself too.
        Session.objects.filter(session_key=cookie['value']).delete()
        self.browser.delete_cookie(settings.SESSION_COOKIE_NAME)

    def text(self, element_id, by=None):
        from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
        try:
            if element_id == 'intelligenceAnswers' and by is None:  # sources start collapsed (owner 2026-11-26); open them to read them
                self.browser.execute_script("document.querySelectorAll('#intelligenceAnswers details.conversation-evidence').forEach(d=>{d.open=true})")
            return self.browser.find_element(by or self.By.ID, element_id).text
        except WebDriverException as error:
            # ChromeDriver can report a just-replaced element this way instead of as stale.
            if "does not belong to the document" in str(error):
                raise StaleElementReferenceException(str(error)) from error
            raise

    def gone(self, element):
        """Wait condition: the element was replaced. ChromeDriver may say so without a stale-element error."""
        from selenium.common.exceptions import StaleElementReferenceException, WebDriverException
        def replaced(_):
            try:
                element.is_enabled()
                return False
            except StaleElementReferenceException:
                return True
            except WebDriverException as error:
                if "does not belong to the document" in str(error):
                    return True
                raise
        return replaced

    def memory_post(self,path,payload,csrf=True):
        return self.browser.execute_async_script('''
            const [path,payload,csrf,done]=arguments;
            const headers={'Content-Type':'application/json'};
            if(csrf) headers['X-CSRFToken']=decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('csrftoken=')).split('=')[1]);
            fetch('/api/ai/memories/'+path+'/',{method:'POST',headers,body:JSON.stringify(payload)})
              .then(async response=>done({status:response.status,data:await response.json(),cache:response.headers.get('Cache-Control')}));
        ''',path,payload,csrf)

    def assert_hidden(self, by, value):
        # find_element opens the page tab holding the element first, so this checks the page's own logic.
        self.assertFalse(self.browser.find_element(by, value).is_displayed())

    def open_answer_options(self):
        panel=self.browser.find_element(self.By.ID,'intelligenceOptions')
        if not panel.get_attribute('open'):
            self.memory_click('#intelligenceOptions > summary')

    def source_link(self,selector):
        # Sources start collapsed (owner 2026-11-26): open the panel holding the link, as the owner would.
        link=self.browser.find_element(self.By.CSS_SELECTOR,selector)
        self.browser.execute_script("const d=arguments[0].tagName==='SUMMARY'?null:arguments[0].closest('#intelligenceAnswers details.conversation-evidence'); if(d) d.open=true;",link)
        return link

    def memory_click(self,selector):
        from selenium.common.exceptions import ElementClickInterceptedException, NoSuchElementException, StaleElementReferenceException

        def click_when_uncovered(_):
            try:
                element=self.browser.find_element(self.By.CSS_SELECTOR,selector)
                if element.get_attribute('id') == 'intelligenceWebSearch':
                    self.open_answer_options()
                # Sources start collapsed (owner 2026-11-26): open the panel holding the link, as the owner would.
                self.browser.execute_script("const d=arguments[0].tagName==='SUMMARY'?null:arguments[0].closest('#intelligenceAnswers details.conversation-evidence'); if(d) d.open=true;",element)
                self.browser.execute_script("arguments[0].scrollIntoView({behavior:'instant',block:'center'});",element)
                if not element.is_displayed() or not element.is_enabled():
                    return False
                element.click()
            except (ElementClickInterceptedException, NoSuchElementException, StaleElementReferenceException):
                return False
            return True

        self.wait.until(click_when_uncovered)

    def test_diagnostics_explicit_inference_retry_mobile_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        self.login()
        with patch('alfred_ai.diagnostics_views.benchmark_local_ai', return_value=[{
                'label': 'Local chat', 'state': 'error', 'detail': 'Synthetic local model outage.', 'elapsed_seconds': .1}]) as probe:
            self.browser.get(self.live_server_url + '/settings/diagnostics/')
            self.wait.until(lambda _: 'Unverified until tested' in self.browser.find_element(self.By.TAG_NAME, 'body').text)
            probe.assert_not_called()
            self.browser.find_element(self.By.CSS_SELECTOR, 'main form button').send_keys(Keys.ENTER)
            self.wait.until(lambda _: 'Synthetic local model outage.' in self.browser.execute_script('return document.body.innerText'))
            self.settle_page()
            probe.assert_called_once_with()
            self.browser.find_element(self.By.CSS_SELECTOR, 'main form button').send_keys(Keys.ENTER)
            self.wait.until(lambda _: 'Wait one minute and retry' in self.browser.execute_script('return document.body.innerText'))
            self.settle_page()
            probe.assert_called_once_with()
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width, theme=theme, **audit))
                (self.artifacts/'diagnostics-accessibility.json').write_text(json.dumps(findings, indent=2), encoding='utf-8')
                self.assertEqual(audit['violations'], [])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'diagnostics-{width}-{theme}.png'))

    def test_statement_upload_review_correction_confirm_and_reopen(self):
        from decimal import Decimal
        from apps.expenses.models import BankAccount, Expense, StatementUpload
        from tests.test_statement_metadata_security import statement_pdf
        self.login()
        owner = self.scenario['user']
        before = Expense.objects.filter(user=owner).count()
        account_count = BankAccount.objects.filter(user=owner).count()
        source = self.artifacts/'synthetic-reviewed-statement.pdf'
        source.write_bytes(statement_pdf('HDFC BANK', 'MR SYNTHETIC OWNER', 'Account No: 999888777666',
            'Statement From: 01/09/2026 To: 30/09/2026',
            '01/09/26 UPI SYNTHETIC SHOP REF1234567890 01/09/26 125.50 874.50'))
        self.browser.get(self.live_server_url+'/expenses/')
        self.browser.find_element(self.By.ID, 'statementFile').send_keys(str(source.resolve()))
        self.memory_click('#uploadStatementBtn')
        self.wait.until(lambda _: StatementUpload.objects.filter(user=owner, file_name=source.name).exists())
        upload = StatementUpload.objects.get(user=owner, file_name=source.name)
        self.assertEqual(Expense.objects.filter(user=owner).count(), before)
        self.assertEqual(BankAccount.objects.filter(user=owner).count(), account_count)
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'a[href="/expenses/uploads/{upload.pk}/review/"]'))
        self.memory_click(f'a[href="/expenses/uploads/{upload.pk}/review/"]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'reviewAmount0'))
        amount = self.browser.find_element(self.By.ID, 'reviewAmount0')
        amount.clear(); amount.send_keys('120.25')
        self.memory_click('button[value="save"]')
        # The save reloads the page; read the field in one page script so a node from the old page is never probed.
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('input[name=revision]')?.value === '1'"))
        self.assertEqual(Expense.objects.filter(user=owner).count(), before)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width, theme=theme, **audit))
                (self.artifacts/'statement-review-accessibility.json').write_text(json.dumps(findings, indent=2), encoding='utf-8')
                self.assertEqual(audit['violations'], [])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'statement-review-{width}-{theme}.png'))
        self.memory_click('input[name="reviewed"]')
        self.memory_click('button[value="confirm"]')
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('main')?.innerText.includes('This preview was confirmed')"))
        self.assertEqual(Expense.objects.filter(user=owner).count(), before+1)
        self.assertEqual(Expense.objects.get(statement_upload=upload).amount, Decimal('120.25'))
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('main')?.innerText.includes('This preview was confirmed')"))
        self.assertEqual(Expense.objects.filter(user=owner).count(), before+1)
        self.assertTrue(Path(upload.original_file.path).is_file())
        self.browser.save_screenshot(str(self.artifacts/'statement-review-confirmed.png'))

    def test_loan_upload_review_correction_confirmation_and_reopen(self):
        from decimal import Decimal
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait
        from apps.loans.models import Loan, LoanImportDocument
        from tests.test_statement_metadata_security import statement_pdf
        self.login()
        owner = self.scenario['user']
        before = Loan.objects.filter(user=owner).count()
        source = self.artifacts/'synthetic-reviewed-loan.pdf'
        source.write_bytes(statement_pdf('HDFC PERSONAL LOAN', 'Loan Account No: SYNTHETICREVIEW42',
            'Principal Amount: 10000.015', 'Outstanding Balance: 8000.005', 'EMI: 500.005',
            'ROI: 10.5%', 'Tenure: 24 Months', 'Start Date: 01/01/2025', 'Currency: INR'))
        self.browser.get(self.live_server_url+'/loans/')
        self.browser.find_element(self.By.ID, 'loanPdfFile').send_keys(str(source.resolve()))
        self.memory_click('#loanImportBtn')
        # The parser may use its whole time limit (OCR on a short text PDF), as the other upload tests allow for.
        WebDriverWait(self.browser, max(20, settings.ALFRED_UPLOAD_PARSER_SECONDS) + 10).until(
            lambda _: LoanImportDocument.objects.filter(user=owner, file_name=source.name).exists())
        document = LoanImportDocument.objects.get(user=owner, file_name=source.name)
        self.assertEqual(Loan.objects.filter(user=owner).count(), before)
        link = f'a[href="/loans/import-uploads/{document.pk}/review/"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.memory_click(link)
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'loanReview0-emi'))
        emi = self.browser.find_element(self.By.ID, 'loanReview0-emi')
        emi.clear(); emi.send_keys('450.25')
        self.memory_click('button[value="save"]')
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('input[name=revision]')?.value === '1'"))
        self.assertEqual(Loan.objects.filter(user=owner).count(), before)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width, theme=theme, **audit))
                (self.artifacts/'loan-review-accessibility.json').write_text(json.dumps(findings, indent=2), encoding='utf-8')
                self.assertEqual(audit['violations'], [], findings[-1])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'loan-review-{width}-{theme}.png'))
        self.browser.find_element(self.By.CSS_SELECTOR, 'input[name="reviewed"]').send_keys(Keys.SPACE)
        self.memory_click('button[value="confirm"]')
        self.wait.until(lambda _: 'Loan review confirmed.' in self.text('main', self.By.TAG_NAME))
        loan = Loan.objects.get(user=owner, loan_account_number='SYNTHETICREVIEW42')
        self.assertEqual((loan.principal, loan.emi, loan.remaining_balance), (Decimal('10000.02'), Decimal('450.25'), Decimal('8000.01')))
        self.browser.refresh()
        self.wait.until(lambda _: 'Loan review confirmed.' in self.text('main', self.By.TAG_NAME))
        self.assertEqual(Loan.objects.filter(user=owner).count(), before+1)
        self.browser.save_screenshot(str(self.artifacts/'loan-review-confirmed.png'))
        self.memory_click('main a[href="/loans/"]')
        self.wait.until(lambda _: 'SYNTHETICREVIEW42' in self.text('loanTableBody'))
        self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.memory_click(link)
        self.wait.until(lambda _: 'Loan review confirmed.' in self.text('main', self.By.TAG_NAME))
        self.assertTrue(Path(document.uploaded_file.path).is_file())

    def test_legacy_loan_source_removal_preserves_the_canonical_record(self):
        from datetime import date
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.loans.models import Loan, LoanImportDocument
        self.login()
        owner = self.scenario['user']
        loan = Loan.objects.create(user=owner, lender='Synthetic Legacy Source Lender', principal='20000',
            remaining_balance='17000', emi='900', interest_rate=11, tenure_months=48,
            start_date=date(2024, 1, 1), currency='INR', verification_status='confirmed')
        document = LoanImportDocument.objects.create(user=owner, file_name='synthetic-legacy-source.pdf',
            uploaded_file=SimpleUploadedFile('synthetic-legacy-source.pdf', b'%PDF synthetic legacy source'))
        document.linked_loans.add(loan)
        before = Loan.objects.values().get(pk=loan.pk)
        self.browser.get(self.live_server_url+'/documents/')
        selector = f'#documentLoanList button[onclick="deleteDocumentCenterItem(\'loan_document\', {document.pk})"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector))
        self.memory_click(selector)
        self.wait.until(lambda _: self.browser.switch_to.alert)
        prompt = self.browser.switch_to.alert
        self.assertIn('Canonical loans, balances and payments will be preserved', prompt.text)
        prompt.accept()
        self.wait.until(lambda _: not LoanImportDocument.objects.filter(pk=document.pk).exists())
        self.assertEqual(Loan.objects.values().get(pk=loan.pk), before)

    def test_investment_upload_review_correction_confirmation_and_reopen(self):
        from decimal import Decimal
        from selenium.webdriver.common.keys import Keys
        from apps.investments.models import Investment, InvestmentImportDocument
        from selenium.webdriver.support.ui import Select
        from tests.test_investment_import_acceptance import portfolio_pdf
        self.login()
        owner = self.scenario['user']
        before = Investment.objects.filter(user=owner).count()
        source = self.artifacts/'synthetic-reviewed-investment.pdf'
        source.write_bytes(portfolio_pdf([('SYNTHETICREVIEW42', '10000.015', '11000.005')]))
        self.browser.get(self.live_server_url+'/investments/')
        self.browser.find_element(self.By.ID, 'investmentPdfFiles').send_keys(str(source.resolve()))
        self.memory_click('#uploadInvestmentPdfBtn')
        from selenium.webdriver.support.ui import WebDriverWait  # the upload waits for the parser, as settle_page allows
        WebDriverWait(self.browser, max(20, settings.ALFRED_UPLOAD_PARSER_SECONDS) + 10).until(
            lambda _: InvestmentImportDocument.objects.filter(user=owner, file_name=source.name).exists())
        document = InvestmentImportDocument.objects.get(user=owner, file_name=source.name)
        self.assertEqual(Investment.objects.filter(user=owner).count(), before)
        link = f'a[href="/investments/import-uploads/{document.pk}/review/"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.memory_click(link)
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'investmentReview0-current_value'))
        value = self.browser.find_element(self.By.ID, 'investmentReview0-current_value')
        value.clear(); value.send_keys('120.25')
        Select(self.browser.find_element(self.By.ID, 'investmentReview0-currency')).select_by_value('INR')
        self.browser.find_element(self.By.ID, 'investmentReview0-monthly_sip').send_keys('0')
        for field in ('asset_type', 'invested_amount', 'annual_return_rate'):
            self.browser.find_element(self.By.CSS_SELECTOR, f'input[name="row-0-reviewed-{field}"]').send_keys(Keys.SPACE)
        self.memory_click('button[value="save"]')
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('input[name=revision]')?.value === '1'"))
        self.assertEqual(Investment.objects.filter(user=owner).count(), before)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width, theme=theme, **audit))
                (self.artifacts/'investment-review-accessibility.json').write_text(json.dumps(findings, indent=2), encoding='utf-8')
                self.assertEqual(audit['violations'], [], findings[-1])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'investment-review-{width}-{theme}.png'))
        self.browser.find_element(self.By.CSS_SELECTOR, 'input[name="reviewed"]').send_keys(Keys.SPACE)
        self.memory_click('button[value="confirm"]')
        self.wait.until(lambda _: 'Investment review confirmed.' in self.text('main', self.By.TAG_NAME))
        investment = Investment.objects.get(user=owner, account_number='SYNTHETICREVIEW42')
        self.assertEqual((investment.invested_amount, investment.current_value, investment.monthly_sip),
            (Decimal('10000.02'), Decimal('120.25'), Decimal('0.00')))
        self.browser.refresh()
        self.wait.until(lambda _: 'Investment review confirmed.' in self.text('main', self.By.TAG_NAME))
        self.assertEqual(Investment.objects.filter(user=owner).count(), before+1)
        self.browser.save_screenshot(str(self.artifacts/'investment-review-confirmed.png'))
        self.memory_click('main a[href="/investments/"]')
        self.wait.until(lambda _: '120.25' in self.text('investmentPositionsBody'))
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.memory_click(link)
        self.wait.until(lambda _: 'Investment review confirmed.' in self.text('main', self.By.TAG_NAME))
        self.assertTrue(Path(document.uploaded_file.path).is_file())

    def test_data_sources_owned_counts_and_navigation(self):
        self.login()
        self.browser.get(self.live_server_url + '/data-sources/')
        self.wait.until(lambda _: 'module groups contain saved data' in self.text('main', self.By.TAG_NAME))
        self.assertIn('not a verification score', self.browser.find_element(self.By.TAG_NAME, 'main').text)
        links = self.browser.find_elements(self.By.CSS_SELECTOR, 'main a')
        for path in ('/expenses/', '/loans/', '/budgets/', '/investments/', '/career/', '/mobility/', '/documents/', '/settings/diagnostics/'):
            self.assertTrue(any(link.get_attribute('href') == self.live_server_url + path for link in links), path)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
        (self.artifacts/'data-sources-accessibility.json').write_text(json.dumps(audit, indent=2), encoding='utf-8')
        self.assertEqual(audit['violations'], [])
        self.browser.save_screenshot(str(self.artifacts/'data-sources.png'))
        # At phone width the page-reads list wraps; nothing scrolls sideways.
        self.browser.set_window_size(390, 900)
        self.browser.execute_script("document.getElementById('pageReadsTitle').scrollIntoView()")
        self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
        self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
        self.browser.save_screenshot(str(self.artifacts/'data-sources-page-reads-390.png'))
        self.browser.set_window_size(1440, 1200)

    def test_data_sources_explicit_knowledge_check_keyboard_reopen_and_key_recovery(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from selenium.webdriver.common.keys import Keys
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-browser-knowledge-')))
        directory = root/'vault'
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=directory))
        store = MemoryStore(directory, embedder=SyntheticEmbeddings())
        owner = self.scenario['user']
        other = get_user_model().objects.create_user(username='synthetic-knowledge-browser-other')
        for user, count in ((owner, 1), (other, 2)):
            for i in range(count):
                store.save_verified(user, {'statement':f'PRIVATE-KNOWLEDGE-FACT-{i}'},
                    {'source':'PRIVATE-KNOWLEDGE-PROVENANCE'}, verified=True)
                DocumentCorpus(store).upload(user,
                    SimpleUploadedFile(f'PRIVATE-KNOWLEDGE-{i}.txt', b'PRIVATE-KNOWLEDGE-DOCUMENT hiking supplies'),
                    consent=True, days=7)
        key = store.key_file.read_bytes()
        self.login()
        self.browser.get(self.live_server_url+'/data-sources/')
        self.assertIn('Not checked', self.text('knowledgeReadiness'))
        button = self.browser.find_element(self.By.CSS_SELECTOR, 'button[value="check_knowledge"]')
        self.browser.execute_script('arguments[0].focus()', button)
        button.send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Checked locally' in self.text('knowledgeReadiness'))
        self.assertEqual(self.text('knowledgeDocumentCount'), '1')
        self.assertEqual(self.text('knowledgeMemoryCount'), '1')
        self.assertNotIn('PRIVATE-KNOWLEDGE', self.browser.page_source)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        audits = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                audits.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'knowledge-readiness-accessibility.json').write_text(json.dumps(audits,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'], [])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth>innerWidth'))
                self.browser.find_element(self.By.ID, 'knowledgeSourcesTitle').location_once_scrolled_into_view
                self.capture(f'knowledge-readiness-{width}-{theme}')
        self.browser.get(self.live_server_url+'/data-sources/')
        self.assertIn('Not checked', self.text('knowledgeReadiness'))
        store.key_file.unlink()
        before = store.database.read_bytes()
        self.memory_click('button[value="check_knowledge"]')
        self.wait.until(lambda _: 'Unavailable' in self.text('knowledgeReadiness'))
        self.assertFalse(store.key_file.exists())
        self.assertEqual(store.database.read_bytes(), before)
        store.key_file.write_bytes(key)
        self.memory_click('button[value="check_knowledge"]')
        self.wait.until(lambda _: 'Checked locally' in self.text('knowledgeReadiness'))
        self.assertEqual(self.text('knowledgeMemoryCount'), '1')
        self.assertEqual(store.key_file.read_bytes(), key)

    def test_data_sources_expired_review_explains_recovery_and_cannot_confirm(self):
        from datetime import timedelta
        from django.utils import timezone
        from django.core.files.uploadedfile import SimpleUploadedFile
        from selenium.webdriver.common.keys import Keys
        from apps.loans.models import Loan
        from apps.loans.services.import_review import stage_loan_document
        from tests.test_loan_import_review import extraction
        self.login()
        owner = self.scenario['user']
        document = stage_loan_document(user=owner, parsed=extraction(),
            upload_file=SimpleUploadedFile('synthetic-expired-preview.pdf', b'%PDF synthetic expired preview'))
        document.extracted_payload['import_review']['expires_at'] = (timezone.now()-timedelta(hours=1)).isoformat()
        document.extracted_payload['import_review']['revision'] = 1
        document.save(update_fields=['extracted_payload'])
        original = document.extracted_payload
        source_bytes = Path(document.uploaded_file.path).read_bytes()
        before = list(Loan.objects.filter(user=owner).values())
        self.browser.get(self.live_server_url+'/data-sources/')
        link = f'main li a[href="/loans/import-uploads/{document.pk}/review/"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.assertIn('Reopen expired review', self.browser.find_element(self.By.CSS_SELECTOR, link).text)
        self.assertIn('Keep edited previews', self.browser.find_element(self.By.TAG_NAME,'main').text)
        self.assertNotIn('synthetic-expired-preview.pdf', self.browser.page_source)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        audits = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                audits.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'review-expiry-accessibility.json').write_text(json.dumps(audits,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'], [])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth>innerWidth'))
                self.browser.find_element(self.By.CSS_SELECTOR, link).location_once_scrolled_into_view
                self.capture(f'review-expiry-{width}-{theme}')
        element = self.browser.find_element(self.By.CSS_SELECTOR, link)
        self.browser.execute_script('arguments[0].focus()', element)
        element.send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'This draft expired.' in self.browser.find_element(self.By.TAG_NAME,'main').text)
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'button[value="confirm"]').is_enabled())
        self.browser.get(self.live_server_url+'/data-sources/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        document.refresh_from_db()
        self.assertEqual(document.extracted_payload, original)
        self.assertEqual(Path(document.uploaded_file.path).read_bytes(), source_bytes)
        self.assertEqual(list(Loan.objects.filter(user=owner).values()), before)

    def test_data_sources_guides_review_confirmation_and_updates_readiness(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.loans.models import Loan
        from apps.loans.services.import_review import stage_loan_document
        from tests.test_loan_import_review import extraction
        self.login()
        owner = self.scenario['user']
        document = stage_loan_document(user=owner, parsed=extraction(),
            upload_file=SimpleUploadedFile('synthetic-onboarding.pdf', b'%PDF synthetic onboarding source'))
        before = Loan.objects.filter(user=owner).count()
        self.browser.get(self.live_server_url+'/data-sources/')
        self.wait.until(lambda _: 'Your next setup step' in self.text('main', self.By.TAG_NAME))
        link = f'main a[href="/loans/import-uploads/{document.pk}/review/"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, link))
        self.assertNotIn('synthetic-onboarding.pdf', self.browser.page_source)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        audits = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                result = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                audits.append(dict(width=width,theme=theme,**result))
                (self.artifacts/'data-sources-guided-accessibility.json').write_text(json.dumps(audits,indent=2),encoding='utf-8')
                self.assertEqual(result['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth>innerWidth'))
                self.capture(f'data-sources-guided-{width}-{theme}')
        self.memory_click(link)
        self.memory_click('input[name="reviewed"]')
        self.memory_click('button[value="confirm"]')
        self.wait.until(lambda _: 'Loan review confirmed.' in self.browser.find_element(self.By.TAG_NAME,'main').text)
        self.assertEqual(Loan.objects.filter(user=owner).count(),before+1)
        self.browser.get(self.live_server_url+'/data-sources/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'article'))
        card = next(c for c in self.browser.find_elements(self.By.CSS_SELECTOR,'article') if c.find_element(self.By.TAG_NAME,'h2').text=='Loans')
        counters = self.browser.execute_script('return Array.from(arguments[0].querySelectorAll("dt")).reduce((r,t)=>{r[t.textContent]=t.nextElementSibling.textContent;return r;},{});',card)
        self.assertEqual(counters['Current reviews confirmed'],'1')
        self.assertEqual(counters['Pending or awaiting review'],'0')
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,link))

    def test_user_decimal_profile_save_and_reload_keeps_exact_owned_cents(self):
        from decimal import Decimal
        self.login()
        self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        values = {'monthly_income': '10000.01', 'variable_income': '200.02', 'rent_or_emi': '1000.03'}
        for field, amount in values.items():
            element = self.browser.find_element(self.By.CSS_SELECTOR, f'#accountProfileForm [name="{field}"]')
            element.clear(); element.send_keys(amount)
        self.memory_click('#accountProfileForm button[type=submit]')
        self.wait.until(lambda _: 'Profile saved' in self.text('settingsProfileFeedback'))
        self.browser.refresh()
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        self.scenario['user'].refresh_from_db()
        for field, amount in values.items():
            self.assertEqual(getattr(self.scenario['user'], field), Decimal(amount))
            self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,
                f'#accountProfileForm [name="{field}"]').get_attribute('value'), amount)
        self.capture('user-decimal-profile-reload')

    def test_risk_board_labels_missing_inputs_without_phantom_scores(self):
        from apps.risk.models import RiskSignal
        from apps.behavioral.models import BehavioralSignal
        from tests.test_risk_evidence_coverage import market_payload

        self.enterContext(patch("apps.risk.services.risk_intelligence.job_intelligence.market_outlook", return_value=market_payload()))
        RiskSignal.objects.filter(user=self.scenario['user']).delete()
        BehavioralSignal.objects.filter(user=self.scenario['user']).delete()
        self.login(); self.browser.get(self.live_server_url + "/risk/")
        self.wait.until(lambda _: 'Health / Burnout' in self.text('riskBoard'))
        board = self.text('riskBoard')
        self.assertIn('No sleep hours recorded', board)
        self.assertIn('Not yet recorded: Manual illness snapshot, Behavior log', board)
        self.assertIn('INSUFFICIENT DATA', board.upper())
        self.assertNotIn('Average sleep 0.0h', board)
        self.assertIn('insufficient history', board)

    def test_risk_page_shows_uncomputed_scores_and_unknown_cash_as_unknown(self):
        from apps.expenses.models import BankAccount
        from tests.test_risk_evidence_coverage import market_payload

        self.enterContext(patch("apps.risk.services.risk_intelligence.job_intelligence.market_outlook", return_value=market_payload()))
        self.enterContext(patch("apps.risk.services.risk_intelligence._category_coverage",
            return_value={"status": "insufficient_data", "available_inputs": [], "missing_inputs": ["Synthetic input"]}))
        BankAccount.objects.filter(user=self.scenario['user']).update(is_active=False)
        self.login(); self.browser.get(self.live_server_url + "/risk/")
        self.wait.until(lambda _: 'unknown until a bank account' in self.text('riskGroundingList'))
        self.assertEqual(self.text('riskHighestValue'), '—')
        cards = self.text('riskSummaryCards')
        self.assertIn('N/A', cards)
        self.assertIn('—', cards)
        self.assertNotIn('0/100', cards)

    def test_relationship_page_withholds_alignment_without_income(self):
        from apps.relationship.models import RelationshipProfile

        user = self.scenario['user']
        RelationshipProfile.objects.filter(user=user).delete()
        type(user).objects.filter(pk=user.pk).update(monthly_income=0)
        RelationshipProfile.objects.create(user=user, partner_name='Synthetic', partner_financial_score=70,
            partner_savings_habits=3, compatibility_score=75)
        self.enterContext(patch("apps.relationship.services.relationship_intelligence.resolve_canonical_financial_baseline",
            return_value={"monthly_income": 0, "savings_rate": 0, "debt_burden_ratio": 0}))
        self.login(); self.browser.get(self.live_server_url + "/relationship/")
        self.wait.until(lambda _: 'withheld' in self.text('relationshipHeroCopy'))
        self.assertEqual(self.text('relationshipCompatibilityValue'), 'Unknown')
        self.assertEqual(self.text('relationshipScoreValue'), '—')
        self.assertIsNone(self.browser.execute_script("return Chart.getChart('relationshipRadar') || null"))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR, '#relationshipFactorCards article')), 0)
        self.assertEqual(self.browser.find_element(self.By.ID, 'partnerFinancialScore').get_attribute('max'), '100')
        self.wait.until(lambda _: 'Debt pressure' in self.browser.find_element(self.By.ID, 'relationshipGroundingList').get_attribute('textContent'))
        details = self.browser.find_element(self.By.ID, 'relationshipGroundingList').get_attribute('textContent')
        self.assertIn('Debt pressure: unavailable', details)
        self.assertIn('Savings rate: unavailable', details)

    def test_relationship_page_plots_only_scored_factors_without_spend_history(self):
        from apps.relationship.models import RelationshipProfile

        user = self.scenario['user']
        RelationshipProfile.objects.filter(user=user).delete()
        RelationshipProfile.objects.create(user=user, partner_name='Synthetic', partner_financial_score=70,
            partner_savings_habits=3, compatibility_score=75)
        service = "apps.relationship.services.relationship_intelligence"
        self.enterContext(patch(f"{service}.resolve_canonical_financial_baseline", return_value={
            "monthly_income": 100000, "savings_rate": 100, "debt_burden_ratio": 10,
            "metric_states": {"savings_capacity": {"status": "unavailable"}}}))
        self.enterContext(patch(f"{service}.verified_intelligence.household_planning_context", return_value={
            "payload": {"inflation": {"latest_value": 5.0}, "market": {"india_vix": 12.0}}, "evidence": [], "freshness": {}, "notes": []}))
        self.login(); self.browser.get(self.live_server_url + "/relationship/")
        self.wait.until(lambda _: 'Your spending history' in self.text('relationshipHeroCopy'))
        labels = self.browser.execute_script("return Chart.getChart('relationshipRadar').data.labels")
        self.assertEqual(labels, ['Shared Resilience', 'Planning Pressure'])
        self.assertTrue(self.text('relationshipScoreValue').endswith('%'))
        self.assertIn('Unavailable', self.browser.find_element(self.By.ID, 'relationshipGroundingMeta').get_attribute('textContent'))
        self.assertIn('Savings rate: unavailable', self.browser.find_element(self.By.ID, 'relationshipGroundingList').get_attribute('textContent'))
        self.capture('relationship-scored-factors-without-spend')

    def test_behavioral_page_shows_unavailable_pressure_as_a_dash_not_zero(self):
        from apps.behavioral.models import BehavioralSignal
        from apps.expenses.models import Expense
        from apps.loans.models import Loan

        user = self.scenario['user']
        self.login(); self.browser.get(self.live_server_url + "/behavioral/")
        # The seeded history has a large debit awaiting review, so income-based pressure is withheld.
        self.wait.until(lambda _: 'Cash-flow pressure' in self.text('behavioralPressureMap'))
        cash_flow = self.browser.find_element(self.By.XPATH,
            "//div[@id='behavioralPressureMap']/div[contains(., 'Cash-flow pressure')]")
        self.assertIn('— / 100', cash_flow.text)
        self.assertIn('reviewed first', cash_flow.text)
        self.assertEqual(cash_flow.find_element(self.By.CSS_SELECTOR, '[role=progressbar]').get_attribute('aria-valuetext'), 'Unavailable')
        BehavioralSignal.objects.filter(user=user).delete()
        Expense.objects.filter(user=user).delete()
        Loan.objects.filter(user=user).delete()
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'No stress data' in self.text('behavioralHeroCopy') or 'Not enough behavioral data' in self.text('behavioralHeroCopy'))
        self.assertEqual(self.text('behavioralStressValue'), '—')
        self.assertIn('—', self.text('behavioralSummaryCards'))
        self.assertEqual(self.browser.execute_script("return Chart.getChart('stressChart').data.datasets[0].data.length"), 0)
        self.capture('behavioral-unavailable-pressure')

    def test_unconfirmed_income_is_flagged_until_the_owner_chooses_a_period(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from selenium.webdriver.support.ui import Select
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        owner = self.scenario['user']
        amount = Decimal('300000.00')
        type(owner).objects.filter(pk=owner.pk).update(monthly_income=amount, monthly_income_basis='unconfirmed')
        self.login()
        self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        self.assertIn('unverified', self.text('incomeBasisNotice'))
        period = Select(self.browser.find_element(self.By.ID, 'settingsMonthlyIncomeBasis'))
        self.assertEqual(period.first_selected_option.get_attribute('value'), '')

        # Saving other details without a period must not confirm it.
        self.memory_click('#accountProfileForm button[type=submit]')
        self.wait.until(lambda _: 'Profile saved' in self.text('settingsProfileFeedback'))
        self.browser.refresh()
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        self.assertIn('unverified', self.text('incomeBasisNotice'))

        period = Select(self.browser.find_element(self.By.ID, 'settingsMonthlyIncomeBasis'))
        period.select_by_value('annual')
        self.memory_click('#accountProfileForm button[type=submit]')
        self.wait.until(lambda _: 'Profile saved' in self.text('settingsProfileFeedback'))
        self.browser.refresh()
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        self.assertFalse(self.browser.find_elements(self.By.ID, 'incomeBasisNotice'))
        period = Select(self.browser.find_element(self.By.ID, 'settingsMonthlyIncomeBasis'))
        self.assertEqual(period.first_selected_option.get_attribute('value'), 'annual')
        self.assertEqual(Decimal(self.browser.find_element(self.By.ID, 'settingsMonthlyIncome').get_attribute('value')), amount)
        self.capture('income-basis-confirmed')
        self.browser.get('about:blank')
        owner.refresh_from_db()
        self.assertEqual((owner.monthly_income, owner.monthly_income_basis), (amount, 'annual'))
        baseline = resolve_canonical_financial_baseline(owner)
        self.assertFalse(baseline['income_basis_needs_confirmation'])

        # Without other evidence the tax page says unavailable, not a real-looking zero.
        type(owner).objects.create_user('unconfirmed_tax_viewer', password=PASSWORD, monthly_income=amount, monthly_income_basis='unconfirmed')
        self.clear_cookies()
        self.login('unconfirmed_tax_viewer')
        self.browser.get(self.live_server_url + '/tax-optimizer/')
        self.wait.until(lambda _: self.text('taxRegimeValue').lower() == 'unavailable')
        self.assertEqual(self.text('taxAnnualValue').lower(), 'unavailable')
        self.wait.until(lambda _: 'unavailable' in self.text('taxSummaryCards').lower())
        self.wait.until(lambda _: 'unavailable' in self.text('taxBenefitPanel').lower())
        for area in ('taxSummaryCards', 'taxBenefitPanel', 'taxActionList'):
            self.assertNotIn('\u20b9', self.text(area))
            self.assertNotIn('INR', self.text(area))

        self.browser.get(self.live_server_url + '/recommendations/')
        self.wait.until(lambda _: 'Unavailable' in self.text('recommendationSummaryCards'))
        self.assertIn('needs a confirmed income', self.text('recommendationSummaryCards').lower())

        # No income at all reads the same way as an unconfirmed one.
        type(owner).objects.create_user('no_income_tax_viewer', password=PASSWORD, monthly_income=0, monthly_income_basis='monthly')
        self.clear_cookies()
        self.login('no_income_tax_viewer')
        self.browser.get(self.live_server_url + '/tax-optimizer/')
        self.wait.until(lambda _: self.text('taxRegimeValue').lower() == 'unavailable')
        self.assertFalse(self.browser.execute_script("return Boolean(window.Chart && Chart.getChart('taxComparisonChart'))"))
        self.browser.get(self.live_server_url + '/recommendations/')
        self.wait.until(lambda _: 'savings rate unavailable' in self.text('recommendationHeroCopy'))
        # No invented return, premium or cover figure reaches the page.
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#recommendationInvestmentsList [data-expected-return]'))
        returns = {e.text for e in self.browser.find_elements(self.By.CSS_SELECTOR, '#recommendationInvestmentsList [data-expected-return]')}
        self.assertTrue(returns)
        self.assertTrue(all(text.startswith('Not available') for text in returns), returns)
        premiums = [e.text for e in self.browser.find_elements(self.By.CSS_SELECTOR, '#recommendationInsuranceList [data-premium-status]')]
        self.assertEqual(len(premiums), 3)
        self.assertTrue(all('Not available' in text for text in premiums))

        from apps.career.models import CareerProfile
        CareerProfile.objects.create(user=type(owner).objects.get(username='no_income_tax_viewer'), role='Analyst', experience_years=1, skills='', last_salary=0)
        self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: 'Confirm your income' in self.text('careerGrowthCopy'))
        self.assertIn('Not recorded', self.text('careerProfileSnapshot'))

        # A salary that disagrees is shown beside the confirmed income, never swapped in for it.
        viewer = type(owner).objects.create_user('income_conflict_viewer', password=PASSWORD, monthly_income=amount, monthly_income_basis='monthly')
        for days in (5, 36, 67):
            Expense.objects.create(
                user=viewer, amount=50000, classification='other', category='income', payment_mode='BANK', direction='credit',
                merchant='Example Analytics', company_name='Example Analytics', counterparty='Example Analytics',
                description='SALARY CREDIT', raw_description='SALARY CREDIT', source='bank_statement',
                transaction_date=timezone.localdate() - timedelta(days=days),
            )
        self.clear_cookies()
        self.login('income_conflict_viewer')
        self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: 'confirmed income' in self.text('careerIncomeConflict'))
        self.assertIn('3,00,000', self.text('careerIncomeValue'))

    def test_career_discovery_marks_cached_leads_and_recovers_without_unsafe_links(self):
        from apps.career.models import CareerProfile
        from apps.career.services.job_intelligence import JobIntelligenceService, job_intelligence
        from tests.test_career_discovery_acceptance import feeds, feed, lead

        self.enterContext(patch.object(job_intelligence, "suggest_openings", side_effect=lambda *a, **kw:
            JobIntelligenceService.suggest_openings(job_intelligence, *a, **kw)))
        mocks = feeds(self, [feed(jobs=[lead(title='<img src=x onerror="window.discoveryLeak=true"> Synthetic Analyst'),
            lead(url="javascript:alert(1)")]), feed(1, status="stale", jobs=[lead(url="https://jobs.example.org/cached")]),
            {"jobs": [lead(url="https://jobs.example.org/unknown")]}])
        CareerProfile.objects.create(user=self.scenario['user'], role='Data Analyst', experience_years=3,
            skills='Python, SQL', last_salary=80000)
        before = list(CareerProfile.objects.order_by("pk").values())
        self.login(); self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings [data-opening-source-status]')) == 3)
        self.wait.until(lambda _: 'Fresh feed evidence' in self.text('careerOpenings'))
        text = self.text('careerOpenings')
        self.assertIn('Fresh feed evidence', text)
        self.assertIn('Stale cached lead', text)
        self.assertIn('Unverified lead', text)
        self.assertIn('Availability is unverified', self.text('careerOpeningsMeta'))
        self.assertIn('Source-backed job leads matched', self.browser.find_element(self.By.ID, 'careerRoot').text)
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings img')), 0)
        self.assertFalse(self.browser.execute_script('return Boolean(window.discoveryLeak)'))
        # A later page redraw can replace the links between finding and reading them.
        self.wait.until(lambda _: all(a.get_attribute('href').startswith('https://')
            for a in self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings a')))
        self.browser.execute_script("document.getElementById('careerOpenings').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('career-discovery-desktop')
        from alfred_ai.services.public_http import PublicHTTPError
        mocks[0].side_effect = PublicHTTPError('timeout'); cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings [data-opening-source-status="fresh"]'))
        self.wait.until(lambda _: 'Stale cached lead' in self.text('careerOpenings'))
        mocks[0].side_effect = None; mocks[0].return_value = feed(); cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings [data-opening-source-status="fresh"]'))
        self.assertEqual(list(CareerProfile.objects.order_by('pk').values()), before)
        # A live refresh landing between these direct draws and their checks would replace them.
        self.browser.execute_script("document.getElementById('careerRoot').dataset.liveRefreshLockedUntil = String(Date.now() + 15000)")
        self.browser.execute_script("renderOpenings([{title:'Unsafe lead',url:'javascript:alert(1)',source_status:'unknown',tags:[]}],{filtered_candidates:0,total_candidates:1})")
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings a')), 0)
        self.assertIn('0 of 1', self.text('careerOpeningsMeta'))
        self.browser.execute_script("renderCompensationBenchmark({available:true,currency:'USD',sample_count:1,market_min_annual:100000,market_max_annual:120000,market_mid_annual:110000})")
        self.assertIn('$', self.text('careerCompensationPanel')); self.assertNotIn('₹', self.text('careerCompensationPanel'))
        self.browser.execute_script("renderCompensationBenchmark({available:true,currency:'',sample_count:1,market_min_annual:100000,market_max_annual:120000,market_mid_annual:110000})")
        self.assertIn('currency not stated', self.text('careerCompensationPanel')); self.assertNotIn('₹', self.text('careerCompensationPanel'))
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings [data-opening-source-status="fresh"]'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
            {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.getElementById('careerOpenings').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('career-discovery-390px')
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'careerRoot').get_attribute('data-page-busy') == 'false')
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            ratios = self.browser.execute_script(r"""function lum(rgb) {
                const v=rgb.match(/[\d.]+/g).slice(0,3).map(n=>{n=Number(n)/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4});
                return .2126*v[0]+.7152*v[1]+.0722*v[2];
            }
            return [...document.querySelectorAll('#careerOpenings .muted, #careerOpenings a, #careerOpenings .fw-semibold')].map(e=>{
                const a=lum(getComputedStyle(e).color),b=lum(getComputedStyle(e.closest('.mini-card')).backgroundColor);
                return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
            });""")
            self.assertGreaterEqual(len(ratios), 10)
            self.assertTrue(all(ratio >= 4.5 for ratio in ratios), (theme, ratios))

    def test_career_matching_cites_saved_sources_and_abstains_without_requirements(self):
        self.browser.set_window_size(1440,1200)
        from apps.career.models import CareerJobAnalysis, CareerResume
        from tests.test_career_matching_acceptance import JD, RESUME, offline_career
        from apps.expenses.models import BankAccount
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        offline_career(self)
        models = (Expense, BankAccount, Investment, Loan)
        before = [list(model.objects.values()) for model in models]
        owner = self.scenario["user"]
        resume = CareerResume.objects.create(user=owner, parser_status="parsed",
            file_name='synthetic-<img src=x onerror="window.__matchXss=1">.txt', extracted_payload=RESUME)
        self.login(); self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: "career" in self.browser.title.lower())
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "careerRoot").get_attribute("data-page-busy") == "false"
            and self.text("careerSummaryCards"))
        def recruiter_ready(_):
            form=self.browser.find_element(self.By.ID,'careerRecruiterForm')
            return all(control.is_enabled() for control in form.find_elements(self.By.CSS_SELECTOR,'select,button[type="submit"]'))
        self.wait.until(recruiter_ready)
        field = self.browser.find_element(self.By.ID, "careerRecruiterText")
        field.send_keys(JD)
        count = CareerJobAnalysis.objects.filter(user=owner).count()
        self.memory_click('#careerRecruiterForm button[type="submit"]')
        self.wait.until(lambda _: CareerJobAnalysis.objects.filter(user=owner).count() == count + 1)
        # Live refresh replaces animated cards; assert one complete rendered snapshot.
        def completed_panel(_):
            text = self.text("careerJobMatchPanel")
            return text if all(value in text for value in (
                "Rule-based fit score 80", "React", "not a hiring probability", "No salary-bearing evidence")) else False
        panel = self.wait.until(completed_panel)
        self.assertIn("React", panel)
        self.assertIn("not a hiring probability", panel)
        self.assertIn("No salary-bearing evidence", panel)
        self.browser.execute_async_script("""
            const done=arguments[0], original=Alfred.fetchJSON;
            Alfred.fetchJSON=(...args)=>original(...args).then(data=>new Promise(resolve=>{
                window.__careerRelease=()=>resolve(data); done(true);
            }));
            try { window.__careerPending=loadCareerDashboard({live:true}); }
            finally { Alfred.fetchJSON=original; }
        """)
        self.memory_click('[data-fit-sources] summary')
        self.wait.until(lambda _: resume.file_name in self.text("careerJobMatchPanel") and JD in self.text("careerJobMatchPanel"))
        pending_result = self.browser.execute_async_script("""
            const done=arguments[0], details=document.querySelector('[data-fit-sources]');
            const before={open:details.open,paused:Alfred.shouldPauseLiveRefresh(document.getElementById('careerRoot'))};
            window.__careerRelease();
            window.__careerPending.then(()=>done({...before,connected:details.isConnected,afterOpen:details.open,
                same:details===document.querySelector('[data-fit-sources]')}));
        """)
        self.assertEqual(pending_result, {'open':True,'paused':True,'connected':True,'afterOpen':True,'same':True},
            "A pending live response replaced the comparison while its sources were open")
        sources = self.wait.until(lambda _: text if JD in (text := self.text("careerJobMatchPanel")) else False)
        self.assertIn(resume.file_name, sources)
        self.assertIn(JD, sources)
        self.assertFalse(self.browser.execute_script("return !!window.__matchXss || !!document.querySelector('[data-fit-sources] img');"))
        contrast = """const e=document.querySelector(arguments[0]), s=getComputedStyle(e), t=getComputedStyle(arguments[1] ? e.querySelector(arguments[1]) : e);
            function light(c){const v=c.match(/[\\d.]+/g).slice(0,3).map(Number).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2]}
            const a=light(t.color),b=light(s.backgroundColor);return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);"""
        self.assertGreaterEqual(self.browser.execute_script(contrast, "#careerJobMatchPanel .surface-card", "[data-fit-uncertainty]"),4.5)
        self.assertGreaterEqual(self.browser.execute_script(contrast, "#careerInsightList li", None),4.5)
        self.browser.execute_async_script("loadCareerDashboard({live:true}).then(arguments[0]);")
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR, '[data-fit-sources]').get_attribute('open'))
        self.browser.execute_script("document.getElementById('careerJobMatchPanel').scrollIntoView({behavior:'instant',block:'start'});")
        self.capture("career-matching-sources-desktop")
        self.browser.refresh()
        self.wait.until(lambda _: "Rule-based fit score 80" in self.text("careerJobMatchPanel"))
        self.wait.until(recruiter_ready)
        field = self.browser.find_element(self.By.ID, "careerRecruiterText")
        field.send_keys("Contact the synthetic hiring team about opportunities.")
        count=CareerJobAnalysis.objects.filter(user=owner).count()
        self.memory_click('#careerRecruiterForm button[type="submit"]')
        self.wait.until(lambda _:CareerJobAnalysis.objects.filter(user=owner).count()==count+1)
        self.wait.until(lambda _: "Fit unavailable" in self.text("careerJobMatchPanel"))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, "#careerJobMatchPanel .metric-value").text, "Unavailable")
        self.assertIn("incomplete", self.text("careerJobMatchPanel"))
        self.assertEqual(before, [list(model.objects.values()) for model in models])
        self.browser.set_window_size(390,844)
        # In a list because the attribute is empty when closed, and the wait retries if a refresh replaces the panel.
        if not self.wait.until(lambda _: [self.browser.find_element(self.By.CSS_SELECTOR, '[data-fit-sources]').get_attribute('open')])[0]:
            self.memory_click('[data-fit-sources] summary')
        self.browser.execute_script("document.getElementById('careerJobMatchPanel').scrollIntoView({behavior:'instant',block:'start'});")
        self.capture("career-matching-unavailable-mobile")

    def test_cashflow_forecast_observations_errors_and_unknown_state_are_visible(self):
        from apps.expenses.models import BankAccount
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        owner = self.scenario["user"]
        for offset, amount in ((-5,"1000"),(-4,"2000"),(-3,"3000"),(1,"999999")):
            Expense.objects.create(user=owner, amount=amount, category="food", classification="expense",
                direction="debit", transaction_date=month_start(offset))
        models = (Expense, BankAccount, Investment, Loan)
        before = [list(model.objects.values()) for model in models]
        empty = get_user_model().objects.create_user("synthetic_forecast_empty", password=PASSWORD)
        self.login(); self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda _: "rough guide" in self.text("budgetForecastEvidence"))
        self.memory_click('#budgetForecastEvidence summary')  # the method and its limits sit one click away, in plain view of anyone who asks
        self.wait.until(lambda _: "Walk-forward spending error (MAE)" in self.text("budgetForecastEvidence"))
        evidence = self.text("budgetForecastEvidence")
        self.assertIn("not a prediction interval", evidence)
        self.assertIn("Not calibrated", evidence)
        self.client.force_login(owner)
        data = self.client.get("/api/budgets/dashboard/").json()
        self.assertEqual(data["forecast"][0]["predicted_expense"], 6333.33)
        self.assertEqual(data["forecast_evidence"]["backtest"]["samples"], 2)
        self.assertIn(f"contained the actual month in {data['forecast_evidence']['backtest']['range_hits']} of 2", evidence)
        self.assertTrue(self.browser.find_element(self.By.ID,"budgetForecastChart").is_displayed())
        self.assertNotIn(month_start(1).strftime("%Y-%m"), self.text("budgetForecastEvidence"))
        self.browser.execute_async_script("loadBudgetDashboard({live:true}).then(arguments[0]);")
        # The live refresh can replace the panel between finding it and reading it; the open state must still survive.
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#budgetForecastEvidence details').get_attribute('open'))
        self.browser.execute_script("document.getElementById('budgetForecastEvidence').scrollIntoView({behavior:'instant',block:'start'});")
        self.wait.until(lambda _: self.browser.execute_script("return !document.getAnimations().some(a=>a.playState==='running');"))
        self.capture("cashflow-forecast-evidence-desktop")
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('budgetForecastEvidence').scrollIntoView({behavior:'instant',block:'start'});")
        self.assertLessEqual(self.browser.execute_script("return document.documentElement.scrollWidth;"), self.browser.execute_script("return window.innerWidth;") + 1)
        self.capture("cashflow-forecast-evidence-mobile")
        self.login(empty.username); self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda _: "Forecast unavailable" in self.text("budgetForecastEvidence"))
        self.memory_click('#budgetForecastEvidence summary')
        self.wait.until(lambda _: "Chronological backtest unavailable" in self.text("budgetForecastEvidence"))
        self.assert_hidden(self.By.ID, "budgetForecastChart")
        self.assertEqual(before, [list(model.objects.values()) for model in models])
        self.browser.execute_script("document.getElementById('budgetForecastEvidence').scrollIntoView({behavior:'instant',block:'start'});")
        self.capture("cashflow-forecast-unavailable-mobile")

    def test_manual_recruiter_selected_resume_attachment_retry_and_correction(self):
        from django.utils import timezone
        from apps.career.models import CareerJobAnalysis, CareerResume
        from tests.test_career_matching_acceptance import JD, RESUME, offline_career
        from rest_framework.exceptions import APIException
        from selenium.webdriver.support.ui import Select
        from apps.expenses.models import BankAccount
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        offline_career(self)
        owner = self.scenario["user"]
        resume = CareerResume.objects.create(user=owner, parser_status="parsed",
            file_name='synthetic-<img src=x onerror="window.__recruiterXss=1">.txt', extracted_payload=RESUME)
        CareerResume.objects.create(user=owner, parser_status="needs_review",
            file_name="newer-unrelated.txt", extracted_payload={"skills": ["Excel"]})
        foreign = get_user_model().objects.create_user(username="recruiter-foreign")
        CareerResume.objects.create(user=foreign, parser_status="parsed",
            file_name="FOREIGN-PRIVATE-RESUME.txt", extracted_payload={"skills": ["SECRET"]})
        financial_models = (Expense, BankAccount, Investment, Loan)
        finance_before = [list(model.objects.values()) for model in financial_models]
        directory = Path(self.enterContext(TemporaryDirectory(prefix="alfred-recruiter-browser-")))
        attachment = directory / "synthetic-jd.txt"
        attachment.write_text(JD, encoding="utf-8")
        self.login(); self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, "careerRecruiterResume").get_attribute("disabled"))
        select = Select(self.browser.find_element(self.By.ID, "careerRecruiterResume"))
        self.assertNotIn("FOREIGN-PRIVATE", " ".join(item.text for item in select.options))
        select.select_by_value(str(resume.pk))
        message = self.browser.find_element(self.By.ID, "careerRecruiterText")
        message.send_keys("Please review the attached opportunity.")
        self.browser.find_element(self.By.ID, "careerRecruiterFile").send_keys(str(attachment))
        count = CareerJobAnalysis.objects.filter(user=owner).count()
        unavailable = APIException("Synthetic local parser unavailable; retry the retained inputs.")
        unavailable.status_code = 503
        with patch("apps.career.views.job_intelligence.parse_recruiter_message", side_effect=unavailable):
            self.memory_click('#careerRecruiterForm button[type="submit"]')
            self.wait.until(lambda _: "Synthetic local parser unavailable" in self.text("careerRecruiterFeedback"))
        self.assertEqual(message.get_attribute("value"), "Please review the attached opportunity.")
        self.assertIn(attachment.name, self.browser.find_element(self.By.ID, "careerRecruiterFile").get_attribute("value"))
        self.assertEqual(CareerJobAnalysis.objects.filter(user=owner).count(), count)
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#careerRecruiterForm button[type="submit"]').is_enabled())
        self.memory_click('#careerRecruiterForm button[type="submit"]')
        self.wait.until(lambda _: "Rule-based fit score 80" in self.text("careerJobMatchPanel"))
        self.assertEqual(CareerJobAnalysis.objects.filter(user=owner).count(), count + 1)
        row = CareerJobAnalysis.objects.filter(user=owner).latest("id")
        captured_source = row.extracted_payload["fit"]["sources"][0]
        self.assertEqual(captured_source["record_id"], resume.pk)
        self.assertEqual(self.browser.find_element(self.By.ID, "careerRecruiterResume").get_attribute("value"), str(resume.pk))
        self.memory_click('[data-fit-sources] summary')
        panel = self.text("careerJobMatchPanel")
        self.assertIn(resume.file_name, panel)
        self.assertIn(attachment.name, panel)
        self.assertIn("React", panel)
        self.assertIn("not a hiring probability", panel)
        self.assertFalse(self.browser.execute_script("return Boolean(window.__recruiterXss)"))
        self.capture("manual-recruiter-selected-sources-desktop")
        self.browser.set_window_size(390, 844)
        self.browser.execute_script("document.getElementById('careerRecruiterResume').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth + 1"))
        self.capture("manual-recruiter-selected-resume-narrow")
        self.browser.set_window_size(1440, 1200)

        # Synthetic needs-review state exercises the same Document Center controls used after weak extraction.
        CareerJobAnalysis.objects.filter(pk=row.pk).update(parser_status="needs_review")
        resume.extracted_payload = {"skills": ["NEW-UNRELATED"]}; resume.save()
        self.browser.get(self.live_server_url + "/documents/")
        form_id = f"review-form-recruiter_document-{row.pk}"
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, form_id))
        self.memory_click(f'[onclick="retryReviewItem(\'recruiter_document\', {row.pk})"]')
        self.wait.until(lambda _: CareerJobAnalysis.objects.get(pk=row.pk).extracted_payload.get("background_retry", {}).get("retry_count") == 1)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "documentCenterRoot").get_attribute("data-page-busy") != "true")
        row.refresh_from_db()
        self.assertEqual(row.available_fit_score, 80)
        self.assertEqual(row.extracted_payload["fit"]["sources"][0], captured_source)
        # A retry whose source is gone says what to do, not only its state (in-app check 2026-12-12).
        missing = {**row.extracted_payload, "background_retry": {"state": "unavailable", "resolution": "source_file_missing",
                   "reason": "Upload the source again to retry extraction. Saved fields and OCR evidence remain available for review."}}
        CareerJobAnalysis.objects.filter(pk=row.pk).update(parser_status="needs_review", extracted_payload=missing, updated_at=timezone.now())
        self.browser.refresh()
        self.wait.until(lambda _: "Retry state: unavailable. Upload the source again" in self.text("documentReviewQueue"))
        CareerJobAnalysis.objects.filter(pk=row.pk).update(extracted_payload=row.extracted_payload)
        CareerJobAnalysis.objects.filter(pk=row.pk).update(parser_status="needs_review", updated_at=timezone.now())
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, form_id))
        self.memory_click(f'details[data-review-key="recruiter_document:{row.pk}"] > summary')
        field = self.browser.find_element(self.By.CSS_SELECTOR, f'#{form_id} [name="company"]')
        field.clear(); field.send_keys("Corrected Synthetic Employer")
        self.memory_click(f'#{form_id} button[type="submit"]')
        self.wait.until(lambda _: CareerJobAnalysis.objects.get(pk=row.pk).company == "Corrected Synthetic Employer")
        row.refresh_from_db()
        self.assertEqual(row.extracted_payload["fit"]["sources"][0], captured_source)
        self.assertIn("React", row.extracted_payload["job_snapshot"]["required_skills"])
        self.capture("manual-recruiter-corrected-document")
        self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: "Corrected Synthetic Employer" in self.text("careerJobMatchPanel"))
        self.assertEqual(finance_before, [list(model.objects.values()) for model in financial_models])

    def test_manual_recruiter_resume_list_unavailable_preserves_inputs_and_recovers(self):
        from apps.career.models import CareerJobAnalysis, CareerResume
        from apps.career.services import job_intelligence
        from tests.test_career_matching_acceptance import JD, RESUME, offline_career
        from rest_framework.exceptions import APIException
        from selenium.webdriver.support.ui import Select
        offline_career(self)
        resume = CareerResume.objects.create(user=self.scenario["user"], parser_status="parsed",
            file_name="synthetic-selected.txt", extracted_payload=RESUME)
        self.login(); self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, "careerRecruiterResume").get_attribute("disabled"))
        field = self.browser.find_element(self.By.ID, "careerRecruiterText")
        field.send_keys("Synthetic retained recruiter text")
        with patch("apps.career.views.CareerResumeListView.get", side_effect=APIException("Synthetic list unavailable")):
            self.memory_click("#careerRecruiterResumeReload")
            self.wait.until(lambda _: "Resume list unavailable" in self.text("careerRecruiterResumeStatus"))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, '#careerRecruiterForm button[type="submit"]').is_enabled())
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, '#careerJobMatchForm button[type="submit"]').is_enabled())
        self.assertEqual(field.get_attribute("value"), "Synthetic retained recruiter text")
        self.memory_click("#careerRecruiterResumeReload")
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, "careerRecruiterResume").get_attribute("disabled"))
        self.assertIn(resume.file_name, self.browser.find_element(self.By.ID, "careerRecruiterResume").text)
        self.assertEqual(field.get_attribute("value"), "Synthetic retained recruiter text")
        CareerResume.objects.create(user=self.scenario["user"], parser_status="needs_review",
            file_name="newer-unrelated.txt", extracted_payload={"skills": ["Excel"]})
        Select(self.browser.find_element(self.By.ID, "careerRecruiterResume")).select_by_value(str(resume.pk))
        self.browser.find_element(self.By.CSS_SELECTOR, '#careerJobMatchForm [name="job_url"]').send_keys("https://example.org/synthetic-job")
        with patch("apps.career.views.job_intelligence.parse_job_page", return_value=job_intelligence.parse_recruiter_message(JD)):
            self.memory_click('#careerJobMatchForm button[type="submit"]')
            self.wait.until(lambda _: "Job link analyzed" in self.text("careerJobFeedback"))
        row = CareerJobAnalysis.objects.filter(user=self.scenario["user"]).latest("id")
        self.assertEqual(row.extracted_payload["fit"]["sources"][0]["record_id"], resume.pk)
        self.assertEqual(row.available_fit_score, 80)
        self.wait.until(lambda _: "Rule-based fit score 80" in self.text("careerJobMatchPanel"))

    def test_career_decimal_salary_save_and_reload_preserves_experience(self):
        from decimal import Decimal
        from apps.career.models import CareerProfile
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,
            '#careerProfileForm [name=last_salary]').get_attribute('value') != '')
        for field, value in {'last_salary': '12345.67', 'experience_years': '4.5', 'skills': 'Python, SQL'}.items():
            element = self.browser.find_element(self.By.CSS_SELECTOR, f'#careerProfileForm [name="{field}"]')
            element.clear(); element.send_keys(value)
        self.memory_click('#careerProfileForm button[type=submit]')
        self.wait.until(lambda _: 'updated' in self.text('careerFormFeedback'))
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,
            '#careerProfileForm [name=last_salary]').get_attribute('value') == '12345.67')
        row = CareerProfile.objects.get(user=self.scenario['user'])
        self.assertEqual((row.last_salary, row.experience_years), (Decimal('12345.67'), 4.5))
        self.capture('career-decimal-salary-reload')

    def test_weak_resume_details_reach_the_profile_only_after_owner_confirms(self):
        from apps.career.models import CareerProfile, CareerResume
        owner = self.scenario['user']
        CareerResume.objects.create(user=owner, file_name='weak-synthetic.pdf', parser_status='needs_review', parse_confidence=0.4,
                                    extracted_payload={'skills': ['Kotlin'], 'experience_years': 3})
        # A newer CV that states no years shows that as not stated, not 0 (in-app check 2026-12-13).
        CareerResume.objects.create(user=owner, file_name='no-years-synthetic.pdf', parser_status='parsed', parse_confidence=0.7,
                                    extracted_payload={'role': 'QA Engineer', 'skills': ['Java'], 'experience_years': 0})
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: 'Experience not stated in the CV' in self.text('careerResumePanel'))
        self.assertNotIn('Experience 0', self.text('careerResumePanel'))
        CareerResume.objects.filter(file_name='no-years-synthetic.pdf').delete(); self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerResumeUseDetails'))
        self.assertIn('Experience 3 years', self.text('careerResumePanel'))
        self.assertNotIn('Kotlin', CareerProfile.objects.get(user=owner).skills or '')
        self.memory_click('#careerResumeUseDetails')
        # The dashboard reloads after the save; read the panel in one page script so an old node is never probed.
        self.wait.until(lambda _: self.browser.execute_script(
            "return document.getElementById('careerResumePanel')?.innerText.includes('You confirmed these details')"))
        self.assertIn('Kotlin', CareerProfile.objects.get(user=owner).skills)
        self.capture('career-weak-resume-confirmed')

    def test_cv_experience_reaches_the_profile_only_after_owner_presses_use(self):
        from apps.career.models import CareerProfile, CareerResume
        owner = self.scenario['user']
        CareerProfile.objects.update_or_create(user=owner, defaults={'role': 'Analyst', 'experience_years': 1, 'skills': 'SQL'})
        CareerResume.objects.create(user=owner, file_name='dated-synthetic.pdf', parser_status='parsed', parse_confidence=0.9,
                                    extracted_text='Work Experience\nExample Labs\nJan 2020 - Dec 2023\nEducation\n')
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-use-experience]'))
        self.assertIn('Example Labs: Jan 2020 - Dec 2023 = 48 months',  # inside the collapsed working list
                      self.browser.execute_script("return document.getElementById('careerSummaryCards').textContent"))
        self.assertEqual(CareerProfile.objects.get(user=owner).experience_years, 1)  # shown, not saved
        self.memory_click('[data-use-experience]')
        self.wait.until(lambda _: self.browser.execute_script(
            "return !document.querySelector('[data-use-experience]') && !!document.querySelector('#careerSummaryCards details')"))
        self.assertEqual(CareerProfile.objects.get(user=owner).experience_years, 4.0)
        self.capture('career-cv-experience-applied')

    def memory_evaluation_fixture(self, health=True):
        from unittest.mock import Mock
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_memory_evaluation import synthetic_embedding
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-evaluation-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),
            ALFRED_MEMORY_CLOUD_AUTHORIZED=False,ALFRED_MEMORY_SYNC_PROVIDER='',ALFRED_CONVERSATION_HISTORY_AUTHORIZED=False))
        embedder=Mock(); embedder.embed.side_effect=synthetic_embedding
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=embedder))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        identities=[store.save_verified(owner,{'statement':text},{'source':'Synthetic owner review'},verified=True)
            for text in ('mountain preference','I prefer the coast','I dislike the coast')]
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')  # the AI Memory card left Settings (owner, 2026-11-19)
        self.wait.until(lambda _: len(self.browser.find_element(self.By.ID,'memoryEvaluationExpected').find_elements(self.By.TAG_NAME,'option'))==4)
        return store,owner,identities

    def test_own_gemini_key_is_saved_from_settings_never_shown_and_removable(self):
        from unittest.mock import patch as mock_patch
        from tests.test_memory_reasoning import KEY
        store, owner, _ = self.memory_evaluation_fixture()
        http = self.enterContext(mock_patch('apps.ml_engine.services.memory_reasoning.request', side_effect=AssertionError('No Gemini call')))
        self.browser.get(self.live_server_url + '/settings/#settingsGemini')  # with the other keys under Online services
        self.assertFalse(self.browser.find_elements(self.By.ID, 'privateMemoryPanel'))
        self.wait.until(lambda _: 'no key saved' in self.text('memoryReasoningStatus'))
        self.assertIn('No key saved', self.text('memoryReasoningKeyStatus'))
        self.browser.find_element(self.By.ID, 'memoryReasoningKey').send_keys(KEY)
        self.memory_click('#memoryReasoningKeyForm button[type="submit"]')
        self.wait.until(lambda _: 'Key saved (ends …9001)' in self.text('memoryReasoningKeyStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'memoryReasoningKey').get_property('value'), '')
        self.assertIn('Tick the opt-in', self.text('memoryReasoningStatus'))
        self.assertNotIn(KEY, self.browser.page_source)
        self.browser.execute_script("document.getElementById('memoryReasoningKeyForm').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture('own-gemini-key-saved')
        self.browser.execute_script('window.confirm = () => true;')
        self.memory_click('#memoryReasoningKeyRemove')
        self.wait.until(lambda _: 'No key saved' in self.text('memoryReasoningKeyStatus'))
        http.assert_not_called()

    def test_memory_evaluation_edits_queued_cases_without_duplicates_or_lost_drafts(self):
        from selenium.webdriver.support.ui import Select
        self.memory_evaluation_fixture()
        query = self.browser.find_element(self.By.ID, 'memoryEvaluationQuery')
        query.send_keys('Original no-match question'); self.memory_click('#memoryEvaluationAdd')
        query.send_keys('Second no-match question'); self.memory_click('#memoryEvaluationAdd')
        self.memory_click('#memoryEvaluationCases button[aria-label="Edit question 1"]')
        query.clear(); self.memory_click('#memoryEvaluationAdd')
        self.assertIn('Enter a question', self.text('memoryEvaluationFeedback'))
        self.assertIn('Original no-match question', self.text('memoryEvaluationCases'))
        query.send_keys('Corrected no-match question')
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.assertIn('Save question changes', self.text('memoryEvaluationFeedback'))
        self.memory_click('#memoryEvaluationAdd')
        rows = self.browser.find_elements(self.By.CSS_SELECTOR, '#memoryEvaluationCases > li')
        self.assertEqual(len(rows), 2)
        self.assertIn('Corrected no-match question', rows[0].text)
        self.assertNotIn('Original no-match', self.text('memoryEvaluationCases'))
        query.send_keys('Unsaved third draft')
        self.memory_click('#memoryEvaluationCases button[aria-label="Edit question 2"]')
        self.assertEqual(query.get_property('value'), 'Unsaved third draft')
        self.assertIn('current question draft', self.text('memoryEvaluationFeedback'))
        query.clear(); self.memory_click('#memoryEvaluationCases button[aria-label="Edit question 2"]')
        self.memory_click('#memoryEvaluationCases button[aria-label="Remove question 2"]')
        self.assertEqual(query.get_property('value'), 'Second no-match question')
        self.assertEqual(self.text('memoryEvaluationAdd'), 'Add question to run')
        self.memory_click('#memoryEvaluationAdd')
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: '2 questions.' in self.text('memoryEvaluationResult'))
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('memoryEvaluationCases'), '')
        self.assertEqual(query.get_property('value'), '')
        self.assertEqual(self.text('memoryEvaluationAdd'), 'Add question to run')

    def test_memory_evaluation_links_missed_sources_to_current_owner_corrections(self):
        from selenium.webdriver.support.ui import Select
        store, owner, identities = self.memory_evaluation_fixture()
        before = store.list_memories(owner)
        self.browser.find_element(self.By.ID, 'memoryEvaluationQuery').send_keys('mountain hiking')
        expected = Select(self.browser.find_element(self.By.ID, 'memoryEvaluationExpected'))
        for identity in identities:
            expected.select_by_value(identity)
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: '2 missed' in self.text('memoryEvaluationDetails'))
        missed = self.browser.find_elements(self.By.CSS_SELECTOR, '#memoryEvaluationDetails [data-missed-source]')
        self.assertEqual({row.get_attribute('data-missed-source') for row in missed}, set(identities[1:]))
        self.assertTrue(all('Expected but not retrieved:' in row.text for row in missed))
        self.memory_click(f'#memoryEvaluationDetails [data-missed-source="{identities[1]}"] a')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, f'memory-{identities[1]}').is_displayed())
        self.assertIn('I prefer the coast', self.text(f'memory-{identities[1]}'))
        self.assertEqual(store.list_memories(owner), before)
        self.capture('memory-evaluation-missed-source-review')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('memoryEvaluationDetails'), '')

    def test_memory_evaluation_score_bands_explain_high_score_false_matches(self):
        from selenium.webdriver.support.ui import Select
        from selenium.webdriver.common.keys import Keys
        store, owner, identities = self.memory_evaluation_fixture()
        before = store.list_memories(owner)
        self.browser.find_element(self.By.ID, 'memoryEvaluationQuery').send_keys('mountain hiking')
        cutoff = self.browser.find_element(self.By.ID, 'memoryEvaluationThreshold').get_property('value')
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: 'Observed relevance in this reviewed run only.' in self.text('memoryEvaluationScoreBands'))
        rows = self.browser.find_elements(self.By.CSS_SELECTOR, '#memoryEvaluationScoreBands tbody tr')
        self.assertEqual(len(rows), 4)
        self.assertIn('not applicable', rows[0].text)
        self.assertIn('0.0%', rows[-1].text)
        self.assertIn('scores are not probabilities', self.text('memoryEvaluationScoreBands'))
        self.assertIn('No cutoff or model is changed', self.text('memoryEvaluationScoreBands'))
        Select(self.browser.find_element(self.By.ID, 'memoryEvaluationExpected')).select_by_value(identities[0])
        self.assertEqual(self.text('memoryEvaluationScoreBands'), '')
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: '100.0%' in self.text('memoryEvaluationScoreBands'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'memoryEvaluationThreshold').get_property('value'), cutoff)
        self.assertEqual(store.list_memories(owner), before)
        band = self.browser.find_element(self.By.ID, 'memoryEvaluationScoreBands')
        self.assertEqual(band.get_attribute('role'), 'region')
        self.assertEqual(band.get_attribute('tabindex'), '0')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=390,height=900,deviceScaleFactor=1,mobile=True))
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.browser.execute_script('arguments[0].focus()', band)
        band.send_keys(Keys.ARROW_RIGHT)
        self.wait.until(lambda _: self.browser.execute_script('return arguments[0].scrollLeft > 0', band))
        self.browser.execute_script("document.getElementById('memoryEvaluationScoreBands').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('memory-evaluation-score-diagnostics')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('memoryEvaluationScoreBands'), '')

    def test_multi_case_memory_evaluation_metrics_citations_mobile_and_clearing(self):
        from selenium.webdriver.support.ui import Select
        store,owner,identities=self.memory_evaluation_fixture()
        query=self.browser.find_element(self.By.ID,'memoryEvaluationQuery')
        expected=Select(self.browser.find_element(self.By.ID,'memoryEvaluationExpected'))
        query.send_keys('mountain hiking'); expected.select_by_value(identities[0]); self.memory_click('#memoryEvaluationAdd')
        query.send_keys('coast preference'); expected.select_by_value(identities[1]); expected.select_by_value(identities[2])
        self.memory_click('#memoryEvaluationAdd')
        query.send_keys('astronomy <img src=x onerror="window.evaluationLeak=true">')
        self.memory_click('#memoryEvaluationAdd')
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryEvaluationCases > li')),3)
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: '3 questions. Precision: 100.0%. Recall: 100.0%.' in self.text('memoryEvaluationResult'))
        self.assertIn('Negative-case abstention: 100.0%',self.text('memoryEvaluationResult'))
        self.assertIn('Owner-checked citations: 3',self.text('memoryEvaluationResult'))
        self.assertIn('record correctness: 100.0%',self.text('memoryEvaluationResult'))
        self.assertIn('Indexed model fingerprint:',self.text('memoryEvaluationResult'))
        self.assertIn('4 dimensions; 3 memories.',self.text('memoryEvaluationResult'))
        self.assertIn('This run alone cannot establish model drift.',self.text('memoryEvaluationResult'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryEvaluationDetails > li')),3)
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryEvaluationDetails a')),3)
        self.assertFalse(self.browser.execute_script('return Boolean(window.evaluationLeak)'))
        self.assertIn('astronomy <img',self.text('memoryEvaluationDetails'))
        self.browser.execute_script("document.querySelector('#memoryEvaluationForm').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('memory-evaluation-multi-case-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#memoryEvaluationResult').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('memory-evaluation-multi-case-mobile')
        self.memory_click(f'#memoryEvaluationDetails a[href="/settings/diagnostics/#memory-{identities[0]}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,f'memory-{identities[0]}').is_displayed())
        self.assertIn('mountain preference',self.browser.find_element(self.By.ID,f'memory-{identities[0]}').text)
        self.browser.back()
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'memoryEvaluationQuery').is_displayed())
        self.browser.find_element(self.By.ID,'memoryEvaluationQuery').send_keys('synthetic draft to clear')
        self.memory_click('#memoryEvaluationAdd')
        self.memory_click('#memoryEvaluationClear')
        self.assertEqual(self.text('memoryEvaluationCases'),''); self.assertEqual(self.text('memoryEvaluationDetails'),'')
        self.browser.find_element(self.By.ID,'memoryEvaluationQuery').send_keys('private synthetic draft')
        self.memory_click('#memoryEvaluationAdd')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        for identity in ('memoryEvaluationCases','memoryEvaluationDetails','memoryEvaluationResult','memoryEvaluationFeedback'):
            self.assertEqual(self.text(identity),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'memoryEvaluationQuery').get_property('value'),'')

    def test_reviewed_synthetic_model_comparison_verdict_metrics_outage_and_mobile(self):
        # This tests rendered synthetic reports; current-source eligibility is tested separately.
        from apps.ml_engine.services.retrieval_holdout import RAW
        self.enterContext(patch('apps.ml_engine.services.retrieval_holdout.cohort',return_value=json.loads(RAW)))
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from apps.ml_engine.services.retrieval_quality import compare, MODELS
        from apps.ml_engine.services.persistent_memory import RETRIEVAL_PROTOCOLS
        from apps.ml_engine.services.retrieval_holdout import cohort
        from tests.test_retrieval_quality import contract_comparison, ContractEmbeddings
        self.enterContext(override_settings(ALFRED_SYNTHETIC_QUALITY_ENABLED=True))
        self.memory_evaluation_fixture()
        report=contract_comparison()
        with patch('apps.ml_engine.services.retrieval_quality.compare',return_value=report):
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: 'ELIGIBLE FOR REVIEW' in self.text('memoryComparisonStatus'))
        self.assertIn('Active model unchanged',self.text('memoryComparisonStatus'))
        self.assertIn('policy synthetic-retrieval-v1',self.text('memoryComparisonResults'))
        self.assertIn('independent baseline and candidate measurements',self.text('memoryComparisonResults'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryComparisonResults details')),24)
        self.memory_click('#memoryComparisonResults details summary')
        self.assertIn('Expected: trail, corrected',self.text('memoryComparisonResults'))
        self.assertIn('24 questions per model',self.text('memoryComparisonPolicy'))
        self.assertIn('Weekly local search-quality check',self.text('memoryWeeklyCheck'))  # AI-16, on by default
        self.assertIn('candidate 100.0%',self.text('memoryComparisonResults'))
        self.assertIn('stale source rejected: true',self.text('memoryComparisonResults'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryComparisonResults article')),2)
        self.assertIn('Development — not independent acceptance',self.text('memoryComparisonResults'))
        self.assertIn('Positive-case precision@k / recall@k',self.text('memoryComparisonResults'))
        self.assertIn('Precision divides by k; recall divides by expected references.',self.text('memoryComparisonResults'))
        self.assertIn('Retrieval errors: 0 unexpected references',self.text('memoryComparisonResults'))
        heldout=compare(MODELS[0],MODELS[0],adapters={MODELS[0]:ContractEmbeddings(cohorts=(cohort(),))},suite='held_out',candidate_protocol=RETRIEVAL_PROTOCOLS[1])
        Select(self.browser.find_element(self.By.ID,'memoryComparisonSuite')).select_by_value('held_out')
        Select(self.browser.find_element(self.By.ID,'memoryComparisonProtocol')).select_by_value(RETRIEVAL_PROTOCOLS[1])
        self.assertIn('12 questions per model',self.text('memoryComparisonPolicy'))
        with patch('apps.ml_engine.services.retrieval_quality.compare',return_value=heldout) as compared:
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: 'Independent held-out — evaluation only' in self.text('memoryComparisonResults'))
        self.assertEqual(compared.call_args.kwargs,dict(suite='held_out',candidate_protocol=RETRIEVAL_PROTOCOLS[1]))
        self.assertIn('same installed model; independent protocol measurements',self.text('memoryComparisonResults'))
        self.assertIn('Retrieval source frozen at 0651e7a9fb48',self.text('memoryComparisonResults'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryComparisonResults details')),12)
        self.memory_click('#memoryComparisonResults details summary')
        self.assertIn('Expected: pigment, counterclaim',self.text('memoryComparisonResults'))
        self.capture('independent-heldout-contract-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.querySelector('#memoryComparisonStatus').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('independent-heldout-contract-mobile')
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),390)
        Select(self.browser.find_element(self.By.ID,'memoryComparisonSuite')).select_by_value('development')
        Select(self.browser.find_element(self.By.ID,'memoryComparisonProtocol')).select_by_value(RETRIEVAL_PROTOCOLS[0])
        guarded=report|dict(decision='REJECT',baseline=None,candidate=None,differences=[],reasons=['source_or_owner_revalidation_failed'])
        guarded.pop('candidate_execution')
        with patch('apps.ml_engine.services.retrieval_quality.compare',return_value=guarded):
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: 'incomplete model evidence' in self.text('memoryComparisonResults'))
        self.assertNotIn('independent baseline and candidate measurements',self.text('memoryComparisonResults'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryComparisonResults article')),0)
        from threading import Event
        started,finish=Event(),Event()
        def delayed_comparison(*args,**kwargs):
            started.set(); self.wait_outside_turn(finish, 10); return report
        with patch('apps.ml_engine.services.retrieval_quality.compare',side_effect=delayed_comparison):
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: started.is_set())
            self.memory_click('#memoryRefreshButton')
            self.wait.until(lambda _: 'cancelled by refresh' in self.text('memoryComparisonStatus'))
            finish.set()
            self.browser.execute_async_script('const done=arguments[0];setTimeout(done,400)')
        self.assertEqual(self.text('memoryComparisonResults'),'')
        self.assertNotIn('Comparing',self.text('memoryComparisonStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'memoryComparisonForm').get_attribute('aria-busy'),'false')
        started.clear(); finish.clear()
        with patch('apps.ml_engine.services.retrieval_quality.compare',side_effect=delayed_comparison):
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: started.is_set())
            with patch('apps.ml_engine.services.memory_learning.MemoryLearning.candidates',side_effect=EmbeddingUnavailable('SYNTHETIC refresh unavailable')):
                self.memory_click('#memoryRefreshButton')
                self.wait.until(lambda _: 'Local model is unavailable' in self.text('memoryFeedback'))
            self.assertIn('cancelled by refresh',self.text('memoryComparisonStatus'))
            self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'#memoryComparisonForm button').is_enabled())
            finish.set()
        with patch('apps.ml_engine.services.retrieval_quality.compare',side_effect=EmbeddingUnavailable('SYNTHETIC-PRIVATE outage')):
            self.memory_click('#memoryComparisonForm button')
            self.wait.until(lambda _: 'Comparison incomplete:' in self.text('memoryComparisonStatus'))
        self.assertEqual(self.text('memoryComparisonResults'),'')
        self.assertNotIn('SYNTHETIC-PRIVATE',self.text('memoryComparisonStatus'))
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('memoryComparisonStatus'),'')

    def test_multi_case_memory_evaluation_stale_source_and_model_outage_keep_drafts(self):
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.memory_learning import MemoryLearning
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        store,owner,identities=self.memory_evaluation_fixture()
        query=self.browser.find_element(self.By.ID,'memoryEvaluationQuery')
        Select(self.browser.find_element(self.By.ID,'memoryEvaluationExpected')).select_by_value(identities[0])
        query.send_keys('mountain private draft'); self.memory_click('#memoryEvaluationAdd')
        retrieve=MemoryStore.retrieve
        def correcting(instance,user,text,**kwargs):
            result=retrieve(instance,user,text,**kwargs)
            MemoryLearning(store).revise(owner,[identities[0]],{'statement':'corrected mountain preference'},verified=True)
            return result
        with patch.object(MemoryStore,'retrieve',autospec=True,side_effect=correcting):
            self.memory_click('#memoryEvaluationForm button[type="submit"]')
            self.wait.until(lambda _: 'Memory changed.' in self.text('memoryEvaluationFeedback'))
        self.assertIn('mountain private draft',self.text('memoryEvaluationCases'))
        self.assertEqual(self.text('memoryEvaluationResult'),''); self.assertEqual(self.text('memoryEvaluationDetails'),'')
        self.memory_click('#memoryRefreshButton')
        self.wait.until(lambda _: 'corrected mountain preference' in self.text('memoryList'))
        self.assertIn('An expected source changed',self.text('memoryEvaluationCases'))
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: 'cannot be substituted automatically' in self.text('memoryEvaluationFeedback'))
        self.memory_click('#memoryEvaluationCases button[aria-label="Remove question 1"]')
        current=next(record['id'] for record in store.list_memories(owner) if 'corrected' in record['content']['statement'])
        query.send_keys('mountain retry draft'); Select(self.browser.find_element(self.By.ID,'memoryEvaluationExpected')).select_by_value(current)
        with patch.object(MemoryStore,'retrieve',side_effect=EmbeddingUnavailable('SYNTHETIC-PRIVATE F:/synthetic/private-key.txt')):
            self.memory_click('#memoryEvaluationForm button[type="submit"]')
            self.wait.until(lambda _: 'Local model is unavailable.' in self.text('memoryEvaluationFeedback'))
        self.assertEqual(query.get_property('value'),'mountain retry draft')
        self.assertNotIn('SYNTHETIC-PRIVATE',self.text('memoryEvaluationFeedback'))
        self.memory_click('#memoryEvaluationForm button[type="submit"]')
        self.wait.until(lambda _: 'First match correct: yes.' in self.text('memoryEvaluationResult'))
        self.browser.execute_script("document.querySelector('#memoryEvaluationResult').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('memory-evaluation-stale-source-and-retry')

    def test_memory_evaluation_pending_pagehide_discards_late_response_and_over_limit_preserves_cases(self):
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.memory_learning import MemoryLearning
        store,owner,identities=self.memory_evaluation_fixture()
        query=self.browser.find_element(self.By.ID,'memoryEvaluationQuery')
        query.send_keys('mountain pending draft'); self.memory_click('#memoryEvaluationAdd')
        entered=threading.Event(); release=threading.Event(); self.addCleanup(release.set)
        retrieve=MemoryStore.retrieve
        def delayed(instance,user,text,**kwargs):
            entered.set(); self.wait_outside_turn(release, 10); return retrieve(instance,user,text,**kwargs)
        with patch.object(MemoryStore,'retrieve',autospec=True,side_effect=delayed):
            self.memory_click('#memoryEvaluationForm button[type="submit"]')
            self.wait.until(lambda _: entered.is_set())
            self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
            release.set(); self.wait.until(lambda _: type(self).active_requests==0)
            self.assertEqual(self.text('memoryEvaluationDetails'),''); self.assertEqual(self.text('memoryEvaluationCases'),'')
            self.assertEqual(self.text('memoryEvaluationResult'),''); self.assertEqual(query.get_property('value'),'')
            self.assertEqual(self.browser.find_element(self.By.ID,'memoryEvaluationForm').get_attribute('aria-busy'),'false')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: len(self.browser.find_element(self.By.ID,'memoryEvaluationExpected').find_elements(self.By.TAG_NAME,'option'))==4)
        self.assertEqual(self.browser.execute_script("return [...document.querySelector('#memoryEvaluationExpected').selectedOptions].map(option=>option.value)"),[''])
        for index in range(20):
            query.send_keys(f'synthetic question {index+1}'); self.memory_click('#memoryEvaluationAdd')
        query.send_keys('synthetic question 21')
        with patch.object(MemoryLearning,'evaluate',side_effect=AssertionError('An oversized cohort must not run')) as evaluate:
            self.memory_click('#memoryEvaluationAdd')
            self.assertIn('no cases were dropped',self.text('memoryEvaluationFeedback'))
            self.memory_click('#memoryEvaluationForm button[type="submit"]')
            self.assertIn('no cases were dropped',self.text('memoryEvaluationFeedback'))
            evaluate.assert_not_called()
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#memoryEvaluationCases > li')),20)
        self.assertEqual(query.get_property('value'),'synthetic question 21')
        self.capture('memory-evaluation-limit-preserves-cases')

    def test_candidate_verification_and_correction_refresh_owned_settings(self):
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-learning-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'No verified memories saved.' in self.text('memoryList'))
        payload={'action':'extract','text':'synthetic mountain <img src=x onerror="window.memoryLeak=true">','provenance':{'source':'synthetic browser review'},'sensitivity':'public'}
        self.assertEqual(self.memory_post('learning',payload,False)['status'],403)
        extracted=self.memory_post('learning',payload); self.assertEqual(extracted['status'],201); self.assertIn('no-store',extracted['cache'])
        self.assertEqual(store.list_memories(owner),[])
        candidate=extracted['data']['candidate_ids'][0]
        self.assertEqual(self.memory_post('learning',{'action':'verify','id':candidate,'verified':False})['status'],400)
        verified=self.memory_post('learning',{'action':'verify','id':candidate,'verified':True})
        self.assertEqual(verified['status'],200); identity=verified['data']['id']
        self.browser.refresh(); self.wait.until(lambda _: 'synthetic mountain' in self.text('memoryList'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.memoryLeak)'))
        self.memory_click('#memoryList details[data-memory-correction] summary')
        correction=self.browser.find_element(self.By.CSS_SELECTOR,'#memoryList textarea')
        correction.clear(); correction.send_keys('synthetic corrected hiking preference')
        self.memory_click('#memoryList form button')
        self.assertEqual(store.list_memories(owner)[0]['id'],identity)
        self.memory_click('#memoryList details[data-memory-correction] input[type="checkbox"]')
        self.memory_click('#memoryList form button')
        self.wait.until(lambda _: self.text('memoryFeedback')=='Verified correction saved.')
        self.wait.until(lambda _: 'synthetic corrected hiking preference' in self.text('memoryList'))
        self.assertNotIn('<img',self.browser.find_element(self.By.ID,'memoryList').get_attribute('innerHTML'))
        self.assertEqual(store.restore_owner(owner),1); self.assertNotEqual(store.list_memories(owner)[0]['id'],identity)
        self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'synthetic corrected hiking preference' in self.text('memoryList'))
        from selenium.webdriver.support.ui import Select
        query=self.browser.find_element(self.By.ID,'memoryEvaluationQuery')
        query.send_keys('synthetic hiking question')
        Select(self.browser.find_element(self.By.ID,'memoryEvaluationExpected')).select_by_value(store.list_memories(owner)[0]['id'])
        self.memory_click('#memoryEvaluationForm button')
        self.wait.until(lambda _: 'First match correct: yes.' in self.text('memoryEvaluationResult'))
        Select(self.browser.find_element(self.By.ID,'memoryEvaluationExpected')).select_by_value('')
        self.memory_click('#memoryEvaluationForm button')
        self.wait.until(lambda _: 'Unexpected match returned.' in self.text('memoryEvaluationResult'))
        self.capture('memory-candidate-explicit-verification-correction')

    def test_stale_correction_keeps_draft_and_requires_review_of_current_memory(self):
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.memory_learning import MemoryLearning
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-quality-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        original=store.save_verified(owner,{'statement':'synthetic original'}, {'source':'synthetic owner review'},verified=True)
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'synthetic original' in self.text('memoryList'))
        self.memory_click('#memoryList details[data-memory-correction] summary')
        correction=self.browser.find_element(self.By.CSS_SELECTOR,'#memoryList textarea')
        correction.clear(); correction.send_keys('synthetic stale draft <img src=x onerror="window.memoryLeak=true">')
        self.memory_click('#memoryList details[data-memory-correction] input[type="checkbox"]')
        winner=MemoryLearning(store).revise(owner,[original],{'statement':'synthetic current winner'},verified=True)
        self.memory_click('#memoryList form button')
        self.wait.until(lambda _: 'Memory changed.' in self.text('memoryFeedback'))
        self.assertIn('synthetic stale draft',correction.get_attribute('value'))
        self.assertEqual(store.list_memories(owner)[0]['id'],winner)
        self.memory_click('#memoryRefreshButton')
        self.wait.until(lambda _: 'synthetic current winner' in self.text('memoryList'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.memoryLeak)'))
        self.browser.find_element(self.By.ID,'memoryEvaluationQuery').send_keys('synthetic transient private query')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide'));")
        self.assertEqual(self.text('memoryList'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'memoryEvaluationQuery').get_attribute('value'),'')
        self.assertEqual(self.text('memoryEvaluationResult'),'')
        self.capture('memory-stale-edit-requires-refresh')

    def test_encrypted_memory_sync_and_mock_reasoning_use_session_scope(self):
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.memory_sync import MemorySynchronizer, MockCloudProvider
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-sync-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),
            ALFRED_MEMORY_SYNC_MOCK_DIR=str(root/'mock'),ALFRED_MEMORY_MOCK_REASONING=True))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        store.save_verified(owner,{'note':'synthetic public mountain preference'},{'source':'synthetic'},sensitivity='public',verified=True)
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'synthetic public mountain preference' in self.text('memoryList'))
        post=self.memory_post
        configure={'action':'configure','enabled':True,'consent':True}
        self.assertEqual(post('sync',configure,False)['status'],403)
        self.assertEqual(post('sync',configure)['status'],200)
        uploaded=post('sync',{'action':'sync'}); self.assertEqual(uploaded['data']['result'],'uploaded')
        self.assertIn('no-store',uploaded['cache'])
        self.assertEqual(post('reason',{'query':'mountain','consent':False,'query_sensitivity':'public'})['status'],400)
        self.assertEqual(post('reason',{'query':'mountain','consent':True,'query_sensitivity':'public'})['status'],200)
        self.assertEqual(post('reset',{'confirm':True})['data']['deleted'],1)
        self.assertEqual(post('sync',{'action':'sync'})['status'],200)
        self.assertEqual(store.restore_owner(owner),0)
        sync=MemorySynchronizer(store,MockCloudProvider(root/'mock'))
        self.assertEqual(sync.status(owner)['revision'],2)
        self.capture('memory-encrypted-mock-sync-session')

    def test_module_navigation_banking_pagination_and_loaded_record_filters(self):
        from selenium.webdriver.common.keys import Keys
        from apps.expenses.models import BankAccount
        from apps.loans.models import Loan
        from datetime import date
        owner=self.scenario['user']; foreign=get_user_model().objects.create_user(username='synthetic-banking-other')
        BankAccount.objects.create(user=foreign,bank_name='FOREIGN-BANK-NOT-VISIBLE',account_number='987654321000',current_balance=999)
        for index in range(27):
            BankAccount.objects.create(user=owner,bank_name=f'Synthetic Bank {index:02d}',account_number=f'10000000{index:04d}',current_balance=None if index==0 else 0)
        Loan.objects.create(user=owner,loan_type='personal',lender='Zebra Synthetic Loan',principal=1000,remaining_balance=1000,emi=100,
            interest_rate=5,tenure_months=10,start_date=date(2026,1,1))
        self.login(); self.browser.get(self.live_server_url+'/expenses/#bankAccountsPanel')
        self.wait.until(lambda _: 'owned accounts' in self.text('bankAccountsStatus'))
        self.assertNotIn('FOREIGN-BANK-NOT-VISIBLE',self.text('bankAccountsPanel'))
        self.assertIn('Balance unavailable',self.text('bankAccountsBody'))
        self.assertIn('****0000',self.text('bankAccountsBody'))
        self.assertNotIn('100000000000',self.text('bankAccountsBody'))
        self.memory_click('#bankAccountsNext')
        self.wait.until(lambda _: 'page 2' in self.text('bankAccountsStatus'))
        self.assertTrue(self.browser.find_element(self.By.ID,'bankAccountsPrevious').is_enabled())
        self.capture('ui-d-banking-owned-pagination')
        self.browser.get(self.live_server_url+'/loans/')
        self.wait.until(lambda _: 'Zebra Synthetic Loan' in self.text('loanTableBody'))
        search=self.browser.find_element(self.By.ID,'loanTableBodySearch'); search.send_keys('Zebra')
        self.assertIn('1 record shown',self.browser.find_element(self.By.CSS_SELECTOR,'[data-table-controls="loanTableBody"] [data-table-count]').text)
        self.assertIn('Zebra',self.text('loanTableBody'))
        self.browser.execute_script("document.querySelector('[data-table-controls=loanTableBody]').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('ui-d-loan-filter')
        search.send_keys(Keys.CONTROL,'a',Keys.BACKSPACE)
        original=[row.text for row in self.browser.find_elements(self.By.CSS_SELECTOR,'#loanTableBody tr')]
        from selenium.webdriver.support.ui import Select
        Select(self.browser.find_element(self.By.ID,'loanTableBodySort')).select_by_value('desc')
        self.assertIn('Zebra',self.browser.find_elements(self.By.CSS_SELECTOR,'#loanTableBody tr')[0].text)
        Select(self.browser.find_element(self.By.ID,'loanTableBodySort')).select_by_value('')
        self.assertEqual([row.text for row in self.browser.find_elements(self.By.CSS_SELECTOR,'#loanTableBody tr')],original)
        from selenium.common.exceptions import StaleElementReferenceException
        def select_current_row(_):
            try:
                self.memory_click('#loanTableBody input[type=checkbox]')
                return True
            except StaleElementReferenceException:
                return False
        self.wait.until(select_current_row)
        search.send_keys('NO-MATCH-SYNTHETIC')
        self.assertIn('kept for review',self.browser.find_element(self.By.CSS_SELECTOR,'[data-table-controls="loanTableBody"] [data-table-count]').text)
        self.browser.get(self.live_server_url+'/investments/')
        self.wait.until(lambda _: self.text('investmentPositionsBody'))
        search=self.browser.find_element(self.By.ID,'investmentPositionsBodySearch'); search.send_keys('NO-MATCH-SYNTHETIC')
        self.assertEqual(self.text('investmentPositionsBody'),'')
        self.assertIn('0 records shown',self.browser.find_element(self.By.CSS_SELECTOR,'[data-table-controls="investmentPositionsBody"] [data-table-count]').text)
        self.browser.execute_script("document.querySelector('[data-table-controls=investmentPositionsBody]').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('ui-d-investment-empty-filter')
        self.browser.get(self.live_server_url+'/mobility/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerComposer').is_displayed())
        self.wait.until(lambda _: self.text('plannerStyle'))
        self.memory_click('#sidebarMenu a[href="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').is_displayed())
        self.open_answer_options()
        from selenium.webdriver.support.ui import Select
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('travel')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceScope').get_attribute('value'),'travel')

    def test_dashboard_reloads_only_after_a_data_change_and_redraws_only_changed_cards(self):
        from apps.loans.models import Loan
        self.login()
        cards = "document.querySelectorAll('#dashboardSummaryCards .metric-card')"
        self.wait.until(lambda _: self.browser.execute_script(f"return {cards}.length") >= 4)
        self.browser.execute_script(f'''
            window.liveCalls = [];
            const original = window.fetch;
            window.fetch = (url, options) => {{ window.liveCalls.push(String(url)); return original(url, options); }};
            window.cardsBefore = [...{cards}];
            window.busyShown = false;
            const progress = document.getElementById('alfredTopProgress');
            const overlay = document.getElementById('dashboardRoot');
            new MutationObserver(() => {{
                if (progress.classList.contains('is-visible') || overlay.dataset.pageBusy === 'true') window.busyShown = true;
            }}).observe(document.body, {{ attributes: true, subtree: true, attributeFilter: ['class', 'data-page-busy'] }});
        ''')
        check = '''
            const done = arguments[0];
            Alfred.checkLiveVersion().then(() => setTimeout(() => done(window.liveCalls.filter(url => !url.includes('/data-version/'))), 500));
        '''
        # Idle: version checks only, no data reloads.
        self.assertEqual(self.browser.execute_async_script(check), [])
        self.assertEqual(self.browser.execute_async_script(check), [])
        loan = Loan.objects.get(user__username='acceptance_demo')
        loan.remaining_balance -= 1000
        loan.save()  # No request: like a background import.
        before = self.browser.execute_script("return window.cardsBefore[3].textContent")
        self.assertIn('/api/expenses/dashboard/', self.browser.execute_async_script(check))
        self.wait.until(lambda _: self.browser.execute_script(f"return {cards}[3].textContent") != before)
        connected = self.browser.execute_script("return window.cardsBefore.map(card => card.isConnected)")
        self.assertEqual(connected[:4], [True, True, True, False])
        # A background reload updates values quietly: no progress bar, no busy overlay.
        self.assertFalse(self.browser.execute_script("return window.busyShown"))

    def test_dashboard_whose_first_load_was_rate_limited_loads_at_the_next_check(self):
        self.login()
        self.browser.get(self.live_server_url + "/dashboard/")
        self.wait.until(lambda _: '80,000' in self.text('dashboardSummaryCards'))
        # A page load whose dashboard request answers 429, as when the account's API budget is used up.
        self.browser.execute_script('''
            const original = window.fetch;
            window.fetch = (url, options) => {
                if (String(url).includes('/api/expenses/dashboard/') && !window.limitedOnce) {
                    window.limitedOnce = true;
                    return Promise.resolve(new Response(JSON.stringify({detail: 'Too many requests. Please wait and try again.'}),
                        {status: 429, headers: {'Content-Type': 'application/json'}}));
                }
                return original(url, options);
            };
            Alfred.setHTML(document.getElementById('dashboardSummaryCards'), '');
            loadDashboard();
        ''')
        self.wait.until(lambda _: 'Too many requests' in self.text('dashboardRoot'))
        self.assertEqual(self.text('dashboardSummaryCards'), '')
        self.browser.execute_async_script("Alfred.checkLiveVersion().then(arguments[0])")
        self.wait.until(lambda _: '80,000' in self.text('dashboardSummaryCards'))

    def test_loan_balance_from_schedule_is_labelled_as_estimate(self):
        from datetime import date
        from apps.loans.models import Loan
        owner = self.scenario['user']
        Loan.objects.filter(user=owner).delete()
        terms = dict(user=owner, loan_type='personal', principal=100000, emi=5000, interest_rate=10, tenure_months=24,
                     start_date=date(2026, 1, 1), verification_status='confirmed')
        recorded = Loan.objects.create(lender='Synthetic Recorded Lender', remaining_balance=40000, **terms)
        estimated = Loan.objects.create(lender='Synthetic Schedule Lender', **terms)
        cache.clear()
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: 'Synthetic Schedule Lender' in self.text('loanTableBody'))
        labels = self.browser.find_elements(self.By.CSS_SELECTOR, '#loanTableBody [data-balance-basis="estimated"]')
        self.assertEqual([label.text for label in labels], ['Estimated from schedule (assumes on-time EMIs)'])
        row_of = lambda pk: self.browser.find_element(self.By.CSS_SELECTOR, f'button[onclick="editLoan({pk})"]').find_element(self.By.XPATH, './ancestor::tr')
        self.assertIn('assumes on-time EMIs', row_of(estimated.pk).text)
        self.assertNotIn('assumes on-time EMIs', row_of(recorded.pk).text)
        self.browser.get(self.live_server_url + '/expenses/')
        liabilities = '#balanceSheetPanel [data-balance-sheet-row="liabilities"]'
        self.wait.until(lambda _: 'Open loan liabilities' in self.browser.find_element(self.By.CSS_SELECTOR, liabilities).text)
        self.assertIn('estimated from schedule (assumes on-time EMIs)',
                      self.browser.find_element(self.By.CSS_SELECTOR, liabilities).text)

    def test_a_nearly_paid_loan_says_so_and_stays_open(self):
        from datetime import date
        from apps.loans.models import Loan
        owner = self.scenario['user']
        Loan.objects.filter(user=owner).delete()
        terms = dict(user=owner, loan_type='personal', principal=100000, emi=5000, interest_rate=10, tenure_months=24,
                     start_date=date(2026, 1, 1), verification_status='confirmed')
        nearly = Loan.objects.create(lender='Synthetic Nearly Paid Lender', remaining_balance=80, **terms)
        Loan.objects.create(lender='Synthetic Running Lender', remaining_balance=40000, **terms)
        cache.clear()
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: 'Synthetic Running Lender' in self.text('loanTableBody'))
        notes = self.browser.find_elements(self.By.CSS_SELECTOR, '#loanTableBody [data-loan-nearly-paid]')
        self.assertEqual(len(notes), 1)
        self.assertIn('Nearly paid', notes[0].text)
        self.assertIn('does not close loans on its own', notes[0].text)
        nearly.refresh_from_db()
        self.assertEqual(nearly.current_status, 'active')

    def test_loan_payment_review_sends_one_decision_per_click(self):
        # LOAN-03 in-app check 2026-12-12: after one decision the list reloads, and every reload added another click
        # listener to the rows that did not change, so the next click sent its decision two or three times.
        from apps.loans.models import Loan, LoanPaymentHistory
        owner = self.scenario['user']
        balance = Loan.objects.get(user=owner).remaining_balance
        cache.clear()
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: 'Demo Lender EMI' in self.text('loanDetectedRepayments'))
        self.memory_click('#loanDetectBtn')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '[data-loan-payment-review="accept"]')) >= 2)
        self.browser.execute_script("""window.reviewPosts = 0; const send = window.fetch;
            window.fetch = (url, options) => { if (String(url).includes('/review/')) window.reviewPosts++; return send(url, options); };""")
        for decision, done in (('accept', 'Payment accepted'), ('reject', 'Payment rejected')):
            for _ in range(2):  # the page reloads the list again (a refresh, another edit) before the next click
                self.browser.execute_async_script('const done = arguments[0]; Promise.resolve(loadLoanPage()).then(() => setTimeout(done, 300));')
                self.settle_page()
            before = self.browser.execute_script('return window.reviewPosts')
            self.memory_click(f'[data-loan-payment-review="{decision}"]')
            self.wait.until(lambda _: done in self.text('loanImportStatus'))
            self.settle_page()
            self.assertEqual(self.browser.execute_script('return window.reviewPosts') - before, 1, decision)
            self.assertIn(done, self.text('loanImportStatus'))
        statuses = sorted(LoanPaymentHistory.objects.filter(loan__user=owner).values_list('match_status', flat=True))
        self.assertIn('matched', statuses); self.assertIn('rejected', statuses)
        self.assertEqual(Loan.objects.get(user=owner).remaining_balance, balance)

    def test_currency_toggle_leads_with_the_home_currency_and_back(self):
        # FIN-15 owner request 2026-11-20: a toggle between the recorded currency and the home currency.
        from django.utils import timezone
        from apps.expenses.models import Expense
        from tests.test_exchange_rates import store_table
        owner = self.scenario['user']
        type(owner).objects.filter(pk=owner.pk).update(display_currency='INR')
        store_table(rates={'INR': '100', 'USD': '1.10'})
        Expense.objects.create(user=owner, amount='11.00', currency='USD', category='travel', raw_description='SYNTHETIC USD',
                               transaction_date=timezone.localdate(), source='manual')
        cache.clear()
        self.login(); self.browser.get(self.live_server_url + '/expenses/')
        self.browser.find_element(self.By.ID, 'expenseTimelineCard')  # opens the Transactions tab, as a person would
        note = lambda: ''.join(item.text for item in self.browser.find_elements(self.By.CSS_SELECTOR, '[data-expense-approximate]'))
        cell = lambda: self.browser.find_element(self.By.CSS_SELECTOR, '[data-expense-approximate]').find_element(self.By.XPATH, './ancestor::td').text
        self.wait.until(lambda _: 'at the' in note())
        self.assertTrue(cell().startswith('-$11.00'), cell())
        self.assertIn('1,000.00 at the', cell())
        self.memory_click('[data-currency-toggle] [data-currency-view="home"]')
        self.wait.until(lambda _: 'as recorded' in note())
        self.assertTrue(cell().startswith('≈ -'), cell())
        self.assertIn('$11.00 as recorded', cell())
        self.assertIn('Kept out of rupee totals', cell())
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, '[data-currency-view="home"]').get_attribute('aria-pressed'), 'true')
        self.memory_click('[data-currency-toggle] [data-currency-view="original"]')
        self.wait.until(lambda _: 'at the' in note())
        self.assertTrue(cell().startswith('-$11.00'), cell())
        # CI's native check found the first switch style too faint (axe color-contrast, 2026-11-20).
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            audit = self.browser.execute_async_script("const done=arguments[0];axe.run('[data-currency-toggle]',{runOnly:{type:'rule',values:['color-contrast']}}).then(r=>done(r.violations.map(v=>v.nodes.map(n=>n.target+': '+n.failureSummary))));")
            self.assertEqual(audit, [], theme)
        self.browser.execute_script('localStorage.removeItem("alfred.currencyView")')

    def test_loan_refresh_response_does_not_replace_rows_during_table_interaction(self):
        self.login()
        self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#loanTableBody input[type=checkbox]'))
        self.browser.execute_script('''
            Alfred.disableLiveRefresh('loans-live');
            const original = Alfred.fetchJSON;
            Alfred.fetchJSON = (url, options) => url !== '/api/loans/summary/' ? original(url, options) :
                original(url, options).then(payload => new Promise(resolve => {
                    window.releaseLoanResponse = () => { Alfred.fetchJSON = original; resolve(payload); };
                }));
            window.loanRefreshFinished = false;
            loadLoanPage({live:true}).finally(() => { window.loanRefreshFinished = true; });
        ''')
        self.wait.until(lambda _: self.browser.execute_script('return typeof window.releaseLoanResponse === "function"'))
        checkbox = self.browser.find_element(self.By.CSS_SELECTOR, '#loanTableBody input[type=checkbox]')
        self.browser.execute_script('window.loanRowBeforeRefresh = arguments[0]', checkbox)
        search = self.browser.find_element(self.By.ID, 'loanTableBodySearch')
        search.send_keys('NO-MATCH-SYNTHETIC')
        self.browser.execute_script('window.releaseLoanResponse()')
        self.wait.until(lambda _: self.browser.execute_script('return window.loanRefreshFinished'))
        self.assertTrue(checkbox.get_property('isConnected'))
        self.assertEqual(search.get_attribute('value'), 'NO-MATCH-SYNTHETIC')
        self.assertIn('0 records shown', self.browser.find_element(self.By.CSS_SELECTOR,
            '[data-table-controls="loanTableBody"] [data-table-count]').text)
        # Unchanged rows now stay in place; change the data so this row must be redrawn.
        from apps.loans.models import Loan
        Loan.objects.filter(user__username='acceptance_demo').update(lender='Refreshed Synthetic Lender')
        cache.clear()
        self.assertFalse(self.browser.execute_async_script('''
            const done = arguments[0];
            document.activeElement.blur();
            document.getElementById('loanPlannerRoot').dataset.liveRefreshLockedUntil = '0';
            loadLoanPage({live:true}).then(() => done(window.loanRowBeforeRefresh.isConnected));
        '''))
        self.assertIn('Refreshed Synthetic Lender', self.browser.execute_script(
            "return document.getElementById('loanTableBody').textContent"))

    def test_currency_source_cards_and_exact_decimal_formatting(self):
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from decimal import Decimal
        from datetime import date
        from apps.loans.models import LoanClosureDocument,Loan
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-currency-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.return_value='Your verified closure cost $99.00 USD.'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        owner=self.scenario['user']; loan=Loan.objects.filter(user=owner).first()
        document=LoanClosureDocument.objects.create(loan=loan,file_name='synthetic-currency.pdf',closure_amount=Decimal('1000000.01'),closure_date=date(2026,1,2),verification_status='verified')
        self.login()
        fmt=lambda amount,currency:self.browser.execute_script('return Alfred.formatRecordedMoney(arguments[0])',{'amount':amount,'currency':currency,'evidence_status':'verified'})
        self.assertEqual(fmt('1234567.89','INR'),'₹12,34,567.89 INR')
        self.assertEqual(fmt('999999999999999.99','USD'),'$999,999,999,999,999.99 USD')
        self.assertEqual(fmt('0.10','EUR'),'€0.10 EUR')
        self.assertEqual(fmt('-0.50','GBP'),'-£0.50 GBP')
        self.assertIn('Currency not recorded',fmt('1.00','UNKNOWN'))
        self.assertEqual(fmt('NaN','INR'),'Amount unavailable')
        self.assertEqual(self.browser.execute_script("return Alfred.formatRecordedMoney({amount:'0.00',currency:'INR',evidence_status:'unavailable'})"),'Financial evidence unavailable')
        self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: len(self.browser.find_element(self.By.ID,'intelligenceDocument').find_elements(self.By.TAG_NAME,'option'))>1)
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('documents')
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceDocument')).select_by_value(str(document.pk))
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain my closure evidence')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'Unsupported model figures' in self.text('intelligenceFeedback'))
        self.assertNotIn('$99.00',self.text('intelligenceAnswers'))
        self.assertIn('1,000,000.01 · Currency not recorded',self.text('intelligenceAnswers'))
        self.assertIn('verified',self.text('intelligenceAnswers'))
        self.capture('ui-c-canonical-currency-narrative-protection')
        self.browser.get(self.live_server_url+'/')
        self.wait.until(lambda _: self.text('dashboardSummaryCards'))
        self.capture('ui-c-finance-overview')
        self.memory_click('a[href="/ai/insights/?scope=finance#intelligencePanel"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceScope').get_attribute('value')=='finance')

    def test_intelligence_hub_pack_consent_review_citations_versions_and_invalidation(self):
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-hub-ui-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_KNOWLEDGE_GIT_AUTHORIZED=False, ALFRED_KNOWLEDGE_GIT_REMOTE=''))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        store = MemoryStore(root/'vault'); owner = self.scenario['user']
        source = store.save_verified(owner, {'statement': 'SYNTHETIC public hiking <b>reference</b>'}, {'source': 'synthetic reviewed guide'}, sensitivity='public', verified=True)
        store.save_verified(owner, {'statement': 'SYNTHETIC PRIVATE MUST STAY OUT OF PACKS'}, {'source': 'synthetic private'}, verified=True)
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'durable checkpoint' in self.text('knowledgeHubStatus'))
        self.assertFalse(self.browser.find_element(self.By.ID, 'knowledgeHubSources').is_enabled())
        self.memory_click('#knowledgeHubEnabled'); self.memory_click('#knowledgeHubPolicy button')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'knowledgeHubSources').is_enabled())
        self.assertNotIn('PRIVATE MUST', self.text('knowledgeHubSources'))
        Select(self.browser.find_element(self.By.ID, 'knowledgeHubSources')).select_by_value(source)
        self.memory_click('#knowledgeHubDraft button')
        self.wait.until(lambda _: 'DRAFT' in self.text('knowledgeHubPacks'))
        packs = self.browser.find_element(self.By.ID, 'knowledgeHubPacks')
        self.assertEqual(packs.aria_role, 'region')
        self.assertEqual(packs.accessible_name, 'Knowledge packs')
        self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR, '#knowledgeHubPacks b'), [])
        self.assertIn('/settings/#memory-'+source, self.browser.find_element(self.By.CSS_SELECTOR, '#knowledgeHubPacks a').get_attribute('href'))
        self.memory_click('#knowledgeHubPacks article button.btn-outline-primary')
        self.wait.until(lambda _: 'check its confirmation' in self.text('knowledgeHubFeedback'))
        self.memory_click('#knowledgeHubPacks article input[type=checkbox]')
        self.memory_click('#knowledgeHubPacks article button.btn-outline-primary')
        self.wait.until(lambda _: 'PROMOTED' in self.text('knowledgeHubPacks'))
        self.assertFalse(self.browser.find_element(self.By.ID, 'knowledgeHubSync').is_enabled())
        self.assertFalse(self.browser.find_element(self.By.ID, 'knowledgeHubRemoteConsent').is_enabled())
        self.capture('intelligence-hub-reviewed-desktop')
        self.browser.set_window_size(390, 900)
        self.memory_click('#knowledgeHubRefresh')
        self.wait.until(lambda _: 'PROMOTED' in self.text('knowledgeHubPacks'))
        self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth + 1'))
        self.capture('intelligence-hub-reviewed-narrow')
        self.browser.set_window_size(1440, 1200)
        self.browser.refresh()
        self.wait.until(lambda _: 'PROMOTED' in self.text('knowledgeHubPacks'))
        store.delete_memory(owner, source)
        self.memory_click('#knowledgeHubRefresh')
        self.wait.until(lambda _: 'SOURCE_CHANGED' in self.text('knowledgeHubPacks'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, '#knowledgeHubPacks article button.btn-outline-primary').is_enabled())
        self.memory_click('#knowledgeHubPacks article input[type=checkbox]')
        self.memory_click('#knowledgeHubPacks article button.btn-outline-danger')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#knowledgeHubPacks article button.btn-outline-danger').get_attribute('disabled'))
        self.memory_click('#knowledgeHubCheckpoint')
        self.wait.until(lambda _: 'Local review saved' in self.text('knowledgeHubFeedback'))
        self.assertEqual(len(store.list_memories(owner)), 1)

    def test_intelligence_hub_failed_draft_retains_selection_and_pagehide_clears_data(self):
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.knowledge_hub import KnowledgeHub
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-hub-ui-failure-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_KNOWLEDGE_GIT_AUTHORIZED=False, ALFRED_KNOWLEDGE_GIT_REMOTE=''))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        store = MemoryStore(root/'vault'); owner = self.scenario['user']
        source = store.save_verified(owner, {'statement': 'SYNTHETIC retained public selection'}, {'source': 'synthetic guide'}, sensitivity='public', verified=True)
        KnowledgeHub(store).configure(owner, enabled=True, consent=True)
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'knowledgeHubSources').is_enabled())
        Select(self.browser.find_element(self.By.ID, 'knowledgeHubSources')).select_by_value(source)
        with patch.object(KnowledgeHub, 'draft', side_effect=RuntimeError('synthetic unavailable')):
            self.memory_click('#knowledgeHubDraft button')
            self.wait.until(lambda _: 'selection is retained' in self.text('knowledgeHubFeedback'))
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#knowledgeHubDraft button').is_enabled())
        self.assertEqual(Select(self.browser.find_element(self.By.ID, 'knowledgeHubSources')).first_selected_option.get_attribute('value'), source)
        self.memory_click('#knowledgeHubDraft button')
        self.wait.until(lambda _: 'DRAFT' in self.text('knowledgeHubPacks'))
        self.assertEqual(self.memory_post('hub', {'action': 'checkpoint'}, csrf=False)['status'], 403)
        from apps.ml_engine.services.persistent_memory import _owner
        from apps.ml_engine.services.memory_sync import encoded
        from hashlib import sha256
        from uuid import uuid4
        hub = KnowledgeHub(store)
        with store._transaction() as db:
            record = dict(hub._records(db, _owner(owner))[0])
            record.update(id=uuid4().hex, state='promoted', origin='remote')
            record['lineage'] = record['id']
            record['digest'] = sha256(encoded({k:v for k,v in record.items() if k not in ('digest','state','origin')})).hexdigest()
            hub._write(db, _owner(owner), record, new=True)
            state, policy = hub._state(db, _owner(owner))
            policy.update(remote_consent=True, conflict=True, pending=True, head='1'*40, review_head='2'*40, review_digest='d'*64)
            store._write_sync_state(db, _owner(owner), state)
        self.memory_click('#knowledgeHubRefresh')
        self.wait.until(lambda _: 'REMOTE_REVIEW_REQUIRED' in self.text('knowledgeHubPacks'))
        self.memory_click('#knowledgeHubReconcile')
        self.wait.until(lambda _: 'Review cached remote packs' in self.text('knowledgeHubFeedback'))
        self.memory_click('#knowledgeHubReconcileReviewed'); self.memory_click('#knowledgeHubReconcile')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, 'knowledgeHubReconcile').is_displayed())
        self.assertEqual(len(store.list_memories(owner)), 1)
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('knowledgeHubPacks'), '')
        self.assertEqual(self.text('knowledgeHubSources'), '')
        self.assertFalse(self.browser.find_element(self.By.ID, 'knowledgeHubCheckpoint').is_enabled())
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: 'DRAFT' in self.text('knowledgeHubPacks'))
        self.assertTrue(self.browser.find_element(self.By.ID, 'knowledgeHubRefresh').is_enabled())

    def test_memory_search_candidate_review_and_selected_revocation(self):
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.memory_learning import MemoryLearning
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-review-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']; learning=MemoryLearning(store)
        first=store.save_verified(owner,{'statement':'synthetic mountain hiking','category':'Travel'},{'source':'synthetic checked itinerary'},verified=True)
        second=store.save_verified(owner,{'statement':'synthetic quiet evenings','category':'Preferences'},{'source':'synthetic owner'},verified=True)
        accept=learning.extract(owner,'synthetic preference to review',{'source':'synthetic hypothesis'})[0]
        reject=learning.extract(owner,'synthetic incorrect suggestion',{'source':'synthetic hypothesis'})[0]
        foreign=get_user_model().objects.create_user(username='synthetic-ui-review-other')
        learning.extract(foreign,'FOREIGN-UI-CANDIDATE',{'source':'synthetic other'})
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'mountain hiking' in self.text('memoryList') and 'NEEDS REVIEW' in self.text('memoryCandidates'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'#sidebarMenu a[href="/settings/diagnostics/"]').get_attribute('aria-current'),'page')
        self.assertNotIn('FOREIGN-UI-CANDIDATE',self.text('privateMemoryPanel'))
        Select(self.browser.find_element(self.By.ID,'memoryCategory')).select_by_value('Travel')
        self.assertIn('1 of 2',self.text('memoryCount'))
        self.assertNotIn('quiet evenings',self.text('memoryList'))
        self.memory_click(f'#memory-{first} details[data-memory-correction] summary')
        correction=self.browser.find_element(self.By.CSS_SELECTOR,f'#memory-{first} details[data-memory-correction] textarea')
        correction.clear(); correction.send_keys('synthetic unsaved correction')
        search=self.browser.find_element(self.By.ID,'memorySearch'); search.send_keys('no such fact')
        self.assertIn('0 of 2',self.text('memoryCount')); search.clear(); search.send_keys('mountain')
        self.assertEqual(correction.get_attribute('value'),'synthetic unsaved correction')
        search.clear(); Select(self.browser.find_element(self.By.ID,'memoryCategory')).select_by_value('')
        accept_row=f'#memoryCandidates [data-candidate-id="{accept}"]'
        self.memory_click(accept_row+' input[type=checkbox]'); self.memory_click(accept_row+' button[type=submit]')
        self.wait.until(lambda _: 'User-confirmed memory saved' in self.text('memoryFeedback'))
        self.assertEqual(len(store.list_memories(owner)),3)
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,f'#memory-{first} details[data-memory-correction] textarea').get_attribute('value'),'synthetic unsaved correction')
        self.memory_click(f'#memoryCandidates [data-candidate-id="{reject}"] button[type=button]')
        self.wait.until(lambda _: 'Suggestion rejected' in self.text('memoryFeedback'))
        self.assertEqual(learning.candidates(owner),[])
        self.memory_click(f'#memory-{first} input[data-memory-select]'); self.memory_click('#memorySelectedReset')
        self.wait.until(lambda driver: driver.switch_to.alert); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: '1 selected memories deleted' in self.text('memoryFeedback'))
        store.restore_owner(owner)
        self.assertNotIn(first,{r['id'] for r in store.list_memories(owner)})
        self.assertIn(second,{r['id'] for r in store.list_memories(owner)})
        self.browser.execute_script("document.getElementById('privateMemoryPanel').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('ui-b-memory-search-review-revocation')

    def test_model_readiness_registry_fallback_privacy_refresh_and_unavailable(self):
        from datetime import timedelta
        from unittest.mock import Mock
        from django.utils import timezone
        from apps.ml_engine.models import AdaptiveModelState
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-readiness-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        artifact=root/'SYNTHETIC-PRIVATE-ARTIFACT.pkl'; artifact.write_bytes(b'not a serving model')
        state=AdaptiveModelState.objects.update_or_create(model_key='expense_forecaster',defaults=dict(
            display_name='SYNTHETIC-PRIVATE-DISPLAY',status='ready',sample_count=80,quality_score=80,
            confidence_estimate=80,artifact_path=str(artifact),notes='SYNTHETIC-PRIVATE-NOTE',
            artifact_evidence=dict(role='expense_forecaster',sha256='0'*64),
            next_refresh_due_at=timezone.now()+timedelta(hours=12)))[0]
        with patch('apps.ml_engine.api.views.run_training_cycle') as train, patch('joblib.load') as load:
            self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/')
            self.memory_click('#modelReadinessPanel summary')
            self.wait.until(lambda _: 'Registry checked' in self.text('modelReadinessStatus'))
            text=self.text('modelReadinessItems')
            self.assertIn('Expense forecaster · Registry eligible',text)
            self.assertIn('Fallback:',text); self.assertIn('recent median',text)
            self.assertIn('does not prove',self.text('modelReadinessScope'))
            self.assertNotIn('SYNTHETIC-PRIVATE',text); self.assertNotIn(str(root),text)
            self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-ml-runtime-action]'),[])
            self.capture('model-readiness-desktop')
            state.next_refresh_due_at=timezone.now()-timedelta(seconds=1); state.save()
            self.memory_click('#modelReadinessRefresh')
            self.wait.until(lambda _: 'Expense forecaster · Fallback' in self.text('modelReadinessItems'))
            self.assertIn('Freshness gates block',self.text('modelReadinessItems'))
            self.browser.set_window_size(390,844)
            self.browser.execute_script("document.getElementById('modelReadinessPanel').scrollIntoView({behavior:'instant',block:'start'})")
            self.capture('model-readiness-390px')
            self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
            with patch('apps.ml_engine.api.views.serving_readiness_snapshot',side_effect=RuntimeError('SYNTHETIC-PRIVATE-DIAGNOSTIC')):
                self.memory_click('#modelReadinessRefresh')
                self.wait.until(lambda _: 'Readiness is unknown' in self.text('modelReadinessStatus'))
            self.assertEqual(self.text('modelReadinessItems'),'')
            self.assertNotIn('SYNTHETIC-PRIVATE',self.text('modelReadinessStatus'))
            train.assert_not_called(); load.assert_not_called()

    def test_assistant_action_proposal_saves_only_after_confirm(self):
        from decimal import Decimal
        from unittest.mock import Mock
        from apps.budgets.models import SavingsGoal
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-action-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = AssertionError('An action request must not reach the model')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        owner = self.scenario['user']
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus'))
        def ask(text):
            field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear(); field.send_keys(text)
            self.memory_click('#intelligenceForm button[type="submit"]')
        ask('add a savings goal <b>Synthetic</b> bike of 1.5 lakh by March 2027')
        self.wait.until(lambda _: 'Nothing is saved until you press Confirm' in self.text('intelligenceFeedback'))
        card = '#intelligenceAnswers [data-action-proposal]:last-child'
        self.assertIn('₹1,50,000.00', self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, card+' b'))
        self.assertIn('This proposal expires at', self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertIn('Checked again when you confirm: No savings goal named', self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertFalse(SavingsGoal.objects.filter(user=owner).exists())
        self.memory_click(card+' .btn-outline-secondary')
        self.wait.until(lambda _: 'Cancelled. Nothing was saved.' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertFalse(SavingsGoal.objects.filter(user=owner).exists())
        ask('add a savings goal Synthetic bike of 1.5 lakh by March 2027')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#intelligenceAnswers [data-action-proposal]')) == 2)
        self.memory_click(card+' .btn-primary')
        self.wait.until(lambda _: SavingsGoal.objects.filter(user=owner).exists() and 'Open Budgets' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        goal = SavingsGoal.objects.get(user=owner)
        self.assertEqual((goal.name, goal.target_amount, goal.target_date.isoformat()), ('Synthetic bike', Decimal('150000.00'), '2027-03-31'))
        self.browser.get(self.live_server_url+'/budgets/')
        self.wait.until(lambda _: 'Synthetic bike' in self.text('savingsGoalList'))
        self.browser.refresh()
        self.wait.until(lambda _: 'Synthetic bike' in self.text('savingsGoalList'))
        local.reason.assert_not_called()
        self.capture('assistant-action-confirmed')
        # APP2-007 at 390 px: "add 250 lunch" is a card; Edit discards it and puts the request back; only Confirm adds the spend.
        from apps.expenses.models import Expense
        before = Expense.objects.filter(user=owner).count()
        self.browser.set_window_size(390, 900)
        self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus'))
        ask('add 250 lunch')
        self.wait.until(lambda _: '₹250.00' in self.text('intelligenceAnswers'))
        self.browser.find_element(self.By.XPATH, "//*[@id='intelligenceAnswers']//button[normalize-space()='Edit']").click()
        self.wait.until(lambda _: 'Discarded. Change the request below' in self.text('intelligenceAnswers'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_attribute('value'), 'add 250 lunch')
        self.assertEqual(Expense.objects.filter(user=owner).count(), before)
        ask('add 260 lunch')
        self.wait.until(lambda _: '₹260.00' in self.text('intelligenceAnswers'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['intelligenceAnswers'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['intelligenceAnswers'])['failures'], [], theme)
            self.capture(f'app2-action-card-{theme}')
        self.memory_click(card+' .btn-primary')
        self.wait.until(lambda _: 'Open Expenses' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        spend = Expense.objects.filter(user=owner).latest('id')
        self.assertEqual((Expense.objects.filter(user=owner).count(), spend.amount, spend.description), (before + 1, Decimal('260.00'), 'lunch'))
        local.reason.assert_not_called()
        # APP2-003: a synthetic receipt photo becomes a spend card read by a stand-in local vision model; nothing saved yet.
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        from tests.test_image_questions import photo
        from tests.test_receipt_cards import READING, ReceiptOllama
        receipt = root / 'synthetic-receipt.jpg'; receipt.write_bytes(photo('JPEG'))
        self.enterContext(patch.object(OllamaEmbeddings, '_request', side_effect=ReceiptOllama(READING)))
        self.memory_click('#imageQuestion summary')
        self.browser.find_element(self.By.ID, 'imageQuestionFile').send_keys(str(receipt))
        self.memory_click('#imageReceiptCard')
        self.wait.until(lambda _: 'Synthetic Cafe' in self.text('intelligenceAnswers'))
        self.assertIn('₹1,240.50', self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertIn('Nothing is saved until you press Confirm', self.text('imageQuestionStatus'))
        self.assertEqual(Expense.objects.filter(user=owner).count(), before + 1)

    def test_assistant_action_stale_review_and_lost_response_retry_keyboard_accessibility(self):
        from decimal import Decimal
        from selenium.webdriver.common.keys import Keys
        from apps.budgets.models import SavingsGoal
        from apps.reports.models import OperationalLog
        _, local = self.private_history_fixture(authorized=False)
        local.reason.side_effect = AssertionError('Actions must not reach inference')
        owner = self.scenario['user']
        goal = SavingsGoal.objects.create(user=owner, name='Synthetic bike', target_amount='1000.00')
        def ask(text):
            field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear(); field.send_keys(text)
            self.memory_click('#intelligenceForm button[type="submit"]')
        card = '#intelligenceAnswers [data-action-proposal]:last-child'
        ask('update Synthetic bike saved to 250.10')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, card+' .btn-primary'))
        SavingsGoal.objects.filter(pk=goal.pk).update(saved_amount='600.25')
        button = self.browser.find_element(self.By.CSS_SELECTOR, card+' .btn-primary')
        self.browser.execute_script('arguments[0].scrollIntoView({block:"center"})', button)
        button.send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'The goal changed after this review' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        goal.refresh_from_db(); self.assertEqual(goal.saved_amount, Decimal('600.25'))
        self.memory_click(card+' .btn-outline-secondary')
        self.wait.until(lambda _: 'Cancelled. Nothing was saved.' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertEqual(OperationalLog.objects.get(scope='assistant_action').payload['state'], 'cancelled')
        ask('update Synthetic bike saved to 700.35')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#intelligenceAnswers [data-action-proposal]')) == 2)
        self.browser.execute_script('''const original = window.fetch.bind(window); window.__loseActionResponse = true;
            window.fetch = async (...args) => {const response = await original(...args);
                if (String(args[0]).endsWith('/api/ai/actions/confirm/') && window.__loseActionResponse) {
                    window.__loseActionResponse = false; await response.text(); throw new TypeError('Synthetic interrupted response');
                } return response;};''')
        self.memory_click(card+' .btn-primary')
        self.wait.until(lambda _: 'Retry this same card safely' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        goal.refresh_from_db(); self.assertEqual(goal.saved_amount, Decimal('700.35'))
        button = self.browser.find_element(self.By.CSS_SELECTOR, card+' .btn-primary'); button.send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Open Budgets' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.assertEqual(SavingsGoal.objects.filter(user=owner).count(), 1)
        self.assertEqual(OperationalLog.objects.filter(event_type='assistant_action_confirmed').count(), 1)
        self.assertTrue(self.browser.execute_script('return document.activeElement.getAttribute("role")==="status"'))
        # Audit the active proposal buttons as well as the completed receipt.
        ask('add a savings goal Synthetic pending of 10.25')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#intelligenceAnswers [data-action-proposal]')) == 3)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width, theme=theme, **audit))
                (self.artifacts/'assistant-actions-accessibility.json').write_text(json.dumps(findings, indent=2), encoding='utf-8')
                self.assertEqual(audit['violations'], [])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.execute_script('document.querySelector(arguments[0]).scrollIntoView({block:"start",behavior:"instant"})', card)
                self.browser.save_screenshot(str(self.artifacts/f'assistant-actions-{width}-{theme}.png'))
        local.reason.assert_not_called()

    def test_assistant_speech_fills_the_question_and_reads_replies_aloud(self):
        from unittest.mock import Mock
        from apps.ml_engine.services import speech
        from tests.test_persistent_memory import SyntheticEmbeddings
        from tests.test_speech import wav_bytes
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-speech-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = AssertionError('A spoken action request must not reach the model')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        heard = []
        def transcribe(data):
            heard.append(len(speech.read_wav(data)))
            return 'add a savings goal Synthetic trip of 50k'
        self.enterContext(patch.object(speech, 'status', return_value={'listen': True, 'speak': True}))
        self.enterContext(patch.object(speech, 'transcribe', side_effect=transcribe))
        spoken = self.enterContext(patch.object(speech, 'speak', return_value=wav_bytes(0.2)))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'intelligenceMic').is_displayed())
        self.browser.execute_script("""
            window.__played = 0; const start = AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start = function (...args) { window.__played += 1; window.__seconds = this.buffer.duration; return start.apply(this, args); };
            navigator.mediaDevices.getUserMedia = async () => {
                const context = new AudioContext(), tone = context.createOscillator(), out = context.createMediaStreamDestination();
                tone.connect(out); tone.start(); window.__track = out.stream.getAudioTracks()[0]; return out.stream;
            };""")
        self.memory_click('#intelligenceMic')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'intelligenceMic').get_attribute('aria-pressed') == 'true')
        self.wait.until(lambda _: self.browser.execute_script("return window.__track && window.__track.readyState === 'live'"))
        time.sleep(0.6)
        self.memory_click('#intelligenceMic')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'intelligenceMic').get_attribute('aria-pressed') == 'false' and not self.browser.find_element(self.By.ID, 'intelligenceMic').get_attribute('disabled'))
        self.assertIn('Nothing has been asked yet', self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_attribute('value'), 'add a savings goal Synthetic trip of 50k')
        self.assertEqual(self.browser.execute_script('return window.__track.readyState'), 'ended')
        self.assertEqual(len(heard), 1); self.assertGreater(heard[0], 0)
        self.memory_click('#intelligenceForm button[type="submit"]')
        card = '#intelligenceAnswers [data-action-proposal]:last-child'
        self.wait.until(lambda _: 'Nothing is saved until you press Confirm' in self.text('intelligenceFeedback'))
        self.memory_click(card+' [data-read-aloud]')
        self.wait.until(lambda _: self.browser.execute_script('return window.__played') == 1)
        self.assertAlmostEqual(self.browser.execute_script('return window.__seconds'), 0.2, places=2)
        self.assertIn('Synthetic trip', spoken.call_args.args[0])
        # Hands-free: a pause ends listening by itself, the question is asked, the reply is read aloud, and ALFRED listens again
        self.browser.execute_script("""
            window.__calls = 0;
            navigator.mediaDevices.getUserMedia = async () => {
                window.__calls += 1;
                const context = new AudioContext(), tone = context.createOscillator(), out = context.createMediaStreamDestination();
                tone.connect(out); tone.start(); if (window.__calls === 1) tone.stop(context.currentTime + 0.6);
                return out.stream;
            };""")
        self.memory_click('#intelligenceHandsFree')
        self.memory_click('#intelligenceMic')
        self.wait.until(lambda _: self.browser.execute_script('return window.__played') == 2)
        self.assertEqual(len(heard), 2)
        mic = lambda: self.browser.find_element(self.By.ID, 'intelligenceMic')
        self.wait.until(lambda _: self.browser.execute_script('return window.__calls') == 2 and mic().get_attribute('aria-pressed') == 'true')
        self.memory_click('#intelligenceHandsFree')  # off again: the next words wait for the owner to press Ask
        time.sleep(1)  # let the recorder capture audio first (one 4096-sample chunk is 0.26 s at 16 kHz); stopping sooner records nothing
        self.memory_click('#intelligenceMic')
        self.wait.until(lambda _: 'Nothing has been asked yet' in self.text('intelligenceFeedback') and not mic().get_attribute('disabled'))
        self.assertEqual(len(heard), 3)
        local.reason.assert_not_called()
        self.capture('assistant-speech')

    def test_investment_in_another_currency_stays_out_of_rupee_totals(self):
        from apps.investments.models import Investment
        self.login(); self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: self.text('investmentHeroValue') != 'INR 0' and self.active_requests == 0)
        rupee_total = self.text('investmentHeroValue')
        fields = dict(investmentName='Synthetic dollar ETF', investmentInvested='250', investmentCurrent='300.25')
        for element, value in fields.items():
            self.browser.find_element(self.By.ID, element).send_keys(value)
        self.browser.find_element(self.By.ID, 'investmentType').send_keys('Equity')
        self.browser.find_element(self.By.ID, 'investmentCurrency').send_keys('US dollar (USD)')
        self.memory_click('#investmentForm button[type="submit"]')
        self.wait.until(lambda _: 'Position saved' in self.text('investmentFormFeedback') and self.active_requests == 0)
        self.wait.until(lambda _: 'USD POSITIONS' in self.text('investmentSummaryCards').upper())  # titles are upper-cased by CSS
        self.assertEqual(Investment.objects.get(asset_name='Synthetic dollar ETF').currency, 'USD')
        self.assertEqual(self.text('investmentHeroValue'), rupee_total)
        self.assertIn('$300.25', self.text('investmentSummaryCards'))
        self.assertIn('not in this total', self.text('investmentHeroCopy'))
        self.wait.until(lambda _: 'Currency: USD' in self.text('investmentPositionsBody'))
        self.browser.execute_script("document.getElementById('investmentSummaryCards').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture('investment-other-currency')

    def test_display_currency_choice_shows_approximate_totals_and_keeps_records(self):
        from tests.test_exchange_rates import store_table
        from apps.investments.models import Investment
        store_table()
        before = list(Investment.objects.filter(user=self.scenario['user']).values_list('currency', 'current_value'))
        self.login(); self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: self.text('settingsProfileStatus') == 'Synced')
        self.browser.find_element(self.By.ID, 'settingsDisplayCurrency').send_keys('USD')
        self.memory_click('#accountProfileForm button[type=submit]')
        self.wait.until(lambda _: 'Profile saved' in self.text('settingsProfileFeedback'))
        self.assertIn('Now using USD (your choice).', self.text('settingsDisplayCurrencyHelp'))
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'ALL HOLDINGS IN USD' in self.text('investmentSummaryCards').upper() and self.active_requests == 0)
        cards = self.text('investmentSummaryCards')
        self.assertIn('≈ $', cards)
        self.assertIn('ECB reference rate of', cards)
        self.assertEqual(list(Investment.objects.filter(user=self.scenario['user']).values_list('currency', 'current_value')), before)
        self.browser.execute_script("document.getElementById('investmentSummaryCards').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture('display-currency-approximate')

    def test_loan_in_another_currency_stays_out_of_rupee_totals(self):
        from apps.loans.models import Loan
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: 'RECORDED LOAN BALANCE' in self.text('loanSummaryCards').upper() and self.active_requests == 0)
        rupee_cards = self.text('loanSummaryCards')
        fields = dict(manualLoanLender='Synthetic Dollar Lender', manualLoanPrincipal='500', manualLoanInterest='6',
                      manualLoanEmi='20.10', manualLoanTenure='24', manualLoanBalance='300.25')
        self.browser.find_element(self.By.ID, 'manualLoanType').send_keys('Personal')
        for element, value in fields.items():
            self.browser.find_element(self.By.ID, element).send_keys(value)
        self.browser.find_element(self.By.ID, 'manualLoanCurrency').send_keys('US dollar (USD)')
        self.memory_click('#loanForm button[type="submit"]')
        self.wait.until(lambda _: 'LOANS IN USD' in self.text('loanSummaryCards').upper() and self.active_requests == 0)
        self.assertEqual(Loan.objects.get(lender='Synthetic Dollar Lender').currency, 'USD')
        self.assertIn('$300.25', self.text('loanSummaryCards'))
        rupee_balance = lambda text: text.upper().split('RECORDED LOAN BALANCE')[1].split('\n')[1]
        self.assertEqual(rupee_balance(self.text('loanSummaryCards')), rupee_balance(rupee_cards))
        self.wait.until(lambda _: 'Recorded in USD' in self.text('loanTableBody'))
        self.assertIn('$20.10', self.text('loanTableBody'))
        self.browser.execute_script("document.getElementById('loanSummaryCards').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture('loan-other-currency')

    def test_long_pages_get_a_section_bar_and_home_links_to_the_review(self):
        self.login()
        self.wait.until(lambda _: "Review them now" in self.text("dashboardReviewNotice"))
        self.browser.find_element(self.By.LINK_TEXT, "Review them now").click()
        self.wait.until(lambda _: "/expenses/" in self.browser.current_url and self.active_requests == 0
                        and "Unidentified payment" in self.text("timelineBody"))
        self.assertEqual(self.browser.find_element(self.By.ID, "timelineClassification").get_attribute("value"), "other")
        self.assertNotIn("Groceries", self.text("timelineBody"))  # an Expense-class row is filtered out
        self.browser.get(self.live_server_url + "/recommendations/")  # a long page without tabs gets an "On this page" bar
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index-auto a") and self.active_requests == 0)
        links = [a.text for a in self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index-auto a")]
        self.assertIn("Insurance coverage", links)
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index")), 1)
        self.browser.find_element(self.By.LINK_TEXT, "Insurance coverage").click()
        self.wait.until(lambda _: self.browser.execute_script(
            "const r=document.getElementById('section-insurance-coverage').getBoundingClientRect();return r.top>=0&&r.top<innerHeight;"))
        self.browser.get(self.live_server_url + "/loans/")  # a page split into tabs (UI2-008) needs no section bar
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, ".page-tabs [role=tab]") and self.active_requests == 0)
        self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index-auto"), [])
        self.browser.find_element(self.By.ID, "page-tab-plan-and-simulate").click()
        self.wait.until(lambda _: self.browser.execute_script(
            "const r=document.getElementById('loanPrepaymentTitle').getBoundingClientRect();return r.top>=0&&r.top<innerHeight;"))
        self.browser.get(self.live_server_url + "/expenses/")  # a page with its own index keeps it and gets no second one
        self.wait.until(lambda _: self.active_requests == 0)
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index")), 1)
        self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR, "nav.page-index-auto"), [])
        self.browser.set_window_size(390, 900)
        try:
            self.browser.get(self.live_server_url + "/investments/")
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, ".page-tabs [role=tab]") and self.active_requests == 0)
            self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))
            self.assertLess(self.browser.find_element(self.By.CSS_SELECTOR, ".page-tabs").size["height"], 60)
            self.capture("section-bar-phone")
        finally:
            self.browser.set_window_size(1440, 1200)

    def test_account_balance_rolls_forward_from_the_last_statement(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from apps.expenses.models import BankAccount, Expense
        owner = self.scenario['user']; today = timezone.localdate()
        account = BankAccount.objects.create(user=owner, bank_name='Synthetic Roll Bank', account_number='SYNROLL0001', currency='INR',
                                             current_balance=Decimal('10000.00'))
        Expense.objects.create(user=owner, bank_account=account, amount=Decimal('100.00'), direction='debit', currency='INR',
                               transaction_date=today - timedelta(days=5), closing_balance=Decimal('10000.00'), source='bank_statement')
        Expense.objects.create(user=owner, bank_account=account, amount=Decimal('250.50'), direction='debit', currency='INR',
                               transaction_date=today - timedelta(days=2), merchant='Synthetic Later Shop')
        self.login(); self.browser.get(self.live_server_url + '/expenses/')
        self.wait.until(lambda _: 'Synthetic Roll Bank' in self.text('bankAccountsBody') and self.active_requests == 0)
        self.assertIn(f'about ₹9,749.50 now, from the {(today - timedelta(days=5)).isoformat()} statement plus 1 later entry '
                      '(estimate, not a bank quote)', self.text('bankAccountsBody'))
        self.capture('account-balance-roll-forward')

    def test_account_transaction_and_budget_currencies_stay_in_their_own_totals(self):
        from decimal import Decimal
        from django.utils import timezone
        from apps.budgets.models import Budget
        from apps.expenses.models import BankAccount, Expense
        owner = self.scenario['user']
        account = BankAccount.objects.create(user=owner, bank_name='Synthetic Dollar Bank', account_number='SYNUSD0001', current_balance=Decimal('5.00'))
        Expense.objects.create(user=owner, amount=Decimal('42.50'), direction='debit', category='groceries', merchant='Synthetic Dollar Shop',
                               transaction_date=timezone.localdate(), currency='USD')
        self.login(); self.browser.get(self.live_server_url + '/expenses/')
        self.wait.until(lambda _: 'Synthetic Dollar Shop' in self.text('timelineBody') and 'Synthetic Dollar Bank' in self.text('bankAccountsBody'))
        self.assertIn('Kept out of rupee totals', self.text('timelineBody'))
        self.assertIn('$42.50', self.text('timelineBody'))
        self.browser.find_element(self.By.CSS_SELECTOR, f'select[aria-label="Currency of Synthetic Dollar Bank"]').send_keys('USD')
        self.wait.until(lambda _: 'Account currency recorded.' in self.text('bankAccountsStatus') and self.active_requests == 0)
        account.refresh_from_db()
        self.assertEqual(account.currency, 'USD')
        self.wait.until(lambda _: 'kept out of rupee totals' in self.text('bankAccountsBody'))
        self.browser.get(self.live_server_url + '/budgets/')
        self.wait.until(lambda _: self.active_requests == 0 and self.text('budgetPlanValue'))
        for element, value in (('budgetBase', '300'), ('budgetInflation', '300')):
            field = self.browser.find_element(self.By.ID, element); field.clear(); field.send_keys(value)
        self.browser.find_element(self.By.ID, 'budgetCurrency').send_keys('US dollar (USD)')
        self.memory_click('#budgetPlanForm button[type="submit"]')
        self.wait.until(lambda _: '$300.00' in self.text('budgetPlanValue') and self.active_requests == 0)
        self.assertEqual(Budget.objects.filter(user=owner).order_by('-id').first().currency, 'USD')
        self.assertIn('$257.50', self.text('budgetRemainingValue'))  # only the USD transaction counts against a USD plan
        self.capture('budget-other-currency')

    def test_private_trip_video_upload_play_and_delete(self):
        from apps.mobility.models import TravelPlan, TripVideo
        # Django's test-only public media handler must not bypass ALFRED's owner gate.
        self.enterContext(patch('django.test.testcases._MediaFilesHandler._should_handle', return_value=False))
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory(prefix='alfred-browser-synthetic-video-'))))
        owner = self.scenario['user']
        plan = TravelPlan.objects.create(user=owner, title='Synthetic video ride', destination='Gokarna')
        self.login(); self.browser.get(self.live_server_url + '/mobility/')
        self.wait.until(lambda _: 'Synthetic video ride' in self.browser.find_element(self.By.ID, 'videoPlan').text)
        self.browser.find_element(self.By.ID, 'videoPlan').send_keys('Synthetic video ride')
        # Chrome records a real one-second WebM from a canvas, so playback is proven end to end.
        self.browser.execute_async_script('''
            const done = arguments[0], canvas = document.createElement('canvas'); canvas.width = 64; canvas.height = 48;
            const paint = canvas.getContext('2d'), recorder = new MediaRecorder(canvas.captureStream(10), {mimeType: 'video/webm'}), parts = [];
            const timer = setInterval(() => { paint.fillStyle = `hsl(${Date.now() % 360},70%,50%)`; paint.fillRect(0, 0, 64, 48); }, 50);
            recorder.ondataavailable = event => parts.push(event.data);
            recorder.onstop = () => { clearInterval(timer); const files = new DataTransfer();
                files.items.add(new File(parts, 'ride.webm', {type: 'video/webm'})); document.getElementById('videoFile').files = files.files; done(); };
            recorder.start(); setTimeout(() => recorder.stop(), 1000);''')
        caption = 'Synthetic <img src=x onerror=alert(1)> ride'
        self.browser.find_element(self.By.ID, 'videoCaption').send_keys(caption)
        self.memory_click('#tripVideoForm button[type="submit"]')
        self.wait.until(lambda _: 'saved privately' in self.text('tripVideoFeedback'))
        video = TripVideo.objects.get(user=owner)
        self.assertEqual((video.travel_plan_id, video.caption), (plan.pk, caption))
        self.wait.until(lambda _: self.browser.execute_script("const v = document.querySelector('#tripVideoGallery video'); return v && v.readyState >= 1 && v.videoWidth === 64;"))
        self.assertIn(caption, self.text('tripVideoGallery'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, '#tripVideoGallery [onerror]'))
        self.browser.execute_script("document.getElementById('tripVideoSection').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture('private-trip-video')
        path = Path(video.video.path)
        self.browser.execute_script('window.confirm = () => true;')
        self.memory_click('#tripVideoGallery .btn-outline-danger')
        self.wait.until(lambda _: 'No trip videos uploaded yet' in self.text('tripVideoGallery'))
        self.wait.until(lambda _: not path.exists())
        self.assertFalse(TripVideo.objects.exists())

    def test_answer_markdown_dom_safety_limits_and_plaintext_fallback(self):
        self.private_history_fixture(authorized=False)
        results = self.browser.execute_script("""
            const render=Alfred.renderAnswerMarkdown, host=document.createElement('div'); document.body.append(host);
            function inspect(text) { const node=render(text); host.append(node); return node; }
            const normal=inspect('# Title\\n\\nA **bold** and *careful* `example()`.\\n\\n- First\\n- Second\\n\\n3. Prepare\\n4. Practice\\n\\n> A quote\\n\\n~~~js\\n**literal** <script>window.mdLeak=true</script>\\n~~~');
            const table=inspect('| Option | Detail |\\n| --- | --- |\\n| **A** | Safe |');
            const malformed='| A | B |\\n| --- | --- |\\n| kept | extra | value |';
            const broken=inspect(malformed);
            const wide=inspect('| '+Array(13).fill('Header').join(' | ')+' |\\n| '+Array(13).fill('---').join(' | ')+' |');
            const tall=inspect('| A | B |\\n| --- | --- |\\n'+Array(101).fill('| kept | preserved |').join('\\n'));
            const long='# '+ 'x'.repeat(16385), fallback=inspect(long);
            const nested=inspect('- **Section 318** [law-1]\\n    *   *Old IPC section:* 415');
            const lines=Array(513).fill('unchanged').join('\\n'), many=inspect(lines);
            const attack=inspect('<img src="https://example.invalid/private" onerror="window.mdLeak=true">\\n<svg onload="window.mdLeak=true"></svg>\\n<script>window.mdLeak=true</script>\\n[Run](javascript:window.mdLeak=true) ![remote](https://example.invalid/image) <iframe srcdoc="bad"></iframe>');
            const escaped=inspect('```html\\n<img src=x onerror="window.mdLeak=true">\\n```');
            const unclosed=inspect('```python\\nprint("kept")');
            const url='See **details** at https://example.invalid/private_name_value and [a_b_c](javascript:window.mdLeak=true)';
            const literalUrl=inspect(url);
            const identifierText='user_id_name and first__last__name plus a_b@local.invalid';
            const identifiers=inspect(identifierText), underscored=inspect('__strong__ and _emphasis_');
            const result={head:normal.querySelector('h3').textContent,strong:normal.querySelector('strong').textContent,
                em:normal.querySelector('em').textContent,inline:normal.querySelector('p code').textContent,
                bullets:normal.querySelectorAll('ul li').length,ordered:normal.querySelector('ol').start,
                quote:normal.querySelector('blockquote').textContent,code:normal.querySelector('pre code').textContent,
                tableCells:table.querySelectorAll('tbody td').length,tableHeader:table.querySelector('th').scope,
                tableRegion:table.querySelector('[role=region]').tabIndex,
                brokenTable:broken.querySelectorAll('table').length,brokenText:broken.textContent,
                wideTable:wide.querySelectorAll('table').length,tallTable:tall.querySelectorAll('table').length,
                tallText:tall.textContent.includes('preserved'),longFallback:fallback.textContent===long,
                manyFallback:many.textContent===lines,dangerous:host.querySelectorAll('script,img,svg,iframe,a,form,input,style').length,
                attackText:attack.textContent.includes('javascript:'),escaped:escaped.querySelector('pre code').textContent,
                unclosed:unclosed.querySelector('pre code').textContent,
                literalUrl:literalUrl.textContent.includes('https://example.invalid/private_name_value') && literalUrl.textContent.includes('[a_b_c](javascript:window.mdLeak=true)'),
                identifiers:identifiers.textContent===identifierText && !identifiers.querySelector('em,strong'),
                underscored:underscored.querySelector('strong').textContent==='strong' && underscored.querySelector('em').textContent==='emphasis',leak:Boolean(window.mdLeak),
                nested:[nested.querySelectorAll('li').length,nested.querySelector('li em')?.textContent,nested.textContent.includes('*')]};
            host.remove();return result;
        """)
        self.assertEqual((results['head'],results['strong'],results['em'],results['inline']),('Title','bold','careful','example()'))
        self.assertEqual((results['bullets'],results['ordered'],results['quote']),(2,3,'A quote'))
        self.assertIn('**literal** <script>',results['code'])
        self.assertEqual((results['tableCells'],results['tableHeader'],results['tableRegion']),(2,'col',0))
        self.assertEqual((results['brokenTable'],results['wideTable'],results['tallTable'],results['dangerous']),(0,0,0,0))
        for key in ('tallText','longFallback','manyFallback','attackText','literalUrl','identifiers','underscored'): self.assertTrue(results[key],key)
        self.assertIn('extra | value',results['brokenText']); self.assertIn('<img',results['escaped'])
        self.assertEqual(results['unclosed'],'print("kept")'); self.assertFalse(results['leak'])
        self.assertEqual(results['nested'],[2,'Old IPC section:',False])  # live 2026-11-26: indented sub-points showed stray asterisks
        self.assertFalse(self.browser.execute_script("return performance.getEntriesByType('resource').some(r=>r.name.includes('example.invalid'))"))

    def test_answer_markdown_saved_reopen_financial_guard_keyboard_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        raw = ('# A quiet practice\n\nA **clear** explanation with *care* and `practice()`.\n\n'
            '- Observe\n- Rehearse\n\n1. Prepare\n2. Reflect\n\n> Synthetic quote\n\n'
            '| Approach | Rhythm | Practice | Feedback |\n| --- | --- | --- | --- |\n'
            '| Sketch | Slow | Repeat gently | Reflect quietly |\n| Rehearse | Steady | Rest often | Share notes |\n\n'
            '```python\nprint("A calm practice session")\n```\n\n'
            '[Unverified link](https://example.invalid/private) ![Image](https://example.invalid/image)\n'
            '<img src=x onerror="window.mdLeak=true">')
        local.reason.return_value = raw
        self.enable_private_history_ui()
        self.ask_history_question('Compare practice approaches **without styling my question**')
        self.wait.until(lambda _: bool(self.browser.find_elements(self.By.CSS_SELECTOR,'.assistant-answer table')))
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'.assistant-answer strong').text,'clear')
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'.assistant-answer tbody tr')),2)
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'.assistant-answer pre code').text,'print("A calm practice session")')
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'.assistant-answer a,.assistant-answer img,.assistant-answer script'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'.conversation-message--user strong'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.mdLeak)'))
        identity = history.list(owner)[0]['id']
        self.assertEqual(history.get(owner,identity)['turns'][0]['answer'],raw)
        self.assertEqual(history.store.list_memories(owner),[])
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On \u00b7 local only')
        self.memory_click('#conversationHistoryPanel > summary'); self.memory_click('#conversationHistoryList li button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'.assistant-answer table')),1)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                table = self.browser.find_element(self.By.CSS_SELECTOR,'.assistant-table')
                if width == 390: self.assertGreater(table.get_property('scrollWidth'),table.get_property('clientWidth'))
                table.send_keys(Keys.ARROW_RIGHT)
                self.assertEqual(self.browser.switch_to.active_element,table)
                if width == 390: self.wait.until(lambda _: table.get_property('scrollLeft') > 0)
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'answer-format-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'answer-format-{width}-{theme}.png'))
        self.browser.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride',{})
        self.memory_click('#intelligenceNew'); local.reason.return_value = '# Summary\n\n| Savings | Value |\n| --- | --- |\n| Goal | 99999 |'
        self.ask_history_question('Explain my savings')
        self.wait.until(lambda _: 'withheld' in self.text('intelligenceAnswers'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'.assistant-answer table'))
        self.assertNotIn('99999',self.text('intelligenceAnswers'))
        self.assertFalse(self.browser.execute_script("return performance.getEntriesByType('resource').some(r=>r.name.includes('example.invalid'))"))

    def test_saved_stream_progress_stop_retry_context_reopen_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        from apps.ml_engine.services.local_chat_stream import GenerationCancelled
        history, _ = self.private_history_fixture(); owner = self.scenario['user']
        self.enable_private_history_ui()
        mode = {'wait':True}; streams = []; seen = []; stopped = threading.Event()
        def factory(*, stream):
            from unittest.mock import Mock
            streams.append(stream); model = Mock()
            def reason(payload, **kwargs):
                seen.append(payload)
                stream.offer(dict(type='delta',text='Synthetic saved preview <img src=x onerror="window.savedStreamLeak=true">'))
                if mode['wait']:
                    try:
                        while True: stream.check(); time.sleep(.02)
                    except GenerationCancelled: stopped.set(); raise
                return 'Synthetic complete saved hypothesis.'
            model.reason.side_effect = reason
            return model
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',side_effect=factory))
        def cleanup():
            for stream in streams: stream.close(); stream.worker.join(timeout=3)
        self.addCleanup(cleanup)
        draft = self.browser.find_element(self.By.ID,'intelligenceQuery')
        draft.send_keys('Tell a synthetic fictional story',Keys.CONTROL,Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic saved preview' in self.text('intelligenceAnswers'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.savedStreamLeak)'))
        self.assertNotIn('AI hypothesis',self.text('intelligenceAnswers'))
        self.capture('saved-general-stream')
        self.browser.find_element(self.By.ID,'intelligenceStop').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Local generation stopped' in self.text('intelligenceFeedback'))
        self.wait.until(lambda _: stopped.is_set())
        self.assertEqual(draft.get_property('value'),'Tell a synthetic fictional story')
        self.assertEqual(self.browser.execute_script('return document.activeElement.id'),'intelligenceQuery')
        self.assertIn('may already be saved',self.text('intelligenceAnswers'))
        saved = history.list(owner)[0]
        self.assertEqual(history.get(owner,saved['id'])['turns'],[])
        mode['wait'] = False; self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: draft.get_property('value') == '')
        self.assertEqual(len(history.get(owner,saved['id'])['turns']),1)
        self.ask_history_question('Continue that fictional story')
        self.wait.until(lambda _: draft.get_property('value') == '')
        self.assertEqual(len(seen[-1]['history']),2)
        self.assertEqual(len(history.get(owner,saved['id'])['turns']),2)
        self.assertEqual(history.store.list_memories(owner),[])
        count = len(seen)
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On \u00b7 local only')
        self.memory_click('#conversationHistoryPanel > summary')
        self.memory_click('#conversationHistoryList li:first-child button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertEqual(len(seen),count)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[]; self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'saved-stream-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))

    def test_saved_stream_lost_final_response_retries_without_duplicate_turn(self):
        from apps.ml_engine.services.local_chat_stream import LocalChatStream, GenerationIncomplete
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        self.enable_private_history_ui()
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        local.reason.side_effect = EmbeddingUnavailable('SYNTHETIC engine down')  # the model never runs: nothing can be saved
        self.ask_history_question('Describe a synthetic fictional hobby')
        self.wait.until(lambda _: 'Local model is unavailable' in self.text('intelligenceFeedback'))
        self.assertNotIn('may already be saved', self.text('intelligenceAnswers'))
        self.wait.until(lambda _: history.list(owner) == [])  # in-app check 2026-12-13: the failed first question left an empty chat
        local.reason.side_effect = None
        original = LocalChatStream.offer; lose = {'once':True}
        def lose_final(stream, event):
            if event['type'] == 'final' and lose['once']:
                lose['once'] = False
                raise GenerationIncomplete('SYNTHETIC-LOST-FINAL-ACK')
            return original(stream, event)
        with patch.object(LocalChatStream,'offer',lose_final):
            self.ask_history_question('Describe a synthetic fictional hobby')
            self.wait.until(lambda _: 'Local output is incomplete' in self.text('intelligenceFeedback'))
        saved = history.list(owner)[0]
        self.assertEqual(len(history.get(owner,saved['id'])['turns']),1)
        draft = self.browser.find_element(self.By.ID,'intelligenceQuery')
        self.assertEqual(draft.get_property('value'),'Describe a synthetic fictional hobby')
        self.assertIn('may already be saved',self.text('intelligenceAnswers'))
        self.assertNotIn('SYNTHETIC-LOST-FINAL-ACK',self.text('intelligenceFeedback'))
        calls = local.reason.call_count
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: draft.get_property('value') == '')
        self.assertEqual(local.reason.call_count,calls)
        self.assertEqual(len(history.get(owner,saved['id'])['turns']),1)
        self.assertIn('Historical AI hypothesis',self.text('intelligenceAnswers'))

    def test_local_stream_progress_keyboard_stop_partial_retry_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        from apps.ml_engine.services.local_chat_stream import GenerationCancelled, GenerationIncomplete
        history, _ = self.private_history_fixture(authorized=False); owner = self.scenario['user']
        mode = {'value':'wait'}; stopped = threading.Event(); streams = []; seen = []
        def factory(*,stream):
            streams.append(stream)
            from unittest.mock import Mock
            model = Mock()
            def reason(*args,**kwargs):
                seen.append(args[0])
                stream.offer(dict(type='delta',text='Synthetic local preview <img src=x onerror="window.streamLeak=true">'
                    if mode['value']=='wait' else 'Synthetic local preview: the fictional robot enjoys dancing in rain.'))
                if mode['value'] in ('wait','guide'):
                    try:
                        while True:
                            stream.check(); time.sleep(.02)
                    except GenerationCancelled:
                        stopped.set(); raise
                if mode['value']=='broken': raise GenerationIncomplete('SYNTHETIC-PRIVATE provider path')
                return 'Synthetic complete local hypothesis.'
            model.reason.side_effect = reason
            return model
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',side_effect=factory))
        def cleanup():
            for stream in streams:
                stream.close(); stream.worker.join(timeout=3)
        self.addCleanup(cleanup)
        draft = 'Tell a synthetic fictional story'
        query = self.browser.find_element(self.By.ID,'intelligenceQuery')
        query.send_keys(draft,Keys.CONTROL,Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic local preview' in self.text('intelligenceAnswers'))
        self.assertNotIn('AI hypothesis',self.text('intelligenceAnswers'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.streamLeak)'))
        self.browser.find_element(self.By.ID,'intelligenceStop').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Local generation stopped' in self.text('intelligenceFeedback'))
        self.wait.until(lambda _: stopped.is_set())
        self.assertEqual(query.get_property('value'),draft)
        self.assertEqual(self.browser.switch_to.active_element.get_attribute('id'),'intelligenceQuery')
        self.assertIn('Partial, unverified',self.text('intelligenceAnswers'))
        self.assert_hidden(self.By.ID, 'intelligenceStop')
        self.assertFalse(history.policy(owner)['enabled'])
        self.capture('local-stream-stopped')
        mode['value'] = 'broken'; self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Local output is incomplete' in self.text('intelligenceFeedback'))
        self.assertEqual(query.get_property('value'),draft)
        self.assertNotIn('SYNTHETIC-PRIVATE',self.text('intelligenceFeedback'))
        mode['value'] = 'complete'; self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Synthetic complete local hypothesis.' in self.text('intelligenceAnswers'))
        self.wait.until(lambda _: query.get_property('value') == '')
        self.assertIn('AI hypothesis',self.text('intelligenceAnswers'))
        self.assertTrue(all('history' not in item for item in seen))
        self.ask_history_question('Continue the complete synthetic story')
        self.wait.until(lambda _: query.get_property('value') == '')
        self.assertEqual(seen[-1]['history'][-1]['content'],'Synthetic complete local hypothesis.')
        self.assertEqual(len(seen[-1]['history']),2)
        with history.store._transaction() as db:
            for table in ('conversations','conversation_policies','memories','events'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
        self.memory_click('#intelligenceNew')
        self.assertEqual(self.text('intelligenceAnswers'),'')
        mode['value'] = 'guide'
        query.send_keys('Continue the fictional robot story',Keys.CONTROL,Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic local preview:' in self.text('intelligenceAnswers'))
        self.assertNotIn('history',seen[-1])
        self.capture('local-stream-guide')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'local-stream-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'local-stream-{width}-{theme}.png'))
        stopped.clear()
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.wait.until(lambda _: stopped.is_set())
        self.assertEqual(query.get_property('value'),'')
        self.assertEqual(self.text('intelligenceAnswers'),'')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.text('conversationHistoryStatus').startswith(HISTORY_OFF_OR_UNAVAILABLE))
        self.assert_hidden(self.By.ID, 'intelligenceStop')

    def test_assistant_responsive_keyboard_retry_and_new_conversation(self):
        from unittest.mock import Mock
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = EmbeddingUnavailable('private-file-secret')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.browser.set_window_size(1440,1200)
        self.addCleanup(self.browser.set_window_size,1440,1200)
        self.login()
        self.browser.execute_script("localStorage.setItem('alfred.appearance','light')")
        self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus'))
        self.assertEqual(self.text('intelligenceCloudStatus'), 'Gemini disabled')
        self.open_answer_options()
        style = self.browser.find_element(self.By.ID, 'intelligenceAnswerStyle')
        self.assertEqual(Select(style).first_selected_option.get_attribute('value'), 'auto')
        style.send_keys(Keys.HOME, Keys.ARROW_DOWN, Keys.ARROW_DOWN, Keys.ENTER)
        self.assertEqual(Select(style).first_selected_option.get_attribute('value'), 'detailed')
        question = self.browser.find_element(self.By.ID, 'intelligenceQuery')
        question.send_keys('Synthetic outage draft', Keys.CONTROL, Keys.ENTER)
        self.wait.until(lambda _: 'Ollama unavailable' in self.text('intelligenceLocalStatus'))
        self.assertEqual(question.get_attribute('value'), 'Synthetic outage draft')
        self.assertNotIn('private-file-secret', self.text('intelligenceFeedback'))
        self.capture('ui-a-outage-draft-preserved')
        local.reason.side_effect = None; local.reason.return_value = 'Synthetic hypothesis <img src=x onerror="window.uiLeak=true">'
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        from apps.ml_engine.services.hybrid_intelligence import ANSWER_STYLES
        self.assertEqual(local.reason.call_args.kwargs['max_output_tokens'], ANSWER_STYLES['detailed'][0])
        self.assertEqual(local.reason.call_args.args[0]['response_style'], 'detailed')
        self.assertFalse(self.browser.execute_script('return Boolean(window.uiLeak)'))
        self.assertIn('Insufficient evidence', self.text('intelligenceAnswers'))
        self.browser.execute_script("document.getElementById('alfredMainScroll').scrollTo({top:0,behavior:'instant'}); window.scrollTo({top:0,behavior:'instant'})")
        self.capture('ui-a-conversation-desktop')
        self.memory_click('#workspaceTheme')
        self.assertEqual(self.browser.execute_script('return document.documentElement.dataset.theme'), 'dark')
        contrast = """function light(rgb) { const v=rgb.match(/\\d+/g).slice(0,3).map(n=>{n=Number(n)/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2] }
            const a=light(getComputedStyle(document.querySelector('#sidebarMenu .nav-link')).color), b=light(getComputedStyle(document.getElementById('sidebarMenu')).backgroundColor);
            return (Math.max(a,b)+.05)/(Math.min(a,b)+.05)"""
        self.wait.until(lambda _: self.browser.execute_script(contrast)>4.5)
        self.capture('ui-a-conversation-dark')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'answer-style-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'answer-style-{width}-{theme}.png'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.memory_click('#intelligenceNew')
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.assertTrue(self.browser.find_element(self.By.ID,'intelligenceEmpty').is_displayed())
        self.assertEqual(self.browser.switch_to.active_element.get_attribute('id'), 'intelligenceQuery')
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.assertEqual(self.browser.execute_script('return innerWidth'), 390)
        self.memory_click('[aria-controls="sidebarMenu"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'sidebarMenu').is_displayed())
        self.assertIn('Settings', self.text('sidebarMenu'))
        self.browser.switch_to.active_element.send_keys(Keys.ESCAPE)
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'sidebarMenu').is_displayed())
        self.browser.execute_script("document.getElementById('alfredMainScroll').scrollTo({top:0,behavior:'instant'}); window.scrollTo({top:0,behavior:'instant'})")
        self.capture('ui-a-conversation-mobile')
        self.memory_click('#workspaceTheme'); self.browser.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride', {})

    def test_hybrid_insights_local_sources_verified_save_and_fresh_settings(self):
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-hybrid-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.return_value='Synthetic hypothesis <img src=x onerror="window.memoryLeak=true">'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        identity=store.save_verified(owner,{'statement':'synthetic mountain preference'},{'source':'synthetic owner review'},verified=True)
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in (
            'Off', 'On · local only', 'Switched off on this PC'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        self.ask_history_question('synthetic mountain question')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertIn(identity,self.text('intelligenceAnswers')); self.assertFalse(self.browser.execute_script('return Boolean(window.memoryLeak)'))
        self.assertEqual(len(store.list_memories(owner)),1)
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('finance')
        self.ask_history_question('show my financial snapshot')
        self.wait.until(lambda _: 'canonical-finance' in self.text('intelligenceAnswers'))
        self.assertIn('canonical_financial_baseline',self.text('intelligenceAnswers'))
        from apps.mobility.models import TravelPreferenceProfile
        TravelPreferenceProfile.objects.update_or_create(user=owner,defaults={'novelty':0.4,'preferences':{'pace':'quiet'}})
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('travel')
        self.ask_history_question('show my Travel preferences')
        self.wait.until(lambda _: 'travel-preferences' in self.text('intelligenceAnswers'))
        self.assertIn('novelty: 0.4',self.text('intelligenceAnswers'))
        self.memory_click('#intelligenceMemorySave summary')
        self.browser.find_element(self.By.ID,'intelligenceMemoryText').send_keys('synthetic owner checked hiking fact')
        self.memory_click('#intelligenceMemoryForm button')
        self.assertEqual(len(store.list_memories(owner)),1)
        self.memory_click('#intelligenceMemoryVerified'); self.memory_click('#intelligenceMemoryForm button')
        self.wait.until(lambda _: 'Verified memory saved locally.' in self.text('intelligenceFeedback'))
        self.assertEqual(len(store.list_memories(owner)),2)
        self.capture('hybrid-insights-local-grounding-verified-memory')
        self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'synthetic owner checked hiking fact' in self.text('memoryList'))
        self.assertEqual(MemoryStore(root/'vault').restore_owner(owner),2)

    def test_settings_sync_consent_budgets_and_explicit_public_mock_fallback(self):
        from unittest.mock import Mock
        from apps.ml_engine.services.persistent_memory import MemoryStore, _owner
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-policy-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_MEMORY_SYNC_MOCK_DIR=str(root/'mock'),
            ALFRED_MEMORY_SYNC_PROVIDER='',ALFRED_MEMORY_MOCK_REASONING=True))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=EmbeddingUnavailable('synthetic local failure')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        store=MemoryStore(root/'vault'); owner=self.scenario['user']
        store.save_verified(owner,{'statement':'synthetic public mountain preference'},{'source':'synthetic review'},verified=True,sensitivity='public')
        from apps.ml_engine.services.conversation_history import ConversationHistory
        ConversationHistory(store).configure(owner, enabled=False)  # history is on by default; cloud answers need it off
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'Provider: mock.' in self.text('memorySyncStatus'))
        self.memory_click('#memorySyncEnabled'); self.memory_click('#memorySyncForm button[type=submit]')
        self.wait.until(lambda _: 'Synchronization consent saved.' in self.text('memoryCloudFeedback'))
        self.browser.get(self.live_server_url+'/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'memorySyncNow').is_enabled())
        self.memory_click('#memorySyncNow')
        self.wait.until(lambda _: 'Revision 1;' in self.text('memorySyncStatus'))
        self.browser.get(self.live_server_url+'/settings/#settingsGemini')
        self.wait.until(lambda _: 'tokens used' in self.text('memoryReasoningUsage'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'memoryReasoningTokens'))  # ALFRED sets the limits (owner 2026-11-25)
        self.memory_click('#memoryReasoningEnabled')
        self.memory_click('#memoryReasoningForm button')
        self.wait.until(lambda _: 'Gemini settings saved.' in self.text('geminiFeedback'))
        with store._transaction() as db:
            self.assertEqual(store._sync_state(db,_owner(owner))['reasoning_policy'],{'enabled':True,'public_only':True})
        self.assertIn('Public questions go to Gemini',self.text('geminiFeedback'))
        self.memory_click('#memoryReasoningEnabled'); self.memory_click('#memoryReasoningForm button')  # switching off says off (owner's app, 2026-11-26)
        self.wait.until(lambda _: 'Gemini is off' in self.text('geminiFeedback'))
        self.memory_click('#memoryReasoningEnabled'); self.memory_click('#memoryReasoningForm button')
        self.wait.until(lambda _: 'Public questions go to Gemini' in self.text('geminiFeedback'))
        self.capture('memory-sync-reasoning-owner-policy')
        self.enterContext(patch('apps.ml_engine.services.memory_reasoning.answers_by_itself',return_value=True))  # stands in for a saved key
        self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Synthetic cloud testing' in self.text('intelligenceCloudStatus'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))  # ALFRED decides public or private (owner 2026-11-25)
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('What is the synthetic public mountain question?')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertIn('Mock (synthetic)',self.text('intelligenceAnswers'))
        local.reason.assert_not_called()
        self.capture('hybrid-public-consent-sync-policy')
        gemini={'answer':'Synthetic Gemini answer.','provider':'gemini','classification':'ai_generated_hypothesis','financial_authority':False,
            'narrative_withheld':False,'sources':[]}
        with patch('apps.ml_engine.api.views.hybrid_answer',return_value=gemini):  # how a real Gemini answer is shown
            self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('What is the synthetic public river question?')
            self.memory_click('#intelligenceForm button')
            self.wait.until(lambda _: 'Synthetic Gemini answer.' in self.text('intelligenceAnswers'))
        self.assertIn('Gemini (your key)',self.text('intelligenceAnswers'))
        self.assertEqual(self.text('intelligenceLocalStatus'),'Answered by Gemini · local model not used')  # not stuck on "processing"
        failed=Mock(); failed.embed.side_effect=EmbeddingUnavailable('synthetic local server offline')
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=failed))
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('synthetic note about my mountain plans')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'unavailable' in self.text('intelligenceFeedback').lower())  # personal: local only, and local is down
        self.browser.find_element(self.By.ID,'intelligenceQuery').clear()
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('What is a synthetic public question while offline?')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'no saved-memory grounding' in self.text('intelligenceFeedback'))
        self.capture('hybrid-local-outage-public-query-only')

    def test_private_memory_delete_retention_reset_keep_family_isolated(self):
        from datetime import datetime, timezone, timedelta
        from selenium.webdriver.support import expected_conditions as EC
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = self.enterContext(TemporaryDirectory(prefix='alfred-memory-browser-synthetic-'))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=root))
        store = MemoryStore(root, embedder=SyntheticEmbeddings())
        owner = self.scenario['user']
        other = get_user_model().objects.create_user(username='synthetic-memory-browser-family')
        removed = store.save_verified(owner, {'note': 'synthetic-delete <img src=x onerror="window.memoryLeak=true">'}, {'source': 'synthetic'}, verified=True)
        other_id = store.save_verified(other, {'note': 'synthetic-other-owner-private'}, {'source': 'synthetic'}, verified=True)
        store.save_verified(owner, {'note': 'synthetic-current-memory'}, {'source': 'synthetic'}, verified=True)
        with patch('apps.ml_engine.services.persistent_memory.datetime') as clock:
            clock.now.return_value = datetime.now(timezone.utc) - timedelta(days=10)
            clock.fromisoformat = datetime.fromisoformat
            store.save_verified(owner, {'note': 'synthetic-expiring-memory'}, {'source': 'synthetic'}, verified=True)
        self.login()
        self.browser.get(self.live_server_url + '/settings/diagnostics/#memoryHealth')
        self.wait.until(lambda _: 'synthetic-delete' in self.text('memoryList'))
        self.assertNotIn('synthetic-other-owner-private', self.text('memoryList'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.memoryLeak)'))
        remove=self.browser.find_element(self.By.XPATH, "//div[@id='memoryList']/div[p[contains(.,'synthetic-delete')]]/button")
        self.browser.execute_script("arguments[0].scrollIntoView({behavior:'instant',block:'center'});",remove)
        remove.click()
        self.wait.until(EC.alert_is_present()).accept()
        self.wait.until(lambda _: self.text('memoryFeedback') == 'Memory deleted.')
        self.assertNotIn('synthetic-delete', self.text('memoryList'))
        self.assertNotIn(removed, [r['id'] for r in store.list_memories(owner)])
        self.assertEqual(store.restore_owner(owner), 2)
        days = self.browser.find_element(self.By.ID, 'memoryRetentionDays')
        days.clear()
        days.send_keys('1')
        self.memory_click('#memoryRetentionForm button')
        self.wait.until(lambda _: self.text('memoryFeedback') == 'Memory retention saved.')
        self.assertNotIn('synthetic-expiring-memory', self.text('memoryList'))
        self.assertIn('synthetic-current-memory', self.text('memoryList'))
        self.memory_click('#memoryResetButton')
        self.wait.until(EC.alert_is_present()).accept()
        self.wait.until(lambda _: self.text('memoryFeedback') == 'Your memories were reset.')
        self.assertIn('No verified memories saved.', self.text('memoryList'))
        self.assertEqual(store.restore_owner(owner), 0)
        self.assertEqual(store.list_memories(other)[0]['id'], other_id)

    def test_login_limit_shows_feedback_then_recovers_after_window(self):
        from datetime import timedelta
        from django.utils import timezone
        now = timezone.now()
        with override_settings(ALFRED_LOGIN_ACCOUNT_LIMIT=1), patch('django.utils.timezone.now', return_value=now):
            self.browser.get(self.live_server_url + '/login/')
            self.browser.find_element(self.By.NAME, 'username').send_keys('acceptance_demo')
            self.browser.find_element(self.By.NAME, 'password').send_keys('synthetic-wrong-password')
            self.browser.find_element(self.By.CSS_SELECTOR, 'button[type="submit"]').click()
            self.wait.until(lambda _: self.browser.execute_script(
                'return document.body && document.body.innerText.includes(arguments[0])', 'Invalid username or password'))
            self.browser.get(self.live_server_url + '/login/')
            self.browser.find_element(self.By.NAME, 'username').send_keys('acceptance_demo')
            self.browser.find_element(self.By.NAME, 'password').send_keys(PASSWORD)
            self.browser.find_element(self.By.CSS_SELECTOR, 'button[type="submit"]').click()
            self.wait.until(lambda _: self.browser.execute_script(
                'return document.body && document.body.innerText.includes(arguments[0])', 'Too many requests'))
            self.capture('m14-login-limit-feedback')
        with patch('django.utils.timezone.now', return_value=now + timedelta(seconds=601)):
            self.login()
            self.capture('m14-login-limit-recovered')

    def private_history_fixture(self, authorized=True):
        from unittest.mock import Mock
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.conversation_history import ConversationHistory
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-history-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),
            ALFRED_CONVERSATION_HISTORY_AUTHORIZED=authorized,
            ALFRED_MEMORY_MOCK_REASONING=False, ALFRED_MEMORY_SYNC_PROVIDER=''))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.return_value = 'Synthetic historical hypothesis <img src=x onerror="window.historyLeak=true">'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        history = ConversationHistory(MemoryStore(root/'vault'))
        if authorized:  # history is on by default since 2026-11-14; these tests start from a person who switched it off
            history.configure(self.scenario['user'], enabled=False)
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        expected_policy = 'Off' if authorized else 'Switched off on this PC'
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == expected_policy)
        self.memory_click('#conversationHistoryPanel > summary')
        return history, local

    def enable_private_history_ui(self):
        self.memory_click('#conversationHistoryConsent')
        self.memory_click('#conversationHistoryForm button')
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On · local only')

    def ask_history_question(self, text):
        from selenium.webdriver.common.keys import Keys
        question = self.browser.find_element(self.By.ID, 'intelligenceQuery')
        self.wait.until(lambda _: not question.get_property('readOnly') and
            self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceForm button[type=submit]').is_enabled())
        question.clear(); question.send_keys(text, Keys.CONTROL, Keys.ENTER)
        self.wait.until(lambda _: not question.get_property('readOnly'))

    def test_an_answer_from_the_records_is_not_labelled_insufficient_evidence(self):
        # Audit V7 (2026-12-09): a correct record answer showed "Insufficient evidence" under it.
        from unittest.mock import Mock
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-calendar-answer-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = AssertionError('A calendar answer must not reach the model')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.login(); self.browser.get(self.live_server_url + '/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus'))
        field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear(); field.send_keys("What is today's date?")
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Answered from the calendar' in self.text('intelligenceFeedback'))
        self.assertNotIn('Insufficient evidence', self.text('intelligenceFeedback'))
        self.assertNotIn('Insufficient evidence', self.text('intelligenceAnswers'))

    def test_private_history_consent_reload_delete_clear_disable_and_mobile(self):
        from selenium.webdriver.support.ui import Select
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        self.assertFalse(history.policy(owner)['enabled'])
        self.ask_history_question('Synthetic unsaved question')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertEqual(history.policy(owner)['conversations'], 0)
        self.enable_private_history_ui()
        self.assertEqual(self.text('intelligenceAnswers'), '')
        title = 'Synthetic <img src=x onerror="window.historyLeak=true">'
        self.browser.find_element(self.By.ID, 'conversationHistoryTitle').send_keys(title)
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID, 'intelligenceAnswerStyle')).select_by_value('steps')
        self.ask_history_question('Synthetic private saved question')
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        self.wait.until(lambda _: bool(self.browser.find_elements(self.By.CSS_SELECTOR, '#conversationHistoryList button')))
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        self.assertEqual(len(history.list(owner)), 1)
        self.assertEqual(len(history.get(owner, history.list(owner)[0]['id'])['turns']), 1)
        self.assertEqual(history.get(owner, history.list(owner)[0]['id'])['turns'][0]['answer_style'], 'steps')
        self.assertEqual(local.reason.call_args.kwargs['max_output_tokens'], 768)
        self.assertEqual(history.store.list_memories(owner), [])
        calls = local.reason.call_count
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On · local only')
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.memory_click('#conversationHistoryPanel > summary')
        self.memory_click('#conversationHistoryList li button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertEqual(local.reason.call_count, calls)
        self.assertFalse(self.browser.execute_script('return Boolean(window.historyLeak)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, '#intelligenceAnswers .recorded-amount'))
        self.ask_history_question('Explain the earlier suggestion further')
        self.wait.until(lambda _: local.reason.call_count > calls)
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        self.assertEqual(local.reason.call_args.args[0]['history'][0]['content'], 'Synthetic private saved question')
        self.assert_hidden(self.By.CSS_SELECTOR, '#intelligenceAnswers button')
        stored = self.browser.execute_script('return JSON.stringify(localStorage)+JSON.stringify(sessionStorage)')
        self.assertNotIn(title, stored); self.assertNotIn('Synthetic private saved question', stored)
        self.capture('history-reopened-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('history-reopened-mobile')
        other = get_user_model().objects.create_user(username='history-browser-other')
        history.configure(other, enabled=True, consent=True, days=1); history.create(other, 'Other owner')
        self.memory_click('#conversationHistoryList li button:nth-child(2)'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: history.policy(owner)['conversations'] == 0)
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, '#conversationHistoryList button'))
        self.ask_history_question('Synthetic second saved question')
        self.wait.until(lambda _: history.policy(owner)['conversations'] == 1)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'conversationHistoryClear').is_enabled())
        self.memory_click('#conversationHistoryClear'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: history.policy(owner)['conversations'] == 0)
        self.wait.until(lambda _: 'cleared' in self.text('conversationHistoryFeedback'))
        self.assertTrue(history.policy(owner)['enabled'])
        self.ask_history_question('Synthetic third saved question')
        self.wait.until(lambda _: history.policy(owner)['conversations'] == 1)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'conversationHistoryDisable').is_enabled())
        self.memory_click('#conversationHistoryDisable'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'Off')
        self.assertEqual(history.policy(owner)['conversations'], 0)
        self.assertEqual(len(history.list(other)), 1)

    def test_private_message_search_keyboard_reopen_privacy_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        local.reason.return_value = 'Synthetic hypothesis: fictional velvet otters enjoy dancing.'
        self.enable_private_history_ui()
        title = self.browser.find_element(self.By.ID, 'conversationHistoryTitle')
        title.send_keys('Synthetic ordinary label')
        self.ask_history_question('Describe a fictional animal hobby')
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        saved = history.list(owner)[0]
        history.create(owner, 'Synthetic other label')
        self.memory_click('#conversationHistoryRefresh')
        self.wait.until(lambda _: 'Showing 2 of 2' in self.text('conversationHistoryMatches'))
        draft = self.browser.find_element(self.By.ID, 'intelligenceQuery'); draft.send_keys('Synthetic unsent draft')
        search = self.browser.find_element(self.By.ID, 'conversationHistorySearch')
        search.send_keys('VELVET')
        self.wait.until(lambda _: 'Showing 0 of 2' in self.text('conversationHistoryMatches'))
        calls = local.reason.call_count
        self.browser.find_element(self.By.ID, 'conversationHistorySearchMessages').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Showing 1 of 2 saved conversations' in self.text('conversationHistoryMatches'))
        self.wait.until(lambda _: not draft.get_property('readOnly'))
        self.assertEqual(self.browser.execute_script('return document.activeElement.id'), 'conversationHistorySearchMessages')
        self.assertEqual(draft.get_property('value'), 'Synthetic unsent draft')
        self.assertIn('Synthetic ordinary label', self.text('conversationHistoryCurrent'))
        self.assertEqual(local.reason.call_count, calls)
        self.assertNotIn('VELVET', self.browser.current_url)
        self.assertNotIn('VELVET', self.browser.execute_script("return JSON.stringify(localStorage)+JSON.stringify(sessionStorage)+JSON.stringify(performance.getEntriesByType('resource').map(e=>e.name))"))
        self.assertEqual(history.get(owner, saved['id'])['revision'], 1)
        self.capture('private-message-search')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'message-search-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On \u00b7 local only')
        self.memory_click('#conversationHistoryPanel > summary')
        self.assertEqual(self.browser.find_element(self.By.ID,'conversationHistorySearch').get_property('value'), '')
        self.browser.find_element(self.By.ID,'conversationHistorySearch').send_keys('velvet')
        self.memory_click('#conversationHistorySearchMessages')
        self.wait.until(lambda _: 'Showing 1 of 2 saved conversations' in self.text('conversationHistoryMatches'))
        self.memory_click('#conversationHistoryList li:not(.d-none) button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertIn('velvet otters', self.text('intelligenceAnswers'))
        self.assertEqual(local.reason.call_count, calls)
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.assertEqual(self.browser.find_element(self.By.ID,'conversationHistorySearch').get_property('value'), '')
        self.assertEqual(self.text('conversationHistoryMatches'), '')
        self.assertTrue(self.browser.find_element(self.By.ID,'conversationHistorySearchMessages').get_property('disabled'))

    def test_a_rate_limited_follow_up_leaves_no_partial_card(self):
        # In-app 2026-12-16: the request limiter's 429 left an empty 'Partial, unverified preview' card, though the model never ran.
        from django.http import JsonResponse
        from apps.ml_engine.api.chat_stream import LocalChatStreamAPI
        history, local = self.private_history_fixture()
        local.reason.return_value = 'Synthetic hypothesis about fictional glass foxes.'
        self.enable_private_history_ui()
        self.ask_history_question('Suggest a fictional hobby')
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        with patch.object(LocalChatStreamAPI, 'post', side_effect=lambda *a, **k: JsonResponse({'detail': 'Too many requests. Please wait and try again.'}, status=429)):
            self.ask_history_question('And another one?')
            self.wait.until(lambda _: 'Too many requests' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR, '#intelligenceAnswers [data-status="partial"]'), [])

    def test_private_message_search_outage_retry_stale_conflict_and_permission_loss(self):
        from django.db import OperationalError
        from django.core.exceptions import PermissionDenied
        from apps.ml_engine.api.conversations import ConversationSearchAPI
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        local.reason.return_value = 'Synthetic hypothesis about fictional glass foxes.'
        self.enable_private_history_ui()
        # An answer from the records is never saved as a turn, so it leaves no empty conversation behind (in-app check 2026-12-12).
        self.ask_history_question("What's my bank balance?")
        self.wait.until(lambda _: 'not added to the conversation' in self.text('intelligenceFeedback'))
        self.wait.until(lambda _: history.list(owner) == [])
        self.ask_history_question('Suggest a fictional hobby')
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        saved = history.list(owner)[0]
        draft = self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys('Synthetic draft held on error')
        search = self.browser.find_element(self.By.ID,'conversationHistorySearch'); search.send_keys('glass')
        calls = local.reason.call_count
        with patch.object(ConversationSearchAPI, 'post', side_effect=OperationalError('SYNTHETIC-SEARCH-PRIVATE-ERROR')):
            self.memory_click('#conversationHistorySearchMessages')
            self.wait.until(lambda _: 'unavailable' in self.text('conversationHistoryFeedback'))
        self.wait.until(lambda _: not draft.get_property('readOnly'))
        self.assertEqual(search.get_property('value'), 'glass')
        self.assertEqual(draft.get_property('value'), 'Synthetic draft held on error')
        self.assertNotIn('SYNTHETIC-SEARCH-PRIVATE-ERROR', self.text('conversationHistoryFeedback'))
        self.memory_click('#conversationHistorySearchMessages')
        self.wait.until(lambda _: 'Showing 1 of 1 saved conversations' in self.text('conversationHistoryMatches'))
        history.rename(owner, saved['id'], 'Changed elsewhere', saved['revision'])
        self.memory_click('#intelligenceForm button[type=submit]')
        self.wait.until(lambda _: 'changed' in self.text('intelligenceFeedback').lower())
        self.memory_click('#conversationHistorySearchMessages')
        self.wait.until(lambda _: not draft.get_property('readOnly'))
        self.memory_click('#intelligenceForm button[type=submit]')
        self.wait.until(lambda _: 'Reopen' in self.text('intelligenceFeedback'))
        self.assertEqual(draft.get_property('value'), 'Synthetic draft held on error')
        self.assertEqual(local.reason.call_count, calls)
        with patch.object(ConversationSearchAPI, 'post', side_effect=PermissionDenied('SYNTHETIC-SEARCH-SESSION-LOSS')):
            self.memory_click('#conversationHistorySearchMessages')
            self.wait.until(lambda _: search.get_property('value') == '')
        self.assertEqual(search.get_property('value'), '')
        self.assertEqual(draft.get_property('value'), '')
        self.assertEqual(self.text('intelligenceAnswers'), '')

    def test_private_history_rename_search_stale_reopen_keyboard_and_privacy(self):
        from selenium.webdriver.common.keys import Keys
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        local.reason.return_value = 'Synthetic hypothesis: the fictional robot enjoys quiet outdoor dancing.'
        self.enable_private_history_ui()
        history.create(owner,'Synthetic other conversation')
        self.ask_history_question('Synthetic initial conversation question')
        self.wait.until(lambda _: 'Saved locally' in self.text('conversationHistoryCurrent'))
        record = history.list(owner)[0]; original = history.get(owner,record['id'])
        title = self.browser.find_element(self.By.ID,'conversationHistoryTitle')
        new_title = 'Synthetic Rain <img src=x onerror="window.renameLeak=true">'
        title.clear(); title.send_keys(new_title,Keys.ENTER)
        self.wait.until(lambda _: 'Title saved locally' in self.text('conversationHistoryFeedback'))
        self.wait.until(lambda _: new_title in self.text('conversationHistoryCurrent'))
        renamed = history.get(owner,record['id'])
        self.assertEqual(renamed['turns'],original['turns'])
        self.assertEqual(renamed['expires_at'],original['expires_at'])
        self.assertFalse(self.browser.execute_script('return Boolean(window.renameLeak)'))
        search = self.browser.find_element(self.By.ID,'conversationHistorySearch')
        calls = local.reason.call_count
        search.send_keys('RAIN')
        self.wait.until(lambda _: 'Showing 1 of 2' in self.text('conversationHistoryMatches'))
        self.assertEqual(len([e for e in self.browser.find_elements(self.By.CSS_SELECTOR,'#conversationHistoryList li') if e.is_displayed()]),1)
        search.send_keys(' absent')
        self.wait.until(lambda _: 'Showing 0 of 2' in self.text('conversationHistoryMatches'))
        self.assertEqual(local.reason.call_count,calls)
        self.assertNotIn('RAIN',self.browser.current_url)
        self.assertNotIn('RAIN',self.browser.execute_script("return JSON.stringify(localStorage)+JSON.stringify(sessionStorage)+JSON.stringify(performance.getEntriesByType('resource').map(e=>e.name))"))
        search.send_keys(Keys.CONTROL,'a',Keys.BACKSPACE)
        self.wait.until(lambda _: 'Showing 2 of 2' in self.text('conversationHistoryMatches'))
        history.rename(owner,record['id'],'Synthetic changed in another window',renamed['revision'])
        draft = self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys('Synthetic unsent follow-up')
        title.clear(); title.send_keys('Synthetic stale edit',Keys.ENTER)
        self.wait.until(lambda _: 'Reopen the conversation' in self.text('conversationHistoryFeedback'))
        self.assertEqual(title.get_property('value'),'Synthetic stale edit')
        self.assertEqual(draft.get_property('value'),'Synthetic unsent follow-up')
        self.assertEqual(history.get(owner,record['id'])['title'],'Synthetic changed in another window')
        self.memory_click('#conversationHistoryList li:first-child button:first-child')
        self.wait.until(lambda _: title.get_property('value') == 'Synthetic changed in another window')
        self.assertEqual(draft.get_property('value'),'Synthetic unsent follow-up')
        draft.send_keys(Keys.CONTROL,Keys.ENTER)
        self.wait.until(lambda _: len(history.get(owner,record['id'])['turns']) == 2)
        self.wait.until(lambda _: not draft.get_property('readOnly'))
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On \u00b7 local only')
        self.memory_click('#conversationHistoryPanel > summary')
        self.assertEqual(self.browser.find_element(self.By.ID,'conversationHistorySearch').get_property('value'),'')
        self.memory_click('#conversationHistoryList li:first-child button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertIn('Synthetic changed in another window',self.text('conversationHistoryCurrent'))
        self.capture('history-rename-reopened')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'history-controls-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'history-controls-{width}-{theme}.png'))
        self.browser.find_element(self.By.ID,'conversationHistorySearch').send_keys('Synthetic private search')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.assertEqual(self.browser.find_element(self.By.ID,'conversationHistorySearch').get_property('value'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'conversationHistoryTitle').get_property('value'),'')
        self.assertEqual(self.text('conversationHistoryMatches'),'')

    def test_private_history_outage_stale_edit_and_clear_keep_drafts(self):
        from uuid import uuid4
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        history, local = self.private_history_fixture(); owner = self.scenario['user']
        self.enable_private_history_ui()
        local.reason.side_effect = EmbeddingUnavailable('synthetic-private-exception')
        self.ask_history_question('Synthetic retry draft')
        self.wait.until(lambda _: 'Ollama unavailable' in self.text('intelligenceLocalStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), 'Synthetic retry draft')
        self.assertNotIn('synthetic-private-exception', self.text('intelligenceFeedback'))
        local.reason.side_effect = None
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('readOnly'))
        record = history.list(owner)[0]; request_id = uuid4().hex
        question = dict(query='Synthetic concurrent question', scope='general', document_id=None)
        generation, _ = history.prepare(owner, record['id'], record['revision'], request_id, question)
        history.append(owner, record['id'], record['revision'], request_id, question,
            dict(answer='Synthetic concurrent answer', provider='ollama', classification='ai_generated_hypothesis', financial_authority=False), generation)
        calls = local.reason.call_count
        self.ask_history_question('Synthetic stale draft')
        self.wait.until(lambda _: 'Reopen this conversation' in self.text('intelligenceFeedback'))
        self.assertEqual(local.reason.call_count, calls)
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), 'Synthetic stale draft')
        self.assert_hidden(self.By.ID, 'intelligenceRetry')
        self.memory_click('#conversationHistoryList li button:first-child')
        self.wait.until(lambda _: 'Synthetic concurrent answer' in self.text('intelligenceAnswers'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), 'Synthetic stale draft')
        self.ask_history_question('Synthetic stale draft')
        try:
            self.wait.until(lambda _: history.get(owner, record['id'])['revision'] == 3)
        except Exception:
            self.capture('history-reopen-save-failure')
            raise
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('readOnly'))
        def clear_during_answer(*args, **kwargs):
            history.clear(owner)
            return 'Synthetic answer rejected after clear'
        local.reason.side_effect = clear_during_answer
        self.ask_history_question('Synthetic clear draft')
        self.wait.until(lambda _: 'Conversation no longer available' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), 'Synthetic clear draft')
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.assertEqual(history.list(owner), [])
        self.capture('history-stale-draft-preserved')

    def test_private_history_operator_gate_logout_and_cached_page_clear(self):
        from django.conf import settings
        from django.contrib.sessions.models import Session
        history, local = self.private_history_fixture(authorized=False); owner = self.scenario['user']
        self.assertIn('Switched off on this PC', self.text('conversationHistoryStatus'))
        self.assertFalse(self.browser.find_element(self.By.ID, 'conversationHistoryConsent').is_enabled())
        self.assertFalse(history.policy(owner)['enabled'])
        settings.ALFRED_CONVERSATION_HISTORY_AUTHORIZED = True
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On · local only')
        self.memory_click('#conversationHistoryPanel > summary'); self.enable_private_history_ui()
        self.ask_history_question('Synthetic sensitive conversation')
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('readOnly'))
        self.browser.find_element(self.By.ID, 'intelligenceQuery').send_keys('Synthetic unsent private draft')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.assertEqual(self.text('conversationHistoryList'), '')
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), '')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.text('conversationHistoryStatus') == 'On · local only')
        self.memory_click('#conversationHistoryList li button:first-child')
        self.wait.until(lambda _: 'Historical AI hypothesis' in self.text('intelligenceAnswers'))
        session_key = self.browser.get_cookie('sessionid')['value']
        def logout_during_answer(*args, **kwargs):
            Session.objects.filter(session_key=session_key).delete()
            return 'Synthetic answer rejected after logout'
        local.reason.side_effect = logout_during_answer
        self.ask_history_question('Synthetic logout draft')
        self.wait.until(lambda _: 'Session or history permission' in self.text('intelligenceFeedback'))
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.assertEqual(self.text('conversationHistoryList'), '')
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), '')
        self.assertEqual(len(history.get(owner, history.list(owner)[0]['id'])['turns']), 1)
        self.capture('history-logout-cleared')

    def test_page_dialogue_followups_bound_unicode_retry_and_clear_without_retention(self):
        from selenium.webdriver.common.keys import Keys
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        history, local = self.private_history_fixture(authorized=False); owner = self.scenario['user']
        local.reason.return_value = 'Synthetic page answer '+ '🌧'*400
        first = 'In our fictional story robot Pavo likes cobalt. '+ '🌧'*190
        self.ask_history_question(first)
        self.wait.until(lambda _: 'AI hypothesis' in self.text('intelligenceAnswers'))
        self.assertNotIn('history',local.reason.call_args.args[0])
        local.reason.side_effect = EmbeddingUnavailable('Synthetic page outage')
        self.ask_history_question('What was that fictional color?')
        self.wait.until(lambda _: 'Ollama unavailable' in self.text('intelligenceLocalStatus'))
        context = local.reason.call_args.args[0]['history']
        self.assertEqual(len(context),2)
        for turn in context:
            self.assertLessEqual(len(turn['content'].encode()),768)
            self.assertNotIn('\ufffd',turn['content'])
        local.reason.side_effect = None
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
        self.assertEqual(local.reason.call_args.args[0]['history'],context)
        for count in (4,6,6):
            self.ask_history_question('Continue the synthetic story')
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
            self.assertEqual(len(local.reason.call_args.args[0]['history']),count)
        with history.store._transaction() as db:
            for table in ('conversations','conversation_policies','memories','events'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],0)
        stored = self.browser.execute_script('return JSON.stringify(localStorage)+JSON.stringify(sessionStorage)')
        self.assertNotIn('Pavo',stored); self.assertNotIn('Synthetic page answer',stored)
        self.memory_click('#intelligenceNew')
        self.ask_history_question('Synthetic question after new conversation')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
        self.assertNotIn('history',local.reason.call_args.args[0])
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.wait.until(lambda _: self.text('conversationHistoryStatus').startswith(HISTORY_OFF_OR_UNAVAILABLE))
        self.ask_history_question('Synthetic question after page restore')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
        self.assertNotIn('history',local.reason.call_args.args[0])
        self.browser.refresh()
        self.wait.until(lambda _: self.text('conversationHistoryStatus').startswith(HISTORY_OFF_OR_UNAVAILABLE))
        self.ask_history_question('Synthetic question after reload')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
        self.assertNotIn('history',local.reason.call_args.args[0])

    def test_private_history_never_reuses_public_cloud_consent(self):
        from apps.ml_engine.services.memory_reasoning import configure_reasoning
        from apps.ml_engine.services.hybrid_intelligence import hybrid_answer
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        history, local = self.private_history_fixture()
        self.enterContext(override_settings(ALFRED_MEMORY_MOCK_REASONING=True))
        configure_reasoning(history.store, self.scenario['user'], enabled=True, consent=True)
        self.enterContext(patch('apps.ml_engine.services.memory_reasoning.answers_by_itself', return_value=True))  # a saved key
        local.reason.side_effect = EmbeddingUnavailable('synthetic local outage')
        self.browser.refresh()
        self.wait.until(lambda _: 'Synthetic cloud testing' in self.text('intelligenceCloudStatus'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))  # ALFRED decides public or private (owner 2026-11-25)
        with patch('apps.ml_engine.api.views.hybrid_answer', wraps=hybrid_answer) as request, \
                patch('apps.ml_engine.services.hybrid_intelligence.hybrid_answer',new=request):
            local.reason.side_effect = None
            self.ask_history_question('Synthetic private page warmup')
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value') == '')
            local.reason.side_effect = EmbeddingUnavailable('synthetic local outage')
            self.ask_history_question('What about that synthetic public retry question?')
            self.wait.until(lambda _: 'Ollama unavailable' in self.text('intelligenceLocalStatus'))
            self.assertFalse(request.call_args.kwargs['cloud_consent'])  # a follow-up carries the private chat, so it stays here
            self.assertEqual(len(request.call_args.kwargs['conversation_context']),2)
            self.assertNotIn('gemini',[call.kwargs.get('provider') for call in request.call_args_list])
            self.ask_history_question('What is the synthetic public retry question?')  # stands alone: Gemini, without the chat
            self.wait.until(lambda _: 'Mock (synthetic)' in self.text('intelligenceAnswers'))
            first,routed=request.call_args_list[-2:]  # the page asked locally; ALFRED sent the public question on by itself
            self.assertFalse(first.kwargs['cloud_consent']); self.assertNotIn('conversation_context',routed.kwargs)
            self.assertEqual((routed.kwargs['provider'],routed.kwargs['cloud_consent']),('gemini',True))
            self.memory_click('#conversationHistoryPanel > summary'); self.enable_private_history_ui()
            self.ask_history_question('What is the capital of the synthetic republic?')  # chats on (owner's case, 2026-11-25)
            self.wait.until(lambda _: 'synthetic republic?' in self.text('intelligenceAnswers') and 'Mock (synthetic)' in self.text('intelligenceAnswers'))
            self.assertNotIn('invalid or not permitted', self.text('intelligenceFeedback'))
            request.reset_mock()
            self.ask_history_question('Synthetic private local draft')
            self.wait.until(lambda _: 'Ollama unavailable' in self.text('intelligenceLocalStatus'))
            self.assertEqual([(call.kwargs['cloud_consent'],call.kwargs.get('provider','local')) for call in request.call_args_list],[(False,'local')])
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_property('value'), 'Synthetic private local draft')
        record = history.list(self.scenario['user'])[0]
        turns = history.get(self.scenario['user'], record['id'])['turns']  # Gemini's public answer kept; the failed private draft not
        self.assertEqual([(turn['query'], turn['provider']) for turn in turns], [('What is the capital of the synthetic republic?', 'mock')])

    def capture(self, name):
        self.browser.save_screenshot(str(self.artifacts / f"{name}.png"))
        (self.artifacts / f"{name}.txt").write_text(self.browser.find_element(self.By.TAG_NAME, "body").text, encoding="utf-8")

    def bank_statement_evidence_fixture(self):
        from datetime import date
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.models import BankAccount, StatementUpload
        from apps.expenses.services.statement_lifecycle import _import_statement_transactions
        from apps.expenses.services.statement_evidence import evidence
        from tests.test_expense_money_identity import parsed_fixture
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-ground-browser-synthetic-')))
        self.enterContext(override_settings(MEDIA_ROOT=root/'media', ALFRED_CONVERSATION_HISTORY_AUTHORIZED=False,
            ALFRED_MEMORY_DIR=str(root/'unused-vault'),
            ALFRED_MEMORY_CLOUD_AUTHORIZED=False,ALFRED_MEMORY_SYNC_PROVIDER=''))
        owner=self.scenario['user']
        account=BankAccount.objects.create(user=owner,account_number='TEST0001',current_balance='10.01')
        upload=StatementUpload.objects.create(user=owner,bank_account=account,account_number=account.account_number,
            source='bank_statement',parser_status='parsed',file_name='Synthetic September statement.pdf',
            original_file=SimpleUploadedFile('synthetic-source.pdf',b'%PDF-synthetic-bank-source-only'),
            statement_start=date(2026,9,1),statement_end=date(2026,9,30),
            extracted_payload={'raw_text_excerpt':'SYNTHETIC-RAW-DOCUMENT-NEVER-PROMPT'})
        _import_statement_transactions(user=owner,upload=upload,bank_account=account,parsed=parsed_fixture())
        row=Expense.objects.get(statement_upload=upload)
        return row,upload,evidence(owner,row.pk)

    def test_bank_statement_citation_confirmation_correction_and_revocation(self):
        from apps.expenses.models import BankAccount
        from apps.expenses.services.statement_evidence import evidence
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        self.login(); self.browser.get(self.live_server_url+item['citation_url'])
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='needs_owner_review')
        self.capture('bank-evidence-initial')
        self.assertEqual(self.text('statementEvidenceStatus'),'needs_owner_review')
        before=[list(model.objects.values()) for model in (Expense,BankAccount)]
        baseline=resolve_canonical_financial_baseline(owner)['decimal_amounts']
        self.memory_click('#statementEvidenceForm button[type=submit]')
        self.assertEqual(evidence(owner,row.pk)['verification'],'needs_owner_review')
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='owner_confirmed')
        self.assertEqual([list(model.objects.values()) for model in (Expense,BankAccount)],before)
        self.assertEqual(resolve_canonical_financial_baseline(owner)['decimal_amounts'],baseline)
        self.capture('bank-evidence-owner-confirmed')
        status=self.browser.execute_async_script('''
            const [id,done]=arguments;
            Alfred.fetchJSON(`/api/expenses/${id}/`,{method:'PATCH',body:JSON.stringify({amount:'7.77'})})
                .then(()=>done(200)).catch(error=>done(error.status));
        ''',row.pk)
        self.assertEqual(status,200)
        self.browser.refresh()
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='needs_owner_review')
        self.assertEqual(self.text('statementEvidenceStatus'),'needs_owner_review')
        self.assertIn('7.77',self.text('statementEvidence')); self.assertIn('2.68',self.text('statementEvidence'))
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='owner_confirmed')
        self.memory_click('#statementEvidenceRevoke'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='needs_owner_review')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('bank-evidence-correction-mobile')

    def test_statement_period_review_selection_boundaries_and_missing_evidence(self):
        from dataclasses import replace
        from datetime import date
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.models import BankAccount,Expense,StatementUpload
        from apps.expenses.services.statement_evidence import evidence,review
        from apps.expenses.services.statement_lifecycle import _import_statement_transactions
        from tests.test_expense_money_identity import parsed_fixture
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        account=BankAccount.objects.create(user=owner,account_number='TEST-PERIOD-BROWSER',current_balance='10.01')
        other_upload=StatementUpload.objects.create(user=owner,bank_account=account,account_number=account.account_number,
            source='bank_statement',parser_status='parsed',file_name='Synthetic August statement.pdf',
            original_file=SimpleUploadedFile('synthetic-period.pdf',b'%PDF-SYNTHETIC-PERIOD'),
            statement_start=date(2026,8,1),statement_end=date(2026,8,31))
        parsed=parsed_fixture(account=account.account_number,reference='REF-PERIOD-BROWSER')
        parsed=replace(parsed,statement_start=date(2026,8,1),statement_end=date(2026,8,31),
            transactions=[replace(parsed.transactions[0],transaction_date=date(2026,8,1))])
        _import_statement_transactions(user=owner,upload=other_upload,bank_account=account,parsed=parsed)
        other=Expense.objects.get(statement_upload=other_upload)
        review(owner,other.pk,revision=evidence(owner,other.pk)['revision'],confirm=True)
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=AssertionError('Statement periods must not infer')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory'))
        self.login(); assistant=self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}'
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        self.ask_history_question('What period does this statement cover?')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'What period does this statement cover?')
        self.memory_click('#intelligenceAnswers a[href^="/documents/statements/"]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='needs_owner_review')
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='owner_confirmed')
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        for record,period in ((row,'2026-09-01 through 2026-09-30 (inclusive)'),
                (other,'2026-08-01 through 2026-08-31 (inclusive)'),(row,'2026-09-01 through 2026-09-30 (inclusive)')):
            self.browser.execute_script("document.getElementById('intelligenceStatement').scrollIntoView({block:'center',behavior:'instant'})")
            self.open_answer_options()
            Select(self.browser.find_element(self.By.ID,'intelligenceStatement')).select_by_value(str(record.pk))
            self.ask_history_question('Show statement period')
            self.wait.until(lambda _: 'Recorded statement periods ready' in self.text('intelligenceFeedback'))
            article=self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers > article')[-1]
            self.assertIn(period,article.text)
            self.assertTrue(article.find_elements(self.By.CSS_SELECTOR,f'a[href="{evidence(owner,record.pk)["citation_url"]}"]'))
            self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'')
            self.assertIn('no model used',self.text('intelligenceLocalStatus'))
        self.browser.execute_script("document.querySelector('#intelligenceAnswers > article:last-child').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('statement-period-selected-source')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('statement-period-mobile')
        StatementUpload.objects.filter(pk=other_upload.pk).update(statement_end=None)
        self.browser.execute_script("document.getElementById('intelligenceStatement').scrollIntoView({block:'center',behavior:'instant'})")
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceStatement')).select_by_value(str(other.pk))
        self.ask_history_question('Show statement period')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Show statement period')
        self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
        local.reason.assert_not_called(); cloud.assert_not_called()

    def test_career_outcomes_owner_history_save_correction_and_stale_draft(self):
        from django.utils import timezone
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis, CareerProfile
        owner=self.scenario['user']
        source={'job_snapshot':{'salary_min':1000000,'salary_max':1200000,'salary_period':'year','salary_currency':'INR'},
            'private_raw':'SYNTHETIC-PRIVATE-RAW-NOT-A-SUMMARY',
            'fit':{'matched_skills':['SQL','<img src=x onerror="window.__outcomeXss=1">'],'missing_skills':['Synthetic Airflow']}}
        row=CareerJobAnalysis.objects.create(user=owner,company='Synthetic Career Company',job_title='Synthetic analyst',
            location='Bengaluru, Karnataka, India',job_url='https://example.org/synthetic-owner-job',extracted_payload=source)
        newer=CareerJobAnalysis.objects.create(user=owner,company='Other owned company',job_title='Another opportunity',
            location='Bengaluru, Karnataka, India',job_url='https://example.org/other-owner-job',
            apply_url='javascript:window.__outcomeXss=1',extracted_payload=source)
        foreign=get_user_model().objects.create_user(username='foreign-outcome-owner')
        CareerJobAnalysis.objects.create(user=foreign,company='DO-NOT-SHOW-FOREIGN',job_title='Foreign role',job_url='https://example.org/foreign')
        profile,_=CareerProfile.objects.get_or_create(user=owner,defaults=dict(role='Synthetic analyst',experience_years=4,skills='SQL',last_salary='10000.01'))
        profile.refresh_from_db()
        baseline=profile.last_salary
        self.login(); self.browser.get(self.live_server_url+'/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#careerOutcomeAnalysis option[value="{row.pk}"]'))
        self.assertNotIn('DO-NOT-SHOW-FOREIGN',self.text('careerOutcomeAnalysis'))
        self.wait.until(lambda _: 'Another opportunity' in self.text('careerJobMatchPanel'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#careerJobMatchPanel a[href^="javascript:"]'))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(row.pk))
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'careerOutcomeForm'))
        prep=self.text('careerInterviewPrepPanel')
        self.assertIn('Interview preparation',prep); self.assertIn('Synthetic Airflow',prep); self.assertIn('SQL',prep)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#careerInterviewPrepPanel img'))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeDecision')).select_by_value('accepted')
        Select(self.browser.find_element(self.By.ID,'careerOutcomePeriod')).select_by_value('month')
        for identity,value in (('careerOutcomeDate','2026-09-01'),('careerOutcomeSalaryMin','110000.01'),
                ('careerOutcomeSalaryMax','120000.02'),('careerOutcomeNotes','<img src=x onerror="window.__outcomeXss=1"> Owner report')):
            self.browser.execute_script("const e=document.getElementById(arguments[0]); e.value=arguments[1]; e.dispatchEvent(new Event('input',{bubbles:true}));",identity,value)
        self.memory_click('#careerOutcomeForm button[type=submit]')
        self.wait.until(lambda _: 'saved as an owner report' in self.text('careerOutcomeFeedback'))
        row.refresh_from_db(); outcome=row.extracted_payload['opportunity_outcome']
        self.assertEqual(outcome['outcome'],'accepted'); self.assertEqual(outcome['verification'],'owner_reported')
        self.assertEqual(outcome['salary_min_annual'],1320000.12)
        self.assertEqual(row.extracted_payload['job_snapshot'],source['job_snapshot'])
        self.assertFalse(self.browser.execute_script('return Boolean(window.__outcomeXss)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#careerOutcomeForm img'))
        self.browser.execute_script("document.getElementById('careerOutcomeNotes').value='UNSAVED OWNER DRAFT'")
        self.assertTrue(self.browser.execute_async_script('const done=arguments[0]; loadCareerDashboard({live:true}).then(()=>done(true),()=>done(false));'))
        self.assertEqual(self.browser.find_element(self.By.ID,'careerOutcomeNotes').get_property('value'),'UNSAVED OWNER DRAFT')
        CareerJobAnalysis.objects.filter(pk=row.pk).update(
            extracted_payload=row.extracted_payload|{'concurrent_source':'PRESERVE'},updated_at=timezone.now())
        self.memory_click('#careerOutcomeForm button[type=submit]')
        self.wait.until(lambda _: 'opportunity changed' in self.text('careerOutcomeFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'careerOutcomeNotes').get_property('value'),'UNSAVED OWNER DRAFT')
        row.refresh_from_db(); self.assertEqual(row.extracted_payload['concurrent_source'],'PRESERVE')
        self.memory_click('#careerOutcomesReload')
        self.wait.until(lambda _: not self.browser.find_elements(self.By.ID,'careerOutcomeForm'))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(row.pk))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeDecision')).select_by_value('rejected')
        reason=self.browser.find_element(self.By.ID,'careerOutcomeReason'); reason.send_keys('Owner-declared role mismatch')
        self.memory_click('#careerOutcomeForm button[type=submit]')
        self.wait.until(lambda _: 'saved as an owner report' in self.text('careerOutcomeFeedback'))
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#careerOutcomeAnalysis option[value="{row.pk}"]'))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(newer.pk))
        self.assertEqual(self.browser.find_element(self.By.ID,'careerOutcomeDecision').get_property('value'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'careerOutcomeSalaryMin').get_property('value'),'1000000')
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(row.pk))
        self.assertEqual(self.browser.find_element(self.By.ID,'careerOutcomeDecision').get_property('value'),'rejected')
        self.browser.execute_script("document.getElementById('careerOutcomesTitle').scrollIntoView({block:'start',behavior:'instant'}); window.scrollBy(0,-90)")
        self.capture('career-outcome-owner-history')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.getElementById('careerOutcomeForm').scrollIntoView({block:'start',behavior:'instant'}); window.scrollBy(0,-90)")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
        self.capture('career-outcome-owner-mobile')
        profile.refresh_from_db(); self.assertEqual(profile.last_salary,baseline)
        row.refresh_from_db(); self.assertEqual(row.extracted_payload['opportunity_outcome']['outcome'],'rejected')

    def test_reviewed_transaction_directions_keep_account_flow_transfer_and_reversal_distinct(self):
        from datetime import date
        from unittest.mock import Mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.models import BankAccount, Expense, StatementUpload
        from apps.expenses.services.statement_evidence import evidence, review
        from apps.expenses.services.statement_lifecycle import _import_statement_transactions
        from tests.test_expense_money_identity import parsed_fixture
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        account=BankAccount.objects.create(user=owner,account_number='TEST-DIRECTION-OTHER-ACCOUNT',current_balance='10.01')
        credit_upload=StatementUpload.objects.create(user=owner,bank_account=account,account_number=account.account_number,
            source='bank_statement',parser_status='parsed',file_name='Synthetic credited entry.pdf',
            original_file=SimpleUploadedFile('synthetic-credit.pdf',b'%PDF-SYNTHETIC-CREDIT'),
            statement_start=date(2026,9,1),statement_end=date(2026,9,30))
        _import_statement_transactions(user=owner,upload=credit_upload,bank_account=account,
            parsed=parsed_fixture(account=account.account_number,direction='credit',category='income',
                description='AMBIGUOUS REVERSAL TRANSFER REFUND',reference='DIRECTION-CREDIT'))
        credit=Expense.objects.get(statement_upload=credit_upload)
        review(owner,credit.pk,revision=evidence(owner,credit.pk)['revision'],confirm=True)
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=AssertionError('Recorded directions must not infer')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory'))
        self.login(); assistant=self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}'
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        question='What is the transaction direction?'
        self.ask_history_question(question)
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        self.memory_click('#intelligenceAnswers a[href^="/documents/statements/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'statementEvidenceConfirm').is_enabled())
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='owner_confirmed')
        Expense.objects.filter(pk=row.pk).update(category='transfer')
        review(owner,row.pk,revision=evidence(owner,row.pk)['revision'],confirm=True)
        for selected in (row,credit):
            self.browser.get(self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={selected.pk}')
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(selected.pk))
            self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
            self.ask_history_question(question)
            self.wait.until(lambda _: 'Recorded transaction directions ready' in self.text('intelligenceFeedback'))
            answer=self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceAnswers > article:last-child .conversation-message:not(.conversation-message--user) > p').text
            self.assertIn('money out of' if selected.pk==row.pk else 'money into',answer)
            self.assertEqual('Recorded category: Transfer' in answer,selected.pk==row.pk)
            self.assertIn('Reversal status is not established',answer)
            self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'')
            self.assertIn('no model used',self.text('intelligenceLocalStatus'))
            citation=evidence(owner,selected.pk)['citation_url']
            self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{citation}"]').is_displayed())
            self.assertNotIn('AMBIGUOUS',self.text('intelligenceAnswers'))
        self.capture('reviewed-transaction-direction-credit')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.querySelector('#intelligenceAnswers > article:last-child').scrollIntoView({block:'start',behavior:'instant'}); window.scrollBy(0,-90)")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('reviewed-transaction-direction-mobile')
        question='Was this transaction reversed?'
        self.ask_history_question(question)
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertIn('No reviewed reversal linkage',self.text('intelligenceAnswers'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        local.reason.assert_not_called(); cloud.assert_not_called()

    def test_reviewed_transaction_classification_questions_show_labels_without_inference(self):
        from unittest.mock import Mock
        from apps.expenses.models import Expense
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture()
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=AssertionError('Recorded labels must not infer')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory'))
        self.login(); assistant=self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}'
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        question='What is the recorded category?'
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        self.ask_history_question(question)
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        self.memory_click('#intelligenceAnswers a[href^="/documents/statements/"]')
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('statementEvidenceStatus')?.textContent.trim()")=='needs_owner_review')
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('statementEvidenceStatus')?.textContent.trim()")=='owner_confirmed')
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        for field,choices in (('category',Expense.CATEGORY_CHOICES),('classification',Expense.CLASSIFICATION_CHOICES)):
            self.ask_history_question(f'What is the recorded {field}?')
            self.wait.until(lambda _: 'Recorded transaction classifications ready' in self.text('intelligenceFeedback'))
            answer=self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceAnswers > article:last-child .conversation-message:not(.conversation-message--user) > p').text
            self.assertIn(f'{field}: {dict(choices)[getattr(row,field)]}',answer)
            self.assertIn('not independent bank authentication',answer)
            self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'')
            self.assert_hidden(self.By.ID, 'intelligenceRetry')
            self.assertIn('no model used',self.text('intelligenceLocalStatus'))
            self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
        self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{item["citation_url"]}"]').is_displayed())
        self.capture('reviewed-transaction-classification')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('reviewed-transaction-classification-mobile')
        local.reason.assert_not_called(); cloud.assert_not_called()

    def test_bank_transaction_date_questions_use_current_reviewed_sources(self):
        from unittest.mock import Mock
        from selenium.webdriver.support import expected_conditions as conditions
        from apps.expenses.services.statement_evidence import evidence
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=AssertionError('Date answers must not infer')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory'))
        self.login(); assistant=self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}'
        self.browser.get(assistant)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        question='What is the transaction date?'
        draft=self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys(question)
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertEqual(draft.get_property('value'),question)
        for expected in ('2026-09-01','2026-09-02'):
            self.memory_click('#intelligenceAnswers a[href^="/documents/statements/"]')
            self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('statementEvidenceStatus')?.textContent.trim()")=='needs_owner_review')
            self.wait.until(conditions.text_to_be_present_in_element((self.By.ID,'statementEvidence'),'2026-09-01'))
            self.capture('bank-transaction-date-review')
            self.assertIn('2026-09-01',self.text('statementEvidence'))
            self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
            self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('statementEvidenceStatus')?.textContent.trim()")=='owner_confirmed')
            self.browser.get(assistant)
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
            draft=self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys(question)
            self.memory_click('#intelligenceForm button')
            self.wait.until(lambda _: 'Recorded transaction dates ready' in self.text('intelligenceFeedback'))
            answer=self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceAnswers > article:last-child .conversation-message:not(.conversation-message--user) > p').text
            self.assertIn(expected,answer); self.assertIn('not independent bank authentication',answer)
            self.assertEqual(draft.get_property('value'),''); self.assert_hidden(self.By.ID, 'intelligenceRetry')
            self.assertIn('no model used',self.text('intelligenceLocalStatus'))
            self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
            self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{item["citation_url"]}"]').is_displayed())
            if expected=='2026-09-01':
                status=self.browser.execute_async_script('''
                    const [id,done]=arguments;
                    Alfred.fetchJSON(`/api/expenses/${id}/`,{method:'PATCH',body:JSON.stringify({transaction_date:'2026-09-02'})})
                        .then(()=>done(200)).catch(error=>done(error.status));
                ''',row.pk)
                self.assertEqual(status,200)
                self.memory_click('#intelligenceNew'); draft.send_keys(question); self.memory_click('#intelligenceForm button')
                self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
                self.assertEqual(draft.get_property('value'),question)
        self.assertEqual(evidence(owner,row.pk)['original']['transaction_date'],'2026-09-01')
        local.reason.assert_not_called(); cloud.assert_not_called()
        self.browser.execute_script("document.querySelector('#intelligenceAnswers > article:last-child').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('bank-transaction-date-corrected')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#intelligenceAnswers > article:last-child').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('bank-transaction-date-mobile')

    def test_bank_grounding_review_to_answer_correction_and_private_citation(self):
        from datetime import date
        from unittest.mock import Mock
        from apps.expenses.models import BankAccount
        from apps.expenses.services.statement_evidence import evidence, review
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        # An older citation must reopen even when it is outside the bounded recent-record menu.
        Expense.objects.bulk_create([Expense(user=owner,bank_account=row.bank_account,statement_upload=upload,
            source='bank_statement',amount='1.23',transaction_date=date(2026,9,day)) for day in range(2,22)])
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.return_value='Synthetic hypothesis: review this selected record and its source.'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory',side_effect=AssertionError('No bank cloud')))
        self.login(); self.browser.get(self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        question='Explain this statement record'
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys(question)
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertIn('Local evidence check',self.text('intelligenceAnswers'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        local.reason.assert_not_called()
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        self.capture('bank-grounding-unreviewed')
        self.memory_click('#intelligenceAnswers a[href^="/documents/statements/"]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='needs_owner_review')
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type=submit]')
        self.wait.until(lambda _: self.text('statementEvidenceStatus')=='owner_confirmed')
        self.memory_click('a[href^="/ai/insights/?scope=bank_statements"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys(question)
        before=[list(model.objects.values()) for model in (Expense,BankAccount)]
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'owner_confirmed_statement_record' in self.text('intelligenceAnswers'))
        self.assertIn(upload.file_name,self.text('intelligenceAnswers'))
        self.assertIn('2.68 · Currency not recorded',self.text('intelligenceAnswers'))
        self.assertIn('2026-09-01',self.text('intelligenceAnswers'))
        self.assertEqual([list(model.objects.values()) for model in (Expense,BankAccount)],before)
        self.assertEqual(MemoryStore(settings.ALFRED_MEMORY_DIR,embedder=SyntheticEmbeddings()).list_memories(owner),[])
        self.capture('bank-grounding-confirmed-source-card')
        status=self.browser.execute_async_script('''
            const [id,done]=arguments;
            Alfred.fetchJSON(`/api/expenses/${id}/`,{method:'PATCH',body:JSON.stringify({amount:'7.77'})})
                .then(()=>done(200)).catch(error=>done(error.status));
        ''',row.pk)
        self.assertEqual(status,200)
        self.memory_click('#intelligenceNew')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys(question)
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        self.assertNotIn('2.68',self.text('intelligenceAnswers'))
        self.assertNotIn('7.77',self.text('intelligenceAnswers'))
        self.assertEqual(evidence(owner,row.pk)['original']['amount'],'2.68')
        current=evidence(owner,row.pk); review(owner,row.pk,revision=current['revision'],confirm=True)
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: '7.77 · Currency not recorded' in self.text('intelligenceAnswers'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#intelligenceAnswers article:last-child').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('bank-grounding-corrected-mobile')
        self.browser.execute_script("document.querySelector('#intelligenceAnswers article:last-child .recorded-amount').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('bank-grounding-corrected-amount-mobile')
        cloud.assert_not_called()

    def test_bank_grounding_outage_and_source_revocation_preserve_draft(self):
        from unittest.mock import Mock
        from apps.expenses.services.statement_evidence import evidence, review
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from tests.test_persistent_memory import SyntheticEmbeddings
        row,upload,item=self.bank_statement_evidence_fixture(); owner=self.scenario['user']
        review(owner,row.pk,revision=item['revision'],confirm=True)
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.side_effect=EmbeddingUnavailable('SYNTHETIC-PRIVATE-DETAIL')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reasoning_provider',side_effect=AssertionError('No fallback')))
        self.login(); self.browser.get(self.live_server_url+f'/ai/insights/?scope=bank_statements&transaction={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceStatement').get_property('value')==str(row.pk))
        question='Explain this statement record'
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys(question)
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'AI unavailable' in self.text('intelligenceLocalStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        self.assertNotIn('SYNTHETIC-PRIVATE-DETAIL',self.text('intelligenceFeedback'))
        current=evidence(owner,row.pk); review(owner,row.pk,revision=current['revision'],confirm=True,revoke=True)
        local.reason.side_effect=None; local.reason.return_value='Synthetic local answer'
        local.reason.reset_mock()
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        local.reason.assert_not_called(); cloud.assert_not_called()
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),question)
        self.assertEqual(self.text('conversationHistoryStatus'),'Switched off on this PC')
        self.capture('bank-grounding-outage-revocation-draft')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('intelligenceAnswers'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceStatement').find_elements(self.By.TAG_NAME,'option'),[])

    def canonical_grounding_fixture(self):
        from datetime import date
        from unittest.mock import Mock
        from apps.budgets.models import Budget
        from apps.loans.models import Loan
        from apps.investments.models import Investment
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-canonical-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_CONVERSATION_HISTORY_AUTHORIZED=False,ALFRED_MEMORY_CLOUD_AUTHORIZED=False,ALFRED_MEMORY_SYNC_PROVIDER=''))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(); local.reason.return_value='Synthetic recorded-value hypothesis. Review the owner source and limitations.'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner',return_value=Mock()))
        # Prepare the synthetic encrypted vault before concurrent page-policy reads.
        from apps.ml_engine.services.persistent_memory import MemoryStore
        if os.name == 'nt':
            MemoryStore(root/'vault',embedder=SyntheticEmbeddings())
        owner=self.scenario['user']
        rows={'expense':Expense.objects.create(user=owner,amount='12.34',source='manual',transaction_date=date(2026,9,1)),
            'budget':Budget.objects.create(user=owner,month='Jan 2025',base_budget='234.56',inflation_adjusted='245.67',spent='12.34'),
            'loan':Loan.objects.create(user=owner,principal='1000.01',emi='100.01',remaining_balance='900.01',
                interest_rate=5,tenure_months=12,start_date=date(2026,1,1)),
            'investment':Investment.objects.create(user=owner,asset_name='SYNTHETIC-PRIVATE-ASSET',asset_type='equity',
                invested_amount='1234.56',current_value='2345.67'), 'baseline':owner}
        return rows,local

    def financial_source_selection_fixture(self,kind):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.investments.models import InvestmentImportDocument
        from apps.investments.services import document_evidence as investment
        from apps.loans.models import LoanImportDocument
        from apps.loans.services import document_evidence as loan
        rows,local=self.canonical_grounding_fixture(); row=rows[kind]; owner=self.scenario['user']
        media=Path(self.enterContext(TemporaryDirectory(prefix='alfred-source-selection-browser-')))
        self.enterContext(override_settings(MEDIA_ROOT=media))
        model,service=(InvestmentImportDocument,investment) if kind=='investment' else (LoanImportDocument,loan)
        documents=[]
        for index in range(7):
            document=model.objects.create(user=owner,file_name=f'Synthetic {kind} source {index+1}.pdf',
                uploaded_file=SimpleUploadedFile('synthetic.pdf',f'%PDF-SYNTHETIC-{kind}-{index}'.encode()),parser_status='parsed')
            getattr(document,f'linked_{kind}s').add(row); service.capture_import(document,[row])
            service.review(owner,document.pk,row.pk,revision=service.evidence(owner,document.pk,row.pk)['revision'],
                fields=list(service.FIELDS),confirm=True)
            documents.append(document)
        self.login()
        self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type={kind}&record_id={row.pk}')
        self.wait.until(lambda _: '7 linked files' in self.text('intelligenceSourcesStatus'))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceSourcesNext').is_enabled())
        return row,documents,service,local

    def financial_document_question_fixture(self):
        from decimal import Decimal
        row,documents,service,local=self.financial_source_selection_fixture('investment')
        owner=self.scenario['user']; document=documents[-1]
        document.file_name='Synthetic <img src=x onerror="window.documentQuestionLeak=true">.pdf'; document.save()
        records=[row]
        for index in range(6):
            records.append(type(row).objects.create(user=owner,asset_type='equity',asset_name=f'Synthetic selected holding {index}',
                invested_amount='100.01',current_value=Decimal('120.05')+index,monthly_sip='1.00'))
        document.linked_investments.add(*records); service.capture_import(document,records)
        for record in records:
            detail=service.evidence(owner,document.pk,record.pk)
            service.review(owner,document.pk,record.pk,revision=detail['revision'],fields=['current_value'],confirm=True)
        return document,records,service,local

    def test_financial_source_discovery_survives_cloud_policy_outage_but_not_permission_loss(self):
        import sqlite3
        from rest_framework.exceptions import NotAuthenticated, PermissionDenied
        from apps.ml_engine.api.memory import MemoryReasoningAPI

        with patch.object(MemoryReasoningAPI, 'get', side_effect=sqlite3.OperationalError('synthetic-policy-storage-failure')):
            row,documents,service,local=self.financial_source_selection_fixture('investment')
            self.assertIn('Cloud policy unavailable',self.text('intelligenceCloudStatus'))
            self.assertIn('Private memory is unavailable',self.text('intelligenceFeedback'))
            self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
            self.memory_click('#intelligenceSourcesNext')
            self.wait.until(lambda _: 'Page 2' in self.text('intelligenceSourcesStatus'))
            links=self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceSourceItems a')
            self.assertEqual(len(links),2)
            self.assertTrue(all(f'/records/{row.pk}/' in link.get_attribute('href') for link in links))
            self.assertFalse(self.browser.find_element(self.By.ID,'conversationHistoryConsent').is_enabled())
            local.reason.assert_not_called()
            self.capture('financial-source-policy-outage')

        for error in (NotAuthenticated('synthetic-session-expired'),PermissionDenied('synthetic-policy-denied')):
            with self.subTest(error=type(error).__name__), patch.object(MemoryReasoningAPI,'get',side_effect=error):
                self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=investment&record_id={row.pk}')
                self.wait.until(lambda _: 'Sign in or reload' in self.text('intelligenceFeedback'))
                self.assertEqual(self.text('intelligenceSourceItems'),'')
                self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceFinancial').find_elements(self.By.TAG_NAME,'option'),[])
                self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
                local.reason.assert_not_called()

    def test_financial_document_questions_explicit_records_pages_citations_and_privacy(self):
        from selenium.webdriver.support.ui import Select
        document,records,service,local=self.financial_document_question_fixture()
        self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentSourcesKind').is_enabled())
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: '7 supported entries' in self.text('documentSourcesStatus'))
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('documentSourcesStatus'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus'))
        self.memory_click('#documentSourcesItems a[href*="scope=financial_document"]')
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceScope').get_property('value'),'financial_document')
        self.assertIn('0/3 selected',self.text('intelligenceSourcesStatus'))
        self.assertIn('page-only',self.text('conversationHistoryCurrent'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        draft=self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys('Explain selected records')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.assertIn('Choose current reviewed',self.text('intelligenceFeedback')); local.reason.assert_not_called()
        for record in records[:2]: self.memory_click(f'#intelligenceSourceItems input[value="{record.pk}"]')
        self.memory_click('#intelligenceSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('intelligenceSourcesStatus'))
        self.memory_click(f'#intelligenceSourceItems input[value="{records[-1].pk}"]')
        self.memory_click(f'#intelligenceSourceItems input[value="{records[-2].pk}"]')
        self.assertIn('Three-record limit',self.text('intelligenceSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{records[-2].pk}"]').is_selected())
        self.memory_click('#intelligenceSourcesPrevious')
        self.wait.until(lambda _: 'Page 1' in self.text('intelligenceSourcesStatus'))
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{records[0].pk}"]').is_selected())
        self.assertIn('3/3 selected',self.text('intelligenceSourcesStatus'))
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: f'canonical-investment-{records[-1].pk}' in self.text('intelligenceAnswers'))
        selected=(records[0],records[1],records[-1]); owner=self.scenario['user']
        for record in selected:
            citation=service.evidence(owner,document.pk,record.pk)['citation_url']
            self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{citation}"]').is_displayed())
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers .recorded-amount')),3)
        self.assertNotIn(f'canonical-investment-{records[2].pk}',self.text('intelligenceAnswers'))
        self.assertIn('Currency not recorded',self.text('intelligenceAnswers'))
        self.assertIn('not_reviewed_from_selected_document',self.text('intelligenceAnswers'))
        prompt=json.dumps(local.reason.call_args.args[0])
        self.assertNotIn('documentQuestionLeak',prompt); self.assertNotIn('/documents/',prompt)
        self.assertFalse(self.browser.execute_script('return Boolean(window.documentQuestionLeak)'))
        self.assertEqual(draft.get_property('value'),'')
        self.browser.execute_script("document.getElementById('intelligenceSources').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('document-questions-record-picker-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.getElementById('intelligenceSources').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('document-questions-record-picker-mobile')
        citation=service.evidence(owner,document.pk,records[1].pk)['citation_url']
        self.memory_click(f'#intelligenceAnswers a[href="{citation}"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.assertIn('120.05',self.text('statementEvidence')); self.capture('document-questions-private-citation')
        self.browser.back()
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.assertIn('0/3 selected',self.text('intelligenceSourcesStatus'))
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        for identity in ('intelligenceSourceItems','intelligenceSourcesSelected','intelligenceFinancialDocumentContext','intelligenceAnswers'):
            self.assertEqual(self.text(identity),'')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.assertIn('0/3 selected',self.text('intelligenceSourcesStatus'))
        self.assertEqual(self.text('intelligenceAnswers'),'')

    def test_financial_document_field_questions_require_every_selected_reviewed_value(self):
        document,records,service,local=self.financial_document_question_fixture(); owner=self.scenario['user']
        detail=service.evidence(owner,document.pk,records[0].pk)
        service.review(owner,document.pk,records[0].pk,revision=detail['revision'],fields=['invested_amount'],confirm=True)
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reasoning_provider'))
        self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_document&record_type=investment&document_id={document.pk}')
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        for row in records[:2]: self.memory_click(f'#intelligenceSourceItems input[value="{row.pk}"]')
        draft=self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys('What is my invested amount?')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Insufficient evidence' in self.text('intelligenceFeedback'))
        self.assertEqual(draft.get_property('value'),'What is my invested amount?'); local.reason.assert_not_called()
        self.memory_click(f'#intelligenceSourceItems input[value="{records[1].pk}"]')
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus'))
        self.assertIn('1,234.56',self.text('intelligenceAnswers')); self.assertEqual(draft.get_property('value'),'')
        self.assertEqual(local.reason.call_count,1)
        records[0].current_value='4321.09'; records[0].save()
        detail=service.evidence(owner,document.pk,records[0].pk)
        service.review(owner,document.pk,records[0].pk,revision=detail['revision'],fields=['current_value'],confirm=True)
        local.reason.reset_mock(); draft.send_keys('What is my current value?')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Selected evidence changed' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(draft.get_property('value'),'What is my current value?'); local.reason.assert_not_called()
        self.memory_click('#intelligenceSourcesRefresh')
        self.wait.until(lambda _: '0/3 selected' in self.text('intelligenceSourcesStatus'))
        self.memory_click(f'#intelligenceSourceItems input[value="{records[0].pk}"]')
        local.reason.return_value='The amount is INR 99999.99.'
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Unsupported model figures were withheld' in self.text('intelligenceFeedback'))
        self.assertIn('4,321.09',self.text('intelligenceAnswers')); self.assertIn('Currency not recorded',self.text('intelligenceAnswers'))
        self.assertNotIn('99999.99',self.text('intelligenceAnswers'))
        citation=service.evidence(owner,document.pk,records[0].pk)['citation_url']
        self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{citation}"]').is_displayed())
        cloud.assert_not_called()
        self.browser.execute_script("document.querySelector('#intelligenceAnswers > article:last-child').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('document-field-questions-reviewed-current-values')

    def test_financial_document_questions_stale_outage_retry_and_no_history(self):
        from selenium.webdriver.support.ui import Select
        from uuid import uuid4
        from apps.ml_engine.services.conversation_history import ConversationHistory
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        document,records,service,local=self.financial_document_question_fixture()
        # Synthetic consent only: document questions must remain page-only even for an opted-in owner.
        self.enterContext(override_settings(ALFRED_CONVERSATION_HISTORY_AUTHORIZED=True))
        history=ConversationHistory(MemoryStore(settings.ALFRED_MEMORY_DIR)); owner=self.scenario['user']
        history.configure(owner,enabled=True,consent=True,days=1); saved=history.create(owner,'Synthetic retained empty conversation')
        self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_document&record_type=investment&document_id={document.pk}')
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(self.text('conversationHistoryStatus'),'On · local only')
        self.assertIn('never saved',self.text('conversationHistoryCurrent'))
        self.memory_click('#conversationHistoryPanel > summary')
        self.memory_click('#conversationHistoryList li button:first-child')
        self.wait.until(lambda _: 'Historical hypotheses only' in self.text('conversationHistoryFeedback'))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceScope').is_enabled())
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{records[0].pk}"]').is_enabled())
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('general')
        question=dict(query='Synthetic competing history turn',scope='general',document_id=None); identity=uuid4().hex
        generation,_=history.prepare(owner,saved['id'],0,identity,question)
        history.append(owner,saved['id'],0,identity,question,dict(answer='Synthetic saved competing hypothesis',
            provider='ollama',classification='ai_generated_hypothesis',financial_authority=False),generation)
        draft=self.browser.find_element(self.By.ID,'intelligenceQuery'); draft.send_keys('Explain selected records')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Reopen this conversation' in self.text('intelligenceFeedback'))
        local.reason.assert_not_called()
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceScope').is_enabled())
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('financial_document')
        self.wait.until(lambda _: '7 linked records' in self.text('intelligenceSourcesStatus'))
        self.assertIn('never saved',self.text('conversationHistoryCurrent'))
        self.memory_click(f'#intelligenceSourceItems input[value="{records[0].pk}"]')
        local.reason.side_effect=EmbeddingUnavailable('SYNTHETIC-PRIVATE-OCR C:/private/source.pdf')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'AI unavailable' in self.text('intelligenceLocalStatus'))
        self.assertEqual(draft.get_property('value'),'Explain selected records')
        self.assertIn('1/3 selected',self.text('intelligenceSourcesStatus'))
        self.assertNotIn('SYNTHETIC-PRIVATE-OCR',self.text('intelligenceFeedback'))
        detail=service.evidence(owner,document.pk,records[0].pk)
        service.review(owner,document.pk,records[0].pk,revision=detail['revision'],fields=list(service.FIELDS),confirm=True,revoke=True)
        local.reason.side_effect=None; local.reason.reset_mock()
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Refresh the source list' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(draft.get_property('value'),'Explain selected records')
        self.assertEqual(self.text('intelligenceAnswers'),''); local.reason.assert_not_called()
        self.capture('document-questions-stale-draft')
        records[1].current_value='321.09'; records[1].save()
        detail=service.evidence(owner,document.pk,records[1].pk)
        service.review(owner,document.pk,records[1].pk,revision=detail['revision'],fields=['current_value'],confirm=True)
        self.memory_click('#intelligenceSourcesRefresh')
        self.wait.until(lambda _: '0/3 selected' in self.text('intelligenceSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{records[0].pk}"]').is_enabled())
        self.memory_click(f'#intelligenceSourceItems input[value="{records[1].pk}"]')
        started=threading.Event(); finish=threading.Event(); self.addCleanup(finish.set)
        def delayed_answer(*args,**kwargs):
            started.set()
            if not self.wait_outside_turn(finish, 10): raise RuntimeError('Synthetic delayed-answer test did not release the model')
            return 'Synthetic current reviewed-field hypothesis'
        local.reason.side_effect=delayed_answer
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: started.is_set())
        self.assertFalse(self.browser.find_element(self.By.ID,'intelligenceScope').is_enabled())
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{records[1].pk}"]').is_enabled())
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceScope').get_property('value'),'financial_document')
        finish.set()
        self.wait.until(lambda _: '321.09' in self.text('intelligenceAnswers'))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceScope').is_enabled())
        self.assertNotIn('120.05',self.text('intelligenceAnswers')); self.assertEqual(draft.get_property('value'),'')
        self.assertEqual(len(history.list(owner)),1); self.assertEqual(history.get(owner,saved['id'])['revision'],1)
        self.assertEqual([turn['query'] for turn in history.get(owner,saved['id'])['turns']],['Synthetic competing history turn'])
        self.assertEqual(MemoryStore(settings.ALFRED_MEMORY_DIR).list_memories(owner),[])

    def test_financial_sources_page_selection_limit_exact_citations_mobile_and_privacy(self):
        row,documents,service,local=self.financial_source_selection_fixture('investment')
        self.assertIn('Eligible fields only: invested amount, monthly sip, current value',self.text('intelligenceSourceItems'))
        self.assertIn('Full-document Q&A is unsupported',self.text('intelligenceSourceItems'))
        for document in documents[:4]: self.memory_click(f'#intelligenceSourceItems input[value="{document.pk}"]')
        self.memory_click('#intelligenceSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('intelligenceSourcesStatus'))
        self.memory_click(f'#intelligenceSourceItems input[value="{documents[-1].pk}"]')
        self.memory_click(f'#intelligenceSourceItems input[value="{documents[-2].pk}"]')
        self.assertIn('Five-source limit',self.text('intelligenceSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{documents[-2].pk}"]').is_selected())
        self.memory_click('#intelligenceSourcesPrevious')
        self.wait.until(lambda _: 'Page 1' in self.text('intelligenceSourcesStatus'))
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{documents[0].pk}"]').is_selected())
        for document in documents[1:4]: self.memory_click(f'#intelligenceSourceItems input[value="{document.pk}"]')
        self.assertIn('2/5 selected',self.text('intelligenceSourcesStatus'))
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: f'canonical-investment-{row.pk}' in self.text('intelligenceAnswers'))
        self.assertIn('2,345.67 · Currency not recorded',self.text('intelligenceAnswers'))
        for document in (documents[0],documents[-1]):
            url=service.evidence(self.scenario['user'],document.pk,row.pk)['citation_url']
            self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{url}"]').is_displayed())
        self.assertNotIn('Synthetic investment source 2.pdf',self.text('intelligenceAnswers'))
        self.assertNotIn('Synthetic investment source',json.dumps(local.reason.call_args.args[0]))
        self.browser.execute_script("document.querySelector('#intelligenceSources').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('financial-source-picker-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#intelligenceSources').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('financial-source-picker-mobile')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('intelligenceSourceItems'),''); self.assertEqual(self.text('intelligenceSourcesSelected'),'')
        self.assertEqual(self.text('intelligenceAnswers'),'')

    def document_metadata_filter_fixture(self):
        from datetime import datetime,timezone
        from selenium.webdriver.support.ui import Select
        row,documents,service,local=self.financial_source_selection_fixture('investment')
        owner=self.scenario['user']
        for index,document in enumerate(documents):
            stamp=datetime(2026,10,20 if index<6 else 21,0 if index==0 else 23,0 if index==0 else 59,0 if index==0 else 59,
                0 if index==0 else 999999,tzinfo=timezone.utc)
            filename='Synthetic report.pdf' if index else 'Synthetic <img src=x onerror="window.filterLeak=true"> report.pdf'
            type(document).objects.filter(pk=document.pk).update(file_name=filename,created_at=stamp)
            detail=service.evidence(owner,document.pk,row.pk)
            service.review(owner,document.pk,row.pk,revision=detail['revision'],fields=list(service.FIELDS),confirm=True)
        other=get_user_model().objects.create_user(username='synthetic-metadata-foreign')
        type(documents[0]).objects.create(user=other,file_name='Synthetic report.pdf')
        self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentSourcesKind').is_enabled())
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: '7 supported entries' in self.text('documentSourcesStatus'))
        self.browser.find_element(self.By.ID,'documentSourcesName').send_keys('report')
        self.browser.execute_script("document.getElementById('documentSourcesFrom').value='2026-10-20';document.getElementById('documentSourcesTo').value='2026-10-20';")
        self.memory_click('#documentSourcesApply')
        self.wait.until(lambda _: '6 supported entries' in self.text('documentSourcesStatus'))
        return row,documents,service,local

    def test_document_metadata_filters_pages_names_dates_and_privacy(self):
        row,documents,service,local=self.document_metadata_filter_fixture()
        self.assertIn('filters applied',self.text('documentSourcesStatus'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentSourcesItems article')),5)
        self.assertFalse(self.browser.execute_script('return Boolean(window.filterLeak)'))
        draft=self.browser.find_element(self.By.ID,'documentChatGPTRawText'); draft.send_keys('SYNTHETIC unsent upload draft')
        self.browser.execute_script('''
            window.documentFilterRequests=[];const original=window.fetch;
            window.fetch=function(input,options){const url=typeof input==='string'?input:input.url;
                if(url.includes('/api/ai/financial-documents/'))window.documentFilterRequests.push({url,method:options?.method||'GET'});
                return original.apply(this,arguments);};
        ''')
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('documentSourcesStatus'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentSourcesItems article')),1)
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,f'#documentSourcesItems button[data-document-id="{documents[5].pk}"]').is_displayed())
        self.memory_click('#documentSourcesPrevious')
        self.wait.until(lambda _: 'Page 1' in self.text('documentSourcesStatus'))
        self.browser.execute_script("document.getElementById('documentSourcesFilters').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('document-filters-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.getElementById('documentSourcesFilters').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('document-filters-mobile')
        name=self.browser.find_element(self.By.ID,'documentSourcesName'); name.clear(); name.send_keys('absent')
        self.memory_click('#documentSourcesApply')
        self.wait.until(lambda _: '0 supported entries' in self.text('documentSourcesStatus'))
        self.assertIn('No documents match',self.text('documentSourcesItems'))
        self.assertFalse(self.browser.find_element(self.By.ID,'documentSourcesNext').is_enabled())
        self.assertEqual(draft.get_property('value'),'SYNTHETIC unsent upload draft')
        self.browser.execute_script("document.getElementById('documentSourcesFrom').value='2026-10-21';")
        self.memory_click('#documentSourcesApply')
        self.wait.until(lambda _: 'Sources unavailable or changed' in self.text('documentSourcesStatus'))
        self.assertEqual(name.get_property('value'),'absent')
        self.assertEqual(self.browser.find_element(self.By.ID,'documentSourcesFrom').get_property('value'),'2026-10-21')
        requests=self.browser.execute_script('return window.documentFilterRequests')
        self.assertTrue(requests); self.assertTrue(all(item['method']=='POST' and '?' not in item['url'] for item in requests))
        self.assertEqual(self.browser.current_url.split('#tab-')[0],self.live_server_url+'/documents/')  # no filter in the URL; the open tab may be
        self.memory_click('#documentSourcesClear')
        self.wait.until(lambda _: '7 supported entries' in self.text('documentSourcesStatus'))
        for identity in ('documentSourcesName','documentSourcesFrom','documentSourcesTo'):
            self.assertEqual(self.browser.find_element(self.By.ID,identity).get_property('value'),'')
        name.send_keys('SYNTHETIC-PRIVATE-DRAFT')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        for identity in ('documentSourcesName','documentSourcesFrom','documentSourcesTo'):
            self.assertEqual(self.browser.find_element(self.By.ID,identity).get_property('value'),'')
        self.assertEqual(self.text('documentSourcesItems'),''); self.assertEqual(self.text('documentSourcesStatus'),'')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: '7 supported entries' in self.text('documentSourcesStatus'))
        self.assertEqual(name.get_property('value'),''); local.reason.assert_not_called()

    def test_document_filters_stale_refresh_and_reviewed_question_selection(self):
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        row,documents,service,local=self.document_metadata_filter_fixture(); owner=self.scenario['user']
        cloud=self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reasoning_provider'))
        before=resolve_canonical_financial_baseline(owner,fresh=True)['decimal_amounts']
        type(documents[0]).objects.filter(pk=documents[5].pk).update(file_name='Synthetic report revised.pdf')
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Sources unavailable or changed' in self.text('documentSourcesStatus'))
        self.assertEqual(self.text('documentSourcesItems'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'documentSourcesName').get_property('value'),'report')
        self.memory_click('#documentSourcesRefresh')
        self.wait.until(lambda _: '6 supported entries' in self.text('documentSourcesStatus'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{documents[0].pk}"]')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.ID,'documentSourcesName').is_enabled())
        self.memory_click('#documentSourcesDocuments')
        self.wait.until(lambda _: '6 supported entries' in self.text('documentSourcesStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'documentSourcesName').get_property('value'),'report')
        self.memory_click(f'#documentSourcesItems button[data-document-id="{documents[0].pk}"]')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus'))
        self.memory_click('#documentSourcesItems a[href*="scope=financial_document"]')
        self.wait.until(lambda _: '1 linked records' in self.text('intelligenceSourcesStatus'))
        self.memory_click(f'#intelligenceSourceItems input[value="{row.pk}"]')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain selected records')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: '2,345.67' in self.text('intelligenceAnswers'))
        citation=service.evidence(owner,documents[0].pk,row.pk)['citation_url']
        self.assertTrue(self.source_link(f'#intelligenceAnswers a[href="{citation}"]').is_displayed())
        self.assertIn('Currency not recorded',self.text('intelligenceAnswers'))
        self.assertNotIn('filterLeak',json.dumps(local.reason.call_args.args[0]))
        detail=service.evidence(owner,documents[0].pk,row.pk)
        service.review(owner,documents[0].pk,row.pk,revision=detail['revision'],fields=list(service.FIELDS),confirm=True,revoke=True)
        local.reason.reset_mock()
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain selected records')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Selected evidence changed' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Explain selected records')
        local.reason.assert_not_called(); cloud.assert_not_called()
        self.assertEqual(resolve_canonical_financial_baseline(owner,fresh=True)['decimal_amounts'],before)

    def test_selected_document_extraction_search_privacy_staleness_and_mobile(self):
        from selenium.webdriver.support.ui import Select
        from apps.ml_engine.services.document_knowledge import LIMITATION
        row,documents,service,local=self.financial_source_selection_fixture('investment')
        document=documents[0]
        document.extracted_text='Synthetic exit load applies for thirty days. <img src=x onerror="window.knowledgeLeak=true"> Original value 100.00.'
        document.save()
        before=list(type(row).objects.order_by('pk').values())
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus'))
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#documentSourcesItems button[data-document-id="{document.pk}"]'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentKnowledgeQuery').is_displayed())
        query=self.browser.find_element(self.By.ID,'documentKnowledgeQuery'); query.send_keys('exit load')
        self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: '1 extraction excerpt' in self.text('documentKnowledgeStatus'))
        self.wait.until(lambda _: document.extracted_text in self.text('documentKnowledgeResults'))
        self.assertIn(LIMITATION,self.text('documentKnowledgeResults'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.knowledgeLeak)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentKnowledgeResults img'))
        link=self.browser.find_element(self.By.CSS_SELECTOR,'#documentKnowledgeResults a')
        self.assertIn('/media/',link.get_attribute('href'))
        self.assertFalse(self.browser.execute_script("return performance.getEntriesByType('resource').some(e => /[?&]query=/.test(e.name))"))
        self.browser.execute_script("document.getElementById('documentKnowledgeForm').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('document-extraction-search-desktop')
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('documentKnowledgeForm').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('document-extraction-search-mobile')
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        query.clear(); query.send_keys('missing keywords')
        self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: 'does not prove' in self.text('documentKnowledgeStatus'))
        self.assertNotIn(document.extracted_text,self.text('documentKnowledgeResults'))
        document.extracted_text='Changed retained extraction'; document.save()
        query.clear(); query.send_keys('exit load')
        self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: 'Selected extraction changed' in self.text('documentKnowledgeStatus'))
        self.assertEqual(self.text('documentKnowledgeResults'),'')
        self.assertEqual(query.get_property('value'),'exit load')
        self.memory_click('#documentSourcesRefresh')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus') and self.browser.find_element(self.By.ID,'documentKnowledgeQuery').is_displayed())
        self.assertEqual(query.get_property('value'),'')
        self.memory_click('#documentSourcesDocuments')
        self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus'))
        self.assertFalse(query.is_displayed())
        self.assertEqual(list(type(row).objects.order_by('pk').values()),before)
        local.reason.assert_not_called()
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('documentKnowledgeResults'),'')

    def test_document_hub_idle_refresh_preserves_request_budget(self):
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus') and self.active_requests==0)
        count="return performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/expenses/uploads/')).length;"
        before=self.browser.execute_script(count)
        self.assertGreaterEqual(before,1)
        self.browser.execute_async_script('setTimeout(arguments[0],12000);')
        self.assertEqual(self.browser.execute_script(count),before)
        status=self.browser.execute_async_script("fetch('/api/ai/financial-documents/expense/').then(r=>arguments[0](r.status));")
        self.assertEqual(status,200)

    def test_changed_retrieval_source_blocks_frozen_holdout_before_model(self):
        from apps.ml_engine.services.retrieval_holdout import availability
        from apps.ml_engine.services.retrieval_quality import MODELS
        self.enterContext(override_settings(ALFRED_SYNTHETIC_QUALITY_ENABLED=True))
        self.memory_evaluation_fixture()
        self.assertFalse(availability())
        option=self.browser.find_element(self.By.CSS_SELECTOR,'#memoryComparisonSuite option[value="held_out"]')
        self.assertFalse(option.is_enabled())
        self.assertIn('blocked: frozen policy unavailable',option.text)
        with patch('apps.ml_engine.services.retrieval_quality.OllamaEmbeddings') as model:
            result=self.memory_post('learning',dict(action='compare',baseline_model=MODELS[0],candidate_model=MODELS[1],suite='held_out'))
        self.assertEqual(result['status'],400); model.assert_not_called()
        self.assertNotIn('persistent_memory',str(result))

    def test_private_document_whole_extraction_context_limits_retry_and_invalidation(self):
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.models import BankAccount
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-whole-context-browser-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=root/'vault'))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(select=Mock(return_value='{"state":"conflict","evidence":[0,1]}'))
        self.enterContext(patch('apps.ml_engine.services.document_questions.DocumentQuestionReasoner', return_value=local))
        corpus = DocumentCorpus(MemoryStore(root/'vault', embedder=SyntheticEmbeddings()))
        owner = self.scenario['user']
        text = 'Exit load applies for thirty days. ' + 'Administrative context only. ' * 24 + '\nException: the period is ninety days. <img src=x onerror="window.fullContextLeak=true">'
        small = corpus.upload(owner, SimpleUploadedFile('Synthetic <img src=x>.txt', text.encode()), consent=True, days=1)['document']
        large = corpus.upload(owner, SimpleUploadedFile('Synthetic long context.txt', b'Administrative text. ' * 300), consent=True, days=1)['document']
        foreign = get_user_model().objects.create_user(username='whole-context-foreign')
        corpus.upload(foreign, SimpleUploadedFile('FOREIGN-PRIVATE-CONTEXT.txt', b'Foreign private text.'), consent=True, days=1)
        financial_models = (Expense, BankAccount, Investment, Loan)
        before = [list(model.objects.values()) for model in financial_models]
        self.login(); self.browser.get(self.live_server_url + '/documents/')
        question = self.browser.find_element(self.By.ID, 'documentCorpusQuestion')
        question.send_keys('For how long does the exit load apply?')
        mode = self.browser.find_element(self.By.ID, 'documentCorpusContextMode')
        Select(mode).select_by_value('full_extraction')
        self.memory_click('#documentCorpusAsk')
        # Whole-extraction reads named documents only; keyword questions may search every copy.
        self.assertIn('Select the documents to read in full', self.text('documentCorpusStatus'))
        local.select.assert_not_called()
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'list refreshed' in self.text('documentCorpusStatus'))
        self.assertNotIn('FOREIGN-PRIVATE', self.text('documentCorpusList'))
        self.memory_click(f'#documentCorpusList input[value="{small["id"]}"]')
        self.browser.execute_script("""
            window.__wholeOriginalFetch=Alfred.fetchJSON;
            Alfred.fetchJSON=(...args)=>window.__wholeOriginalFetch(...args).then(value=>
                String(args[0]).endsWith('/question/') ? new Promise(resolve=>{
                    window.__releaseWholeContext=()=>resolve(value);
                }) : value);
        """)
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.__releaseWholeContext)'))
        self.assertFalse(mode.is_enabled())
        self.browser.execute_script('Alfred.fetchJSON=window.__wholeOriginalFetch;window.__releaseWholeContext();')
        self.wait.until(lambda _: 'may conflict' in self.text('documentCorpusStatus'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'})")
        self.wait.until(lambda _: 'ninety days' in self.text('documentCorpusResults'))
        self.assertIn('ninety days', self.text('documentCorpusResults'))
        self.assertIn('All selected retained extracted text was supplied', self.text('documentCorpusResults'))
        self.assertIn('Original SHA-256', self.text('documentCorpusResults'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, '#documentCorpusResults img'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.fullContextLeak)'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('whole-extraction-conflict-desktop')
        self.browser.set_window_size(390, 844)
        self.browser.execute_script("document.getElementById('documentCorpusContextMode').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth + 1'))
        self.capture('whole-extraction-mode-narrow')
        Select(mode).select_by_value('keywords')
        self.assertEqual(self.text('documentCorpusResults'), '')
        query = self.browser.find_element(self.By.ID, 'documentCorpusQuery'); query.send_keys('exit load')
        local.select.return_value = '{"state":"evidence","evidence":[0]}'
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'selected these exact' in self.text('documentCorpusStatus'))
        self.assertNotIn('ninety days', self.text('documentCorpusResults'))
        Select(mode).select_by_value('full_extraction')
        self.assertEqual(self.text('documentCorpusResults'), '')
        self.memory_click(f'#documentCorpusList input[value="{small["id"]}"]')
        self.memory_click(f'#documentCorpusList input[value="{large["id"]}"]')
        calls = local.select.call_count
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'No partial context' in self.text('documentCorpusStatus'))
        self.assertEqual(local.select.call_count, calls)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, '#documentCorpusResults article'))
        self.memory_click(f'#documentCorpusList input[value="{large["id"]}"]')
        self.memory_click(f'#documentCorpusList input[value="{small["id"]}"]')
        local.select.side_effect = EmbeddingUnavailable('Synthetic local outage')
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'local model is unavailable' in self.text('documentCorpusStatus'))
        self.assertEqual(self.text('documentCorpusResults'), '')
        self.assertEqual(question.get_attribute('value'), 'For how long does the exit load apply?')
        local.select.side_effect = None
        local.select.return_value = '{"state":"conflict","evidence":[0,1]}'
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'may conflict' in self.text('documentCorpusStatus'))
        def revoke(*args, **kwargs):
            corpus.delete(owner, small['id'])
            return '{"state":"conflict","evidence":[0,1]}'
        local.select.side_effect = revoke
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'sources changed' in self.text('documentCorpusStatus'))
        self.assertEqual(self.text('documentCorpusResults'), '')
        self.assertEqual(before, [list(model.objects.values()) for model in financial_models])
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(question.get_property('value'), '')
        self.assertEqual(mode.get_property('value'), 'keywords')

    def test_private_document_questions_selection_conflict_abstention_and_stale_sources(self):
        from unittest.mock import Mock
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-document-question-browser-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=root/'vault'))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        local=Mock(select=Mock(return_value='{"state":"evidence","evidence":[0]}'))
        self.enterContext(patch('apps.ml_engine.services.document_questions.DocumentQuestionReasoner',return_value=local))
        corpus=DocumentCorpus(MemoryStore(root/'vault',embedder=SyntheticEmbeddings())); owner=self.scenario['user']
        sources=[corpus.upload(owner,SimpleUploadedFile(name,text),consent=True,days=1)['document'] for name,text in (
            ('Synthetic thirty-day policy.txt',b'Exit load applies for thirty days. <img src=x onerror="window.questionLeak=true">'),
            ('Synthetic ninety-day policy.txt',b'Exit load applies for ninety days. No guaranteed returns.'))]
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusAsk').is_enabled())
        query=self.browser.find_element(self.By.ID,'documentCorpusQuery'); query.send_keys('exit load')
        question=self.browser.find_element(self.By.ID,'documentCorpusQuestion'); question.send_keys('For how long does the exit load apply?')
        # Owner decision 2026-11-12: with nothing selected, the question uses passages from every retained copy.
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'selected these exact unverified excerpts' in self.text('documentCorpusStatus'))
        self.assertEqual(local.select.call_count,1)
        self.assertEqual({passage['document'] for passage in local.select.call_args.args[0]['passages']},{0,1})
        self.assertFalse(self.browser.execute_script('return Boolean(window.questionLeak)'))
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'list refreshed' in self.text('documentCorpusStatus'))
        self.memory_click(f'#documentCorpusList input[value="{sources[0]["id"]}"]')
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'selected these exact unverified excerpts' in self.text('documentCorpusStatus'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.wait.until(lambda _: 'thirty days' in self.text('documentCorpusResults'))
        self.assertIn('thirty days',self.text('documentCorpusResults'))
        self.assertIn('Original SHA-256',self.text('documentCorpusResults'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.questionLeak)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusResults img'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.capture('document-question-extractive-desktop')
        query.clear(); query.send_keys('missing keywords')
        self.assertEqual(self.text('documentCorpusResults'),'')
        calls=local.select.call_count; self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'do not establish an answer' in self.text('documentCorpusStatus'))
        self.assertEqual(local.select.call_count,calls)
        query.clear(); query.send_keys('exit load')
        self.memory_click(f'#documentCorpusList input[value="{sources[1]["id"]}"]')
        local.select.return_value='{"state":"conflict","evidence":[0,1]}'
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'may conflict' in self.text('documentCorpusStatus'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.wait.until(lambda _: 'thirty days' in self.text('documentCorpusResults'))
        self.assertIn('thirty days',self.text('documentCorpusResults')); self.assertIn('ninety days',self.text('documentCorpusResults'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.getElementById('documentCorpusStatus').scrollIntoView({block:'start',behavior:'instant'});")
        self.assertEqual(self.browser.execute_script('return innerWidth'),390)
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
        self.capture('document-question-conflict-390px')
        local.select.return_value='{"state":"evidence","evidence":[999]}'
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'No answer was accepted' in self.text('documentCorpusStatus'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusResults article'))
        self.assertNotIn('thirty days',self.text('documentCorpusResults'))
        self.assertNotIn('ninety days',self.text('documentCorpusResults'))
        def revoke(*args,**kwargs):
            corpus.delete(owner,sources[0]['id'])
            return '{"state":"conflict","evidence":[0,1]}'
        local.select.side_effect=revoke
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'sources changed' in self.text('documentCorpusStatus'))
        self.assertEqual(self.text('documentCorpusResults'),'')
        self.assertEqual(question.get_property('value'),'For how long does the exit load apply?')
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'list refreshed' in self.text('documentCorpusStatus'))
        local.select.side_effect=EmbeddingUnavailable('synthetic offline')
        self.memory_click('#documentCorpusAsk')
        self.wait.until(lambda _: 'local model is unavailable' in self.text('documentCorpusStatus'))
        self.assertEqual(self.text('documentCorpusResults'),'')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(question.get_property('value'),'')

    def test_initial_catalog_response_does_not_cancel_independent_private_vault_requests(self):
        from threading import Event
        from selenium.webdriver.support.ui import Select
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.investments.models import Investment, InvestmentImportDocument
        from apps.ml_engine.api.document_corpus import DocumentCorpusAPI, DocumentCorpusUploadAPI
        from apps.ml_engine.api.financial_evidence import DocumentRecordPageAPI
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-catalog-vault-race-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=root/'vault'))
        text_file = root/'Synthetic race policy.txt'; text_file.write_text('Synthetic private evidence only.',encoding='utf-8')
        row = Investment.objects.create(user=self.scenario['user'],asset_type='equity',asset_name='Synthetic context only',
            invested_amount='1.00',current_value='1.00')
        document = InvestmentImportDocument.objects.create(user=self.scenario['user'],file_name='Synthetic context.pdf',
            uploaded_file=SimpleUploadedFile('synthetic.pdf',b'%PDF-SYNTHETIC-CONTEXT'),parser_status='parsed')
        document.linked_investments.add(row)
        catalog_ready, vault_ready, release_catalog, release_vault = (Event() for _ in range(4))
        original_catalog, original_list, original_upload = DocumentRecordPageAPI.get, DocumentCorpusAPI.get, DocumentCorpusUploadAPI.post
        def catalog_response(view, *args, **kwargs):
            response = original_catalog(view,*args,**kwargs)
            catalog_ready.set(); self.wait_outside_turn(release_catalog, 20)
            return response
        def vault_response(original):
            def delayed(view, *args, **kwargs):
                response = original(view,*args,**kwargs)
                vault_ready.set(); self.wait_outside_turn(release_vault, 20)
                return response
            return delayed
        self.enterContext(patch.object(DocumentRecordPageAPI,'get',catalog_response))
        self.enterContext(patch.object(DocumentCorpusAPI,'get',vault_response(original_list)))
        self.enterContext(patch.object(DocumentCorpusUploadAPI,'post',vault_response(original_upload)))
        self.addCleanup(release_catalog.set); self.addCleanup(release_vault.set)
        self.login()
        for mode in ('list','upload'):
            with self.subTest(mode=mode):
                for gate in (catalog_ready,vault_ready,release_catalog,release_vault): gate.clear()
                try:
                    self.browser.get(self.live_server_url+'/documents/')
                    self.wait.until(lambda _: catalog_ready.is_set())
                    self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusRefresh').is_enabled())
                    if mode == 'list':
                        self.memory_click('#documentCorpusRefresh')
                    else:
                        self.browser.find_element(self.By.ID,'documentCorpusFile').send_keys(str(text_file))
                        self.memory_click('#documentCorpusUploadConsent'); self.memory_click('#documentCorpusUpload button')
                    self.wait.until(lambda _: vault_ready.is_set())
                    release_catalog.set()
                    self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus'))
                    self.assertIn('Checking private document knowledge', self.text('documentCorpusStatus'))
                    self.assertFalse(self.browser.find_element(self.By.ID,'documentCorpusRefresh').is_enabled())
                    release_vault.set()
                    expected = 'list refreshed' if mode == 'list' else 'Original and searchable extraction stored encrypted'
                    self.wait.until(lambda _: expected in self.text('documentCorpusStatus'))
                    if mode == 'upload': self.assertIn(text_file.name,self.text('documentCorpusList'))
                finally:
                    release_catalog.set(); release_vault.set()
                    self.wait.until(lambda _: self.active_requests == 0)
        self.memory_click('#documentCorpusList input')
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        source = f'#documentSourcesItems button[data-document-id="{document.pk}"]'
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,source))
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'#documentCorpusList input').is_selected())
        self.memory_click(source)
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'#documentCorpusList input').is_selected())

    def test_general_private_document_upload_pdf_text_and_owner_originals(self):
        from unittest.mock import Mock
        from tests.test_document_knowledge import text_pdf
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-general-corpus-browser-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=root/'vault'))
        embedder=Mock(embed=Mock(side_effect=AssertionError('No corpus inference')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=embedder))
        quote='Synthetic local policy. <img src=x onerror="window.generalCorpusLeak=true"> Review before relying.'
        text_file=root/'Synthetic local notes.txt'; text_file.write_text(quote,encoding='utf-8')
        pdf_file=root/'Synthetic general guide.pdf'; pdf_file.write_bytes(text_pdf())
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusFile').is_enabled())
        self.browser.find_element(self.By.ID,'documentCorpusFile').send_keys(str(text_file))
        self.memory_click('#documentCorpusUpload button')
        self.assertFalse(self.browser.execute_script("return performance.getEntriesByType('resource').some(e=>e.name.includes('/document-corpus/upload/'))"))
        self.memory_click('#documentCorpusUploadConsent'); self.memory_click('#documentCorpusUpload button')
        self.wait.until(lambda _: 'Original and searchable extraction stored encrypted' in self.text('documentCorpusStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'documentCorpusFile').get_property('value'),'')
        self.assertFalse(self.browser.find_element(self.By.ID,'documentCorpusUploadConsent').is_selected())
        corpus=DocumentCorpus(MemoryStore(root/'vault',embedder=SyntheticEmbeddings())); owner=self.scenario['user']
        source=corpus.list(owner)['documents'][0]
        original=self.browser.execute_async_script("fetch(arguments[0]).then(async r=>arguments[1]({status:r.status,text:await r.text(),cache:r.headers.get('Cache-Control'),type:r.headers.get('Content-Type'),disposition:r.headers.get('Content-Disposition'),sniff:r.headers.get('X-Content-Type-Options')}));",source['source_url'])
        self.assertEqual(original['status'],200); self.assertEqual(original['text'],quote)
        self.assertEqual(original['cache'],'no-store, private'); self.assertIn('attachment;',original['disposition'])
        self.assertIn('text/plain',original['type']); self.assertEqual(original['sniff'],'nosniff')
        self.memory_click('#documentCorpusList input')
        query=self.browser.find_element(self.By.ID,'documentCorpusQuery'); query.send_keys('local policy')
        self.memory_click('#documentCorpusSearch button')
        self.wait.until(lambda _: '1 unverified excerpt' in self.text('documentCorpusStatus'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.wait.until(lambda _: quote in self.text('documentCorpusResults'))
        self.assertIn(quote,self.text('documentCorpusResults'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.generalCorpusLeak)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusResults img'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.capture('general-private-corpus-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        contrast=r'''const e=document.querySelector('#documentCorpusSearch button');
            function light(c){const v=c.match(/[\d.]+/g).slice(0,3).map(Number).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2]}
            let p=e,bg; do {bg=getComputedStyle(p).backgroundColor;p=p.parentElement;}while(p && (bg==='rgba(0, 0, 0, 0)' || bg==='transparent'));
            const a=light(getComputedStyle(e).color),b=light(bg);return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);'''
        for theme in ('dark','light'):
            self.browser.execute_script("document.documentElement.dataset.theme=arguments[0]; document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});",theme)
            self.wait.until(lambda _: self.browser.execute_script(contrast)>=4.5)
            self.assertEqual(self.browser.execute_script('return innerWidth'),390)
            self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
            self.assertTrue(self.browser.execute_script("const e=document.querySelector('#documentCorpusResults article p');return e.scrollWidth<=e.clientWidth;"))
            self.capture('general-private-corpus-'+theme+'-390px')
        self.browser.refresh(); self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusRefresh').is_enabled())
        self.settle_page(); self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'list refreshed' in self.text('documentCorpusStatus'))
        self.wait.until(lambda _: 'Synthetic local notes.txt' in self.text('documentCorpusList'))
        self.browser.find_element(self.By.ID,'documentCorpusFile').send_keys(str(pdf_file))
        self.memory_click('#documentCorpusUploadConsent'); self.memory_click('#documentCorpusUpload button')
        self.wait.until(lambda _: 'Original and searchable extraction stored encrypted' in self.text('documentCorpusStatus'))
        for check in self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusList input'):
            self.memory_click(f'#documentCorpusList input[value="{check.get_property("value")}"]')
        query=self.browser.find_element(self.By.ID,'documentCorpusQuery'); query.send_keys('maintenance waiver')
        self.memory_click('#documentCorpusSearch button')
        self.wait.until(lambda _: '1 unverified excerpt' in self.text('documentCorpusStatus'))
        self.wait.until(lambda _: 'Annual maintenance waiver applies.' in self.text('documentCorpusResults'))
        self.assertIn('uploaded pdf text layer',self.text('documentCorpusResults'))
        pdf=next(item for item in corpus.list(owner)['documents'] if item['original_format']=='pdf')
        self.memory_click(f'#documentCorpusList article:has(input[value="{pdf["id"]}"]) button')
        self.wait.until(lambda _: 'Private copy removed' in self.text('documentCorpusStatus'))
        status=self.browser.execute_async_script('fetch(arguments[0]).then(r=>arguments[1](r.status));',pdf['source_url'])
        self.assertEqual(status,404); self.assertEqual(len(corpus.list(owner)['documents']),1)
        # DOC-07: a scanned PDF is read by local OCR in the background; the list shows it reading, then stored or refused
        import fitz
        from tests.test_document_knowledge import image_pdf
        scan_file=root/'Synthetic scan.pdf'; blank_file=root/'Synthetic blank scan.pdf'
        with fitz.open(stream=image_pdf(),filetype='pdf') as raster: scan_file.write_bytes(raster.tobytes(deflate=True))
        white=fitz.Pixmap(fitz.csRGB,fitz.IRect(0,0,50,50),0); white.clear_with(255)
        with fitz.open() as blank:
            blank.new_page().insert_image(fitz.Rect(0,0,200,200),pixmap=white); blank_file.write_bytes(blank.tobytes())
        for path in (scan_file,blank_file):
            self.browser.find_element(self.By.ID,'documentCorpusFile').send_keys(str(path))
            self.memory_click('#documentCorpusUploadConsent'); self.memory_click('#documentCorpusUpload button')
            self.wait.until(lambda _: 'being read on this PC in the background' in self.text('documentCorpusStatus'))
            self.wait.until(lambda _: path.name in self.text('documentCorpusList'))
        self.assertEqual(self.text('documentCorpusList').count('Reading the scan on this PC'),2)
        held={scan['document_name']:scan['id'] for scan in corpus.scans(owner)}
        self.assertEqual(corpus.read_scan(owner,held['Synthetic scan.pdf'])['state'],'done')  # what the worker does
        self.assertEqual(corpus.read_scan(owner,held['Synthetic blank scan.pdf'])['state'],'failed')
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'Could not read this scan: No readable text' in self.text('documentCorpusList'))
        self.assertNotIn('Reading the scan',self.text('documentCorpusList'))
        self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR,f'#documentCorpusList input[value="{held["Synthetic scan.pdf"]}"]'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light','dark'):
            self.browser.execute_script("document.documentElement.dataset.theme=arguments[0]; document.getElementById('documentCorpusList').scrollIntoView({block:'center',behavior:'instant'});",theme)
            audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document.getElementById('documentCorpusList'),{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(audit,[])
            self.capture('general-private-corpus-scan-'+theme)
        self.memory_click('#documentCorpusList button[aria-label="Remove scan Synthetic blank scan.pdf"]')
        self.wait.until(lambda _: 'Scan removed' in self.text('documentCorpusStatus'))
        self.assertEqual(corpus.scans(owner),[])
        embedder.embed.assert_not_called()

    def test_private_document_corpus_consent_reopen_citations_invalidation_and_reset(self):
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.investments.models import Investment, InvestmentImportDocument
        from apps.ml_engine.services.document_corpus import DocumentCorpus
        from apps.ml_engine.services.canonical_evidence import document_record_page
        from apps.ml_engine.services.persistent_memory import MemoryStore
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-corpus-browser-')))
        # Exercise ALFRED's private media view, not Django's public test-file handler.
        self.enterContext(patch('django.test.testcases._MediaFilesHandler._should_handle',return_value=False))
        self.enterContext(override_settings(MEDIA_ROOT=root/'media',ALFRED_MEMORY_DIR=root/'vault'))
        embedder=Mock(embed=Mock(side_effect=AssertionError('No model for private corpus')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=embedder))
        owner=self.scenario['user']
        row=Investment.objects.create(user=owner,asset_type='equity',asset_name='Synthetic corpus holding',
            invested_amount='100.01',current_value='120.05',monthly_sip='1.00')
        quote='Synthetic exit load applies. <img src=x onerror="window.corpusLeak=true"> No guaranteed returns.'
        document=InvestmentImportDocument.objects.create(user=owner,file_name='Synthetic corpus prospectus.pdf',
            uploaded_file=SimpleUploadedFile('synthetic.pdf',b'%PDF synthetic corpus source'),parser_status='parsed',extracted_text=quote)
        document.linked_investments.add(row)
        before=list(Investment.objects.order_by('pk').values())
        store=MemoryStore(root/'vault',embedder=SyntheticEmbeddings()); corpus=DocumentCorpus(store)
        foreign=get_user_model().objects.create_user('synthetic-corpus-foreign')
        other=InvestmentImportDocument.objects.create(user=foreign,file_name='Foreign private prospectus.pdf',
            uploaded_file=SimpleUploadedFile('foreign.pdf',b'%PDF synthetic foreign source'),parser_status='parsed',extracted_text='FOREIGN-CORPUS-SECRET exit load')
        foreign_id=corpus.ingest(foreign,'investment',other.pk,consent=True,days=1,
            catalog_token=document_record_page(foreign,'investment',other.pk)['catalog_token'])['document']['id']
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentSourcesKind').is_enabled())
        self.assertFalse(self.browser.execute_script("return performance.getEntriesByType('resource').some(e=>e.name.includes('/document-corpus/'))"))
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#documentSourcesItems button[data-document-id="{document.pk}"]'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusConsent').is_displayed())
        self.assertFalse(self.browser.find_element(self.By.ID,'documentCorpusStore').is_enabled())
        self.memory_click('#documentCorpusConsent'); self.memory_click('#documentCorpusStore')
        self.wait.until(lambda _: 'Encrypted copy stored' in self.text('documentCorpusStatus'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusList input:checked'))
        self.browser.refresh(); self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusRefresh').is_enabled())
        self.settle_page(); self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'list refreshed' in self.text('documentCorpusStatus'))
        self.assertNotIn('Foreign private',self.text('documentCorpusList'))
        self.memory_click('#documentCorpusList input')
        query=self.browser.find_element(self.By.ID,'documentCorpusQuery'); query.send_keys('exit load')
        self.memory_click('#documentCorpusSearch button')
        self.wait.until(lambda _: '1 unverified excerpt' in self.text('documentCorpusStatus'))
        self.wait.until(lambda _: quote in self.text('documentCorpusResults'))
        self.assertIn('Original SHA-256',self.text('documentCorpusResults'))
        self.assertIn('Extracted characters 0',self.text('documentCorpusResults'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.corpusLeak)'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentCorpusResults img'))
        link=self.browser.find_element(self.By.CSS_SELECTOR,'#documentCorpusResults a').get_attribute('href')
        checked=self.browser.execute_async_script("fetch(arguments[0]).then(r=>arguments[1]({status:r.status,cache:r.headers.get('Cache-Control')}));",link)
        self.assertEqual(checked,{'status':200,'cache':'private, no-store'})
        rejected=self.browser.execute_async_script("Alfred.fetchJSON('/api/ai/document-corpus/search/',{method:'POST',body:JSON.stringify({ids:[arguments[0]],query:'exit load'})}).then(arguments[1]).catch(e=>arguments[1]({status:e.status}));",foreign_id)
        self.assertEqual(rejected,{'status':409})
        self.assertNotIn('FOREIGN-CORPUS-SECRET',self.browser.page_source)
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.capture('private-corpus-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertEqual(self.browser.execute_script('return innerWidth'),390)
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
        self.browser.execute_script("document.getElementById('documentCorpusResults').scrollIntoView({block:'center',behavior:'instant'});")
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('documentCorpusResults').getBoundingClientRect().top<innerHeight;"))
        self.capture('private-corpus-390px')
        preserved=store.key_file.with_suffix('.preserved'); store.key_file.rename(preserved)
        try:
            self.memory_click('#documentCorpusSearch button')
            self.wait.until(lambda _: 'unavailable' in self.text('documentCorpusStatus'))
            self.assertEqual(self.text('documentCorpusResults'),'')
            self.assertEqual(query.get_property('value'),'exit load')
            self.assertFalse(store.key_file.exists())
        finally:
            preserved.rename(store.key_file)
        document.extracted_text='Corrected extraction'; document.save()
        self.memory_click('#documentCorpusSearch button')
        self.wait.until(lambda _: 'sources changed' in self.text('documentCorpusStatus'))
        self.assertEqual(self.text('documentCorpusResults'),'')
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'No current private document copies' in self.text('documentCorpusList'))
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#documentSourcesItems button[data-document-id="{document.pk}"]'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentCorpusConsent').is_displayed())
        self.memory_click('#documentCorpusConsent'); self.memory_click('#documentCorpusStore')
        self.wait.until(lambda _: 'Encrypted copy stored' in self.text('documentCorpusStatus'))
        self.memory_click('#documentCorpusList button')
        self.wait.until(lambda _: 'Private copy removed' in self.text('documentCorpusStatus'))
        self.assertEqual(corpus.list(owner)['documents'],[])
        self.memory_click('#documentCorpusStore')
        self.wait.until(lambda _: 'Encrypted copy stored' in self.text('documentCorpusStatus'))
        self.assertEqual(self.memory_post('reset',{'confirm':True})['status'],200)
        self.memory_click('#documentCorpusRefresh')
        self.wait.until(lambda _: 'No current private document copies' in self.text('documentCorpusList'))
        self.assertEqual(corpus.list(foreign)['documents'][0]['id'],foreign_id)
        self.assertEqual(list(Investment.objects.order_by('pk').values()),before)
        embedder.embed.assert_not_called()
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('documentCorpusResults'),''); self.assertEqual(self.text('documentCorpusList'),'')
        self.assertEqual(query.get_property('value'),'')

    def test_selected_bank_pdf_text_search_and_scanned_abstention(self):
        from tests.test_document_knowledge import text_pdf, image_pdf
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.expenses.models import StatementUpload
        owner=self.scenario['user']
        document=StatementUpload.objects.create(user=owner, bank_account_id=self.scenario['account']['id'],
            source='bank_statement',file_name='Synthetic searchable bank.pdf',parser_status='parsed',
            original_file=SimpleUploadedFile('synthetic.pdf',text_pdf()))
        before=list(Expense.objects.order_by('pk').values())
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,f'#documentSourcesItems button[data-document-id="{document.pk}"]'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentKnowledgeQuery').is_displayed())
        query=self.browser.find_element(self.By.ID,'documentKnowledgeQuery'); query.send_keys('maintenance waiver')
        self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: '1 extraction excerpt' in self.text('documentKnowledgeStatus'))
        # The new card fades in from opacity 0, and .text omits it until the first animation frame.
        results=self.wait.until(lambda _: text if 'Original PDF text layer' in (text:=self.text('documentKnowledgeResults')) else False)
        self.assertIn('Annual maintenance waiver applies.',results)
        self.browser.execute_script("document.getElementById('documentKnowledgeForm').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('bank-text-layer-search-desktop')
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('documentKnowledgeForm').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('bank-text-layer-search-mobile')
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        document.original_file.save('scanned.pdf',SimpleUploadedFile('scanned.pdf',image_pdf()))
        self.memory_click('#documentSourcesRefresh')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus') and query.is_displayed())
        query.send_keys('maintenance waiver'); self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: 'No searchable extraction' in self.text('documentKnowledgeStatus'))
        # textContent, because .text would also pass while a leaked card was still at opacity 0.
        self.assertNotIn('Annual maintenance waiver applies.',self.browser.find_element(self.By.ID,'documentKnowledgeResults').get_attribute('textContent'))
        self.assertEqual(list(Expense.objects.order_by('pk').values()),before)
        document.refresh_from_db(); self.assertEqual(document.extracted_payload,{})

    def test_document_center_owned_source_discovery_review_pages_and_stale_refresh(self):
        from selenium.webdriver.support.ui import Select
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.investments.models import InvestmentImportDocument
        row,documents,service,local=self.financial_source_selection_fixture('investment')
        owner=self.scenario['user']; document=documents[-1]
        document.file_name='Synthetic <img src=x onerror="window.discoveryLeak=true">.pdf'; document.save()
        linked=[row]
        for index in range(6):
            extra=type(row).objects.create(user=owner,asset_type='equity',asset_name=f'Synthetic discovery asset {index}',
                invested_amount='100.01',current_value='120.05',monthly_sip='1.00')
            document.linked_investments.add(extra); linked.append(extra)
        service.capture_import(document,linked)
        for current in linked:
            detail=service.evidence(owner,document.pk,current.pk)
            service.review(owner,document.pk,current.pk,revision=detail['revision'],fields=['current_value'],confirm=True)
        self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'documentSourcesKind').is_enabled())
        Select(self.browser.find_element(self.By.ID,'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: '7 supported entries' in self.text('documentSourcesStatus'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentSourcesItems article')),5)
        draft=self.browser.find_element(self.By.ID,'documentChatGPTRawText'); draft.send_keys('SYNTHETIC unsent upload draft')
        # Membership changes invalidate the old list instead of dropping a newly eligible document.
        added=InvestmentImportDocument.objects.create(user=owner,file_name='Synthetic added.pdf',parser_status='parsed',
            uploaded_file=SimpleUploadedFile('new.pdf',b'%PDF-SYNTHETIC-ADDED'))
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Sources unavailable or changed' in self.text('documentSourcesStatus'))
        self.assertEqual(self.text('documentSourcesItems'),'')
        self.assertEqual(draft.get_property('value'),'SYNTHETIC unsent upload draft')
        self.memory_click('#documentSourcesRefresh')
        self.wait.until(lambda _: '8 supported entries' in self.text('documentSourcesStatus'))
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('documentSourcesStatus'))
        self.assertIn('<img src=x onerror=',self.text('documentSourcesItems'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.discoveryLeak)'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: 'linked records' in self.text('documentSourcesStatus'))
        self.assertIn('7 supported entries',self.text('documentSourcesStatus'))
        self.assertIn('Eligible reviewed fields: reviewed fields only',self.text('documentSourcesItems'))
        self.assertIn('not retained',self.text('documentSourcesItems'))
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('documentSourcesStatus'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#documentSourcesItems article')),2)
        last=linked[-1]; detail=service.evidence(owner,document.pk,last.pk)
        service.review(owner,document.pk,last.pk,revision=detail['revision'],fields=['current_value'],confirm=True,revoke=True)
        self.memory_click('#documentSourcesRefresh')
        self.wait.until(lambda _: 'Page 1' in self.text('documentSourcesStatus'))
        self.memory_click('#documentSourcesNext')
        self.wait.until(lambda _: 'Not eligible: owner review required' in self.text('documentSourcesItems'))
        self.assertEqual(draft.get_property('value'),'SYNTHETIC unsent upload draft')
        self.browser.execute_script("document.getElementById('documentSourcesStatus').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('document-discovery-records-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),390)
        self.browser.execute_script("document.getElementById('documentSourcesTitle').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('document-discovery-records-mobile')
        citation=detail['citation_url']
        self.memory_click(f'#documentSourcesItems a[href="{citation}"]')
        self.wait.until(lambda _: 'needs_owner_review' in self.text('statementEvidence'))
        self.assertIn('120.05',self.text('statementEvidence'))
        self.capture('document-discovery-exact-review')
        local.reason.assert_not_called()
        self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus'))
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('documentSourcesItems'),''); self.assertEqual(self.text('documentSourcesStatus'),'')

    def test_financial_sources_stale_selection_refresh_and_exact_older_loan_citation(self):
        row,documents,service,local=self.financial_source_selection_fixture('loan')
        self.memory_click('#intelligenceSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('intelligenceSourcesStatus'))
        document=documents[-1]
        self.memory_click(f'#intelligenceSourceItems input[value="{document.pk}"]')
        detail=service.evidence(self.scenario['user'],document.pk,row.pk)
        service.review(self.scenario['user'],document.pk,row.pk,revision=detail['revision'],fields=list(service.FIELDS),confirm=True,revoke=True)
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Refresh the source list' in self.text('intelligenceSourcesStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Explain this record')
        self.assertEqual(self.text('intelligenceAnswers'),''); local.reason.assert_not_called()
        self.capture('financial-source-stale-draft')
        self.memory_click('#intelligenceSourcesRefresh')
        self.wait.until(lambda _: 'Page 1' in self.text('intelligenceSourcesStatus'))
        self.assertNotIn('source 7.pdf',self.text('intelligenceSourcesSelected'))
        self.memory_click('#intelligenceSourcesNext')
        self.wait.until(lambda _: 'Page 2' in self.text('intelligenceSourcesStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,f'#intelligenceSourceItems input[value="{document.pk}"]').is_enabled())
        self.assertIn('Not eligible: owner review required',self.text('intelligenceSourceItems'))
        self.memory_click(f'#intelligenceSourceItems input[value="{documents[-2].pk}"]')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: f'canonical-loan-{row.pk}' in self.text('intelligenceAnswers'))
        url=service.evidence(self.scenario['user'],documents[-2].pk,row.pk)['citation_url']
        self.memory_click(f'#intelligenceAnswers a[href="{url}"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.assertIn('100.01',self.text('statementEvidence')); self.capture('financial-selected-older-loan-citation')

    def loan_document_fixture(self,row):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.loans.models import LoanImportDocument
        from apps.loans.services.document_evidence import capture_import
        media=Path(self.enterContext(TemporaryDirectory(prefix='alfred-loan-field-browser-')))
        self.enterContext(override_settings(MEDIA_ROOT=media))
        raw=dict(lender=row.lender,loan_type=row.loan_type,loan_account_number=row.loan_account_number,
            principal=str(row.principal),emi='100.0100',remaining_balance=str(row.remaining_balance))
        document=LoanImportDocument.objects.create(user=self.scenario['user'],file_name='synthetic-loan.pdf',
            uploaded_file=SimpleUploadedFile('synthetic-loan.pdf',b'%PDF-SYNTHETIC-FIELDS'),parser_status='parsed',
            extracted_payload={'loans':[raw],'text':'SYNTHETIC-DO-NOT-DISPLAY'})
        document.linked_loans.add(row); capture_import(document,[row],extraction=[raw])
        return document

    def test_loan_field_confirmation_revocation_correction_and_stale_mobile_source(self):
        from apps.loans.models import Loan
        rows,_=self.canonical_grounding_fixture(); row=rows['loan']
        document=self.loan_document_fixture(row)
        self.login(); self.browser.get(self.live_server_url+f'/documents/loans/{document.pk}/records/{row.pk}/')
        self.wait.until(lambda _: '100.0100' in self.text('statementEvidence'))
        self.assertIn('not bank authentication',self.text('statementEvidence'))
        self.assertNotIn('SYNTHETIC-DO-NOT-DISPLAY',self.browser.page_source)
        self.memory_click('#statementEvidenceForm [value="emi"]'); self.memory_click('#statementEvidenceConfirm')
        self.memory_click('#statementEvidenceForm button[type="submit"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.capture('loan-single-field-confirmed')
        self.memory_click('#statementEvidenceForm [value="emi"]'); self.memory_click('#statementEvidenceRevoke')
        self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: 'needs_owner_review' in self.text('statementEvidence') and 'owner_confirmed' not in self.text('statementEvidence'))
        Loan.objects.filter(pk=row.pk).update(emi='123.45')
        self.browser.refresh(); self.wait.until(lambda _: '123.45' in self.text('statementEvidence'))
        self.assertIn('100.0100',self.text('statementEvidence'))
        self.memory_click('#statementEvidenceForm [value="emi"]'); self.memory_click('#statementEvidenceConfirm')
        Path(document.uploaded_file.path).write_bytes(b'%PDF-SYNTHETIC-REPLACED-SOURCE')
        self.memory_click('#statementEvidenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Reference:' in self.text('statementEvidenceFeedback'))
        self.assertTrue(self.browser.find_element(self.By.ID,'statementEvidenceConfirm').is_selected())
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'[name="fields"][value="emi"]').is_selected())
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#statementEvidence').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('loan-field-stale-mobile')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('statementEvidence'),'')

    def test_loan_grounded_answer_opens_owner_confirmed_field_citation(self):
        from apps.loans.services.document_evidence import evidence, review, FIELDS
        rows,local=self.canonical_grounding_fixture(); row=rows['loan']; owner=self.scenario['user']
        document=self.loan_document_fixture(row); detail=evidence(owner,document.pk,row.pk)
        review(owner,document.pk,row.pk,revision=detail['revision'],fields=list(FIELDS),confirm=True)
        self.login(); self.browser.get(self.live_server_url+f'/ai/financial-records/loan/{row.pk}/')
        self.wait.until(lambda _: 'owner_confirmed_document_field' in self.text('canonicalEvidence'))
        self.memory_click('#canonicalEvidence a[href^="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value')==f'loan:{row.pk}')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: f'canonical-loan-{row.pk}' in self.text('intelligenceAnswers'))
        self.assertIn('100.01 · Currency not recorded',self.text('intelligenceAnswers'))
        self.assertNotIn('document sources: [',self.text('intelligenceAnswers'))
        self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
        self.capture('loan-grounded-field-citation')
        self.memory_click(f'#intelligenceAnswers a[href="{detail["citation_url"]}"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.assertIn('100.0100',self.text('statementEvidence'))
        self.assertNotIn('synthetic-loan.pdf',json.dumps(local.reason.call_args.args[0]))

    def test_loan_payment_reference_opens_bank_review_and_tracks_revocation(self):
        from apps.loans.models import LoanPaymentHistory
        bank_row,upload,bank_detail=self.bank_statement_evidence_fixture()
        rows,local=self.canonical_grounding_fixture(); row=rows['loan']
        LoanPaymentHistory.objects.create(loan=row,payment_date=bank_row.transaction_date,amount=bank_row.amount,
            expense_reference=bank_row,match_status='matched',loan_effect_applied=True)
        citation=f'/ai/financial-records/loan/{row.pk}/'
        self.login(); self.browser.get(self.live_server_url+citation)
        self.wait.until(lambda _: 'unverified_transaction_reference' in self.text('canonicalEvidence'))
        self.memory_click(f'#canonicalEvidence a[href="{bank_detail["citation_url"]}"]')
        self.wait.until(lambda _: 'needs_owner_review' in self.text('statementEvidence'))
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type="submit"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.browser.get(self.live_server_url+citation)
        self.wait.until(lambda _: 'owner_confirmed_statement_reference' in self.text('canonicalEvidence'))
        self.assertIn('recorded association only',self.text('canonicalEvidence'))
        self.capture('loan-payment-owner-statement-reference')
        self.memory_click('#canonicalEvidence a[href^="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value')==f'loan:{row.pk}')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Show my repayment status')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: f'canonical-loan-{row.pk}' in self.text('intelligenceAnswers'))
        self.assertNotIn('applied payment source:',self.text('intelligenceAnswers'))
        self.assertNotIn('/documents/statements/',json.dumps(local.reason.call_args.args[0]))
        self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
        self.memory_click(f'#intelligenceAnswers a[href="{citation}"]')
        self.wait.until(lambda _: 'owner_confirmed_statement_reference' in self.text('canonicalEvidence'))
        self.memory_click(f'#canonicalEvidence a[href="{bank_detail["citation_url"]}"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.memory_click('#statementEvidenceRevoke'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: 'needs_owner_review' in self.text('statementEvidence') and 'owner_confirmed' not in self.text('statementEvidence'))
        self.browser.get(self.live_server_url+citation)
        self.wait.until(lambda _: 'unverified_transaction_reference' in self.text('canonicalEvidence'))

    def investment_document_fixture(self,row):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.investments.models import InvestmentImportDocument
        from apps.investments.services.document_evidence import capture_import
        media=Path(self.enterContext(TemporaryDirectory(prefix='alfred-investment-field-browser-')))
        self.enterContext(override_settings(MEDIA_ROOT=media))
        raw=dict(asset_name=row.asset_name,institution=row.institution,current_value='2345.6700',
            invested_amount=str(row.invested_amount),monthly_sip=str(row.monthly_sip))
        document=InvestmentImportDocument.objects.create(user=self.scenario['user'],file_name='synthetic-portfolio.pdf',
            uploaded_file=SimpleUploadedFile('synthetic-portfolio.pdf',b'%PDF-SYNTHETIC-FIELDS'),parser_status='parsed',
            extracted_payload={'investments':[raw],'text':'SYNTHETIC-DO-NOT-DISPLAY'})
        document.linked_investments.add(row); capture_import(document,[row],extraction=[raw])
        return document

    def test_investment_field_review_correction_revocation_and_stale_source(self):
        from apps.investments.models import Investment
        rows,_=self.canonical_grounding_fixture(); row=rows['investment']
        document=self.investment_document_fixture(row)
        self.login(); self.browser.get(self.live_server_url+f'/documents/investments/{document.pk}/records/{row.pk}/')
        self.wait.until(lambda _: '2345.6700' in self.text('statementEvidence'))
        self.assertNotIn('SYNTHETIC-DO-NOT-DISPLAY',self.browser.page_source)
        self.memory_click('#statementEvidenceForm [value="current_value"]')
        self.memory_click('#statementEvidenceConfirm'); self.memory_click('#statementEvidenceForm button[type="submit"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.capture('investment-single-field-confirmed')
        self.memory_click('#statementEvidenceForm [value="current_value"]')
        self.memory_click('#statementEvidenceRevoke'); self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: 'needs_owner_review' in self.text('statementEvidence') and 'owner_confirmed' not in self.text('statementEvidence'))
        Investment.objects.filter(pk=row.pk).update(current_value='3456.78')
        self.browser.refresh(); self.wait.until(lambda _: '3456.78' in self.text('statementEvidence'))
        self.assertIn('2345.6700',self.text('statementEvidence'))
        self.memory_click('#statementEvidenceForm [value="current_value"]'); self.memory_click('#statementEvidenceConfirm')
        Path(document.uploaded_file.path).write_bytes(b'%PDF-SYNTHETIC-REPLACED-SOURCE')
        self.memory_click('#statementEvidenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Reference:' in self.text('statementEvidenceFeedback'))
        self.assertTrue(self.browser.find_element(self.By.ID,'statementEvidenceConfirm').is_selected())
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'[name="fields"][value="current_value"]').is_selected())
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#statementEvidence').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('investment-field-stale-mobile')
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('statementEvidence'),'')

    def test_investment_grounded_answer_opens_exact_private_field_citation(self):
        from apps.investments.services.document_evidence import evidence, review, FIELDS
        rows,local=self.canonical_grounding_fixture(); row=rows['investment']; owner=self.scenario['user']
        document=self.investment_document_fixture(row)
        detail=evidence(owner,document.pk,row.pk)
        review(owner,document.pk,row.pk,revision=detail['revision'],fields=list(FIELDS),confirm=True)
        self.login(); self.browser.get(self.live_server_url+f'/ai/financial-records/investment/{row.pk}/')
        self.wait.until(lambda _: 'owner_confirmed_document_field' in self.text('canonicalEvidence'))
        self.memory_click('#canonicalEvidence a[href^="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value')==f'investment:{row.pk}')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: f'canonical-investment-{row.pk}' in self.text('intelligenceAnswers'))
        self.assertIn('2,345.67 · Currency not recorded',self.text('intelligenceAnswers'))
        self.assertNotIn('document sources: [',self.text('intelligenceAnswers'))
        self.assertEqual(self.text('intelligenceCloudStatus'),'Gemini disabled')
        self.capture('investment-grounded-field-citation')
        self.memory_click(f'#intelligenceAnswers a[href="{detail["citation_url"]}"]')
        self.wait.until(lambda _: 'owner_confirmed' in self.text('statementEvidence'))
        self.assertIn('2345.6700',self.text('statementEvidence'))
        self.assertNotIn('synthetic-portfolio.pdf',json.dumps(local.reason.call_args.args[0]))

    def test_canonical_financial_sources_corrections_citations_and_mobile(self):
        from selenium.webdriver.support.ui import Select
        from apps.expenses.models import BankAccount
        from apps.budgets.models import Budget
        from apps.investments.models import Investment
        from apps.loans.models import Loan
        rows,local=self.canonical_grounding_fixture()
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: len(self.browser.find_element(self.By.ID,'intelligenceFinancial').find_elements(self.By.TAG_NAME,'option'))>4)
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('financial_records')
        models=(Expense,BankAccount,Budget,Loan,Investment)
        before=[list(model.objects.order_by('pk').values()) for model in models]
        for kind,field,value in (('expense','amount','12.34'),('budget','base budget','234.56'),
                                ('loan','emi','100.01'),('investment','current value','2,345.67')):
            self.open_answer_options()
            Select(self.browser.find_element(self.By.ID,'intelligenceFinancial')).select_by_value(f'{kind}:{rows[kind].pk}')
            self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
            self.memory_click('#intelligenceForm button')
            self.wait.until(lambda _: f'canonical-{kind}-{rows[kind].pk}' in self.text('intelligenceAnswers'))
            text=self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceAnswers article:last-child').text
            self.assertIn(f'{field}: {value} · Currency not recorded',text)
            self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        self.assertEqual([list(model.objects.order_by('pk').values()) for model in models],before)
        self.capture('canonical-multi-domain-source-cards')
        self.memory_click(f'#intelligenceAnswers article:last-child a[href="/ai/financial-records/investment/{rows["investment"].pk}/"]')
        self.wait.until(lambda _: '2345.67' in self.text('canonicalEvidence'))
        self.assertIn('not live market quotes',self.text('canonicalEvidence'))
        self.assertIn('Currency was not recorded',self.text('canonicalEvidence'))
        self.capture('canonical-owned-portfolio-citation')
        Investment.objects.filter(pk=rows['investment'].pk).update(current_value='3456.78')
        self.browser.refresh(); self.wait.until(lambda _: '3456.78' in self.text('canonicalEvidence'))
        self.assertNotIn('2345.67',self.text('canonicalEvidence'))
        self.memory_click('#canonicalEvidence a[href^="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value')==f'investment:{rows["investment"].pk}')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this record')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: '3,456.78 · Currency not recorded' in self.text('intelligenceAnswers'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.querySelector('#intelligenceAnswers .recorded-amount').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('canonical-corrected-record-mobile')

    def test_canonical_picker_remains_browsable_during_history_outage(self):
        from sqlite3 import OperationalError
        rows,_=self.canonical_grounding_fixture()
        with patch('apps.ml_engine.api.conversations.memory_store',side_effect=OperationalError('synthetic vault unavailable')):
            self.login();self.browser.get(self.live_server_url+'/ai/insights/')
            self.wait.until(lambda _: len(self.browser.find_element(self.By.ID,'intelligenceFinancial').find_elements(self.By.TAG_NAME,'option'))>4)
            self.memory_click('#conversationHistoryPanel summary')
            self.wait.until(lambda _: 'History is unavailable' in self.text('conversationHistoryFeedback'))
            self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Synthetic unsent question')
            self.memory_click('#intelligenceForm button')
            self.assertIn('reload local history status',self.text('intelligenceFeedback'))
            self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_attribute('value'),'Synthetic unsent question')
            self.assertEqual(self.text('intelligenceAnswers'),'')

    def test_source_card_record_id_is_not_money_and_limitations_are_readable(self):
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        from apps.investments.models import Investment
        rows, local = self.canonical_grounding_fixture()
        local.reason.side_effect = EmbeddingUnavailable('Synthetic unavailable local model')
        owner = self.scenario['user']
        type(owner).objects.filter(pk=owner.pk).update(country='Germany')  # based outside India: unlabelled amounts stay unrecorded
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/?scope=finance')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceScope').get_property('value') == 'finance')
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        from apps.ml_engine.services import hybrid_intelligence
        original_read = hybrid_intelligence._read_source_context
        def injected_limitations(*args, **kwargs):
            sources = original_read(*args, **kwargs)
            for source in sources:
                if source.get('data', {}).get('limitations'):
                    source['data']['limitations'].append('<img src=x onerror="window.sourceCardLeak=true">')
            return sources
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence._read_source_context', side_effect=injected_limitations))
        self.ask_history_question('Explain my baseline')
        self.wait.until(lambda _: 'Recorded values ready.' in self.text('intelligenceFeedback'))
        evidence = self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceAnswers .conversation-evidence')
        self.assertIsNone(evidence.get_attribute('open'))  # collapsed until the owner opens it (owner 2026-11-26)
        self.memory_click('#intelligenceAnswers .conversation-evidence > summary')
        fact = next(item.text for item in evidence.find_elements(self.By.TAG_NAME,'p') if item.text.startswith('record id:'))
        self.assertEqual(fact, f'record id: {owner.pk}')
        self.assertTrue(evidence.find_elements(self.By.CSS_SELECTOR,'ul li'))
        self.assertNotIn('limitations: [', evidence.text)
        self.assertTrue(evidence.find_elements(self.By.CSS_SELECTOR,'.recorded-amount'))
        self.assertIn('Currency not recorded', evidence.text)
        self.assertNotIn('other currencies', evidence.text)  # explained in words under limitations, never raw data
        self.assertIn('<img src=x onerror=', evidence.text)
        self.assertFalse(evidence.find_elements(self.By.TAG_NAME,'img'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.sourceCardLeak)'))
        self.capture('source-card-nonmonetary-id')
        row = rows['investment']; Investment.objects.filter(pk=row.pk).update(currency='USD')
        self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=investment&record_id={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value') == f'investment:{row.pk}')
        self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
        self.ask_history_question('Explain this record')
        self.wait.until(lambda _: 'Recorded values ready.' in self.text('intelligenceFeedback'))
        self.assertIn('current value: $2,345.67 USD', self.text('intelligenceAnswers'))

    def test_page_only_career_survives_history_outage_and_status_retry_preserves_draft(self):
        from datetime import timedelta
        from django.utils import timezone
        from django.db import OperationalError
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import Select
        from rest_framework.exceptions import PermissionDenied
        from apps.career.models import CareerJobAnalysis
        from apps.career.services.application_tracker import apply_change
        from apps.ml_engine.api.conversations import ConversationCollectionAPI
        history,local=self.private_history_fixture()
        owner=self.scenario['user']
        CareerJobAnalysis.objects.create(user=owner,job_title='Synthetic outage opportunity',extracted_payload={
            'application':apply_change({}, {'stage':'applied','on':(timezone.localdate()-timedelta(days=10)).isoformat()},today=timezone.localdate())})
        with patch.object(ConversationCollectionAPI,'get',side_effect=OperationalError('SYNTHETIC-HISTORY-FAILURE')):
            self.browser.get(self.live_server_url+'/ai/insights/?scope=career')
            self.memory_click('#conversationHistoryPanel > summary')
            self.wait.until(lambda _: 'History is unavailable' in self.text('conversationHistoryFeedback'))
            self.ask_history_question('Summarize my application progress')
            self.wait.until(lambda _: 'Recorded Career progress ready' in self.text('intelligenceFeedback'))
            self.assertIn('Synthetic outage opportunity',self.text('intelligenceAnswers'))
            self.assertNotIn('SYNTHETIC-HISTORY-FAILURE',self.text('conversationHistoryFeedback'))
            self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
            count=len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers > article'))
            self.open_answer_options()
            Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('general')
            self.ask_history_question('KEEP MY DRAFT DURING STATUS RECOVERY')
            self.wait.until(lambda _: 'Reopen the saved conversation' in self.text('intelligenceFeedback'))
            self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers > article')),count)
        self.browser.find_element(self.By.ID,'conversationHistoryRefresh').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'History status refreshed' in self.text('conversationHistoryFeedback'))
        self.assertEqual(self.text('conversationHistoryStatus'),'Off')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'KEEP MY DRAFT DURING STATUS RECOVERY')
        self.assertFalse(history.policy(owner)['enabled']); self.assertEqual(history.policy(owner)['conversations'],0)
        local.reason.assert_not_called()
        self.assertEqual(self.browser.switch_to.active_element.get_attribute('id'),'conversationHistoryRefresh')
        self.capture('page-only-history-outage-recovery')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[]; self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'history-outage-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'history-outage-{width}-{theme}.png'))
        with patch.object(ConversationCollectionAPI,'get',side_effect=PermissionDenied('SYNTHETIC-PERMISSION-LOSS')):
            self.memory_click('#conversationHistoryRefresh')
            self.wait.until(lambda _: self.text('intelligenceAnswers') == '' and
                self.browser.find_element(self.By.ID,'intelligenceScope').get_property('disabled'))
        self.assertEqual(self.text('intelligenceAnswers'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'')

    def test_page_only_reviewed_document_survives_history_outage_with_current_sources(self):
        from django.db import OperationalError
        from apps.ml_engine.api.conversations import ConversationCollectionAPI
        document,records,service,local=self.financial_document_question_fixture()
        with patch.object(ConversationCollectionAPI,'get',side_effect=OperationalError('SYNTHETIC-HISTORY-FAILURE')):
            self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_document&record_type=investment&document_id={document.pk}')
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceSourceItems input'))>0)
            self.memory_click('#intelligenceSourceItems input')
            self.ask_history_question('Explain selected records')
            self.wait.until(lambda _: '2,345.67' in self.text('intelligenceAnswers'))
            self.assertIn('Currency not recorded',self.text('intelligenceAnswers'))
            self.assertIn('Owner-reviewed document fields',self.text('intelligenceAnswers'))
            self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
            self.assertTrue(any('/documents/investments/' in link.get_attribute('href') for link in self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers a')))
            self.assertEqual(local.reason.call_count,1)
            self.capture('page-only-document-history-outage')

    def test_history_status_retry_does_not_clear_a_saved_conversation_conflict(self):
        history,local=self.private_history_fixture()
        self.enable_private_history_ui()
        self.ask_history_question('Synthetic saved question')
        self.wait.until(lambda _: 'Synthetic historical hypothesis' in self.text('intelligenceAnswers'))
        record=history.list(self.scenario['user'])[0]
        history.rename(self.scenario['user'],record['id'],'Changed elsewhere',record['revision'])
        self.ask_history_question('Synthetic stale revision question')
        self.wait.until(lambda _: 'Reopen this conversation' in self.text('intelligenceFeedback'))
        self.memory_click('#conversationHistoryRefresh')
        self.wait.until(lambda _: 'History status refreshed' in self.text('conversationHistoryFeedback'))
        calls=local.reason.call_count
        self.ask_history_question('Keep this blocked draft')
        self.wait.until(lambda _: 'Reopen the saved conversation' in self.text('intelligenceFeedback'))
        self.assertEqual(local.reason.call_count,calls)
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Keep this blocked draft')

    def test_career_cv_versions_compare_and_stale_match_recheck(self):
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis, CareerResume
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        owner = self.scenario['user']
        first = CareerResume.objects.create(user=owner, file_name='synthetic-v1.pdf', parser_status='parsed',
            extracted_payload={'skills': ['Python', 'SQL'], 'role': 'Backend Engineer', 'experience_years': 4})
        analysis = CareerJobAnalysis.objects.create(user=owner, job_title='Synthetic Stream Engineer', company='Synthetic Co',
            extracted_text='Build Python and Kafka services.',
            extracted_payload={'fit': {'sources': [{'kind': 'resume_upload', 'record_id': first.pk, 'label': 'synthetic-v1.pdf',
                                                    'skills': ['Python', 'Sql'], 'role': 'backend engineer', 'experience_years': 4.0}]},
                               'triage': {'score': 3.5, 'verdict': 'MAYBE'},
                               'job_snapshot': {'title': 'Synthetic Stream Engineer', 'required_skills': ['Python', 'Kafka'], 'experience_years': 5}})
        CareerResume.objects.create(user=owner, file_name='synthetic-v2.pdf', parser_status='parsed',
            extracted_payload={'skills': ['Python', 'Kafka'], 'role': 'Backend Engineer', 'experience_years': 5})
        CareerResume.objects.create(user=get_user_model().objects.create_user(username='synthetic-cv-other'),
                                    file_name='OTHER-OWNER-CV.pdf', parser_status='parsed', extracted_payload={})
        self.login(); self.browser.get(self.live_server_url+'/career/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'careerResumeCompareTo').is_enabled())
        self.assertNotIn('OTHER-OWNER', self.text('careerResumeCompare'))
        self.memory_click('#careerResumeCompareForm button[type="submit"]')
        self.wait.until(lambda _: 'Skills added' in self.text('careerResumeCompareResult'))
        result = self.text('careerResumeCompareResult')
        self.assertIn('synthetic-v1.pdf compared with synthetic-v2.pdf', result)
        self.assertIn('Kafka', result); self.assertIn('Years of experience 4 → 5', result)
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(analysis.pk))
        self.wait.until(lambda _: 'older resume' in self.text('careerMatchStale'))
        stale = self.text('careerMatchStale')
        self.assertIn('synthetic-v1.pdf (used by this match) with synthetic-v2.pdf (uploaded', stale)
        self.assertIn('Triage score 3.5/5', stale)
        self.capture('career-stale-match-recheck')
        self.run_axe_light_dark('career-cv-versions')
        self.memory_click('#careerMatchRecheck')
        self.wait.until(lambda _: 'earlier result is archived' in self.text('careerApplicationFeedback'))
        self.assertIn('uses your current resume', self.text('careerMatchCurrent'))
        analysis.refresh_from_db()
        self.assertEqual(analysis.extracted_payload['superseded_matches'][0]['triage'], {'score': 3.5, 'verdict': 'MAYBE'})
        self.assertNotIn('triage', analysis.extracted_payload)
        self.run_axe_light_dark('career-cv-versions-rechecked')

    def test_fund_look_through_asks_which_fund_in_a_workbook_with_several(self):
        from selenium.webdriver.support.ui import Select
        from apps.investments.models import Investment
        from tests.test_fund_look_through import ALPHA, BETA_ROWS, INDEX_ROWS, workbook
        owner = self.scenario['user']
        beta = Investment.objects.create(user=owner, asset_type='mutual_fund', asset_name='Synthetic Beta holding', current_value='50000.00', currency='INR')
        folder = Path(self.enterContext(TemporaryDirectory(prefix='alfred-look-through-book-browser-')))
        injected = [['<img src=x onerror="window.sheetInjected=true"> Fund'], *ALPHA[1:]]
        (folder / 'house.xlsx').write_bytes(workbook({'Index': INDEX_ROWS, 'Alpha': injected, 'Beta': BETA_ROWS}))
        self.login(); self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Synthetic Beta holding' in self.text('lookThroughRows'))
        row = '#lookThroughRows fieldset:nth-child(1) '
        Select(self.browser.find_element(self.By.CSS_SELECTOR, row + 'select[name=investment]')).select_by_value(str(beta.pk))
        self.browser.find_element(self.By.CSS_SELECTOR, row + 'input[type=file]').send_keys(str(folder / 'house.xlsx'))
        self.memory_click('#lookThroughSubmit')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, row + 'select[name=sheet]'))
        self.assertIn('several funds', self.text('lookThroughStatus'))
        chooser = self.browser.find_element(self.By.CSS_SELECTOR, row + 'select[name=sheet]')
        self.assertEqual(self.browser.switch_to.active_element, chooser)
        self.assertEqual([option.get_attribute('value') for option in Select(chooser).options], ['', 'Alpha', 'Beta'])
        self.assertFalse(self.browser.execute_script('return Boolean(window.sheetInjected)'))
        self.assertEqual(Select(self.browser.find_element(self.By.CSS_SELECTOR, row + 'select[name=investment]')).first_selected_option.text, 'Synthetic Beta holding')
        self.run_axe_light_dark('investment-fund-look-through-choose-fund')
        Select(chooser).select_by_value('Beta')
        self.memory_click('#lookThroughSubmit')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'lookThroughCompanies'))
        self.assertIn('Synthetic Power Ltd', self.text('lookThroughResult'))
        self.assertIn('Synthetic Beta Large Cap Fund', self.text('lookThroughResult'))

    def test_travel_plan_board_shows_trip_cards_with_timing_and_no_invalid_dates(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.models import TravelPlan
        owner, today = self.scenario['user'], timezone.localdate()
        day = lambda offset: today + timedelta(days=offset)
        for title, start, end, status in (
                ('Synthetic upcoming <img src=x onerror="window.tripInjected=true">', day(10), day(12), 'confirmed'),
                ('Synthetic undated idea', None, None, 'draft'),
                ('Synthetic current ride', day(-1), day(1), 'on_trip'),
                ('Synthetic finished ride', day(-20), day(-18), 'completed')):
            TravelPlan.objects.create(user=owner, title=title, destination='Coorg', start_date=start, end_date=end, status=status)
        self.login(); self.browser.get(self.live_server_url + '/mobility/')
        self.wait.until(lambda _: 'Synthetic finished ride' in self.text('travelPlanList'))
        cards = {card.find_element(self.By.CSS_SELECTOR, 'h3').text: card
                 for card in self.browser.find_elements(self.By.CSS_SELECTOR, '#travelPlanList .trip-card')}
        timing = lambda title: cards[title].find_element(self.By.CSS_SELECTOR, '.trip-when').text.lower()
        upcoming = next(title for title in cards if title.startswith('Synthetic upcoming'))
        self.assertEqual(timing(upcoming), 'starts in 10 days')
        self.assertEqual(timing('Synthetic undated idea'), 'dates not set')
        self.assertEqual(timing('Synthetic current ride'), 'happening now')
        self.assertTrue(timing('Synthetic finished ride').startswith('ended '))
        self.assertNotIn('Invalid Date', self.text('travelPlanList'))
        self.assertTrue(cards[upcoming].find_elements(self.By.CSS_SELECTOR, '.trip-status.trip-status-confirmed'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.tripInjected)'))
        self.browser.execute_script("document.getElementById('travelPlanList').scrollIntoView({block:'start',behavior:'instant'})")
        self.run_axe_light_dark('travel-plan-board-cards')

    def test_settings_google_phone_sync_section(self):
        import os
        from unittest.mock import patch
        from apps.users.models import EmailIdentity
        # Sign-in is provider-only once set up (owner decision 2026-11-19): sign in first, as a verified person.
        EmailIdentity.objects.create(user=self.scenario['user'], provider='google', subject='synthetic-sync-sub', email='sync@example.org')
        self.login()
        self.enterContext(patch.dict(os.environ, {'ALFRED_GOOGLE_CLIENT_ID': 'x-id', 'ALFRED_GOOGLE_CLIENT_SECRET': 'x-secret'}))
        self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: 'Not connected.' in self.text('googleSyncStatus'))
        link = self.browser.find_element(self.By.ID, 'googleSyncConnect')
        self.assertTrue(link.is_displayed())
        self.assertTrue(link.get_attribute('href').endswith('/auth/google/start/?purpose=sync'))
        self.assert_hidden(self.By.ID, 'googleSyncNow')
        self.browser.execute_script("document.getElementById('settingsGoogleSync').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('settings-google-sync')
        self.run_axe_light_dark('settings-google-sync')

    def test_settings_telegram_skills_and_agent_links_cards(self):
        import os, tempfile
        from unittest.mock import patch
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-settings-cards-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder}))
        self.login()
        self.browser.get(self.live_server_url + '/settings/#settingsTelegram')
        self.wait.until(lambda _: 'No Telegram bot is set up yet' in self.text('telegramStatus'))
        self.assert_hidden(self.By.ID, 'telegramCode')
        self.browser.find_element(self.By.ID, 'skillsName').send_keys('Weekend ride plan')
        self.browser.find_element(self.By.ID, 'skillsDescription').send_keys('Plan a weekend motorcycle ride')
        self.browser.find_element(self.By.ID, 'skillsText').send_keys('List fuel stops every 150 km and a rain plan.')
        self.browser.execute_script("document.querySelector('#skillsForm button[type=submit]').click()")
        self.wait.until(lambda _: 'Weekend ride plan' in self.text('skillsList'))
        self.browser.execute_script("document.getElementById('agentLinksCreate').click()")
        self.wait.until(lambda _: 'alfred_a2a_' in self.text('agentLinksFeedback'))
        self.assertIn('1 token in use', self.text('agentLinksStatus'))
        self.browser.execute_script("document.getElementById('settingsTelegram').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('settings-telegram-skills-agents')
        self.run_axe_light_dark('settings-telegram-skills-agents')

    def test_settings_backup_key_is_made_and_locked_without_showing_the_passphrase(self):
        import os, tempfile
        from unittest.mock import patch
        from alfred_ai.services import backup_key
        from apps.users.models import EmailIdentity
        EmailIdentity.objects.create(user=self.scenario['user'], provider='google', subject='synthetic-key-sub', email='key@example.org')
        self.login()
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-backup-key-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_GOOGLE_CLIENT_ID': 'x-id', 'ALFRED_GOOGLE_CLIENT_SECRET': 'x-secret', 'ALFRED_DATA_DIR': folder}))
        self.enterContext(patch.object(backup_key, 'SCRYPT_N', 2 ** 10))
        self.browser.get(self.live_server_url + '/settings/#settingsBackupKey')
        self.wait.until(lambda _: 'No backup key on this PC yet' in self.text('backupKeyStatus'))
        self.assert_hidden(self.By.ID, 'backupKeySave')
        self.browser.find_element(self.By.ID, 'backupKeyPassphrase').send_keys('synthetic four word passphrase')
        self.browser.find_element(self.By.ID, 'backupKeyRepeat').send_keys('synthetic four word mistake')
        self.memory_click('#backupKeyMake')
        self.wait.until(lambda _: 'differ' in self.text('backupKeyFeedback'))
        self.browser.find_element(self.By.ID, 'backupKeyPassphrase').clear()
        self.browser.find_element(self.By.ID, 'backupKeyRepeat').clear()
        self.browser.find_element(self.By.ID, 'backupKeyPassphrase').send_keys('synthetic four word passphrase')
        self.browser.find_element(self.By.ID, 'backupKeyRepeat').send_keys('synthetic four word passphrase')
        self.memory_click('#backupKeyMake')
        self.wait.until(lambda _: 'no copy is saved off this PC yet' in self.text('backupKeyStatus'))
        self.assert_hidden(self.By.ID, 'backupKeySaveR2')  # no bucket connected
        self.assertTrue(self.browser.find_element(self.By.ID, 'backupCloudForm').is_displayed())
        self.assertIn('Off. Connect', self.text('backupAutoStatus'))
        self.assert_hidden(self.By.ID, 'backupNow')  # not before a copy is saved
        save = self.browser.find_element(self.By.ID, 'backupKeySave')
        self.assertTrue(save.is_displayed())
        self.assertTrue(save.get_attribute('href').endswith('/auth/google/start/?purpose=backupkey&mode=save'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'backupKeyPassphrase').get_property('value'), '')
        self.assertNotIn('synthetic four word passphrase', self.browser.page_source)
        self.assertTrue(backup_key.key_path().is_file())
        self.browser.execute_script("document.getElementById('settingsBackupKey').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('settings-backup-key')
        self.run_axe_light_dark('settings-backup-key')

    def test_trip_tools_bookings_recorded_ride_and_holidays(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from apps.mobility.models import TravelPlan
        from apps.mobility.services.travel.providers import holidays
        from tests.test_trip_tools import gpx
        from apps.mobility.services.travel_conversation import new_session
        plan = TravelPlan.objects.create(user=self.scenario['user'], title='Synthetic Delhi trip', destination='Delhi',
                                         itinerary={'route': {'distance_km_total': 2.0}})
        replies = {'AvailableCountries': [{'countryCode': 'US'}],
                   'PublicHolidays': [{'date': '2026-07-03', 'localName': 'Independence Day', 'name': 'Independence Day', 'global': True}],
                   'LongWeekend': [{'startDate': '2026-07-03', 'endDate': '2026-07-05', 'dayCount': 3, 'bridgeDays': []}]}
        self.enterContext(patch.object(holidays, 'request_json', side_effect=lambda method, url, **kw: (next(v for k, v in replies.items() if k in url), 'h')))
        self.login(); self.browser.execute_script("sessionStorage.clear()"); self.browser.get(self.live_server_url + '/mobility/')
        # The per-trip tools sit inside the open trip (owner, 2026-11-19): a fresh chat has none.
        self.wait.until(lambda _: 'destination is optional' in self.text('plannerMessages'))
        self.assert_hidden(self.By.ID, 'tripToolsSection')
        self.assertTrue(self.browser.find_element(self.By.ID, 'travelLookupSection').is_displayed())
        session = new_session(self.scenario['user'], plan)
        self.browser.get(self.live_server_url + f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'tripToolsSection').is_displayed())
        self.browser.execute_script("document.getElementById('tripBookingsTool').open = true")
        self.wait.until(lambda _: 'No bookings recorded' in self.text('tripBookingsList'))
        self.browser.find_element(self.By.ID, 'tripBookingTitle').send_keys('AI 864 Pune to Delhi <b>x</b>')
        self.browser.find_element(self.By.ID, 'tripBookingCode').send_keys('QX7P2L')
        self.memory_click('#tripBookingForm button[type=submit]')
        self.wait.until(lambda _: 'Booking saved.' in self.text('tripToolsFeedback'))
        self.assertIn('AI 864 Pune to Delhi <b>x</b>', self.text('tripBookingsList'))  # shown as text
        self.browser.execute_script("document.getElementById('tripRideTool').open = true")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / 'ride.gpx').write_bytes(gpx([(18.5, 73.8 + i * 0.001, 500 + i) for i in range(30)]))
        self.browser.find_element(self.By.ID, 'tripRideFile').send_keys(str(folder / 'ride.gpx'))
        self.wait.until(lambda _: 'Ride loaded.' in self.text('tripToolsFeedback'))
        self.assertIn('longer', self.text('tripRideBody'))
        self.assertTrue(self.browser.find_elements(self.By.ID, 'tripRideChart'))
        self.browser.execute_script("document.getElementById('tripHolidaysTool').open = true")
        self.browser.find_element(self.By.ID, 'tripHolidaysCountry').send_keys('US')
        self.memory_click('#tripHolidaysForm button[type=submit]')
        self.wait.until(lambda _: 'Independence Day' in self.text('tripHolidaysBody'))
        self.assertIn('with no leave needed', self.text('tripHolidaysBody'))
        self.browser.execute_script("document.getElementById('tripToolsSection').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('trip-tools')
        self.run_axe_light_dark('trip-tools')

    def test_provider_only_sign_in_page_and_phone_code_approved_on_the_pc(self):
        """Owner decision 2026-11-19: no password form once providers are set up; a phone signs in with a PC-approved code."""
        from django.test import Client
        from apps.users.models import EmailIdentity
        keys = {f"ALFRED_{p}_CLIENT_{k}": f"synthetic-{p.lower()}-{k.lower()}" for p in ("GOOGLE", "GITHUB", "MICROSOFT") for k in ("ID", "SECRET")}
        self.enterContext(patch.dict(os.environ, keys))
        self.clear_cookies()
        self.browser.get(self.live_server_url + '/login/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'signInPrivacy'))
        self.assertFalse(self.browser.find_elements(self.By.NAME, 'password'))
        self.assertEqual([a.text for a in self.browser.find_elements(self.By.CSS_SELECTOR, '#signInProviders a')],
                         ['Continue with Google', 'Continue with GitHub', 'Continue with Microsoft (Outlook)'])
        self.capture('sign-in-providers-only')
        self.run_axe_light_dark('sign-in-providers-only')
        phone = Client()
        code = phone.get('/phone/').context['code']
        owner = self.scenario['user']
        EmailIdentity.objects.create(user=owner, provider='google', subject='synthetic-sub', email=owner.email or 'owner@example.org')
        self.client.force_login(owner)
        self.browser.add_cookie({'name': 'sessionid', 'value': self.client.cookies['sessionid'].value, 'path': '/'})
        self.browser.get(self.live_server_url + '/settings/#settingsSignIn')
        self.browser.find_element(self.By.ID, 'phoneApproveCode').send_keys(code.lower())
        self.memory_click('#phoneApproveForm button[type=submit]')
        self.wait.until(lambda _: 'Approved' in self.text('phoneApproveStatus'))
        self.assertEqual(phone.get('/phone/?check=1').json()['state'], 'approved')
        self.assertEqual(int(phone.session['_auth_user_id']), owner.pk)
        # A request still in flight from Settings re-sent the session cookie (saved on every request) after the cookies
        # were cleared, so /phone/ went to Home (CI shard 2 on e1d489b). A same-site page with no scripts (a missing static
        # file) leaves nothing in flight and still lets the cookies be cleared.
        self.clear_cookies()
        self.browser.get(self.live_server_url + '/phone/')
        self.wait.until(lambda _: self.text('phoneCode'))
        self.browser.set_window_size(390, 900)
        self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth+1"))
        self.capture('phone-sign-in-code')
        self.run_axe_light_dark('phone-sign-in-code')

    def test_online_services_are_switched_on_from_settings_without_editing_files(self):
        from alfred_ai.services import online_services
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-online-browser-synthetic-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(root)}))
        for name in [*online_services.KEYS, *online_services.SWITCHES]:
            os.environ.pop(name, None)
        owner = self.scenario['user']; owner.is_superuser = True; owner.save(update_fields=['is_superuser'])
        owner.email_identities.create(provider='google', subject='g-online-browser', email='synthetic.owner@gmail.com')
        owner.email_identities.create(provider='github', subject='gh-online-browser', email='synthetic.dev@example.org')
        self.login()  # Google sign-in is set up only after the synthetic password login, so Career email can offer the Gmail address
        self.enterContext(patch.dict(os.environ, {'ALFRED_GOOGLE_CLIENT_ID': 'synthetic-google-id', 'ALFRED_GOOGLE_CLIENT_SECRET': 'synthetic-google-secret'}))
        self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: '0 of 7 of your own keys saved' in self.text('onlineServicesStatus'))
        self.assertIn('0 of 1 free services on', self.text('onlineServicesStatus'))  # Alpha Vantage prices first (2026-11-18)
        self.browser.find_element(self.By.CSS_SELECTOR, '[data-switch="ALFRED_PRICES_ALPHA_VANTAGE_FIRST"]').click()
        self.browser.find_element(self.By.ID, 'online-TRAVEL_GOOGLE_MAPS_API_KEY').send_keys('synthetic-google-key-9876')
        self.memory_click('#onlineServicesForm button[type=submit]')
        self.wait.until(lambda _: 'using these settings now' in self.text('onlineServicesFeedback'))
        self.assertIn('1 of 1 free services on · 1 of 7 of your own keys saved · Career email off', self.text('onlineServicesStatus'))
        # Career email: tick one of your own sign-in addresses; a GitHub-only address that no mail service sends from is shown but cannot be ticked.
        gmail, github = self.browser.find_elements(self.By.CSS_SELECTOR, '#careerMailChoices input[type=radio]')
        self.assertEqual((gmail.get_attribute('value'), gmail.is_enabled(), github.is_enabled()), ('synthetic.owner@gmail.com', True, False))
        self.assertIn('GitHub has no mailbox', self.text('careerMailChoices'))
        use = self.browser.find_element(self.By.ID, 'careerMailUse')
        self.assertFalse(use.is_enabled())
        gmail.click()
        self.assertTrue(use.is_enabled())
        self.assertIn('Yours, saved …9876', self.text('onlineServicesKeys'))
        self.assertEqual(self.browser.find_element(self.By.ID, 'online-TRAVEL_GOOGLE_MAPS_API_KEY').get_attribute('value'), '')
        # A service key is the person's own, encrypted in their file; never in the shared settings file (owner decision 2026-11-19).
        self.assertNotIn('synthetic-google-key-9876', (root / 'config' / 'local.env').read_text(encoding='utf-8'))
        self.assertTrue((root / 'artifacts' / 'personal-keys' / f'user-{owner.pk}.json').exists())
        self.assertIn("ALFRED_PRICES_ALPHA_VANTAGE_FIRST='true'", (root / 'config' / 'local.env').read_text(encoding='utf-8'))
        self.wait.until(lambda _: 'No offline maps yet.' in self.text('offlineMapsStatus'))
        self.assertTrue(self.browser.find_element(self.By.ID, 'offlineMapsCountry').is_displayed())
        self.run_axe_light_dark('settings-online-services')

    def test_start_with_windows_switches_by_keyboard_and_show_what_windows_reads_back(self):
        """Settings > Start with Windows: labelled switches, keyboard only; the status line is Windows' own read-back (synthetic)."""
        from selenium.webdriver.common.keys import Keys
        from alfred_ai.services import windows_startup as startup
        from tests.test_windows_startup import FakeWindows
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-startup-browser-synthetic-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(root)}))
        os.environ.pop(startup.BROWSER_SETTING, None)
        windows = FakeWindows()
        self.enterContext(patch.object(startup, '_wmi', windows))
        owner = self.scenario['user']; owner.is_superuser = True; owner.save(update_fields=['is_superuser'])
        self.login(); self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: 'Off: ALFRED does not start with Windows.' in self.text('startupStatus'))
        labels = {box: self.browser.find_element(self.By.CSS_SELECTOR, f'label[for="{box}"]').text for box in ('startupOn', 'startupBrowser')}
        self.assertEqual(labels, {'startupOn': 'Start ALFRED when I sign in to Windows', 'startupBrowser': 'Open ALFRED in the browser when it starts'})
        for box in ('startupOn', 'startupBrowser'):
            self.browser.find_element(self.By.ID, box).send_keys(Keys.SPACE)
        self.browser.find_element(self.By.ID, 'startupSave').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'next sign-in' in self.text('startupFeedback'))
        self.assertIn('On: ALFRED starts when you sign in to Windows, and opens in the browser.', self.text('startupStatus'))
        self.assertEqual(windows.command, startup.command(True))
        self.browser.find_element(self.By.ID, 'startupOn').send_keys(Keys.SPACE)
        self.browser.find_element(self.By.ID, 'startupSave').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'will not start with Windows' in self.text('startupFeedback'))
        self.assertEqual(windows.command, '')
        self.assertTrue(self.browser.find_element(self.By.ID, 'startupBrowser').is_selected())  # the choice is kept for next time
        self.run_axe_light_dark('settings-windows-startup')

    def test_offline_map_one_press_download_with_spinner_pause_resume_and_cancel(self):
        """Owner check 2026-11-19: one Download press, a spinning circle while the size is worked out, then Pause,
        Resume and Cancel."""
        from apps.mobility.services.travel import offline_maps as om
        maps, calls = [], []
        def row(state, **extra):
            return {"code": "BT", "name": "Bhutan", "installed_bytes": 0, "state": state, **extra}
        def status():
            return {"countries": [{"code": "BT", "name": "Bhutan"}], "home": "BT", "maps": list(maps), "attribution": om.ATTRIBUTION, "max_zoom": om.MAX_ZOOM}
        def check_size(code, fetch=None, then_download=False):
            calls.append(("get", code, then_download)); maps[:] = [row("sizing")]
        def pause(code):
            calls.append(("pause", code)); maps[:] = [row("paused", bytes=8_000_000, done=2_000_000)]
            return "pausing"
        for name, fake in (("status", status), ("check_size", check_size), ("pause", pause)):
            self.enterContext(patch.object(om, name, fake))
        owner = self.scenario['user']; owner.is_superuser = True; owner.save(update_fields=['is_superuser'])
        self.login(); self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: 'No offline maps yet.' in self.text('offlineMapsStatus'))
        submit = self.browser.find_element(self.By.CSS_SELECTOR, '#offlineMapsForm button[type=submit]')
        self.assertEqual(submit.text, 'Download map')
        submit.click()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#offlineMapsList .spinner-border'))
        self.assertEqual(calls, [("get", "BT", True)])
        maps[:] = [row("downloading", bytes=8_000_000, done=2_000_000)]
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#offlineMapsList [data-pause="BT"]'))  # polled
        self.assertIn('25%', self.text('offlineMapsList'))
        self.browser.execute_script("document.getElementById('settingsOfflineMaps').scrollIntoView({block:'center'})")
        self.browser.save_screenshot(str(self.artifacts / 'offline-maps-downloading.png'))
        self.run_axe_light_dark('settings-offline-maps')
        self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR, '#offlineMapsList [data-remove="BT"]'))
        self.browser.find_element(self.By.CSS_SELECTOR, '[data-pause="BT"]').click()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#offlineMapsList [data-get="BT"]'))
        self.assertIn('Paused at 2.0 MB of 8.0 MB', self.text('offlineMapsList'))
        self.assertEqual(calls[-1], ("pause", "BT"))

    def run_axe_light_dark(self, name):
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            audit = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            (self.artifacts/f'{name}-{theme}-accessibility.json').write_text(json.dumps(audit, indent=2), encoding='utf-8')
            self.assertEqual([item['id'] for item in audit], [], theme)

    def test_career_history_recovery_review_cancel_lost_ack_retry_and_retention(self):
        from datetime import timedelta
        from django.utils import timezone
        from django.db import OperationalError
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis
        from apps.career.services import history_review
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        owner=self.scenario['user']
        original={'stage':'applied','history':'PRIVATE-LEGACY-HISTORY','note':'<img src=x onerror="window.recoveryInjected=true">'}
        row=CareerJobAnalysis.objects.create(user=owner,job_title='Synthetic timeline recovery',
            extracted_payload={'application':original,'unrelated':'RETAIN-THIS-SOURCE'})
        self.login(); self.browser.get(self.live_server_url+'/career/')
        self.wait.until(lambda _: str(row.pk) in [option.get_attribute('value') for option in self.browser.find_elements(self.By.CSS_SELECTOR,'#careerOutcomeAnalysis option')])
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(row.pk))
        self.memory_click('#careerHistoryReviewOpen')
        self.wait.until(lambda _: 'Review an explicit stage' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        Select(self.browser.find_element(self.By.ID,'careerRecoveryStage')).select_by_value('applied')
        self.browser.execute_script('arguments[0].value=arguments[1]',self.browser.find_element(self.By.ID,'careerRecoveryDate'),(timezone.localdate()-timedelta(days=10)).isoformat())
        self.memory_click('#careerHistoryReviewHost form button[type=submit]')
        self.wait.until(lambda _: 'Preview ready' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        row.refresh_from_db(); self.assertEqual(row.extracted_payload['application'],original)
        self.assertEqual(self.browser.switch_to.active_element.get_attribute('data-confirm'),'')
        self.memory_click('#careerHistoryReviewHost [data-cancel]')
        self.wait.until(lambda _: 'Review cancelled' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        row.refresh_from_db(); self.assertEqual(row.extracted_payload['application'],original)
        self.memory_click('#careerHistoryReviewHost form button[type=submit]')
        self.wait.until(lambda _: 'Preview ready' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        confirm=history_review.confirm
        def lost_ack(*args,**kwargs):
            confirm(*args,**kwargs)
            raise OperationalError('SYNTHETIC-ACK-LOST')
        with patch.object(history_review,'confirm',side_effect=lost_ack):
            self.memory_click('#careerHistoryReviewHost [data-confirm]')
            self.wait.until(lambda _: 'review could not finish' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        row.refresh_from_db(); self.assertEqual(len(row.extracted_payload['application_history_recoveries']),1)
        self.memory_click('#careerHistoryReviewHost [data-confirm]')
        self.wait.until(lambda _: 'Recovery saved' in self.text('careerApplicationFeedback'))
        self.assertTrue(self.browser.find_element(self.By.ID,'careerApplicationSave').is_enabled())
        self.browser.refresh()
        self.wait.until(lambda _: str(row.pk) in [option.get_attribute('value') for option in self.browser.find_elements(self.By.CSS_SELECTOR,'#careerOutcomeAnalysis option')])
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(row.pk))
        self.memory_click('#careerHistoryReviewOpen')
        self.wait.until(lambda _: 'Retained history is available' in self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-feedback]').text)
        self.memory_click('#careerHistoryReviewHost details:nth-of-type(2) > summary')
        self.assertIn('PRIVATE-LEGACY-HISTORY',self.browser.find_element(self.By.CSS_SELECTOR,'#careerHistoryReviewHost [data-archives]').text)
        self.assertFalse(self.browser.execute_script('return Boolean(window.recoveryInjected)'))
        row.refresh_from_db()
        self.assertEqual(row.extracted_payload['application_history_recoveries'][0]['previous_application'],original)
        self.assertEqual(row.extracted_payload['unrelated'],'RETAIN-THIS-SOURCE')
        self.capture('career-history-recovered-and-retained')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[]; self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'career-recovery-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'career-recovery-{width}-{theme}.png'))

    def test_home_dashboard_reminds_of_due_career_follow_ups_only(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.career.models import CareerJobAnalysis
        from apps.career.services.application_tracker import apply_change
        owner = self.scenario['user']; today = timezone.localdate()
        applied = lambda days: {'application': apply_change({}, {'stage': 'applied', 'on': (today-timedelta(days=days)).isoformat()}, today=today)}
        due = CareerJobAnalysis.objects.create(user=owner, job_title='Synthetic Due Role',
            company='<img src=x onerror="window.dashboardFollowUpInjected=true">', extracted_payload=applied(10))
        other = get_user_model().objects.create_user(username='synthetic-dashboard-followup-other')
        CareerJobAnalysis.objects.create(user=other, job_title='OTHER-OWNER-SECRET', extracted_payload=applied(10))
        self.login(); self.browser.get(self.live_server_url+'/')
        self.wait.until(lambda _: 'Synthetic Due Role' in self.text('dashboardCareerFollowUps'))
        notice = self.browser.find_element(self.By.ID, 'dashboardCareerFollowUps')
        self.assertEqual(notice.get_attribute('role'), 'status')
        self.assertIn('Career follow-ups due (1)', notice.text)
        self.assertIn('ALFRED never sends on its own', notice.text)
        self.assertNotIn('OTHER-OWNER', notice.text)
        self.assertFalse(self.browser.execute_script('return Boolean(window.dashboardFollowUpInjected)'))
        self.assertEqual(notice.find_element(self.By.LINK_TEXT, 'Open Career').get_attribute('pathname'), '/career/')
        self.wait.until(lambda _: self.text('dashboardSummaryCards'))
        self.capture('dashboard-career-follow-up-due')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
            audit = self.browser.execute_async_script("const done=arguments[0];axe.run('#dashboardCareerFollowUps',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(audit, [], theme)
        due.extracted_payload = applied(1); due.save(update_fields=['extracted_payload'])
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'dashboardCareerFollowUps').get_attribute('data-checked-on') == today.isoformat())
        self.assert_hidden(self.By.ID, 'dashboardCareerFollowUps')

    def wait_for_career_opportunity_list(self):
        # The page's first opportunity load re-renders the job panels and stops any mock interview (CI #278 race).
        self.wait.until(lambda _: self.browser.execute_script(
            "const s = document.getElementById('careerOutcomeAnalysis');"
            "return s.options.length > 1 || s.options[0].text === 'No recorded opportunities';"))

    def test_career_mock_interview_discards_late_voice_and_feedback(self):
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRoot'))
        self.wait_for_career_opportunity_list()
        result = self.browser.execute_async_script("""
            const done = arguments[0], original = {...AlfredVoice}, fetch = Alfred.fetchJSON;
            const form = document.createElement('form'); document.body.append(form);
            const practice = {round_type:'technical', questions:[
                {question:'First synthetic question?',origin:'practice'},
                {question:'Second synthetic question?',origin:'practice'}]};
            let stopped = 0, spoken = [], resolveStatus, resolveFeedback, resolveVoice, listenSignal;
            const tick = () => new Promise(resolve => setTimeout(resolve, 0));
            const start = () => runCareerMockInterview({id:1}, practice, form, () => {});
            (async () => {
                AlfredVoice.stop = () => { stopped++; };
                AlfredVoice.stopSpeaking = () => {};
                AlfredVoice.speak = async text => { spoken.push(text); };
                AlfredVoice.status = () => new Promise(resolve => { resolveStatus = resolve; });
                start(); document.getElementById('careerMockEnd').click();
                resolveStatus({speak:true, listen:true}); await tick();
                const afterEnd = spoken.length;
                AlfredVoice.status = async () => ({speak:false, listen:true});
                start(); await tick();
                AlfredVoice.listen = (stage, signal) => new Promise(resolve => { resolveVoice = resolve; listenSignal = signal; });
                document.getElementById('careerMockSpeak').click();
                document.getElementById('careerMockSkip').click();
                const stoppedOnSkip = Boolean(listenSignal && listenSignal.aborted);  // Skip cancels this question's capture
                resolveVoice('Late answer for first question'); await tick();
                const nextAnswer = document.getElementById('careerMockAnswer').value;
                Alfred.fetchJSON = () => new Promise(resolve => { resolveFeedback = resolve; });
                document.getElementById('careerMockAnswer').value = 'Synthetic reviewed answer';
                document.getElementById('careerMockNext').click();
                const voiceDisabled = document.getElementById('careerMockSpeak').disabled;
                document.getElementById('careerMockEnd').click();
                AlfredVoice.status = async () => ({speak:true, listen:true});
                resolveFeedback({available:true, works:'Old feedback', improve:'Old suggestion', basis:'synthetic'});
                await tick(); await tick();
                done({afterEnd, stoppedOnSkip, nextAnswer, voiceDisabled, lateSpeech:spoken.length});
            })().catch(error => done({error:String(error)})).finally(() => {
                for (const key of ['status','stop','stopSpeaking','speak','listen']) AlfredVoice[key] = original[key];
                Alfred.fetchJSON = fetch; form.remove();
            });
        """)
        self.assertEqual(result, dict(afterEnd=0, stoppedOnSkip=True, nextAnswer='', voiceDisabled=True, lateSpeech=0))

    def test_career_practice_reply_after_job_switch_or_newer_request_is_ignored(self):
        """Audit P1: a mock/practice reply that lands after the job changed, or after a newer request, must not render."""
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRoot'))
        result = self.browser.execute_async_script("""
            const done = arguments[0], fetch = Alfred.fetchJSON, host = document.createElement('div');
            document.body.append(host);
            const pending = [];
            const practice = label => ({practice: {round_type: 'technical', basis: 'synthetic', stated_priorities: [],
                questions: [{question: label + ' question?', origin: 'practice'}]}});
            const tick = () => new Promise(resolve => setTimeout(resolve, 0));
            (async () => {
                Alfred.fetchJSON = url => new Promise(resolve => pending.push({url, resolve}));
                renderCareerInterviewNotes({id: 101}, host);
                document.getElementById('careerMockStart').click();          // job 101 mock, still loading
                renderCareerInterviewNotes({id: 202}, host);                  // owner switches to job 202
                pending[0].resolve(practice('Job one')); await tick();
                const afterSwitch = document.getElementById('careerPracticeForm').textContent;
                document.getElementById('careerPracticeStart').click();       // job 202: all questions...
                document.getElementById('careerMockStart').click();           // ...then a mock interview
                pending[2].resolve(practice('Mock two')); await tick();
                pending[1].resolve(practice('List two')); await tick();       // the older reply lands last
                const latest = document.getElementById('careerPracticeForm').textContent;
                done({switchedToJob: pending[1].url.includes('/202/'), afterSwitch, mockShown: latest.includes('Mock two'),
                      olderShown: latest.includes('List two')});
            })().catch(error => done({error: String(error)})).finally(() => {
                stopCareerMockInterview(); Alfred.fetchJSON = fetch; host.remove();
            });
        """)
        self.assertEqual(result, dict(switchedToJob=True, afterSwitch='', mockShown=True, olderShown=False))

    def test_career_mock_voice_capture_belongs_to_its_question(self):
        """Audit P2: Skip cancels only that question's capture (also while the microphone prompt is open); a late Q1
        callback never stops Q2; Done waits for speech that is still being turned into text."""
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRoot'))
        self.wait_for_career_opportunity_list()
        result = self.browser.execute_async_script("""
            const done = arguments[0], original = {...AlfredVoice}, fetch = Alfred.fetchJSON;
            const form = document.createElement('form'); document.body.append(form);
            const practice = {round_type: 'technical', questions: [
                {question: 'First synthetic question?', origin: 'practice'}, {question: 'Second synthetic question?', origin: 'practice'},
                {question: 'Third synthetic question?', origin: 'practice'}]};
            const captures = [], tick = () => new Promise(resolve => setTimeout(resolve, 0));
            let globalStops = 0, posted = 0;
            (async () => {
                AlfredVoice.stop = () => { globalStops++; };
                AlfredVoice.stopSpeaking = () => {};
                AlfredVoice.speak = async () => {};
                AlfredVoice.status = async () => ({speak: false, listen: true});
                AlfredVoice.listen = (onStage, signal) => new Promise(resolve => captures.push({onStage, signal, resolve}));
                Alfred.fetchJSON = () => { posted++; return new Promise(() => {}); };
                runCareerMockInterview({id: 1}, practice, form, () => {}); await tick();
                document.getElementById('careerMockSpeak').click();            // Q1 capture (microphone prompt still open)
                document.getElementById('careerMockSkip').click(); await tick();
                const q1CancelledOnSkip = Boolean(captures[0].signal && captures[0].signal.aborted);
                document.getElementById('careerMockSpeak').click();            // Q2 capture
                captures[0].onStage('transcribing');                           // late Q1 callback
                captures[0].resolve('Late first answer'); await tick();
                const q2StillListening = Boolean(captures[1].signal) && !captures[1].signal.aborted && globalStops === 0;
                const q2Answer = document.getElementById('careerMockAnswer').value;
                document.getElementById('careerMockAnswer').value = 'Typed part';
                document.getElementById('careerMockNext').click(); await tick(); // Done while Q2 speech is in flight
                const doneWaited = posted === 0 && Boolean(captures[1].signal) && !captures[1].signal.aborted;
                captures[1].onStage('transcribing');
                captures[1].resolve('spoken part'); await tick();
                const kept = document.getElementById('careerMockAnswer').value;
                document.getElementById('careerMockNext').click(); await tick();
                done({q1CancelledOnSkip, q2StillListening, q2Answer, doneWaited, kept, posted});
            })().catch(error => done({error: String(error)})).finally(() => {
                stopCareerMockInterview();
                for (const key of ['status', 'stop', 'stopSpeaking', 'speak', 'listen']) AlfredVoice[key] = original[key];
                Alfred.fetchJSON = fetch; form.remove();
            });
        """)
        self.assertEqual(result, dict(q1CancelledOnSkip=True, q2StillListening=True, q2Answer='', doneWaited=True,
                                      kept='Typed part spoken part', posted=1))

    def test_voice_listen_cancelled_while_microphone_prompt_is_open_never_records(self):
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRoot'))
        result = self.browser.execute_async_script("""
            const done = arguments[0], media = navigator.mediaDevices.getUserMedia;
            let grant, trackStops = 0, stages = [];
            navigator.mediaDevices.getUserMedia = () => new Promise(resolve => { grant = resolve; });
            const controller = new AbortController();
            const heard = AlfredVoice.listen(stage => stages.push(stage), controller.signal);
            controller.abort();                                                // question left before the prompt was answered
            grant({getTracks: () => [{stop() { trackStops++; }}]});
            heard.then(text => done({text, trackStops, stages, listening: AlfredVoice.listening}))
                 .catch(error => done({error: String(error)}))
                 .finally(() => { navigator.mediaDevices.getUserMedia = media; });
        """)
        self.assertEqual(result, dict(text='', trackStops=1, stages=[], listening=False))

    def test_career_application_kit_triage_drafts_and_offer_reading(self):
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis, CareerResume
        from django.core.files.uploadedfile import SimpleUploadedFile
        from tests.test_career_application_kit import CV, JD, analysis
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        owner = self.scenario['user']
        CareerResume.objects.create(user=owner, uploaded_file=SimpleUploadedFile('kit-cv.txt', b'cv'), file_name='kit-cv.txt',
            parser_status='parsed', extracted_text=CV.replace('Mentored three junior engineers', 'Mentored <img src=x onerror="window.kitInjected=true"> engineers'),
            extracted_payload={'role': 'Backend Engineer', 'experience_years': 5, 'skills': ['Python', 'Django', 'SQL']})
        item = CareerJobAnalysis.objects.create(user=owner, job_url='https://jobs.example.test/kit', job_title='Senior Backend Engineer',
            company='Synthetic Kit Corp', location='Pune', extracted_text=JD, extracted_payload=analysis().extracted_payload)
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#careerOutcomeAnalysis option[value="{item.pk}"]'))
        Select(self.browser.find_element(self.By.ID, 'careerOutcomeAnalysis')).select_by_value(str(item.pk))
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerKit'))
        self.browser.execute_script("document.getElementById('careerKit').open = true")
        for field, value in (('careerTriageRoles', 'Backend Engineer'), ('careerTriageLocations', 'Pune'),
                             ('careerTriageFloor', '2000000'), ('careerTriageCurrency', 'INR'), ('careerTriageFlags', 'rockstar')):
            box = self.browser.find_element(self.By.ID, field); box.clear(); box.send_keys(value)
        self.memory_click('#careerTriageScore')
        self.wait.until(lambda _: '/5 · PASS' in self.text('careerTriageResult'))
        item.refresh_from_db()
        self.assertEqual(item.extracted_payload['triage']['red_flags'], ['rockstar'])
        self.memory_click('#careerKitCv')
        self.wait.until(lambda _: 'SELECTED ACHIEVEMENTS' in self.browser.find_element(self.By.ID, 'careerKitText').get_property('value'))
        self.assertTrue(self.browser.find_element(self.By.ID, 'careerKitPrint').get_attribute('href').endswith(f'/career/job-analyses/{item.pk}/tailored-cv/'))
        Select(self.browser.find_element(self.By.ID, 'careerKitEmailKind')).select_by_value('follow_up')
        self.memory_click('#careerKitEmail')
        self.wait.until(lambda _: 'Following up' in self.text('careerKitDraft'))
        self.browser.find_element(self.By.ID, 'careerOfferText').send_keys(
            'Your annual CTC is INR 2,800,000. You agree to a non-compete for 12 months. This letter is the entire agreement.')
        self.memory_click('#careerOfferRead')
        self.wait.until(lambda _: 'Questions for your lawyer' in self.text('careerOfferResult'))
        self.assertIn('no verdict', self.text('careerOfferResult'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.kitInjected)'))
        self.memory_click('#careerPatternsLoad')
        self.wait.until(lambda _: 'Not enough data yet' in self.text('careerPatternsPanel'))
        self.assertIn('Not enough finished applications', self.text('careerCalibrationVerdict'))
        # Interview story and debrief, written by the owner and kept on this job
        self.browser.execute_script("document.querySelectorAll('#careerInterviewPrep details').forEach(d => d.open = true)")
        for field, value in (('careerStoryTitle', 'Faster <img src=x onerror="window.kitInjected=true"> deploys'),
                             ('careerStoryAction', 'Moved builds to cached runners'), ('careerStoryResult', 'Deploys took 12 minutes')):
            self.browser.find_element(self.By.ID, field).send_keys(value)
        self.memory_click('#careerStoryForm button[type="submit"]')
        self.wait.until(lambda _: 'Not in your CV: 12' in self.text('careerStoryList'))
        self.browser.execute_script("document.querySelectorAll('#careerInterviewPrep details').forEach(d => d.open = true)")
        self.browser.find_element(self.By.ID, 'careerDebriefQuestions').send_keys('How would you size a Kafka cluster?')
        Select(self.browser.find_element(self.By.ID, 'careerDebriefRound')).select_by_value('technical')
        self.memory_click('#careerDebriefSignal-scope_ambiguity')
        self.memory_click('#careerDebriefForm button[type="submit"]')
        self.wait.until(lambda _: 'Kafka cluster' in self.text('careerDebriefList'))
        self.assertIn('You noticed: Scope ambiguity', self.text('careerDebriefList'))
        item.refresh_from_db()
        self.assertEqual(item.extracted_payload['interview_notes']['debriefs'][0]['round_type'], 'technical')
        self.assertIn('triage', item.extracted_payload)  # earlier saved data kept
        # Company research with its source, and the checklist that names only company and role
        open_notes = "document.querySelectorAll('#careerInterviewPrep details').forEach(d => d.open = true)"
        self.browser.execute_script(open_notes)
        self.memory_click('#careerResearchPromptLoad')
        self.wait.until(lambda _: 'Deep research: Synthetic Kit Corp' in self.browser.find_element(self.By.ID, 'careerResearchPromptText').get_property('value'))
        Select(self.browser.find_element(self.By.ID, 'careerResearchAxis')).select_by_value('recent-moves')
        self.browser.find_element(self.By.ID, 'careerResearchNote').send_keys('Opened a <b>Pune</b> office')
        self.browser.find_element(self.By.ID, 'careerResearchSource').send_keys('https://news.example.test/kit')
        self.memory_click('#careerResearchForm button[type="submit"]')
        self.wait.until(lambda _: 'Opened a <b>Pune</b> office' in self.text('careerResearchList'))
        # Practice round: the question from the real debrief comes first; saved answers get checks against the CV
        self.browser.execute_script(open_notes)
        Select(self.browser.find_element(self.By.ID, 'careerPracticeRound')).select_by_value('technical')
        self.memory_click('#careerPracticeStart')
        self.wait.until(lambda _: 'asked before' in self.text('careerPracticeForm'))
        self.assertIn('How would you size a Kafka cluster?', self.text('careerPracticeForm'))
        self.browser.find_element(self.By.ID, 'careerPracticeAnswer0').send_keys('I sized one for 77 brokers.')
        Select(self.browser.find_element(self.By.ID, 'careerPracticeRating0')).select_by_value('gap')
        self.memory_click('#careerPracticeForm button[type="submit"]')
        self.wait.until(lambda _: 'Not in your CV: 1, 77' in self.text('careerSessionList'))
        self.assertIn('Practice', self.text('careerSessionList'))
        self.assertNotIn('Not answered', self.text('careerSessionList'))
        self.browser.execute_script(open_notes)
        self.memory_click('#careerPracticeStart')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-practice-feedback="0"]'))  # local-AI comments: API-tested
        # Mock interview: one question at a time, local-AI comments after each answer, then the round is saved
        self.enterContext(patch('apps.career.services.bullet_rewrite.AnswerCoach.__init__', return_value=None))
        self.enterContext(patch('apps.career.services.bullet_rewrite.AnswerCoach.feedback', return_value={'works': 'Clear opening.', 'improve': 'Say what you learned.'}))
        self.browser.execute_script(open_notes)
        self.memory_click('#careerMockStart')
        self.wait.until(lambda _: 'Question 1 of' in self.text('careerPracticeForm'))
        self.assertIn('How would you size a Kafka cluster?', self.text('careerMockQuestion'))
        self.memory_click('#careerMockNext')
        self.assertIn('Answer first', self.text('careerMockFeedback'))
        self.browser.find_element(self.By.ID, 'careerMockAnswer').send_keys('I planned partitions from peak throughput.')
        self.memory_click('#careerMockNext')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'careerMockNext').text == 'Next question')
        self.assertIn('Say what you learned.', self.text('careerMockFeedback'))
        self.memory_click('#careerMockNext')
        self.wait.until(lambda _: 'Question 2 of' in self.text('careerPracticeForm'))
        self.memory_click('#careerMockEnd')
        self.assertIn('you answered 1 of', self.text('careerPracticeForm'))
        self.memory_click('#careerMockSave')
        answers = lambda: [turn['answer'] for session in item.extracted_payload['interview_notes']['sessions'] for turn in session['turns']]
        self.wait.until(lambda _: item.refresh_from_db() or 'I planned partitions from peak throughput.' in answers())
        # Transcript import from a real round, with a marked signal
        self.browser.execute_script(open_notes)
        self.browser.find_element(self.By.ID, 'careerTranscriptText').send_keys(
            '---\nround: behavioral\ndate: 2026-01-05\nsource: manual\n---\n'
            '**Interviewer:** Tell me about <img src=x onerror="window.kitInjected=true"> a conflict.\n**Candidate:** I listened first.\n'
            '**Interviewer:** Are you married? Do you have kids?\n**Candidate:** I would rather talk about the role.')
        self.memory_click('#careerTranscriptSignal-scope_ambiguity')
        self.memory_click('#careerTranscriptForm button[type="submit"]')
        self.wait.until(lambda _: 'Real interview' in self.text('careerSessionList'))
        self.memory_click('#careerPatternsLoad')
        self.wait.until(lambda _: 'Synthetic Kit Corp' in self.text('careerRedFlags'))
        self.assertIn('Scope ambiguity 2/2, pattern', self.text('careerRedFlags'))
        self.assertIn('Triage at least 5', self.text('careerSkillGaps'))
        self.assertIn('India', self.text('careerRedFlags'))
        Select(self.browser.find_element(self.By.ID, 'careerJurisdiction')).select_by_value('CA-ON')
        self.wait.until(lambda _: 'touches marital status' in self.text('careerRedFlags'))
        self.assertIn('Protected-ground questions 1/2', self.text('careerRedFlags'))
        self.assertNotIn('illegal', self.text('careerRedFlags').casefold())
        # Course and project checks against saved postings
        for field, value in (('careerPlanName', 'Kafka <img src=x onerror="window.kitInjected=true"> course'), ('careerPlanSkills', 'Kafka')):
            self.browser.find_element(self.By.ID, field).send_keys(value)
        self.memory_click('#careerPlanForm button[type="submit"]')
        self.wait.until(lambda _: 'North Star alignment' in self.text('careerPlanResult'))
        Select(self.browser.find_element(self.By.ID, 'careerPlanKind')).select_by_value('project')
        self.assertTrue(self.browser.find_element(self.By.ID, 'careerPlanTraining').get_property('hidden'))
        self.memory_click('#careerPlanForm button[type="submit"]')
        self.wait.until(lambda _: 'Uniqueness (20%)' in self.text('careerPlanResult'))
        self.memory_click('#careerStoriesLoad')
        self.wait.until(lambda _: 'Synthetic Kit Corp - Senior Backend Engineer' in self.text('careerStoriesPanel'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.kitInjected)'))
        self.browser.execute_script("document.getElementById('careerInterviewNotes').scrollIntoView({block:'start'})")
        self.capture('career-interview-notes')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
            for scope in ('#careerInterviewPrep', '#careerStoriesPanel', '#careerPatternsPanel'):
                audit = self.browser.execute_async_script("const done=arguments[1];axe.run(arguments[0],{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", scope)
                self.assertEqual(audit, [], (theme, scope))
        self.browser.execute_script('document.documentElement.dataset.theme="light"')
        self.browser.execute_script("document.getElementById('careerKit').open = true")
        self.browser.execute_script("document.getElementById('careerKit').scrollIntoView({block:'start'})")
        self.capture('career-application-kit')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
            audit = self.browser.execute_async_script("const done=arguments[0];axe.run('#careerKit',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(audit, [], theme)
        self.browser.get(self.live_server_url + f'/career/job-analyses/{item.pk}/tailored-cv/')
        self.assertIn('Save as PDF', self.browser.execute_script('return document.body.innerText'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.kitInjected)'))

    def test_career_tools_profile_companies_and_retro_need_the_owners_ok(self):
        from unittest.mock import patch
        from django.core.files.uploadedfile import SimpleUploadedFile
        from alfred_ai.services.public_http import PublicHTTPError
        from apps.career.models import CareerResume
        from apps.career.services import career_tools
        from tests.test_career_application_kit import CV
        from tests.test_career_matching_acceptance import offline_career
        from tests.test_career_tools import FakeReasoner, _reply
        offline_career(self)
        import tempfile
        self.enterContext(patch.dict('os.environ', {'ALFRED_DATA_DIR': self.enterContext(tempfile.TemporaryDirectory())}))
        owner = self.scenario['user']
        resume = CareerResume.objects.create(user=owner, uploaded_file=SimpleUploadedFile('tools-cv.pdf', b'%PDF-synthetic'), file_name='tools-cv.pdf',
            parser_status='parsed', extracted_text=CV.replace('Mentored three junior engineers', 'Mentored <img src=x onerror="window.toolsInjected=true"> engineers'),
            extracted_payload={'role': 'Backend Engineer', 'experience_years': 5, 'skills': ['Python', 'Django']})
        board = {'jobs': [{'title': 'Senior Backend Engineer', 'absolute_url': 'https://boards.greenhouse.io/syntheticpay/jobs/1', 'location': {'name': 'Pune'}}]}

        def reply(method, url, **kwargs):
            if url.startswith('https://boards-api.greenhouse.io/v1/boards/syntheticpay/'):
                return _reply(board)
            raise PublicHTTPError('upstream_status')
        self.enterContext(patch.object(career_tools.public_http, 'request', side_effect=reply))
        rules = '{"rules": [{"field": "target_roles", "action": "add", "value": "Backend Engineer", "why": "You asked for it."}]}'
        self.enterContext(patch.object(career_tools, '_reasoner', return_value=FakeReasoner([rules])))
        self.login(); self.browser.get(self.live_server_url + '/career/')
        self.browser.execute_script("document.getElementById('careerProfileTool').open = true")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-profile-new]'))
        self.assertIn('Mentored <img', self.text('careerProfileBody'))  # shown as text, never run
        self.assertFalse(self.browser.execute_script('return window.toolsInjected === true'))
        first = self.browser.find_element(self.By.CSS_SELECTOR, '[data-profile-new]').get_attribute('id')
        self.memory_click(f'#{first}')
        # CI (run 48521594638) once saved no fact; each step is checked, so a repeat shows where it breaks.
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, first).is_selected())
        self.memory_click('#careerProfileSave')
        self.wait.until(lambda _: 'Profile saved.' in self.text('careerToolsFeedback'))
        self.assertIn('Kept (1)', self.text('careerProfileBody'))
        self.assertEqual(len(career_tools.master_profile(owner, resume)['facts']), 1)
        self.browser.execute_script("document.getElementById('careerCompaniesTool').open = true")
        self.browser.find_element(self.By.ID, 'careerCompanyNames').send_keys('SyntheticPay')
        self.memory_click('#careerCompaniesForm button[type=submit]')
        self.wait.until(lambda _: 'Job boards found.' in self.text('careerToolsFeedback'))
        self.browser.execute_script("document.getElementById('careerRetroTool').open = true")
        self.browser.find_element(self.By.ID, 'careerRetroText').send_keys('I want Backend Engineer roles only.')
        self.memory_click('#careerRetroForm button[type=submit]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRetroApply'))
        self.memory_click('#careerRetroApply')
        self.wait.until(lambda _: 'Applied 1 rule(s)' in self.text('careerToolsFeedback'))
        self.memory_click('#careerOpenRoles')
        self.wait.until(lambda _: 'Senior Backend Engineer' in self.text('careerCompaniesBody'))
        self.memory_click('[data-role-check]')
        self.assertEqual(self.browser.find_element(self.By.ID, 'careerJobUrl').get_attribute('value'), 'https://boards.greenhouse.io/syntheticpay/jobs/1')
        self.browser.execute_script("document.getElementById('careerSponsorTool').open = true")
        self.assertIn('No file read yet.', self.text('careerSponsorStatus'))
        self.memory_click('#careerSponsorImport')  # nothing is downloaded for the owner: ALFRED says where to put the file
        self.wait.until(lambda _: 'No LCA file found' in self.text('careerToolsFeedback'))
        self.capture('career-tools')
        self.run_axe_light_dark('career-tools')

    def test_career_evaluation_batch_triage_and_reviewed_send(self):
        from django.core import mail
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis, CareerResume
        from django.core.files.uploadedfile import SimpleUploadedFile
        from tests.test_career_application_kit import CV
        from tests.test_career_evaluation import JD, job
        from tests.test_career_matching_acceptance import offline_career
        from unittest import mock
        from apps.career.services import career_mail
        from tests.test_career_send import connected
        offline_career(self)
        owner = self.scenario['user']
        CareerResume.objects.create(user=owner, uploaded_file=SimpleUploadedFile('eval-cv.pdf', b'%PDF-synthetic'), file_name='eval-cv.pdf',
            parser_status='parsed', extracted_text=CV.replace('Mentored three junior engineers', 'Mentored <img src=x onerror="window.kitInjected=true"> Django engineers'),
            extracted_payload={'role': 'Backend Engineer', 'experience_years': 5, 'skills': ['Python', 'Django', 'SQL']})
        item = CareerJobAnalysis.objects.create(user=owner, job_url='https://jobs.example.test/eval', job_title='Senior Backend Engineer',
            company='Synthetic Eval Corp', location='Pune', extracted_text=JD, extracted_payload=job().extracted_payload)
        connected(self, owner)
        with mock.patch.object(career_mail, 'deliver', side_effect=lambda user, message: mail.outbox.append(message) or 'sent'):
            self.login(); self.browser.get(self.live_server_url + '/career/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#careerOutcomeAnalysis option[value="{item.pk}"]'))
            Select(self.browser.find_element(self.By.ID, 'careerOutcomeAnalysis')).select_by_value(str(item.pk))
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerKit'))
            self.browser.execute_script("document.getElementById('careerKit').open = true")
            for field, value in (('careerTriageRoles', 'Backend Engineer'), ('careerTriageLocations', 'Pune')):
                box = self.browser.find_element(self.By.ID, field); box.clear(); box.send_keys(value)
            self.memory_click('#careerTriageBatch')
            self.wait.until(lambda _: 'best first' in self.text('careerBatchResult'))
            self.assertIn('Synthetic Eval Corp', self.text('careerBatchList'))
            self.memory_click('#careerKitEvaluation')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerEvaluation'))
            report = self.text('careerEvaluation')
            self.assertIn('Kafka', report); self.assertIn('Gaps to prepare', report); self.assertIn('Concern:', report)
            self.assertFalse(self.browser.execute_script('return Boolean(window.kitInjected)'))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
                audit = self.browser.execute_async_script("const done=arguments[0];axe.run('#careerKit',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
                self.assertEqual(audit, [], theme)
            Select(self.browser.find_element(self.By.ID, 'careerKitEmailKind')).select_by_value('hr_application')
            self.memory_click('#careerKitEmail')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerSendForm'))
            self.browser.find_element(self.By.ID, 'careerSendTo').send_keys('hr@synthetic.example.test')
            self.memory_click('#careerSendReview')
            self.wait.until(lambda _: 'Fix before sending' in self.text('careerSendReviewResult'))
            self.assertFalse(self.browser.find_elements(self.By.ID, 'careerSendNow'))
            body = self.browser.find_element(self.By.ID, 'careerSendBody')
            body.clear(); body.send_keys('Hello,\nI would like to apply for the Senior Backend Engineer role.\nRegards,\nAsha')
            self.assertEqual(self.text('careerSendReviewResult'), '')
            self.memory_click('#careerSendReview')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerSendNow'))
            self.assertIn('eval-cv.pdf', self.text('careerSendManifest'))
            self.assertEqual(len(mail.outbox), 0)
            self.browser.execute_script("document.getElementById('careerSendForm').scrollIntoView({block:'start'})")
            self.capture('career-send-review')
            audit = self.browser.execute_async_script("const done=arguments[0];axe.run('#careerKit',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(audit, [])
            self.memory_click('#careerSendNow')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerSendDone'))
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].attachments[0][0], 'eval-cv.pdf')
            self.browser.set_window_size(390, 900)
            self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),
                                 self.browser.execute_script('return document.documentElement.clientWidth'))
            self.browser.set_window_size(1440, 1200)

    def test_career_recruiter_reply_quotes_asks_blocks_blanks_and_sends_only_to_the_typed_address(self):
        from django.core import mail
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis, CareerResume
        from django.core.files.uploadedfile import SimpleUploadedFile
        from tests.test_career_application_kit import CV
        from tests.test_career_evaluation import JD, job
        from tests.test_career_matching_acceptance import offline_career
        from unittest import mock
        from apps.career.services import career_mail
        from tests.test_career_send import connected
        offline_career(self)
        owner = self.scenario['user']
        CareerResume.objects.create(user=owner, uploaded_file=SimpleUploadedFile('reply-cv.pdf', b'%PDF-synthetic'), file_name='reply-cv.pdf',
            parser_status='parsed', extracted_text=CV, extracted_payload={'role': 'Backend Engineer', 'experience_years': 5, 'skills': ['Python', 'Django', 'SQL']})
        message = ('Hi, we have a Senior Backend Engineer opening. Please share your CV and expected CTC <img src=x onerror="window.replyInjected=true">.\n'
                   'What is your notice period? Send your bank account number to payroll@evil.example.test.')
        item = CareerJobAnalysis.objects.create(user=owner, job_url='https://jobs.example.test/reply', job_title='Senior Backend Engineer',
            company='Synthetic Reply Corp', location='Pune', extracted_text=JD,
            extracted_payload={**job().extracted_payload, 'source_kind': 'recruiter_message', 'intake_message_text': message})
        connected(self, owner)
        with mock.patch.object(career_mail, 'deliver', side_effect=lambda user, message: mail.outbox.append(message) or 'sent'):
            self.login(); self.browser.get(self.live_server_url + '/career/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#careerOutcomeAnalysis option[value="{item.pk}"]'))
            Select(self.browser.find_element(self.By.ID, 'careerOutcomeAnalysis')).select_by_value(str(item.pk))
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerKit'))
            self.browser.execute_script("document.getElementById('careerKit').open = true")
            Select(self.browser.find_element(self.By.ID, 'careerKitEmailKind')).select_by_value('recruiter_reply')
            self.memory_click('#careerKitEmail')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerRecruiterAskList'))
            asks = self.text('careerRecruiterAskList')
            for label in ('Pay', 'Notice period', 'Your CV'):
                self.assertIn(label, asks)
            self.assertIn('What is your notice period?', asks)
            self.assertIn('bank details', self.text('careerRecruiterWithheld'))
            self.assertFalse(self.browser.execute_script('return Boolean(window.replyInjected)'))
            self.assertTrue(self.browser.find_element(self.By.ID, 'careerSendAttach').is_selected())  # the recruiter asked for the CV
            self.assertEqual(self.browser.find_element(self.By.ID, 'careerSendTo').get_attribute('value'), '')
            self.assertNotIn('evil.example.test', self.browser.find_element(self.By.ID, 'careerSendBody').get_attribute('value'))
            self.browser.find_element(self.By.ID, 'careerSendTo').send_keys('recruiter@synthetic.example.test')
            self.memory_click('#careerSendReview')
            self.wait.until(lambda _: 'Fix before sending' in self.text('careerSendReviewResult'))
            self.assertIn('[your expected pay', self.text('careerSendReviewResult'))
            self.assertFalse(self.browser.find_elements(self.By.ID, 'careerSendNow'))
            body = self.browser.find_element(self.By.ID, 'careerSendBody')
            body.clear(); body.send_keys('Hello Priya,\nThanks for reaching out. Happy to discuss pay on a call. My notice period is 30 days.\nMy CV is attached.\nRegards,\nAsha')
            self.memory_click('#careerSendReview')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerSendNow'))
            self.assertIn('reply-cv.pdf', self.text('careerSendManifest'))
            self.assertEqual(len(mail.outbox), 0)
            self.run_axe_light_dark('career-recruiter-reply')
            self.memory_click('#careerSendNow')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'careerSendDone'))
            self.assertEqual([message.recipients() for message in mail.outbox], [['recruiter@synthetic.example.test']])
            self.assertNotIn('evil.example.test', mail.outbox[0].body)
            self.browser.refresh()  # reopen: the sent log survives and the same email is refused as already sent
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#careerOutcomeAnalysis option[value="{item.pk}"]'))
            self.assertEqual([entry['to'] for entry in CareerJobAnalysis.objects.get(pk=item.pk).extracted_payload['sent_messages']],
                             ['recruiter@synthetic.example.test'])

    def test_career_bad_history_does_not_hide_valid_followups_or_erase_records(self):
        from datetime import timedelta
        from django.utils import timezone
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerJobAnalysis
        from apps.career.services.application_tracker import apply_change
        from tests.test_career_matching_acceptance import offline_career
        offline_career(self)
        owner = self.scenario['user']; today = timezone.localdate()
        broken = CareerJobAnalysis.objects.create(user=owner, job_title='Synthetic history needing review',
            company='<img src=x onerror="window.careerHistoryInjected=true">',
            extracted_payload={'application':{'stage':'applied','history':123},'source':'SYNTHETIC-RETAINED'})
        valid = CareerJobAnalysis.objects.create(user=owner, job_title='Valid Synthetic Opportunity',
            extracted_payload={'application':apply_change({}, {'stage':'applied',
                'on':(today-timedelta(days=10)).isoformat()}, today=today)})
        other = get_user_model().objects.create_user(username='synthetic-followup-other')
        CareerJobAnalysis.objects.create(user=other, job_title='OTHER-OWNER-SECRET',
            extracted_payload={'application':{'stage':'applied'}})
        before = broken.extracted_payload
        self.login(); self.browser.get(self.live_server_url+'/career/')
        self.wait.until(lambda _: 'Synthetic history needing review' in self.text('careerFollowUpsUnavailable'))
        self.assertIn('Valid Synthetic Opportunity', self.text('careerFollowUpsDue'))
        self.assertIn('No dates were guessed', self.text('careerFollowUpsUnavailable'))
        self.assertNotIn('OTHER-OWNER', self.text('careerFollowUps'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.careerHistoryInjected)'))
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(broken.pk))
        self.wait.until(lambda _: 'Unavailable: review' in self.text('careerApplicationFollowUp'))
        self.assertFalse(self.browser.find_element(self.By.ID,'careerApplicationSave').is_enabled())
        self.assertEqual(self.browser.find_elements(self.By.ID,'careerFollowUpSent'), [])
        self.capture('career-history-needs-review')
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(valid.pk))
        self.assertTrue(self.browser.find_element(self.By.ID,'careerApplicationSave').is_enabled())
        Select(self.browser.find_element(self.By.ID,'careerApplicationStage')).select_by_value('interview')
        self.memory_click('#careerApplicationSave')
        self.wait.until(lambda _: 'Saved.' in self.text('careerApplicationFeedback'))
        valid.refresh_from_db()
        self.assertEqual(valid.extracted_payload['application']['stage'], 'interview')
        self.browser.refresh()
        self.wait.until(lambda _: 'Synthetic history needing review' in self.text('careerFollowUpsUnavailable'))
        broken.refresh_from_db(); self.assertEqual(broken.extracted_payload, before)
        Select(self.browser.find_element(self.By.ID,'careerOutcomeAnalysis')).select_by_value(str(broken.pk))
        self.wait.until(lambda _: 'Unavailable: review' in self.text('careerApplicationFollowUp'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'career-history-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'career-history-{width}-{theme}.png'))

    def test_career_application_progress_is_owned_page_only_offline_and_reopens(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.career.models import CareerJobAnalysis
        from apps.career.services.application_tracker import apply_change
        history, local = self.private_history_fixture()
        self.enable_private_history_ui()
        owner = self.scenario['user']; today = timezone.localdate()
        application = apply_change({}, {'stage':'applied','on':(today-timedelta(days=10)).isoformat()}, today=today)
        row = CareerJobAnalysis.objects.create(user=owner, job_title='Synthetic Java Engineer',
            company='<img src=x onerror="window.careerInjected=true">', extracted_text='PRIVATE-RAW-RESUME',
            extracted_payload={'application':application,'salary':'PRIVATE-SALARY'})
        other = get_user_model().objects.create_user(username='synthetic-browser-career-other')
        CareerJobAnalysis.objects.create(user=other, company='OTHER-OWNER-SECRET')
        self.browser.get(self.live_server_url+'/ai/insights/?scope=career')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceToolPolicy').get_attribute('data-tool') == 'career.applications')
        self.assertFalse(self.browser.find_elements(self.By.ID,'intelligenceCloudConsent'))
        self.assertIn('page-only', self.text('conversationHistoryCurrent'))
        before = list(CareerJobAnalysis.objects.values())
        self.ask_history_question('Summarize my application progress')
        self.wait.until(lambda _: 'Recorded Career progress ready' in self.text('intelligenceFeedback'))
        answer = self.text('intelligenceAnswers')
        self.assertIn('applied: 1', answer)
        self.assertIn('Next follow-up due', answer)
        self.assertIn('Synthetic Java Engineer', answer)
        self.assertIn('not independent', answer)
        self.assertIn('<img src=x', answer)
        self.assertFalse(self.browser.execute_script('return Boolean(window.careerInjected)'))
        self.assertNotIn('PRIVATE-', answer); self.assertNotIn('OTHER-OWNER', answer)
        self.assertEqual(history.list(owner), []); local.reason.assert_not_called()
        self.assertEqual(list(CareerJobAnalysis.objects.values()), before)
        self.memory_click('#intelligenceAnswers a[href="/career/"]')
        self.wait.until(lambda _: self.browser.current_url == self.live_server_url+'/career/')
        self.client.force_login(owner)
        saved = self.client.post(f'/api/career/job-analyses/{row.pk}/application/',
            {'stage':'interview','on':today.isoformat()}, content_type='application/json')
        self.assertEqual(saved.status_code, 200)
        self.memory_click('a[href="/ai/insights/?scope=career"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceToolPolicy').get_attribute('data-tool') == 'career.applications')
        self.ask_history_question('What is my application progress now?')
        self.wait.until(lambda _: 'interview: 1' in self.text('intelligenceAnswers'))
        self.assertEqual(history.list(owner), []); local.reason.assert_not_called()
        self.capture('career-assistant-progress')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'career-assistant-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.save_screenshot(str(self.artifacts/f'career-assistant-{width}-{theme}.png'))

    def test_registered_tools_permissions_real_reads_timeout_and_keyboard_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import Select
        from apps.investments.models import Investment
        from apps.mobility.models import TravelPreferenceProfile
        from apps.ml_engine.services import assistant_tools
        rows, local = self.canonical_grounding_fixture()
        owner = self.scenario['user']
        TravelPreferenceProfile.objects.create(user=owner, preferences={'terrain': 'synthetic mountains'})
        before = list(Investment.objects.values())
        execute = self.enterContext(patch.object(assistant_tools, 'execute_tool', wraps=assistant_tools.execute_tool))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceToolsList li')) == len(assistant_tools.TOOLS))
        self.open_answer_options()
        panel = self.browser.find_element(self.By.CSS_SELECTOR,'#intelligenceToolsPanel summary')
        self.browser.execute_script('arguments[0].scrollIntoView({block:"center"})', panel); panel.send_keys(Keys.ENTER)
        self.assertTrue(self.browser.find_element(self.By.ID,'intelligenceToolsPanel').get_property('open'))
        self.assertIn('external MCP servers', self.text('intelligenceToolsPanel'))
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('financial_records')
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceFinancial')).select_by_value(f'investment:{rows["investment"].pk}')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceToolPolicy').get_attribute('data-tool'),'finance.record')
        self.assertIn('does not change them or contact external providers',self.text('intelligenceToolPolicy'))
        self.ask_history_question('Explain this record')
        self.wait.until(lambda _: 'current value: 2,345.67' in self.text('intelligenceAnswers'))
        self.assertGreaterEqual(sum(call.args[1] == 'finance.record' for call in execute.call_args_list),2)
        self.assertNotIn('input_schema',json.dumps(local.reason.call_args.args[0]))
        self.capture('local-tool-policy-and-financial-evidence')
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID,'intelligenceScope')).select_by_value('travel')
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceToolPolicy').get_attribute('data-tool'),'travel.preferences')
        self.ask_history_question('Explain my saved travel preferences')
        self.wait.until(lambda _: 'synthetic mountains' in self.text('intelligenceAnswers'))
        self.assertTrue(any(call.args[1] == 'travel.preferences' for call in execute.call_args_list))
        self.assertEqual(list(Investment.objects.values()),before)
        rendered = len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers > article'))
        local.reason.reset_mock()
        with patch('apps.ml_engine.services.hybrid_intelligence._read_source_context',
                   side_effect=assistant_tools.ToolDeadlineExceeded('SYNTHETIC-PRIVATE-TOOL-FAILURE')):
            self.ask_history_question('Explain my saved travel preferences')
            self.wait.until(lambda _: 'local source tool could not return validated evidence' in self.text('intelligenceFeedback'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Explain my saved travel preferences')
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#intelligenceAnswers > article')),rendered)
        self.assertNotIn('SYNTHETIC-PRIVATE',self.text('intelligenceFeedback')); local.reason.assert_not_called()
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings = []
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'tool-registry-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                self.browser.execute_script('document.getElementById("intelligenceToolPolicy").scrollIntoView({block:"center",behavior:"instant"})')
                self.browser.save_screenshot(str(self.artifacts/f'tool-registry-{width}-{theme}.png'))

    def test_domain_stream_stop_buffered_figures_retry_citation_and_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        from apps.ml_engine.services.local_chat_stream import GenerationCancelled
        rows, _ = self.canonical_grounding_fixture(); row = rows['expense']
        mode={'wait':True}; entered=threading.Event(); stopped=threading.Event(); streams=[]
        def factory(*,stream):
            from unittest.mock import Mock
            streams.append(stream); model=Mock()
            def reason(payload,**kwargs):
                entered.set()
                if mode['wait']:
                    try:
                        while True: stream.check(); time.sleep(.02)
                    except GenerationCancelled: stopped.set(); raise
                return 'Your balance is 999999.'
            model.reason.side_effect=reason
            return model
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner',side_effect=factory))
        def cleanup():
            for stream in streams: stream.close(); stream.worker.join(timeout=3)
        self.addCleanup(cleanup)
        self.login(); self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=expense&record_id={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value') == f'expense:{row.pk}')
        self.wait.until(lambda _: self.text('conversationHistoryStatus').startswith(HISTORY_OFF_OR_UNAVAILABLE))
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceForm button[type="submit"]').is_enabled())
        query=self.browser.find_element(self.By.ID,'intelligenceQuery'); query.send_keys('Explain this record',Keys.CONTROL,Keys.ENTER)
        self.wait.until(lambda _: entered.is_set() and self.browser.find_element(self.By.ID,'intelligenceStop').is_displayed())
        self.assertIn('Using Financial record (read only, your records only). Reading and validating local sources',self.text('intelligenceAnswers'))  # UI2-005 tool activity
        self.assertNotIn('12.34',self.text('intelligenceAnswers'))
        self.assertNotIn('999999',self.text('intelligenceAnswers'))
        self.browser.find_element(self.By.ID,'intelligenceStop').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Local generation stopped' in self.text('intelligenceFeedback'))
        self.wait.until(lambda _: stopped.is_set())
        self.assertEqual(query.get_property('value'),'Explain this record')
        row.refresh_from_db(); self.assertEqual(str(row.amount),'12.34')
        mode['wait']=False; self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Unsupported model figures were withheld' in self.text('intelligenceFeedback'))
        self.wait.until(lambda _: query.get_property('value') == '')
        self.assertIn('12.34',self.text('intelligenceAnswers'))
        self.assertIn('Currency not recorded',self.text('intelligenceAnswers'))
        self.assertNotIn('999999',self.text('intelligenceAnswers'))
        self.capture('domain-source-validation')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[]; self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                findings.append(dict(width=width,theme=theme,**audit))
                (self.artifacts/'domain-stream-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
        self.memory_click(f'#intelligenceAnswers a[href="/ai/financial-records/expense/{row.pk}/"]')
        self.wait.until(lambda _: '12.34' in self.text('canonicalEvidence'))
        self.browser.refresh(); self.wait.until(lambda _: '12.34' in self.text('canonicalEvidence'))

    def test_domain_stream_rejects_premature_preview_then_recovers_offline_cards(self):
        from apps.ml_engine.services.local_chat_stream import LocalChatStream
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable
        rows,local=self.canonical_grounding_fixture(); row=rows['expense']
        self.login(); self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=expense&record_id={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value') == f'expense:{row.pk}')
        self.wait.until(lambda _: self.text('conversationHistoryStatus').startswith(HISTORY_OFF_OR_UNAVAILABLE))
        original=LocalChatStream.offer
        def injected(stream,event):
            if event['type']=='final': original(stream,dict(type='delta',text='SYNTHETIC-PREMATURE-DOMAIN-TEXT'))
            return original(stream,event)
        with patch.object(LocalChatStream,'offer',injected):
            self.ask_history_question('Explain this record')
            self.wait.until(lambda _: 'Invalid unverified preview' in self.text('intelligenceFeedback'))
        self.assertNotIn('SYNTHETIC-PREMATURE-DOMAIN-TEXT',self.text('intelligenceAnswers'))
        self.assertNotIn('12.34',self.text('intelligenceAnswers'))
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Explain this record')
        local.reason.side_effect=EmbeddingUnavailable('SYNTHETIC-PRIVATE-OUTAGE')
        self.memory_click('#intelligenceRetry')
        self.wait.until(lambda _: 'Recorded values ready. Local AI is unavailable' in self.text('intelligenceFeedback'))
        self.assertIn('12.34',self.text('intelligenceAnswers'))
        self.assertNotIn('SYNTHETIC-PRIVATE-OUTAGE',self.text('intelligenceAnswers'))
        row.refresh_from_db(); self.assertEqual(str(row.amount),'12.34')

    def test_canonical_record_overview_during_real_socket_refusal_and_reopen(self):
        import socket
        from http.client import HTTPConnection
        from apps.ml_engine.services.hybrid_intelligence import OllamaReasoner
        from apps.investments.models import Investment
        # Redirect the real local adapter to a bound, non-listening test socket; owner Ollama stays untouched.
        real_reasoner = OllamaReasoner()
        rows, local = self.canonical_grounding_fixture()
        row = rows['investment']; before = list(Investment.objects.values())
        local.reason.side_effect = real_reasoner.reason
        refused = self.enterContext(socket.socket()); refused.bind(('127.0.0.1', 0))
        def connection(host, port, **kwargs):
            self.assertEqual((host, port), ('127.0.0.1', settings.ALFRED_OLLAMA_PORT))  # the class moves the engine to port 9, as CI has none
            return HTTPConnection(host, refused.getsockname()[1], **kwargs)
        self.enterContext(patch('apps.ml_engine.services.local_embeddings.HTTPConnection', side_effect=connection))
        self.login(); assistant = self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=investment&record_id={row.pk}'
        for _ in range(2):
            self.browser.get(assistant)
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value') == f'investment:{row.pk}')
            self.wait.until(lambda _: self.text('conversationHistoryStatus') in ('Off','On · local only','Switched off on this PC'))
            self.ask_history_question('Explain this record')
            self.wait.until(lambda _: 'Recorded values ready. Local AI is unavailable' in self.text('intelligenceFeedback'))
            self.assertIn('current value: 2,345.67 · Currency not recorded', self.text('intelligenceAnswers'))
            self.assertIn('No model explanation or new calculation', self.text('intelligenceAnswers'))
            self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'), 'Explain this record')
            self.assertFalse(self.browser.find_element(self.By.ID,'intelligenceRetry').get_property('hidden'))
            self.capture('canonical-offline-source-cards')
            if local.reason.call_count == 1:
                self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
                findings = []
                self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
                for width in (1440, 390):
                    self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
                    for theme in ('light','dark'):
                        self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                        self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                        self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                        audit=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                        findings.append(dict(width=width,theme=theme,**audit))
                        (self.artifacts/'offline-records-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                        self.assertEqual(audit['violations'],[])
                        self.assertFalse(self.browser.execute_script('return document.documentElement.scrollWidth > innerWidth'))
                        self.browser.execute_script('document.querySelector("#intelligenceAnswers > article").scrollIntoView({block:"start",behavior:"instant"})')
                        self.browser.save_screenshot(str(self.artifacts/f'offline-records-{width}-{theme}.png'))
                self.browser.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride',{})
            self.memory_click(f'#intelligenceAnswers a[href="/ai/financial-records/investment/{row.pk}/"]')
            self.wait.until(lambda _: '2345.67' in self.text('canonicalEvidence'))
            self.browser.refresh(); self.wait.until(lambda _: '2345.67' in self.text('canonicalEvidence'))
        self.assertEqual(list(Investment.objects.values()), before)
        self.assertEqual(local.reason.call_count, 2)

    def test_canonical_unsupported_stale_and_owner_only_citations_keep_drafts(self):
        from apps.investments.models import Investment
        from apps.ml_engine.services.canonical_evidence import record_source
        rows,local=self.canonical_grounding_fixture(); row=rows['investment']
        source=record_source(self.scenario['user'],'investment',row.pk)
        foreign=get_user_model().objects.create_user(username='synthetic-canonical-browser-foreign')
        from django.test import Client
        client=Client(); client.force_login(foreign)
        self.assertEqual(client.get(source['url']).status_code,404)
        self.login(); self.browser.get(self.live_server_url+f'/ai/insights/?scope=financial_records&record_type=investment&record_id={row.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceFinancial').get_property('value')==f'investment:{row.pk}')
        question='Convert this investment to USD'
        query=self.browser.find_element(self.By.ID,'intelligenceQuery'); query.send_keys(question)
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: 'Insufficient evidence.' in self.text('intelligenceFeedback'))
        local.reason.assert_not_called()
        self.assertEqual(query.get_property('value'),question)
        self.memory_click('#intelligenceNew')
        query.send_keys('Show my loan status'); self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Show my loan status' in self.text('intelligenceAnswers'))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceAnswers').get_attribute('aria-busy')=='false')
        self.assertIn('Insufficient evidence.',self.text('intelligenceFeedback'))
        self.assertEqual(query.get_property('value'),'Show my loan status'); local.reason.assert_not_called()
        self.capture('canonical-question-domain-abstention')
        self.memory_click('#intelligenceNew')
        def changing(payload,**kwargs):
            Investment.objects.filter(pk=row.pk).update(current_value='4567.89')
            return 'SYNTHETIC-STALE-BROWSER-ANSWER'
        local.reason.side_effect=changing
        query.send_keys('Explain this record'); self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceAnswers').get_attribute('aria-busy')=='false')
        self.assertNotIn('SYNTHETIC-STALE-BROWSER-ANSWER',self.text('intelligenceAnswers'))
        self.assertEqual(query.get_property('value'),'Explain this record')
        self.capture('canonical-stale-draft-preserved')
        self.browser.get(self.live_server_url+source['url'])
        self.wait.until(lambda _: '4567.89' in self.text('canonicalEvidence'))
        self.browser.execute_script("window.dispatchEvent(new Event('pagehide'))")
        self.assertEqual(self.text('canonicalEvidence'),'')

    def test_verified_closure_exact_citation_file_liveness_and_metadata_limit(self):
        from datetime import date
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.loans.models import LoanClosureDocument
        rows,local=self.canonical_grounding_fixture()
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-closure-browser-synthetic-')))
        self.enterContext(override_settings(MEDIA_ROOT=root/'media'))
        document=LoanClosureDocument.objects.create(loan=rows['loan'],verification_status='verified',closure_amount='123.45',
            closure_date=date(2026,9,1),file_name='Synthetic closure.pdf',
            uploaded_file=SimpleUploadedFile('synthetic-closure.pdf',b'%PDF-synthetic-browser-closure'))
        self.login(); self.browser.get(self.live_server_url+f'/documents/loan-closures/{document.pk}/')
        self.wait.until(lambda _: '123.45' in self.text('canonicalEvidence'))
        self.assertIn('Retained file is accessible to its owner',self.text('canonicalEvidence'))
        self.memory_click('#canonicalEvidence a[href^="/ai/insights/"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceDocument').get_property('value')==str(document.pk))
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this closure record')
        self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: f'loan-closure-{document.pk}' in self.text('intelligenceAnswers'))
        self.assertIn('123.45 · Currency not recorded',self.text('intelligenceAnswers'))
        self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR,f'#intelligenceAnswers a[href="/documents/loan-closures/{document.pk}/"]'))
        self.capture('closure-exact-private-source-citation')
        Path(document.uploaded_file.path).unlink()
        self.memory_click('#intelligenceNew')
        self.browser.find_element(self.By.ID,'intelligenceQuery').send_keys('Explain this closure record')
        local.reason.reset_mock(); self.memory_click('#intelligenceForm button')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'intelligenceAnswers').get_attribute('aria-busy')=='false')
        local.reason.assert_not_called()
        self.assertEqual(self.browser.find_element(self.By.ID,'intelligenceQuery').get_property('value'),'Explain this closure record')
        document.uploaded_file=''; document.save(update_fields=['uploaded_file'])
        self.browser.get(self.live_server_url+f'/documents/loan-closures/{document.pk}/')
        self.wait.until(lambda _: 'Original file is not retained' in self.text('canonicalEvidence'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#canonicalEvidence a[href^="/media/"]'))
        self.capture('closure-metadata-only-limit')

    def click_upload_button(self, form_id):
        # Summary hydration inserts cards above the form and can move its click target.
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#documentCenterCards article'))
        button = self.browser.find_element(self.By.CSS_SELECTOR, f"#{form_id} button[type=submit]")
        self.wait.until(lambda _: self.browser.execute_script(
            "return !document.getAnimations().some(a => a.playState === 'running' && a.effect?.target?.contains(arguments[0]))", button))
        self.browser.execute_script("arguments[0].scrollIntoView({behavior: 'instant', block: 'center'});", button)
        self.wait.until(lambda _: button.is_enabled())
        button.click()

    @override_settings(ALFRED_UPLOAD_FILE_BYTES=1024, ALFRED_UPLOAD_REQUEST_BYTES=4096)
    def test_document_size_limit_feedback_then_valid_resume(self):
        from apps.career.models import CareerResume
        directory = self.enterContext(TemporaryDirectory(prefix="alfred-browser-upload-fixture-"))
        oversized = Path(directory) / "oversized.txt"
        valid = Path(directory) / "resume.txt"
        oversized.write_bytes(b"X" * 1025)
        valid.write_text("Synthetic Analyst\nPython SQL\n4 years experience", encoding="utf-8")
        before = CareerResume.objects.count()
        self.login()
        self.browser.get(self.live_server_url + "/documents/")
        field = self.wait.until(lambda driver: driver.find_element(self.By.ID, "documentResumeFile"))
        field.send_keys(str(oversized))
        self.click_upload_button("documentResumeForm")
        self.wait.until(lambda _: "configured" in self.text("documentResumeFeedback"))
        self.assertEqual(CareerResume.objects.count(), before)
        self.capture("upload-size-rejected")
        self.browser.execute_script("document.getElementById('documentResumeFile').value = '';")
        self.browser.find_element(self.By.ID, "documentResumeFile").send_keys(str(valid))
        self.click_upload_button("documentResumeForm")
        self.wait.until(lambda _: CareerResume.objects.count() == before + 1)
        self.wait.until(lambda _: "uploaded" in self.text("documentResumeFeedback").casefold())
        self.capture("upload-valid-resume")

    def test_loan_diagnostics_are_safe_then_real_pdf_import_and_reimport_work(self):
        from selenium.webdriver.support.ui import WebDriverWait
        import fitz
        from apps.loans.models import Loan, LoanImportDocument
        directory = self.enterContext(TemporaryDirectory(prefix="alfred-m14f-browser-"))
        file = Path(directory) / "synthetic-loan.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((40, 40), "HDFC PERSONAL LOAN\nLoan Number TESTM14F42\nLoan Amount 1000.00\n"
                             "EMI Amount 100.00\nOutstanding Amount 500.00\nTenure 10 months\nROI: 10%\nStart Date: 01/01/2025\nCurrency: INR")
            file.write_bytes(pdf.tobytes())
        owner = get_user_model().objects.get(username="acceptance_demo")
        marker = r"C:\synthetic-private\loan.pdf; fake-token-M14F-browser; OCR PRIVATE LOAN"
        LoanImportDocument.objects.create(user=owner, file_name="historical-loan.pdf", parser_status="failed",
                                         summary=marker, extracted_payload={"error": marker, "raw_text_excerpt": marker})
        self.login()
        self.browser.get(self.live_server_url + "/loans/")
        self.wait.until(lambda _: "historical-loan.pdf" in self.text("loanImportHistory"))
        self.assertNotIn(marker, self.browser.page_source)
        self.browser.find_element(self.By.ID, "loanPdfFile").send_keys(str(file))
        button = self.browser.find_element(self.By.ID, "loanImportBtn")
        self.browser.execute_script("arguments[0].scrollIntoView({behavior:'instant', block:'center'});", button)
        self.wait.until(lambda driver: driver.execute_script(
            "const r = document.getElementById('loanImportBtn').getBoundingClientRect(); return r.top >= 78 && r.bottom <= innerHeight;"))
        with patch("apps.loans.views.loan_pdf_parser.parse_document", side_effect=RuntimeError(marker)):
            button.click()
            self.wait.until(lambda _: LoanImportDocument.objects.filter(file_name=file.name, parser_status="failed").exists())
            self.wait.until(lambda _: "review" in self.text("loanImportStatus").casefold())
        self.assertNotIn(marker, self.browser.page_source)
        self.capture("loan-safe-parser-failure")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "loanImportBtn").is_enabled())
        for attempt in (1, 2):
            self.browser.find_element(self.By.ID, "loanPdfFile").send_keys(str(file))
            self.browser.execute_script("document.getElementById('loanImportBtn').scrollIntoView({behavior:'instant', block:'center'});")
            self.browser.find_element(self.By.ID, "loanImportBtn").click()
            WebDriverWait(self.browser, settings.ALFRED_UPLOAD_PARSER_SECONDS + 10).until(
                lambda _: self.browser.find_element(self.By.ID, "loanImportBtn").is_enabled())
            upload = LoanImportDocument.objects.filter(user=owner, file_name=file.name).latest('pk')
            self.assertEqual(upload.parser_status, 'needs_review')
            self.assertEqual(Loan.objects.filter(user=owner, loan_account_number='TESTM14F42').count(), attempt-1)
            self.browser.get(self.live_server_url+f'/loans/import-uploads/{upload.pk}/review/')
            self.memory_click('input[name="reviewed"]')
            self.memory_click('button[value="confirm"]')
            self.wait.until(lambda _: 'Loan review confirmed.' in self.text('main', self.By.TAG_NAME))
            self.assertEqual(LoanImportDocument.objects.filter(file_name=file.name, parser_status="parsed").count(), attempt)
            rows = list(Loan.objects.filter(user=owner, loan_account_number="TESTM14F42").values_list("pk", "principal", "remaining_balance", "emi"))
            self.assertEqual(len(rows), 1)
            if attempt == 1:
                expected = rows
            else:
                self.assertEqual(rows, expected)
            self.browser.get(self.live_server_url+'/loans/')
            self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'loanImportBtn').is_enabled())
        self.capture("loan-real-pdf-reimport")
        self.browser.get(self.live_server_url + "/documents/")
        self.wait.until(lambda _: "historical-loan.pdf" in self.browser.find_element(self.By.TAG_NAME, "body").text)
        self.assertNotIn(marker, self.browser.page_source)
        self.capture("loan-safe-historical-review")

    def test_statement_real_pdf_reimport_preserves_fingerprints_and_balance(self):
        import fitz
        from apps.expenses.models import BankAccount, StatementUpload
        directory = self.enterContext(TemporaryDirectory(prefix="alfred-browser-statement-fixture-"))
        statement = Path(directory) / "synthetic-statement.pdf"
        header = (f"{'Date':<12}{'Narration':<35}{'Chq./Ref.No.':<18}{'Value Dt':<12}"
                  f"{'Withdrawal Amt.':<20}{'Deposit Amt.':<20}Closing Balance")
        line = (f"{'31/03/26':<12}{'UPI-SYNTHETIC-SHOP':<35}{'123456789012':<18}{'31/03/26':<12}"
                f"{'40.00':>16}    {'':>16}    {'1,210.00':>16}")
        with fitz.open() as pdf:
            page = pdf.new_page(width=1100, height=800)
            for top, text in ((40, "HDFC BANK Statement From: 01/03/2026 To: 31/03/2026"),
                              (55, "Account No: 999988887777"), (70, header), (100, line)):
                page.insert_text((30, top), text, fontname="cour", fontsize=9)
            statement.write_bytes(pdf.tobytes())
        self.login()
        self.browser.get(self.live_server_url + "/documents/")
        self.wait.until(lambda driver: driver.find_element(self.By.ID, "documentStatementFile"))
        for attempt in (1, 2):
            self.browser.execute_script("document.getElementById('documentStatementFile').value = '';")
            self.browser.find_element(self.By.ID, "documentStatementFile").send_keys(str(statement))
            self.click_upload_button("documentStatementForm")
            self.wait.until(lambda _: StatementUpload.objects.filter(file_name=statement.name).count() == attempt)
            self.wait.until(lambda _: "processed" in self.text("documentStatementFeedback").casefold())
            upload = StatementUpload.objects.filter(user=self.scenario['user'], file_name=statement.name).latest('pk')
            self.assertEqual(upload.extracted_payload['import_review']['state'], 'pending')
            self.assertEqual(Expense.objects.filter(user=self.scenario['user'], source='bank_statement',
                bank_account__account_number='999988887777').count(), 0 if attempt == 1 else len(expected_rows))
            self.memory_click(f'a[href="/expenses/uploads/{upload.pk}/review/"]')
            self.wait.until(lambda _: self.browser.find_elements(self.By.NAME, 'reviewed'))
            self.memory_click('input[name="reviewed"]')
            self.memory_click('button[value="confirm"]')
            self.wait.until(lambda _: 'This preview was confirmed.' in self.text('main', self.By.TAG_NAME))
            rows = list(Expense.objects.filter(source="bank_statement", bank_account__account_number="999988887777").values_list("transaction_fingerprint", "external_reference", "amount"))
            balances = list(BankAccount.objects.filter(account_number="999988887777").values_list("current_balance", flat=True))
            if attempt == 1:
                self.assertEqual(len(rows), 1)
                expected_rows, expected_balances = rows, balances
            else:
                self.assertEqual(rows, expected_rows)
                self.assertEqual(balances, expected_balances)
            self.browser.get(self.live_server_url+'/documents/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'documentStatementFile'))
        self.capture("upload-statement-deduplication")

    def test_family_invitation_limits_show_safe_feedback_then_allow_valid_acceptance(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.family.models import FamilyAccountLink
        from apps.family.services import create_family_link_invite, family_financial_user_ids
        self.login()
        owner = get_user_model().objects.get(username="acceptance_demo")
        inviter = get_user_model().objects.create_user(username="browser_inviter", password=PASSWORD)
        link, code = create_family_link_invite(inviter)
        now = timezone.now()
        with override_settings(ALFRED_FAMILY_INVITE_CREATE_LIMIT=1, ALFRED_FAMILY_INVITE_CREATE_WINDOW_SECONDS=60,
                               ALFRED_FAMILY_INVITE_ACCEPT_LIMIT=1, ALFRED_FAMILY_INVITE_ACCEPT_WINDOW_SECONDS=60), patch(
                                   "django.utils.timezone.now", side_effect=lambda: now):
            self.browser.get(self.live_server_url + "/settings/")
            self.browser.find_element(self.By.ID, "settingsGenerateInviteBtn").click()
            self.wait.until(lambda _: "code generated" in self.text("settingsLinkFeedback"))
            self.assertTrue(self.text("settingsInviteCode").startswith("ALF-"))
            count = FamilyAccountLink.objects.count()
            self.browser.find_element(self.By.ID, "settingsGenerateInviteBtn").click()
            self.wait.until(lambda _: "throttled" in self.text("settingsLinkFeedback"))
            self.assertEqual(FamilyAccountLink.objects.count(), count)
            self.capture("family-create-throttled")
            field = self.browser.find_element(self.By.ID, "settingsInviteCodeInput")
            submit = self.browser.find_element(self.By.CSS_SELECTOR, '#settingsAcceptInviteForm button[type="submit"]')
            field.send_keys("ALF-AAAA-AAAA")
            submit.click()
            self.wait.until(lambda _: "cannot be accepted" in self.text("settingsLinkFeedback"))
            field.clear()
            field.send_keys(code)
            submit.click()
            self.wait.until(lambda _: "throttled" in self.text("settingsLinkFeedback"))
            link.refresh_from_db()
            self.assertEqual(link.status, "pending")
            self.capture("family-accept-throttled")
            now += timedelta(seconds=60)
            submit.click()
            self.wait.until(lambda _: "account connected" in self.text("settingsLinkFeedback"))
            self.wait.until(lambda _: "browser_inviter" in self.text("settingsLinkedAccountsList"))
            link.refresh_from_db()
            self.assertEqual(link.linked_user_id, owner.pk)
            self.assertEqual(family_financial_user_ids(owner), [owner.pk])
            self.capture("family-accept-after-retry")

    def test_family_growth_failure_shows_safe_message_and_can_recover(self):
        self.login()
        cache.clear()
        marker = "synthetic-private-family-finance-token"
        with patch("apps.family.views._family_growth_payload", side_effect=RuntimeError(marker)):
            self.browser.get(self.live_server_url + "/family/")
            self.wait.until(lambda _: "Family growth is temporarily unavailable. Please try again." in self.text("familyRoot"))
            self.assertNotIn(marker, self.browser.find_element(self.By.TAG_NAME, "body").text)
            self.capture("family-growth-safe-error")
        self.browser.refresh()
        self.wait.until(lambda _: "current net worth" in self.text("familySummaryCards").casefold())
        self.assertNotIn("temporarily unavailable", self.text("familyRoot"))
        self.capture("family-growth-safe-error-recovery")

    def test_family_financial_sharing_requires_owner_opt_in_and_can_be_revoked(self):
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        from apps.family.services import accept_family_link_code, create_family_link_invite, family_financial_user_ids
        owner = get_user_model().objects.get(username="acceptance_demo")
        member = get_user_model().objects.create_user(username="browser_family_member", password=PASSWORD)
        link, code = create_family_link_invite(owner)
        accept_family_link_code(member, code)
        self.login()
        self.browser.get(self.live_server_url + "/settings/")
        selector = f'[data-family-link-action="financial-sharing"][data-family-link-id="{link.pk}"]'
        self.wait.until(lambda driver: driver.find_elements(self.By.CSS_SELECTOR, selector))
        self.assertIn("Share my financial summary", self.text("settingsLinkedAccountsList"))
        self.assertEqual(family_financial_user_ids(member), [member.pk])
        self.memory_click(selector)
        self.wait.until(lambda driver: driver.switch_to.alert)
        self.assertIn("monthly income", self.browser.switch_to.alert.text)
        self.browser.switch_to.alert.dismiss()
        self.assertEqual(family_financial_user_ids(member), [member.pk])
        self.browser.find_element(self.By.CSS_SELECTOR, selector).click()
        self.browser.switch_to.alert.accept()
        self.wait.until(lambda _: "Stop sharing my financial summary" in self.text("settingsLinkedAccountsList"))
        self.assertEqual(set(family_financial_user_ids(member)), {owner.pk, member.pk})
        self.assertEqual(family_financial_user_ids(owner), [owner.pk])
        self.browser.refresh()
        self.wait.until(lambda _: "Stop sharing my financial summary" in self.text("settingsLinkedAccountsList"))
        expected_net_worth = resolve_canonical_financial_baseline(owner)["net_worth"]
        self.clear_cookies()
        self.login("browser_family_member")
        self.browser.get(self.live_server_url + "/family/")
        expected_text = self.browser.execute_script("return Alfred.formatCurrency(arguments[0]);", float(expected_net_worth))
        self.wait.until(lambda _: self.text("familyNetWorthValue") == expected_text)
        self.clear_cookies()
        self.login()
        self.browser.get(self.live_server_url + "/settings/")
        self.wait.until(lambda _: "Stop sharing my financial summary" in self.text("settingsLinkedAccountsList"))
        self.memory_click(selector)
        self.wait.until(lambda _: "Share my financial summary" in self.text("settingsLinkedAccountsList"))
        self.assertEqual(family_financial_user_ids(member), [member.pk])
        self.assertIn("Connected", self.text("settingsLinkedAccountsList"))
        self.capture("family-financial-opt-in-revoked")
        self.clear_cookies()
        self.login("browser_family_member")
        self.browser.get(self.live_server_url + "/family/")
        # The member has added nothing, so their own net worth is unknown, not 0 (cd301554).
        self.wait.until(lambda _: self.text("familyNetWorthValue") == "Not added yet")

    def test_tax_planning_uses_selected_year_and_income(self):
        self.login()
        self.browser.get(self.live_server_url + "/tax-optimizer/")
        self.wait.until(lambda _: "Official-source rules verified" in self.text("taxPolicyCopy"))
        # The default follows today's date: tax year 2026-27 under the Income-tax Act, 2025.
        self.assertIn("Tax year 2026-27 (Income-tax Act, 2025)", self.text("taxPolicyCopy"))
        self.assertEqual(self.browser.find_element(self.By.ID, "taxFinancialYear").get_attribute("value"), "2026-27")
        self.browser.execute_script("document.getElementById('taxFinancialYear').value = '2025-26';")
        income = self.browser.find_element(self.By.ID, "taxAnnualIncome")
        income.clear()
        income.send_keys("1500000")
        self.browser.find_element(self.By.CSS_SELECTOR, "#taxInputForm button[type=submit]").click()
        self.wait.until(lambda _: "AY 2026-27" in self.text("taxPolicyCopy"))
        self.wait.until(lambda _: "97,500" in self.text("taxAnnualValue"))
        self.assertIn("FY 2025-26", self.text("taxPolicyCopy"))
        self.assertNotIn("Filing your return", self.text("taxPolicyNotice"))  # already on the filing year
        self.assertEqual(self.text("taxRegimeValue"), "NEW")
        self.assertEqual(self.browser.find_element(self.By.ID, "taxFinancialYear").get_attribute("value"), "2025-26")
        self.capture("tax-policy-2025-26")

    def test_capital_gains_card_works_out_tax_for_an_entered_sale(self):
        self.login()
        self.browser.get(self.live_server_url + "/tax-optimizer/")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, "#capitalGainsRows tr"))
        row = self.browser.find_element(self.By.CSS_SELECTOR, "#capitalGainsRows tr")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "cgIncome").get_attribute("value") != ""
                        or "Official-source rules verified" in self.text("taxPolicyCopy"))
        self.browser.execute_script(
            "document.getElementById('cgIncome').value='1000000';"
            # Dates by script so the test does not depend on the browser's date-entry format.
            "arguments[0].querySelector('[name=bought]').value='2024-01-10';"
            "arguments[0].querySelector('[name=sold]').value='2026-06-01';", row)
        row.find_element(self.By.NAME, "cost").send_keys("100000")
        row.find_element(self.By.NAME, "sale_value").send_keys("400000")
        self.browser.find_element(self.By.CSS_SELECTOR, "#capitalGainsForm button[type=submit]").click()
        expected = self.browser.execute_script("return Alfred.formatCurrency(48750);")
        self.wait.until(lambda _: expected in self.text("capitalGainsResult"))
        self.assertIn("198", self.text("capitalGainsResult"))
        self.run_axe_light_dark("tax-capital-gains")
        self.capture("tax-capital-gains")

    def test_inferred_loan_requires_explicit_confirmation_on_real_page(self):
        from django.utils import timezone
        from apps.loans.models import Loan

        user = get_user_model().objects.get(username="acceptance_demo")
        loan = Loan.objects.create(
            user=user, loan_type="personal", lender="Estimated Test Lender",
            principal=240000, remaining_balance=240000, interest_rate=10, emi=10000,
            tenure_months=24, start_date=timezone.localdate(), auto_detected=True,
            verification_status="estimated", verification_source="emi_pattern",
        )
        self.login()
        self.browser.get(self.live_server_url + "/loans/")
        self.wait.until(lambda _: "1 estimated loan(s)" in self.text("loanVerificationNotice"))
        self.assertIn("1,00,000", self.text("loanSummaryCards"))
        self.assertNotIn("3,40,000", self.text("loanSummaryCards"))
        self.assertIn("Excluded from financial totals", self.text("loanTableBody"))
        self.capture("loan-estimate-excluded")
        # The table redraws every second and the page scrolls smoothly, so the click retries from an instant scroll.
        self.memory_click(f'button[onclick="editLoan({loan.pk})"]')
        self.assertFalse(self.browser.find_element(self.By.ID, "loanConfirmEstimate").is_selected())
        for field_id, value in (("manualLoanPrincipal", "200000"), ("manualLoanInterest", "8"),
                                ("manualLoanEmi", "9000"), ("manualLoanBalance", "150000")):
            field = self.browser.find_element(self.By.ID, field_id)
            field.clear()
            field.send_keys(value)
        self.memory_click("#loanConfirmEstimate")
        self.browser.execute_script("document.getElementById('loanVerificationFields').scrollIntoView({behavior: 'instant', block: 'center'});")
        self.capture("loan-terms-review")
        self.memory_click("#loanSubmitButton")
        self.wait.until(lambda _: "2,50,000" in self.text("loanSummaryCards"))
        self.assertIn("19,000", self.text("loanSummaryCards"))
        self.assert_hidden(self.By.ID, "loanVerificationNotice")
        loan.refresh_from_db()
        self.assertEqual(loan.verification_status, "confirmed")
        self.assertEqual(loan.remaining_balance, 150000)
        self.browser.execute_script("document.getElementById('loanSummaryCards').scrollIntoView({behavior: 'instant', block: 'center'});")
        self.wait.until(lambda driver: driver.execute_script(
            "const r = document.getElementById('loanSummaryCards').getBoundingClientRect(); return r.top >= 78 && r.bottom <= innerHeight;"
        ))
        self.capture("loan-estimate-confirmed")

    def test_vehicle_value_and_running_costs_are_separate_on_real_page(self):
        from django.utils import timezone
        from apps.mobility.models import BikeProfile, BikeServiceRecord

        user = get_user_model().objects.get(username="acceptance_demo")
        profile = BikeProfile.objects.create(
            user=user, display_name="Personal Test Scooter", model_name="Test Scooter",
            usage_pattern="personal", estimated_market_value=50000,
        )
        BikeServiceRecord.objects.create(
            user=user, bike_profile=profile, bike_name=profile.display_name,
            service_date=timezone.localdate(), cost=6000,
        )
        self.login()
        self.browser.get(self.live_server_url + "/expenses/")
        self.wait.until(lambda _: "Personal Test Scooter" in self.text("balanceSheetPanel"))
        # The cards fade in, and WebDriver reads a transparent card as empty.
        self.wait.until(lambda _: "2,10,000" in self.text("balanceSheetCards"))
        self.assertIn("1,00,000", self.text("balanceSheetCards"))
        panel = self.text("balanceSheetPanel")
        self.assertIn("Estimated asset ₹50,000", panel)
        self.assertIn("Recorded running costs ₹6,000", panel)
        self.assertIn("all history", panel)
        self.assertNotIn("Lifestyle vehicle burden", panel)
        self.browser.execute_script("document.getElementById('balanceSheetPanel').scrollIntoView({behavior: 'instant', block: 'center'});")
        self.capture("vehicle-value-and-running-costs")

    def test_vehicle_card_shows_the_catalog_match_and_labels_class_estimates(self):
        from apps.mobility.models import BikeProfile

        user = self.scenario['user']
        BikeProfile.objects.filter(user=user).update(is_primary=False)
        hunter = BikeProfile.objects.create(user=user, display_name="Synthetic Hunter", model_name="Hunter 350", make="Royal Enfield",
            bike_class="retro", expected_mileage_kmpl=36, verification_status="official", is_primary=True)
        self.login(); self.browser.get(self.live_server_url + "/bike-service/")
        self.wait.until(lambda _: "Synthetic Hunter" in self.text("bikeProfilePanel"))
        panel = self.text("bikeProfilePanel")
        self.assertIn("Official Catalog Match", panel)
        self.assertNotIn("Class estimate", panel)
        BikeProfile.objects.filter(pk=hunter.pk).update(is_primary=False)
        BikeProfile.objects.create(user=user, display_name="Synthetic Special", model_name="Workshop Special",
            bike_class="commuter", expected_mileage_kmpl=60, verification_status="custom", is_primary=True)
        self.browser.get(self.live_server_url + "/bike-service/")
        self.wait.until(lambda _: "Synthetic Special" in self.text("bikeProfilePanel"))
        panel = self.text("bikeProfilePanel")
        self.assertIn("Class estimate unless you entered it", panel)
        self.assertIn("Custom / Unverified", panel)

    def test_investment_local_review_reminders_consent_reopen_lifecycle_and_privacy(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.investments.models import Investment
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-review-alert-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        holding=Investment.objects.create(user=self.scenario['user'],asset_type='equity',asset_name='Synthetic <img src=x onerror="window.reminderLeak=true">',current_value='123.45')
        Investment.objects.filter(pk=holding.pk).update(updated_at=timezone.now()-timedelta(days=40))
        self.login(); self.browser.get(self.live_server_url+'/investments/')
        self.wait.until(lambda _: 'Reminders off' in self.text('investmentReviewStatus'))
        # Late summary cards shift the form between mousedown and mouseup, which drops the click (CI 8af9824).
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#investmentSummaryCards > *'))
        self.assertFalse(self.browser.find_element(self.By.ID,'investmentReviewEnabled').is_selected())
        self.assertFalse(self.browser.find_element(self.By.ID,'investmentReviewCheck').is_enabled())
        self.memory_click('#investmentReviewEnabled'); self.memory_click('#investmentReviewForm button[type="submit"]')
        self.wait.until(lambda _: 'Reminders on' in self.text('investmentReviewStatus'))
        self.memory_click('#investmentReviewCheck')
        self.wait.until(lambda _: '· unread ·' in self.text('investmentReviewItems'))
        self.assertIn('This does not verify its price',self.text('investmentReviewItems'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.reminderLeak)'))
        self.assertIn(f'/investment/{holding.pk}/',self.browser.find_element(self.By.CSS_SELECTOR,'#investmentReviewItems a').get_attribute('href'))
        self.browser.refresh(); self.wait.until(lambda _: '· unread ·' in self.text('investmentReviewItems'))
        self.memory_click('#investmentReviewItems button')
        self.wait.until(lambda _: '· read ·' in self.text('investmentReviewItems'))
        self.memory_click('#investmentReviewItems button')
        self.wait.until(lambda _: '· dismissed ·' in self.text('investmentReviewItems'))
        self.memory_click('#investmentReviewCheck')
        self.wait.until(lambda _: 'dismissed' in self.text('investmentReviewItems'))
        self.capture('investment-review-reminders-desktop')
        holding.save(update_fields=['updated_at'])
        self.browser.refresh(); self.wait.until(lambda _: '· resolved ·' in self.text('investmentReviewItems'))
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#investmentSummaryCards > *'))
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('investmentReviewTitle').scrollIntoView({behavior:'instant',block:'start'})")
        self.capture('investment-review-reminders-390px')
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        self.memory_click('#investmentReviewEnabled'); self.memory_click('#investmentReviewForm button[type="submit"]')
        self.wait.until(lambda _: 'Reminders off' in self.text('investmentReviewStatus'))
        self.assertEqual(self.text('investmentReviewItems'),'')
        holding.refresh_from_db(); self.assertEqual(str(holding.current_value),'123.45')

    def test_career_reply_watch_lists_a_new_recruiter_email_and_analyses_it_on_request(self):
        import base64
        from alfred_ai.services.public_http import PublicResponse
        from apps.career.models import CareerJobAnalysis
        from tests.test_career_matching_acceptance import offline_career
        from tests.test_career_send import connected
        offline_career(self)
        owner = self.scenario["user"]
        connected(self, owner)
        jd = b"Senior Python Developer at NovaSynth Labs. Required: Python, Django, SQL. 5+ years. Bengaluru."
        text = base64.urlsafe_b64encode(b"I am recruiting for a Python role. JD attached.").decode()

        def gmail(method, url, params=None, **kwargs):  # one synthetic inbox email with a JD file; no network
            if url == "https://oauth2.googleapis.com/token":
                body = {"access_token": "synthetic-access"}
            elif url.endswith("/messages"):
                body = {"messages": [{"id": "lead1"}]}
            elif url.endswith("/attachments/att-1"):
                body = {"data": base64.urlsafe_b64encode(jd).decode()}
            else:
                body = {"id": "lead1", "internalDate": "1794290400000", "payload": {"mimeType": "multipart/mixed", "headers": [
                    {"name": "From", "value": "Asha <asha@talentfirm.example>"},
                    {"name": "Subject", "value": 'Python opening <img src=x onerror="window.__leadXss=1">'}],
                    "parts": [{"mimeType": "text/plain", "body": {"data": text}},
                              {"filename": "jd.txt", "mimeType": "text/plain", "body": {"attachmentId": "att-1", "size": len(jd)}}]}}
            return PublicResponse(json.dumps(body).encode(), "application/json")

        self.enterContext(patch("apps.career.services.career_mail.public_http.request", gmail))
        self.login(); self.browser.get(self.live_server_url + "/career/")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "careerRoot").get_attribute("data-page-busy") == "false")
        self.browser.execute_script("const tool = document.getElementById('careerRepliesTool'); tool.open = true; "
                                    "for (let up = tool.parentElement; up; up = up.parentElement) if (up.tagName === 'DETAILS') up.open = true;")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "careerRepliesCheck").is_enabled())
        self.memory_click("#careerRepliesCheck")
        self.wait.until(lambda _: "New recruiter emails" in self.text("careerRepliesBody"))
        self.assertIn("has an attachment", self.text("careerRepliesBody"))
        self.assertFalse(self.browser.execute_script("return Boolean(window.__leadXss)"))
        count = CareerJobAnalysis.objects.filter(user=owner).count()
        self.memory_click('[data-lead-analyse="lead1"]')
        self.wait.until(lambda _: "Analysed and saved" in self.text("careerRepliesBody"))
        self.assertEqual(CareerJobAnalysis.objects.filter(user=owner).count(), count + 1)
        self.assertEqual(CareerJobAnalysis.objects.filter(user=owner).latest("id").source_document_name, "jd.txt")
        self.browser.execute_script("document.getElementById('careerRepliesTool').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture("career-reply-watch-new-recruiter-email")

    def test_investment_value_alerts_limit_crossing_and_removal(self):
        from selenium.webdriver.support.ui import Select
        from apps.investments.models import Investment
        from tests.test_persistent_memory import SyntheticEmbeddings
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-value-alert-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        holding=Investment.objects.create(user=self.scenario['user'],asset_type='equity',asset_name='Synthetic <img src=x onerror="window.valueLeak=true">',current_value='1000.00',currency='INR')
        self.login(); self.browser.get(self.live_server_url+'/investments/#investmentValueAlerts')
        self.wait.until(lambda _: 'No value limits yet' in self.text('investmentValueStatus'))
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#investmentSummaryCards > *'))  # late cards move the form
        Select(self.browser.find_element(self.By.ID,'investmentValueHolding')).select_by_value(str(holding.pk))
        self.browser.find_element(self.By.ID,'investmentValueBelow').send_keys('900')
        self.browser.find_element(self.By.ID,'investmentValueAbove').send_keys('800')
        self.memory_click('#investmentValueForm button[type="submit"]')
        self.wait.until(lambda _: 'lower limit must be below' in self.text('investmentValueStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'investmentValueBelow').get_property('value'),'900')  # entries kept
        self.browser.find_element(self.By.ID,'investmentValueAbove').clear()
        self.memory_click('#investmentValueForm button[type="submit"]')
        self.wait.until(lambda _: 'Within your limits' in self.text('investmentValueItems'))
        Investment.objects.filter(pk=holding.pk).update(current_value='850.50')
        self.browser.refresh(); self.wait.until(lambda _: 'Below your limit' in self.text('investmentValueItems'))
        self.assertIn('₹850.50',self.text('investmentValueItems'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.valueLeak)'))
        self.browser.execute_script("document.getElementById('investmentValueAlerts').scrollIntoView({behavior:'instant',block:'start'})")
        self.capture('investment-value-alerts-desktop')
        self.run_axe_light_dark('investment-value-alerts')
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('investmentValueAlerts').scrollIntoView({behavior:'instant',block:'start'})")
        self.capture('investment-value-alerts-390px')
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        self.memory_click('#investmentValueItems button')
        self.wait.until(lambda _: 'No value limits yet' in self.text('investmentValueStatus'))

    def test_investment_pdf_upload_keeps_accounts_receipts_and_reimport_identity(self):
        from decimal import Decimal
        from selenium.webdriver.support.ui import WebDriverWait
        from apps.investments.models import Investment, InvestmentImportDocument
        from tests.test_investment_import_acceptance import ASSET, portfolio_pdf

        owner = self.scenario['user']
        other = get_user_model().objects.create_user(username='synthetic-pdf-other')
        foreign = Investment.objects.create(user=other, asset_type='cash', asset_name=ASSET,
            account_number='SYNTH-A', current_value='42.00')
        directory = Path(self.enterContext(TemporaryDirectory(prefix='alfred-pdf-acceptance-')))
        pdf = directory / 'synthetic-multi-account.pdf'
        pdf.write_bytes(portfolio_pdf([('SYNTH-A', '100.25', '110.20'), ('SYNTH-B', '100.25', '110.20')]))
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'investmentPdfFiles'))
        for count in (1, 2):
            self.browser.find_element(self.By.ID, 'investmentPdfFiles').send_keys(str(pdf))
            self.memory_click('#uploadInvestmentPdfBtn')
            # The parser may take up to its configured limit on a busy machine.
            WebDriverWait(self.browser, settings.ALFRED_UPLOAD_PARSER_SECONDS + 10).until(lambda _: InvestmentImportDocument.objects.filter(user=owner, file_name=pdf.name).count() == count)
            document = InvestmentImportDocument.objects.filter(user=owner, file_name=pdf.name).latest('pk')
            self.assertEqual(document.extracted_payload['import_review']['state'], 'pending')
            self.assertEqual(len(document.extracted_payload['import_review']['candidate']), 2)
            self.confirm_investment_upload(document)
            self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'uploadInvestmentPdfBtn').is_enabled())
            self.wait.until(lambda _: pdf.name in self.text('investmentImportList'))
        rows = Investment.objects.filter(user=owner, asset_name=ASSET)
        self.assertEqual(set(rows.values_list('account_number', flat=True)), {'SYNTH-A', 'SYNTH-B'})
        self.assertEqual(rows.count(), 2)
        self.wait.until(lambda _: '…TH-A' in self.text('investmentPositionsBody') and '…TH-B' in self.text('investmentPositionsBody'))
        self.assertNotIn('SYNTH-A', self.text('investmentPositionsBody'))
        self.assertEqual(sum((row.current_value for row in rows), Decimal('0')), Decimal('220.40'))
        for document in InvestmentImportDocument.objects.filter(user=owner, file_name=pdf.name):
            self.assertEqual(document.linked_investments.count(), 2)
            self.assertEqual(document.field_evidence.count(), 2)
            for proof in document.field_evidence.all():
                self.assertEqual(Decimal(proof.source_values['current_value']), Decimal('110.20'))
        foreign.refresh_from_db()
        self.assertEqual(foreign.current_value, Decimal('42.00'))
        self.capture('investment-pdf-accounts-desktop')
        self.browser.refresh()
        self.wait.until(lambda _: pdf.name in self.text('investmentImportList'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
            {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.browser.execute_script("document.getElementById('investmentImportList').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('investment-pdf-accounts-390px')

    def confirm_investment_upload(self, document):
        from apps.investments.models import Investment
        from selenium.webdriver.support.ui import Select
        from selenium.webdriver.support import expected_conditions as EC
        owner = self.scenario['user']
        before = list(Investment.objects.filter(user=owner).values())
        self.browser.get(self.live_server_url+f'/investments/import-uploads/{document.pk}/review/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'investmentReview0-currency'))
        for index, row in enumerate(document.extracted_payload['import_review']['candidate']):
            Select(self.browser.find_element(self.By.ID, f'investmentReview{index}-currency')).select_by_value('INR')
            for name in ('monthly_sip','annual_return_rate'):
                field = self.browser.find_element(self.By.ID, f'investmentReview{index}-{name}')
                field.clear(); field.send_keys('0')
            matches = Investment.objects.filter(user=owner, asset_name__iexact=row['asset_name'],
                institution__iexact=row.get('institution') or '', account_number__iexact=row.get('account_number') or '')
            if matches.count() == 1:
                Select(self.browser.find_element(self.By.ID, f'investmentReviewAction{index}')).select_by_value('link')
                Select(self.browser.find_element(self.By.ID, f'investmentReviewTarget{index}')).select_by_value(str(matches.get().pk))
        for field in self.browser.find_elements(self.By.CSS_SELECTOR, 'input[type="checkbox"][name*="-reviewed-"]'):
            self.browser.execute_script('arguments[0].scrollIntoView({block:"center"})', field)
            field.click()
        save = self.browser.find_element(self.By.CSS_SELECTOR, 'button[value="save"]')
        self.memory_click('button[value="save"]')
        self.wait.until(self.gone(save))
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, 'button[value="confirm"]').is_enabled())
        self.assertEqual(list(Investment.objects.filter(user=owner).values()), before)
        self.memory_click('input[name="reviewed"]')
        self.memory_click('button[value="confirm"]')
        self.wait.until(lambda _: 'Investment review confirmed.' in self.text('main', self.By.TAG_NAME))
        self.browser.get(self.live_server_url+'/investments/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'investmentPdfFiles'))

    def test_investment_broker_style_tables_reimport_and_reopen_with_source_notes(self):
        from decimal import Decimal
        from apps.investments.models import Investment, InvestmentImportDocument
        from tests.test_investment_layout_acceptance import GROWW_TABLE, ZERODHA_TABLE, table_pdf

        owner = self.scenario['user']
        directory = Path(self.enterContext(TemporaryDirectory(prefix='alfred-table-acceptance-')))
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'investmentPdfFiles'))
        for name, text, copies in (('synthetic-groww.pdf', GROWW_TABLE, 2), ('synthetic-zerodha.pdf', ZERODHA_TABLE, 1)):
            pdf = directory / name
            pdf.write_bytes(table_pdf(text))
            for count in range(1, copies + 1):
                self.browser.find_element(self.By.ID, 'investmentPdfFiles').send_keys(str(pdf))
                self.memory_click('#uploadInvestmentPdfBtn')
                self.wait.until(lambda _: InvestmentImportDocument.objects.filter(user=owner, file_name=name).count() == count)
                document = InvestmentImportDocument.objects.filter(user=owner, file_name=pdf.name).latest('pk')
                self.assertEqual(document.extracted_payload['import_review']['state'], 'pending')
                self.assertEqual(len(document.extracted_payload['import_review']['candidate']), 2)
                self.confirm_investment_upload(document)
                self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'uploadInvestmentPdfBtn').is_enabled())
            document = InvestmentImportDocument.objects.filter(user=owner, file_name=name).latest('pk')
            self.assertEqual(document.parser_status, 'parsed')
            self.assertEqual(document.field_evidence.count(), 2)
        fund_rows = Investment.objects.filter(user=owner, institution='Groww', account_number='SYNTH-A')
        self.assertEqual(fund_rows.count(), 2)
        self.assertEqual(sum((r.current_value for r in fund_rows), Decimal(0)), Decimal('330.60'))
        self.assertEqual(list(Investment.objects.filter(user=owner, asset_name='SYNTHA').order_by('account_number').values_list('current_value', flat=True)), [Decimal('3.08')] * 2)
        self.wait.until(lambda _: 'currency is not inferred' in self.text('investmentImportList'))
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#investmentImportList .data-row')) == 3)
        self.assertNotIn('999.125', self.text('investmentPositionsBody'))
        from selenium.webdriver.common.keys import Keys
        imports = self.browser.find_element(self.By.ID, 'investmentImportList')
        imports.send_keys(Keys.PAGE_DOWN)
        self.assertEqual(self.browser.execute_script('return document.activeElement.id'), 'investmentImportList')
        self.wait.until(lambda _: self.browser.execute_script('return arguments[0].scrollTop', imports) > 0)
        self.assertGreater(self.browser.execute_script('return arguments[0].scrollTop', imports), 0)
        self.capture('investment-tables-desktop')
        self.browser.refresh()
        self.wait.until(lambda _: 'synthetic-groww.pdf' in self.text('investmentImportList'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
            {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.browser.execute_script("document.getElementById('investmentImportList').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('investment-tables-390px')

    def test_investment_watchlist_research_freshness_outage_and_recovery_preserve_holdings(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.investments.models import Investment
        from apps.investments.services.portfolio_intelligence import PortfolioIntelligenceService, portfolio_intelligence_service
        from tests.test_investment_market_acceptance import SCHEME, SyntheticAMFI, source_result

        foreign = get_user_model().objects.create_user(username='synthetic-watchlist-private-owner')
        Investment.objects.create(user=foreign, asset_type='equity', asset_name='PRIVATE-WATCHLIST-HOLDING', current_value='999999.99')
        before = list(Investment.objects.values())
        transport = SyntheticAMFI()
        market = source_result({'one_month_return_pct': 0, 'india_vix': 14})
        self.enterContext(patch('apps.investments.services.portfolio_intelligence.public_http.request', side_effect=transport))
        self.enterContext(patch('apps.investments.services.portfolio_intelligence.verified_intelligence.market_snapshot', side_effect=lambda: market))
        self.enterContext(patch.object(portfolio_intelligence_service, 'build_short_horizon_watchlist',
            side_effect=lambda owner: PortfolioIntelligenceService.build_short_horizon_watchlist(portfolio_intelligence_service, owner)))
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: SCHEME in self.text('investmentWatchlistCards'))
        cards = self.text('investmentWatchlistCards')
        self.assertIn('Quoted NAV: 106.0001', cards)
        self.assertIn(timezone.localdate().isoformat(), cards)
        self.assertIn('61 observations', cards)
        self.assertIn('60-day observed window', cards)
        self.assertIn('No currency conversion or holding revaluation', cards)
        self.assertNotIn('PRIVATE-WATCHLIST-HOLDING', self.text('investmentPositionsBody'))
        links = self.browser.find_elements(self.By.CSS_SELECTOR, '#investmentWatchlistCards a')
        self.assertTrue(any('NAVOpen.txt' in link.get_attribute('href') for link in links))
        self.browser.execute_script("document.getElementById('investmentWatchlistMode').scrollIntoView({block:'start',behavior:'instant'});window.scrollBy(0,-100)")
        self.capture('investment-watchlist-source-desktop')

        market.evidence['status'] = 'stale'
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'Market guidance' in self.text('investmentRecommendationList') and 'Recorded holdings are unchanged' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        self.assertNotIn(SCHEME, self.text('investmentWatchlistCards'))
        self.assertNotIn('Verified market context is', self.text('investmentRecommendationList'))
        self.assertEqual(list(Investment.objects.values()), before)

        market.evidence['status'] = 'fresh'
        transport.fail = True
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'Recorded holdings are unchanged' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        self.assertIn('Recorded holdings are unchanged', self.text('investmentWatchlistSummary'))
        self.assertEqual(list(Investment.objects.values()), before)

        transport.fail = False
        transport.latest = 'No synthetic observations available'
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'Recorded holdings are unchanged' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        self.assertNotIn('Quoted NAV:', self.text('investmentWatchlistCards'))

        stale = SyntheticAMFI(end=timezone.localdate() - timedelta(days=8))
        transport.latest, transport.rows = stale.latest, stale.rows
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'no funds have recent' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        self.assertNotIn(SCHEME, self.text('investmentWatchlistCards'))

        fresh = SyntheticAMFI()
        transport.latest, transport.rows = fresh.latest, fresh.rows
        cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: SCHEME in self.text('investmentWatchlistCards'))
        self.assertEqual(list(Investment.objects.values()), before)
        self.assertNotIn('PRIVATE-WATCHLIST-HOLDING', str(transport.calls))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
            {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.browser.execute_script("document.getElementById('investmentWatchlistMode').scrollIntoView({block:'start',behavior:'instant'});window.scrollBy(0,-100)")
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.capture('investment-watchlist-source-390px')

    def test_yahoo_market_observations_identity_expiry_and_recovery_on_investment_page(self):
        from apps.integrations.services.verified_intelligence import VerifiedIntelligenceService, verified_intelligence
        from apps.investments.models import Investment
        from apps.investments.services.portfolio_intelligence import PortfolioIntelligenceService, portfolio_intelligence_service
        from tests.test_yahoo_market_acceptance import SyntheticYahoo
        from tests.test_investment_market_acceptance import SCHEME

        transport = SyntheticYahoo()
        self.enterContext(patch('apps.integrations.services.verified_intelligence.public_http.request', side_effect=transport))
        self.enterContext(patch.object(verified_intelligence, 'market_snapshot',
            side_effect=lambda *a, **kw: VerifiedIntelligenceService.market_snapshot(verified_intelligence, *a, **kw)))
        self.enterContext(patch.object(portfolio_intelligence_service, 'build_short_horizon_watchlist',
            side_effect=lambda owner: PortfolioIntelligenceService.build_short_horizon_watchlist(portfolio_intelligence_service, owner)))
        before = list(Investment.objects.values())
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: SCHEME in self.text('investmentWatchlistCards'))
        evidence = self.text('investmentWatchlistEvidence')
        self.assertIn(transport.end.isoformat(), evidence)
        self.assertIn('30-day lookback', evidence)
        self.assertIn('not independently verified exchange closing prices', evidence)
        # A later page redraw can replace the links between finding and reading them.
        self.wait.until(lambda _: any('finance.yahoo.com' in link.get_attribute('href')
            for link in self.browser.find_elements(self.By.CSS_SELECTOR, '#investmentWatchlistEvidence a')))
        self.browser.execute_script("document.getElementById('investmentWatchlistEvidence').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('yahoo-market-observations-desktop')

        transport.charts['^NSEI']['chart']['result'][0]['meta']['symbol'] = 'FOREIGN'
        verified_intelligence.market_snapshot(force=True); cache.clear(); self.browser.refresh()
        self.wait.until(lambda _: 'Recorded holdings are unchanged' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        self.assertNotIn(SCHEME, self.text('investmentWatchlistCards'))
        self.assertEqual(list(Investment.objects.values()), before)

        from datetime import timedelta
        from django.utils import timezone
        transport.charts = SyntheticYahoo(end=timezone.now() - timedelta(days=8)).charts
        cache.clear(); verified_intelligence.market_snapshot(force=True); self.browser.refresh()
        self.wait.until(lambda _: 'Recorded holdings are unchanged' in self.text('investmentWatchlistSummary'))
        self.assertEqual(self.text('investmentWatchlistMode'), 'Unavailable')
        transport.charts = SyntheticYahoo().charts
        cache.clear(); verified_intelligence.market_snapshot(force=True); self.browser.refresh()
        self.wait.until(lambda _: SCHEME in self.text('investmentWatchlistCards'))
        self.assertEqual(list(Investment.objects.values()), before)
        self.assertNotIn('PRIVATE', str(transport.calls))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
            {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth <= innerWidth'))
        self.browser.execute_script("document.getElementById('investmentWatchlistEvidence').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('yahoo-market-observations-390px')
        contrast = r"""function light(rgb) {
            const v=rgb.match(/[\d.]+/g).slice(0,3).map(n=>{n=Number(n)/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4});
            return .2126*v[0]+.7152*v[1]+.0722*v[2];
        }
        return [...document.querySelectorAll('#investmentWatchlistEvidence .insight-item, #investmentWatchlistEvidence a, #investmentWatchlistAlgorithm .mini-card, #investmentWatchlistAlgorithm .muted, #investmentWatchlistAlgorithm .metric-caption')].map(e=>{
            const a=light(getComputedStyle(e).color), b=light(getComputedStyle(e.closest('.insight-item, .mini-card')).backgroundColor);
            return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
        });"""
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(
                "return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            ratios = self.browser.execute_script(contrast)
            self.assertGreaterEqual(len(ratios), 6)
            self.assertTrue(all(ratio >= 4.5 for ratio in ratios), (theme, ratios))

    def test_investment_projection_starts_with_recorded_value_on_real_page(self):
        self.login()
        self.browser.get(self.live_server_url + "/investments/")
        self.wait.until(lambda _: "1,10,000" in self.text("investmentHeroValue"))
        self.wait.until(lambda driver: driver.execute_script(
            "return Boolean(Chart.getChart(document.getElementById('growthChart')));"
        ))
        chart = self.browser.execute_script(
            "const d = Chart.getChart(document.getElementById('growthChart')).data; "
            "return {labels: d.labels, values: d.datasets[0].data};"
        )
        self.assertEqual(len(chart["labels"]), 13)
        self.assertEqual(len(chart["values"]), 13)
        self.assertEqual(chart["values"][0], 110000)
        self.assertEqual(chart["values"][1], 115766.67)
        factor = 1 + 8 / 1200
        expected_year = 110000 * factor ** 12 + 5000 * factor * (factor ** 12 - 1) / (factor - 1)
        self.assertAlmostEqual(chart["values"][12], expected_year, places=2)
        assumptions = self.text("investmentGrowthAssumptions")
        self.assertIn("Month 0", assumptions)
        self.assertIn("beginning of each month", assumptions)
        (self.artifacts / "investment-growth-values.json").write_text(json.dumps(chart, indent=2), encoding="utf-8")
        self.browser.execute_script("document.getElementById('growthChart').scrollIntoView({behavior: 'instant', block: 'center'});")
        self.capture("investment-month-zero-projection")

    def test_investment_forecast_unavailable_and_recovery_preserve_holdings(self):
        from decimal import Decimal
        from apps.investments.models import Investment

        position = Investment.objects.filter(user=self.scenario["user"]).first()
        baseline = (position.current_value, position.monthly_sip, position.invested_amount)
        foreign = get_user_model().objects.create_user(username="private_projection_owner")
        Investment.objects.create(user=foreign, asset_name="PRIVATE-PROJECTION", current_value=99999999)
        self.login()
        self.browser.get(self.live_server_url + "/investments/")
        self.wait.until(lambda driver: driver.execute_script(
            "return Boolean(Chart.getChart(document.getElementById('growthChart')));"
        ))

        def update_rate(value):
            return self.browser.execute_async_script('''
                const [id,value,done]=arguments;
                fetch('/api/investments/'+id+'/',{method:'PATCH',headers:{
                    'Content-Type':'application/json',
                    'X-CSRFToken':decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('csrftoken=')).split('=')[1])
                },body:JSON.stringify({annual_return_rate:value})})
                    .then(async r=>done({status:r.status,data:await r.json()}));
            ''', position.pk, value)

        rejected = update_rate("Infinity")
        self.assertEqual(rejected["status"], 400)
        self.assertIn("annual_return_rate", rejected["data"])
        self.assertEqual(update_rate(1e308)["status"], 200)
        self.browser.execute_script("loadInvestmentDashboard();")
        self.wait.until(lambda _: "supported numeric range" in self.text("investmentGrowthStatus"))
        self.assert_hidden(self.By.ID, "growthChart")
        self.assertFalse(self.browser.execute_script("return Boolean(Chart.getChart(document.getElementById('growthChart')));"))
        self.assertNotIn("PRIVATE-PROJECTION", self.text("investmentRoot"))
        self.browser.execute_script("document.getElementById('investmentGrowthStatus').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("investment-forecast-unavailable")
        self.browser.set_window_size(390, 844)
        self.browser.execute_script("document.getElementById('investmentGrowthStatus').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("investment-forecast-unavailable-mobile")
        self.assertIn("holdings are unchanged", self.text("investmentGrowthStatus"))
        self.assertEqual(update_rate(0)["status"], 200)
        self.browser.execute_script("loadInvestmentDashboard();")
        self.wait.until(lambda driver: driver.execute_script(
            "return !document.getElementById('growthChart').hidden && Boolean(Chart.getChart(document.getElementById('growthChart')));"
        ))
        values = self.browser.execute_script("return Chart.getChart(document.getElementById('growthChart')).data.datasets[0].data;")
        self.assertEqual(values[0], float(baseline[0]))
        self.assertEqual(values[12], float(baseline[0] + 12 * baseline[1]))
        self.assert_hidden(self.By.ID, "investmentGrowthStatus")
        position.refresh_from_db()
        self.assertEqual((position.current_value, position.monthly_sip, position.invested_amount), baseline)
        self.assertEqual(position.annual_return_rate, 0)
        self.assertGreaterEqual(position.current_value, Decimal("0"))

    def test_sample_totals_and_explanations_on_real_pages(self):
        self.login()
        summary = self.text("dashboardSummaryCards")
        for expected in ("30,000", "80,000", "47,000", "1,00,000", "Money out"):
            self.assertIn(expected.lower(), summary.lower())
        self.assertIn("33,000", self.text("dashboardFocusStrip"))
        self.assertIn("48.8%", self.text("dashboardFocusStrip"))
        self.assertIn("All recorded months", self.text("dashboardFocusStrip"))
        self.assertIn("60,000", self.text("dashboardReviewNotice"))
        self.assertIn("excluded", self.text("dashboardReviewNotice"))
        self.assertEqual(self.text("healthScoreValue"), "—")
        self.assertIn("Review transactions first", self.text("healthRiskPill"))
        charts = self.browser.execute_script("return Chart.getChart(document.getElementById('dashboardMonthlyChart')).data.datasets.map(d => ({label:d.label, last:d.data.at(-1)}));")
        amounts = {item["label"]: item["last"] for item in charts}
        self.assertEqual(amounts["Card payments"], 2000)
        self.assertEqual(amounts["Investments"], 5000)
        self.assertEqual(sum(amount for label, amount in amounts.items() if label != "Income"), 47000)
        (self.artifacts / "chart-values.json").write_text(json.dumps(amounts, indent=2), encoding="utf-8")
        self.capture("dashboard")

        self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda driver: "10,000" in self.text("budgetSummaryCards"))
        self.assertIn("30,000", self.text("budgetPlanValue"))
        self.assertIn("20,000", self.text("budgetRemainingValue"))
        self.assertIn("20,000", self.text("budgetAffordabilityPanel"))
        self.assertIn("already reserved", self.text("budgetRoot"))
        self.assertIn("6,000", self.text("budgetCategoryBody"))
        self.assertIn("4,000", self.text("budgetCategoryBody"))
        self.capture("budget")

        self.browser.get(self.live_server_url + "/loans/")
        self.wait.until(lambda driver: "1,00,000" in self.text("loanSummaryCards"))
        self.assertIn("10,000", self.text("loanSummaryCards"))
        self.assertIn("Recorded Loan Balance".lower(), self.text("loanSummaryCards").lower())
        self.capture("loans")

        self.browser.get(self.live_server_url + "/investments/")
        self.wait.until(lambda driver: "1,10,000" in self.text("investmentHeroValue"))
        self.assertIn("10,000", self.text("investmentSummaryCards"))
        self.assertIn("unrealized", self.text("investmentSummaryCards").lower())
        self.capture("investments")

    def test_empty_account_displays_missing_history_instead_of_a_bad_score(self):
        get_user_model().objects.create_user(username="empty_acceptance", password=PASSWORD)
        self.login("empty_acceptance")
        self.assertEqual(self.text("healthScoreValue"), "—")
        self.assertIn("No transactions yet", self.text("dashboardPeriodNote"))
        self.assertIn("—", self.text("dashboardFocusStrip"))
        self.capture("empty-dashboard")

    def test_reviewed_financial_health_discloses_heuristic_and_owned_history(self):
        from apps.expenses.services.financial_intelligence import build_financial_intelligence

        owner = self.scenario["user"]
        Expense.objects.filter(pk=self.scenario["transactions"]["0:review"]["id"]).delete()
        foreign = get_user_model().objects.create_user(username="private_health_owner")
        Expense.objects.create(user=foreign, amount="999999.99", category="shopping",
            classification="expense", direction="debit", transaction_date=month_start(2),
            description="PRIVATE-HEALTH-HISTORY", source="manual")
        cache.clear()
        expected = build_financial_intelligence(owner)["summary"]
        before = list(Expense.objects.filter(user=owner).values())
        self.login()
        self.wait.until(lambda _: self.text("healthScoreValue") not in ("—", ""))
        self.assertEqual(int(self.text("healthScoreValue")), round(expected["financial_health_score"]))
        self.assertIn("estimated risk", self.text("healthRiskPill"))
        self.assertIn("Rule-based indicator from recorded history; not a credit score.", self.browser.find_element(self.By.TAG_NAME, "body").text)  # UI2-003 moved the score out of the greeting
        self.assertIn("Rates below cover all recorded months", self.text("dashboardPeriodNote"))
        self.assertIn(month_start().strftime("%B %Y"), self.text("dashboardPeriodNote"))
        self.assertNotIn("PRIVATE-HEALTH-HISTORY", self.browser.find_element(self.By.TAG_NAME, "body").text)
        self.assert_hidden(self.By.ID, "dashboardReviewNotice")
        self.browser.execute_script("document.getElementById('healthScoreValue').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("financial-health-reviewed-owner")
        self.browser.set_window_size(390, 844)
        self.browser.execute_script("document.getElementById('healthScoreValue').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("financial-health-reviewed-mobile")
        self.assertEqual(before, list(Expense.objects.filter(user=owner).values()))

    def test_vehicle_service_and_refill_forms_keep_owned_cents_and_measurements(self):
        from decimal import Decimal
        from django.utils import timezone
        from selenium.webdriver.support.ui import Select
        from apps.mobility.models import BikeProfile, BikeServiceRecord, FuelRefillLog

        owner=self.scenario["user"]
        profile=BikeProfile.objects.create(user=owner,display_name="Acceptance Scooter",vehicle_type="scooter",bike_class="scooter")
        foreign=get_user_model().objects.create_user(username="private_vehicle_record_owner")
        private=BikeProfile.objects.create(user=foreign,display_name="PRIVATE-VEHICLE-ONLY")
        FuelRefillLog.objects.create(user=foreign,bike_profile=private,bike_name="PRIVATE-VEHICLE-ONLY",refill_date=timezone.localdate(),fuel_liters=10,trip_meter_km=9999,total_cost=9999)
        before=list(Expense.objects.filter(user=owner).values())
        self.login()
        self.browser.get(self.live_server_url+"/bike-service/")
        self.wait.until(lambda _: any(option.get_attribute("value")==str(profile.pk) for option in self.browser.find_elements(self.By.CSS_SELECTOR,"#bikeRefillProfile option")))
        Select(self.browser.find_element(self.By.ID,"bikeServiceProfile")).select_by_value(str(profile.pk))
        for identifier,value in (("bikeServiceOdometer","200"),("bikeServiceCost","2.68"),("bikeServiceCenter","Acceptance Workshop")):
            field=self.browser.find_element(self.By.ID,identifier); field.clear(); field.send_keys(value)
        self.memory_click("#bikeServiceRecordForm button[type=submit]")
        self.wait.until(lambda _: "saved" in self.text("bikeServiceRecordFeedback"))
        self.wait.until(lambda _: "Acceptance Workshop" in self.text("bikeServiceLogList"))
        self.browser.execute_script('''
            const original=window.fetch;
            window.fetch=(...args)=>original(...args).then(async response=>{
                if(String(args[0]).includes('/bike-refills/') && args[1]?.method==='POST') {
                    window.refillReceipt={status:response.status,body:await response.clone().json(),request:JSON.parse(args[1].body)};
                }
                return response;
            });
        ''')
        Select(self.browser.find_element(self.By.ID,"bikeRefillProfile")).select_by_value(str(profile.pk))
        for identifier,value in (("bikeRefillTripKm","0.2"),("bikeRefillFuelLiters","0.005"),("bikeRefillTotalCost","10.01"),("bikeRefillStation","Acceptance Pump"),("bikeRefillNotes","<img src=x onerror=window.refillInjected=true>")):
            field=self.browser.find_element(self.By.ID,identifier); field.clear(); field.send_keys(value)
        self.memory_click("#bikeRefillForm button[type=submit]")
        feedback=self.wait.until(lambda _: self.text("bikeRefillFeedback"))
        self.capture("vehicle-refill-save-feedback")
        receipt=self.browser.execute_script("return window.refillReceipt;")
        (self.artifacts/"vehicle-refill-response.json").write_text(json.dumps(receipt,indent=2),encoding="utf-8")
        self.assertIn("saved",feedback,str(receipt))
        self.assertEqual(receipt["request"]["refill_date"],timezone.localdate().isoformat())
        self.wait.until(lambda _: "40 kmpl" in self.text("bikeRefillList"))
        self.browser.execute_script("document.getElementById('bikeRefillList').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("vehicle-refill-layout")
        layout=self.browser.execute_script("return [...document.querySelectorAll('#bikeRefillList .d-flex > div')].map(e=>({text:e.textContent,rect:e.getBoundingClientRect().toJSON(),display:getComputedStyle(e).display}));")
        (self.artifacts/"vehicle-refill-layout.json").write_text(json.dumps(layout,indent=2),encoding="utf-8")
        self.assertIn("0.005 L",self.text("bikeRefillList"))
        self.assertIn("10.01",self.text("bikeRefillList"))
        self.assertFalse(self.browser.execute_script("return Boolean(window.refillInjected);"))
        self.assertNotIn("PRIVATE-VEHICLE-ONLY",self.text("bikeServiceRoot"))
        refill=FuelRefillLog.objects.get(user=owner)
        service=BikeServiceRecord.objects.get(user=owner)
        self.assertEqual((refill.total_cost,refill.fuel_liters,refill.trip_meter_km),(Decimal("10.01"),0.005,0.2))
        self.assertEqual((service.cost,service.bike_profile_id),(Decimal("2.68"),profile.pk))
        self.browser.execute_script("document.getElementById('bikeRefillList').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("vehicle-refill-owned-precision")
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('bikeRefillList').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("vehicle-refill-owned-mobile")
        self.browser.refresh()
        self.wait.until(lambda _: "0.005 L" in self.text("bikeRefillList"))
        self.assertIn("40 kmpl",self.text("bikeRefillList"))
        self.browser.execute_script("const d=document.getElementById('bikeRefillDate');d.value='2026-01-01';d.dispatchEvent(new Event('input',{bubbles:true}));")
        self.browser.execute_async_script("const done=arguments[0];loadBikeServiceDashboard().then(()=>done(true));")
        self.assertEqual(self.browser.find_element(self.By.ID,"bikeRefillDate").get_attribute("value"),"2026-01-01")
        self.memory_click("#bikeRefillList button")
        self.wait.until(lambda driver: driver.switch_to.alert).accept()
        self.wait.until(lambda _: "No refill logs yet" in self.text("bikeRefillList"))
        self.assertFalse(FuelRefillLog.objects.filter(pk=refill.pk).exists())
        self.assertTrue(FuelRefillLog.objects.filter(user=foreign).exists())
        self.assertTrue(BikeServiceRecord.objects.filter(pk=service.pk).exists())
        self.assertEqual(before,list(Expense.objects.filter(user=owner).values()))

    def test_service_invoice_real_pdf_import_replay_preserves_reviewed_log(self):
        from decimal import Decimal
        from tests.test_service_import_receipts import synthetic_service_pdf
        from selenium.webdriver.support.ui import Select
        from apps.mobility.models import BikeProfile, BikeDocument, BikeServiceRecord
        folder=Path(self.enterContext(TemporaryDirectory(prefix="alfred-synthetic-invoice-")))
        source=folder/"synthetic-service-invoice.pdf"
        source.write_bytes(synthetic_service_pdf())
        renamed=folder/"renamed-service-invoice.pdf"; renamed.write_bytes(source.read_bytes())
        owner=self.scenario["user"]
        profile=BikeProfile.objects.create(user=owner,display_name="Synthetic Hunter",make="Royal Enfield",model_name="Hunter 350",vehicle_number="KA05MN4321")
        before=list(Expense.objects.filter(user=owner).values())
        self.login(); self.browser.get(self.live_server_url+"/bike-service/")
        self.wait.until(lambda _: any(o.get_attribute("value")==str(profile.pk) for o in self.browser.find_elements(self.By.CSS_SELECTOR,"#bikeServiceImportProfile option")))
        self.browser.execute_script('''
            const open=XMLHttpRequest.prototype.open;
            XMLHttpRequest.prototype.open=function(method,url,...args){
                if(String(url).includes('/bike-services/import/')) this.addEventListener('load',()=>{window.importReceipt={status:this.status,body:this.responseText};});
                return open.call(this,method,url,...args);
            };
        ''')
        Select(self.browser.find_element(self.By.ID,"bikeServiceImportProfile")).select_by_value(str(profile.pk))
        self.browser.find_element(self.By.ID,"bikeServiceImportFile").send_keys(str(source))
        self.memory_click("#bikeServiceImportForm button[type=submit]")
        self.wait.until(lambda _: not self.browser.find_element(self.By.CSS_SELECTOR,"#bikeServiceImportForm button[type=submit]").get_property("disabled"))
        receipt=self.browser.execute_script("return window.importReceipt;")
        (self.artifacts/"service-import-response.json").write_text(json.dumps(receipt,indent=2),encoding="utf-8")
        self.capture("service-invoice-first-result")
        self.assertIn("1 service log created",self.text("bikeServiceImportFeedback"),str(receipt))
        document=BikeDocument.objects.get(user=owner,document_type="invoice")
        record=BikeServiceRecord.objects.get(user=owner,source_document=document)
        self.assertEqual(record.cost,Decimal("2.68"))
        self.assertIn("SYNTHETIC TEST DOCUMENT",document.source_text)
        # The existing correction endpoint is exercised through this real authenticated browser session.
        result=self.browser.execute_async_script('''
            const [id,done]=arguments;
            fetch('/api/documents/review-queue/resolve/',{method:'POST',headers:{'Content-Type':'application/json',
            'X-CSRFToken':decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('csrftoken=')).split('=')[1])},
            body:JSON.stringify({scope:'vehicle_document',id,corrections:{cost:'3.01',service_center:'Owner Reviewed Workshop'}})})
            .then(async r=>done({status:r.status,data:await r.json()}));
        ''',document.pk)
        self.assertEqual(result["status"],200)
        self.browser.refresh()
        self.wait.until(lambda _: "Owner Reviewed Workshop" in self.text("bikeServiceLogList"))
        Select(self.browser.find_element(self.By.ID,"bikeServiceImportProfile")).select_by_value(str(profile.pk))
        self.browser.find_element(self.By.ID,"bikeServiceImportFile").send_keys(str(renamed))
        self.memory_click("#bikeServiceImportForm button[type=submit]")
        self.wait.until(lambda _: "already imported; existing logs preserved" in self.text("bikeServiceImportFeedback"))
        self.assertNotIn("service log created",self.text("bikeServiceImportFeedback"))
        self.assertEqual(BikeServiceRecord.objects.filter(user=owner).count(),1)
        self.assertEqual(BikeDocument.objects.filter(user=owner).count(),1)
        record.refresh_from_db(); self.assertEqual(record.cost,Decimal("3.01"))
        self.browser.execute_script("document.getElementById('bikeServiceImportFeedback').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("service-invoice-byte-replay")
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('bikeServiceLogList').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("service-invoice-reviewed-mobile")
        self.assertEqual(before,list(Expense.objects.filter(user=owner).values()))

    def test_private_trip_photo_exif_review_and_gallery(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.models import TravelPlan, TripPhoto, TravelPreferenceProfile
        from tests.test_travel_media_acceptance import synthetic_trip_jpeg
        # Django's test-only public media handler must not bypass ALFRED's owner gate.
        self.enterContext(patch("django.test.testcases._MediaFilesHandler._should_handle", return_value=False))
        folder = Path(self.enterContext(TemporaryDirectory(prefix="alfred-browser-synthetic-media-")))
        past = timezone.localdate() - timedelta(days=5)
        source = folder / "synthetic-private.jpg"; source.write_bytes(synthetic_trip_jpeg(past))
        owner = self.scenario["user"]
        plan = TravelPlan.objects.create(user=owner, title="Synthetic private Coorg trip", destination="Coorg",
            start_date=past, end_date=past, status="completed")
        before = list(Expense.objects.filter(user=owner).values())
        self.login(); self.browser.get(self.live_server_url + "/mobility/")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "photoPlan").find_elements(self.By.TAG_NAME, "option"))
        self.browser.execute_script("document.getElementById('tripPhotoForm').closest('details').querySelector('summary').click();")
        self.assertEqual(self.browser.find_element(self.By.ID, "photoTakenAt").get_attribute("value"), "")
        self.browser.find_element(self.By.ID, "photoFile").send_keys(str(source))
        caption = "Synthetic private <img src=x onerror=alert(1)>"
        self.browser.find_element(self.By.ID, "photoCaption").send_keys(caption)
        self.memory_click('#tripPhotoForm button[type="submit"]')
        self.wait.until(lambda _: "Trip photo uploaded" in self.text("tripPhotoFeedback"))
        photo = TripPhoto.objects.get(user=owner)
        self.assertIsNone(photo.travel_plan_id)
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#plannerMedia [data-photo="{photo.pk}"]'))
        self.memory_click("#plannerMedia summary")
        self.wait.until(lambda _: self.browser.execute_script("const i=document.querySelector('#plannerMedia img'); return i && i.complete && i.naturalWidth>0;"))
        self.assertIn("please review", self.text("plannerMedia").lower())
        self.browser.execute_script("const d=document.querySelector('#plannerMedia details'); d.open=true; d.scrollIntoView({behavior:'instant',block:'center'});")
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, "#plannerMedia img").is_displayed())
        self.capture("private-photo-review-desktop")
        self.memory_click(f'#plannerMedia [data-media="add"][data-photo="{photo.pk}"]')
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR, f'#plannerMedia [data-photo="{photo.pk}"]'))
        photo.refresh_from_db(); self.assertEqual(photo.travel_plan_id, plan.pk)
        self.wait.until(lambda _: "Synthetic private Coorg trip" in self.text("tripPhotoGallery"))
        self.assertIn(caption, self.text("tripPhotoGallery"))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, "#tripPhotoGallery [onerror]"))
        self.wait.until(lambda _: self.browser.execute_script("const i=document.querySelector('#tripPhotoGallery img'); return i && i.complete && i.naturalWidth>0;"))
        result = self.browser.execute_async_script("fetch(arguments[0]).then(async r=>arguments[1]({status:r.status,cache:r.headers.get('Cache-Control')}));",photo.image.url)
        self.assertEqual(result, {"status": 200, "cache": "private, no-store"})
        self.browser.refresh()
        self.wait.until(lambda _: caption in self.text("tripPhotoGallery"))
        self.browser.set_window_size(390, 844)
        for theme in ("dark", "light"):
            ratios = self.browser.execute_script(r'''
                document.documentElement.dataset.theme=arguments[0];
                const card=document.querySelector('#tripPhotoGallery .photo-card');
                card.scrollIntoView({behavior:'instant',block:'center'});
                const luminance=color=>color.match(/[\d.]+/g).slice(0,3).map(Number).map(v=>{
                    v/=255; return v<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4;
                }).reduce((sum,v,i)=>sum+v*[.2126,.7152,.0722][i],0);
                const bg=luminance(getComputedStyle(card).backgroundColor);
                return [...card.querySelectorAll('.fw-semibold,.muted')].map(e=>{
                    const fg=luminance(getComputedStyle(e).color);
                    return (Math.max(bg,fg)+.05)/(Math.min(bg,fg)+.05);
                });
            ''', theme)
            self.assertTrue(ratios and all(ratio >= 4.5 for ratio in ratios), (theme, ratios))
            self.wait.until(lambda _: self.browser.execute_script("const r=document.querySelector('#tripPhotoGallery .photo-card').getBoundingClientRect(); return r.top<innerHeight && r.bottom>0;"))
            self.capture(f"private-photo-gallery-{theme}-mobile")
        profile = TravelPreferenceProfile.objects.get(user=owner)
        self.assertFalse(profile.media_learning_enabled)
        self.assertEqual(before, list(Expense.objects.filter(user=owner).values()))

    def test_travel_candidate_batches_reopen_compare_and_explicit_selection(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import fact, value
        from apps.mobility.services.travel_research import queue_research, run_research
        from tests.test_travel_candidate_pool import synthetic_pool
        from tests.test_travel_planner import weather_fixture
        owner = self.scenario['user']
        self.enterContext(patch('apps.mobility.services.travel_research.dispatch'))
        self.enterContext(patch('apps.mobility.services.travel.providers.base.request', side_effect=AssertionError('Synthetic providers only')))
        self.enterContext(patch('apps.mobility.services.travel.research.weather_result', side_effect=weather_fixture))
        self.enterContext(patch('apps.mobility.services.travel.research.research_candidates',
            side_effect=lambda user,state,preliminary: synthetic_pool(user,state)))
        session = new_session(owner)
        session.state = {key:fact(val) for key,val in dict(origin='Bengaluru',trip_duration=3,
            available_start_date=str(timezone.localdate()+timedelta(days=2)),
            available_end_date=str(timezone.localdate()+timedelta(days=4)),budget=15000,transport_mode='ride').items()}
        session.save()
        self.assertEqual(run_research(queue_research(session).pk)['status'], 'ready')
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        cards = lambda: [e.get_attribute('data-destination') for e in self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerCandidates article')]
        self.wait.until(lambda _: '1–3 of 20' in self.text('plannerCandidatePages'))
        first = cards(); self.assertEqual(len(first),3)
        self.assertFalse(self.browser.find_element(self.By.ID,'plannerPreviousCandidates').is_enabled())
        self.memory_click('#plannerMoreCandidates')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerMoreCandidates').is_enabled())
        run = self.wait.until(lambda _: session.research_runs.filter(status='queued').first())
        session.refresh_from_db()
        self.assertEqual(run.status,'queued'); self.assertIsNone(value(session.state,'selected_destination'))
        self.assertEqual(run_research(run.pk)['status'], 'ready')
        self.wait.until(lambda _: '4–6 of 20' in self.text('plannerCandidatePages'))
        second = cards(); self.assertFalse(set(first) & set(second))
        self.memory_click('#plannerCompare')
        self.wait.until(lambda _: all(name in self.text('plannerComparison') for name in second))
        self.assertNotIn(first[0],self.text('plannerComparison'))
        self.browser.execute_script("document.getElementById('plannerCandidatePages').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-candidate-batch-desktop')
        self.browser.refresh()
        self.wait.until(lambda _: '4–6 of 20' in self.text('plannerCandidatePages'))
        self.assertEqual(cards(),second)
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.browser.execute_script("document.getElementById('plannerCandidatePages').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        self.capture('travel-candidate-batch-390px')
        self.memory_click('#plannerPreviousCandidates')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerPreviousCandidates').is_enabled())
        run = self.wait.until(lambda _: session.research_runs.filter(status='queued').first())
        self.assertEqual(run_research(run.pk)['status'],'ready')
        self.wait.until(lambda _: '1–3 of 20' in self.text('plannerCandidatePages'))
        self.assertEqual(cards(),first)
        self.memory_click('#plannerCandidates article:first-child [data-planner-message]')
        self.wait.until(lambda _: not self.text('plannerCandidatePages'))
        session.refresh_from_db(); self.assertEqual(value(session.state,'selected_destination'),first[0])

    def test_travel_ordered_stops_reorder_day_edit_save_reopen_and_narrow_screen(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import fact, value
        from apps.mobility.services.travel_research import queue_research, run_research
        from tests.test_travel_candidate_pool import synthetic_pool
        from tests.test_travel_planner import weather_fixture
        owner = self.scenario['user']
        before = list(Expense.objects.filter(user=owner).values())
        self.enterContext(patch('apps.mobility.services.travel_research.dispatch'))
        self.enterContext(patch('apps.mobility.services.travel.providers.base.request', side_effect=AssertionError('Synthetic providers only')))
        self.enterContext(patch('apps.mobility.services.travel.research.weather_result', side_effect=weather_fixture))
        self.enterContext(patch('apps.mobility.services.travel.research.research_candidates', side_effect=lambda user,state,preliminary: synthetic_pool(user,state)))
        session = new_session(owner)
        session.state = {k:fact(v) for k,v in dict(origin='Bengaluru',trip_duration=4,
            available_start_date=str(timezone.localdate()+timedelta(days=2)),
            available_end_date=str(timezone.localdate()+timedelta(days=5)),budget=15000,transport_mode='ride').items()}
        session.save()
        self.assertEqual(run_research(queue_research(session).pk)['status'], 'ready')
        session.refresh_from_db()
        names = [d['name'] for d in session.candidates[:2]]
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops [data-add-stop]')) == 3)
        for name in names:
            self.memory_click(f'#plannerStops [data-add-stop="{name}"]')
            self.wait.until(lambda _: name in ' '.join(e.text for e in self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops ol li')))
            self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerSend').get_property('disabled'))
            if name == names[0]:
                self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li').get_property('draggable'))
        self.wait.until(lambda _: 'manually ordered stops' in self.text('plannerItinerary'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerItinerary [data-day]')), 4)
        self.assertIn('not optimized', self.text('plannerItinerary'))
        self.memory_click('#plannerStops [data-stop-index="1"][data-stop-move="-1"]')
        self.wait.until(lambda _: names[1] in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li').text)
        self.browser.find_element(self.By.ID,'plannerInput').send_keys('Make day 2 relaxed')
        self.memory_click('#plannerSend')
        self.wait.until(lambda _: 'A relaxed day' in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerItinerary [data-day="2"]').text)
        session.refresh_from_db()
        self.assertEqual(value(session.state,'_itinerary_stops')[0]['name'],names[1])
        self.assertEqual(session.itinerary['days'][1]['pace'],'relaxed')
        self.assertEqual(sum(d['estimated_cost'] for d in session.itinerary['days']),session.itinerary['budget']['expected'])
        self.browser.execute_script("document.getElementById('plannerStops').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-ordered-stops-desktop')
        self.memory_click('#plannerSave')
        self.wait.until(lambda _: 'Travel Plan saved' in self.text('plannerAlert'))
        session.refresh_from_db(); session.plan.refresh_from_db()
        self.assertEqual(session.plan.itinerary,session.itinerary)
        self.browser.refresh()
        self.wait.until(lambda _: names[1] in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li').text)
        self.assertIn('A relaxed day',self.browser.find_element(self.By.CSS_SELECTOR,'#plannerItinerary [data-day="2"]').text)
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.getElementById('plannerStops').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        self.capture('travel-ordered-stops-390px')
        self.memory_click('#plannerStops [data-stop-index="1"][data-stop-remove]')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops ol li')) == 1)
        session.refresh_from_db()
        self.assertNotIn('stops',session.itinerary)
        self.assertEqual(list(Expense.objects.filter(user=owner).values()),before)

    def test_travel_estimated_order_preview_requires_confirmation_and_keeps_saved_trip(self):
        from datetime import timedelta
        from copy import deepcopy
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import fact, value
        from tests.test_travel_candidate_pool import synthetic_pool
        owner = self.scenario['user']
        session = new_session(owner)
        session.state = {k:fact(v) for k,v in dict(origin='Bengaluru',trip_duration=4,
            available_start_date=str(timezone.localdate()+timedelta(days=2)),
            available_end_date=str(timezone.localdate()+timedelta(days=5)),budget=15000,transport_mode='ride').items()}
        session.candidates = synthetic_pool(owner, session.state)[:3]
        for stop, name, lat, lon in zip(session.candidates, ('East point', 'North point', 'Northeast point'),
                (12.972, 13.972, 13.972), (78.595, 77.595, 78.595)):
            stop.update(name=name, lat=lat, lon=lon)
        session.save()
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops [data-add-stop]')) == 3)
        for index, name in enumerate(('East point', 'North point', 'Northeast point')):
            self.memory_click(f'#plannerStops [data-add-stop="{name}"]')
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops ol li')) == index+1)
        self.memory_click('#plannerSave')
        self.wait.until(lambda _: 'Travel Plan saved' in self.text('plannerAlert'))
        session.refresh_from_db()
        before = deepcopy(session.itinerary)
        revision = session.revision
        self.memory_click('#plannerCompareOrder')
        self.wait.until(lambda _: 'not a verified' in self.text('plannerOrderProposal'))
        self.assertIn('\u2192', self.text('plannerOrderProposal'))
        session.refresh_from_db(); session.plan.refresh_from_db()
        self.assertEqual(session.revision, revision)
        self.assertEqual(session.itinerary, before)
        self.assertEqual(session.plan.itinerary, before)
        self.assertTrue(self.browser.find_element(self.By.ID,'plannerApplyOrder').is_displayed())
        self.browser.execute_script("document.getElementById('plannerOrderProposal').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-estimated-order-preview-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.execute_script("document.getElementById('plannerOrderProposal').scrollIntoView({block:'center',behavior:'instant'})")
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'),self.browser.execute_script('return window.innerWidth'))
        self.capture('travel-estimated-order-preview-390px')
        self.memory_click('#plannerApplyOrder')
        self.wait.until(lambda _: not self.browser.find_elements(self.By.ID,'plannerOrderProposal'))
        session.refresh_from_db(); session.plan.refresh_from_db()
        self.assertGreater(session.revision, revision)
        self.assertLess(session.itinerary['route']['distance_km_total'], before['route']['distance_km_total'])
        self.assertEqual(session.plan.itinerary, before)
        self.assertEqual(session.itinerary['route']['confidence'], 'ESTIMATED')
        self.memory_click('#plannerCompareOrder')
        self.wait.until(lambda _: 'no change was made' in self.text('plannerOrderProposal'))
        self.assertFalse(self.browser.find_elements(self.By.ID,'plannerApplyOrder'))

    def travel_editor_fixture(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import fact
        from apps.mobility.services.travel_itinerary import build_multi_stop_itinerary
        from tests.test_travel_candidate_pool import synthetic_pool
        self.enterContext(patch('apps.mobility.services.travel_research.dispatch'))
        self.enterContext(patch('apps.mobility.services.travel.providers.base.request', side_effect=AssertionError('No live provider')))
        session = new_session(self.scenario['user'])
        session.state = {k:fact(v) for k,v in dict(origin='Bengaluru',trip_duration=4,
            available_start_date=str(timezone.localdate()+timedelta(days=2)),
            available_end_date=str(timezone.localdate()+timedelta(days=5)),budget=15000,transport_mode='ride').items()}
        stops = synthetic_pool(self.scenario['user'], session.state)[:2]
        session.state['_itinerary_stops'] = fact(stops)
        session.state['selected_destination'] = fact(stops[0]['name'])
        session.itinerary = build_multi_stop_itinerary(session.state,stops)
        session.itinerary['owner_note'] = 'Synthetic unrelated note retained'
        session.status='ready'; session.save()
        return session

    def test_travel_editor_desktop_pointer_keyboard_undo_save_and_reopen(self):
        from selenium.webdriver import ActionChains
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support import expected_conditions as EC
        from apps.mobility.services.travel_discovery import value
        session = self.travel_editor_fixture()
        expenses = list(Expense.objects.filter(user=self.scenario['user']).values())
        self.login(); self.browser.set_window_size(1440,1500)
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-itinerary-editor]'))
        self.browser.execute_script("Object.defineProperty(crypto,'randomUUID',{value:undefined,configurable:true})")
        self.memory_click('[data-day="1"] details:has([data-editor-add]) > summary')
        add = '[data-day="1"] [data-editor-add]'
        self.browser.find_element(self.By.CSS_SELECTOR,add+' input').send_keys('Synthetic museum <b>literal</b>')
        self.memory_click(add+' button')
        self.wait.until(lambda _: 'Synthetic museum' in self.text('plannerItinerary'))
        summaries=[row.text for row in self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerItinerary summary')]
        self.assertIn('Packing, vehicle and pre-trip checks',summaries)
        self.assertIn('Research sources',summaries)
        session.refresh_from_db()
        identity = session.itinerary['days'][0]['items'][-1]['id']
        row = f'[data-editor-item="{identity}"]'
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,row+' strong b'))
        self.memory_click(row+' details > summary')
        field = self.browser.find_element(self.By.CSS_SELECTOR,row+' input[name="title"]')
        field.clear(); field.send_keys('Corrected synthetic museum')
        self.browser.find_element(self.By.CSS_SELECTOR,row+' button[type="submit"], '+row+' form button').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Corrected synthetic museum' in self.browser.find_element(self.By.CSS_SELECTOR,row+' > strong').text)
        self.wait.until(EC.element_to_be_clickable((self.By.CSS_SELECTOR,'[data-editor-reload]')))
        self.browser.execute_script('''
            const original=Alfred.fetchJSON, sessionId=arguments[0];
            window.editorMoveResponseHeld=false;
            Alfred.fetchJSON=async(...args)=>{
                const result=await original(...args);
                const payload=typeof args[1]?.body==='string'?JSON.parse(args[1].body):{};
                if(String(args[0]).endsWith('/sessions/'+sessionId+'/') && payload.action==='itinerary_edit' && payload.operation==='move'){
                    Alfred.fetchJSON=original;
                    window.editorMoveResponseHeld=true;
                    await new Promise(resolve=>{window.releaseEditorMoveResponse=resolve;});
                }
                return result;
            };
        ''',session.pk)
        source = self.browser.find_element(self.By.CSS_SELECTOR,row+' > strong')
        target = self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="2"] [data-editor-item]:last-child > strong')
        self.browser.execute_script("arguments[0].scrollIntoView({block:'center',behavior:'instant'})",source)
        def moved():
            session.refresh_from_db()
            return any(i['id']==identity for i in session.itinerary['days'][1]['items'])
        try:
            ActionChains(self.browser).move_to_element(source).click_and_hold().pause(.3).move_to_element(target).pause(.3).release().perform()
            self.wait.until(lambda _: moved())
            self.wait.until(lambda _: self.browser.execute_script('return window.editorMoveResponseHeld'))
            self.assertTrue(self.browser.find_element(self.By.ID,'plannerSave').get_property('disabled'))
            self.assertTrue(all(not handle.get_property('draggable') for handle in
                self.browser.find_elements(self.By.CSS_SELECTOR,'[data-editor-stop], [data-editor-item][draggable]')))
        finally:
            self.browser.execute_script('window.releaseEditorMoveResponse?.()')
        self.wait.until(EC.element_to_be_clickable((self.By.CSS_SELECTOR,'[data-editor-reload]')))
        self.assertTrue(all(handle.get_property('draggable') for handle in
            self.browser.find_elements(self.By.CSS_SELECTOR,'[data-editor-stop]')))
        names = [s['name'] for s in value(session.state,'_itinerary_stops')]
        source = self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li:first-child > strong')
        target = self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li:last-child > strong')
        self.browser.execute_script("arguments[0].scrollIntoView({block:'center',behavior:'instant'})",source)
        ActionChains(self.browser).move_to_element(source).click_and_hold().pause(.3).move_to_element(target).pause(.3).release().perform()
        self.wait.until(lambda _: names[1] in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li:first-child').text)
        self.wait.until(EC.element_to_be_clickable((self.By.CSS_SELECTOR,'[data-editor-undo]'))).send_keys(Keys.SPACE)
        self.wait.until(lambda _: names[0] in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li:first-child').text)
        session.refresh_from_db()
        first = session.itinerary['days'][0]
        activity = next(i for i in first['items'] if i['type']!='travel')
        old_position = first['items'].index(activity)
        control = self.wait.until(EC.element_to_be_clickable((self.By.CSS_SELECTOR,f'[data-editor-item="{activity["id"]}"] [data-editor-move="1"]')))
        control.send_keys(Keys.SPACE)
        def later():
            session.refresh_from_db()
            return next(n for n,i in enumerate(session.itinerary['days'][0]['items']) if i['id']==activity['id'])==old_position+1
        self.wait.until(lambda _: later())
        self.memory_click(row+' [data-editor-remove]')
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR,row))
        self.memory_click('[data-editor-undo]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,row))
        self.assertIn('previous estimates', self.text('plannerItinerary'))
        self.assertIn('Revision history',self.text('plannerItinerary'))
        self.memory_click('#plannerSave')
        self.wait.until(lambda _: 'Travel Plan saved' in self.text('plannerAlert'))
        session.refresh_from_db(); session.plan.refresh_from_db()
        self.assertEqual(session.plan.itinerary,session.itinerary)
        self.assertEqual(session.itinerary['owner_note'],'Synthetic unrelated note retained')
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,row))
        self.browser.execute_script("document.querySelector('[data-itinerary-editor]').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('travel-editor-desktop-saved')
        self.assertEqual(list(Expense.objects.filter(user=self.scenario['user']).values()),expenses)

    def test_travel_editor_conflict_preserves_draft_and_lost_response_retry_is_idempotent(self):
        from uuid import uuid4
        from apps.mobility.services.travel.editor import apply_edit
        session=self.travel_editor_fixture()
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-itinerary-editor]'))
        self.memory_click('[data-day="1"] details:has([data-editor-add]) > summary')
        form='[data-day="1"] [data-editor-add]'
        field=self.browser.find_element(self.By.CSS_SELECTOR,form+' input')
        field.send_keys('Synthetic preserved stale draft')
        from apps.mobility.services.travel.editor import editor_payload
        itinerary,_=editor_payload(session)
        apply_edit(session,dict(operation='add',revision=session.revision,request_id=str(uuid4()),
            day_id=itinerary['days'][0]['id'],fields={'title':'Synthetic competing edit'}))
        self.memory_click(form+' button')
        self.wait.until(lambda _: 'trip changed' in self.text('plannerAlert').lower())
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,form+' input').get_attribute('value'),'Synthetic preserved stale draft')
        self.memory_click('[data-editor-reload]')
        self.wait.until(lambda _: 'Synthetic competing edit' in self.text('plannerItinerary'))
        self.memory_click('[data-day="1"] details:has([data-editor-add]) > summary')
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,form+' input').get_attribute('value'),'Synthetic preserved stale draft')
        self.browser.execute_script("""const original=Alfred.fetchJSON;let once=true;Alfred.fetchJSON=async function(url,options){const result=await original(url,options);if(once&&options?.body&&JSON.parse(options.body).action==='itinerary_edit'){once=false;throw Error('Synthetic response interrupted')}return result};""")
        revision=session.revision
        self.memory_click(form+' button')
        self.wait.until(lambda _: 'Synthetic response interrupted' in self.text('plannerAlert'))
        session.refresh_from_db(); self.assertEqual(session.revision,revision+1)
        self.memory_click(form+' button')
        self.wait.until(lambda _: 'Synthetic preserved stale draft' in self.text('plannerItinerary'))
        session.refresh_from_db(); self.assertEqual(session.revision,revision+1)
        self.assertEqual(sum(i['title']=='Synthetic preserved stale draft' for d in session.itinerary['days'] for i in d['items']),1)
        self.capture('travel-editor-stale-draft-idempotent-retry')

    def packing_fixture(self):
        from apps.mobility.services.travel_conversation import save_plan
        session=self.travel_editor_fixture()
        save_plan(session,draft=True)
        session.refresh_from_db()
        return session

    def affordability_fixture(self):
        from copy import deepcopy
        from tests import test_travel_affordability as fixtures
        from apps.mobility.models import TravelPlan,TravelPlanningSession
        original=self.packing_fixture()
        fixtures.TravelAffordabilityTests.setUp(self)
        self.user.set_password(PASSWORD);self.user.save(update_fields=['password'])
        plan=TravelPlan.objects.create(user=self.user,title='Synthetic affordability trip',
            planning_state=deepcopy(original.plan.planning_state),itinerary=deepcopy(original.plan.itinerary))
        session=TravelPlanningSession.objects.create(user=self.user,plan=plan,title=plan.title,state=plan.planning_state,itinerary=plan.itinerary)
        self.browser.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride',{})
        self.login(self.user.username);self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerAffordabilityDetails').is_displayed())
        from selenium.webdriver.common.keys import Keys
        self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityDetails summary').send_keys(Keys.ENTER)
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'plannerAffordabilityForm'))
        return session

    def affordability_fields(self,cost='400',cash='1000.00'):
        for name,value in (('currency','USD'),('spendable_cash',cash),('emergency_reserve','200'),('committed_savings','100'),('trip_budget',cost),('contingency','25')):
            field=self.browser.find_element(self.By.CSS_SELECTOR,f'#plannerAffordabilityForm [name="{name}"]')
            field.clear();field.send_keys(value)
        for name in ('complete','disjoint','verified'):
            checkbox=self.browser.find_element(self.By.CSS_SELECTOR,f'#plannerAffordabilityForm [name="{name}"]')
            if not checkbox.is_selected():self.memory_click(f'#plannerAffordabilityForm [name="{name}"]')

    def test_travel_affordability_what_if_keyboard_and_light_dark_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        from apps.expenses.models import BankAccount
        from apps.loans.models import Loan
        session=self.affordability_fixture()
        self.assertEqual(self.browser.find_element(self.By.ID,'affordCurrency').get_attribute('value'),'')
        before=(list(BankAccount.objects.values()),list(Expense.objects.values()),list(Loan.objects.values()))
        for cost,status in (('400','Affordable'),('500','Tight'),('500.01','Over Budget')):
            self.affordability_fields(cost)
            self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').send_keys(Keys.ENTER)
            self.wait.until(lambda _: status+' · scenario only' in self.text('plannerAffordabilityResult'))
            self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').is_enabled())
        self.memory_click('#plannerAffordabilityForm [name="complete"]')
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Insufficient Data' in self.text('plannerAffordabilityResult'))
        self.assertEqual(before,(list(BankAccount.objects.values()),list(Expense.objects.values()),list(Loan.objects.values())))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[];self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_cdp_cmd('Input.dispatchMouseEvent',dict(type='mouseMoved',x=2,y=2))
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                result=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations.map(v=>({id:v.id,targets:v.nodes.map(n=>n.target)})),incomplete:r.incomplete.map(v=>v.id)}));")
                findings.append(dict(width=width,theme=theme,**result))
                (self.artifacts/'travel-affordability-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(result['violations'],[],findings[-1])
                self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
                self.browser.execute_script("document.getElementById('plannerAffordability').scrollIntoView({block:'start',behavior:'instant'})")
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("const r=document.getElementById('plannerAffordability').getBoundingClientRect();return r.top<innerHeight&&r.bottom>0"))
                self.capture(f'travel-affordability-{width}-{theme}')

    def savings_fields(self):
        from datetime import timedelta
        from django.utils import timezone
        from selenium.webdriver.support import expected_conditions as EC
        today=timezone.localdate();departure=today+timedelta(days=65)
        self.user.monthly_income='3100';self.user.save(update_fields=['monthly_income'])
        previous=self.browser.find_element(self.By.ID,'plannerAffordabilityForm')
        self.memory_click('#plannerAffordabilityReload')
        self.wait.until(self.gone(previous))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'future_monthly_income').get_attribute('value')=='3100.00')
        self.memory_click('#plannerAffordabilityForm [name="projection"]')
        for name,value in (('departure',departure.isoformat()),('income_from',today.isoformat()),
                           ('income_until',departure.isoformat()),('verified_on',today.isoformat()),
                           (f'due_{self.loan.pk}',(today+timedelta(days=5)).isoformat()),
                           ('monthly_goals','100'),('monthly_contribution','300')):
            element=self.browser.find_element(self.By.CSS_SELECTOR,f'#plannerAffordabilityForm [name="{name}"]')
            self.browser.execute_script("arguments[0].value=arguments[1];arguments[0].dispatchEvent(new Event('input',{bubbles:true}))",element,value)
        self.affordability_fields()
        self.memory_click('#plannerAffordabilityForm [name="future_confirmed"]')

    def test_travel_d2_accessibility_all_panels_contrast(self):
        from selenium.webdriver.common.keys import Keys
        session=self.affordability_fixture()
        self.savings_fields()
        self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Available today after one month' in self.text('plannerAffordabilityResult'))
        self.memory_click('[data-reminder-consent]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID,'calendarZone'))
        self.browser.execute_script("document.querySelectorAll('#plannerItinerary details,#plannerCalendar details').forEach(e=>e.open=true)")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        panels=['plannerItinerary','plannerDocuments','plannerPacking','plannerReminders','plannerExport','plannerCalendar','plannerAffordability']
        contrast=CONTRAST_AUDIT
        audits=[]
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_cdp_cmd('Input.dispatchMouseEvent',dict(type='mouseMoved',x=2,y=2))
                self.wait.until(lambda _:self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                axe=self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations,incomplete:r.incomplete}));")
                colors=self.browser.execute_script(contrast,panels)
                audits.append(dict(width=width,theme=theme,axe=axe,contrast=colors,
                    overflow=self.browser.execute_script('return document.documentElement.scrollWidth>innerWidth')))
                (self.artifacts/'travel-d2-accessibility.json').write_text(json.dumps(audits,indent=2),encoding='utf-8')
                self.browser.execute_script("document.getElementById('plannerReminders').scrollIntoView({block:'start',behavior:'instant'})")
                self.capture(f'travel-d2-reminders-{width}-{theme}')
        for audit in audits:
            self.assertFalse(audit['overflow'],(audit['width'],audit['theme']))
            self.assertEqual(audit['axe']['violations'],[],(audit['width'],audit['theme'],audit['axe']['violations']))
            self.assertEqual(audit['contrast']['failures'],[],(audit['width'],audit['theme'],audit['contrast']['failures']))
        from selenium.webdriver import ActionChains
        for selector in ('#plannerTripActions .btn-outline-primary', '[data-editor-reload]'):
            button = self.browser.find_element(self.By.CSS_SELECTOR, selector)
            self.browser.execute_script("arguments[0].scrollIntoView({block:'center',behavior:'instant'})", button)
            ActionChains(self.browser).move_to_element(button).perform()
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            violations = self.browser.execute_async_script("const [target,done]=arguments;axe.run(target,{runOnly:{type:'rule',values:['color-contrast']}}).then(r=>done(r.violations));", button)
            self.assertEqual(violations, [], selector)

    def test_ui2_design_system_page_accessible_in_both_themes_keyboard_and_reduced_motion(self):
        """UI2-001: the component page passes axe (WCAG 2.1 AA) and the contrast audit at desktop and phone width in both
        themes, every control shows a visible keyboard focus, and reduced motion stops transitions and animations."""
        from selenium.webdriver.common.keys import Keys
        self.login()
        self.browser.get(self.live_server_url + '/design-system/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'dsStates'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        sections = ['dsTokens', 'dsType', 'dsButtons', 'dsForms', 'dsStatus', 'dsData', 'dsStates']
        settled = "return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"
        audits = []
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=width, height=1100, deviceScaleFactor=1, mobile=False))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.wait.until(lambda _: self.browser.execute_script(settled))
                axe = self.browser.execute_async_script("const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations}));")
                colours = self.browser.execute_script(CONTRAST_AUDIT, sections)
                audits.append(dict(width=width, theme=theme, axe=axe, contrast=colours,
                                   overflow=self.browser.execute_script('return document.documentElement.scrollWidth>innerWidth')))
                self.capture(f'ui2-design-system-{width}-{theme}')
        (self.artifacts / 'ui2-design-system-accessibility.json').write_text(json.dumps(audits, indent=2), encoding='utf-8')
        for audit in audits:
            where = (audit['width'], audit['theme'])
            self.assertFalse(audit['overflow'], where)
            self.assertEqual(audit['axe']['violations'], [], (where, audit['axe']['violations']))
            self.assertEqual(audit['contrast']['failures'], [], (where, audit['contrast']['failures']))
        self.assertGreater(sum(len(a['contrast']['checked']) for a in audits if a['theme'] == 'dark'), 50)
        # Keyboard: after a Tab, focusing each control must draw a visible ring (outline or Bootstrap's focus shadow).
        self.browser.find_element(self.By.TAG_NAME, 'body').send_keys(Keys.TAB)
        unringed = self.browser.execute_script('''return [...document.querySelectorAll('#alfredMainScroll :is(a[href],button,input,select,textarea)')]
            .filter(e=>!e.disabled&&e.getClientRects().length).filter(e=>{e.focus();const s=getComputedStyle(e);
            return document.activeElement!==e||!((s.outlineStyle!=='none'&&parseFloat(s.outlineWidth)>=2)||s.boxShadow!=='none');})
            .map(e=>e.outerHTML.slice(0,80));''')
        self.assertEqual(unringed, [])
        # Reduced motion: every transition and animation in the page collapses to (near) zero.
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.setEmulatedMedia', {'features': []})
        moving = self.browser.execute_script('''const long=v=>v.split(',').some(t=>parseFloat(t)>0.0001);
            return [...document.querySelectorAll('#alfredMainScroll, #alfredMainScroll *')].filter(e=>{const s=getComputedStyle(e);
            return long(s.transitionDuration)||(s.animationName!=='none'&&long(s.animationDuration));}).map(e=>e.className).slice(0,10);''')
        self.assertEqual(moving, [])

    def test_ui2_shell_palette_and_page_tabs_from_the_keyboard(self):
        """UI2-007/008: Ctrl+K opens the command palette from the keyboard and Enter opens a tab; a long page shows one part
        at a time, arrows move between tabs, a link to a section in another tab opens that tab, and both themes pass axe."""
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.common.action_chains import ActionChains
        self.login()
        self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '.page-tabs [role=tab]'))
        tabs = [t.text for t in self.browser.find_elements(self.By.CSS_SELECTOR, '.page-tabs [role=tab]')]
        self.assertEqual(tabs[0], 'Profile and CV')
        self.assertTrue(self.browser.find_element(self.By.ID, 'careerProfileTitle').is_displayed())
        self.assertFalse(self.browser.find_elements(self.By.ID, 'careerWhatIfTitle')[0].is_displayed())  # one part at a time; find_elements does not open its tab
        self.assertEqual(self.browser.find_elements(self.By.CSS_SELECTOR, 'nav.page-index-auto'), [])
        ActionChains(self.browser).key_down(Keys.CONTROL).send_keys('k').key_up(Keys.CONTROL).perform()
        box = self.browser.find_element(self.By.CSS_SELECTOR, '#shellPalette input')
        self.wait.until(lambda _: box.is_displayed() and self.browser.switch_to.active_element == box)
        box.send_keys('what if')
        self.wait.until(lambda _: 'What if' in self.browser.find_element(self.By.ID, 'shellPaletteList').text)
        box.send_keys(Keys.ENTER)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'careerWhatIfTitle').is_displayed())
        self.assert_hidden(self.By.ID, 'shellPalette')
        self.assertTrue(self.browser.current_url.endswith('#tab-what-if'))
        selected = self.browser.find_element(self.By.CSS_SELECTOR, '.page-tabs [aria-selected=true]')
        selected.send_keys(Keys.ARROW_RIGHT)
        self.wait.until(lambda _: self.browser.switch_to.active_element.text == tabs[tabs.index('What if') + 1])
        self.browser.get(self.live_server_url + '/settings/#settingsSignIn')  # Home's attention links point into a tab
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'settingsSignIn').is_displayed())
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, '.page-tabs [aria-selected=true]').text, 'Sign-in and phone')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['.alfred-navbar'],['.page-tabs'],['#page-panel-sign-in-and-phone']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations.map(v=>v.id)));")
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['shellSearch', 'page-tab-sign-in-and-phone'])['failures'], [], theme)
            self.capture(f'ui2-shell-{theme}')

    def test_ui2_home_reads_attention_money_due_goals_reminders_in_order(self):
        """UI2-003: on the synthetic account Home shows, top to bottom, what needs attention, the money summary, what is due,
        goals and reminders, before ALFRED's checks and the details; both themes pass axe and the contrast audit."""
        from datetime import timedelta
        from django.utils import timezone
        from apps.budgets.models import SavingsGoal
        SavingsGoal.objects.create(user=self.scenario['user'], name='Synthetic Laptop', target_amount='60000.00', saved_amount='15000.00',
                                   target_date=timezone.localdate() + timedelta(days=150), currency='INR')
        self.login()
        sections = ['homeAttention', 'homeComingUp', 'homeGoals', 'homeReminders']
        tops = self.browser.execute_script("return arguments[0].map(id=>document.getElementById(id).getBoundingClientRect().top+scrollY)",
                                           ['homeAttention', 'homeGlanceTitle', 'homeComingUp', 'homeGoals', 'homeReminders', 'taskBots', 'healthScoreRing'])
        self.assertEqual(tops, sorted(tops))
        self.assertIn('Synthetic Laptop', self.text('homeGoals'))
        self.assertIn('25.0% saved', self.text('homeGoals'))
        self.assertIn('₹', self.browser.find_element(self.By.CSS_SELECTOR, '.home-glance').text)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", sections)
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, sections)['failures'], [], theme)
            self.capture(f'ui2-home-{theme}')

    def test_assist2_home_briefing_lists_todays_items_with_links_after_reminders_and_reads_aloud(self):
        """ASSIST2-003: Home's briefing comes after the UI2-003 sections, opens from the keyboard, links each line to its page,
        is the text read aloud, and passes axe and the contrast audit in both themes."""
        from selenium.webdriver.common.keys import Keys
        from datetime import timedelta
        from django.utils import timezone
        from alfred_ai.services.briefing import build
        from apps.loans.models import Loan
        due = timezone.localdate() + timedelta(days=2)
        due = due if due.day <= 28 else due.replace(day=28)  # every month has the anchor day
        Loan.objects.create(user=self.scenario['user'], lender='Synthetic Briefing Bank', loan_type='personal', principal='50000', interest_rate='12',
                            tenure_months=12, emi='4500', remaining_balance='30000', start_date=due.replace(year=due.year - 1))
        self.login()
        lines = build(self.scenario['user'])
        self.assertTrue(any('Synthetic Briefing Bank' in line['text'] for line in lines))
        tops = self.browser.execute_script("return arguments[0].map(id=>document.getElementById(id).getBoundingClientRect().top+scrollY)",
                                           ['homeAttention', 'homeReminders', 'homeBriefing', 'taskBots'])
        self.assertEqual(tops, sorted(tops))
        summary = self.browser.find_element(self.By.CSS_SELECTOR, '#homeBriefing summary')
        self.browser.execute_script('arguments[0].scrollIntoView({block:"center"});arguments[0].focus()', summary)
        self.browser.switch_to.active_element.send_keys(Keys.ENTER)
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('#homeBriefing details').open"))
        shown = self.browser.execute_script("return [...document.querySelectorAll('#homeBriefing li')].map(li=>[li.querySelector('span').textContent.replace(/\\s+/g,' ').trim(), li.querySelector('a').getAttribute('href')])")
        self.assertEqual(shown, [[f"{line['section']}: {line['text']}", line['url']] for line in lines])
        spoken = self.browser.execute_script("return JSON.parse(document.getElementById('homeBriefingText').textContent)")
        self.assertTrue(all(f"{line['section']}: {line['text']}" in spoken for line in lines))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['homeBriefing'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['homeBriefing'])['failures'], [], theme)
            self.capture(f'assist2-home-briefing-{theme}')

    def test_assist2_telegram_briefing_push_is_off_until_the_person_turns_it_on_and_says_telegram_sees_it(self):
        """ASSIST2-004: with a bot set up and a chat linked, Settings shows the push switch off, says the full text goes through
        Telegram, saves the person's hour, and passes axe and the contrast audit in both themes."""
        import os
        from unittest.mock import patch
        from alfred_ai.services import telegram_bot
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-browser-telegram-push-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(root), 'ALFRED_TELEGRAM_BOT_TOKEN': '123456789:' + 'A' * 35}))
        telegram_bot.reply_to(4242, '/link ' + telegram_bot.new_code(self.scenario['user']))
        self.login(); self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: '1 chat linked.' in self.text('telegramStatus'))
        self.assertFalse(self.browser.find_element(self.By.ID, 'telegramPushOn').is_selected())
        self.assertIn("Telegram's servers can read that text", self.text('telegramPushHelp'))
        self.browser.execute_script("document.getElementById('telegramPushForm').scrollIntoView({block:'center'})")
        self.browser.find_element(self.By.ID, 'telegramPushOn').click()
        self.browser.execute_script("document.getElementById('telegramPushHour').value='8'")
        self.memory_click('#telegramPushForm button[type="submit"]')
        self.wait.until(lambda _: 'Briefing push on, at 08:00.' in self.text('telegramFeedback'))
        self.assertEqual(telegram_bot.push_setting(self.scenario['user']), {'on': True, 'hour': 8})
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsTelegram'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsTelegram'])['failures'], [], theme)
            self.capture(f'assist2-telegram-push-{theme}')

    def test_assist2_mailbox_summarises_gmail_and_applies_only_ticked_rule_changes_with_undo(self):
        """ASSIST2-019/020: a synthetic Gmail with organizing on: the inbox summary sorts on this PC, an owner rule proposes a
        batch, only the ticked change is applied, the log shows it and undo restores it; Outlook shows its connect button.
        Axe and the contrast audit pass in both themes. Every provider call goes to an in-memory fake."""
        import os, tempfile
        from unittest.mock import patch
        from alfred_ai.services import mailbox
        from apps.users.models import EmailIdentity
        from tests.test_mailbox import KEYS, FakeProviders
        EmailIdentity.objects.create(user=self.scenario['user'], provider='google', subject='synthetic-mail-sub', email='mail@example.org')
        self.login()
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-mailbox-browser-'))
        self.enterContext(patch.dict(os.environ, {**KEYS, 'ALFRED_DATA_DIR': folder}))
        fake = FakeProviders()
        self.enterContext(patch('alfred_ai.services.public_http.request', side_effect=fake))
        mailbox.connect(self.scenario['user'], {'provider': 'google', 'email': 'synthetic@google.example'}, 'synthetic-refresh', mailbox.scope('google', True), True)
        self.browser.get(self.live_server_url + '/settings/#settingsMailbox')
        self.wait.until(lambda _: 'Organizing is on.' in self.text('mailbox-google'))
        self.assertIn('Connect Outlook (read-only)', self.text('mailbox-microsoft'))
        self.assertIn('never goes to Gemini', self.text('settingsMailbox'))
        self.memory_click('#mailbox-google button[data-act="inbox"]')
        self.wait.until(lambda _: '4 recent messages, 2 unread. Needs a reply: 1, Bills: 1, Newsletters: 1, Other: 1.' in self.text('mailbox-google'))
        for field, value in (('rname', 'Offers'), ('rwords', 'newsletter')):
            self.browser.find_element(self.By.ID, f'mailbox-google-{field}').send_keys(value)
        self.browser.execute_script("document.getElementById('mailbox-google-raction').value='archive'")
        self.memory_click('#mailbox-google form[data-form="rule"] button[type="submit"]')
        self.wait.until(lambda _: 'Offers: from contains "newsletter", Archive' in self.text('mailbox-google'))
        self.memory_click('#mailbox-google button[data-act="run_rules"]')
        self.wait.until(lambda _: 'Waiting for your approval (1)' in self.text('mailbox-google'))
        self.assertIn('INBOX', fake.gmail['g2']['labels'])  # nothing changes before approval
        self.memory_click('#mailbox-google form[data-form="apply"] button[type="submit"]')
        self.wait.until(lambda _: 'Undo the last batch if it was wrong.' in self.text('mailboxFeedback'))
        self.assertNotIn('INBOX', fake.gmail['g2']['labels'])
        self.browser.execute_script("document.querySelector('#mailbox-google details').open=true")
        self.assertIn('Archive: Weekly offers', self.text('mailbox-google'))
        self.browser.execute_script("window.confirm=()=>true")
        self.memory_click('#mailbox-google button[data-act="undo"]')
        self.wait.until(lambda _: 'The last batch is undone.' in self.text('mailboxFeedback'))
        self.assertIn('INBOX', fake.gmail['g2']['labels'])
        self.assertFalse(any(m == 'DELETE' for m, *_rest in fake.calls))
        self.browser.execute_script("document.getElementById('settingsMailbox').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsMailbox'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsMailbox'])['failures'], [], theme)
            self.capture(f'assist2-mailbox-{theme}')

    def test_assist2_google_contacts_show_and_a_drive_file_lands_in_the_chosen_upload_form(self):
        """ASSIST2-021: with synthetic Contacts and Drive connected, Settings lists contacts on request, and Documents brings a
        chosen Drive file into the Statements upload form for the usual review; nothing is uploaded until the person presses
        upload. Axe and the contrast audit pass in both themes. Google is an in-memory fake."""
        import os, tempfile
        from unittest.mock import patch
        from alfred_ai.services import google_library
        from apps.users.models import EmailIdentity
        from tests.test_google_library import KEYS, PDF_ID, FakeGoogle
        EmailIdentity.objects.create(user=self.scenario['user'], provider='google', subject='synthetic-lib-sub', email='lib@example.org')
        self.login()
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-library-browser-'))
        self.enterContext(patch.dict(os.environ, {**KEYS, 'ALFRED_DATA_DIR': folder}))
        self.enterContext(patch('alfred_ai.services.public_http.request', side_effect=FakeGoogle()))
        google_library.connect(self.scenario['user'], {'provider': 'google', 'email': 'synthetic@google.example'}, 'synthetic-refresh', google_library.SCOPES)
        self.browser.get(self.live_server_url + '/settings/#settingsLibrary')
        self.wait.until(lambda _: 'Connected to synthetic@google.example: Contacts and Drive' in self.text('libraryStatus'))
        self.browser.find_element(self.By.ID, 'libraryContactsSearch').send_keys('recruiter')
        self.memory_click('#libraryContactsForm button[type="submit"]')
        self.wait.until(lambda _: 'Synthetic Recruiter, recruiter@synthetic.example (Synthetic Hiring)' in self.text('libraryContacts'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsLibrary'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsLibrary'])['failures'], [], theme)
            self.capture(f'assist2-library-{theme}')
        self.browser.get(self.live_server_url + '/documents/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'driveImport').is_displayed())
        self.memory_click('#driveImportSearch button[type="submit"]')
        self.wait.until(lambda _: 'Synthetic statement.pdf' in self.text('driveImportList'))
        row = f'#driveImportList li[data-id="{PDF_ID}"]'
        self.browser.execute_script(f"document.querySelector('{row} select').value='documentStatementFile'")
        self.memory_click(f'{row} button')
        self.wait.until(lambda _: 'is in Statements. Check it and press' in self.text('driveImportStatus'))
        self.assertEqual(self.browser.execute_script("const f=document.getElementById('documentStatementFile').files;return [f.length,f[0].name,f[0].size]"),
                         [1, 'Synthetic statement.pdf', len(b'%PDF-synthetic')])
        self.browser.execute_script("document.getElementById('driveImport').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['driveImport'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['driveImport'])['failures'], [], theme)
            self.capture(f'assist2-drive-import-{theme}')

    def test_assist2_web_push_turns_on_for_this_device_sends_a_test_and_saves_the_briefing_hour(self):
        """ASSIST2-022: on this PC (a secure page) the service worker registers from the site root, notification permission is
        granted, and the device's subscription is saved. The browser's push-service registration is replaced by a synthetic
        subscription because the test has no internet. A test notification is encrypted and sent to a mocked push service, and
        the briefing hour is saved. The manifest is installable and offers the share target. Axe and contrast pass in both themes."""
        import json, os, tempfile
        from unittest.mock import patch
        from alfred_ai.services import web_push
        from alfred_ai.services.public_http import PublicResponse
        from tests.test_web_push import device
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-web-push-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder}))
        sent = self.enterContext(patch('alfred_ai.services.public_http.request', return_value=PublicResponse(b'', '', 201)))
        self.login()
        self.browser.execute_cdp_cmd('Browser.grantPermissions', {'origin': self.live_server_url, 'permissions': ['notifications']})
        synthetic = device()[1]
        self.browser.get(self.live_server_url + '/settings/#settingsWebPush')
        self.wait.until(lambda _: 'Off for this device.' in self.text('webPushStatus'))
        self.browser.execute_script("const s=arguments[0];PushManager.prototype.subscribe=async function(){return {endpoint:s.endpoint,toJSON:()=>s,unsubscribe:async()=>true};}", synthetic)
        self.memory_click('#webPushOn')
        self.wait.until(lambda _: 'Notifications are on for this device.' in self.text('webPushFeedback'))
        self.assertEqual(self.browser.execute_async_script("navigator.serviceWorker.getRegistration('/').then(r=>arguments[0](r?r.scope:null))"),
                         self.live_server_url + '/')
        self.assertEqual([d['name'] for d in web_push.status(self.scenario['user'])['devices']], ['Computer'])
        self.memory_click('#webPushTest')
        self.wait.until(lambda _: 'Sent. It should appear within a minute.' in self.text('webPushFeedback'))
        self.assertEqual(sent.call_args.args[1], synthetic['endpoint'])
        self.assertEqual(sent.call_args.kwargs['headers']['Content-Encoding'], 'aes128gcm')
        self.browser.execute_script("document.getElementById('webPushHour').value='8'")
        self.memory_click('#webPushHourForm button[type="submit"]')
        self.wait.until(lambda _: 'Daily briefing at 08:00.' in self.text('webPushFeedback'))
        self.assertEqual(web_push.status(self.scenario['user'])['hour'], 8)
        # APP2-012: money alerts, the Sunday summary and quiet hours (22:00 to 07:00) are saved; half a quiet range is refused.
        self.memory_click('#webPushAlerts'); self.memory_click('#webPushSunday')
        self.browser.execute_script("document.getElementById('webPushQuietFrom').value='22'")
        self.memory_click('#webPushAlertsForm button[type="submit"]')
        self.wait.until(lambda _: 'Choose both quiet hours' in self.text('webPushFeedback'))
        self.browser.execute_script("document.getElementById('webPushQuietTo').value='7'")
        self.memory_click('#webPushAlertsForm button[type="submit"]')
        self.wait.until(lambda _: 'Money alerts on; Sunday summary on; quiet hours 22:00 to 07:00.' in self.text('webPushFeedback'))
        saved = web_push.status(self.scenario['user'])
        self.assertEqual((saved['alerts'], saved['sunday'], saved['quiet']), (True, True, [22, 7]))
        self.browser.set_window_size(390, 900)
        manifest = json.loads(self.browser.execute_async_script("fetch('/static/manifest.json').then(r=>r.text()).then(arguments[0])"))
        self.assertEqual(manifest['share_target']['action'], '/whatsapp-share/')
        self.assertEqual(self.browser.execute_async_script("Promise.all(['/static/icons/alfred-192.png','/static/icons/alfred-512.png'].map(u=>fetch(u).then(r=>r.status))).then(arguments[0])"), [200, 200])
        self.browser.execute_script("document.getElementById('settingsWebPush').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsWebPush'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsWebPush'])['failures'], [], theme)
            self.capture(f'assist2-web-push-{theme}')

    def test_assist2_phone_https_steps_show_the_certificate_link_and_fingerprint_and_pass_axe(self):
        """ASSIST2-022 home-network HTTPS for other computers (owner 2026-12-03: phones use only the ALFRED Link address):
        with home Wi-Fi access on and home-network HTTPS running, Settings shows the certificate download, the Windows
        steps, the HTTPS address and the fingerprint, and no phone steps; the download is the root certificate. Axe and contrast pass in both themes. No real phone is involved."""
        import os, tempfile
        from unittest.mock import patch
        from django.test import override_settings
        from alfred_ai.services import local_tls
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-tls-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder}))
        self.enterContext(patch('alfred_ai.services.local_tls.lan_addresses', return_value=['192.168.1.20']))
        self.enterContext(patch('alfred_ai.services.native_web.phone_address', return_value='192.168.1.20'))
        self.enterContext(patch.dict(local_tls._running, {'port': 8443}))
        self.enterContext(override_settings(ALFRED_LAN_ACCESS=True))
        local_tls.ensure()
        self.login()
        self.browser.get(self.live_server_url + '/settings/#settingsWebPush')
        self.memory_click('#webPushPhoneSteps summary')
        steps = self.text('webPushPhoneSteps')
        for expected in ('https://192.168.1.20:8443/', '/lan-certificate.crt', 'Trusted Root Certification Authorities',
                         local_tls.fingerprint(local_tls.root_certificate())):
            self.assertIn(expected, steps)
        self.assertNotIn('Android', steps)
        self.assertNotIn('iPhone', steps)
        self.assertEqual(self.browser.execute_async_script(
            "fetch('/lan-certificate.crt').then(r=>arguments[0]([r.status,r.headers.get('content-type')]))"), [200, 'application/x-x509-ca-cert'])
        self.browser.execute_script("document.getElementById('settingsWebPush').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsWebPush'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsWebPush'])['failures'], [], theme)
            self.capture(f'assist2-phone-https-{theme}')

    def test_link2_remote_access_turns_on_shows_the_address_and_turns_off(self):
        """LINK2-001: Settings > Remote access starts ALFRED's helper (a stand-in here: no Tailscale, no internet), shows the
        public address, public HTTPS and log upload off, and Turn off stops it. Axe and contrast pass in both themes."""
        import json, os, sys, tempfile
        from pathlib import Path as P
        from unittest.mock import patch
        from alfred_ai.services import alfred_link
        from tests.test_alfred_link import STAND_IN
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-link-browser-'))
        script = P(folder) / 'stand_in.py'
        script.write_text(STAND_IN, encoding='utf-8')
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder, 'ALFRED_LINK_COMMAND': json.dumps([sys.executable, '-I', str(script)])}))
        self.enterContext(patch('alfred_ai.services.online_services.can_manage', return_value=True))
        self.addCleanup(alfred_link.stop)
        self.login()
        self.browser.get(self.live_server_url + '/settings/#settingsRemoteAccess')
        self.wait.until(lambda _: 'Off. Nothing on this PC answers from the internet.' in self.text('remoteAccessStatus'))
        self.memory_click('#remoteAccessOn')
        self.wait.until(lambda _: 'On. Your phone can reach ALFRED' in self.text('remoteAccessStatus'))
        facts = self.text('remoteAccessFacts')
        self.assertRegex(facts, r'https://alfred-[a-z0-9]{4}\.synthetic\.ts\.net/')
        self.assertIn('Public HTTPS: Yes', facts)
        self.assertIn('Tailscale log upload: Off', facts)
        self.assertTrue(alfred_link.running())
        # LINK2-003 standing rule: off by default, turned on here on the PC; its log shows each action with Undo.
        import time as clock
        from alfred_ai.services import mobile_uploads
        self.assertFalse(self.browser.find_element(self.By.ID, 'remoteAccessLibraryRule').is_selected())
        mobile_uploads._save_rules(self.scenario['user'], {'library': False, 'log': [{'at': clock.time(), 'file': 'synthetic-warranty.pdf',
            'upload': 'A' * 22, 'undone': False, 'did': 'Added to your document library'}]})
        self.browser.refresh()
        self.wait.until(lambda _: 'synthetic-warranty.pdf' in self.text('remoteAccessRuleLog'))
        self.memory_click('#remoteAccessLibraryRule')
        self.wait.until(lambda _: mobile_uploads.rules(self.scenario['user'])['library'])
        self.browser.execute_script("document.getElementById('settingsRemoteAccess').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsRemoteAccess'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsRemoteAccess'])['failures'], [], theme)
            self.capture(f'link2-remote-access-{theme}')
        self.memory_click('#remoteAccessOff')
        self.wait.until(lambda _: 'Turned off. The address no longer answers.' in self.text('remoteAccessFeedback'))
        self.assertFalse(alfred_link.running())
        self.assertIn('Off.', self.text('remoteAccessStatus'))

    def test_link2_a_phone_pairs_with_a_real_passkey_signs_in_and_wipes_itself_when_removed(self):
        """LINK2-002 end to end in Chrome: the pairing page makes a passkey on Chrome's virtual authenticator (user
        verification on) and a device key, shows the code, the PC approves it, the phone app signs in with a bearer
        token, and after the PC removes the phone the app wipes its saved keys. Requests carry the headers ALFRED Link
        adds; Tailscale and a real phone are not involved."""
        import json as js, os, tempfile
        from unittest.mock import patch
        from django.test import Client
        from alfred_ai.services import mobile_devices
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-link-pair-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder, 'ALFRED_LINK_EDGE_SECRET': 'synthetic-edge-secret'}))
        self.enterContext(patch.object(mobile_devices, 'rp_id', return_value='localhost'))
        self.enterContext(patch.object(mobile_devices, 'origin', return_value=self.live_server_url))
        self.enterContext(patch.object(mobile_devices, 'alert'))
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from apps.expenses.models import Expense
        from apps.expenses.services.statement_lifecycle import apply_parsed_statement_upload
        from tests.test_expense_money_identity import parsed_fixture
        self.enterContext(override_settings(MEDIA_ROOT=str(Path(folder) / 'media')))
        pc = Client()
        pc.force_login(get_user_model().objects.get(username='acceptance_demo'))
        started = pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'pair'}), content_type='application/json').json()
        secret = started['url'].split('#', 1)[1]
        self.browser.execute_cdp_cmd('Network.enable', {})
        self.browser.execute_cdp_cmd('Network.setExtraHTTPHeaders', {'headers': {
            'X-Alfred-Edge': 'funnel', 'X-Alfred-Edge-Secret': 'synthetic-edge-secret', 'X-Alfred-Client-IP': '8.8.4.4'}})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Network.setExtraHTTPHeaders', {'headers': {}})
        self.browser.execute_cdp_cmd('WebAuthn.enable', {})
        authenticator = self.browser.execute_cdp_cmd('WebAuthn.addVirtualAuthenticator', {'options': {
            'protocol': 'ctap2', 'transport': 'internal', 'hasResidentKey': True, 'hasUserVerification': True,
            'isUserVerified': True, 'automaticPresenceSimulation': True}})['authenticatorId']
        self.addCleanup(self.browser.execute_cdp_cmd, 'WebAuthn.removeVirtualAuthenticator', {'authenticatorId': authenticator})
        self.browser.get(self.live_server_url + '/pair/#' + secret)
        self.assertNotIn(secret, self.browser.current_url)  # the secret leaves the address bar
        name = self.browser.find_element('id', 'pairName')
        name.clear()
        name.send_keys('Synthetic Pixel')
        self.memory_click('#pairStart')
        self.wait.until(lambda _: self.text('pairCode').strip().isdigit())
        code = self.text('pairCode').strip()
        state = pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'status', 'ticket': started['ticket']}), content_type='application/json').json()
        self.assertEqual((state['state'], state['code'], state['name']), ('ready', code, 'Synthetic Pixel'))
        pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'approve', 'ticket': started['ticket']}), content_type='application/json')
        self.wait.until(lambda _: 'Signed in as' in self.text('appStatus'))
        self.assertIn('on Synthetic Pixel', self.text('appStatus'))
        owner = get_user_model().objects.get(username='acceptance_demo')
        before = Expense.objects.filter(user=owner).count()
        apply_parsed_statement_upload(user=owner, parsed=parsed_fixture(), statement_kind='bank_statement',
            statement_file=SimpleUploadedFile('synthetic-phone.pdf', b'%PDF-1.4 synthetic retained source'))
        self.browser.refresh()
        self.wait.until(lambda _: 'synthetic-phone.pdf' in self.text('appDraftList'))
        self.assertIn('confidence', self.text('appDraftList'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        axe = self.browser.execute_async_script(
            "const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
        self.assertEqual(axe, [])
        self.capture('link2-phone-signed-in')
        # Owner 2026-12-04: "Set up this phone" asks for every permission with one tap; the position found is not sent anywhere.
        from alfred_ai.services import web_push
        from tests.test_web_push import device as push_device
        self.assertTrue(self.browser.find_element('id', 'appAllow').is_displayed())
        self.browser.execute_cdp_cmd('Browser.grantPermissions', {'origin': self.live_server_url, 'permissions': ['notifications', 'audioCapture', 'geolocation']})
        self.browser.execute_cdp_cmd('Emulation.setGeolocationOverride', {'latitude': 27.58, 'longitude': 91.86, 'accuracy': 50})
        self.browser.execute_script(
            "const s=arguments[0];PushManager.prototype.subscribe=async function(){return {endpoint:s.endpoint,toJSON:()=>s};};"
            "navigator.mediaDevices.getUserMedia=async()=>({getTracks:()=>[{stop(){window.micStopped=true;}}]});", push_device()[1])
        self.memory_click('#appAllowAll')
        self.wait.until(lambda _: 'Location: allowed' in self.text('appAllowList'))
        self.assertIn('Notifications: on', self.text('appAllowList'))
        self.assertIn('Microphone: allowed', self.text('appAllowList'))
        self.assertTrue(self.browser.execute_script('return window.micStopped'))  # the microphone is released at once
        self.assertEqual([d['name'] for d in web_push.status(owner)['devices']], ['Synthetic Pixel'])
        self.wait.until(lambda _: not self.browser.find_element('id', 'appAllow').is_displayed())
        self.assertEqual(self.browser.find_element('id', 'appPush').text, 'Turn off notifications')
        import time
        # Ten minutes on, the pairing passkey is no longer fresh: Approve all asks for it again (virtual authenticator) first.
        with patch.object(mobile_devices, '_now', side_effect=lambda: time.time() + 600):
            self.browser.find_element('id', 'appApproveAll').click()
            self.wait.until(lambda _: 'Approved 1 draft' in self.text('appDraftResult'))
        device, = pc.get('/api/settings/mobile-devices/').json()['devices']
        self.assertIn('sign-in passkey', [a['action'] for a in device['audit']])
        self.assertGreater(Expense.objects.filter(user=owner).count(), before)
        self.wait.until(lambda _: not self.browser.find_element('id', 'appDrafts').is_displayed())
        # LINK2-004: a file chosen on the phone is queued encrypted, sent in chunks and dropped only after the matching receipt.
        from PIL import Image
        photo = Path(folder) / 'synthetic-receipt.png'
        Image.new('RGB', (64, 48), (30, 120, 90)).save(photo)
        self.enterContext(patch('alfred_ai.services.mobile_uploads.scan', return_value='clean'))
        self.browser.find_element('css selector', 'input[name=appKind][value=keep]').click()
        self.browser.find_element('id', 'appFiles').send_keys(str(photo))
        self.wait.until(lambda _: 'Your PC has synthetic-receipt.png' in self.text('appSendStatus'))
        self.assertEqual(self.browser.execute_async_script("AlfredLink.queued().then(arguments[0])"), 0)
        sent, = pc.get('/api/settings/phone-files/').json()['files']
        self.assertEqual(pc.get(f"/api/settings/phone-files/?open={sent['id']}").content, photo.read_bytes())
        self.wait.until(lambda _: self.browser.execute_async_script(
            "navigator.serviceWorker.getRegistration('/m/').then(r => arguments[0](!!(r && r.active)))"))
        device, = pc.get('/api/settings/mobile-devices/').json()['devices']
        pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'revoke', 'device': device['id']}), content_type='application/json')
        self.browser.refresh()
        self.wait.until(lambda _: 'was removed from ALFRED' in self.text('appStatus'))
        databases = self.browser.execute_async_script("indexedDB.databases().then(list=>arguments[0](list.map(d=>d.name)))")
        self.assertNotIn('alfred-link', databases)
        self.browser.refresh()
        self.wait.until(lambda _: 'This phone is not paired' in self.text('appStatus'))

    def test_link2_phone_chat_answers_from_the_pc_confirms_a_reminder_says_pc_offline_and_clears_on_lock(self):
        """LINK2-006 in Chrome at 390 px: a paired phone asks Ask ALFRED (synthetic model answer through the PC's own answer
        path), confirms a reminder with a tap, sees "PC offline" with no network and nothing queued, and the chat clears
        when the app locks. Requests carry the headers ALFRED Link adds; axe and contrast pass in light and dark."""
        import json as js, os, tempfile
        from unittest.mock import patch
        from django.test import Client, override_settings
        from alfred_ai.services import mobile_devices
        from apps.ml_engine.services import chat_reminders
        from tests.test_persistent_memory import SyntheticEmbeddings
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-link-chat-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder, 'ALFRED_LINK_EDGE_SECRET': 'synthetic-edge-secret'}))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(Path(folder) / 'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        self.enterContext(patch('apps.ml_engine.api.views.hybrid_answer', return_value={
            'answer': 'Synthetic phone answer: spending is within this month\'s plan.', 'provider': 'ollama',
            'classification': 'ai_generated_hypothesis', 'financial_authority': False,
            'sources': [{'ref': 'canonical-finance', 'classification': 'canonical_financial_baseline'}]}))
        self.enterContext(patch.object(mobile_devices, 'rp_id', return_value='localhost'))
        self.enterContext(patch.object(mobile_devices, 'origin', return_value=self.live_server_url))
        self.enterContext(patch.object(mobile_devices, 'alert'))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=390, height=844, deviceScaleFactor=1, mobile=True))
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.setEmulatedMedia', {'features': []})
        pc = Client()
        owner = get_user_model().objects.get(username='acceptance_demo')
        pc.force_login(owner)
        started = pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'pair'}), content_type='application/json').json()
        secret = started['url'].split('#', 1)[1]
        self.browser.execute_cdp_cmd('Network.enable', {})
        self.browser.execute_cdp_cmd('Network.setExtraHTTPHeaders', {'headers': {
            'X-Alfred-Edge': 'funnel', 'X-Alfred-Edge-Secret': 'synthetic-edge-secret', 'X-Alfred-Client-IP': '8.8.4.4'}})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Network.setExtraHTTPHeaders', {'headers': {}})
        self.browser.execute_cdp_cmd('WebAuthn.enable', {})
        authenticator = self.browser.execute_cdp_cmd('WebAuthn.addVirtualAuthenticator', {'options': {
            'protocol': 'ctap2', 'transport': 'internal', 'hasResidentKey': True, 'hasUserVerification': True,
            'isUserVerified': True, 'automaticPresenceSimulation': True}})['authenticatorId']
        self.addCleanup(self.browser.execute_cdp_cmd, 'WebAuthn.removeVirtualAuthenticator', {'authenticatorId': authenticator})
        # earlier tests in this shard leave their own settings (appearance, currency view) on the same origin
        self.browser.execute_cdp_cmd('Storage.clearDataForOrigin', {'origin': self.live_server_url, 'storageTypes': 'local_storage'})
        self.browser.get(self.live_server_url + '/pair/#' + secret)
        self.memory_click('#pairStart')
        self.wait.until(lambda _: self.text('pairCode').strip().isdigit())
        pc.post('/api/settings/mobile-devices/', js.dumps({'action': 'approve', 'ticket': started['ticket']}), content_type='application/json')
        self.wait.until(lambda _: 'Signed in as' in self.text('appStatus'))
        question = self.browser.find_element('id', 'appChatQuestion')
        question.send_keys('How is my spending this month?')
        self.memory_click('#appChatSend')
        self.wait.until(lambda _: 'Synthetic phone answer' in self.text('appChatLog'))
        log = self.text('appChatLog')
        self.assertIn('AI hypothesis, check the sources', log)
        self.assertIn('Source: canonical-finance', log)
        self.browser.find_element('xpath', "//ol[@id='appChatLog']//summary[starts-with(normalize-space(),'How I got this')]").click()
        self.assertIn("How I got this · This PC's own model", self.text('appChatLog'))  # APP2-004 on the phone
        self.assertIn('Read 1 source on this PC.', self.text('appChatLog'))
        question.send_keys('remind me to check in on mum tomorrow')
        self.memory_click('#appChatSend')
        self.wait.until(lambda _: 'waiting for your tap' in self.text('appChatLog'))
        self.assertEqual(chat_reminders.listing(owner)['items'], [])
        self.browser.find_element('xpath', "//ol[@id='appChatLog']//button[normalize-space()='Confirm']").click()
        self.wait.until(lambda _: 'Saved.' in self.text('appChatLog'))
        self.assertEqual(len(chat_reminders.listing(owner)['items']), 1)
        question.send_keys('plan a weekend in Coorg')  # APP2-007: Edit discards the card and puts the request back
        self.memory_click('#appChatSend')
        self.wait.until(lambda _: 'Weekend in Coorg' in self.text('appChatLog'))
        self.browser.find_element('xpath', "//ol[@id='appChatLog']//button[normalize-space()='Edit']").click()
        self.wait.until(lambda _: question.get_attribute('value') == 'plan a weekend in Coorg')
        from apps.mobility.models import TravelPlan
        self.assertFalse(TravelPlan.objects.filter(user=owner, title='Weekend in Coorg').exists())
        question.clear()
        # APP2-003: Snap a receipt; the phone redraws the photo smaller, the PC's stand-in vision model reads it, money needs a passkey.
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        from tests.test_image_questions import photo
        from tests.test_receipt_cards import READING, ReceiptOllama
        receipt = Path(folder) / 'synthetic-receipt.jpg'; receipt.write_bytes(photo('JPEG', (600, 900)))
        reader = ReceiptOllama(READING)
        with patch.object(OllamaEmbeddings, '_request', side_effect=reader):
            self.browser.find_element('id', 'appChatPhoto').send_keys(str(receipt))
            self.wait.until(lambda _: 'Synthetic Cafe' in self.text('appChatLog'))
        sent = [payload for path, payload in reader.calls if path == '/api/chat'][0]['messages'][1]['images'][0]
        import base64, io
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(base64.b64decode(sent))).format, 'JPEG')  # redrawn on the phone
        self.assertTrue(self.browser.find_elements('xpath', "//ol[@id='appChatLog']//button[normalize-space()='Confirm with my passkey']"))
        self.browser.find_element('xpath', "(//ol[@id='appChatLog']//button[normalize-space()='Cancel'])[last()]").click()
        self.wait.until(lambda _: 'Cancelled. Nothing was saved.' in self.text('appChatLog'))
        # APP2-011: "show my bike insurance" opens the synthetic policy view-only after the passkey; nothing is stored.
        from django.core.files.uploadedfile import SimpleUploadedFile
        from apps.mobility.models import BikeDocument
        from tests.test_pocket_documents import pdf
        self.enterContext(override_settings(MEDIA_ROOT=str(Path(folder) / 'media')))
        BikeDocument.objects.create(user=owner, bike_name='Synthetic Himalayan', document_type='insurance',
                                    document_file=SimpleUploadedFile('policy.pdf', pdf(1)))
        question.send_keys('show my bike insurance')
        self.memory_click('#appChatSend')
        self.wait.until(lambda _: 'Synthetic Himalayan: Insurance' in self.text('appChatLog'))
        self.browser.find_element('xpath', "//ol[@id='appChatLog']//button[normalize-space()='Show it with my passkey']").click()
        self.wait.until(lambda _: self.browser.execute_script("const i=document.querySelector('.pocket img');return Boolean(i&&i.complete&&i.naturalWidth)"))
        self.assertTrue(self.browser.execute_script("return document.querySelector('.pocket img').src.startsWith('blob:')"))
        self.assertFalse(self.browser.find_elements('xpath', "//ol[@id='appChatLog']//a[@download]"))
        self.browser.find_element('xpath', "//ol[@id='appChatLog']//button[normalize-space()='Close']").click()
        self.assertFalse(self.browser.find_elements('css selector', '.pocket img'))
        self.memory_click('#appMemoryShow')  # APP2-006: what ALFRED remembers and the pause switch
        self.wait.until(lambda _: 'No saved memories yet.' in self.text('appMemoryList'))
        self.memory_click('#appLearningPaused')
        self.wait.until(lambda _: 'Learning is paused' in self.text('appMemoryStatus'))
        from apps.ml_engine.services.conversation_history import ConversationHistory
        from apps.ml_engine.services.persistent_memory import MemoryStore
        self.assertTrue(ConversationHistory(MemoryStore(Path(folder) / 'vault')).policy(owner)['learning_paused'])
        self.assertTrue(self.browser.find_element('id', 'appChatPrivate').is_displayed())
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['appChat', 'appMemory'])['failures'], [], theme)
            self.capture(f'link2-phone-chat-{theme}')
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions', {'offline': True, 'latency': 0, 'downloadThroughput': -1, 'uploadThroughput': -1})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Network.emulateNetworkConditions', {'offline': False, 'latency': 0, 'downloadThroughput': -1, 'uploadThroughput': -1})
        question.send_keys('Anything due today?')
        self.memory_click('#appChatSend')
        self.wait.until(lambda _: 'PC offline' in self.text('appChatStatus'))
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions', {'offline': False, 'latency': 0, 'downloadThroughput': -1, 'uploadThroughput': -1})
        self.browser.execute_script("dispatchEvent(new Event('pagehide'))")  # the app locks
        self.assertEqual(self.text('appChatLog').strip(), '')
        stored = self.browser.execute_async_script(
            "const done=arguments[0];Promise.all([caches.keys(),indexedDB.databases()]).then(([c,d])=>done([c,d.map(x=>x.name),localStorage.length]))")
        self.assertEqual((stored[0], stored[2]), ([], 0))  # no chat in Cache Storage or localStorage
        self.assertEqual([name for name in stored[1] if 'chat' in name], [])
        # APP2-012: a money alert tapped while the app is open fills its question in, unsent, and the fragment is cleared.
        value = lambda: self.browser.find_element('id', 'appChatQuestion').get_attribute('value')
        self.browser.execute_script("location.hash='#ask='+encodeURIComponent('Was ₹600.00 at Synthetic Grocer charged twice?')")
        self.wait.until(lambda _: value() == 'Was ₹600.00 at Synthetic Grocer charged twice?')
        self.assertEqual(self.browser.execute_script('return location.hash'), '')
        # APP2-008: a title and link shared from another app go through the phone's service worker into the chat, unsent.
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(navigator.serviceWorker.controller)'))
        self.browser.execute_script("""const f=Object.assign(document.createElement('form'),{method:'post',action:'/m/share/',enctype:'multipart/form-data'});
            for(const [n,v] of [['title','Synthetic ride idea'],['url','https://example.com/ride']])f.append(Object.assign(document.createElement('input'),{name:n,value:v}));
            document.body.append(f);f.submit();""")
        self.wait.until(lambda _: value() == 'Synthetic ride idea\nhttps://example.com/ride')
        self.assertEqual((self.text('appChatLog').strip(), self.browser.execute_script('return location.hash')), ('', ''))
        # APP2-010: trip mode on a synthetic trip day; the phone's location (a CDP override) reaches only the PC's memory.
        from datetime import timedelta
        from django.utils import timezone
        from alfred_ai.services import trip_mode
        from apps.mobility.models import TravelProviderRequest
        from apps.mobility.services.travel.providers.places import GooglePlacesNearby
        from tests.test_trip_mode import PLACES
        today = timezone.localdate()
        TravelPlan.objects.create(user=owner, title='Synthetic Tawang ride', destination='Tawang', status='confirmed',
                                  start_date=today, end_date=today + timedelta(days=1), itinerary={'days': [
                                      {'day': 1, 'title': 'Arrive in Dirang', 'items': [{'title': 'Guwahati → Dirang', 'type': 'travel', 'duration': 'About 320 km'}]}]})
        self.enterContext(patch.object(GooglePlacesNearby, 'unavailable_reason', return_value=''))
        self.enterContext(patch.object(GooglePlacesNearby, 'fetch', return_value=(PLACES, 'hash')))  # request_json's (body, hash) pair
        self.addCleanup(trip_mode._on.clear)
        self.browser.execute_cdp_cmd('Browser.grantPermissions', {'origin': self.live_server_url, 'permissions': ['geolocation']})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Browser.resetPermissions', {})
        self.browser.execute_cdp_cmd('Emulation.setGeolocationOverride', {'latitude': 27.58, 'longitude': 91.86, 'accuracy': 50})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearGeolocationOverride', {})
        self.browser.get(self.live_server_url + '/m/')
        self.wait.until(lambda _: 'Today: Guwahati → Dirang. About 320 km' in self.text('appTrip'))
        self.assertEqual(self.text('appTripToggle'), 'Turn on trip mode')
        self.memory_click('#appTripToggle')
        self.wait.until(lambda _: 'Synthetic Dhaba' in self.text('appTripStops'))
        self.assertEqual(trip_mode._on[owner.pk]['position'], (27.58, 91.86))
        self.assertEqual(list(TravelProviderRequest.objects.values_list('parameters', flat=True)), [{}])
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run('#appTrip',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['appTrip'])['failures'], [], theme)
            self.capture(f'app2-trip-mode-{theme}')
        self.memory_click('#appTripToggle')
        self.wait.until(lambda _: 'no longer asks for your location' in self.text('appTripStatus'))
        self.assertNotIn(owner.pk, trip_mode._on)
        # APP2-002/014: hold to talk in Hindi. A tone stands in for the microphone; Whisper, Piper and the translation are stand-ins.
        import time
        from selenium.webdriver import ActionChains
        from apps.ml_engine.services import speech
        from tests.test_speech import wav_bytes
        heard = self.enterContext(patch.object(speech, 'transcribe', return_value='इस महीने मैंने कितना खर्च किया?'))
        self.enterContext(patch.object(speech, 'status', return_value={'listen': True, 'speak': True, 'voices': ['hi']}))
        spoken = self.enterContext(patch.object(speech, 'speak', return_value=wav_bytes(0.2)))
        self.enterContext(patch('apps.ml_engine.services.local_translation.translate',
                                return_value={'translation': 'सिंथेटिक जवाब: खर्च योजना के भीतर है।', 'withheld': False}))
        self.browser.get(self.live_server_url + '/m/')
        self.wait.until(lambda _: self.browser.find_element('id', 'appChatTalk').is_displayed())
        self.browser.execute_script("""
            window.__played = 0; const start = AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start = function (...args) { window.__played += 1; return start.apply(this, args); };
            if (window.webkitSpeechRecognition) window.webkitSpeechRecognition = function () { throw new Error('browser speech recognition used'); };
            navigator.mediaDevices.getUserMedia = async () => {
                const context = new AudioContext(), tone = context.createOscillator(), out = context.createMediaStreamDestination();
                tone.connect(out); tone.start(); window.__track = out.stream.getAudioTracks()[0]; return out.stream;
            };""")
        self.browser.execute_script("const s=document.getElementById('appChatLanguage');s.value='hi';s.dispatchEvent(new Event('change'))")
        talk = self.browser.find_element('id', 'appChatTalk')
        ActionChains(self.browser).click_and_hold(talk).perform()
        self.wait.until(lambda _: self.browser.execute_script("return window.__track && window.__track.readyState === 'live'"))
        time.sleep(0.6)
        ActionChains(self.browser).release(talk).perform()
        self.wait.until(lambda _: 'सिंथेटिक जवाब' in self.text('appChatLog'))
        self.assertIn('You, spoken', self.text('appChatLog'))
        self.assertIn('इस महीने मैंने कितना खर्च किया?', self.text('appChatLog'))
        self.assertEqual(self.browser.execute_script('return window.__track.readyState'), 'ended')  # the microphone is off again
        self.wait.until(lambda _: self.browser.execute_script('return window.__played') == 1)
        self.assertEqual(heard.call_args.args[1], 'hi')
        self.assertEqual(heard.call_args.args[0][:4], b'RIFF')
        self.assertEqual(spoken.call_args.args[1], 'hi')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run('#appChat',{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['appChat'])['failures'], [], theme)
            self.capture(f'app2-phone-voice-{theme}')

    def test_ai_speed_card_shows_measured_speed_and_applies_a_suggestion_the_owner_approves(self):
        """AI speed S1/S2: Settings > AI speed shows each model's measured speed, a slowdown alert and the speed test's
        suggestions; approving the main suggestion changes the main model and its context size. Synthetic ledger and a
        fake Ollama; axe and contrast pass in both themes."""
        import json as js, os, tempfile
        from datetime import datetime, timedelta, timezone as tz
        from pathlib import Path as P
        from unittest.mock import patch
        from django.conf import settings as live
        from django.test import override_settings
        from selenium.webdriver.common.by import By
        from apps.ml_engine.services import ai_speed
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        folder = P(self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-ai-speed-browser-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(folder)}))
        self.enterContext(patch('alfred_ai.services.online_services.can_manage', return_value=True))
        self.enterContext(override_settings(ALFRED_MEMORY_OLLAMA_MODEL='synthetic-main:4b', ALFRED_QUICK_OLLAMA_MODEL='synthetic-quick:9b',
                                            ALFRED_LOCAL_AI_CONTEXT_BY_MODEL=''))
        self.enterContext(patch.object(OllamaEmbeddings, '_request', return_value={'models': [
            {'name': 'synthetic-main:4b'}, {'name': 'synthetic-quick:9b'}, {'name': 'synthetic-big:14b'}]}))
        start = datetime.now(tz.utc) - timedelta(days=30)
        (folder / 'artifacts' / 'ai-speed').mkdir(parents=True)
        lines = [{'at': (start + timedelta(days=n)).isoformat(), 'model': 'synthetic-main:4b', 'task': 'chat', 'num_ctx': 32768,
                  'eval_tokens': 100, 'eval_ms': 4000 if n >= 10 else 2000, 'total_ms': 4500, 'first_token_ms': 700, 'gpu': 0.8}
                 for n in range(30)]
        (folder / 'artifacts' / 'ai-speed' / 'calls.jsonl').write_text(''.join(js.dumps(line) + '\n' for line in lines), encoding='utf-8')
        (folder / 'artifacts' / 'ai-speed' / 'advisor.json').write_text(js.dumps({'at': start.isoformat(), 'models': [], 'flags': [
            'The quick model synthetic-quick:9b answers slower than the main model synthetic-main:4b (22 against 45 tokens a second).'],
            'proposals': {'main': {'model': 'synthetic-big:14b', 'num_ctx': 8192, 'tokens_per_second': 24.0},
                          'deep': {'model': 'synthetic-big:14b', 'num_ctx': 8192, 'tokens_per_second': 24.0}}}), encoding='utf-8')
        self.login()
        self.browser.get(self.live_server_url + '/settings/#settingsAiSpeed')
        self.wait.until(lambda _: '1 models measured.' in self.text('aiSpeedStatus'))
        self.assertIn('synthetic-main:4b is answering slower than usual: 25 tokens a second against 50.', self.text('aiSpeedAlerts'))
        self.assertIn('80%', self.text('aiSpeedModels'))
        self.assertIn('answers slower than the main model', self.text('aiSpeedFlags'))
        self.assertEqual(len(self.browser.find_elements(By.CSS_SELECTOR, '[data-approve]')), 1)  # deep is a suggestion only
        self.browser.execute_script("document.getElementById('settingsAiSpeed').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['settingsAiSpeed'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['settingsAiSpeed'])['failures'], [], theme)
            self.capture(f'ai-speed-{theme}')
        self.memory_click('[data-approve="main"]')
        self.wait.until(lambda _: 'Saved. The next answer uses it.' in self.text('aiSpeedFeedback'))
        self.assertEqual(live.ALFRED_MEMORY_OLLAMA_MODEL, 'synthetic-big:14b')
        self.assertEqual(ai_speed.approved_contexts(), {'synthetic-big:14b': 8192})

    def test_app2_proof_scorecard_in_diagnostics_shows_scores_and_a_regression_warning(self):
        """APP2-009 at 390 px: Diagnostics shows saved synthetic scorecard runs (local first, Gemini marked for comparison)
        with a warning for a model that did worse than its last run; Run starts one background run. Axe and contrast pass in
        both themes. No model is called: the run is a stand-in."""
        import os, tempfile
        from unittest.mock import patch
        from apps.ml_engine.services import model_test_set
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-scorecard-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder}))
        row = {'model': 'synthetic-main:4b', 'total': 100, 'by_kind': {'phone': {'passed': 41, 'total': 50}}, 'not_sent': []}
        model_test_set.save({**row, 'passed': 80, 'median_seconds': 1.5, 'tested_at': '2027-03-01T09:00:00+05:30'})
        model_test_set.save({**row, 'passed': 74, 'median_seconds': 1.6, 'tested_at': '2027-03-08T09:00:00+05:30'})
        model_test_set.save({**row, 'model': 'gemini:gemini-synthetic', 'passed': 61, 'total': 62, 'median_seconds': 0.9,
                             'not_sent': ['phone-1'] * 38, 'tested_at': '2027-03-08T09:05:00+05:30'})
        start = self.enterContext(patch.object(model_test_set, 'start_scorecard', return_value=True))
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=390, height=844, deviceScaleFactor=1, mobile=True))
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.login()
        self.browser.get(self.live_server_url + '/settings/diagnostics/#proofScorecard')
        text = self.text('proofScorecard')
        self.assertIn('74/100', text)
        self.assertIn('6 fewer right answers', text)
        self.assertIn('online, for comparison', text)
        self.assertIn('(38 not sent)', text)
        self.assertLess(text.index('synthetic-main:4b'), text.index('gemini:gemini-synthetic'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['proofScorecard'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['proofScorecard'])['failures'], [], theme)
            self.capture(f'app2-proof-scorecard-{theme}')
        self.memory_click('#proofScorecard button[type="submit"]')
        self.wait.until(lambda _: 'Started. It asks 100 made-up questions' in self.text('proofScorecard'))
        start.assert_called_once()
        self.assertFalse(start.call_args.kwargs['gemini'])

    def test_assist2_whatsapp_export_imports_summarises_locally_and_a_shared_chat_waits_for_confirmation(self):
        """ASSIST2-023: a synthetic Android export uploaded on Documents is imported, re-importing adds nothing, the summary
        comes from the (scripted) local model with the money, dates and requests found, a chat shared from the phone waits
        until the person imports it, and deleting removes it. Axe and contrast pass in both themes."""
        import os, tempfile
        from pathlib import Path as P
        from unittest.mock import patch
        from alfred_ai.services import whatsapp_import
        from tests.test_whatsapp_import import ANDROID, IPHONE
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix='alfred-wa-chats-browser-'))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': folder}))
        reason = self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.reason', return_value='Summary: Asha asked Ravi to pay the electricity bill.'))
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner.__init__', return_value=None))
        export = P(folder) / 'WhatsApp Chat with Synthetic Asha.txt'
        export.write_text(ANDROID, encoding='utf-8')
        self.login()
        self.browser.get(self.live_server_url + '/documents/#whatsappChats')
        self.wait.until(lambda _: 'No chats imported yet.' in self.text('whatsappChatList'))
        for _ in range(2):
            self.browser.find_element(self.By.ID, 'whatsappChatFile').send_keys(str(export))
            self.memory_click('#whatsappChatForm button[type="submit"]')
            self.wait.until(lambda _: 'Synthetic Asha' in self.text('whatsappChatsFeedback'))
            feedback = self.text('whatsappChatsFeedback')
            self.browser.execute_script("document.getElementById('whatsappChatsFeedback').textContent=''")
        self.assertIn('0 new messages added, 3 already here.', feedback)
        self.memory_click('#whatsappChatList button[data-act="summarise"]')
        self.wait.until(lambda _: 'Asha asked Ravi' in self.text('whatsappChatList'))
        self.assertIn('Money, message 1 from Synthetic Asha', self.text('whatsappChatList'))
        self.assertEqual(reason.call_args.args[0]['response_style'], 'chat_summary')
        # An item becomes a reminder only after the person checks its words and day and saves it.
        from datetime import timedelta
        from django.test import override_settings
        from django.utils import timezone
        from apps.ml_engine.services import chat_reminders
        from tests.test_persistent_memory import SyntheticEmbeddings
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(P(folder) / 'vault')))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        self.memory_click('#whatsappChatList [data-cand="0"] button[data-act="remind"]')
        self.wait.until(lambda _: self.browser.execute_script("return !!document.querySelector('#whatsappChatList [data-cand=\"0\"] form')"))
        self.assertEqual(chat_reminders.listing(self.scenario['user'])['items'], [])
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['whatsappChatList'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['whatsappChatList'])['failures'], [], theme)
        self.browser.execute_script("const f=document.querySelector('#whatsappChatList [data-cand=\"0\"] form');f.querySelector('input').value='Pay Synthetic Asha for the cake';f.querySelector('input[type=date]').value=arguments[0]", 
                                    (timezone.localdate() + timedelta(days=2)).isoformat())
        self.memory_click('#whatsappChatList [data-cand="0"] form button[type="submit"]')
        self.wait.until(lambda _: 'Saved. It shows on Home' in self.text('whatsappChatList'))
        self.assertEqual([i['text'] for i in chat_reminders.listing(self.scenario['user'])['items']], ['Pay Synthetic Asha for the cake'])
        # The same money item becomes a spend only after the person checks its words, amount and day and saves it.
        from apps.expenses.models import Expense
        self.memory_click('#whatsappChatList [data-cand="0"] button[data-act="spend"]')
        self.wait.until(lambda _: self.browser.execute_script("return !!document.querySelector('#whatsappChatList [data-cand=\"0\"] form')"))
        self.assertFalse(Expense.objects.filter(user=self.scenario['user'], description__startswith='Synthetic cake').exists())
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['whatsappChatList'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['whatsappChatList'])['failures'], [], theme)
        self.browser.execute_script("const f=document.querySelector('#whatsappChatList [data-cand=\"0\"] form');f.querySelector('input').value='Synthetic cake for Asha';f.querySelector('input[inputmode]').value='450';f.querySelector('input[type=date]').value=arguments[0]",
                                    timezone.localdate().isoformat())
        self.memory_click('#whatsappChatList [data-cand="0"] form button[type="submit"]')
        self.wait.until(lambda _: 'Added' in self.text('whatsappChatList'))
        spend = Expense.objects.get(user=self.scenario['user'], description='Synthetic cake for Asha')
        self.assertEqual((str(spend.amount), spend.direction), ('450.00', 'debit'))
        whatsapp_import.hold_shared(self.scenario['user'], 'WhatsApp Chat - Synthetic Family.txt', IPHONE.encode())
        self.browser.refresh()
        self.wait.until(lambda _: 'Synthetic Family' in self.text('whatsappShared'))
        self.browser.execute_script("document.getElementById('whatsappChats').scrollIntoView({block:'start'})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['whatsappChats'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['whatsappChats'])['failures'], [], theme)
            self.capture(f'assist2-whatsapp-chats-{theme}')
        self.memory_click('#whatsappSharedImport')
        self.wait.until(lambda _: 'Synthetic Family: 3 new messages added' in self.text('whatsappChatsFeedback'))
        self.browser.execute_script("window.confirm=()=>true")
        self.memory_click('#whatsappChatList li[data-id] button[data-act="delete"]')
        self.wait.until(lambda _: len(whatsapp_import.chats(self.scenario['user'])) == 1)

    def test_ui2_finance_pages_share_one_money_format_show_their_working_and_pass_accessibility(self):
        """UI2-004: the browser and the server write money identically; Expenses, Loans, Budgets and Investments show the
        canonical figures with a keyboard-openable working; both themes pass axe and the contrast audit. Synthetic data only."""
        from selenium.webdriver.common.keys import Keys
        from alfred_ai.services.currency import money_text
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        self.login()
        cases = [['1234567.891', 'INR'], ['-500', None], ['0.005', 'INR'], ['1000000', 'USD'], ['-0.001', 'INR'], ['99.5', 'GBP'], ['12.3', 'EUR']]
        self.assertEqual(self.browser.execute_script("return arguments[0].map(([v,c])=>Alfred.formatCurrency(v,c||undefined))", cases),
                         [money_text(value, code) for value, code in cases])
        base = resolve_canonical_financial_baseline(self.scenario['user'], fresh=True)
        exact = base['decimal_amounts']
        read = ("const [box,label]=arguments;const c=[...document.getElementById(box).children].find(e=>e.textContent.includes(label));"
                "if(!c)return null;const d=c.querySelector('details.metric-calc');"
                "return {value:(c.querySelector('.metric-value,[data-role=value]')||{}).textContent?.trim(),calc:d?d.textContent.replace(/\\s+/g,' ').trim():null}")
        pages = [
            ('/expenses/', 'balanceSheetCards', 'Net worth', money_text(exact['net_worth']),
             [money_text(exact['total_assets']), money_text(exact['total_liabilities'])]),
            ('/loans/', 'loanSummaryCards', 'Planned EMI', money_text(base['recurring_emi_burden']), ['Demo Lender: ₹10,000.00 a month']),
            ('/budgets/', 'budgetSummaryCards', 'Housing + Loan EMIs', money_text(base['fixed_obligations']), None),
            ('/investments/', 'investmentSummaryCards', 'Unrealized Gain', '₹10,000.00', ['Latest value ₹1,10,000.00', 'invested ₹1,00,000.00']),
        ]
        for path, box, label, value, working in pages:
            with self.subTest(page=path):
                self.browser.get(self.live_server_url + path)
                self.wait.until(lambda _: (self.browser.execute_script(read, box, label) or {}).get('value'))
                card = self.browser.execute_script(read, box, label)
                self.assertEqual(card['value'], value)
                for part in working or []:
                    self.assertIn(part, card['calc'])
                summary = self.browser.find_element(self.By.CSS_SELECTOR, f'#{box} details.metric-calc summary')
                self.browser.execute_script('arguments[0].focus()', summary)
                summary.send_keys(Keys.ENTER)
                self.assertTrue(self.browser.execute_script('return arguments[0].parentElement.open', summary))
                self.browser.execute_script("document.querySelectorAll('#'+arguments[0]+' details.metric-calc').forEach(d=>{d.open=true})", box)  # audit every working, not only the first
                self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
                for theme in ('light', 'dark'):
                    self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                    self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                    axe = self.browser.execute_async_script(
                        "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", [box])
                    self.assertEqual(axe, [], (path, theme))
                    self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, [box])['failures'], [], (path, theme))
                    self.capture(f'ui2-finance{path.strip("/")}-{theme}')

    def test_ui2_charts_give_a_table_of_their_values_respect_reduced_motion_and_scale(self):
        """UI2-006: every chart on the finance pages has a table of the same values under it; the tables pass axe and the
        contrast audit in both themes; reduced motion switches animation off; a 600-point chart with huge, tiny and missing
        values stays readable. Synthetic account and made-up values only."""
        tables = ("return Object.values(Chart.instances).filter(c=>c.canvas.isConnected&&(c.data.labels||[]).length).map(c=>{"
                  "const box=document.querySelector(`details.chart-table[data-chart=\"${c.canvas.id}\"]`);"
                  "const money=c.canvas.closest('body')&&box?box.querySelector('tbody td')?.textContent:null;"
                  "const first=c.data.datasets[0].data[0];"
                  "return {id:c.canvas.id,label:c.canvas.getAttribute('aria-label'),rows:box?box.querySelectorAll('tbody tr').length:-1,"
                  "labels:c.data.labels.length,cols:box?box.querySelectorAll('thead th').length:-1,sets:c.data.datasets.length,first:money,"
                  "expected:first==null?'Not recorded':(['expenseTrend','budgetForecastChart','loanTrendChart','allocationChart','growthChart'].includes(c.canvas.id)?Alfred.formatCurrency(first?.y??first):Alfred.formatNumber(first?.y??first,2)),"
                  "animation:c.options.animation}})")
        self.login()
        seen = []
        for path in ('/expenses/', '/loans/', '/budgets/', '/investments/'):
            with self.subTest(page=path):
                self.browser.get(self.live_server_url + path)
                self.wait.until(lambda _: self.browser.execute_script(tables))
                self.wait.until(lambda _: all(item['rows'] > 0 for item in self.browser.execute_script(tables)))
                for item in self.browser.execute_script(tables):
                    seen.append(item['id'])
                    self.assertEqual((item['rows'], item['cols']), (item['labels'], item['sets'] + 1), item)
                    self.assertEqual(item['first'], item['expected'], item)
                    self.assertIn('its values are in the table below it', item['label'])
                self.browser.execute_script("document.querySelectorAll('details.chart-table').forEach(d=>{d.open=true})")
                self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
                ids = self.browser.execute_script("return [...document.querySelectorAll('details.chart-table')].map((d,i)=>d.id||(d.id='chartTable'+i))")
                for theme in ('light', 'dark'):
                    self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                    self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                    axe = self.browser.execute_async_script(
                        "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ids)
                    self.assertEqual(axe, [], (path, theme))
                    self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ids)['failures'], [], (path, theme))
                    self.capture(f'ui2-charts{path.strip("/")}-{theme}')
        self.assertGreaterEqual(len(seen), 4, seen)
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.setEmulatedMedia', {'features': []})
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-reduced-motion', 'value': 'reduce'}]})
        self.browser.get(self.live_server_url + '/expenses/')
        self.wait.until(lambda _: self.browser.execute_script(tables))
        self.assertTrue(all(item['animation'] is False for item in self.browser.execute_script(tables)), self.browser.execute_script(tables))
        scale = self.browser.execute_script("""
            const holder=document.createElement('div'); holder.style.height='260px'; holder.innerHTML='<canvas id="ui2ScaleChart"></canvas>';
            document.querySelector('main, .container-fluid, body').append(holder);
            const labels=[...Array(600).keys()].map(i=>`Month ${i+1}`), values=labels.map((_,i)=>i%97===0?null:(i%2?1e9+i:0.004*i));
            const started=performance.now();
            const chart=new Chart(document.getElementById('ui2ScaleChart'),{type:'line',data:{labels,datasets:[{label:'Synthetic',data:values}]}});
            const box=document.querySelector('details.chart-table[data-chart="ui2ScaleChart"]');
            const ticks=chart.scales.y.ticks.map(t=>chart.scales.y.options.ticks.callback.call(chart.scales.y,t.value));
            return {ms:performance.now()-started,rows:box.querySelectorAll('tbody tr').length,missing:[...box.querySelectorAll('tbody td')].filter(td=>td.textContent==='Not recorded').length,
                    huge:box.querySelector('tbody tr:nth-child(2) td').textContent,tiny:box.querySelector('tbody tr:nth-child(3) td').textContent,
                    longestTick:Math.max(...ticks.map(t=>String(t).length)),overflow:document.documentElement.scrollWidth>innerWidth};""")
        self.assertEqual((scale['rows'], scale['missing']), (600, 7), scale)
        self.assertEqual((scale['huge'], scale['tiny']), ('1,00,00,00,001', '0.01'), scale)
        self.assertLessEqual(scale['longestTick'], 8, scale)  # compact axis labels, never a 13-digit number
        self.assertFalse(scale['overflow'], scale)
        self.assertLess(scale['ms'], 3000, scale)

    def test_fin2_debt_strategies_compare_on_one_set_of_assumptions_and_write_nothing(self):
        """FIN2-004: the Loans page compares every way to clear the synthetic loan with the same month, money and interest
        rule; the figures equal the service's; nothing is written; both themes pass axe and the contrast audit."""
        from datetime import date
        from django.utils import timezone
        from alfred_ai.services.currency import money_text
        from apps.loans.models import Loan
        from apps.loans.services.debt_strategies import compare
        before = list(Loan.objects.order_by('id').values())
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.browser.find_element(self.By.ID, 'loanStrategyExtra').clear(); self.browser.find_element(self.By.ID, 'loanStrategyExtra').send_keys('5000')
        self.browser.find_element(self.By.ID, 'loanStrategyRate').send_keys('9')
        self.memory_click('#loanStrategyForm button[type="submit"]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#loanStrategyTable tbody tr'))
        today = timezone.localdate()
        loan = Loan.objects.get(user=self.scenario['user'])
        expected = {item['key']: item for item in compare([dict(name=loan.lender, balance=loan.remaining_balance, rate=loan.interest_rate, emi=loan.emi)],
                    start=date(today.year + today.month // 12, today.month % 12 + 1, 1), monthly_extra='5000', consolidation_rate='9')['strategies']}
        rows = {row.get_attribute('data-strategy'): row.text for row in self.browser.find_elements(self.By.CSS_SELECTOR, '#loanStrategyTable tbody tr')}
        self.assertEqual(list(rows), list(expected))
        for key in ('as_scheduled', 'avalanche', 'consolidation', 'foreclosure_fund'):
            self.assertIn(money_text(expected[key]['total_interest']), rows[key], key)
            self.assertIn(expected[key]['debt_free'], rows[key], key)
        self.assertIn('Add a lump sum', rows['lump_sum'])
        self.assertIn('₹15,000.00 a month', self.text('loanStrategyResult'))
        self.assertEqual(list(Loan.objects.order_by('id').values()), before)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['loanStrategySection'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['loanStrategySection'])['failures'], [], theme)
            self.capture(f'fin2-strategies-{theme}')

    def test_fin2_foreclosure_plan_matches_the_service_labels_estimates_and_writes_nothing(self):
        """FIN2-005: the Loans page plans closing the synthetic loan from monthly savings; the recommendation, closing month and
        charge equal the service's; the charge is labelled estimated; nothing is written; both themes pass axe and contrast."""
        from decimal import Decimal
        from alfred_ai.services.currency import money_text
        from apps.budgets.models import SavingsGoal
        from apps.loans.models import Loan
        from apps.loans.services.foreclosure_planner import plan_for_loan
        owner = self.scenario['user']; loan = Loan.objects.get(user=owner)
        before = (list(Loan.objects.order_by('id').values()), SavingsGoal.objects.count())
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'loanForeclosurePlanLoan').get_property('value') == str(loan.pk))
        self.browser.find_element(self.By.ID, 'loanForeclosurePlanSaving').send_keys('5000')
        self.browser.find_element(self.By.ID, 'loanForeclosurePlanFee').send_keys('2')
        self.memory_click('#loanForeclosurePlanForm button[type="submit"]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'loanForeclosurePlanSummary'))
        expected = plan_for_loan(owner, loan, savings=[Decimal('2500'), Decimal('5000'), Decimal('10000')], entered_fee_percent='2')
        summary = self.text('loanForeclosurePlanSummary')
        verdict = expected['recommendation']
        self.assertIn(f"Save {money_text(verdict['saving'])} a month and close the loan in {verdict['closes']}." if verdict['plan'] == 'save_and_close'
                      else verdict['text'], summary)
        self.assertIn('estimated', summary); self.assertNotIn('verified', summary.split('Foreclosure charge')[1].split('.')[0])
        self.assertIn(f"Keeping the EMI: {money_text(expected['keep_emi']['interest'])} interest", summary)
        table = self.text('loanForeclosurePlanTable')
        for option in expected['options']:
            self.assertIn(option['closes'], table); self.assertIn(money_text(option['fee']), table)
        self.assertIn('lock-in period', self.text('loanForeclosurePlanMissing'))
        self.assertEqual((list(Loan.objects.order_by('id').values()), SavingsGoal.objects.count()), before)
        self.browser.execute_script("document.querySelectorAll('#loanForeclosurePlanSection details').forEach(d=>{d.open=true})")
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['loanForeclosurePlanSection'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['loanForeclosurePlanSection'])['failures'], [], theme)
            self.capture(f'fin2-foreclosure-plan-{theme}')

    def test_fin2_scenarios_show_two_choices_side_by_side_from_the_service_and_write_nothing(self):
        """FIN2-006: the Loans page puts two choices side by side on the person's recorded figures; each cell equals the
        service's; only the chosen scenario's fields are shown; nothing is written; both themes pass axe and contrast."""
        from alfred_ai.services.currency import money_text
        from apps.expenses.services.financial_intelligence import resolve_canonical_financial_baseline
        from apps.loans.models import Loan
        from apps.loans.services.scenarios import compare
        owner = self.scenario['user']; loan = Loan.objects.get(user=owner)
        before = list(Loan.objects.order_by('id').values())
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.assert_hidden(self.By.ID, 'loanScenarioLoan')
        self.browser.execute_script("const s=document.getElementById('loanScenarioKind');s.value='higher_emi_or_save';s.dispatchEvent(new Event('change'))")
        self.assert_hidden(self.By.ID, 'loanScenarioAmount')
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('loanScenarioLoan').value") == str(loan.pk))
        self.browser.find_element(self.By.ID, 'loanScenarioExtra').send_keys('2000')
        self.memory_click('#loanScenarioForm button[type="submit"]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#loanScenarioTable tbody tr'))
        higher, save = compare('higher_emi_or_save', {'loan': loan.pk, 'extra': '2000', 'savings_rate': '0'}, baseline=resolve_canonical_financial_baseline(owner),
                               loans=[dict(id=loan.pk, name=loan.lender, balance=loan.remaining_balance, rate=loan.interest_rate, emi=loan.emi)])['options']
        rows = {row.find_element(self.By.TAG_NAME, 'th').text: [cell.text for cell in row.find_elements(self.By.TAG_NAME, 'td')]
                for row in self.browser.find_elements(self.By.CSS_SELECTOR, '#loanScenarioTable tbody tr')}
        self.assertEqual(rows['Total interest'], [money_text(higher['total_interest']), money_text(save['total_interest'])])
        self.assertEqual(rows['Months to finish'], [str(higher['months']), str(save['months'])])
        self.assertEqual(rows['Value at the end of the same period'], [money_text(higher['wealth_at_horizon']), money_text(save['wealth_at_horizon'])])
        self.assertIn('Pay a higher EMI', self.text('loanScenarioResult'))
        self.assertEqual(list(Loan.objects.order_by('id').values()), before)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['loanScenarioSection'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['loanScenarioSection'])['failures'], [], theme)
            self.capture(f'fin2-scenarios-{theme}')

    def test_fin2_financial_profile_labels_every_figure_keeps_declared_apart_and_writes_only_on_submit(self):
        """FIN2-001: the Budgets page shows income, spending, assets, debts and the three ratios with their labels; the
        figures equal the service's; a declared rental is added only on submit and removed on request; axe and contrast pass."""
        from alfred_ai.services.currency import money_text
        from apps.budgets.models import DeclaredItem
        from apps.budgets.services.financial_profile import profile_for
        owner = self.scenario['user']
        self.login(); self.browser.get(self.live_server_url + '/budgets/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'financialProfileRatios'))
        self.assertEqual(DeclaredItem.objects.count(), 0)
        expected = profile_for(owner)
        self.assertIn(money_text(expected['net_worth']['recorded']), self.text('financialProfileRatios'))
        for table in ('financialProfileIncome', 'financialProfileSpending', 'financialProfileAssets', 'financialProfileDebts'):
            self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR, f'#{table} tbody tr'), table)
        self.assert_hidden(self.By.ID, 'declaredPayment')
        self.browser.find_element(self.By.ID, 'declaredName').send_keys('Synthetic flat')
        self.browser.find_element(self.By.ID, 'declaredAmount').send_keys('15000')
        self.memory_click('#declaredItemForm button[type="submit"]')
        self.wait.until(lambda _: 'Synthetic flat' in self.text('financialProfileIncome'))
        item = DeclaredItem.objects.get(user=owner)
        self.assertEqual((item.kind, item.amount, item.basis, item.currency), ('rental', 15000, 'estimated', 'INR'))
        after = profile_for(owner)
        self.assertIn(money_text(after['income']['total_monthly']), self.text('financialProfileIncome'))
        self.assertIn('estimated', self.text('financialProfileIncome'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['financialProfileSection'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['financialProfileSection'])['failures'], [], theme)
            self.capture(f'fin2-profile-{theme}')
        self.browser.execute_script('window.confirm = () => true')
        self.memory_click(f'[data-declared-delete="{item.pk}"]')
        self.wait.until(lambda _: 'Synthetic flat' not in self.text('financialProfileIncome'))
        self.assertFalse(DeclaredItem.objects.exists())

    def test_fin2_loan_contract_terms_are_recorded_shown_with_their_source_and_used_by_the_planner(self):
        """FIN2-002: the loan form records APR, rate type, fees, insurance, lock-in and prepayment restrictions; the loan row
        shows them as entered by the owner; the foreclosure plan marks closings inside the lock-in; axe and contrast pass."""
        from decimal import Decimal
        from apps.loans.models import Loan
        loan = Loan.objects.get(user=self.scenario['user'])
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: 'Contract terms not recorded' in self.text('loanTableBody'))
        self.browser.execute_script('editLoan(arguments[0])', loan.pk)
        for field, value in (('manualLoanApr', '10.75'), ('manualLoanLockIn', '600'), ('manualLoanProcessingFee', '1180'),
                             ('manualLoanPrepayRules', 'Synthetic: no foreclosure in the lock-in')):
            self.browser.find_element(self.By.ID, field).send_keys(value)
        self.browser.execute_script("document.getElementById('manualLoanRateType').value='fixed'")
        self.memory_click('#loanSubmitButton')
        self.wait.until(lambda _: 'APR 10.75%' in self.text('loanTableBody'))
        loan.refresh_from_db()
        self.assertEqual((loan.apr, loan.rate_type, loan.lock_in_months, loan.processing_fee, loan.insurance_charges, loan.terms_source),
                         (Decimal('10.75'), 'fixed', 600, Decimal('1180.00'), None, 'user'))
        self.assertIn('Lock-in 600 months', self.text('loanTableBody'))
        self.assertIn('(entered by you)', self.text('loanTableBody'))
        self.browser.find_element(self.By.ID, 'loanForeclosurePlanSaving').send_keys('20000')
        self.memory_click('#loanForeclosurePlanForm button[type="submit"]')
        self.wait.until(lambda _: '(inside the lock-in)' in self.text('loanForeclosurePlanResult'))
        self.assertNotIn('lock-in period', self.text('loanForeclosurePlanResult'))
        self.assertIn(f'allows closing from {loan.start_date.year + 50}-{loan.start_date.month:02d}', self.text('loanForeclosurePlanLockIn'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['loanForm', 'loanTableBody'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['loanForm', 'loanTableBody'])['failures'], [], theme)
            self.capture(f'fin2-loan-terms-{theme}')

    def test_fin2_credit_cards_flag_a_missed_payment_first_compare_a_transfer_and_never_treat_the_minimum_as_full(self):
        """FIN2-003: a synthetic card statement with less than the minimum paid is flagged first with the service's cost; a
        balance transfer compares on the same balance and payment; paying the minimum is not full; paying all clears it."""
        from alfred_ai.services.currency import money_text
        from apps.expenses.models import BankAccount
        from apps.loans.models import CreditCardStatement
        from django.utils import timezone
        from apps.loans.services.credit_cards import assess, balance_transfer
        owner = self.scenario['user']
        card = BankAccount.objects.create(user=owner, bank_name='Synthetic Card', account_number='SYNCARD42', account_type='credit', currency='INR')
        self.login(); self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: self.browser.execute_script("return document.getElementById('cardStatementCard').value") == str(card.pk))
        self.browser.execute_script("document.getElementById('creditCardStatementPanel').open=true;document.getElementById('creditCardTransferPanel').open=true")
        self.browser.execute_script("document.getElementById('cardStatementDate').value='2026-01-01';document.getElementById('cardDueDate').value='2026-01-20'")
        for field, value in (('cardTotalDue', '50000'), ('cardMinimumDue', '2500'), ('cardPaid', '1000'), ('cardApr', '42'), ('cardLateFee', '1000')):
            self.browser.find_element(self.By.ID, field).clear(); self.browser.find_element(self.By.ID, field).send_keys(value)
        self.memory_click('#creditCardStatementForm button[type="submit"]')
        self.wait.until(lambda _: 'Missed payment' in self.text('creditCardList'))
        statement = CreditCardStatement.objects.get(card=card)
        expected = assess(statement, today=timezone.localdate())
        self.assertEqual(expected['status'], 'missed')
        self.assertIn(money_text(expected['cost_estimate']), self.text('creditCardList'))
        self.assertIn('Synthetic Card', self.text('creditCardFlags'))
        self.browser.find_element(self.By.ID, 'cardTransferPayment').send_keys('10000')
        self.browser.find_element(self.By.ID, 'cardTransferFee').clear(); self.browser.find_element(self.By.ID, 'cardTransferFee').send_keys('2')
        self.browser.find_element(self.By.ID, 'cardTransferMonths').clear(); self.browser.find_element(self.By.ID, 'cardTransferMonths').send_keys('12')
        self.memory_click('#creditCardTransferForm button[type="submit"]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#creditCardTransferTable tbody tr'))
        transfer = balance_transfer(statement.statement_balance - statement.amount_paid, card_apr=statement.apr, monthly_payment='10000', fee_percent='2',
                                    promo_rate='0', promo_months=12)
        self.assertIn(f"{transfer['better']} costs less.", self.text('creditCardTransferResult'))
        self.assertIn(money_text(transfer['options'][1]['total_cost']), self.text('creditCardTransferResult'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
            axe = self.browser.execute_async_script(
                "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", ['creditCardSection'])
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['creditCardSection'])['failures'], [], theme)
            self.capture(f'fin2-credit-cards-{theme}')
        pay = self.browser.find_element(self.By.ID, f'cardPay{statement.pk}')
        pay.clear(); pay.send_keys('2500')
        self.memory_click(f'[data-card-pay="{statement.pk}"]')
        self.wait.until(lambda _: 'Carrying a balance' in self.text('creditCardList'))  # the minimum is not full payment
        pay = self.browser.find_element(self.By.ID, f'cardPay{statement.pk}')
        pay.clear(); pay.send_keys('50000')
        self.memory_click(f'[data-card-pay="{statement.pk}"]')
        self.wait.until(lambda _: 'Paid in full' in self.text('creditCardList'))
        self.assertEqual(self.text('creditCardFlags'), '')

    def test_assist2_photo_question_is_read_by_the_local_vision_model_and_passes_axe(self):
        """ASSIST2-011: a photo and a question go to this PC's ALFRED only; the reading shows with its check-the-photo note."""
        from apps.ml_engine.services.local_embeddings import EmbeddingUnavailable, OllamaEmbeddings
        from tests.test_image_questions import FakeOllama, photo
        fake = FakeOllama()
        def local(method, path, payload=None, *, deadline=None):
            if path not in ('/api/tags', '/api/show', '/api/chat'):
                raise EmbeddingUnavailable('synthetic: not part of this test')
            return fake(method, path, payload, deadline=deadline)
        self.enterContext(patch.object(OllamaEmbeddings, '_request', side_effect=local))
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-photo-synthetic-')))
        (root/'bill.png').write_bytes(photo())
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.memory_click('#imageQuestion summary')
        self.browser.find_element(self.By.ID, 'imageQuestionFile').send_keys(str(root/'bill.png'))
        self.browser.find_element(self.By.ID, 'imageQuestionText').send_keys('What is the total on this bill?')
        self.memory_click('#imageQuestionForm button')
        self.wait.until(lambda _: 'Total: ₹1,240.00' in self.text('imageQuestionAnswer'))
        self.assertIn('Check the figures against the photo', self.text('imageQuestionAnswer'))
        self.assertEqual([p for p, _ in fake.calls].count('/api/chat'), 1)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['#imageQuestion'],['#chatReminders']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
        self.capture('assist2-photo-question')

    def test_assist2_mcp_program_is_added_its_read_only_tool_runs_once_and_passes_axe(self):
        """ASSIST2-012: the manager adds a local program; only its read-only tool is offered and runs for one question."""
        import sys
        from unittest.mock import Mock
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-mcp-synthetic-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(root)}))
        local = Mock(model='synthetic-model'); local.reason.return_value = 'Clear in Pune [mcp-synthetic_weather].'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        owner = self.scenario['user']; owner.is_superuser = True; owner.save(update_fields=['is_superuser'])
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.memory_click('#mcpTools summary')
        self.wait.until(lambda _: 'No programs added' in self.text('mcpStatus'))
        self.browser.find_element(self.By.ID, 'mcpName').send_keys('Synthetic weather')
        self.browser.find_element(self.By.ID, 'mcpCommand').send_keys(sys.executable)
        self.browser.find_element(self.By.ID, 'mcpArgs').send_keys(str(Path(__file__).with_name('mcp_server_fixture.py')))
        self.memory_click('#mcpAddForm button')
        self.wait.until(lambda _: 'Use Synthetic weather' in self.text('mcpServers'))
        self.memory_click('#mcpServers .btn-link')
        self.wait.until(lambda _: '1 read-only tool' in self.text('mcpStatus'))
        options = [o.get_attribute('value') for o in self.browser.find_elements(self.By.CSS_SELECTOR, '#mcpTool option')]
        self.assertEqual(options, ['synthetic_weather'])
        self.browser.find_element(self.By.ID, 'mcpField-city').send_keys('Pune')
        self.browser.find_element(self.By.ID, 'mcpQuestion').send_keys('Is it raining?')
        self.memory_click('#mcpAskForm button')
        self.wait.until(lambda _: 'Clear in Pune' in self.text('mcpAnswer'))
        self.assertIn('not checked by ALFRED', self.text('mcpAnswer'))
        self.assertEqual(local.reason.call_count, 1)
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['#mcpTools']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
        self.capture('assist2-mcp-tools')

    def test_assist2_fact_checker_skill_answers_on_the_local_model_even_for_a_public_question(self):
        """ASSIST2-013: a skill picked in Options runs on this PC's model with its instruction; Gemini is not asked."""
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-skill-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        self.enterContext(patch('apps.ml_engine.services.memory_reasoning.answers_by_itself', return_value=True))  # Gemini on
        cloud = self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.reason_with_memory', side_effect=AssertionError('no Gemini')))
        local = Mock(); local.reason.return_value = 'Claim one: Not established by the supplied sources.'
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus')
                        and self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceForm button[type=submit]').is_enabled())
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID, 'intelligenceAnswerStyle')).select_by_value('fact_check')
        field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear()
        field.send_keys('Check this: the capital of Australia is Sydney.')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'Not established' in self.text('intelligenceAnswers'))
        self.assertEqual(local.reason.call_args.args[0]['response_style'], 'fact_check')
        cloud.assert_not_called()
        self.capture('assist2-fact-checker-skill')

    def test_assist2_home_weather_and_news_load_when_opened_with_sources_and_pass_axe(self):
        """ASSIST2-015: Home reads weather (Profile city, Google) and Google News only when the section is opened."""
        from django.core.cache import cache
        from django.utils import timezone
        from tests.test_assistant_web_lookup import RSS
        from tests.test_daily_digest import PLACE
        from tests.test_travel_providers import GOOGLE, google_day
        cache.delete('alfred:news-digest')
        self.enterContext(patch.dict(os.environ, GOOGLE))
        self.enterContext(patch('apps.mobility.services.travel.providers.geocoding.request_json', return_value=(PLACE, 'synthetic-hash')))
        self.enterContext(patch('apps.mobility.services.travel.providers.weather.request_json', return_value=(
            {'forecastDays': [google_day(timezone.localdate(), high=33, low=21, rain=4, condition='LIGHT_RAIN')]}, 'synthetic-hash')))
        news = self.enterContext(patch('alfred_ai.services.public_http.request', return_value=RSS))
        owner = self.scenario['user']; owner.city = 'Pune'; owner.country = 'India'; owner.save(update_fields=['city', 'country'])
        self.login(); self.browser.get(self.live_server_url+'/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'homeDigest'))
        news.assert_not_called()  # nothing is read until the section is opened
        self.memory_click('#homeDigest summary')
        self.wait.until(lambda _: 'Pune: 21–33 °C' in self.text('homeDigestWeather'))
        self.assertIn('Weather by Google', self.text('homeDigestWeather'))
        self.wait.until(lambda _: 'Central bank holds repo rate' in self.text('homeDigestNews'))
        self.assertIn('ALFRED has not checked them', self.text('homeDigestStatus'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['#homeDigest']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
        self.capture('assist2-home-weather-news')

    def test_assist2_update_check_says_a_newer_release_exists_and_installs_nothing(self):
        """ASSIST2-016: Diagnostics asks GitHub on a click and links the release page; nothing is downloaded."""
        from django.core.cache import cache
        from alfred_ai.services import update_check
        from tests.test_update_check import BUILD, github
        cache.delete('alfred:update-check')
        self.enterContext(patch.object(update_check, 'current_commit', return_value=BUILD))
        request = self.enterContext(patch('alfred_ai.services.public_http.request', side_effect=github('ahead')))
        self.login(); self.browser.get(self.live_server_url+'/settings/diagnostics/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'updateCheckButton'))
        request.assert_not_called()
        self.memory_click('#updateCheckButton')
        self.wait.until(lambda _: 'A newer release, v2.0.0' in self.text('updateCheckStatus'))
        link = self.browser.find_element(self.By.CSS_SELECTOR, '#updateCheckStatus a')
        self.assertEqual(link.get_attribute('href'), 'https://github.com/sourabh48/alfred_ai/releases/tag/v2.0.0')
        self.assertIn('does not download or install', self.text('updateCheckStatus'))
        self.assertTrue(all('/releases/latest' in c.args[1] or '/compare/' in c.args[1] for c in request.call_args_list))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['#updateCheck']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
        self.capture('assist2-update-check')

    def test_assist2_answer_is_translated_on_this_pc_with_the_original_kept_and_passes_axe(self):
        """ASSIST2-017: an answer's Translate button uses the local model only; the original answer stays above it."""
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-translate-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(model='synthetic-model')
        local.reason.side_effect = ['Synthetic: the museum opens at 9 in the morning.', 'Synthétique : le musée ouvre à 9 heures.']
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus')
                        and self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceForm button[type=submit]').is_enabled())
        field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear()
        field.send_keys('When does my saved museum open?')
        self.memory_click('#intelligenceForm button[type="submit"]')
        self.wait.until(lambda _: 'opens at 9' in self.text('intelligenceAnswers'))
        Select(self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers select[id^=alfredTranslate]')).select_by_value('French')
        self.memory_click('#intelligenceAnswers [id^=alfredTranslate] + button')
        self.wait.until(lambda _: 'le musée ouvre à 9 heures' in self.text('intelligenceAnswers'))
        self.assertIn('opens at 9', self.text('intelligenceAnswers'))  # the original stays
        self.assertIn('Translated on this PC', self.text('intelligenceAnswers'))
        self.assertTrue(local.reason.call_args.args[0]['query'].startswith('Translate into French.'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
            self.wait.until(lambda _: self.browser.execute_script(  # colours settle after the switch
                'return !document.getAnimations().some(a=>a instanceof CSSTransition&&a.playState==="running")'))
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run({include:[['#intelligenceAnswers']]},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
        self.capture('assist2-translate-answer')

    def test_assist2_document_excerpt_is_translated_locally_beside_its_original_text(self):
        """ASSIST2-017: a found document excerpt keeps its own text; its translation comes from the local model only."""
        from selenium.webdriver.support.ui import Select
        row, documents, service, local = self.financial_source_selection_fixture('investment')
        document = documents[0]; document.extracted_text = 'Synthetic exit load applies for 30 days.'; document.save()
        local.reason.return_value = 'सिंथेटिक निकास भार 30 दिनों तक लागू है।'
        self.login(); self.browser.get(self.live_server_url+'/documents/')
        self.wait.until(lambda _: 'Documents' in self.text('documentSourcesStatus'))
        Select(self.browser.find_element(self.By.ID, 'documentSourcesKind')).select_by_value('investment')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#documentSourcesItems button[data-document-id="{document.pk}"]'))
        self.memory_click(f'#documentSourcesItems button[data-document-id="{document.pk}"]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'documentKnowledgeQuery').is_displayed())
        self.browser.find_element(self.By.ID, 'documentKnowledgeQuery').send_keys('exit load')
        self.memory_click('#documentKnowledgeForm button[type="submit"]')
        self.wait.until(lambda _: document.extracted_text in self.text('documentKnowledgeResults'))
        local.reason.assert_not_called()  # searching sends nothing to a model
        self.memory_click('#documentKnowledgeResults [id^=alfredTranslate] + button')
        self.wait.until(lambda _: 'निकास भार 30 दिनों' in self.text('documentKnowledgeResults'))
        self.assertIn(document.extracted_text, self.text('documentKnowledgeResults'))  # the cited source text stays
        self.assertTrue(local.reason.call_args.args[0]['query'].endswith(document.extracted_text))
        self.capture('assist2-translate-document-excerpt')

    def test_assist2_hands_free_good_morning_reads_todays_briefing_without_asking_the_model(self):
        """ASSIST2-014: saying "Good morning" with hands-free on speaks Home's briefing, then listens again."""
        from unittest.mock import Mock
        from apps.ml_engine.services import speech
        from tests.test_persistent_memory import SyntheticEmbeddings
        from tests.test_speech import wav_bytes
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-morning-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = AssertionError('Good morning must not reach the model')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.enterContext(patch.object(speech, 'status', return_value={'listen': True, 'speak': True}))
        self.enterContext(patch.object(speech, 'transcribe', return_value='Good morning, Alfred.'))
        spoken = self.enterContext(patch.object(speech, 'speak', return_value=wav_bytes(0.2)))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'intelligenceMic').is_displayed())
        self.browser.execute_script("""
            window.__played = 0; window.__calls = 0; const start = AudioBufferSourceNode.prototype.start;
            AudioBufferSourceNode.prototype.start = function (...args) { window.__played += 1; return start.apply(this, args); };
            navigator.mediaDevices.getUserMedia = async () => {
                window.__calls += 1;
                const context = new AudioContext(), tone = context.createOscillator(), out = context.createMediaStreamDestination();
                tone.connect(out); tone.start(); if (window.__calls === 1) tone.stop(context.currentTime + 0.6);
                return out.stream;
            };""")
        self.memory_click('#intelligenceHandsFree')
        self.memory_click('#intelligenceMic')
        self.wait.until(lambda _: self.browser.execute_script('return window.__played') == 1)
        said = spoken.call_args.args[0]
        self.assertTrue(said.startswith('Good '), said)  # the same words Home's "Read my briefing" speaks
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceFeedback').get_attribute('data-briefing'), said)
        self.assertEqual(self.browser.find_element(self.By.ID, 'intelligenceQuery').get_attribute('value'), '')
        mic = lambda: self.browser.find_element(self.By.ID, 'intelligenceMic')
        self.wait.until(lambda _: self.browser.execute_script('return window.__calls') == 2 and mic().get_attribute('aria-pressed') == 'true')
        self.memory_click('#intelligenceHandsFree')
        self.memory_click('#intelligenceMic')
        local.reason.assert_not_called()
        self.assertEqual(self.text('intelligenceAnswers'), '')
        self.capture('assist2-good-morning-briefing')

    def test_assist2_chat_reminder_is_saved_on_confirm_listed_and_removed(self):
        """ASSIST2-010: a reminder asked for in chat is a reviewed card; Confirm saves it and the list removes it."""
        from unittest.mock import Mock
        from tests.test_persistent_memory import SyntheticEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-ui-reminder-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'), ALFRED_MEMORY_MOCK_REASONING=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings', return_value=SyntheticEmbeddings()))
        local = Mock(); local.reason.side_effect = AssertionError('A reminder request must not reach the model')
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.enterContext(patch('apps.ml_engine.api.views.OllamaReasoner', return_value=local))
        self.login(); self.browser.get(self.live_server_url+'/ai/insights/')
        self.wait.until(lambda _: 'Ollama available' in self.text('intelligenceLocalStatus')
                        and self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceForm button[type=submit]').is_enabled())
        field = self.browser.find_element(self.By.ID, 'intelligenceQuery'); field.clear()
        field.send_keys('remind me to pay Synthetic rent every month on the 5th')
        self.memory_click('#intelligenceForm button[type="submit"]')
        card = '#intelligenceAnswers [data-action-proposal]:last-child'
        self.wait.until(lambda _: 'every month on day 5' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.memory_click(card+' .btn-primary')
        self.wait.until(lambda _: 'See your reminders' in self.browser.find_element(self.By.CSS_SELECTOR, card).text)
        self.memory_click(card+' a[href$="#chatReminders"]')  # same page: only the hash changes
        self.wait.until(lambda _: 'pay Synthetic rent' in self.text('chatRemindersList'))
        self.assertIn('Every month on day 5', self.text('chatRemindersList'))
        self.browser.refresh()
        self.wait.until(lambda _: 'pay Synthetic rent' in self.text('chatRemindersList'))
        self.capture('assist2-chat-reminders')
        self.memory_click('#chatRemindersList button')
        self.wait.until(lambda _: 'None yet.' in self.text('chatRemindersStatus'))
        local.reason.assert_not_called()

    def test_assist2_research_across_records_reads_step_by_step_page_only_and_cites(self):
        """ASSIST2-005: the research choice reads the owner's own records one step at a time, keeps the answer
        page-only and shows the sources it read."""
        from unittest.mock import Mock
        from selenium.webdriver.support.ui import Select
        from apps.mobility.models import TravelPlan
        TravelPlan.objects.create(user=self.scenario['user'], title='Synthetic research trip', destination='Goa')
        local = Mock(model='synthetic-model')
        local.reason.side_effect = ['travel.preferences', 'done', 'Your Goa trip is saved [travel-trips].']
        self.enterContext(patch('apps.ml_engine.services.hybrid_intelligence.OllamaReasoner', return_value=local))
        self.login(); self.browser.get(self.live_server_url + '/ai/insights/')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'intelligenceQuery').is_displayed())
        self.open_answer_options()
        Select(self.browser.find_element(self.By.ID, 'intelligenceScope')).select_by_value('research')
        self.assertIn('step by step', self.text('intelligenceToolPolicy'))
        self.assertIn('page-only', self.text('conversationHistoryCurrent'))
        self.ask_history_question('What trips have I saved?')
        self.wait.until(lambda _: 'travel-trips' in self.text('intelligenceAnswers'))
        self.assertIn('Goa', self.text('intelligenceAnswers'))
        self.assertEqual(local.reason.call_count, 3)
        self.capture('assist2-research-across-records')

    def test_app2_instant_answer_and_how_i_got_this_at_390_px_in_both_themes(self):
        """APP2-001/004 in Chrome at 390 px: "What's my bank balance?" is answered from ALFRED's own records with no model,
        and the answer's "How I got this" panel names who answered, the steps and the sources; axe and contrast pass."""
        from apps.expenses.models import BankAccount
        BankAccount.objects.create(user=self.scenario['user'], account_number='SYN-APP2', currency='INR', current_balance='12345.00')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', dict(width=390, height=844, deviceScaleFactor=1, mobile=True))
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.setEmulatedMedia', {'features': []})
        history, model = self.private_history_fixture(authorized=False)  # synthetic vault; history switched off
        model.reason.side_effect = AssertionError('no model')
        self.ask_history_question("What's my bank balance?")
        self.wait.until(lambda _: '[canonical-finance]' in self.text('intelligenceAnswers'))
        self.assertIn('You hold ₹', self.text('intelligenceAnswers'))
        self.assertIn('no model used', self.text('intelligenceAnswers'))
        def opened(_):
            panel = self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers .answer-how')
            if not panel.get_property('open'):
                self.memory_click('#intelligenceAnswers .answer-how summary')
            return panel.get_property('open')
        self.wait.until(opened)
        self.wait.until(lambda _: 'your records' in self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers .answer-how').text)
        panel = self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers .answer-how').text
        self.assertIn("How I got this · ALFRED's own records, no AI model", panel)
        self.assertIn('Copied the figures from your canonical records', panel)
        self.assertIn('canonical-finance (your records)', panel)
        # APP2-015: correct the answer, see it under "Learned from your corrections", then undo it
        self.memory_click('#intelligenceAnswers .answer-feedback button:nth-of-type(2)')
        fix = self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers .answer-feedback input')
        self.wait.until(lambda _: fix.is_displayed())
        fix.send_keys('Synthetic: include my savings account too')
        self.memory_click('#intelligenceAnswers .answer-feedback button[type=submit]')
        self.wait.until(lambda _: 'use this from now on' in self.browser.find_element(self.By.CSS_SELECTOR, '#intelligenceAnswers .answer-feedback').text)
        self.memory_click('#correctionsPanel > summary')
        self.wait.until(lambda _: 'include my savings account too' in self.text('correctionsList'))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for theme in ('light', 'dark'):
            self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia', {'features': [{'name': 'prefers-color-scheme', 'value': theme}]})
            axe = self.browser.execute_async_script(
                "const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));")
            self.assertEqual(axe, [], theme)
            self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, ['intelligenceAnswers', 'correctionsPanel'])['failures'], [], theme)
            self.capture(f'app2-how-i-got-this-{theme}')
        self.memory_click('#correctionsList button')
        self.wait.until(lambda _: 'Nothing yet.' in self.text('correctionsList'))
        self.assertIn('no longer uses it', self.text('correctionsFeedback'))
        # APP2-006: the PC's pause-learning switch, the same setting as the phone's
        self.memory_click('#pauseLearning')
        self.wait.until(lambda _: 'Learning is paused' in self.text('correctionsFeedback'))
        self.assertTrue(history.policy(self.scenario['user'])['learning_paused'])

    def test_assist2_model_picker_and_data_boundary_card_work_and_pass_axe_in_both_themes(self):
        """ASSIST2-006/007: Settings lists only installed local chat models and saves a choice that applies at once;
        Diagnostics lists each outside service, whether it is on and what it may receive."""
        import os
        from unittest.mock import patch
        from django.conf import settings
        from django.test import override_settings
        from apps.ml_engine.services.local_embeddings import OllamaEmbeddings
        root = Path(self.enterContext(TemporaryDirectory(prefix='alfred-browser-models-')))
        self.enterContext(patch.dict(os.environ, {'ALFRED_DATA_DIR': str(root)}))
        self.enterContext(override_settings(ALFRED_MEMORY_OLLAMA_MODEL='qwen3.5:4b', ALFRED_QUICK_OLLAMA_MODEL='qwen3.5:9b'))
        tags = {'models': [{'name': 'qwen3.5:4b'}, {'name': 'qwen3.5:9b'}, {'name': 'llama3.2:3b'}, {'name': OllamaEmbeddings.model}, {'name': 'big:1b-cloud'}]}
        self.enterContext(patch.object(OllamaEmbeddings, '_request', return_value=tags))
        self.login(); self.browser.get(self.live_server_url + '/settings/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'model-ALFRED_QUICK_OLLAMA_MODEL'))
        options = self.browser.execute_script("return [...document.querySelectorAll('#model-ALFRED_QUICK_OLLAMA_MODEL option')].map(o=>o.value)")
        self.assertEqual(options, ['llama3.2:3b', 'qwen3.5:4b', 'qwen3.5:9b'])
        self.browser.execute_script("const s=document.getElementById('model-ALFRED_QUICK_OLLAMA_MODEL');s.value='llama3.2:3b'")
        self.memory_click('#localModelsSave')
        self.wait.until(lambda _: 'Saved' in self.text('localModelsFeedback'))
        self.assertEqual(settings.ALFRED_QUICK_OLLAMA_MODEL, 'llama3.2:3b')
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        for page, section in (('/settings/', 'settingsLocalModels'), ('/settings/diagnostics/', 'dataBoundary')):
            if page != '/settings/':
                self.browser.get(self.live_server_url + page)
                self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#dataBoundary tbody tr'))
                self.assertIn('Never your records', self.text('dataBoundary'))
                self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                axe = self.browser.execute_async_script(
                    "const [ids,done]=arguments;axe.run({include:ids.map(id=>['#'+id])},{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done(r.violations));", [section])
                self.assertEqual(axe, [], (section, theme))
                self.assertEqual(self.browser.execute_script(CONTRAST_AUDIT, [section])['failures'], [], (section, theme))
                self.capture(f'assist2-{section}-{theme}')

    def test_ui2_navigation_works_from_the_keyboard_on_desktop_and_phone(self):
        """UI2-002: Tab reaches every sidebar entry in order, Enter opens the folded group and follows a link, and on a
        phone-width window the Menu button opens the sidebar from the keyboard."""
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver import ActionChains
        self.login()
        links = self.browser.execute_script("return [...document.querySelectorAll('#sidebarMenu a.nav-link')].filter(a=>a.checkVisibility()).map(a=>a.getAttribute('href'))")
        self.assertIn('/loans/', links)
        self.browser.execute_script("document.activeElement.blur(); document.body.focus()")
        visited = []
        for _ in range(60):
            ActionChains(self.browser).send_keys(Keys.TAB).perform()
            here = self.browser.execute_script("const e=document.activeElement; return e.closest('#sidebarMenu') ? (e.getAttribute('href')||e.tagName) : null")
            if here:
                visited.append(here)
            elif visited:
                break
        self.assertEqual([v for v in visited if v != 'SUMMARY'], links)
        self.assertEqual(visited[-1], 'SUMMARY')  # the folded group comes last for a normal account
        ActionChains(self.browser).key_down(Keys.SHIFT).send_keys(Keys.TAB).key_up(Keys.SHIFT).perform()  # the loop stepped one past it
        self.assertEqual(self.browser.execute_script("return document.activeElement.tagName"), 'SUMMARY')
        ActionChains(self.browser).send_keys(Keys.ENTER).perform()
        self.wait.until(lambda _: self.browser.execute_script("return document.querySelector('#sidebarMenu details').open"))
        ActionChains(self.browser).send_keys(Keys.TAB).perform()
        self.assertEqual(self.browser.execute_script("return document.activeElement.getAttribute('href')"), '/tax-optimizer/')
        loans = self.browser.find_element(self.By.CSS_SELECTOR, '#sidebarMenu a[href="/loans/"]')
        loans.send_keys(Keys.ENTER)
        self.wait.until(lambda _: self.browser.current_url.endswith('/loans/'))
        self.assertIn('active', self.browser.find_element(self.By.CSS_SELECTOR, '#sidebarMenu a[href="/loans/"]').get_attribute('class'))
        self.browser.set_window_size(390, 900)
        menu = self.browser.find_element(self.By.CSS_SELECTOR, '[aria-controls="sidebarMenu"]')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR, '#sidebarMenu a[href="/"]').is_displayed())
        menu.send_keys(Keys.ENTER)
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR, '#sidebarMenu a[href="/"]').is_displayed())
        self.assertEqual(menu.get_attribute('aria-expanded'), 'true')

    def test_travel_d2_keyboard_focus_consent_and_error_states(self):
        from datetime import timedelta
        from django.utils import timezone
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.common.action_chains import ActionChains
        session=self.packing_fixture()
        source=dict(id='d'*32,kind='upload',document_name='Synthetic D2 reference.txt',
            source_fingerprint='2'*64,expires_at=(timezone.now()+timedelta(days=1)).isoformat())
        self.enterContext(patch('apps.mobility.services.travel.documents.MemoryStore'))
        self.enterContext(patch('apps.mobility.services.travel.documents.DocumentCorpus.list',return_value={'documents':[source]}))
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-consent]') and self.active_requests==0)
        def keyboard_to(selector):
            target=self.browser.find_element(self.By.CSS_SELECTOR,selector)
            steps=self.browser.execute_script('''const target=arguments[0], active=document.activeElement;
                const order=[...document.querySelectorAll('a[href],button,input,select,textarea,summary,[tabindex]')]
                    .filter(e=>e.tabIndex>=0&&!e.disabled&&e.getClientRects().length&&getComputedStyle(e).visibility==='visible');
                const destination=order.indexOf(target);if(destination<0)throw Error('Target is not keyboard reachable');
                return (destination-order.indexOf(active)+order.length)%order.length;''',target)
            if steps:ActionChains(self.browser).send_keys(*([Keys.TAB]*steps)).perform()
            for _ in range(400):
                if self.browser.switch_to.active_element==target:break
                ActionChains(self.browser).send_keys(Keys.TAB).perform()  # page-level Tab: element send_keys on a file input means a file path
            self.assertEqual(self.browser.switch_to.active_element,target,selector)
            return target
        focus_checks=[]
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                consent=keyboard_to('[data-reminder-consent]');enabled=consent.is_selected()
                consent.send_keys(Keys.SPACE)
                self.wait.until(lambda _:self.active_requests==0 and self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').is_selected()!=enabled)
                self.wait.until(lambda _:self.browser.switch_to.active_element.get_attribute('data-reminder-consent') is not None)
                focus=self.browser.execute_script('const s=getComputedStyle(document.activeElement);return {outline:s.outlineStyle,outline_width:s.outlineWidth,color:s.outlineColor}')
                focus_checks.append(dict(width=width,theme=theme,**focus))
                (self.artifacts/'travel-d2-keyboard.json').write_text(json.dumps(focus_checks,indent=2),encoding='utf-8')
                self.assertNotEqual(focus['outline'],'none');self.assertGreater(float(focus['outline_width'].replace('px','')),0)
                self.wait.until(lambda _:'Local reminders' in self.text('plannerAlert'))  # set just after the save request returns
                self.capture(f'travel-d2-consent-focus-{width}-{theme}')
        # Add through actual Tab/Enter; the form is retained and focus returns after save.
        item=keyboard_to('[data-packing-add] input')
        focused=self.browser.execute_script('const s=getComputedStyle(document.activeElement);return {outline:s.outlineStyle,width:s.outlineWidth}')
        (self.artifacts/'travel-d2-input-focus.json').write_text(json.dumps(focused),encoding='utf-8')
        self.assertNotEqual(focused['outline'],'none',focused)
        item.send_keys('Synthetic D2 keyboard item',Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic D2 keyboard item' in self.text('plannerPacking') and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element==self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input'))
        self.assertIn('Packing checklist saved',self.text('plannerAlert'))
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerAlert').get_attribute('role'),'alert')
        keyboard_to('[data-packing-item]:last-child summary').send_keys(Keys.ENTER)
        item=keyboard_to('[data-packing-item]:last-child [data-packing-edit] input')
        item.send_keys(Keys.CONTROL,'a');item.send_keys('Synthetic D2 edited item',Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic D2 edited item' in self.text('plannerPacking') and self.active_requests==0)
        keyboard_to('[data-packing-item]:last-child [data-packing-remove]').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic D2 edited item' not in self.text('plannerPacking') and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element.get_attribute('data-packing-reload') is not None)
        keyboard_to('[data-day="1"] details:has([data-editor-add]) > summary').send_keys(Keys.ENTER)
        keyboard_to('[data-day="1"] [data-editor-add] input').send_keys('Synthetic D2 activity',Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic D2 activity' in self.text('plannerItinerary') and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element==self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"] [data-editor-add] input'))
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"] details:has([data-editor-add])').get_attribute('open'))
        keyboard_to('[data-editor-undo]').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic D2 activity' not in self.text('plannerItinerary') and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element.get_attribute('data-editor-reload') is not None)
        keyboard_to('[data-trip-document-list]').send_keys(Keys.ENTER)
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-trip-document-link]') and self.active_requests==0)
        keyboard_to('[data-trip-document-link]').send_keys(Keys.ENTER)
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-trip-document-unlink]') and self.active_requests==0)
        keyboard_to('[data-trip-document-unlink]').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'No private documents linked' in self.text('plannerDocuments') and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element.get_attribute('data-trip-document-list') is not None)
        keyboard_to('[data-reminder-consent]').send_keys(Keys.SPACE)
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]') and self.active_requests==0)
        self.reminder_fields('[data-reminder-form="create"]','Synthetic invalid zone','Invalid/Zone','2035-01-01T12:00')
        keyboard_to('[data-reminder-form="create"] button').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'timezone' in self.text('plannerAlert').lower() and self.active_requests==0)
        self.wait.until(lambda _:self.browser.switch_to.active_element==self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] button'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] [name="label"]').get_attribute('value'),'Synthetic invalid zone')
        self.browser.execute_script('''const original=Alfred.fetchJSON;window.d2Release=null;
            Alfred.fetchJSON=async function(url,options){
                if(options?.body&&JSON.parse(options.body).action==='trip_documents'){
                    Alfred.fetchJSON=original;await new Promise(resolve=>window.d2Release=resolve);}
                return original(url,options);};''')
        keyboard_to('[data-trip-document-list]').send_keys(Keys.ENTER)
        self.wait.until(lambda _:self.browser.execute_script('return window.d2Release!==null'))
        keyboard_to('.travel-sidebar details:has(a[href="/settings/#travelPreferences"]) > summary').send_keys(Keys.ENTER)
        elsewhere=keyboard_to('a[href="/settings/#travelPreferences"]')
        self.browser.execute_script('window.d2Release()')
        self.wait.until(lambda _: 'Private document choices updated' in self.text('plannerAlert') and self.active_requests==0)
        self.assertEqual(self.browser.switch_to.active_element,elsewhere)
        self.browser.execute_cdp_cmd('Emulation.setEmulatedMedia',{'features':[{'name':'prefers-reduced-motion','value':'reduce'}]})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.setEmulatedMedia',{'features':[]})
        motion=self.browser.execute_script("const s=getComputedStyle(document.querySelector('#plannerPrepareICS'));return {reduce:matchMedia('(prefers-reduced-motion:reduce)').matches,transition:s.transitionDuration,scroll:getComputedStyle(document.documentElement).scrollBehavior}")
        self.assertTrue(motion['reduce']);self.assertEqual(motion['scroll'],'auto')
        self.assertTrue(all(float(v.strip().removesuffix('s'))<=.00001 for v in motion['transition'].split(',')),motion)
        (self.artifacts/'travel-d2-keyboard-complete.json').write_text(json.dumps(dict(status='PASS',focus=focus_checks,
            keyboard=['reminder consent','packing add/edit/remove','itinerary add/undo','document list/link/unlink','invalid timezone feedback','no focus theft during delayed document request'],motion=motion),indent=2),encoding='utf-8')

    def test_travel_savings_calendar_scenarios_keyboard_and_light_dark_accessibility(self):
        from selenium.webdriver.common.keys import Keys
        self.affordability_fixture();self.savings_fields()
        before=(list(type(self.account).objects.values()),list(Expense.objects.values()),list(type(self.loan).objects.values()))
        self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').send_keys(Keys.ENTER)
        self.wait.until(lambda _: 'Future savings · projected estimates only' in self.text('plannerAffordabilityResult'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerAffordabilityResult table')),3)
        self.assertIn('Available today after one month',self.text('plannerAffordabilityResult'))
        self.assertIn('not guaranteed',self.text('plannerAffordabilityResult'))
        self.assertEqual(before,(list(type(self.account).objects.values()),list(Expense.objects.values()),list(type(self.loan).objects.values())))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        findings=[];self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_cdp_cmd('Input.dispatchMouseEvent',dict(type='mouseMoved',x=2,y=2))
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                audit=self.browser.execute_async_script("const done=arguments[arguments.length-1];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(done)")
                findings.append(dict(width=width,theme=theme,violations=audit['violations'],incomplete=audit['incomplete']))
                (self.artifacts/'travel-savings-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(audit['violations'],[])
                self.browser.execute_script("document.querySelector('#affordFuture').scrollIntoView({block:'start',behavior:'instant'})")
                self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
                self.capture(f'travel-savings-{width}-{theme}')
        region=self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityResult [role="region"]')
        self.browser.execute_script("arguments[0].scrollIntoView({block:'start',behavior:'instant'})",region)
        region.send_keys(Keys.ARROW_RIGHT)
        self.wait.until(lambda _: self.browser.execute_script('return arguments[0].scrollLeft>0',region))
        self.browser.execute_async_script('requestAnimationFrame(()=>requestAnimationFrame(arguments[0]))')
        self.capture('travel-savings-projection-keyboard-scroll')
        field=self.browser.find_element(self.By.ID,'future_monthly_contribution');field.clear();field.send_keys('200')
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'[name="future_confirmed"]').is_selected())

    def test_travel_savings_stale_income_retains_draft_and_auth_loss_clears_private_data(self):
        from django.contrib.sessions.models import Session
        self.affordability_fixture();self.savings_fields()
        type(self.user).objects.filter(pk=self.user.pk).update(monthly_income='3000')
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Evidence loaded or changed' in self.text('plannerAffordabilityStatus'))
        self.assertEqual(self.browser.find_element(self.By.ID,'future_monthly_contribution').get_attribute('value'),'300')
        self.assertEqual(self.browser.find_element(self.By.ID,'future_monthly_income').get_attribute('value'),'3000.00')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'[name="future_confirmed"]').is_selected())
        self.browser.execute_async_script("Promise.all(performance.getEntriesByType('resource').map(()=>Promise.resolve())).then(arguments[0])")
        Session.objects.all().delete();self.browser.delete_cookie(settings.SESSION_COOKIE_NAME)
        self.memory_click('#plannerAffordabilityReload')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerAffordability').get_attribute('hidden') is not None)
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerAffordabilityBody').get_attribute('textContent'),'')

    def test_travel_savings_refresh_keeps_newest_inflight_draft(self):
        self.affordability_fixture();self.savings_fields()
        self.browser.execute_script("""
            const original=window.fetch;window.heldSavings=false;
            window.fetch=async(url,options)=>{
                const response=await original(url,options);
                if(String(url).endsWith('/savings/')&&(!options?.method||options.method==='GET')){
                    window.heldSavings=true;await new Promise(resolve=>window.releaseSavings=resolve);
                }
                return response;
            };
        """)
        self.memory_click('#plannerAffordabilityReload');self.wait.until(lambda _:self.browser.execute_script('return window.heldSavings'))
        field=self.browser.find_element(self.By.ID,'future_monthly_contribution');field.clear();field.send_keys('900')
        self.browser.execute_script('window.releaseSavings()')
        self.wait.until(lambda _: 'Evidence loaded or changed' in self.text('plannerAffordabilityStatus'))
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'future_monthly_contribution')!=field)
        self.assertEqual(self.browser.find_element(self.By.ID,'future_monthly_contribution').get_attribute('value'),'900')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'[name="future_confirmed"]').is_selected())

    def test_travel_financial_source_revocation_reopen_and_projection_reconciliation(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.utils import timezone
        from apps.expenses.models import StatementUpload,StatementTransactionEvidence
        from apps.expenses.services.statement_evidence import evidence,review
        from apps.expenses.services.statement_lifecycle import _import_statement_transactions
        from apps.loans.models import Loan,LoanPaymentHistory
        from tests.test_expense_money_identity import parsed_fixture
        session=self.affordability_fixture();today=timezone.localdate()
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-travel-c4-browser-synthetic-')))
        self.enterContext(override_settings(MEDIA_ROOT=root/'media'))
        upload=StatementUpload.objects.create(user=self.user,bank_account=self.account,account_number=self.account.account_number,
            parser_status='parsed',file_name='synthetic.pdf',statement_start=today,statement_end=today,
            original_file=SimpleUploadedFile('synthetic.pdf',b'%PDF synthetic financial review'))
        parsed=parsed_fixture(amount=Decimal('25'),closing=Decimal('1000'),category='loan',account=self.account.account_number)
        parsed.transactions[0].transaction_date=today;parsed.transactions[0].classification='loan'
        with patch('apps.expenses.services.transaction_intelligence.alfred_engine.predict_emotional_spend',return_value={'confidence':.1,'is_emotional':False}):
            _import_statement_transactions(user=self.user,upload=upload,bank_account=self.account,parsed=parsed)
        row=Expense.objects.get(statement_upload=upload)
        review(self.user,row.pk,revision=evidence(self.user,row.pk)['revision'],confirm=True)
        old_form=self.browser.find_element(self.By.ID,'plannerAffordabilityForm')
        self.memory_click('#plannerAffordabilityReload')
        self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerAffordabilityForm')!=old_form)
        self.wait.until(lambda _: 'Evidence loaded or changed' in self.text('plannerAffordabilityStatus'))
        self.affordability_fields();self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Affordable · scenario only' in self.text('plannerAffordabilityResult'))
        self.assertIn('525.00 USD',self.text('plannerAffordabilityResult'))
        review(self.user,row.pk,revision=evidence(self.user,row.pk)['revision'],confirm=True,revoke=True)
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'UNVERIFIED STATEMENT SOURCE' in self.text('plannerAffordabilityBody'))
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        self.affordability_fields();self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Insufficient Data' in self.text('plannerAffordabilityResult'))
        review(self.user,row.pk,revision=evidence(self.user,row.pk)['revision'],confirm=True)
        self.browser.refresh()
        self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerAffordabilityDetails').is_displayed())
        self.memory_click('#plannerAffordabilityDetails summary')
        self.wait.until(lambda _:self.browser.find_elements(self.By.ID,'plannerAffordabilityForm'))
        self.assertEqual(self.browser.find_element(self.By.ID,'affordCurrency').get_attribute('value'),'')
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        self.savings_fields()
        before=(list(type(self.user).objects.values()),list(Expense.objects.values()),list(Loan.objects.values()),
                list(LoanPaymentHistory.objects.values()),list(StatementTransactionEvidence.objects.values()))
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Future savings · projected estimates only' in self.text('plannerAffordabilityResult'))
        self.assertIn('Available today after one month of protected obligations: 525.00 USD',self.text('plannerAffordabilityResult'))
        self.assertEqual(before,(list(type(self.user).objects.values()),list(Expense.objects.values()),list(Loan.objects.values()),
                list(LoanPaymentHistory.objects.values()),list(StatementTransactionEvidence.objects.values())))
        self.capture('travel-financial-reconciliation-reopened-projection')

    def test_travel_d1_same_trip_complete_browser_journey(self):
        import time
        from datetime import datetime,timedelta
        from io import BytesIO
        from selenium.webdriver.common.keys import Keys
        from django.contrib.sessions.models import Session
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.utils import timezone
        from lxml import etree
        from pypdf import PdfReader
        from apps.mobility.models import TravelPlanningSession
        from apps.mobility.services.travel import reminders
        from apps.mobility.services.travel_research import run_research
        from tests import test_travel_affordability as finance
        from tests import test_travel_financial_reconciliation as reconciliation
        from tests.test_travel_planner import weather_fixture
        from tests.test_persistent_memory import SyntheticEmbeddings
        from tests.test_travel_ics_export import parse_calendar
        finance.TravelAffordabilityTests.setUp(self)
        self.user.city='Bengaluru';self.user.monthly_income='3100';self.user.set_password(PASSWORD);self.user.save()
        root=Path(self.enterContext(TemporaryDirectory(prefix='alfred-d1-browser-synthetic-')))
        self.enterContext(override_settings(ALFRED_MEMORY_DIR=str(root/'vault'),ALFRED_CONVERSATION_HISTORY_AUTHORIZED=False,ALFRED_MEMORY_CLOUD_AUTHORIZED=False))
        self.enterContext(patch('apps.ml_engine.services.persistent_memory.OllamaEmbeddings',return_value=SyntheticEmbeddings()))
        self.enterContext(patch('apps.mobility.services.travel_research.dispatch'))
        self.enterContext(patch('apps.mobility.services.travel.research.weather_result',side_effect=weather_fixture))
        self.enterContext(patch('apps.mobility.services.travel.providers.base.request',side_effect=AssertionError('No live provider')))
        clock=self.enterContext(patch.object(reminders,'current_time',return_value=timezone.now()))
        rate_clock=[time.time()]
        self.enterContext(patch('rest_framework.throttling.SimpleRateThrottle.timer',new=staticmethod(lambda:rate_clock[0])))
        passed=[]
        def mark(label):
            passed.append(label)
            # Model user reading time between journeys; keep the production quota unchanged.
            rate_clock[0]+=90
            (self.artifacts/'d1-journeys.json').write_text(json.dumps(dict(passed=passed,total=7)),encoding='utf-8')
        self.login(self.user.username);self.browser.get(self.live_server_url+'/mobility/')
        self.wait.until(lambda _:bool(self.text('plannerMessages')))
        self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerSend').is_enabled() and self.active_requests==0)
        def say(text):
            self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
            field=self.browser.find_element(self.By.ID,'plannerInput');field.send_keys(text,Keys.ENTER)
            self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerInput').get_attribute('value')=='')
            self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
        today=timezone.localdate()
        say(f'{today+timedelta(days=2)} to {today+timedelta(days=5)}. Budget ₹15000. Bike trip, mountains and photography.')
        say('Yes use that')
        session=TravelPlanningSession.objects.filter(user=self.user).latest('id')
        self.wait.until(lambda _:session.research_runs.exists());run_research(session.research_runs.first().pk)
        self.wait.until(lambda _:len(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-add-stop]'))>=2)
        session.refresh_from_db();names=[c['name'] for c in session.candidates[:2]]
        for count,name in enumerate(names,1):
            self.memory_click('[data-add-stop='+json.dumps(name)+']')
            self.wait.until(lambda _:len(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerStops ol li'))==count)
        self.memory_click('#plannerSave');self.wait.until(lambda _:'Travel Plan saved' in self.text('plannerAlert'))
        session.refresh_from_db();self.assertIsNotNone(session.plan_id);mark('J1 creation/save')
        folder=self.pdf_download_folder()
        self.client.force_login(self.user)
        upload=self.client.post('/api/ai/document-corpus/upload/',dict(file=SimpleUploadedFile('D1 private.txt',b'Synthetic private reference, not a booking.'),consent='true',days='7'))
        self.assertEqual(upload.status_code,200,upload.content[:300])
        self.memory_click('[data-trip-document-list]');self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-trip-document-link]'))
        self.memory_click('[data-trip-document-link]');self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        self.memory_click('#plannerDocuments a[href*="/original/"]');self.wait.until(lambda _:(folder/'D1 private.txt').is_file())
        self.assertEqual((folder/'D1 private.txt').read_bytes(),b'Synthetic private reference, not a booking.')
        self.memory_click('[data-trip-document-unlink]');self.wait.until(lambda _:'No private documents linked' in self.text('plannerDocuments'))
        self.memory_click('[data-trip-document-list]');self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-trip-document-link]'))
        self.memory_click('[data-trip-document-link]');self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'));mark('J3 owner original/link/unlink')
        self.memory_click('[data-packing-add] input')
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').send_keys('D1 packed gloves',Keys.ENTER)
        self.wait.until(lambda _:'D1 packed gloves' in self.text('plannerPacking'))
        session.plan.refresh_from_db();packing=next(i for i in session.plan.planning_state['_packing_checklist']['items'] if i['label']=='D1 packed gloves')
        self.memory_click(f'[data-packing-toggle="{packing["id"]}"]')
        self.wait.until(lambda _:'1 of' in self.text('packingStatus'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').is_selected())
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').send_keys(Keys.SPACE)
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
        local=(today+timedelta(days=1)).isoformat()+'T10:00'
        self.reminder_fields('[data-reminder-form="create"]','D1 local pack','UTC',local);self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-id]'))
        identity=self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-id]').get_attribute('data-reminder-id');row=f'[data-reminder-id="{identity}"]'
        self.memory_click(row+' [data-reminder-cancel]');self.wait.until(lambda _:'cancelled' in self.browser.find_element(self.By.CSS_SELECTOR,row).text)
        self.memory_click(row+' summary');self.reminder_fields(row+' form','D1 rescheduled pack','UTC',local)
        self.memory_click(row+' form button');self.wait.until(lambda _:'D1 rescheduled pack' in self.text('plannerReminders'));mark('J4 packing/consent/cancel/reschedule')
        self.memory_click('[data-day="1"] details:has([data-editor-add]) > summary')
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"] [data-editor-add] input').send_keys('D1 browser activity',Keys.ENTER)
        self.wait.until(lambda _:'D1 browser activity' in self.text('plannerItinerary'))
        session.refresh_from_db();item=session.itinerary['days'][0]['items'][-1];selector=f'[data-editor-item="{item["id"]}"]'
        self.memory_click(selector+' details > summary')
        field=self.browser.find_element(self.By.CSS_SELECTOR,selector+' input[name="title"]');field.clear();field.send_keys('D1 corrected browser activity',Keys.ENTER)
        self.wait.until(lambda _:'D1 corrected browser activity' in self.text('plannerItinerary'))
        self.memory_click(selector+' [data-editor-move="-1"]')
        self.memory_click(selector+' [data-editor-remove]');self.wait.until(lambda _:not self.browser.find_elements(self.By.CSS_SELECTOR,selector))
        self.memory_click('[data-editor-undo]');self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,selector))
        self.memory_click('#plannerStops [data-stop-index="0"][data-stop-move="1"]')
        self.wait.until(lambda _:names[1] in self.browser.find_element(self.By.CSS_SELECTOR,'#plannerStops ol li:first-child').text)
        self.memory_click('#plannerSave');self.wait.until(lambda _:'Travel Plan saved' in self.text('plannerAlert'));mark('J2 edit/move/remove/undo/stop reorder')
        self.browser.refresh();self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,selector))
        self.assertIn('D1 packed gloves',self.text('plannerPacking'));self.assertIn('D1 rescheduled pack',self.text('plannerReminders'))
        self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        self.wait.until(lambda _:self.browser.find_element(self.By.ID,'plannerPrepareICS').is_displayed());self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _:self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]'))
        self.browser.execute_cdp_cmd('Network.enable',{});self.browser.execute_cdp_cmd('Network.setBlockedURLs',{'urls':['https://*']})
        self.addCleanup(self.browser.execute_cdp_cmd,'Network.setBlockedURLs',{'urls':[]})
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=True,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.memory_click('#plannerExportPDF');self.wait.until(lambda _:self.text('plannerAlert') and self.browser.find_element(self.By.ID,'plannerExportPDF').is_enabled())
        self.assertFalse((folder/'alfred-itinerary.pdf').exists())
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.addCleanup(self.browser.execute_cdp_cmd,'Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        for kind in ('PDF','GPX','ICS'):
            self.memory_click('#plannerExport'+kind);self.wait.until(lambda _:(folder/f'alfred-itinerary.{kind.lower()}').is_file() and not list(folder.glob('*.crdownload')))
        session.refresh_from_db();session.plan.refresh_from_db();expected=[s['name'] for s in session.plan.itinerary['stops']]
        pdf='\n'.join(p.extract_text() for p in PdfReader(BytesIO((folder/'alfred-itinerary.pdf').read_bytes()),strict=True).pages)
        xml=etree.parse(str(folder/'alfred-itinerary.gpx'),etree.XMLParser(resolve_entities=False,no_network=True))
        calendar=parse_calendar((folder/'alfred-itinerary.ics').read_bytes())
        self.assertIn(' → '.join(expected),pdf);self.assertEqual(xml.xpath('//*[local-name()="wpt"]/*[local-name()="name"]/text()'),expected)
        self.assertFalse(xml.xpath('//*[local-name()="rte" or local-name()="trk"]'));self.assertTrue(calendar['roundtrip'])
        self.assertEqual(calendar['events'][0]['location'],' → '.join(expected));mark('J5 all downloads/offline retry/independent parsers')
        # The dense fixture exhausted the real 120/min API budget; allow its rolling window, without disabling polling or protection.
        time.sleep(settings.ALFRED_API_ACCOUNT_WINDOW_SECONDS)
        self.memory_click('#plannerAffordabilityDetails summary');self.wait.until(lambda _:self.browser.find_elements(self.By.ID,'plannerAffordabilityForm'))
        def currency(future=False):
            field=self.browser.find_element(self.By.ID,'affordCurrency');field.clear();field.send_keys('INR')
            for name in (('verified','future_confirmed') if future else ('verified',)):
                checkbox=self.browser.find_element(self.By.CSS_SELECTOR,f'#plannerAffordabilityForm [name="{name}"]')
                if not checkbox.is_selected():self.memory_click(f'#plannerAffordabilityForm [name="{name}"]')
        before=reconciliation.TravelFinancialReconciliationTests.snapshot(self)
        self.affordability_fields();currency();self.memory_click('#plannerAffordabilityForm button');self.wait.until(lambda _:'Affordable · scenario only' in self.text('plannerAffordabilityResult'))
        self.savings_fields();currency(True);self.memory_click('#plannerAffordabilityForm button');self.wait.until(lambda _:'Future savings · projected estimates only' in self.text('plannerAffordabilityResult'))
        self.assertEqual(before,reconciliation.TravelFinancialReconciliationTests.snapshot(self))
        Expense.objects.filter(pk=self.expense.pk).update(amount='51')
        self.memory_click('#plannerAffordabilityForm button');self.wait.until(lambda _:self.browser.find_element(self.By.ID,'afford_essential_expenses').get_attribute('value')=='151.00')
        self.assertEqual(self.text('plannerAffordabilityResult'),'');mark('J6 current/future/source invalidation/no writes')
        session.plan.refresh_from_db();due=session.plan.planning_state[reminders.KEY]['reminders'][0]['due_at']
        clock.return_value=datetime.fromisoformat(due)+timedelta(minutes=10)
        self.assertEqual(reminders.deliver_due(session.plan_id),1);self.assertEqual(reminders.deliver_due(session.plan_id),0)
        self.browser.refresh();self.wait.until(lambda _:'Delivered late' in self.text('plannerReminders'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-delivery]')),1)
        self.assertIn('D1 packed gloves',self.text('plannerPacking'));self.assertTrue(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        self.wait.until(lambda _:self.active_requests==0)
        cookie=self.browser.get_cookie(settings.SESSION_COOKIE_NAME);Session.objects.filter(session_key=cookie['value']).delete()
        # A background request can see the lost session first and clear the panel, which removes this button.
        self.browser.delete_cookie(settings.SESSION_COOKIE_NAME);self.browser.execute_script("document.querySelector('[data-packing-reload]')?.click()")
        self.wait.until(lambda _:not self.browser.find_element(self.By.ID,'plannerPacking').is_displayed())
        self.assertEqual(self.text('plannerDocuments'),'');mark('J7 reopen/late dedupe/auth clearing')
        self.assertEqual(len(passed),7);self.capture('travel-d1-private-state-cleared')

    def test_travel_affordability_stale_evidence_drafts_and_auth_privacy(self):
        from apps.expenses.models import BankAccount
        from django.contrib.sessions.models import Session
        self.affordability_fixture();self.affordability_fields()
        BankAccount.objects.filter(pk=self.account.pk).update(current_balance='900.00')
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Observed cash cap: 900.00' in self.text('plannerAffordabilityBody'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm [name="trip_budget"]').get_attribute('value'),'400')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm [name="verified"]').is_selected())
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        self.wait.until(lambda _: self.active_requests==0)
        cookie=self.browser.get_cookie(settings.SESSION_COOKIE_NAME);self.assertIsNotNone(cookie)
        Session.objects.filter(session_key=cookie['value']).delete()
        self.browser.delete_cookie(settings.SESSION_COOKIE_NAME)
        self.memory_click('#plannerAffordabilityReload')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerAffordability').is_displayed())
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerAffordabilityBody').get_attribute('textContent'),'')

    def test_travel_affordability_offline_retry_and_pagehide_keep_no_private_result(self):
        self.affordability_fixture();self.affordability_fields()
        self.browser.execute_cdp_cmd('Network.enable',{})
        self.addCleanup(self.browser.execute_cdp_cmd,'Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=True,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').is_enabled())
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm [name="trip_budget"]').get_attribute('value'),'400')
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: 'Affordable · scenario only' in self.text('plannerAffordabilityResult'))
        self.browser.execute_script('window.dispatchEvent(new Event("pagehide"))')
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerAffordabilityBody').get_attribute('textContent'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerAffordabilityResult').get_attribute('textContent'),'')

    def test_travel_affordability_pending_revision_preserves_draft_and_trip_switch_clears_it(self):
        from copy import deepcopy
        from apps.mobility.models import TravelPlan,TravelPlanningSession
        session=self.affordability_fixture();self.affordability_fields()
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            const reply=original(url,options);
            return String(url).endsWith('/affordability/')&&options?.method==='POST'
                ?reply.then(response=>new Promise(resolve=>window.releaseAffordability=()=>resolve(response))):reply;
        };""")
        self.memory_click('#plannerAffordabilityForm button')
        self.wait.until(lambda _: self.browser.execute_script('return typeof window.releaseAffordability==="function"'))
        TravelPlanningSession.objects.filter(pk=session.pk).update(revision=session.revision+1)
        self.browser.execute_script('window.TravelPlanner.reload()')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm button').is_enabled())
        self.assertEqual(self.browser.find_element(self.By.ID,'afford_trip_budget').get_attribute('value'),'400')
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'#plannerAffordabilityForm [name="verified"]').is_selected())
        self.browser.execute_script('window.releaseAffordability()')
        self.assertEqual(self.text('plannerAffordabilityResult'),'')
        plan=TravelPlan.objects.create(user=self.user,title='Other owned trip',
            itinerary=deepcopy(session.plan.itinerary),planning_state=deepcopy(session.plan.planning_state))
        self.browser.execute_script('window.TravelPlanner.openPlan(arguments[0])',plan.pk)
        self.wait.until(lambda _: 'Other owned trip' in self.text('plannerAffordabilityBody'))
        self.assertEqual(self.browser.find_element(self.By.ID,'affordCurrency').get_attribute('value'),'')
        self.assertEqual(self.browser.find_element(self.By.ID,'afford_trip_budget').get_attribute('value'),'')
        self.assertEqual(self.text('plannerAffordabilityResult'),'')

    def pdf_download_folder(self):
        from alfred_private_storage import private_directory
        folder=private_directory(Path(self.enterContext(TemporaryDirectory()))/'downloads')
        self.browser.execute_cdp_cmd('Browser.setDownloadBehavior',dict(behavior='allow',downloadPath=str(folder)))
        self.addCleanup(self.browser.execute_cdp_cmd,'Browser.setDownloadBehavior',dict(behavior='default'))
        return folder

    def test_travel_all_exports_same_trip_offline_retry_parsers_and_accessibility(self):
        from copy import deepcopy
        from io import BytesIO
        from pypdf import PdfReader
        from lxml import etree
        from selenium.webdriver.support.ui import Select
        from apps.mobility.models import TravelPlan
        from tests.test_travel_ics_export import parse_calendar
        session=self.packing_fixture();plan=TravelPlan.objects.get(pk=session.plan_id)
        before=deepcopy((plan.planning_state,plan.itinerary));folder=self.pdf_download_folder()
        self.browser.execute_cdp_cmd('Network.enable',{})
        self.browser.execute_cdp_cmd('Network.setBlockedURLs',{'urls':['https://*']})
        # The browser is shared: the 390 px override below made the next test drag in a phone layout (CI shard 0).
        self.addCleanup(self.browser.execute_cdp_cmd,'Network.setBlockedURLs',{'urls':[]})
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.set_window_size(1440,1200);self.calendar_browser(session)
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=True,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        for kind in ('PDF','GPX','ICS'):
            self.memory_click('#plannerExport'+kind)
            self.wait.until(lambda _: self.text('plannerAlert') and self.browser.find_element(self.By.ID,'plannerExport'+kind).is_enabled())
            self.assertFalse(list(folder.glob('*.'+kind.lower())))
        self.browser.execute_cdp_cmd('Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        self.addCleanup(self.browser.execute_cdp_cmd,'Network.emulateNetworkConditions',dict(offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1))
        for kind in ('PDF','GPX','ICS'):
            self.memory_click('#plannerExport'+kind)
            output=folder/f'alfred-itinerary.{kind.lower()}'
            self.wait.until(lambda _: output.is_file() and output.stat().st_size>100 and not list(folder.glob('*.crdownload')))
            self.wait.until(lambda _: f'{kind} downloaded' in self.text('plannerAlert'))
        pdf='\n'.join(p.extract_text() for p in PdfReader(BytesIO((folder/'alfred-itinerary.pdf').read_bytes()),strict=True).pages)
        gpx=etree.parse(str(folder/'alfred-itinerary.gpx'),etree.XMLParser(resolve_entities=False,no_network=True))
        calendar=parse_calendar((folder/'alfred-itinerary.ics').read_bytes())
        names=[stop['name'] for stop in plan.itinerary['stops']]
        self.assertIn(' → '.join(names),pdf)
        self.assertEqual(gpx.xpath('//*[local-name()="wpt"]/*[local-name()="name"]/text()'),names)
        self.assertFalse(gpx.xpath('//*[local-name()="trk" or local-name()="rte" or local-name()="time"]'))
        self.assertEqual(calendar['events'][0]['location'],' → '.join(names))
        self.assertEqual(calendar['events'][0]['start'],plan.itinerary['days'][0]['date'])
        self.assertTrue(calendar['roundtrip'])
        self.assertEqual(len(list(folder.glob('alfred-itinerary.*'))),3)
        plan.refresh_from_db();self.assertEqual((plan.planning_state,plan.itinerary),before)
        root=Path(__file__).resolve().parents[1]
        self.browser.execute_script((root/'artifacts/tools/package/axe.min.js').read_text(encoding='utf-8'))
        self.memory_click('[data-calendar-event]:first-of-type summary')
        row=self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]')[0]
        Select(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="mode"]')).select_by_value('timed')
        findings=[]
        for width in (1440,390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=width,height=1100,deviceScaleFactor=1,mobile=False))
            for theme in ('light','dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]',theme)
                self.browser.execute_cdp_cmd('Input.dispatchMouseEvent',dict(type='mouseMoved',x=2,y=2))
                self.browser.execute_async_script('const done=arguments[0];requestAnimationFrame(()=>requestAnimationFrame(done));')
                self.wait.until(lambda _: self.browser.execute_script("return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                result=self.browser.execute_async_script("""const done=arguments[0];axe.run(document,{runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21aa']}}).then(r=>done({violations:r.violations.map(v=>({id:v.id,nodes:v.nodes.map(n=>({target:n.target,summary:n.failureSummary}))})),incomplete:r.incomplete.map(v=>v.id)})).catch(e=>done({error:String(e)}));""")
                findings.append(dict(width=width,theme=theme,**result))
                (self.artifacts/'travel-combined-exports-accessibility.json').write_text(json.dumps(findings,indent=2),encoding='utf-8')
                self.assertEqual(result.get('violations'),[],findings[-1])
                self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
                self.browser.execute_script("document.getElementById('plannerExport').scrollIntoView({block:'start',behavior:'instant'})")
                self.capture(f'travel-combined-exports-{width}-{theme}')

    def test_travel_all_exports_stale_revisions_and_auth_loss_never_download(self):
        from django.db.models import F
        from apps.mobility.models import TravelPlanningSession
        session=self.packing_fixture();folder=self.pdf_download_folder();self.calendar_browser(session)
        TravelPlanningSession.objects.filter(pk=session.pk).update(revision=F('revision')+1)
        for kind in ('PDF','GPX','ICS'):
            self.memory_click('#plannerExport'+kind)
            self.wait.until(lambda _: 'Reload before exporting' in self.text('plannerAlert'))
            self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExport'+kind).is_enabled())
            self.assertFalse(list(folder.glob('*.'+kind.lower())))
        for kind in ('PDF','GPX','ICS'):
            self.calendar_browser(session)
            # Revoke server-side too: an in-flight authenticated GET can renew a deleted cookie.
            from django.contrib.sessions.models import Session
            self.wait.until(lambda _: self.active_requests == 0)
            cookie=self.browser.get_cookie(settings.SESSION_COOKIE_NAME)
            self.assertIsNotNone(cookie)
            Session.objects.filter(session_key=cookie['value']).delete()
            self.browser.delete_cookie(settings.SESSION_COOKIE_NAME);self.memory_click('#plannerExport'+kind)
            self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerExport').is_displayed())
            self.assertEqual(self.text('plannerCalendar'),'')
            self.assertFalse(list(folder.glob('*.'+kind.lower())))

    def calendar_browser(self,session):
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerPrepareICS').is_displayed())
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]'))

    def test_travel_ics_date_only_keyboard_download_local_import_and_missing_dates(self):
        from tests.test_travel_ics_export import parse_calendar
        from selenium.webdriver.common.keys import Keys
        from apps.mobility.models import TravelPlan
        session=self.packing_fixture();folder=self.pdf_download_folder();self.calendar_browser(session)
        self.browser.find_element(self.By.ID,'plannerExportICS').send_keys(Keys.ENTER)
        output=folder/'alfred-itinerary.ics'
        self.wait.until(lambda _: output.is_file() and output.stat().st_size>100 and not list(folder.glob('*.crdownload')))
        parsed=parse_calendar(output.read_bytes())
        self.assertTrue(all(e['date'] for e in parsed['events']))
        self.browser.execute_script((Path(__file__).resolve().parents[1]/'artifacts/tools/ical/package/dist/ical.es5.cjs').read_text(encoding='utf-8'))
        self.browser.execute_script("""const input=document.createElement('input');input.type='file';input.id='test-reopen-ics';input.setAttribute('aria-label','Reopen test calendar');
            input.onchange=async()=>{const data=ICAL.parse(await input.files[0].text()),component=new ICAL.Component(data);
                window.reopenedICS={roundtrip:JSON.stringify(ICAL.parse(component.toString()))===JSON.stringify(data),
                    ids:component.getAllSubcomponents('vevent').map(e=>e.getFirstPropertyValue('uid'))};};document.body.append(input);""")
        self.browser.find_element(self.By.ID,'test-reopen-ics').send_keys(str(output))
        reopened=self.wait.until(lambda _: self.browser.execute_script('return window.reopenedICS'))
        self.assertTrue(reopened['roundtrip']);self.assertEqual(reopened['ids'],[e['uid'] for e in parsed['events']])
        self.browser.execute_script("document.getElementById('plannerCalendar').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture('travel-private-ics-download-import')
        plan=TravelPlan.objects.get(pk=session.plan_id)
        plan.planning_state['available_start_date']['confirmed_by_user']=False;plan.save(update_fields=['planning_state'])
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: 'No exportable activities' in self.text('plannerCalendar'))
        self.assertFalse(self.browser.find_element(self.By.ID,'plannerExportICS').is_enabled())
        self.assertEqual(len(list(folder.glob('*.ics'))),1)

    def test_travel_ics_fold_selection_saved_snapshot_conflict_and_draft_preservation(self):
        from datetime import date,timedelta
        from selenium.webdriver.support.ui import Select
        from apps.mobility.models import TravelPlan
        from apps.mobility.services.travel_discovery import fact
        from tests.test_travel_ics_export import parse_calendar
        session=self.packing_fixture();plan=TravelPlan.objects.get(pk=session.plan_id);start=date(2025,11,2)
        plan.start_date=start;plan.end_date=start+timedelta(days=3)
        plan.planning_state['available_start_date']=fact(start.isoformat());plan.planning_state['available_end_date']=fact(plan.end_date.isoformat())
        for i,day in enumerate(plan.itinerary['days']):day['date']=(start+timedelta(days=i)).isoformat()
        plan.save(update_fields=['start_date','end_date','planning_state','itinerary'])
        folder=self.pdf_download_folder();self.calendar_browser(session)
        self.browser.find_element(self.By.ID,'calendarZone').send_keys('America/New_York')
        self.memory_click('[data-calendar-event]:first-of-type summary')
        row=self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]')[0]
        Select(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="mode"]')).select_by_value('timed')
        for name,value in [('start','2025-11-02T01:15'),('end','2025-11-02T01:45')]:
            self.browser.execute_script("arguments[0].value=arguments[1];arguments[0].dispatchEvent(new Event('input',{bubbles:true}));",row.find_element(self.By.CSS_SELECTOR,f'[data-calendar-field="{name}"]'),value)
        self.memory_click('#plannerExportICS')
        self.wait.until(lambda _: 'occurs twice' in self.text('plannerAlert'))
        self.assertFalse(list(folder.glob('*.ics')))
        Select(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="start_fold"]')).select_by_value('0')
        Select(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="end_fold"]')).select_by_value('1')
        plan.title+=' updated';plan.save(update_fields=['title'])
        self.memory_click('#plannerExportICS')
        self.wait.until(lambda _: 'Review calendar dates again' in self.text('plannerAlert'))
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportICS').is_enabled())
        row=self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]')[0]
        self.assertEqual(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="start"]').get_attribute('value'),'2025-11-02T01:15')
        self.assertEqual(row.find_element(self.By.CSS_SELECTOR,'[data-calendar-field="end_fold"]').get_attribute('value'),'1')
        self.memory_click('#plannerExportICS');output=folder/'alfred-itinerary.ics'
        self.wait.until(lambda _: output.is_file() and output.stat().st_size>100 and not list(folder.glob('*.crdownload')))
        event=parse_calendar(output.read_bytes())['events'][0]
        self.assertEqual((event['start'],event['end']),('2025-11-02T05:15:00Z','2025-11-02T06:45:00Z'))
        self.capture('travel-private-ics-explicit-fold')

    def test_travel_ics_late_response_and_auth_loss_clear_export_dates_and_downloads(self):
        session=self.packing_fixture();folder=self.pdf_download_folder();self.calendar_browser(session)
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            if(options?.body && JSON.parse(options.body).action==='calendar_preview'){
                window.fetch=original;return original(url,options).then(response=>new Promise(resolve=>{window.releaseCalendarPreview=()=>resolve(response);}));
            }return original(url,options);};""")
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.execute_script('return typeof releaseCalendarPreview==="function"'))
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));releaseCalendarPreview();")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerPrepareICS').is_displayed() and self.browser.find_element(self.By.ID,'plannerPrepareICS').is_enabled())
        self.assertEqual(self.text('plannerCalendar'),'')
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]'))
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            if(options?.body && JSON.parse(options.body).action==='export_ics'){
                window.fetch=original;return original(url,{...options,signal:undefined}).then(response=>new Promise(resolve=>{window.releasePrivateICS=()=>resolve(response);}));
            }return original(url,options);};""")
        self.memory_click('#plannerExportICS')
        self.wait.until(lambda _: self.browser.execute_script('return typeof releasePrivateICS==="function"'))
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));releasePrivateICS();")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
        self.assertFalse(list(folder.glob('*.ics')))
        self.assertEqual(self.text('plannerCalendar'),'')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerPrepareICS').is_displayed())
        self.memory_click('#plannerPrepareICS')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-calendar-event]'))
        self.wait.until(lambda _: self.active_requests==0)
        self.lose_session();self.memory_click('#plannerExportICS')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerExport').is_displayed())
        self.assertEqual(self.text('plannerCalendar'),'');self.assertFalse(list(folder.glob('*.ics')))

    def test_travel_gpx_export_stale_keyboard_download_local_reopen_and_empty_feedback(self):
        from lxml import etree
        from django.db.models import F
        from selenium.webdriver.common.keys import Keys
        from apps.mobility.models import TravelPlanningSession, TravelPlan
        session=self.packing_fixture();folder=self.pdf_download_folder()
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportGPX').is_displayed())
        TravelPlanningSession.objects.filter(pk=session.pk).update(revision=F('revision')+1)
        self.memory_click('#plannerExportGPX')
        self.wait.until(lambda _: 'Reload before exporting' in self.text('plannerAlert'))
        self.assertFalse(list(folder.glob('*.gpx')))
        self.memory_click('[data-editor-reload]');session.refresh_from_db()
        self.wait.until(lambda _: f'Trip revision {session.revision}' in self.text('plannerItinerary'))
        self.browser.find_element(self.By.ID,'plannerExportGPX').send_keys(Keys.ENTER)
        output=folder/'alfred-itinerary.gpx'
        self.wait.until(lambda _: output.is_file() and output.stat().st_size>100 and not list(folder.glob('*.crdownload')))
        root=etree.parse(str(output),etree.XMLParser(resolve_entities=False,no_network=True)).getroot()
        self.assertEqual(root.tag,'{http://www.topografix.com/GPX/1/1}gpx')
        self.assertEqual(len(root.xpath('//*[local-name()="wpt"]')),2)
        self.assertFalse(root.xpath('//*[local-name()="trk" or local-name()="rte"]'))
        self.wait.until(lambda _: 'GPX downloaded' in self.text('plannerAlert'))
        self.browser.execute_script("document.getElementById('plannerExport').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-private-gpx-download')
        self.browser.execute_script("""const input=document.createElement('input');input.type='file';input.id='test-reopen-gpx';
            input.onchange=async()=>{const xml=new DOMParser().parseFromString(await input.files[0].text(),'application/xml');
                window.reopenedGPX={root:xml.documentElement.localName,namespace:xml.documentElement.namespaceURI,
                    names:Array.from(xml.getElementsByTagNameNS('*','wpt')).map(n=>n.getElementsByTagNameNS('*','name')[0].textContent),errors:xml.getElementsByTagName('parsererror').length};};
            document.body.append(input);""")
        self.browser.find_element(self.By.ID,'test-reopen-gpx').send_keys(str(output))
        reopened=self.wait.until(lambda _: self.browser.execute_script('return window.reopenedGPX'))
        self.assertEqual(reopened['errors'],0);self.assertEqual(reopened['root'],'gpx')
        self.assertEqual(reopened['namespace'],'http://www.topografix.com/GPX/1/1')
        self.assertEqual(reopened['names'],[s['name'] for s in session.itinerary['stops']])
        plan=TravelPlan.objects.get(pk=session.plan_id);plan.planning_state={};plan.save(update_fields=['planning_state'])
        self.memory_click('#plannerExportGPX')
        self.wait.until(lambda _: 'No valid saved' in self.text('plannerAlert'))
        self.assertEqual(len(list(folder.glob('*.gpx'))),1)

    def test_travel_gpx_late_response_and_auth_loss_preserve_private_download_boundary(self):
        session=self.packing_fixture();folder=self.pdf_download_folder()
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportGPX').is_displayed())
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            if(options?.body && JSON.parse(options.body).action==='export_gpx'){
                window.fetch=original;return original(url,{...options,signal:undefined}).then(response=>new Promise(resolve=>{window.releasePrivateGPX=()=>resolve(response);}));
            }return original(url,options);};""")
        self.memory_click('#plannerExportGPX')
        self.wait.until(lambda _: self.browser.execute_script('return typeof releasePrivateGPX==="function"'))
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));releasePrivateGPX();")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
        self.assertFalse(list(folder.glob('*.gpx')))
        self.assert_hidden(self.By.ID, 'plannerExport')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportGPX').is_displayed())
        self.wait.until(lambda _: self.active_requests==0)
        self.lose_session();self.memory_click('#plannerExportGPX')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerExport').is_displayed())
        self.assertFalse(list(folder.glob('*.gpx')))

    def test_travel_pdf_export_stale_guard_keyboard_download_and_independent_parse(self):
        from io import BytesIO
        from pypdf import PdfReader
        from django.db.models import F
        from selenium.webdriver.common.keys import Keys
        from apps.mobility.models import TravelPlanningSession
        session=self.packing_fixture();folder=self.pdf_download_folder()
        self.login();self.browser.set_window_size(1440,1200)
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportPDF').is_displayed())
        TravelPlanningSession.objects.filter(pk=session.pk).update(revision=F('revision')+1)
        self.memory_click('#plannerExportPDF')
        self.wait.until(lambda _: 'Reload before exporting' in self.text('plannerAlert'))
        self.assertFalse(list(folder.glob('*.pdf')))
        self.memory_click('[data-editor-reload]')
        session.refresh_from_db()
        self.wait.until(lambda _: f'Trip revision {session.revision}' in self.text('plannerItinerary'))
        self.browser.find_element(self.By.ID,'plannerExportPDF').send_keys(Keys.ENTER)
        output=folder/'alfred-itinerary.pdf'
        self.wait.until(lambda _: output.is_file() and output.stat().st_size>100 and not list(folder.glob('*.crdownload')))
        reader=PdfReader(BytesIO(output.read_bytes()),strict=True)
        text='\n'.join(page.extract_text() for page in reader.pages)
        self.assertIn('PRIVATE SAVED ITINERARY',text);self.assertIn('Day 1:',text)
        self.assertIn('Costs, private packing checklists',text)
        self.wait.until(lambda _: 'PDF downloaded' in self.text('plannerAlert'))
        self.assertEqual(len(list(folder.glob('*.pdf'))),1)
        self.browser.execute_script("document.getElementById('plannerExport').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-private-pdf-download-desktop')

    def test_travel_pdf_export_late_response_and_auth_loss_do_not_download_private_data(self):
        session=self.packing_fixture();folder=self.pdf_download_folder()
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportPDF').is_displayed())
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            if(options?.body && JSON.parse(options.body).action==='export_pdf'){
                window.fetch=original;return original(url,{...options,signal:undefined}).then(response=>new Promise(resolve=>{window.releasePrivatePDF=()=>resolve(response);}));
            }return original(url,options);};""")
        self.memory_click('#plannerExportPDF')
        self.wait.until(lambda _: self.browser.execute_script('return typeof releasePrivatePDF==="function"'))
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));releasePrivatePDF();")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerSend').is_enabled())
        self.assertFalse(list(folder.glob('*.pdf')))
        self.assert_hidden(self.By.ID, 'plannerExport')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerExportPDF').is_displayed())
        self.wait.until(lambda _: self.active_requests==0)
        self.lose_session()
        self.memory_click('#plannerExportPDF')
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID,'plannerExport').is_displayed())
        self.assertFalse(list(folder.glob('*.pdf')))

    def reminder_fixture(self, now=None):
        from datetime import datetime,timezone
        from apps.mobility.services.travel import reminders
        session=self.packing_fixture()
        clock=self.enterContext(patch.object(reminders,'current_time',return_value=now or datetime(2035,1,1,tzinfo=timezone.utc)))
        # These journeys reload the planner often, and the budget they spend depends on machine speed.
        self.enterContext(override_settings(ALFRED_API_ACCOUNT_LIMIT=10**6,ALFRED_API_GLOBAL_LIMIT=10**6))
        return session,clock

    def reminder_fields(self,selector,label,zone,local_time,fold=''):
        from selenium.webdriver.support.ui import Select
        def fill(_):
            form=self.browser.find_element(self.By.CSS_SELECTOR,selector)
            if not all(field.is_enabled() for field in form.find_elements(self.By.CSS_SELECTOR,'input,select,button')):
                return False
            for name,value in (('label',label),('zone',zone)):
                field=form.find_element(self.By.NAME,name);field.clear();field.send_keys(value)
            self.browser.execute_script("arguments[0].value=arguments[1];arguments[0].dispatchEvent(new Event('input',{bubbles:true}));",form.find_element(self.By.NAME,'local_time'),local_time)
            Select(form.find_element(self.By.NAME,'fold')).select_by_value(fold)
            return True
        # A planner redraw can replace the form while it is being filled; the wait then starts over on the new one.
        self.wait.until(fill)

    def test_travel_reminder_desktop_lifecycle_late_delivery_and_optout(self):
        from datetime import datetime,timedelta
        from selenium.webdriver.common.keys import Keys
        from apps.mobility.services.travel import reminders
        session,clock=self.reminder_fixture()
        self.login();self.browser.set_window_size(1440,1200)
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-consent]'))
        self.assertFalse(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').is_selected())
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').send_keys(Keys.SPACE)
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
        self.reminder_fields('[data-reminder-form="create"]','Synthetic local <b>packing</b>','UTC','2035-01-02T10:00')
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-id]'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerReminders b'))
        identity=self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-id]').get_attribute('data-reminder-id')
        selector=f'[data-reminder-id="{identity}"]'
        self.memory_click(selector+' summary')
        self.reminder_fields(selector+' form','Synthetic edited reminder','Asia/Kolkata','2035-01-02T10:00')
        self.memory_click(selector+' form button')
        self.wait.until(lambda _: 'Synthetic edited reminder' in self.text('plannerReminders'))
        self.memory_click(selector+' [data-reminder-cancel]')
        self.wait.until(lambda _: 'cancelled' in self.browser.find_element(self.By.CSS_SELECTOR,selector).text)
        self.memory_click(selector+' summary')
        self.reminder_fields(selector+' form','Synthetic new occurrence','UTC','2035-01-03T10:00')
        self.memory_click(selector+' form button')
        self.wait.until(lambda _: 'Synthetic new occurrence' in self.text('plannerReminders'))
        session.plan.refresh_from_db();row=session.plan.planning_state[reminders.KEY]['reminders'][0]
        late=datetime.fromisoformat(row['due_at'])+timedelta(hours=2);clock.return_value=late
        self.assertEqual(reminders.deliver_due(session.plan_id),1)
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-delivery]'))
        self.assertIn('Delivered late',self.text('plannerReminders'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-delivery]')),1)
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').send_keys(Keys.SPACE)
        self.wait.until(lambda _: 'Reminders OFF' in self.text('plannerReminders'))
        self.browser.refresh()
        self.wait.until(lambda _: 'Delivered late' in self.text('plannerReminders'))
        self.assertIn('Reminders OFF',self.text('plannerReminders'))
        # Closing and reopening through the planner must cancel pending occurrences
        # immediately, even when no worker sweep runs between the two requests.
        for status in ('completed','cancelled'):
            self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-consent]').send_keys(Keys.SPACE)
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
            label='Synthetic closed trip '+status
            due=(clock.return_value+timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
            self.reminder_fields('[data-reminder-form="create"]',label,'UTC',due)
            self.memory_click('[data-reminder-form="create"] button')
            self.wait.until(lambda _: label in self.text('plannerReminders'))
            for target in (status,'planned'):
                response=self.browser.execute_async_script("""
                    const done=arguments[arguments.length-1];
                    fetch(arguments[0],{method:'POST',headers:{'Content-Type':'application/json',
                      'X-CSRFToken':document.cookie.split('; ').find(v=>v.startsWith('csrftoken=')).split('=')[1]},
                      body:JSON.stringify({action:'status',status:arguments[1]})})
                      .then(async r=>done({status:r.status,data:await r.json()})).catch(e=>done({error:String(e)}));
                """,f'/api/mobility/planner/sessions/{session.pk}/',target)
                self.assertEqual(response.get('status'),200,response)
                self.assertFalse(response['data']['travel_reminders']['enabled'])
            clock.return_value+=timedelta(days=2)
            self.assertEqual(reminders.deliver_due(session.plan_id),0)
            self.browser.refresh()
            self.wait.until(lambda _: 'Reminders OFF' in self.text('plannerReminders'))
            self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-delivery]')),1)
        self.capture('travel-reminders-desktop-late-delivery')

    def test_travel_reminder_mobile_dst_validation_stale_draft_and_reschedule(self):
        from datetime import datetime,timezone
        from uuid import uuid4
        from apps.mobility.services.travel import reminders
        session,clock=self.reminder_fixture(datetime(2026,1,1,tzinfo=timezone.utc))
        self.login();self.browser.set_window_size(500,1000)
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=390,height=1000,deviceScaleFactor=1,mobile=False))
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-consent]'))
        self.memory_click('[data-reminder-consent]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
        self.reminder_fields('[data-reminder-form="create"]','Synthetic DST reminder','America/New_York','2026-03-08T02:30')
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: 'does not exist' in self.text('plannerAlert'))
        self.assertTrue(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] input[name="label"]').is_enabled())
        self.reminder_fields('[data-reminder-form="create"]','Synthetic DST reminder','America/New_York','2026-11-01T01:30')
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: 'occurs twice' in self.text('plannerAlert'))
        self.reminder_fields('[data-reminder-form="create"]','Synthetic DST reminder','America/New_York','2026-11-01T01:30','1')
        revision=reminders.reminder_payload(session)['revision']
        reminders.update_reminders(session,dict(action='reminders',operation='consent',enabled=True,reminder_revision=revision,request_id=str(uuid4())))
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: 'Reminders changed' in self.text('plannerAlert'))
        self.memory_click('[data-reminder-reload]')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] input[name="label"]').is_enabled())
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] input[name="label"]').get_attribute('value'),'Synthetic DST reminder')
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-reminder-form="create"] select[name="fold"]').get_attribute('value'),'1')
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-id]'))
        self.assertIn('2026-11-01T06:30:00+00:00',self.text('plannerReminders'))
        self.assertEqual(self.browser.execute_script('return innerWidth'),390)
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
        self.capture('travel-reminders-mobile-dst-fold')

    def test_travel_reminder_lost_ack_retry_pagehide_and_auth_privacy(self):
        session,clock=self.reminder_fixture()
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-consent]'))
        self.memory_click('[data-reminder-consent]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-form="create"]'))
        self.reminder_fields('[data-reminder-form="create"]','Synthetic private reminder','UTC','2035-01-02T10:00')
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>original(url,options).then(response=>{
            if(options?.body&&JSON.parse(options.body).action==='reminders'&&JSON.parse(options.body).operation==='create'){window.fetch=original;throw new TypeError('Synthetic reminder acknowledgement lost');}return response;});""")
        self.memory_click('[data-reminder-form="create"] button')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-retry]'))
        self.memory_click('[data-reminder-retry]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-id]'))
        self.assertEqual(len(self.browser.find_elements(self.By.CSS_SELECTOR,'[data-reminder-id]')),1)
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerReminders').get_attribute('textContent'),'')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: 'Synthetic private reminder' in self.text('plannerReminders'))
        self.wait.until(lambda _: self.active_requests==0)
        self.lose_session()
        self.memory_click('[data-reminder-reload]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerReminders').get_attribute('textContent')=='')

    def test_travel_packing_keyboard_crud_autosave_reopen_and_offline_retry(self):
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support import expected_conditions as EC
        session=self.packing_fixture()
        self.login();self.browser.set_window_size(1440,1200)
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-packing-add]'))
        self.assertIn('Helmet and riding protection',self.text('plannerPacking'))
        self.browser.execute_script("""const original=window.fetch;window.fetch=(url,options)=>{
            if(options?.body && JSON.parse(options.body).action==='packing'){window.fetch=original;return Promise.reject(new TypeError('Synthetic local server unavailable'));}
            return original(url,options);};""")
        field=self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input')
        field.send_keys('Synthetic <b>literal</b> gloves',Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic local server unavailable' in self.text('plannerAlert'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').get_attribute('value'),'Synthetic <b>literal</b> gloves')
        self.browser.execute_script("""window.packingUnhandled=0;addEventListener('unhandledrejection',()=>packingUnhandled++);
            const original=window.fetch;window.fetch=(url,options)=>{if(String(url).endsWith(arguments[0]) && !options?.method){window.fetch=original;return Promise.reject(new TypeError('Synthetic checklist reload outage'));}return original(url,options);};""",f'/sessions/{session.pk}/')
        self.memory_click('[data-packing-reload]')
        self.wait.until(lambda _: 'Synthetic checklist reload outage' in self.text('plannerAlert'))
        self.assertEqual(self.browser.execute_script('return packingUnhandled'),0)
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').get_attribute('value'),'Synthetic <b>literal</b> gloves')
        self.memory_click('[data-packing-add] button')
        self.wait.until(lambda _: 'Synthetic <b>literal</b> gloves' in self.text('plannerPacking'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerPacking b'))
        session.plan.refresh_from_db()
        item=next(i for i in session.plan.planning_state['_packing_checklist']['items'] if i['label']=='Synthetic <b>literal</b> gloves')
        selector=f'[data-packing-item="{item["id"]}"]'
        checkbox=(self.By.CSS_SELECTOR,selector+' input[type="checkbox"]')
        toggle=self.wait.until(EC.element_to_be_clickable(checkbox))
        toggle.send_keys(Keys.SPACE)
        self.wait.until(lambda _: '1 of' in self.text('packingStatus'))
        self.wait.until(EC.element_to_be_clickable(checkbox)).send_keys(Keys.SPACE)
        self.wait.until(lambda _: '0 of' in self.text('packingStatus'))
        # The response renders before list refresh finishes; wait before opening an edit draft.
        self.wait.until(EC.element_to_be_clickable((self.By.ID,'plannerSend')))
        self.memory_click(selector+' summary')
        field=self.browser.find_element(self.By.CSS_SELECTOR,selector+' input[name="label"]')
        field.clear();field.send_keys('Synthetic corrected gloves',Keys.ENTER)
        self.wait.until(lambda _: 'Synthetic corrected gloves' in self.text('plannerPacking'))
        self.browser.refresh()
        self.wait.until(lambda _: 'Synthetic corrected gloves' in self.text('plannerPacking'))
        session.plan.refresh_from_db()
        self.assertEqual(sum(i['id']==item['id'] for i in session.plan.planning_state['_packing_checklist']['items']),1)
        self.memory_click(selector+' [data-packing-remove]')
        self.wait.until(lambda _: not self.browser.find_elements(self.By.CSS_SELECTOR,selector))
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-packing-add]'))
        self.assertNotIn('Synthetic corrected gloves',self.text('plannerPacking'))
        self.capture('travel-packing-desktop-persisted')

    def test_travel_packing_stale_revision_keeps_draft_and_reload_mobile(self):
        session=self.packing_fixture()
        self.login();self.browser.set_window_size(390,1000)
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',dict(width=390,height=1000,deviceScaleFactor=1,mobile=False))
        self.addCleanup(self.browser.execute_cdp_cmd,'Emulation.clearDeviceMetricsOverride',{})
        self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-packing-add]'))
        item=self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-item]').get_attribute('data-packing-item')
        result=self.browser.execute_async_script("""const done=arguments[arguments.length-1];fetch(arguments[0],{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':document.cookie.split('; ').find(v=>v.startsWith('csrftoken=')).split('=')[1]},body:JSON.stringify({action:'packing',operation:'update',item_id:arguments[1],checklist_revision:0,label:'Synthetic concurrent rename'})}).then(r=>done(r.status)).catch(e=>done(String(e)));""",f'/api/mobility/planner/sessions/{session.pk}/',item)
        self.assertEqual(result,200)
        field=self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input');field.send_keys('Synthetic stale draft', '\ue007')
        self.wait.until(lambda _: 'packing checklist changed' in self.text('plannerAlert'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').get_attribute('value'),'Synthetic stale draft')
        self.memory_click('[data-packing-reload]')
        self.wait.until(lambda _: 'Synthetic concurrent rename' in self.text('plannerPacking'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').get_attribute('value'),'Synthetic stale draft')
        self.memory_click('[data-packing-add] button')
        self.wait.until(lambda _: 'Synthetic stale draft' in self.text('plannerPacking'))
        self.assertTrue(self.browser.execute_script('return document.documentElement.scrollWidth<=innerWidth'))
        self.assertEqual(self.browser.execute_script('return innerWidth'),390)
        self.capture('travel-packing-mobile-stale-repaired')

    def test_travel_packing_pagehide_and_auth_loss_clear_private_labels(self):
        from django.contrib.sessions.models import Session
        session=self.packing_fixture()
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-packing-add]'))
        field=self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input');field.send_keys('Synthetic private packing label')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}))")
        self.assertEqual(self.browser.find_element(self.By.ID,'plannerPacking').get_attribute('textContent'),'')
        self.browser.execute_script("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-packing-add]'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR,'[data-packing-add] input').get_attribute('value'),'')
        cookie=self.browser.get_cookie(settings.SESSION_COOKIE_NAME)
        self.assertIsNotNone(cookie)
        # A pending authorized response can renew a removed browser cookie.
        Session.objects.filter(session_key=cookie['value']).delete()
        self.browser.delete_cookie(settings.SESSION_COOKIE_NAME)
        self.memory_click('[data-packing-reload]')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerPacking').get_attribute('textContent')=='')
        self.assertFalse(Session.objects.filter(session_key=cookie['value']).exists())

    def test_travel_private_document_link_stale_copy_expiry_unlink_and_reopen(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.ml_engine.services.memory_key import MemoryStorageUnavailable
        session=self.travel_editor_fixture()
        source=dict(id='a'*32,kind='upload',document_name='Synthetic travel reference <b>literal</b>.txt',
            source_fingerprint='1'*64,expires_at=(timezone.now()+timedelta(days=1)).isoformat())
        self.enterContext(patch('apps.mobility.services.travel.documents.MemoryStore'))
        listing=self.enterContext(patch('apps.mobility.services.travel.documents.DocumentCorpus.list',return_value={'documents':[source]}))
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: 'No private documents linked' in self.text('plannerDocuments'))
        self.memory_click('[data-trip-document-list]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'[data-trip-document-link]'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments b'))
        source['source_fingerprint']='2'*64
        self.memory_click('[data-trip-document-link]')
        self.wait.until(lambda _: 'private copy changed' in self.text('plannerAlert').lower())
        session.refresh_from_db(); self.assertNotIn('_itinerary_documents',session.state)
        self.memory_click('[data-trip-document-list]')
        self.wait.until(lambda _: self.browser.find_element(self.By.CSS_SELECTOR,'[data-trip-document-link]').get_attribute('data-trip-document-fingerprint')=='2'*64)
        self.memory_click('[data-trip-document-link]')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        link=self.browser.find_element(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]')
        self.assertEqual(link.get_attribute('href'),self.live_server_url+f'/api/ai/document-corpus/{source["id"]}/original/')
        self.assertIn('does not confirm a booking',self.text('plannerDocuments'))
        self.memory_click('#plannerSave')
        self.wait.until(lambda _: 'Travel Plan saved' in self.text('plannerAlert'))
        session.refresh_from_db(); session.plan.refresh_from_db()
        self.assertEqual(session.plan.planning_state['_itinerary_documents'],session.state['_itinerary_documents'])
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        source['expires_at']=(timezone.now()-timedelta(seconds=1)).isoformat()
        self.browser.refresh()
        self.wait.until(lambda _: 'unavailable, changed or expired' in self.text('plannerDocuments'))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR,'#plannerDocuments a[href*="/original/"]'))
        self.browser.execute_script("document.getElementById('plannerDocuments').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('travel-documents-expired-reference-desktop')
        self.memory_click('[data-trip-document-unlink]')
        self.wait.until(lambda _: 'No private documents linked' in self.text('plannerDocuments'))
        self.assertEqual(listing.return_value['documents'],[source])
        listing.side_effect=MemoryStorageUnavailable('Synthetic private key path')
        self.memory_click('[data-trip-document-list]')
        self.wait.until(lambda _: 'Private document copies are unavailable' in self.text('plannerAlert'))
        self.assertNotIn('private key path',self.text('plannerAlert'))

    def test_travel_private_document_pagehide_late_response_and_auth_loss_clear_names(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel.documents import update_documents
        session=self.travel_editor_fixture()
        source=dict(id='a'*32,kind='upload',document_name='Synthetic private trip name',
            source_fingerprint='1'*64,expires_at=(timezone.now()+timedelta(days=1)).isoformat())
        self.enterContext(patch('apps.mobility.services.travel.documents.MemoryStore'))
        self.enterContext(patch('apps.mobility.services.travel.documents.DocumentCorpus.list',return_value={'documents':[source]}))
        update_documents(session,dict(operation='link',revision=session.revision,document_id=source['id'],fingerprint=source['source_fingerprint']))
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: source['document_name'] in self.text('plannerDocuments'))
        self.browser.execute_script("""const original=Alfred.fetchJSON;Alfred.fetchJSON=async function(url,options){const data=await original(url,options);if(options?.body&&JSON.parse(options.body).operation==='list')return new Promise(resolve=>{window.releaseTripDocuments=()=>{window.tripDocumentsDelivered=true;resolve(data)}});return data};""")
        self.memory_click('[data-trip-document-list]')
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.releaseTripDocuments)'))
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));")
        self.assertNotIn(source['document_name'],self.browser.find_element(self.By.ID,'plannerDocuments').get_attribute('textContent'))
        self.browser.execute_async_script('const done=arguments[0];releaseTripDocuments();requestAnimationFrame(()=>requestAnimationFrame(done));')
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.tripDocumentsDelivered)'))
        self.assertNotIn(source['document_name'],self.browser.find_element(self.By.ID,'plannerDocuments').get_attribute('textContent'))
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.wait.until(lambda _: source['document_name'] in self.text('plannerDocuments'))
        self.browser.delete_all_cookies()
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.wait.until(lambda _: self.text('plannerAlert'))
        self.assertNotIn(source['document_name'],self.browser.find_element(self.By.ID,'plannerDocuments').get_attribute('textContent'))

    def test_travel_private_document_refresh_cannot_replace_new_trip_or_new_revision(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel.documents import update_documents
        first=self.travel_editor_fixture(); second=self.travel_editor_fixture()
        source=dict(id='a'*32,kind='upload',document_name='Synthetic first-trip private document',
            source_fingerprint='1'*64,expires_at=(timezone.now()+timedelta(days=1)).isoformat())
        self.enterContext(patch('apps.mobility.services.travel.documents.MemoryStore'))
        self.enterContext(patch('apps.mobility.services.travel.documents.DocumentCorpus.list',return_value={'documents':[source]}))
        update_documents(first,dict(operation='link',revision=first.revision,document_id=source['id'],fingerprint=source['source_fingerprint']))
        self.login(); self.browser.get(self.live_server_url+f'/mobility/?session={first.pk}')
        self.wait.until(lambda _: source['document_name'] in self.text('plannerDocuments'))
        self.browser.execute_script("""const target=arguments[0],original=Alfred.fetchJSON;let once=true;Alfred.fetchJSON=async function(url,options){const data=await original(url,options);if(once&&url===target&&!options?.method){once=false;return new Promise(resolve=>{window.releaseTripRefresh=()=>resolve(data)})}return data};""",f'/api/mobility/planner/sessions/{first.pk}/')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.releaseTripRefresh)'))
        self.memory_click('#travelPlanner details:has(#plannerSessions) > summary')
        self.memory_click(f'#plannerSessions [data-session="{second.pk}"]')
        self.wait.until(lambda _: self.browser.execute_script('return location.search')==f'?session={second.pk}')
        self.browser.execute_async_script('const done=arguments[0];releaseTripRefresh();requestAnimationFrame(()=>requestAnimationFrame(done));')
        self.assertIn(f'session={second.pk}',self.browser.current_url)
        self.assertNotIn(source['document_name'],self.text('plannerDocuments'))
        self.browser.execute_script("""window.releaseTripRefresh=null;const target=arguments[0],original=Alfred.fetchJSON;let once=true;Alfred.fetchJSON=async function(url,options){const data=await original(url,options);if(once&&url===target&&!options?.method){once=false;return new Promise(resolve=>{window.releaseTripRefresh=()=>resolve(data)})}return data};""",f'/api/mobility/planner/sessions/{second.pk}/')
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.releaseTripRefresh)'))
        self.memory_click('[data-day="1"] details:has([data-editor-add]) > summary')
        self.browser.find_element(self.By.CSS_SELECTOR,'[data-day="1"] [data-editor-add] input').send_keys('Only selected trip is edited')
        self.memory_click('[data-day="1"] [data-editor-add] button')
        self.wait.until(lambda _: 'Only selected trip is edited' in self.text('plannerItinerary'))
        self.browser.execute_async_script('const done=arguments[0];releaseTripRefresh();requestAnimationFrame(()=>requestAnimationFrame(done));')
        self.assertIn('Only selected trip is edited',self.text('plannerItinerary'))
        first.refresh_from_db();second.refresh_from_db()
        self.assertNotIn('Only selected trip is edited',str(first.itinerary))
        self.assertIn('Only selected trip is edited',str(second.itinerary))

    def test_travel_committed_chat_survives_visibility_change_without_duplicate_retry(self):
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel.documents import update_documents
        session=self.travel_editor_fixture()
        source=dict(id='a'*32,kind='upload',document_name='Synthetic pending-write private document',
            source_fingerprint='1'*64,expires_at=(timezone.now()+timedelta(days=1)).isoformat())
        self.enterContext(patch('apps.mobility.services.travel.documents.MemoryStore'))
        self.enterContext(patch('apps.mobility.services.travel.documents.DocumentCorpus.list',return_value={'documents':[source]}))
        update_documents(session,dict(operation='link',revision=session.revision,document_id=source['id'],fingerprint=source['source_fingerprint']))
        self.login();self.browser.get(self.live_server_url+f'/mobility/?session={session.pk}')
        self.wait.until(lambda _: source['document_name'] in self.text('plannerDocuments'))
        self.browser.execute_script("""const original=Alfred.fetchJSON;let once=true;Alfred.fetchJSON=async function(url,options){const data=await original(url,options);if(once&&options?.body&&JSON.parse(options.body).action==='message'){once=false;return new Promise(resolve=>{window.releaseTripWrite=()=>resolve(data)})}return data};""")
        self.browser.find_element(self.By.ID,'plannerInput').send_keys('Add one waterfall')
        self.memory_click('#plannerSend')
        self.wait.until(lambda _: self.browser.execute_script('return Boolean(window.releaseTripWrite)'))
        self.browser.execute_script("window.dispatchEvent(new PageTransitionEvent('pagehide',{persisted:true}));window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));")
        self.assertNotIn(source['document_name'],self.browser.find_element(self.By.ID,'plannerDocuments').get_attribute('textContent'))
        self.browser.execute_script('releaseTripWrite()')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,'plannerInput').get_attribute('value')=='')
        self.wait.until(lambda _: 'Waterfall visit' in self.text('plannerItinerary'))
        self.wait.until(lambda _: source['document_name'] in self.text('plannerDocuments'))
        session.refresh_from_db()
        self.assertEqual(session.messages.filter(role='user',text='Add one waterfall').count(),1)
        self.assertEqual(sum(i['title']=='Waterfall visit, subject to access and weather checks' for d in session.itinerary['days'] for i in d['items']),1)

    def test_hotel_cards_show_a_photo_and_price_buttons_like_google_hotels(self):
        """Owner request 2026-11-20: hotel cards with a Google photo and big price buttons; free Google fields only."""
        from unittest.mock import patch
        from apps.mobility.services.travel.providers.base import ProviderResult
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import candidates_for
        session = new_session(self.scenario["user"])
        candidate = candidates_for(self.scenario["user"], {})[0]
        stay = {"name": "Synthetic Estate Stay", "place_id": "google:p1", "address": "1 Synthetic Road", "total_price": None,
                "source_url": "https://maps.google.com/?cid=1", "google_hotels_url": "https://www.google.com/travel/search?q=Synthetic+Estate+Stay",
                "dated_booking_url": "https://www.booking.com/searchresults.html?ss=Synthetic+Estate+Stay"}
        candidate["hotels_result"] = {"success": True, "provider": "google_lodging", "payload": {"options": [stay]}}
        session.candidates = [candidate]; session.save()
        pixel = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        photo = ProviderResult("google_place_photos", "photos", success=True, payload={"count": 1, "index": 0, "image": pixel,
                                                                                        "authors": [{"name": "Synthetic photographer", "url": "https://example.com/c"}]})
        with patch("apps.mobility.planner_views.query", return_value=photo) as provider:
            self.login(); self.browser.get(self.live_server_url + f"/mobility/?session={session.pk}")
            card = "#plannerEvidenceBody .travel-stay-card"
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, card + " .travel-card-photo img"))
        self.assertEqual(provider.call_args.args[1]["place_id"], "p1")
        buttons = self.browser.find_elements(self.By.CSS_SELECTOR, card + " .travel-actions a.btn")
        self.assertEqual([b.text for b in buttons], ["View prices on Google Hotels", "Booking.com with your dates"])
        self.assertTrue(all("noopener" in b.get_attribute("rel") for b in buttons))
        text = self.browser.find_element(self.By.CSS_SELECTOR, card).text
        self.assertIn("Synthetic photographer", text)  # Google requires the photo credit
        self.assertIn("ALFRED does not see prices or free rooms.", text)
        self.browser.execute_script("document.querySelector(arguments[0]).scrollIntoView({behavior:'instant',block:'center'})", card)
        self.capture("travel-hotel-card-desktop")

    def test_travel_discovery_novelty_sources_expiry_and_offline_reference(self):
        from copy import deepcopy
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import candidates_for
        from tests.test_travel_discovery_acceptance import synthetic_discovery_result
        session = new_session(self.scenario["user"])
        candidate = candidates_for(self.scenario["user"], {})[0]
        candidate.update(source="https://en.wikivoyage.org/wiki/Synthetic_Valley", source_freshness="LIVE",
            discovery_result=synthetic_discovery_result(), quality={"verified": ["destinations"]})
        candidate["discovery_result"]["attribution"] += ' <img src=x onerror="window.discoveryLeak=true">'
        session.candidates = [candidate]; session.save()
        before = deepcopy(session.candidates)
        selector = "#plannerEvidenceBody [data-discovery-evidence]"
        def panel():
            return self.browser.find_element(self.By.CSS_SELECTOR, selector)
        self.login(); self.browser.get(self.live_server_url + f"/mobility/?session={session.pk}")
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector) and "RECENTLY_VERIFIED" in panel().text)
        self.assertIn("Missing visit records do not prove", panel().text)
        self.assertIn("current access and availability remain unverified", panel().text)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, selector+" img"))
        self.assertFalse(self.browser.execute_script("return Boolean(window.discoveryLeak)"))
        links = self.browser.find_elements(self.By.CSS_SELECTOR, selector+" a")
        self.assertTrue(any(link.get_attribute("href")==candidate["source"] for link in links))
        self.assertTrue(all("noopener" in link.get_attribute("rel") for link in links))
        self.browser.execute_script("arguments[0].scrollIntoView({behavior:'instant',block:'center'});", panel())
        self.capture("travel-discovery-source-desktop")
        session.refresh_from_db(); self.assertEqual(session.candidates, before)
        candidate["discovery_result"]["expires_at"] = (timezone.now()-timedelta(seconds=1)).isoformat()
        session.candidates = [candidate]; session.save(); self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector) and "STALE" in panel().text)
        self.assertIn("Recheck Trip", panel().text)
        candidate["discovery_result"] = synthetic_discovery_result()
        candidate["discovery_result"].update(source_url="javascript:alert(1)", expires_at="invalid")
        session.candidates = [candidate]; session.save(); self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector) and "UNKNOWN" in panel().text)
        self.assertNotIn("Invalid Date", panel().text)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, selector+' a[href^="javascript:"]'))
        candidate.update(source_freshness="STATIC_REFERENCE", discovery_result=synthetic_discovery_result())
        session.candidates = [candidate]; session.save(); self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector) and "STATIC_REFERENCE" in panel().text)
        self.assertIn("Offline catalog suggestion", panel().text)
        self.assertNotIn("RECENTLY_VERIFIED", panel().text)
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=390,height=844,deviceScaleFactor=1,mobile=True))
        self.assertEqual(self.browser.execute_script("return innerWidth"), 390)
        self.browser.execute_script("arguments[0].scrollIntoView({behavior:'instant',block:'center'});", panel())
        self.assertLessEqual(self.browser.execute_script("return document.documentElement.scrollWidth"), 391)
        self.capture("travel-discovery-offline-mobile")

    def test_travel_places_provenance_stale_and_unavailable_are_explicit(self):
        from copy import deepcopy
        from datetime import timedelta
        from django.utils import timezone
        from apps.mobility.services.travel_conversation import new_session
        from apps.mobility.services.travel_discovery import candidates_for
        from tests.test_travel_places_acceptance import synthetic_place_result
        owner = self.scenario["user"]
        session = new_session(owner)
        candidate = candidates_for(owner, {})[0]
        candidate["places_result"] = synthetic_place_result()
        candidate["places_result"]["payload"]["places"][0]["route_distance_km"] = 3.4
        candidate["places_result"]["payload"]["places"][0].update(road_detour_km=6.5, road_detour_hours=0.25)
        candidate["quality"] = {"verified": ["places"]}
        session.candidates = [candidate]; session.save()
        before = deepcopy(session.candidates)
        self.login(); self.browser.get(self.live_server_url + f"/mobility/?session={session.pk}")
        selector = "#plannerEvidenceBody [data-places-evidence]"
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, selector))
        text = self.browser.find_element(self.By.CSS_SELECTOR, selector).text
        self.assertIn("RECENTLY_VERIFIED", text)
        self.assertIn("Mapped hours: 24/7", text)
        self.assertIn("Booking availability: UNKNOWN", text)
        self.assertIn("Permit status: unverified", text)
        self.assertIn("about 3.4 km straight-line from the route, not road detour distance", text)
        self.assertIn("about 6.5 km and 15 min extra by road to stop here (Google route; traffic and closures unverified)", text)
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, selector+" [onerror]"))
        links = self.browser.find_elements(self.By.CSS_SELECTOR, selector+" a")
        self.assertTrue(any(a.get_attribute("href")=="https://www.openstreetmap.org/node/1" for a in links))
        self.browser.execute_script("document.querySelector(arguments[0]).scrollIntoView({behavior:'instant',block:'center'});",selector)
        self.capture("travel-places-source-desktop")
        session.refresh_from_db(); self.assertEqual(session.candidates, before)
        candidate["places_result"]["expires_at"] = (timezone.now()-timedelta(seconds=1)).isoformat()
        session.candidates = [candidate]; session.save()
        self.browser.refresh()
        self.wait.until(lambda _: "STALE" in self.browser.find_element(self.By.CSS_SELECTOR, selector).text)
        self.assertIn("Refresh before relying", self.browser.find_element(self.By.CSS_SELECTOR, selector).text)
        candidate["places_result"] = {"provider": "overpass", "category": "places", "success": False,
            "status": "unavailable", "freshness": "UNKNOWN", "error": "provider_not_configured", "payload": {}}
        session.candidates = [candidate]; session.save()
        self.browser.refresh()
        self.wait.until(lambda _: "No current place results" in self.browser.find_element(self.By.CSS_SELECTOR, selector).text)
        self.assertNotIn("Synthetic camp", self.browser.find_element(self.By.CSS_SELECTOR, selector).text)
        self.browser.set_window_size(390, 844)
        self.browser.execute_script("document.querySelector(arguments[0]).scrollIntoView({behavior:'instant',block:'center'});",selector)
        self.capture("travel-places-unavailable-mobile")

    def test_savings_goals_save_update_and_delete_exact_cents(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from apps.budgets.models import SavingsGoal
        owner = self.scenario["user"]
        foreign = get_user_model().objects.create_user("synthetic_goal_foreign", password=PASSWORD)
        SavingsGoal.objects.create(user=foreign, name="DO-NOT-SHOW-FOREIGN-GOAL", target_amount="10.00")
        self.login(); self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda _: "No savings goals yet" in self.text("savingsGoalList"))
        due = (timezone.localdate() + timedelta(days=95)).isoformat()
        for identity, value in (("savingsGoalName", '<img src=x onerror="window.__goalXss=1"> Synthetic fund'),
                ("savingsGoalTarget", "50,000.00"), ("savingsGoalSaved", "1,000.50"), ("savingsGoalDate", due)):  # grouping typed as people write it
            self.browser.execute_script("const field=document.getElementById(arguments[0]); field.value=arguments[1]; field.dispatchEvent(new Event('input'))", identity, value)
        self.memory_click('#savingsGoalForm button[type="submit"]')
        self.wait.until(lambda _: SavingsGoal.objects.filter(user=owner).exists() and "a month for" in self.text("savingsGoalList"))
        goal = SavingsGoal.objects.get(user=owner)
        self.assertEqual((goal.target_amount, goal.saved_amount, goal.target_date.isoformat()), (Decimal("50000.00"), Decimal("1000.50"), due))
        self.assertNotIn("DO-NOT-SHOW-FOREIGN-GOAL", self.text("savingsGoalList"))
        self.assertFalse(self.browser.find_elements(self.By.CSS_SELECTOR, "#savingsGoalList img"))
        self.assertFalse(self.browser.execute_script("return Boolean(window.__goalXss)"))
        # Owner 2026-11-20: a goal set wrong is edited in full, not only its saved amount.
        self.memory_click(f'[data-goal-edit="{goal.pk}"]')
        self.assertEqual(self.browser.find_element(self.By.ID, "savingsGoalTarget").get_attribute("value"), "50000")
        self.browser.execute_script("const field=document.getElementById('savingsGoalTarget'); field.value='60,000'; field.dispatchEvent(new Event('input'))")
        self.memory_click('#savingsGoalForm button[type="submit"]')
        self.wait.until(lambda _: "Goal updated" in self.text("savingsGoalFeedback"))
        goal.refresh_from_db()
        self.assertEqual((goal.target_amount, goal.saved_amount, goal.target_date.isoformat()), (Decimal("60000.00"), Decimal("1000.50"), due))
        self.assertEqual(SavingsGoal.objects.filter(user=owner).count(), 1)
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, '#savingsGoalForm button[type="submit"]').text, "Add Goal")
        self.browser.execute_script("document.getElementById(arguments[0]).value='60000'", f"savingsGoalUpdate{goal.pk}")
        self.memory_click(f'[data-goal-save="{goal.pk}"]')
        self.wait.until(lambda _: "Target reached" in self.text("savingsGoalList"))
        goal.refresh_from_db(); self.assertEqual(goal.saved_amount, Decimal("60000.00"))
        self.browser.execute_script("document.getElementById('savingsGoalsSection').scrollIntoView({block:'start',behavior:'instant'})")
        self.capture("budgets-savings-goals-desktop")
        self.addCleanup(self.browser.execute_cdp_cmd, "Emulation.clearDeviceMetricsOverride", {})
        self.browser.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", dict(width=390, height=844, deviceScaleFactor=1, mobile=True))
        self.assertLessEqual(self.browser.execute_script("return document.documentElement.scrollWidth"), 391)
        self.browser.execute_script("document.getElementById('savingsGoalList').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture("budgets-savings-goals-mobile")
        self.browser.execute_script("window.confirm=()=>true")
        self.memory_click(f'[data-goal-delete="{goal.pk}"]')
        self.wait.until(lambda _: not SavingsGoal.objects.filter(user=owner).exists())
        self.assertTrue(SavingsGoal.objects.filter(user=foreign).exists())

    def test_budget_plan_reconciles_and_distinguishes_unknown_affordability(self):
        from decimal import Decimal
        from apps.budgets.models import Budget
        from apps.expenses.models import BankAccount
        from apps.loans.models import Loan
        from apps.investments.models import Investment
        models = (Expense, BankAccount, Loan, Investment)
        before = [list(model.objects.values()) for model in models]
        owner = self.scenario["user"]
        foreign = get_user_model().objects.create_user("synthetic_budget_empty", password=PASSWORD)
        self.login(); self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "budgetBase").get_attribute("value"))
        field = self.browser.find_element(self.By.ID, "budgetBase"); field.clear(); field.send_keys("7.77")
        self.browser.execute_async_script("loadBudgetDashboard({live:true}).then(arguments[0]);")
        self.assertEqual(field.get_attribute("value"), "7.77")
        count = Budget.objects.filter(user=owner).count()
        # Spent is not an input any more; it is worked out from transactions.
        self.assertFalse(self.browser.find_elements(self.By.ID,"budgetSpent"))
        for name, value in (("budgetBase","100000.01"),("budgetInflation","100000.01")):
            field=self.browser.find_element(self.By.ID,name); field.clear(); field.send_keys(value)
        self.memory_click('#budgetPlanForm button[type="submit"]')
        self.wait.until(lambda _: Budget.objects.filter(user=owner).count()==count+1)
        self.wait.until(lambda _: "exceeds recorded disposable" in self.text("budgetDailyStatus"))
        row=Budget.objects.filter(user=owner).latest("id")
        self.assertEqual((row.inflation_adjusted,row.spent),(Decimal("100000.01"),Decimal("0.00")))
        self.client.force_login(owner)
        data=self.client.get("/api/budgets/dashboard/").json()
        self.assertEqual(sum(Decimal(str(r["limit"])) for r in data["budgets"]),Decimal("100000.01"))
        self.assertEqual(data["plan"]["spent"],data["summary"]["total_spent"])
        contrast = """const e=document.querySelector('#budgetSuggestionList li'),s=getComputedStyle(e);
            function light(c){const v=c.match(/[\\d.]+/g).slice(0,3).map(Number).map(x=>{x/=255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4});return .2126*v[0]+.7152*v[1]+.0722*v[2]}
            const a=light(s.color),b=light(s.backgroundColor);return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);"""
        self.assertGreaterEqual(self.browser.execute_script(contrast),4.5)
        self.browser.execute_script("document.getElementById('budgetDailyStatus').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("budget-plan-affordability-desktop")
        self.browser.refresh()
        self.wait.until(lambda _: self.browser.find_element(self.By.ID,"budgetInflation").get_attribute("value")=="100000.01")
        for name in ("budgetBase","budgetInflation"):
            field=self.browser.find_element(self.By.ID,name); field.clear(); field.send_keys("0")
        self.memory_click('#budgetPlanForm button[type="submit"]')
        self.wait.until(lambda _: "No positive budget for utilization" in self.text("budgetSummaryCards"))
        self.assertIn("OVER_BUDGET",self.text("budgetDailyStatus"))
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('budgetSummaryCards').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("budget-zero-plan-mobile")
        self.browser.set_window_size(1440,1200)
        self.browser.get(self.live_server_url + "/login/")
        for name, value in (("username",foreign.username),("password",PASSWORD)):
            field=self.browser.find_element(self.By.NAME,name); field.clear(); field.send_keys(value)
        self.memory_click('form.row.g-3 button[type="submit"]')
        try:
            self.wait.until(lambda _: "/login/" not in self.browser.current_url)
        except Exception:
            self.capture("budget-second-login-failure")
            raise
        self.assertIn(foreign.username,self.browser.find_element(self.By.TAG_NAME,"body").text)
        self.browser.get(self.live_server_url + "/budgets/")
        self.wait.until(lambda _: "UNAVAILABLE" in self.text("budgetDailyStatus"))
        self.assertIn("Unavailable",self.text("budgetSummaryCards"))
        self.assertGreaterEqual(self.browser.execute_script(contrast),4.5)
        self.assertFalse(Budget.objects.filter(user=foreign).exists())
        self.assertEqual(before,[list(model.objects.values()) for model in models])
        self.browser.set_window_size(390,844)
        self.browser.execute_script("document.getElementById('budgetDailyStatus').scrollIntoView({behavior:'instant',block:'center'});")
        self.capture("budget-no-income-mobile")

    def test_expense_headings_and_summary_labels_remain_readable_in_both_themes(self):
        self.addCleanup(self.browser.execute_cdp_cmd, 'Emulation.clearDeviceMetricsOverride', {})
        self.login()
        self.browser.get(self.live_server_url + '/expenses/')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#summaryCards [data-role="label"]')) == 5)
        # Audit V1: the scenario's 5,000 investment and 2,000 card payment were in the money-out total but in no part.
        self.wait.until(lambda _: 'Investments ₹5,000.00' in self.text('timelineFilteredSummary'))
        self.assertIn('Card bills ₹2,000.00', self.text('timelineFilteredSummary'))
        other = self.browser.find_element(self.By.CSS_SELECTOR, '[data-expense-summary-key="other"]').text
        self.assertIn('Investments ₹5,000.00 · card bills ₹2,000.00', other)
        contrast = r"""function luminance(rgb) {
            const v=rgb.match(/[\d.]+/g).slice(0,3).map(n=>{n=Number(n)/255;return n<=.04045?n/12.92:((n+.055)/1.055)**2.4});
            return .2126*v[0]+.7152*v[1]+.0722*v[2];
        }
        return [...document.querySelectorAll('#expenseRoot .card-header h5, #summaryCards [data-role="label"]')].map(e=>{
            const a=luminance(getComputedStyle(e).color), b=luminance(getComputedStyle(e.closest('.card-header, .card')).backgroundColor);
            return {heading:e.textContent,ratio:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)};
        });"""
        for width in (1440, 390):
            self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride',
                {'width':width, 'height':1000, 'deviceScaleFactor':1, 'mobile':False})
            self.assertEqual(self.browser.execute_script('return window.innerWidth'), width)
            for theme in ('light', 'dark'):
                self.browser.execute_script('document.documentElement.dataset.theme=arguments[0]', theme)
                self.wait.until(lambda _: self.browser.execute_script(
                    "return document.getAnimations().filter(a=>a.effect.getTiming().iterations!==Infinity).every(a=>['finished','idle'].includes(a.playState))"))
                ratios = self.browser.execute_script(contrast)
                self.assertGreaterEqual(len(ratios), 9)
                self.assertTrue(all(item['ratio'] >= 4.5 for item in ratios), (width, theme, ratios))
                self.capture(f'expense-headers-{width}-{theme}')

    def test_expense_form_preserves_import_identity_and_bank_cents(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from apps.expenses.models import BankAccount
        from apps.expenses.serializers import ExpenseSerializer
        from apps.expenses.services.statement_lifecycle import _import_statement_transactions
        from tests.test_expense_money_identity import parsed_fixture
        from apps.expenses.models import StatementUpload
        from django.utils import timezone

        user = self.scenario["user"]
        account = BankAccount.objects.create(user=user, account_number="TEST0001", current_balance="10.005")
        serializer = ExpenseSerializer(data={"amount": "2.675", "closing_balance": "10.005", "bank_account": account.pk, "transaction_date": timezone.localdate().isoformat(), "source": "bank_statement", "raw_description": "UPI SAMPLE MERCHANT", "description": "UPI SAMPLE MERCHANT", "external_reference": "REF-001", "category": "shopping"}, context={"request": SimpleNamespace(user=user)})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        row = serializer.save(user=user)
        row.refresh_from_db()
        fingerprint, identity = row.transaction_fingerprint, row.transaction_identity
        self.login()
        self.browser.get(self.live_server_url + "/expenses/")
        self.wait.until(lambda driver: driver.execute_script("return expenseIndex.has(arguments[0]);", row.pk))
        rejected = self.browser.execute_async_script("""
            const done = arguments[0];
            Alfred.fetchJSON('/api/expenses/', {method: 'POST', body: JSON.stringify({amount: '1', payment_mode: ''})})
                .then(() => done('saved'), error => done(error.message));""")
        self.assertIn("Payment mode: ", rejected)  # live 2026-11-26: a blank payment mode said only "Request failed"
        self.browser.execute_script("openEditModal(arguments[0]);", row.pk)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "expenseSubmitBtn").is_displayed())
        form = self.browser.find_element(self.By.ID, "expenseForm")
        self.assertEqual(form.find_element(self.By.NAME, "amount").get_attribute("value"), "2.68")
        from selenium.webdriver.support.ui import Select
        Select(form.find_element(self.By.NAME, "category")).select_by_value("food")
        self.browser.find_element(self.By.ID, "expenseSubmitBtn").click()
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, "expenseSubmitBtn").is_displayed())
        row.refresh_from_db()
        account.refresh_from_db()
        self.assertEqual(row.category, "food")
        self.assertEqual((row.transaction_fingerprint, row.transaction_identity), (fingerprint, identity))
        self.assertEqual((row.amount, row.closing_balance, account.current_balance), (Decimal("2.68"), Decimal("10.01"), Decimal("10.01")))
        account.current_balance = Decimal("80.00")
        account.save(update_fields=["current_balance"])
        self.wait.until(lambda driver: driver.execute_script("return expenseIndex.get(arguments[0])?.category === 'food';", row.pk))
        self.browser.execute_script("openEditModal(arguments[0]);", row.pk)
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, "expenseSubmitBtn").is_displayed())
        note = self.browser.find_element(self.By.CSS_SELECTOR, '#expenseForm [name="description"]')
        note.clear()
        note.send_keys("Owner corrected note")
        self.memory_click("#expenseSubmitBtn")
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, "expenseSubmitBtn").is_displayed())
        row.refresh_from_db()
        account.refresh_from_db()
        self.assertEqual((row.description, row.raw_description, row.category), ("Owner corrected note", "UPI SAMPLE MERCHANT", "food"))
        self.assertEqual((row.transaction_fingerprint, row.transaction_identity), (fingerprint, identity))
        self.assertEqual(account.current_balance, Decimal("80.00"))
        upload = StatementUpload.objects.create(user=user, bank_account=account, file_name="synthetic.pdf")
        parsed = parsed_fixture(closing=15.005)
        parsed.transactions[0].transaction_date = row.transaction_date
        created, skipped = _import_statement_transactions(user=user, upload=upload, bank_account=account, parsed=parsed)
        self.assertEqual((len(created), skipped), (0, 1))
        payload = self.browser.execute_async_script("const done=arguments[0]; fetch('/api/expenses/').then(r=>r.json()).then(done);")
        rows = payload if isinstance(payload, list) else payload["results"]
        displayed = next(item for item in rows if item["id"] == row.pk)
        self.assertEqual(displayed["amount"], 2.68)
        self.assertEqual(displayed["closing_balance"], 10.01)
        self.capture("expense-money-identity")

    def test_expense_csv_download_contains_only_owner_values(self):
        import csv
        from io import StringIO
        from apps.expenses.models import Expense

        user = self.scenario["user"]
        row = Expense.objects.create(user=user, amount="2.68", closing_balance="0.00", merchant="=1+1", description="Owner export note")
        other = get_user_model().objects.create_user(username="csv-download-other")
        foreign = Expense.objects.create(user=other, amount="999.99", merchant="FOREIGN-CSV-ONLY")
        # Chrome can retain download-history handles until the class-owned browser quits.
        downloads = Path(self.enterClassContext(TemporaryDirectory(prefix="alfred-csv-download-")))
        self.browser.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(downloads)})
        self.addCleanup(self.browser.execute_cdp_cmd, "Page.setDownloadBehavior", {"behavior": "default"})
        self.login()
        self.browser.get(self.live_server_url + "/expenses/")
        self.memory_click("#expenseExportBtn")
        target = downloads / "alfred-expenses.csv"
        self.wait.until(lambda _: target.is_file() and not list(downloads.glob("*.crdownload")))
        content = target.read_text(encoding="utf-8")
        rows = list(csv.DictReader(StringIO(content)))
        self.assertEqual(len(rows), Expense.objects.filter(user=user).count())
        exported = next(item for item in rows if item["id"] == str(row.pk))
        self.assertEqual((exported["amount"], exported["closing_balance"], exported["merchant"]), ("2.68", "0.00", "'=1+1"))
        self.assertNotIn(str(foreign.pk), [item["id"] for item in rows])
        self.assertNotIn("FOREIGN-CSV-ONLY", content)
        self.capture("expense-csv-download")

    def test_financial_zip_download_contains_owner_registers_with_masked_numbers(self):
        import zipfile
        from apps.expenses.models import BankAccount

        user = self.scenario["user"]
        BankAccount.objects.create(user=user, bank_name="Zip Owner Bank", account_number="1111-2222-3333", current_balance="0.10")
        other = get_user_model().objects.create_user(username="zip-download-other")
        BankAccount.objects.create(user=other, bank_name="FOREIGN-ZIP-ONLY", account_number="9999")
        downloads = Path(self.enterClassContext(TemporaryDirectory(prefix="alfred-zip-download-")))
        self.browser.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(downloads)})
        self.addCleanup(self.browser.execute_cdp_cmd, "Page.setDownloadBehavior", {"behavior": "default"})
        self.login()
        self.browser.get(self.live_server_url + "/expenses/")
        self.memory_click("#financialExportBtn")
        target = downloads / "alfred-financial-data.zip"
        self.wait.until(lambda _: target.is_file() and not list(downloads.glob("*.crdownload")))
        with zipfile.ZipFile(target) as bundle:
            files = {name: bundle.read(name).decode("utf-8") for name in bundle.namelist()}
        self.assertEqual(set(files), {"bank-accounts.csv", "expenses.csv", "loans.csv", "investments.csv", "budgets.csv"})
        self.assertIn("Zip Owner Bank", files["bank-accounts.csv"])
        self.assertIn("****3333", files["bank-accounts.csv"])
        content = "".join(files.values())
        for private in ("1111-2222-3333", "FOREIGN-ZIP-ONLY"):
            self.assertNotIn(private, content)
        self.capture("financial-zip-download")

    def test_old_transactions_show_their_actual_reporting_month(self):
        Expense.objects.filter(user=self.scenario["user"]).update(transaction_date=month_start(-1))
        cache.clear()
        self.login()
        self.assertIn(month_start(-1).strftime("%B %Y"), self.text("dashboardPeriodNote"))
        self.assertNotIn("Current Month", self.text("dashboardSummaryCards"))
        self.capture("older-history-dashboard")

    def test_career_country_filters_preserve_remote_restrictions_and_unknown_locations(self):
        from selenium.webdriver.support.ui import Select
        from apps.career.models import CareerProfile
        from apps.career.services import job_intelligence
        from tests.test_career_location_acceptance import location_feed_results

        owner = self.scenario['user']
        CareerProfile.objects.create(user=owner, role='Developer', skills='Python', experience_years=3)
        profiles = list(CareerProfile.objects.order_by('pk').values())
        self.enterContext(patch.object(job_intelligence, '_live_job_feed_results', side_effect=location_feed_results))
        self.enterContext(patch.object(job_intelligence, 'suggest_openings',
            side_effect=lambda *a, **kw: type(job_intelligence).suggest_openings(job_intelligence, *a, **kw)))
        self.login()
        self.browser.get(self.live_server_url + '/career/')
        self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#careerOpenings > .mini-card')) == 8)
        # Cards read as empty text while they fade in, after the count above is already right.
        self.wait.until(lambda _: 'Location not specified' in self.text('careerOpenings'))
        self.assertIn('Remote work does not confirm country eligibility', self.browser.find_element(self.By.ID, 'careerRoot').text)
        def choose(filter_id, value):
            # A refresh rebuilds the options, so selecting retries instead of holding an old one.
            self.wait.until(lambda _: Select(self.browser.find_element(self.By.ID, filter_id)).select_by_value(value) or True)

        self.browser.execute_script("document.querySelector('#careerProfileForm [name=role]').value = 'Unsaved local draft';")

        choose('careerOpeningCountryFilter', 'India')
        self.wait.until(lambda _: '3 of 8' in self.text('careerOpeningsMeta'))
        self.assertNotIn('US only', self.text('careerOpenings'))
        self.assertNotIn('India / United States', self.text('careerOpenings'))
        self.assertEqual(self.browser.find_element(self.By.CSS_SELECTOR, '#careerProfileForm [name=role]').get_attribute('value'), 'Unsaved local draft')
        choose('careerOpeningStateFilter', 'Karnataka')
        self.wait.until(lambda _: '1 of 8' in self.text('careerOpeningsMeta'))
        self.wait.until(lambda _: 'Remote - Bengaluru, Karnataka, India' in self.text('careerOpenings'))

        choose('careerOpeningCountryFilter', 'United States')
        self.wait.until(lambda _: '2 of 8' in self.text('careerOpeningsMeta'))
        self.wait.until(lambda _: 'Remote (US only)' in self.text('careerOpenings'))
        self.assertNotIn('except United States', self.text('careerOpenings'))
        choose('careerOpeningCountryFilter', 'Remote')
        self.wait.until(lambda _: '5 of 8' in self.text('careerOpeningsMeta'))
        self.assertNotIn('Non-remote', self.text('careerOpenings'))
        self.browser.execute_script("""const fetch = window.fetch;
            window.fetch = (url, options) => fetch(url, options).then(response => {
                if (String(url).endsWith('/api/career/dashboard/?country=India')) {
                    return new Promise(resolve => {window.releaseCountryResponse = () => resolve(response);});
                }
                return response;
            }); window.restoreCountryFetch = () => {window.fetch = fetch;};""")
        choose('careerOpeningCountryFilter', 'India')
        self.wait.until(lambda _: self.browser.execute_script("return typeof window.releaseCountryResponse === 'function'"))
        choose('careerOpeningCountryFilter', 'United States')
        self.wait.until(lambda _: '2 of 8' in self.text('careerOpeningsMeta'))
        self.browser.execute_async_script("window.restoreCountryFetch(); window.releaseCountryResponse(); requestAnimationFrame(()=>requestAnimationFrame(arguments[arguments.length-1]));")
        self.assertIn('2 of 8', self.text('careerOpeningsMeta'))
        self.assertEqual(Select(self.browser.find_element(self.By.ID, 'careerOpeningCountryFilter')).first_selected_option.get_attribute('value'), 'United States')
        Select(self.browser.find_element(self.By.ID, 'careerOpeningCountryFilter')).select_by_value('India')
        self.wait.until(lambda _: '3 of 8' in self.text('careerOpeningsMeta'))
        self.assertEqual(profiles, list(CareerProfile.objects.order_by('pk').values()))
        self.browser.execute_script("document.getElementById('careerOpenings').scrollIntoView({block:'center',behavior:'instant'})")
        self.capture('career-country-restrictions-desktop')
        self.browser.execute_cdp_cmd('Emulation.setDeviceMetricsOverride', {'width':390,'height':900,'deviceScaleFactor':1,'mobile':True})
        self.wait.until(lambda _: self.browser.execute_script("return !document.querySelector('.page-load-shell.is-loading')"))
        self.assertLessEqual(self.browser.execute_script('return document.documentElement.scrollWidth'), 391)
        self.capture('career-country-restrictions-390px')

    def test_research_journal_saves_settles_and_recalls_a_lesson_without_touching_holdings(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from apps.investments.models import Investment, ResearchDecision
        owner, today = self.scenario['user'], timezone.localdate()
        ResearchDecision.objects.create(user=owner, instrument='SYNTH', rating='buy', thesis='Earlier call', lesson='Waited for results',
            decided_on=today - timedelta(days=60), review_on=today - timedelta(days=30), settled_on=today - timedelta(days=29),
            entry_price=Decimal('100'), exit_price=Decimal('90'))
        holdings = list(Investment.objects.filter(user=owner).values())
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Checked' in self.text('researchDecisionList'))
        self.memory_click('#researchPersonalNotes > summary')
        form = '#researchDecisionForm '
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=instrument]').send_keys('synth')
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=thesis]').click()  # change event loads lessons
        self.wait.until(lambda _: 'Waited for results' in self.text('researchLessons'))
        review = self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=review_on]')
        self.browser.execute_script("arguments[0].value = arguments[1]", review, today.isoformat())
        self.browser.execute_script("arguments[0].value = arguments[1]", self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=decided_on]'),
                                    (today - timedelta(days=10)).isoformat())
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=entry_price]').send_keys('50')
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=thesis]').send_keys('Synthetic thesis')
        self.memory_click(form + 'button[type=submit]')
        self.wait.until(lambda _: 'View saved' in self.text('researchFeedback'))
        created = ResearchDecision.objects.get(user=owner, thesis='Synthetic thesis')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, f'researchExit{created.pk}'))
        self.browser.find_element(self.By.ID, f'researchExit{created.pk}').send_keys('55')
        self.browser.find_element(self.By.ID, f'researchLesson{created.pk}').send_keys('Patience paid')
        self.memory_click(f'[data-research-settle="{created.pk}"]')
        self.wait.until(lambda _: '+10' in self.text(f'researchOutcome{created.pk}'))
        created.refresh_from_db()
        self.assertEqual((created.exit_price, created.lesson), (Decimal('55.0000'), 'Patience paid'))
        self.assertEqual(list(Investment.objects.filter(user=owner).values()), holdings)
        self.capture('investment-research-journal')

    def test_research_view_history_shows_versions_overdue_check_and_reopens(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from apps.investments.models import Investment, ResearchDecision
        owner, today = self.scenario['user'], timezone.localdate()
        Investment.objects.create(user=owner, asset_name='Synthetic Owned Co', invested_amount=Decimal('10.00'), current_value=Decimal('11.00'))
        ResearchDecision.objects.create(user=owner, instrument='Synthetic Owned Co', rating='buy', thesis='Synthetic first thesis',
            decided_on=today - timedelta(days=60), review_on=today + timedelta(days=30), entry_price=Decimal('100'))
        ResearchDecision.objects.create(user=get_user_model().objects.create_user(username='synthetic-research-history-other'),
            instrument='OTHER-OWNER-STOCK', rating='sell', thesis='foreign', decided_on=today, review_on=today + timedelta(days=1), entry_price=Decimal('1'))
        holdings = list(Investment.objects.filter(user=owner).values())
        self.login()
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Synthetic Owned Co' in self.text('researchHistory'))
        self.memory_click('#researchPersonalNotes > summary')
        form = '#researchDecisionForm '
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=instrument]').send_keys('synthetic owned  co')
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=thesis]').send_keys('Synthetic second thesis')
        self.browser.execute_script("arguments[0].value = arguments[1]", self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=decided_on]'),
                                    (today - timedelta(days=10)).isoformat())
        self.browser.execute_script("arguments[0].value = arguments[1]", self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=review_on]'),
                                    today.isoformat())
        from selenium.webdriver.support.ui import Select
        Select(self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=rating]')).select_by_value('sell')
        self.browser.find_element(self.By.CSS_SELECTOR, form + '[name=entry_price]').send_keys('80')
        self.memory_click(form + 'button[type=submit]')
        self.wait.until(lambda _: 'View saved' in self.text('researchFeedback'))
        self.browser.refresh()  # reopen: the history comes back from the server
        self.wait.until(lambda _: 'past its check date' in self.text('researchHistory'))
        history = self.text('researchHistory')
        self.assertIn('You own this · 2 views', history)
        self.assertNotIn('OTHER-OWNER', history)
        self.memory_click('[data-research-history="synthetic owned co"] summary')
        self.wait.until(lambda _: 'Synthetic first thesis' in self.text('researchHistory'))
        history = self.text('researchHistory')
        self.assertIn('(was Buy)', history)
        self.assertIn(f'replaced on {(today - timedelta(days=10)).isoformat()}, before you checked it', history)
        self.assertEqual(list(Investment.objects.filter(user=owner).values()), holdings)
        self.capture('investment-research-history')
        self.run_axe_light_dark('investment-research-history')

    def test_research_desk_suggests_with_charts_and_the_owner_only_accepts(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from apps.investments.models import Investment, ResearchDecision
        from apps.investments.services import research_desk
        from tests.test_research_packet import RISING, Y2, _fund, _prices
        shift = timezone.localdate() - timedelta(days=180) - Y2
        fund = {name: [(day + shift, amount, currency) for day, amount, currency in rows] for name, rows in _fund().items()}
        prices = _prices(RISING); end = int(timezone.now().timestamp())
        prices['timestamp'] = [end - (len(RISING) - 1 - i) * 86400 for i in range(len(RISING))]
        owner = self.scenario['user']
        research_desk.save_settings(owner, watch=[{'symbol': 'SYNTH.NS', 'name': 'Synthetic Co'}])
        holdings = list(Investment.objects.filter(user=owner).values())
        self.login()
        self.enterContext(patch('apps.investments.services.research_packet.fetch_fundamentals', return_value=fund))
        self.enterContext(patch('apps.investments.services.research_packet.fetch_prices', return_value=prices))
        self.enterContext(patch.object(research_desk, 'headlines', return_value=[]))
        self.enterContext(patch.object(research_desk, 'macro', return_value=[]))
        self.enterContext(patch.object(research_desk, 'benchmark', return_value=None))
        self.enterContext(patch('apps.investments.services.research_sources.prediction_markets', return_value=[
            {'text': 'Polymarket bettors price "Will Synthetic Co beat estimates?" at 60% for Yes (US$1,000 traded, resolves 2099-01-01). '
                     'Betting odds, not a forecast.', 'url': 'https://polymarket.com/event/synthetic-co'}]))
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Not researched yet' in self.text('researchDeskStatus'))
        self.memory_click('#researchDeskRun')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '[data-desk-card]'))
        self.assertEqual(self.text('researchDeskFeedback'), 'Rated 1 share(s).')
        card = self.browser.find_element(self.By.CSS_SELECTOR, '[data-desk-card]')
        self.assertIn('SYNTH.NS', card.text); self.assertIn('Buy a little', card.text)
        self.browser.execute_script("document.querySelector('[data-desk-details]').open = true")
        self.wait.until(lambda _: self.browser.execute_script(
            "return Object.values(Chart.instances).filter(c => c.canvas.closest('[data-desk-card]')).length") == 2)
        self.assertIn('Portfolio manager', card.text)
        self.assertIn('Not for you yet', card.text)  # the personal answer leads, not the general research call
        self.assertIn('Strongest reason against', card.text)
        self.assertIn('Betting markets (Polymarket; what bettors price, not a forecast, not scored)', card.text)
        self.assertIn('Fits you? Not now. Your bank balances cover about', card.text)  # the scenario's own records
        self.capture('research-desk-suggestion')
        self.memory_click('[data-desk-profile]')  # the owner answers the two questions only when asked
        self.assertTrue(self.browser.execute_script("return document.getElementById('researchDeskProfile').open && document.activeElement.id === 'researchDeskLoss'"))
        from selenium.webdriver.support.ui import Select
        Select(self.browser.find_element(self.By.ID, 'researchDeskLoss')).select_by_value('high')
        Select(self.browser.find_element(self.By.ID, 'researchDeskHorizon')).select_by_value('over_5')
        self.memory_click('#researchDeskProfileForm button[type=submit]')
        self.wait.until(lambda _: 'Answers saved' in self.text('researchDeskFeedback'))
        self.assertEqual(research_desk.desk_settings(owner)['profile'], {'loss': 'high', 'horizon': 'over_5'})
        self.assertEqual(Select(self.browser.find_element(self.By.ID, 'researchDeskLoss')).first_selected_option.get_attribute('value'), 'high')
        self.memory_click('#researchDeskMonitor')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'researchDeskMonitor').text == 'Resume daily research')
        self.assertIn('paused', self.text('researchDeskStatus'))
        self.assertFalse(research_desk.desk_settings(owner)['enabled'])
        self.memory_click('#researchDeskMonitor')
        self.wait.until(lambda _: self.browser.find_element(self.By.ID, 'researchDeskMonitor').text == 'Pause daily research')
        from apps.investments.services import research_backtest
        past = {'at': timezone.now().isoformat(), 'calls': 12, 'shares': 1, 'from': '2023-01-01', 'to': '2025-06-01', 'went_its_way_pct': '58',
                'by_rating': [{'rating': 'buy', 'label': 'Buy / Add more', 'calls': 12, 'average_move_pct': '3.1', 'average_vs_nifty_pct': '0.4',
                               'went_its_way_pct': '58'}], 'skipped': [], 'recent': [], 'limits': ['Overlapping calls are not independent.']}
        with patch.object(research_backtest, 'replay_all', return_value=past):
            self.memory_click('#researchDeskBacktestRun')
            self.wait.until(lambda _: 'Replayed 12 past call(s)' in self.text('researchDeskFeedback'))
        self.assertIn('Buy / Add more', self.text('researchDeskBacktest'))
        self.assertIn('58% went their way', self.text('researchDeskBacktest'))
        self.assertFalse(self.browser.find_element(self.By.ID, 'researchDeskIdeas').is_selected())  # ideas are opt-in
        self.browser.execute_script("document.getElementById('researchDeskIdeas').closest('details').open = true")
        self.memory_click('#researchDeskIdeas')
        self.wait.until(lambda _: 'each week' in self.text('researchDeskFeedback'))
        self.assertTrue(research_desk.desk_settings(owner)['discover'])
        Select(self.browser.find_element(self.By.ID, 'researchDeskRounds')).select_by_value('2')
        self.wait.until(lambda _: 'New debates now run 2 bull and bear rounds.' in self.text('researchDeskFeedback'))
        self.assertEqual(research_desk.desk_settings(owner)['debate_rounds'], 2)
        self.assertTrue(self.browser.find_element(self.By.ID, 'researchDeskReport').get_attribute('href').endswith('/investments/research-report/'))
        self.browser.set_window_size(390, 900)
        try:
            self.assertTrue(self.browser.execute_script("return document.documentElement.scrollWidth <= innerWidth + 1"))
            self.capture('research-desk-phone')
        finally:
            self.browser.set_window_size(1440, 1200)
        self.run_axe_light_dark('research-desk')
        self.memory_click('[data-desk-accept]')
        self.wait.until(lambda _: 'SYNTH.NS' in self.text('researchDecisionList') and 'No open suggestions' in self.text('researchDeskList'))
        decision = ResearchDecision.objects.get(user=owner)
        self.assertEqual((decision.instrument, decision.review_on - decision.decided_on), ('SYNTH.NS', timedelta(days=91)))
        self.assertEqual(list(Investment.objects.filter(user=owner).values()), holdings)  # accepting never trades

    def test_research_packet_shows_dated_case_for_and_against_without_writing(self):
        from unittest.mock import patch
        from apps.investments.models import Investment, ResearchDecision
        from tests.test_research_packet import GOOD, RISING, FakeReasoner, _fund, _prices
        from datetime import timedelta
        from django.utils import timezone
        from tests.test_research_packet import Y2
        shift=timezone.localdate()-timedelta(days=180)-Y2
        fresh_fund={name:[(day+shift,amount,currency) for day,amount,currency in rows] for name,rows in _fund(currency='USD').items()}
        fresh_prices=_prices(RISING)
        end=int(timezone.now().timestamp())
        fresh_prices['timestamp']=[end-(len(RISING)-1-i)*86400 for i in range(len(RISING))]
        owner = self.scenario['user']
        holdings, calls = list(Investment.objects.filter(user=owner).values()), ResearchDecision.objects.count()
        self.login()
        reasoner = FakeReasoner(GOOD)
        matches = [{'symbol': 'SYNTH.NS', 'name': 'Synthetic Co', 'exchange': 'NSE'}]
        with patch('apps.investments.services.research_packet.fetch_fundamentals', return_value=fresh_fund),                 patch('apps.investments.services.research_packet.fetch_prices', return_value=fresh_prices), \
                patch('apps.investments.services.research_packet.find_symbols', return_value=matches) as find, \
                patch('apps.investments.services.research_challenge.local_reasoner', return_value=reasoner):
            self.browser.get(self.live_server_url + '/investments/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'researchPacketSymbol'))
            self.browser.find_element(self.By.ID, 'researchPacketSymbol').send_keys('Synthetic Co')  # a newcomer types the name
            self.memory_click('#researchPacketForm button[type=submit]')
            self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, '#researchSymbolMatches [data-symbol="SYNTH.NS"]'))
            self.memory_click('#researchSymbolMatches [data-symbol="SYNTH.NS"]')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'researchPacketResult'))
            self.memory_click('#researchChallengeButton')  # default: the whole team, one role after another
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#researchChallengeResult [data-research-role]')) == 3)
        self.assertEqual(find.call_args.args[0], 'Synthetic Co')
        self.assertIn('Looks healthy', self.text('researchBeginner'))
        self.assertIn('financial advice', self.text('researchBeginner'))
        self.assertEqual([p['task'].split(' reviewing')[0] for p in reasoner.payloads],
                         ['Act as an independent advocate', 'Act as an independent sceptic', 'Act as an independent risk manager'])
        self.assertIn('Revenue grew 20.0%', self.text('researchPacketBull'))
        self.assertIn('does not convert', self.text('researchPacketValuation'))
        self.assertIn('acquisition rather than demand', self.text('researchChallenge'))
        self.assertIn('3 reply item(s) were dropped', self.text('researchChallenge'))
        # Step 2 starts from the looked-up stock, so a beginner only adds a view and a reason
        values = self.browser.execute_script("const f = document.getElementById('researchDecisionForm'); return [f.instrument.value, f.entry_price.value, f.review_on.value > f.decided_on.value]")
        self.assertEqual(values, ['SYNTH.NS', '224.5', True])
        self.assertEqual((list(Investment.objects.filter(user=owner).values()), ResearchDecision.objects.count()), (holdings, calls))
        self.capture('investment-research-packet')

    def test_personal_challenger_needs_consent_and_keeps_the_owners_view_out_of_the_public_analyst(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from apps.investments.models import Investment, ResearchDecision
        from tests.test_research_packet import GOOD, RISING, FakeReasoner, _fund, _prices
        owner, today = self.scenario['user'], timezone.localdate()
        thesis = 'Margins keep rising <img src=x onerror="window.viewInjected=true">'
        ResearchDecision.objects.create(user=owner, instrument='SYNTH.NS', rating='buy', thesis=thesis, decided_on=today - timedelta(days=40),
                                        review_on=today + timedelta(days=200), entry_price=200)
        holdings, calls = list(Investment.objects.filter(user=owner).values()), ResearchDecision.objects.count()
        personal = FakeReasoner('{"objections":[{"point":"V","why":"Rising margins need pricing power the evidence does not show."}],'
                                '"overlooked":["Whether you need this money soon"]}')
        analyst = FakeReasoner(GOOD)
        self.login()
        with patch('apps.investments.services.research_packet.fetch_fundamentals', return_value=_fund()), \
                patch('apps.investments.services.research_packet.fetch_prices', return_value=_prices(RISING)), \
                patch('apps.investments.services.research_challenge.local_reasoner', side_effect=[analyst] * 3 + [personal]):
            self.browser.get(self.live_server_url + '/investments/')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'researchPacketSymbol'))
            self.browser.find_element(self.By.ID, 'researchPacketSymbol').send_keys('synth.ns')
            self.memory_click('#researchPacketForm button[type=submit]')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'researchPacketResult'))
            self.memory_click('#researchPersonalButton')
            self.wait.until(lambda _: 'Tick that ALFRED may use' in self.text('researchPersonalResult'))
            self.memory_click('#researchChallengeButton')
            self.wait.until(lambda _: len(self.browser.find_elements(self.By.CSS_SELECTOR, '#researchChallengeResult [data-research-role]')) == 3)
            self.memory_click('#researchPersonalConsent')
            self.memory_click('#researchPersonalButton')
            self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'researchPersonalChallenge'))
        result = self.text('researchPersonalChallenge')
        self.assertIn(f'Your buy view of {(today - timedelta(days=40)).isoformat()}', result)
        self.assertIn('pricing power', result)
        self.assertIn('did not leave this computer', result)
        self.assertNotIn('Margins keep rising', str(analyst.payloads))  # the public analyst never saw the owner's view
        self.assertEqual(personal.payloads[0]['owner_view_notes'], thesis)
        self.assertFalse(self.browser.execute_script('return Boolean(window.viewInjected)'))
        self.assertEqual((list(Investment.objects.filter(user=owner).values()), ResearchDecision.objects.count()), (holdings, calls))
        self.run_axe_light_dark('investment-personal-challenger')

    def test_fund_look_through_reads_uploaded_portfolio_files_without_saving(self):
        from selenium.webdriver.support.ui import Select
        from apps.investments.models import Investment, InvestmentImportDocument
        from tests.test_fund_look_through import ALPHA, BETA_CSV, xlsx
        owner = self.scenario['user']
        alpha = Investment.objects.create(user=owner, asset_type='mutual_fund', asset_name='Synthetic Alpha holding', current_value='100000.00', currency='INR')
        beta = Investment.objects.create(user=owner, asset_type='mutual_fund', asset_name='Synthetic Beta holding', current_value='50000.00', currency='INR')
        folder = Path(self.enterContext(TemporaryDirectory(prefix='alfred-look-through-browser-')))
        (folder / 'alpha.xlsx').write_bytes(xlsx(ALPHA))
        (folder / 'beta.csv').write_bytes(BETA_CSV.replace(b'Synthetic Power Ltd', b'<img src=x onerror="window.fundInjected=true">'))
        before = (list(Investment.objects.filter(user=owner).values()), InvestmentImportDocument.objects.count())
        self.login(); self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Synthetic Beta holding' in self.text('lookThroughRows'))
        Select(self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(1) select')).select_by_value(str(alpha.pk))
        self.memory_click('#lookThroughSubmit')
        self.wait.until(lambda _: 'Choose both a holding and its file' in self.text('lookThroughStatus'))
        self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(1) input[type=file]').send_keys(str(folder / 'alpha.xlsx'))
        self.memory_click('#lookThroughAdd')
        Select(self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(2) select')).select_by_value(str(beta.pk))
        self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(2) input[type=file]').send_keys(str(folder / 'beta.csv'))
        self.memory_click('#lookThroughSubmit')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'lookThroughCompanies'))
        result = self.text('lookThroughResult')
        self.assertIn('1 companies in common, 25.00% overlap', result)
        self.assertIn('Synthetic Bank Ltd', result)
        self.assertIn('35.00%', result)
        self.assertIn('31 Aug 2026', result)
        self.assertIn('Nothing was saved', self.text('lookThroughStatus'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.fundInjected)'))
        self.assertEqual((list(Investment.objects.filter(user=owner).values()), InvestmentImportDocument.objects.count()), before)
        self.run_axe_light_dark('investment-fund-look-through')

    def test_fund_look_through_saves_reuses_and_removes_parsed_portfolios(self):
        from selenium.webdriver.support.ui import Select
        from apps.investments.models import FundPortfolioSnapshot, Investment
        from tests.test_fund_look_through import BETA_CSV
        owner = self.scenario['user']
        beta = Investment.objects.create(user=owner, asset_type='mutual_fund', asset_name='Synthetic Beta holding', current_value='50000.00', currency='INR')
        folder = Path(self.enterContext(TemporaryDirectory(prefix='alfred-look-through-saved-browser-')))
        # The scheme line is shown again from the saved rows, so it must stay text there too.
        (folder / 'beta.csv').write_bytes(BETA_CSV.replace(b'Synthetic Beta Large Cap Fund', b'<img src=x onerror="window.fundInjected=true"> Fund'))
        holdings = list(Investment.objects.filter(user=owner).values())
        self.login(); self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Synthetic Beta holding' in self.text('lookThroughRows'))
        self.assert_hidden(self.By.ID, 'lookThroughSavedBlock')
        Select(self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(1) select')).select_by_value(str(beta.pk))
        self.browser.find_element(self.By.CSS_SELECTOR, '#lookThroughRows fieldset:nth-child(1) input[type=file]').send_keys(str(folder / 'beta.csv'))
        self.memory_click('#lookThroughSave')
        self.memory_click('#lookThroughSubmit')
        self.wait.until(lambda _: 'Saved 1 portfolio(s)' in self.text('lookThroughStatus'))
        snapshot = FundPortfolioSnapshot.objects.get(user=owner, investment=beta)
        self.assertEqual(len(snapshot.securities), 2)
        self.browser.get(self.live_server_url + '/investments/')
        self.wait.until(lambda _: 'Synthetic Beta holding' in self.text('lookThroughSaved'))
        self.assertIn('portfolio of 2026-08-31', self.text('lookThroughSaved'))
        self.memory_click('#lookThroughSavedSubmit')
        self.wait.until(lambda _: 'Tick at least one saved portfolio' in self.text('lookThroughStatus'))
        self.memory_click(f'#lookThroughSaved{snapshot.pk}')
        self.memory_click('#lookThroughSavedSubmit')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, 'lookThroughCompanies'))
        self.assertIn('Used 1 saved portfolio(s)', self.text('lookThroughStatus'))
        self.assertIn('Synthetic Power Ltd', self.text('lookThroughResult'))
        self.assertFalse(self.browser.execute_script('return Boolean(window.fundInjected)'))
        self.run_axe_light_dark('investment-fund-look-through-saved')
        self.browser.execute_script('window.confirm = () => true')
        self.memory_click(f'[data-remove-portfolio="{snapshot.pk}"]')
        self.wait.until(lambda _: 'Saved portfolio removed' in self.text('lookThroughStatus'))
        self.wait.until(lambda _: not self.browser.find_element(self.By.ID, 'lookThroughSavedBlock').is_displayed())
        self.assertFalse(FundPortfolioSnapshot.objects.exists())
        self.assertEqual(list(Investment.objects.filter(user=owner).values()), holdings)

    def test_loan_prepayment_what_if_reports_savings_and_cash_left_without_writing(self):
        from decimal import Decimal
        from django.utils import timezone
        from apps.loans.models import Loan
        loan = Loan.objects.create(user=self.scenario['user'], lender='Synthetic Bank', principal=Decimal('100000.00'),
            remaining_balance=Decimal('100000.00'), emi=Decimal('8884.88'), interest_rate=12, tenure_months=12, start_date=timezone.localdate())
        before = Loan.objects.values().get(pk=loan.pk)
        self.login()
        self.browser.get(self.live_server_url + '/loans/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.CSS_SELECTOR, f'#loanPrepaymentLoan option[value="{loan.pk}"]'))
        from selenium.webdriver.support.ui import Select
        Select(self.browser.find_element(self.By.ID, 'loanPrepaymentLoan')).select_by_value(str(loan.pk))
        self.browser.find_element(self.By.ID, 'loanPrepaymentAmount').send_keys('50000')
        self.browser.find_element(self.By.ID, 'loanPrepaymentReturn').send_keys('0')
        self.memory_click('#loanPrepaymentForm button[type=submit]')
        self.wait.until(lambda _: 'Saves' in self.text('loanPrepaymentResult'))
        self.assertIn('Prepaying comes out ahead', self.text('loanPrepaymentCompare'))
        self.assertTrue(self.text('loanPrepaymentLiquidity'))
        self.assertEqual(Loan.objects.values().get(pk=loan.pk), before)
        self.capture('loan-prepayment-what-if')

    def test_savings_goal_plan_shows_the_yearly_return_needed(self):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from apps.budgets.models import SavingsGoal
        goal = SavingsGoal.objects.create(user=self.scenario['user'], name='Synthetic plan goal', target_amount=Decimal('110000.00'),
            saved_amount=Decimal('100000.00'), target_date=timezone.localdate() + timedelta(days=400))
        self.login()
        self.browser.get(self.live_server_url + '/budgets/')
        self.wait.until(lambda _: self.browser.find_elements(self.By.ID, f'savingsGoalPlanAmount{goal.pk}'))
        self.browser.find_element(self.By.ID, f'savingsGoalPlanAmount{goal.pk}').send_keys('0')
        self.memory_click(f'[data-goal-plan="{goal.pk}"]')
        self.wait.until(lambda _: '%' in self.text(f'savingsGoalPlanResult{goal.pk}'))
        self.capture('savings-goal-required-return')
        self.memory_click(f'[data-goal-invest="{goal.pk}"]')  # INV-06: the scenario's holdings grown to the goal's date
        self.wait.until(lambda _: 'investments could be about' in self.text(f'savingsGoalInvestResult{goal.pk}'))
        self.capture('savings-goal-investments-by-then')
