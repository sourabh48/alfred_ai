"""Bounded public HTTPS transport. No ambient proxy, cookies, credentials or redirects.

Connect to the validated IP, retaining the original TLS SNI/hostname check. This
avoids the validate-then-resolve-again DNS rebinding gap. Never include upstream
URLs, response bodies or exception strings in an error returned to callers.
"""
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
from contextvars import ContextVar
import ssl
from time import monotonic
from threading import BoundedSemaphore, Thread
from queue import Queue, Empty
from urllib.parse import unquote, urlencode, urlsplit, urlunsplit

import urllib3

from .url_safety import BLOCKED_HOSTNAMES, _resolve_host_ips

_dns_slots = BoundedSemaphore(4)
DEFAULT_SECONDS = 20  # one call's whole limit: DNS lookup, connect, send and read


def _tls_context():
    """Windows' store plus Mozilla's roots: Python cannot fetch a root Windows lacks the way Windows itself does
    (Apple's web.push.apple.com chains to COMODO ECC, missing here; 2026-12-04)."""
    import certifi
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    # Windows also keeps old cross-signed copies of roots, whose own issuer is gone: api.telegram.org was refused over one
    # (2026-12-31). A trusted certificate may end the chain, as Python 3.13 does by default.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    return context

def _deadline_addresses(host, deadline):
    # A late DNS answer may finish, but cannot open a socket or send credentials.
    if not _dns_slots.acquire(timeout=max(0,deadline-monotonic())): raise PublicHTTPError("timeout")
    result=Queue(maxsize=1)
    def resolve():
        try: result.put(_resolve_host_ips(host,443))
        except Exception: result.put(None)
        finally: _dns_slots.release()
    Thread(target=resolve,daemon=True).start()
    try: addresses=result.get(timeout=max(0,deadline-monotonic()))
    except Empty: raise PublicHTTPError("timeout") from None
    if addresses is None: raise PublicHTTPError("unsafe_url")
    return addresses


total_deadline = ContextVar("public_http_total_deadline", default=None)  # one time limit for every request a page action makes


def out_of_time():
    return total_deadline.get() is not None and monotonic() >= total_deadline.get()


class PublicHTTPError(Exception):
    def __init__(self, code, retry_after=60, status=None):
        self.code = code
        self.status = status  # the HTTP status, when the server answered
        self.retry_after = retry_after
        super().__init__(code)

    @property
    def refused(self):
        """The server said no to this request, unlike an outage of its own (HTTP 5xx)."""
        return self.code == "authorization_failed" or self.code == "api_error" and 400 <= (self.status or 0) < 500


@dataclass(frozen=True)
class PublicResponse:
    content: bytes
    content_type: str
    status: int = 200
    headers: dict = field(default_factory=dict)

    @property
    def response_hash(self):
        return hashlib.sha256(self.content).hexdigest()

    def json(self):
        return json.loads(self.content)


def normalized_link(raw_url):
    """Syntactic link validation, with no DNS calls while rendering saved plans.

Server fetches additionally validate DNS and pin the socket target below.
"""
    if not isinstance(raw_url, str) or len(raw_url) > 2048:
        return ""
    url = raw_url.strip()
    if any(ord(c) <= 32 or ord(c) == 127 or c in '\\"<>' for c in url):
        return ""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
        if parts.scheme.lower() != "https" or not host or parts.username is not None or parts.password is not None:
            return ""
        if parts.port not in (None, 443) or host in BLOCKED_HOSTNAMES or "." not in host or host.endswith((".localhost", ".local", ".internal")):
            return ""
        try:
            if not ipaddress.ip_address(host).is_global:
                return ""
        except ValueError:
            pass
        return urlunsplit(("https", host, parts.path or "/", parts.query, parts.fragment))
    except (ValueError, UnicodeError):
        return ""


