# Integrations

The outside services ALFRED can use, what each one receives, and how a new one is switched on.

## ALFRED external integration register

The live list for each person is in **Settings > Diagnostics**, built by `alfred_ai/services/data_boundary.py`. It
shows whether each service is on and what it may receive. The table below explains the same services for
developers. Paths are under `apps/` unless they start with `alfred_ai/`.

Words used in the table:

- **Implemented** means the adapter exists and has tests. It does not mean a key is set or a live call was checked.
- **Live-checked** needs a dated receipt from a real call. Mock and fixture tests never count as live.
- Free keys that can never charge (sign-in clients, FRED, Alpha Vantage, Finnhub, Reddit) ship encrypted
  inside the installer. Paid or limited keys are each person's own, saved in **Settings > Online services**.

### Local and private

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| Ollama | `ml_engine/services/local_embeddings.py`, `hybrid_intelligence.py` | Everything the assistant needs, but it runs on this PC or a private LAN address | No remote or cloud model. Model limits are set in `config/local.env`. |
| Cloudflare R2 | `alfred_ai/services/auto_backup.py`, `ml_engine/services/memory_r2.py` | Encrypted backups and encrypted memory snapshots only | The owner's own bucket. R2 cannot read the data. See [R2 facts](#cloudflare-r2-facts). |
| ALFRED Link (Tailscale) | `alfred_ai/services/alfred_link.py` | Traffic between the person's phone and this PC | Phone access from outside the home network. |

### Sign-in, mail and calendars

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| Google, GitHub, Microsoft sign-in | `alfred_ai/services/social_login.py` | The account's name and verified email | The only way to sign in. No passwords. |
| Gmail | `alfred_ai/services/mailbox.py` | Recent inbox, read to sort it on this PC; approved label, archive, read, star and Trash changes | Never sends or deletes for good. |
| Outlook mail and calendar | `alfred_ai/services/mailbox.py` | Recent inbox and the next two weeks of calendar; approved changes | Never sends or deletes for good. |
| Google Contacts and Drive | `alfred_ai/services/google_library.py` | Contacts when opened; Drive files the person imports | Nothing is changed in Google. |
| Google Calendar and Tasks | `alfred_ai/services/google_sync.py` | Events and tasks | No money records. |
| Career mail (Gmail API, Microsoft Graph) | `career/services/career_mail.py`, `application_send.py` | One reviewed email at a time | Sent only after the person approves each item. A lost server answer blocks a resend until the Sent folder is checked. |
| Telegram | `alfred_ai/services/telegram_bot.py` | Messages in chats the person linked: public answers and Home notices without amounts | Off by default. Telegram's servers see that text. |

### AI

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| Google Gemini | `ml_engine/services/memory_reasoning.py` | Public questions only, and public web results for them | Each person's own free key, and their opt-in. Never records, documents, memories or chat history. On the free tier Google may keep and review prompts. Model set by `ALFRED_GEMINI_MODEL`. |
| PostHog usage counts | `alfred_ai/services/usage_analytics.py` | Page names and how local answers went (topic, model, seconds) | Off unless enabled. Never amounts, names, questions or answers. |

### Travel

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| Google Maps Platform (Map Tiles, Places, Routes, Weather, Air Quality) | `mobility/services/travel/google_tiles.py`, `providers/` | Places, routes, weather and air quality for planned trips; the Profile city for Home weather | Each person's own key. App caps: 10 a minute, 60 an hour, 200 a day, 3,000 a month. Hotels come from Google only. |
| SerpApi (Google Flights) | `providers/transport.py` | Airports, dates and traveller counts | Used first when a key is saved. ALFRED keeps to 200 of the free 250 searches a month. |
| Amadeus Travel Builder | `providers/transport.py` | Airports, dates and traveller counts | Free beta. Offers expire after 15 minutes (`travel/short_keep.py`). No AI training on its data. |
| Skyscanner | `providers/transport.py` | Airports, dates and traveller counts | Not available: the partner API is only for large businesses. Stays a website link. |
| AeroDataBox | `providers/flight_status.py` | Flight numbers and dates of booked flights | ALFRED keeps to 250 lookups a month. |
| Open-Meteo archive | `providers/weather.py` (`OpenMeteoClimate`) | Place and dates | Same-dates climate for trips past Google's ten-day forecast. Free for non-commercial use; CC BY 4.0. |
| OpenRouteService | `travel/restrictions.py`, `gpx_export.py` | Route points | Your own free key; not built in. |
| Nager.Date | `providers/holidays.py` | Country and year | Public holidays. No key. |
| NDMA SACHET | `providers/safety.py` | Nothing personal | Official disaster and weather alerts (RSS). |
| Indian Rail, buses, permits | `providers/`, `travel/links.py` | Nothing | Links to official or verified websites only. No live seats, fares or permit availability. |

