"""Home-network HTTPS with a local certificate (owner choice 2026-12-03): synthetic data folder, loopback only."""
import datetime
import http.client
import json
import os
import socket
import ssl
import threading
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cryptography import x509
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from alfred_ai.services import local_tls


def echo(environ, start_response):
    body = json.dumps({"scheme": environ["wsgi.url_scheme"], "remote": environ["REMOTE_ADDR"],
                       "body": environ["wsgi.input"].read(int(environ.get("CONTENT_LENGTH") or 0)).decode()}).encode()
    start_response("200 OK", [("Content-Type", "application/json")])
    return [body]


class LocalTLSTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = patch.dict(os.environ, {"ALFRED_DATA_DIR": self.folder.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        lan = patch("alfred_ai.services.local_tls.lan_addresses", return_value=["192.168.1.20"])
        lan.start()
        self.addCleanup(lan.stop)

    def test_root_and_server_certificates_are_limited_to_the_home_network(self):
        found = local_tls.ensure()
        root = x509.load_pem_x509_certificate(found["root"].read_bytes())
        cert = x509.load_pem_x509_certificate(found["cert"].read_bytes())
        constraints = root.extensions.get_extension_for_class(x509.NameConstraints)
        self.assertTrue(constraints.critical)
        self.assertIn(x509.DNSName("local"), constraints.value.permitted_subtrees)
        self.assertNotIn(x509.IPAddress(__import__("ipaddress").ip_network("0.0.0.0/0")), constraints.value.permitted_subtrees)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertIn("192.168.1.20", [str(ip) for ip in san.get_values_for_type(x509.IPAddress)])
        self.assertIn("localhost", san.get_values_for_type(x509.DNSName))
        self.assertLessEqual(cert.not_valid_after_utc - cert.not_valid_before_utc, datetime.timedelta(days=398))
        self.assertEqual(cert.issuer, root.subject)
        self.assertIn(b"ENCRYPTED PRIVATE KEY", found["key"].read_bytes())
        self.assertIn(b"ENCRYPTED PRIVATE KEY", (found["root"].parent / "root.key").read_bytes())
        self.assertNotIn(found["password"], (found["root"].parent / "state.json").read_text())

    def test_reuses_the_root_renews_the_server_certificate_when_the_address_changes(self):
        first = local_tls.ensure()
        root, cert = first["root"].read_bytes(), first["cert"].read_bytes()
        self.assertEqual(local_tls.ensure()["cert"].read_bytes(), cert)
        with patch("alfred_ai.services.local_tls.lan_addresses", return_value=["10.0.0.7"]):
            moved = local_tls.ensure()
        self.assertEqual(moved["root"].read_bytes(), root)
        self.assertNotEqual(moved["cert"].read_bytes(), cert)

    def test_unreadable_password_makes_a_new_root(self):
        root = local_tls.ensure()["root"].read_bytes()
        state = local_tls._folder() / "state.json"
        state.write_text(json.dumps({"password": "enc$broken"}))
        self.assertNotEqual(local_tls.ensure()["root"].read_bytes(), root)

    def serve(self, application=echo):
        server = local_tls.create_https_server(application, 0, host="127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        context = ssl.create_default_context(cafile=str(local_tls._folder() / "root.crt"))
        return server.server_address[1], context

    def test_https_server_verifies_with_the_root_and_tells_the_app_it_is_secure(self):
        port, context = self.serve()
        connection = http.client.HTTPSConnection("localhost", port, context=context, timeout=10)
        connection.request("POST", "/", body=b"hello", headers={"Content-Type": "text/plain"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read()), {"scheme": "https", "remote": "127.0.0.1", "body": "hello"})

    def test_untrusted_clients_and_oversized_requests_are_refused(self):
        port, context = self.serve()
        with self.assertRaises(ssl.SSLCertVerificationError):
            plain = http.client.HTTPSConnection("localhost", port, context=ssl.create_default_context(), timeout=10)
            plain.request("GET", "/")
        server = local_tls.HomeHTTPSServer.__new__(local_tls.HomeHTTPSServer)
        self.assertFalse(server.verify_request(None, ("8.8.8.8", 5000)))
        self.assertFalse(server.verify_request(None, ("169.254.1.1", 5000)))
        self.assertTrue(server.verify_request(None, ("192.168.1.30", 5000)))
        connection = http.client.HTTPSConnection("localhost", port, context=context, timeout=10)
        connection.putrequest("POST", "/")
        connection.putheader("Content-Length", str(10 ** 12))
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 413)

    def test_a_busy_port_moves_to_the_next(self):
        with socket.socket() as taken:
            taken.bind(("0.0.0.0", 0))
            taken.listen(1)
            busy = taken.getsockname()[1]
            with patch.object(local_tls, "FIRST_PORT", busy):
                server = local_tls.start(echo)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(local_tls.running_port(), server.server_address[1])
        self.assertNotEqual(server.server_address[1], busy)


class CertificateDownloadTests(TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = patch.dict(os.environ, {"ALFRED_DATA_DIR": self.folder.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_root_download_only_when_home_network_access_is_on(self):
        with override_settings(ALFRED_LAN_ACCESS=False):
            self.assertEqual(self.client.get("/lan-certificate.crt").status_code, 404)
        with override_settings(ALFRED_LAN_ACCESS=True):
            self.assertEqual(self.client.get("/lan-certificate.crt").status_code, 404)  # not made yet
            local_tls.ensure()
            response = self.client.get("/lan-certificate.crt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/x-x509-ca-cert")
        self.assertTrue(x509.load_der_x509_certificate(response.content).extensions.get_extension_for_class(x509.BasicConstraints).value.ca)

    def test_settings_show_phone_steps_and_the_fingerprint_once_https_runs(self):
        from apps.users.models import EmailIdentity
        user = get_user_model().objects.create_user("tls-owner", password="unused-synthetic")
        EmailIdentity.objects.create(user=user, provider="google", email="tls-owner@example.test", subject="tls-1")
        self.client.force_login(user)
        der = local_tls.ensure() and local_tls.root_certificate()
        with override_settings(ALFRED_LAN_ACCESS=True), \
                patch("alfred_ai.services.native_web.phone_address", return_value="192.168.1.20"), \
                patch.dict(local_tls._running, {"port": 8443}):
            page = self.client.get("/settings/").content.decode()
        self.assertIn("https://192.168.1.20:8443/", page)
        self.assertIn("/lan-certificate.crt", page)
        self.assertIn(local_tls.fingerprint(der), page)


class HomeHttpsTests(TestCase):
    """Audit 2026-12-22 (S2): a phone set up for HTTPS could still send its year-long session over plain http."""
    def setUp(self):
        self.enterContext(override_settings(ALLOWED_HOSTS=["192.168.1.20", "localhost"]))
        self.enterContext(patch.dict(local_tls._running, {"port": 8443}))

    def test_a_phone_that_used_https_never_goes_back_to_http(self):
        phone = {"HTTP_HOST": "192.168.1.20:8443", "SERVER_PORT": "8443"}
        page = self.client.get("/login/", secure=True, **phone)
        self.assertTrue(page.cookies["csrftoken"]["secure"])
        plain = {"HTTP_HOST": "192.168.1.20:8000", "SERVER_PORT": "8000"}
        self.assertEqual(self.client.get("/login/?next=/budgets/", **plain)["Location"], "https://192.168.1.20:8443/login/?next=/budgets/")
        self.assertNotIn("https://", self.client.get("/lan-certificate.crt", **plain).get("Location", ""))

    def test_a_phone_without_the_certificate_and_this_pc_keep_http(self):
        self.assertEqual(self.client.get("/login/", HTTP_HOST="192.168.1.20:8000", SERVER_PORT="8000").status_code, 200)
        page = self.client.get("/login/", secure=True, HTTP_HOST="localhost:8443", SERVER_PORT="8443")
        self.assertNotIn("alfred_https", page.cookies)
        self.assertFalse(page.cookies["csrftoken"]["secure"])
