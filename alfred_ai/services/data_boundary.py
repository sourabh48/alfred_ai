"""ASSIST2-007: each outside service, whether it is on for this person, and what it may receive (OpenJarvis gap, independent).

Built only from settings, key presence and connection flags; no financial record, document or chat is read. The
"receives" text restates each service's own privacy rule, which stays enforced where that service is called.
"""
from __future__ import annotations

import os

from alfred_ai.services import personal_keys


def _key(user, name) -> bool:
    return bool(personal_keys.own(user, name) or os.environ.get(name, "").strip())


def report(user) -> list[dict]:
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.memory_r2 import configured_profile
    from apps.ml_engine.services.memory_reasoning import forget_openai, saved_key
    from alfred_ai.services import google_sync, social_login, telegram_bot, usage_analytics, whatsapp_bot, mailbox, google_library

    try:
        gemini = bool(saved_key(forget_openai(memory_store(), user)))
    except Exception:  # an unavailable memory vault means no saved key can be used either
        gemini = False
    sign_in = {item["id"] for item in social_login.configured()}
    rows = [
        ("Gemini (Google AI)", gemini, "Public questions only, and public web results for them. Never your records, documents, saved memories or chat history."),
        ("Google sign-in", "google" in sign_in, "Your Google account's name and email when you sign in."),
        ("GitHub sign-in", "github" in sign_in, "Your GitHub account's name and email when you sign in."),
        ("Microsoft sign-in", "microsoft" in sign_in, "Your Microsoft account's name and email when you sign in."),
        ("Gmail", mailbox.status(user)["google"]["connected"], "Reads your recent inbox to sort it on this PC; with organizing on, the label, archive, read, star and Trash changes you approve. Never sends or deletes for good."),
        ("Outlook mail and calendar", mailbox.status(user)["microsoft"]["connected"], "Reads your recent inbox and next two weeks of calendar; with organizing on, the changes you approve. Never sends or deletes for good."),
        ("Google Contacts and Drive", google_library.status(user)["connected"], "Reads your contacts when you open them and the Drive files you import; nothing is changed in Google."),
        ("Google Calendar and Tasks", google_sync.status(user)["connected"], "Reads your events and tasks; no money records."),
        ("Google Maps Platform", _key(user, "TRAVEL_GOOGLE_MAPS_API_KEY"), "Places, routes, weather and air quality for the trips you plan, and your Profile city for the weather on Home."),
        # Asked only when the person opens or presses them, so never a standing connection: shown Off.
        ("Google News headlines", False, "Only when you open Weather and news on Home: a request for top stories, nothing about you."),
        ("GitHub update check", False, "Only when you check for updates: a request for ALFRED's latest release, nothing about you."),
        ("SerpApi (Google Flights)", _key(user, "TRAVEL_SERPAPI_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("Skyscanner", _key(user, "TRAVEL_SKYSCANNER_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("Amadeus Travel Builder", _key(user, "TRAVEL_AMADEUS_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("AeroDataBox", _key(user, "ALFRED_AERODATABOX_API_KEY"), "Flight numbers and dates of flights you booked."),
        ("FRED", _key(user, "ALFRED_FRED_API_KEY"), "Names of public economic series."),
        ("Alpha Vantage", _key(user, "ALFRED_ALPHA_VANTAGE_API_KEY"), "Public share symbols."),
        ("Finnhub", _key(user, "ALFRED_FINNHUB_API_KEY"), "Public share symbols."),
        ("Reddit", _key(user, "ALFRED_REDDIT_CLIENT_ID"), "Public share symbols whose posts are read."),
        ("SEC EDGAR", bool(getattr(user, "email", "")), "Public US share symbols, and your account email as the contact address the SEC asks for."),
        ("Cloudflare R2 backup", configured_profile() is not None, "Encrypted backups only; R2 cannot read them."),
        ("Telegram", telegram_bot.configured(), "Messages in the chats you linked: public answers and Home notices without amounts. Telegram's servers see that text."),
        ("WhatsApp (Meta Cloud API)", whatsapp_bot.is_on(user), "Messages with your linked number: public answers and Home notices without amounts, and the briefing if you turn it on. Meta's servers see that text."),
        ("PostHog usage counts", usage_analytics.enabled(), "Page names and how local answers went (topic, fast or main model, seconds). Never amounts, names, questions or answers."),
    ]
    return [{"service": name, "on": bool(on), "receives": receives} for name, on, receives in rows]
