"""Settings > Connected accounts: one Google or Microsoft sign-in for every use the person ticks (owner 2026-12-23).

Each use keeps its own module, rights and encrypted token file, exactly as when it was connected alone. This only asks for all
ticked rights on one consent screen and hands the answer to each of them. Changing an inbox (organizing) is asked for separately.
"""
from alfred_ai.services import public_http
from alfred_ai.services.public_http import PublicHTTPError

# use: (what the person reads, providers that can do it)
USES = {
    "inbox": ("Inbox summary (read only)", ("google", "microsoft")),
    "calendar": ("ALFRED's dates in my phone's calendar and tasks", ("google",)),
    "briefing": ("My own calendar in the daily briefing (read only)", ("google",)),
    "library": ("Look up my contacts and import Drive files (read only)", ("google",)),
    "career": ("Career email: send what I approve one by one, and watch for replies", ("google", "microsoft")),
}


def clean(provider, uses) -> list:
    """The known uses this provider can do. Google Calendar reading is part of the phone calendar connection."""
    wanted = {use for use in uses if use in USES and provider in USES[use][1]}
    return [use for use in USES if use in wanted or (use == "calendar" and "briefing" in wanted)]


def scopes(provider, uses) -> str:
    from apps.career.services import career_mail
    from . import google_library, google_sync, mailbox
    wanted = {"inbox": lambda: mailbox.scope(provider), "calendar": lambda: google_sync.SCOPES, "briefing": lambda: google_sync.READ_SCOPE,
              "library": lambda: google_library.SCOPES, "career": lambda: career_mail.scope(provider)}
    return " ".join(dict.fromkeys(" ".join(wanted[use]() for use in clean(provider, uses)).split()))


def _held(user) -> dict:
    """{(provider, use): address} for everything connected now."""
    from apps.career.services import career_mail
    from . import google_library, google_sync, mailbox
    boxes, sync, library, career = mailbox._load(user), google_sync._load(user) or {}, google_library._load(user), career_mail._load(user)
    found = {(provider, "inbox"): box for provider, box in boxes.items() if isinstance(box, dict)}
    found.update({("google", "calendar"): sync, ("google", "briefing"): sync if sync.get("reads") else {}, ("google", "library"): library,
                  (career.get("provider"), "career"): career})
    return {key: str(data.get("email", "")).lower() for key, data in found.items() if data.get("refresh")}


def status(user) -> list:
    from . import social_login
    ready, held = {p["id"] for p in social_login.configured()}, _held(user)
    return [{"id": provider, "label": label, "available": provider in ready,
             "uses": [{"id": use, "label": text, "account": held.get((provider, use), "")}
                      for use, (text, providers) in USES.items() if provider in providers]}
            for provider, label in (("google", "Google"), ("microsoft", "Microsoft"))]


def connect(user, identity, refresh_token, granted, uses) -> list:
    """Give the one sign-in to each ticked use. Returns what could not be connected; the rest stays connected."""
    from apps.career.services import career_mail
    from . import google_library, google_sync, mailbox
    provider, problems = identity["provider"], []
    organizing = bool((mailbox._load(user).get(provider) or {}).get("organize"))
    work = {"inbox": lambda: mailbox.connect(user, identity, refresh_token, granted, False),
            "calendar": lambda: google_sync.connect(user, identity, refresh_token, granted),
            "library": lambda: google_library.connect(user, identity, refresh_token, granted),
            "career": lambda: career_mail.connect(user, identity["email"], identity, refresh_token, granted)}
    for use in clean(provider, uses):
        if use == "briefing" or (use == "inbox" and organizing and _held(user).get((provider, "inbox")) == identity["email"].lower()):
            continue  # part of "calendar"; and an inbox that may already be organized keeps its wider right
        try:
            work[use]()
        except (mailbox.MailboxError, google_sync.SyncError, google_library.LibraryError, career_mail.MailError) as exc:
            problems.append(f"{USES[use][0]}: {exc}")
    return problems


def revoke_google(user, token, email) -> None:
    """After one use is disconnected: end ALFRED's access at Google, unless another use still needs the same account.
    Google ends every right ALFRED has in that account at once, not only the one behind this token."""
    if any(provider == "google" and address == str(email).lower() for (provider, _use), address in _held(user).items()):
        return
    try:
        public_http.request("POST", "https://oauth2.googleapis.com/revoke", data={"token": token}, accepted_statuses=(200, 400))
    except PublicHTTPError:
        pass  # the local token is removed either way; the person can also remove ALFRED at myaccount.google.com
