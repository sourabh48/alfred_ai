"""Home-network HTTPS for phones (owner choice 2026-12-03: a local certificate).

Phone browsers allow service workers, Web Push and app install only on a secure address. Waitress cannot do TLS, so
when home Wi-Fi access is on, a second small server answers HTTPS on the home network with the same application.

- ALFRED makes its own root certificate once ("ALFRED home network"), limited by name constraints to home-network
  addresses and .local names, so even a stolen copy could not vouch for a public website.
- A server certificate for this PC's home addresses, <name>.local and localhost, valid 397 days, renewed automatically
  30 days before it ends or when the PC's address changes.
- Private keys are stored encrypted (a random password, itself encrypted like other ALFRED tokens). If that password
  cannot be read any more, a new root is made and phones need the new one.
- The phone installs the root from Settings; nothing here touches Windows' own certificate store.
"""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import json
import os
import secrets
import socket
import socketserver
import ssl
import threading
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.conf import settings

from .native_web import HOME_NETWORKS, home_network_client, lan_addresses, private_clients_only

DAYS, RENEW_DAYS, ROOT_YEARS = 397, 30, 10
FIRST_PORT = 8443
_lock = threading.Lock()
_running = {"port": None}


def _folder() -> Path:
    return Path(os.environ.get("ALFRED_DATA_DIR") or settings.BASE_DIR) / "artifacts" / "local-tls"


def names() -> list[str]:
    host = socket.gethostname().lower()
    return sorted({*lan_addresses(), "127.0.0.1", f"{host}.local", "localhost"})


def _san(entries):
    out = []
    for entry in entries:
        try:
            out.append(x509.IPAddress(ipaddress.ip_address(entry)))
        except ValueError:
            out.append(x509.DNSName(entry))
    return x509.SubjectAlternativeName(out)


def _builder(subject, issuer, public, days, now):
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(public)
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=days))
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False))


def _make_root(now):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"ALFRED home network ({socket.gethostname()})")])
    permitted = [x509.IPAddress(network) for network in (*HOME_NETWORKS[:3], ipaddress.ip_network("127.0.0.0/8"))]
    cert = (_builder(name, name, key.public_key(), ROOT_YEARS * 365, now)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.NameConstraints(permitted_subtrees=[*permitted, x509.DNSName("local"), x509.DNSName("localhost")],
                                                excluded_subtrees=None), critical=True)
            .sign(key, hashes.SHA256()))
    return cert, key


def _make_server(root, root_key, entries, now):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{socket.gethostname().lower()}.local")])
    cert = (_builder(name, root.subject, key.public_key(), DAYS, now)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=False, crl_sign=False, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(_san(entries), critical=False)
            .sign(root_key, hashes.SHA256()))
    return cert, key


def _write(path: Path, data: bytes) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(data)
    temporary.replace(path)


def _key_pem(key, password: str) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.BestAvailableEncryption(password.encode()))