def request(method, url, *, params=None, headers=None, json_body=None, data=None,
            content_types=("application/json", "application/geo+json", "application/sparql-results+json"),
            max_bytes=4_000_000, accepted_statuses=(200, 201), deadline=None, max_seconds=None, redirect_response=False):
    started = monotonic()
    # max_seconds: only background jobs pass a longer limit (AMFI's price history takes minutes); pages keep the default.
    limit = started + (max_seconds or DEFAULT_SECONDS)
    step = 60 if max_seconds else 5  # per socket read; AMFI builds its history file for ~16 s before the first byte
    deadline = min(at for at in (deadline, limit, total_deadline.get()) if at is not None)
    def budget():
        seconds = deadline-monotonic()
        if seconds <= 0: raise PublicHTTPError("timeout")
        return seconds
    budget()
    safe = normalized_link(url)
    if not safe or urlsplit(safe).fragment or method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise PublicHTTPError("unsafe_url")
    parts = urlsplit(safe)
    try:
        addresses = _deadline_addresses(parts.hostname,deadline)  # always: an unbounded lookup could outlast the whole limit
        if not addresses or any(not a.is_global for a in addresses):
            raise ValueError()
    except (ValueError, OSError):
        raise PublicHTTPError("unsafe_url") from None
    budget()
    query = parts.query
    if params:
        query += ("&" if query else "") + urlencode(params, doseq=True)
    target = urlunsplit(("", "", parts.path or "/", query, ""))
    outgoing = {"User-Agent": "ALFRED/2.0 (personal desktop app)",
                "Accept": ", ".join(content_types) if content_types is not None else "*/*", "Accept-Encoding": "identity"}
    outgoing.update(headers or {})
    # Caller cannot change the peer, connection behavior or compression limits.
    for key in list(outgoing):
        if key.lower() in {"host", "connection", "accept-encoding", "cookie", "proxy-authorization"}:
            del outgoing[key]
    outgoing.update({"Host": parts.hostname, "Accept-Encoding": "identity", "Connection": "close"})
    body = None
    if json_body is not None:
        body = json.dumps(json_body, allow_nan=False).encode("utf-8")
        outgoing["Content-Type"] = "application/json"
    elif data is not None:
        body = urlencode(data).encode("utf-8") if isinstance(data, dict) else data
        if not any(key.lower()=="content-type" for key in outgoing):
            outgoing["Content-Type"] = "application/x-www-form-urlencoded" if isinstance(data, dict) else "application/octet-stream"
    pool = urllib3.HTTPSConnectionPool(str(addresses[0]), port=443, server_hostname=parts.hostname,
        assert_hostname=parts.hostname, ssl_context=_tls_context(),
        timeout=urllib3.Timeout(connect=min(5,budget()), read=min(step,budget()), total=budget()), maxsize=1, retries=False)
    response = None
    try:
        budget()
        response = pool.urlopen(method, target, body=body, headers=outgoing, redirect=False,
                                retries=False, preload_content=False, assert_same_host=False)
        if response.status == 429:
            retry = str(response.headers.get("Retry-After", "60"))
            raise PublicHTTPError("quota_exhausted", min(int(retry), 86400) if retry.isdigit() else 60)
        if response.status in (401, 403):
            raise PublicHTTPError("authorization_failed", 3600)
        if 300 <= response.status < 400:
            # No second request, even for same-origin redirects. Never forward a key. redirect_response: the research page
            # reader gets the target to check and request itself (research/pages.py); its requests carry no keys.
            if redirect_response and response.status in (301, 302, 303, 307, 308):
                return PublicResponse(b"", "", response.status, {"Location": str(response.headers.get("Location", ""))[:2048]})
            raise PublicHTTPError("redirect_blocked")
        if response.status not in accepted_statuses:
            raise PublicHTTPError("api_error", status=response.status)
        mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        # content_types=None: the caller judges only the status and ignores the body (still size-capped below)
        if content_types is not None and response.status != 204 and mime not in content_types and not (response.status == 202 and not mime):
            raise PublicHTTPError("unexpected_content_type")
        encoding = response.headers.get("Content-Encoding", "identity").lower()
        if encoding not in {"", "identity"}:
            # Refuse unsolicited compression, including decompression bombs.
            raise PublicHTTPError("unexpected_content_encoding")
        length = response.headers.get("Content-Length", "")
        if length and (not length.isdigit() or int(length) > max_bytes):
            raise PublicHTTPError("response_too_large")
        chunks, count = [], 0
        while True:
            # Tighten each socket read so a slow response cannot renew the total budget.
            connection = getattr(response, "connection", None)
            socket = getattr(connection, "sock", None)
            if socket is not None: socket.settimeout(min(step,budget()))
            budget()
            chunk = response.read(min(65536, max_bytes-count+1), decode_content=False)
            budget()
            if not chunk:
                break
            count += len(chunk)
            if count > max_bytes:
                raise PublicHTTPError("response_too_large")
            chunks.append(chunk)
        content=b"".join(chunks)
        if length and len(content)!=int(length): raise PublicHTTPError("incomplete_response")
        return PublicResponse(content, mime, response.status, {"ETag":response.headers.get("ETag", "")})
    except urllib3.exceptions.TimeoutError:
        raise PublicHTTPError("timeout") from None
    except (urllib3.exceptions.HTTPError, OSError):
        raise PublicHTTPError("network_error") from None
    finally:
        if response is not None:
            response.close()
        pool.close()


