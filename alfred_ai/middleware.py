from django.conf import settings
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import connection

from alfred_ai.services.materialized_cache import invalidate_user_materialized_payloads

WRITE_SQL = ("INSERT", "UPDATE", "DELETE", "REPLACE")
# Session saves (pings, logins) and diagnostic logs are not owner data.
NOT_DATA_TABLES = ("django_session", "reports_operationallog")


class UserDataCacheMiddleware:
    """Refresh derived views after successful user API writes, including edits.

    Count/date revisions alone do not detect category or balance corrections.
    Django completes view transactions before returning through middleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from alfred_ai.services.live_version import READ_METHODS, bump_data_version, request_method

        wrote = []

        def watch_writes(execute, sql, params, many, context):
            # Bulk .update() calls fire no model signals, so watch the SQL itself.
            if sql.lstrip()[:7].upper().startswith(WRITE_SQL) and not any(table in sql for table in NOT_DATA_TABLES):
                wrote.append(True)
            return execute(sql, params, many, context)

        token = request_method.set(request.method)
        try:
            if request.method in READ_METHODS:
                response = self.get_response(request)
            else:
                with connection.execute_wrapper(watch_writes):
                    response = self.get_response(request)
        finally:
            request_method.reset(token)
        user = getattr(request, "user", None)
        if (request.method in {"POST", "PUT", "PATCH", "DELETE"}
                and request.path.startswith("/api/")
                and 200 <= response.status_code < 300
                and user and user.is_authenticated):
            from apps.family.services import family_context_user_ids, family_financial_viewer_ids

            user_ids = set(family_context_user_ids(user)) | set(family_financial_viewer_ids(user))
            for user_id in user_ids:
                invalidate_user_materialized_payloads(user_id, reason="user_api_write")
            if wrote:
                bump_data_version(user.id)
                response["Clear-Site-Data"] = '"prefetchCache"'  # pages fetched ahead of a click show the old figures
        return response


class SignInCookieMiddleware(SessionMiddleware):
    """Django deletes the sign-in cookie in its answer to any request whose session has ended. A call still running for the last
    person then deleted the cookie the next person had just been given, and signed them out. Only signing out clears it."""

    def process_response(self, request, response):
        session = getattr(request, "session", None)
        ended_elsewhere = session is not None and session.is_empty() and not session.modified  # signing out here marks it modified
        response = super().process_response(request, response)
        if ended_elsewhere:
            response.cookies.pop(settings.SESSION_COOKIE_NAME, None)
        return response


class SessionRenewalMiddleware:
    """A visit renews the year's sign-in, once a day: saving the session on every request made each one wait for a disk write.
    Another device on the home network that uses plain http, which others on the Wi-Fi can read, stays signed in for hours, not
    a year (audit 2026-12-30). Such a sign-in keeps that end on https too, or whoever copied it could turn it into a year."""

    PLAIN_HOURS = 12

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from datetime import timedelta
        from django.contrib.auth import SESSION_KEY
        from django.utils import timezone
        from alfred_ai.services.native_web import elsewhere
        response = self.get_response(request)
        if (getattr(settings, "ALFRED_LAN_ACCESS", False) and not request.is_secure() and not getattr(request, "alfred_edge", False)
                and SESSION_KEY in request.session and "_session_expiry" not in request.session and elsewhere(request)):
            request.session.set_expiry(timezone.now() + timedelta(hours=self.PLAIN_HOURS))
        today = timezone.now().date().isoformat()
        if request.user.is_authenticated and request.session.get("renewed") != today:
            request.session["renewed"] = today
        return response


class PersonalKeysMiddleware:
    """Each page uses the signed-in person's own keys for paid or limited services (owner decision 2026-11-19)."""

    def __init__(self, get_response):
        from django.core.signals import request_finished
        from alfred_ai.services import personal_keys
        self.get_response = get_response
        # Cleared once the response is fully sent (after any streaming), so the person never carries over on this thread.
        request_finished.connect(personal_keys.forget, dispatch_uid="alfred-personal-keys-forget")

    def __call__(self, request):
        from alfred_ai.services import personal_keys
        personal_keys.use_for(getattr(request, "user", None))
        return self.get_response(request)