def ensure() -> dict:
    """The current root and server certificate, made or renewed as needed. Returns their paths and key password."""
    from alfred_private_storage import private_directory
    from apps.integrations.models import _decrypt_token, _encrypt_token

    folder = _folder()
    private_directory(folder)
    files = {part: folder / name for part, name in
             (("root", "root.crt"), ("root_key", "root.key"), ("cert", "server.crt"), ("key", "server.key"), ("state", "state.json"))}
    wanted, now = names(), datetime.datetime.now(datetime.timezone.utc)
    with _lock:
        try:
            state = json.loads(files["state"].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        password = _decrypt_token(state.get("password") or "")
        root = root_key = None
        if password:
            try:
                root = x509.load_pem_x509_certificate(files["root"].read_bytes())
                root_key = serialization.load_pem_private_key(files["root_key"].read_bytes(), password.encode())
            except (OSError, ValueError, TypeError):
                root = root_key = None
        if root is None or root.not_valid_after_utc - now < datetime.timedelta(days=RENEW_DAYS):
            password = secrets.token_urlsafe(32)
            root, root_key = _make_root(now)
            _write(files["root_key"], _key_pem(root_key, password))
            _write(files["root"], root.public_bytes(serialization.Encoding.PEM))
            state = {"password": _encrypt_token(password)}
        try:
            current = x509.load_pem_x509_certificate(files["cert"].read_bytes())
            fresh = (current.issuer == root.subject and state.get("names") == wanted
                     and current.not_valid_after_utc - now >= datetime.timedelta(days=RENEW_DAYS))
            root.public_key().verify(current.signature, current.tbs_certificate_bytes, ec.ECDSA(hashes.SHA256()))
        except Exception:
            fresh = False
        if not fresh:
            cert, key = _make_server(root, root_key, wanted, now)
            _write(files["key"], _key_pem(key, password))
            _write(files["cert"], cert.public_bytes(serialization.Encoding.PEM))
            state["names"] = wanted
        _write(files["state"], json.dumps(state).encode())
    return {"root": files["root"], "cert": files["cert"], "key": files["key"], "password": password}


def root_certificate() -> bytes | None:
    """The root certificate in DER form, for a phone to install; None until ALFRED has made one."""
    try:
        return x509.load_pem_x509_certificate((_folder() / "root.crt").read_bytes()).public_bytes(serialization.Encoding.DER)
    except (OSError, ValueError):
        return None


def fingerprint(der: bytes) -> str:
    return ":".join(f"{byte:02X}" for byte in hashlib.sha256(der).digest())


def running_port():
    return _running["port"]


def _size_guard(application, most):
    def guarded(environ, start_response):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > most or environ.get("HTTP_TRANSFER_ENCODING"):
            start_response("413 Content Too Large", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"That request is too large."]
        return application(environ, start_response)
    return guarded


class _Quiet(WSGIRequestHandler):
    def log_message(self, *args):  # no addresses or paths in logs
        pass


class HomeHTTPSServer(socketserver.ThreadingMixIn, WSGIServer):
    """wsgiref with TLS per connection, home-network clients only and a cap on simultaneous connections."""
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, context, connections):
        self.context, self.slots = context, threading.BoundedSemaphore(connections)
        super().__init__(address, _Quiet, bind_and_activate=False)
        try:
            if os.name == "nt":
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.server_bind()
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # skips HTTPServer's reverse-DNS lookup of the bind address
        self.server_name, self.server_port = "localhost", self.server_address[1]
        self.setup_environ()
        self.base_environ["HTTPS"] = "on"

    def verify_request(self, request, client_address):
        return home_network_client(client_address[0])

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def finish_request(self, request, client_address):
        request.settimeout(30)
        try:
            secure = self.context.wrap_socket(request, server_side=True)
        except OSError:
            return
        try:
            self.RequestHandlerClass(secure, client_address, self)
        finally:
            secure.close()


def create_https_server(application, port, host="0.0.0.0"):
    from .upload_limits import limit
    found = ensure()
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(found["cert"], found["key"], password=found["password"])
    server = HomeHTTPSServer((host, port), context, limit("ALFRED_UPLOAD_CONNECTIONS"))
    server.set_app(private_clients_only(_size_guard(application, limit("ALFRED_UPLOAD_REQUEST_BYTES"))))
    return server


def start(application):
    """Start home-network HTTPS on the first free port from 8443; None (and a printed reason) if none is free."""
    for port in range(FIRST_PORT, FIRST_PORT + 20):
        try:
            server = create_https_server(application, port)
        except OSError as error:
            if getattr(error, "winerror", None) in (10048, 10013) or error.errno == 98:
                continue
            print(f"Home-network HTTPS did not start ({type(error).__name__}); plain home-network access still works.", flush=True)
            return None
        except Exception as error:  # a certificate problem must not stop ALFRED itself
            print(f"Home-network HTTPS did not start ({type(error).__name__}); plain home-network access still works.", flush=True)
            return None
        threading.Thread(target=server.serve_forever, name="alfred-https", daemon=True).start()
        _running["port"] = port
        return server
    print("Home-network HTTPS did not start: no free port from 8443.", flush=True)
    return None