### Money and research

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| AMFI NAV | `investments/services/portfolio_intelligence.py` | Nothing personal | Public mutual fund prices, cached. |
| Yahoo Finance (yfinance) | `investments/services/portfolio_intelligence.py` | Public share symbols | Quotes may be stale or missing. Not a broker feed. |
| FRED | `investments/services/research_sources.py` | Names of public economic series | Bundled free key. |
| Alpha Vantage, Finnhub | `investments/services/research_sources.py` | Public share symbols | Shared free Alpha Vantage key; a person's own key gives their own quota. |
| Reddit | `investments/services/research_social.py` | Public share symbols | Reads public posts for mood. |
| SEC EDGAR | `investments/services/research_sources.py` | Public US symbols and the account email as the contact address the SEC asks for | |
| Polymarket | `investments/services/research_sources.py` | Nothing personal | Public market odds. |
| World Bank, Google News RSS, Frankfurter | `integrations/services/verified_intelligence.py` | Nothing personal | Indicators, headlines and display-only exchange rates. FX never enters canonical money maths. |

### Career

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| Remotive, Arbeitnow, RemoteOK | `career/services/job_intelligence.py` | Role search terms | Public job feeds with source links. No automatic applications. |
| Greenhouse, Lever, Ashby job boards | `career/services/job_intelligence.py` | One posting URL per request | Public JSON, no key. An API failure never falls back to reading the page. |
| Job and property pages | `career/services/job_intelligence.py`, `providers/web.py` | One page URL per owner request | `robots.txt` must be readable plain text; anything uncertain is refused. |

### Project hosting

| Service | Code | What it receives | Notes |
| --- | --- | --- | --- |
| GitHub update check | `alfred_ai/services/update_check.py` | A request for ALFRED's latest release | Only when the person checks for updates. |
| GitHub Actions and Pages | `.github/workflows/`, `docs/` | Source code and public docs | Pages hosts the docs, not the app. |

### Removed

AWS (decommissioned 2026-10-15), OpenAI (replaced by Gemini 2026-11-19), Duffel Stays and Flights, Brave Search,
SearXNG, Wikivoyage and Overpass research, OpenStreetMap tiles, the IMAP scanner, SMTP sending, the gTTS voice
prototype, credit bureaus (FIN-17 owner-descoped) and the WhatsApp Cloud API (owner-descoped 2026-12-03). The
register as it stood before this tidy is in the
[pinned earlier version](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/INTEGRATIONS.md).

## Cloudflare R2 facts

Checked against Cloudflare's public documentation on 2026-10-15.

- R2 supports atomic `If-Match` and `If-None-Match` writes, which the encrypted sync uses for its head
  compare-and-swap. It does not support AWS bucket-owner or server-side-encryption headers; ALFRED encrypts on the PC.
  [API contract](https://developers.cloudflare.com/r2/api/s3/api/)
- The endpoint is built from the R2 account id, never read from configuration, so sync cannot point elsewhere.
- Object tokens can be limited to one bucket. Keep public `r2.dev` access and custom domains off.
  [Tokens](https://developers.cloudflare.com/r2/api/tokens/)
- The Standard free tier is 10 GB-month, one million Class A and ten million Class B operations a month. Egress is
  free. ALFRED keeps the bucket inside the free allowance (owner, 2026-11-27).
  [Pricing](https://developers.cloudflare.com/r2/pricing/)
- One write a second per key; more can return 429. ALFRED retries with backoff.
  [Limits](https://developers.cloudflare.com/r2/platform/limits/)

## Safe activation procedure

1. The owner picks the provider and account, and approves the scope and cost.
2. Read the current terms, quotas, data retention and caching rights.
3. Store credentials only through Settings or `config/local.env`. Never in chat, Git, page markup, process arguments
   or plain-text files.
4. Prove owner isolation, encryption, key recovery and deletion behaviour.
5. Run a capped test with synthetic data only: timeouts, retries, bad or partial replies, conflicts and freshness.
6. Record the date, provider, account reference (no secrets), cost and limits.
7. Turning a provider on is separate from approving a release. Never send raw SQLite files or recovery keys through
   memory sync.