class EdgeBoundaryMiddleware:
    """ALFRED Link (LINK2-001): a request from the internet arrives through alfred-link.exe on 127.0.0.1 and must never
    pass for this PC. Without the edge headers nothing changes. With them: the per-boot secret must match, only the phone
    paths are served (again, after the edge's own filter), the internet client's address replaces 127.0.0.1, and PC
    session cookies are dropped, so no PC sign-in, admin, settings, key or local-only check applies to it."""

    PATHS = ("/m/", "/api/m/", "/pair/")
    NOT_LOCAL = "192.0.2.1"  # documentation address: never loopback or home network

    def __init__(self, get_response):
        self.get_response = get_response

    @classmethod
    def phone_path(cls, path):
        import posixpath
        clean = posixpath.normpath(path) + ("/" if path.endswith("/") and path != "/" else "")
        return clean == path and "\\" not in path and path.startswith(cls.PATHS)

    def __call__(self, request):
        import hmac
        import ipaddress
        import os
        from django.http import HttpResponseForbidden, HttpResponseNotFound

        meta = request.META
        if not any(name.startswith(("HTTP_X_ALFRED_EDGE", "HTTP_X_ALFRED_CLIENT")) for name in meta):  # X-Alfred-Question etc. are not edge claims
            request.alfred_edge = False
            return self.get_response(request)
        secret = os.environ.get("ALFRED_LINK_EDGE_SECRET", "")
        if not secret or not hmac.compare_digest(meta.get("HTTP_X_ALFRED_EDGE_SECRET", ""), secret):
            return HttpResponseForbidden("Forbidden.")
        if not self.phone_path(request.path_info):
            return HttpResponseNotFound("Not found.")
        try:
            client = ipaddress.ip_address(meta.get("HTTP_X_ALFRED_CLIENT_IP", ""))
            meta["REMOTE_ADDR"] = str(client) if client.is_global else self.NOT_LOCAL
        except ValueError:
            meta["REMOTE_ADDR"] = self.NOT_LOCAL
        meta.pop("HTTP_COOKIE", None)
        request.COOKIES = {}
        request.alfred_edge = True
        return self.get_response(request)


class HomeHttpsMiddleware:
    """A phone that has opened ALFRED over home HTTPS keeps to it: its cookies are never sent unencrypted again, and an http
    link goes to HTTPS. A phone without ALFRED's certificate still uses http, and this PC's own localhost is left alone."""

    MARK = "alfred_https"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from django.http import HttpResponseRedirect
        from alfred_ai.services.local_tls import running_port

        host, port = request.get_host(), running_port()
        host = host.rpartition(":")[0] if request.get_port() == host.rpartition(":")[2] else host
        if not port or getattr(request, "alfred_edge", False) or host in ("localhost", "127.0.0.1", "[::1]"):
            return self.get_response(request)
        if (not request.is_secure() and request.COOKIES.get(self.MARK) == "1" and request.method in ("GET", "HEAD")
                and request.path_info != "/lan-certificate.crt"):
            return HttpResponseRedirect(f"https://{host}:{port}{request.get_full_path()}")
        response = self.get_response(request)
        if request.is_secure():
            for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
                if name in response.cookies:
                    response.cookies[name]["secure"] = True
            response.set_cookie(self.MARK, "1", max_age=settings.SESSION_COOKIE_AGE, httponly=True, samesite="Lax")
        return response


class VerifiedSignInMiddleware:
    """Owner decision 2026-11-19: once Google, GitHub or Microsoft sign-in is set up, only people with an email one of
    them verified can use ALFRED, and this PC is reached as localhost, the address those providers send people back to."""

    OPEN = ("/login/", "/logout/", "/auth/", "/static/", "/favicon.ico", "/phone/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.contrib.auth import logout
        from django.http import JsonResponse
        from django.shortcuts import redirect
        from alfred_ai.services import social_login

        if not social_login.configured() or getattr(request, "alfred_edge", False):  # phones prove themselves another way (LINK2-002)
            return self.get_response(request)
        host, _, port = request.get_host().rpartition(":")
        if not host or not port.isdigit():  # no port given
            host, port = request.get_host(), ""
        if host in ("127.0.0.1", "[::1]") and request.method in ("GET", "HEAD"):
            # Google and Microsoft only return sign-ins to localhost, and a cookie set on one name is unknown to the other.
            return redirect(f"http://localhost{':' + port if port else ''}{request.get_full_path()}")
        user = request.user
        if user.is_authenticated and not request.path.startswith(self.OPEN) and not user.email_identities.exists():
            logout(request)
            if request.path.startswith("/api/"):
                return JsonResponse({"detail": "Sign in with Google, GitHub or Microsoft to continue."}, status=401)
            request.session["alfred_sign_in_error"] = "Sign in with Google, GitHub or Microsoft to continue. Passwords are no longer used."
            return redirect("login")
        return self.get_response(request)


class UsageAnalyticsMiddleware:
    """Counts opened pages by route name for the owner's opt-in PostHog project; nothing when it is switched off."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        from alfred_ai.services import usage_analytics
        match = getattr(request, "resolver_match", None)
        if (usage_analytics.enabled() and request.method == "GET" and response.status_code == 200 and match is not None
                and not request.path.startswith(("/api/", "/static/", "/media/"))
                and "prefetch" not in request.headers.get("Sec-Purpose", "")  # fetched ahead of a click, not opened
                and "text/html" in response.get("Content-Type", "")):
            usage_analytics.record("page_viewed", {"page": match.view_name})
        return response
