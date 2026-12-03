import ipaddress
from datetime import date
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.test import TestCase

from alfred_ai.services.public_http import PublicHTTPError, PublicResponse
from apps.integrations.models import VerifiedExternalInsight
from apps.integrations.services.verified_intelligence import VerifiedIntelligenceService
from apps.investments.services.portfolio_intelligence import PortfolioIntelligenceService


class RemainingPublicHTTPTests(TestCase):
    def setUp(self):
        cache.clear()
        self.verified = VerifiedIntelligenceService()
        self.portfolio = PortfolioIntelligenceService()
        legacy = patch('requests.get', side_effect=RuntimeError('Legacy direct HTTP is forbidden in this regression'))
        legacy.start()
        self.addCleanup(legacy.stop)

    def test_every_remaining_fetch_adapter_uses_shared_transport(self):
        calls = [
            lambda: self.verified._fetch_world_bank('https://example.org/indicator', 'Indicator'),
            lambda: self.verified._fetch_yahoo_chart('TEST', '1mo', '1d'),
            # Travel geocoding and weather go through the budgeted travel providers (tests/test_travel_providers.py).
            lambda: self.verified._fetch_google_news('https://example.org/feed', 'Synthetic query'),
            lambda: self.verified._fetch_remotive_jobs('Synthetic role'),
            lambda: self.verified._fetch_arbeitnow_jobs('Synthetic role'),
            lambda: self.verified._fetch_remoteok_jobs('Synthetic role'),
            self.portfolio._get_amfi_latest_nav_report,
            lambda: self.portfolio._get_amfi_history_report(days=60),
        ]
        with patch('alfred_ai.services.public_http.request', return_value=PublicResponse(b'{}', 'application/json')) as fetch:
            for call in calls:
                with self.subTest(adapter=call):
                    fetch.reset_mock()
                    try:
                        call()
                    except (ValueError, TypeError, KeyError, RuntimeError):
                        pass  # Empty synthetic responses need not contain provider business fields.
                    self.assertTrue(fetch.called)
                    self.assertEqual(fetch.call_args.args[0], 'GET')

    def test_dynamic_feed_private_destination_never_opens_connection(self):
        with patch('alfred_ai.services.public_http._resolve_host_ips', return_value=[ipaddress.ip_address('127.0.0.1')]), patch('alfred_ai.services.public_http.urllib3.HTTPSConnectionPool') as pool:
            with self.assertRaisesRegex(PublicHTTPError, '^unsafe_url$'):
                self.verified._fetch_google_news('https://attacker.example/feed', 'Synthetic')
            pool.assert_not_called()

    def test_amfi_redirect_is_blocked_and_failure_is_safe(self):
        response = Mock(status=302, headers={'Location': 'http://169.254.169.254/secret'})
        pool = Mock()
        pool.urlopen.return_value = response
        with patch('alfred_ai.services.public_http._resolve_host_ips', return_value=[ipaddress.ip_address('93.184.215.14')]), patch('alfred_ai.services.public_http.urllib3.HTTPSConnectionPool', return_value=pool):
            result = self.portfolio._get_amfi_latest_nav_report()
        self.assertEqual(result['items'], [])
        self.assertNotIn('169.254', str(result))
        response.read.assert_not_called()
        self.assertEqual(pool.urlopen.call_count, 1)
        self.assertFalse(pool.urlopen.call_args.kwargs['redirect'])

    def test_amfi_stream_cap_applies_without_content_length(self):
        response = Mock(status=200, headers={'Content-Type': 'text/plain'})
        response.read.side_effect = [b'x' * 65536] * 123
        pool = Mock()
        pool.urlopen.return_value = response
        with patch('alfred_ai.services.public_http._resolve_host_ips', return_value=[ipaddress.ip_address('93.184.215.14')]), patch('alfred_ai.services.public_http.urllib3.HTTPSConnectionPool', return_value=pool):
            result = self.portfolio._get_amfi_latest_nav_report()
        self.assertEqual(result['items'], [])
        self.assertLessEqual(response.read.call_count, 123)
        response.close.assert_called_once()

    def test_provider_exception_is_not_persisted_or_returned(self):
        marker = r'F:\private\source secret-token synthetic-account-123'
        with patch('alfred_ai.services.public_http.request', side_effect=RuntimeError(marker)), self.assertLogs('apps.integrations.services.verified_intelligence', level='ERROR') as logs:
            result = self.verified.world_bank_indicator('SYNTHETIC', 'Synthetic indicator', force=True)
        record = VerifiedExternalInsight.objects.get(cache_key='world-bank:SYNTHETIC')
        self.assertNotIn(marker, str(result))
        self.assertNotIn(marker, str(record.payload) + record.notes + record.last_refresh_error)
        self.assertNotIn(marker, '\n'.join(logs.output))
        self.assertTrue(record.payload['error_id'])

    def test_unused_news_scraper_stays_removed(self):
        # INV-04 removed it; it sent a browser User-Agent and its output was never shown.
        self.assertFalse(hasattr(self.portfolio, '_scrape_trending_sectors'))


class PublicTLSRootsTests(__import__("unittest").TestCase):
    def test_mozilla_roots_are_trusted_alongside_windows_so_apple_push_verifies(self):
        from alfred_ai.services.public_http import _tls_context
        context = _tls_context()
        subjects = {dict(item[0] for item in cert["subject"]).get("commonName") for cert in context.get_ca_certs()}
        self.assertIn("COMODO ECC Certification Authority", subjects)  # web.push.apple.com's root (2026-12-04)
        self.assertEqual(context.verify_mode, __import__("ssl").CERT_REQUIRED)
        self.assertTrue(context.check_hostname)


class StatusOnlyAnswerTests(__import__("unittest").TestCase):
    """Web push (2026-12-04): a push service's 201 reply type varies and its body is never read, so the caller judges only
    the status; the size cap and the status list still apply."""
    def setUp(self):
        from ipaddress import ip_address
        from unittest.mock import Mock, patch
        dns = patch("alfred_ai.services.public_http._resolve_host_ips", return_value=[ip_address("17.188.128.1")])
        dns.start(); self.addCleanup(dns.stop)
        pool = patch("alfred_ai.services.public_http.urllib3.HTTPSConnectionPool"); self.addCleanup(pool.stop)
        self.response = Mock(status=201, headers={"Content-Type": "text/html; charset=UTF-8"})
        self.response.read.side_effect = [b"", b""]
        pool.start().return_value.urlopen.return_value = self.response

    def test_any_reply_type_is_accepted_only_when_the_caller_says_so(self):
        from alfred_ai.services.public_http import PublicHTTPError, request
        send = lambda **extra: request("POST", "https://web.push.apple.com/synthetic", data=b"x", accepted_statuses=(201,), max_bytes=10, **extra)
        self.assertEqual(send(content_types=None).status, 201)
        with self.assertRaisesRegex(PublicHTTPError, "unexpected_content_type"):
            send(content_types=("application/json",))
        self.response.headers = {"Content-Type": "text/html", "Content-Length": "11"}
        with self.assertRaisesRegex(PublicHTTPError, "response_too_large"):
            send(content_types=None)
        self.response.status = 400
        with self.assertRaises(PublicHTTPError):
            send(content_types=None)