def _robots_rule_covers(rule, path):
    """One Allow/Disallow path against a URL path: a prefix, where * is any text and a final $ is the end."""
    ends = rule.endswith("$")
    first, *rest = (rule[:-1] if ends else rule).split("*")
    if not path.startswith(first):
        return False
    at = len(first)
    if not rest:
        return not ends or at == len(path)
    for part in rest[:-1]:
        found = path.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return len(path) - len(rest[-1]) >= at and path.endswith(rest[-1]) if ends else path.find(rest[-1], at) >= 0


def robots_allows(url, fetch_text, agent):
    """RFC 9309: a missing robots.txt allows; fetch_text(url) -> (status, text) raises when unreadable.
    The longest matching rule decides (urllib.robotparser takes the first one and ignores * and $)."""
    status, text = fetch_text(f"https://{urlsplit(url).hostname}/robots.txt")
    if status in (404, 410):
        return True
    groups, names, naming = {}, [], False
    for line in text.splitlines():
        key, _, value = (part.strip() for part in line.split("#", 1)[0].partition(":"))
        if key.casefold() == "user-agent":
            names = [*names, value.casefold()] if naming else [value.casefold()]
            groups.setdefault(value.casefold(), [])
            naming = True
        elif key.casefold() in {"allow", "disallow"}:
            naming = False
            for name in names if value else ():
                groups[name].append((len(value), key.casefold() == "allow", unquote(value)))
    own = [rules for name, rules in groups.items() if name and name != "*" and name in agent.casefold()]
    parts = urlsplit(url)
    path = unquote((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
    matched = [(size, allow) for rules in (own or [groups.get("*", [])]) for size, allow, rule in rules if _robots_rule_covers(rule, path)]
    return max(matched)[1] if matched else True  # equal length: allow wins


def robots_text(response):
    """The rules in a fetched robots.txt. 404/410 means no file (RFC 9309: allowed). A 200 that is not UTF-8 plain text
    (an HTML error page, captive portal or sign-in page in its place) leaves permission uncertain: PublicHTTPError."""
    if response.status in (404, 410):
        return ""
    try:
        text = response.content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise PublicHTTPError("robots_unreadable", 3600) from None
    if response.content_type != "text/plain" or text.lstrip()[:1] == "<":
        raise PublicHTTPError("robots_unreadable", 3600)
    return text


def robots_txt_allows(url, agent, *, headers=None):
    """Read the site's robots.txt through this boundary; failures raise PublicHTTPError (treat as refusal).
    Robots permission is not permission under a site's terms; callers keep their own source rules."""
    def fetch(robots_url):
        # text/html is accepted only so a 404 page can say "no file"; robots_text refuses a 200 HTML page.
        response = request("GET", robots_url, headers=headers, content_types=("text/plain", "text/html"),
                           accepted_statuses=(200, 404, 410), max_bytes=500_000)
        return response.status, robots_text(response)
    return robots_allows(url, fetch, agent)
