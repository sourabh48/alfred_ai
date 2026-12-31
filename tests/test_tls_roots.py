"""The secure connection accepts a site whose root Windows also holds as an old cross-signed copy, and still refuses a stranger."""
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.test import SimpleTestCase

from alfred_ai.services import public_http

HOST = "synthetic.example"


def certificate(subject, key, issuer, issuer_key, *, ca):
    name = lambda text: x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])
    now = datetime.now(timezone.utc)
    built = (x509.CertificateBuilder().subject_name(name(subject)).issuer_name(name(issuer)).public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=30)).add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False))
    if not ca:
        built = built.add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
    return built.sign(issuer_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode()


class TrustedRootsTests(SimpleTestCase):
    def shake(self, trusted, leaf, leaf_key, host=HOST):
        client = public_http._tls_context()
        for pem in trusted:
            client.load_verify_locations(cadata=pem)
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        with TemporaryDirectory() as folder:
            file = Path(folder) / "site.pem"
            file.write_text(leaf + leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())
            server.load_cert_chain(file)
        to_client, to_server = ssl.MemoryBIO(), ssl.MemoryBIO()
        ends = [client.wrap_bio(to_client, to_server, server_hostname=host), server.wrap_bio(to_server, to_client, server_side=True)]
        for _ in range(4):
            for end in ends:
                try:
                    end.do_handshake()
                except ssl.SSLWantReadError:
                    pass
        return ends[0].version()

    def test_a_cross_signed_root_is_enough_and_a_stranger_or_wrong_name_is_refused(self):
        old, root, site = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
        leaf = certificate(HOST, site, "Synthetic Root", root, ca=False)
        cross = certificate("Synthetic Root", root, "Synthetic Old Root", old, ca=True)  # its issuer is not on this PC
        self.assertTrue(self.shake([cross], leaf, site))
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.shake([], leaf, site)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.shake([cross], leaf, site, host="other.example")
