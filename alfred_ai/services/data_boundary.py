"""ASSIST2-007: each outside service, whether it is on for this person, and what it may receive (OpenJarvis gap, independent).

Built only from settings, key presence and connection flags, and whether any holding is saved; no record, document or chat is read. The
"receives" text restates each service's own privacy rule, which stays enforced where that service is called.
"""
from __future__ import annotations

import os

from django.conf import settings

from alfred_ai.services import personal_keys


def _key(user, name) -> bool:
    return bool(personal_keys.own(user, name) or os.environ.get(name, "").strip())


def report(user) -> list[dict]:
    from apps.investments.models import Investment
    from apps.ml_engine.api.memory import memory_store
    from apps.ml_engine.services.memory_r2 import configured_profile
    from apps.ml_engine.services.memory_reasoning import forget_openai, saved_key
    from apps.career.services import career_mail
    from apps.ml_engine.services import home_control
    from alfred_ai.services import alfred_link, backup_key, google_library, google_sync, mailbox, social_login, telegram_bot, usage_analytics, web_push

    try:
        gemini = bool(saved_key(forget_openai(memory_store(), user)))
    except Exception:  # an unavailable memory vault means no saved key can be used either
        gemini = False
    sign_in = {item["id"] for item in social_login.configured()}
    rows = [
        ("Gemini (Google AI)", gemini, "Clearly public questions, with public web results and law text for them, and up to three saved facts that fit the question and are marked Not private "
         "(findings you save from a research run are marked that way). Practice and comparison runs send made-up questions. Never your records, documents, chats or any other saved fact."),
        ("Google sign-in", "google" in sign_in, "Your Google account's name and email when you sign in."),
        ("GitHub sign-in", "github" in sign_in, "Your GitHub account's name and email when you sign in."),
        ("Microsoft sign-in", "microsoft" in sign_in, "Your Microsoft account's name and email when you sign in."),
        ("Gmail", mailbox.status(user)["google"]["connected"], "Reads your recent inbox to sort it on this PC; with organizing on, the label, archive, read, star and Trash changes you approve. Never sends or deletes for good."),
        ("Outlook mail and calendar", mailbox.status(user)["microsoft"]["connected"], "Reads your recent inbox and next two weeks of calendar; with organizing on, the changes you approve. Never sends or deletes for good."),
        ("Google Contacts and Drive", google_library.status(user)["connected"], "Reads your contacts when you open them and the Drive files you import; nothing is changed in Google."),
        ("Google Calendar and Tasks", google_sync.status(user)["connected"], "Reads your events and tasks; no money records."),
        ("Google Maps Platform", _key(user, "TRAVEL_GOOGLE_MAPS_API_KEY"), "Places, routes, weather and air quality for the trips you plan, and your Profile city for the weather on Home."),
        ("Wikipedia and Google News lookups", settings.ALFRED_ASSISTANT_AUTO_WEB, "Plainly public questions you ask ALFRED, looked up without asking each time. From a mixed question only the public part, with amounts and personal words taken out."),
        ("Career email", career_mail.status(user)["ready"], "Applications and recruiter emails you approve one at a time, with the CV you attach, sent from your own Gmail or Outlook. With reply watch on, it also reads that inbox."),
        ("ALFRED Link (Tailscale)", alfred_link.status()["on"], "Your phone's locked connection to this PC when you are away from home. Tailscale sees this PC's name and internet address, not what is inside."),
        ("Notifications to your devices", bool(web_push.status(user)["devices"]), "Your notices and briefing, locked so only your device can read them, through your browser's own service (Google, Mozilla, Microsoft or Apple)."),
        ("Home Assistant", bool(home_control.connection(user)), "The device or scene you approve, sent on your home network only."),
        ("Backup key copy", backup_key.status()["in_drive"], "Your backup key, locked with your passphrase, in a hidden folder of your Google Drive. Google cannot open it."),
        ("Public prices (Yahoo Finance, AMFI, CoinGecko) and share news", Investment.objects.filter(user=user).exists(), "Names, symbols and codes of the shares, funds and coins you hold, watch or look up. Never units, amounts or your name."),
        # Asked only when the person opens or presses them, so never a standing connection: shown Off.
        ("Job sites", False, "Only when you search for jobs or ask ALFRED to repeat a search: the job title, place and companies."),
        ("Google News headlines", False, "Only when you open Weather and news on Home: a request for top stories, nothing about you."),
        ("GitHub update check", False, "Only when you check for updates: a request for ALFRED's latest release, nothing about you."),
        ("GitHub projects for your CV", False, "Only when you ask Career to look: your public GitHub username."),
        ("Travel facts (Open-Meteo, Nager.Date, USGS, NDMA)", False, "Only for a trip you plan: the place on the map and the dates for past weather and earthquakes, and the country and year for holidays. the state's name for NDMA warnings."),
        ("Offline maps (Protomaps)", False, "Only when you download a map: the part of the world you chose."),
        ("Public figures (World Bank, European Central Bank through Frankfurter, NSE)", True, "Read by themselves to keep prices, rates and share lists current: the name of the figure and the dates. Nothing about you."),
        ("Polymarket", False, "Only during a share research run: the company's name."),
        ("Speech files (Hugging Face, PyPI)", False, "Only when you download a voice: the name of the file."),
        ("SerpApi (Google Flights)", _key(user, "TRAVEL_SERPAPI_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("Skyscanner", _key(user, "TRAVEL_SKYSCANNER_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("Amadeus Travel Builder", _key(user, "TRAVEL_AMADEUS_API_KEY"), "Airports, dates and traveller counts of flight searches."),
        ("AeroDataBox", _key(user, "ALFRED_AERODATABOX_API_KEY"), "Flight numbers and dates of flights you booked."),
        ("FRED", _key(user, "ALFRED_FRED_API_KEY"), "Names of public economic series."),
        ("Tavily web search", _key(user, "ALFRED_TAVILY_API_KEY"), "The public question of a research run."),
        ("Alpha Vantage", _key(user, "ALFRED_ALPHA_VANTAGE_API_KEY"), "Public share symbols."),
        ("Finnhub", _key(user, "ALFRED_FINNHUB_API_KEY"), "Public share symbols."),
        ("Reddit", _key(user, "ALFRED_REDDIT_CLIENT_ID"), "Public share symbols whose posts are read."),
        ("SEC EDGAR", bool(getattr(user, "email", "")), "Public US share symbols, and your account email as the contact address the SEC asks for."),
        ("Cloudflare R2 backup", configured_profile() is not None, "Encrypted backups only; R2 cannot read them."),
        ("Telegram", telegram_bot.configured(), "Messages in the chats you linked: public answers and Home notices without amounts, and your daily briefing with its amounts if you switched that on; household, kitchen, bill and reminder items are only counted there. Telegram's servers see that text."),
        ("PostHog usage counts", usage_analytics.enabled(), "Page names and how local answers went (topic, fast or main model, seconds). Never amounts, names, questions or answers."),
    ]
    return [{"service": name, "on": bool(on), "receives": receives} for name, on, receives in rows]
