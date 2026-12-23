# Travel

The Travel planner, its providers, data licensing, acceptance criteria and roadmap.

## Chat-first Travel Planner


What is accepted is tracked in [Project Status](PROJECT_STATUS.md). Providers and their keys are listed in the
[integration register](INTEGRATIONS.md#alfred-external-integration-register).

Alfred now starts travel planning from dates, a budget, duration or a craving.
Open **Travel Planner** and try:

> I have holiday from 2 October to 5 October. Budget is ₹15,000. Suggest me somewhere.

Alfred reuses your configured starting city; enter a different city to change it. It compares
up to three destinations with your saved travel history and preferences. Choose
one, select **Build itinerary**, and adjust it in chat. For example, **Day 2 is too
busy. Make it relaxed.** Save a draft at any point, or **Save Travel Plan** once
the destination, dates and itinerary are established.

### What is included

- Persistent messages, quick replies, source/provenance details, destination
  cards, comparison and a flexible day-by-day itinerary.
- Nullable destination and dates for draft/research/suggestions-ready plans.
  Existing records and fields are preserved by mobility migration `0009`.
  Migrations `0010`–`0012` add provider evidence, usage, destination history and bus mode.
- Explicit destination selection. “What about option 2?” is a reference, not
  consent to choose it. Model suggestions and inferred home/vehicle choices
  retain their source, confidence and confirmation state.
- Budget allowances in INR: minimum, expected and comfortable totals, category
  breakdowns, assumptions and lower-cost alternatives.
- Vehicle-profile mileage and tank data when available. Unknown mechanical
  limits, fuel-station availability and road suitability are not invented.
- Background research with database progress, bounded source requests, cached
  public findings, duplicate-worker leases and restart recovery.
- Recheck Trip and automatic stale-evidence refresh when reopening a saved trip
  within 15 days of departure. Rechecks preserve itinerary edits. Narrow
  follow-ups reuse unrelated caches; date edits invalidate dated offers and
  forecasts before rebuilding, without erasing independent route/place evidence.
- Settings → Travel Preferences: edit/accept/remove preferences, choose Mostly
  New/Balanced/Mostly Familiar, turn learning on/off, reset learned signals.
  Explicit preferences survive a learned-preference reset. Inferred signals
  lose ranking weight with age.
- Optional post-trip ratings and preference feedback. Uploaded photos may be
  unassigned. EXIF date/GPS or supplied metadata can propose associations;
  **Add**, **Review** and **Ignore** leave the decision with the user.
- Photo preference signals require both media-learning opt-in and a favourite
  with user-supplied tags. Photo counts never imply satisfaction.

### Budget rounding and quoted prices

Planning allowances use Decimal arithmetic and whole INR amounts, rounded half up.
The same rule applies to itinerary edits: a 25% reduction of a ₹1,006 stay
allowance produces ₹755. A per-person target is rounded to whole rupees before
multiplying by the traveller count. Edits preserve category/daily totals and the
existing emergency buffer; minimum/comfortable totals agree with their line items.

Provider quote amounts retain their supplied precision as decimal strings. Only
current, compatible whole-trip INR quotes with a source and available status enter
the selected-price list. They remain separate from estimated allowances and do not
establish a booking. Invalid, expired or incompatible quotes do not replace estimates.

### Evidence and present coverage

The local conversation engine uses structured intent extraction and transparent
ranking. It does **not** send chats to a hosted language model. It supports the
documented requests and edits, and asks for clarification for unsupported edits.
It is not a general-purpose conversational language model.

Google Places can find destinations around the start city beyond the 13-place
offline seed catalogue. They are map listings, not an official list. Failed
or unsuitable discovery falls back to the seed catalogue with a visible reason.
Arbitrary named destinations can use configured geocoding; ambiguous results
require selection. Unknown origin distances remain unknown.

The research panels show weather, stays, transport, permit/source leads, places,
estimated cost formulas and provider freshness. One Google Maps Platform key
covers place names, places, hotels, destinations, routes and weather; live flight
prices come from Amadeus Travel Builder, or Skyscanner if a partner key is ever granted (a Google Flights link when neither is set). See [provider configuration and limits](#travel-provider-policy-and-architecture). Their
implementation and fixture tests do not establish live-account acceptance.
Missing credentials leave the affected category unavailable and retain the plan.

Use **Load map** to display saved route/place geometry and opt into browser tile
requests. No tile request occurs before that action. Map tiles can be disabled;
geometry still works. Car-profile routes do not establish motorcycle legality.
The staff-only **Internal provider usage** panel lists usage and configuration
status by category without exposing credentials.

Weather predictions have retrieval/expiry times; dates outside the forecast
window stay **UNKNOWN**. Saved API reads age forecasts and offers, remove expired
weather proposals, and label expired availability as unknown. Cached results are
never presented as a new live fetch. Rechecks retain edited days and allowances.

Tourism links are leads; they do not verify current permits, opening,
fees or inventory. Rail and bus availability remain unavailable without authorized
integrations. External stay, transport and map links are unchecked searches.
ALFRED makes no bookings, reservations or payments.

Every research run keeps its evidence, timestamps, freshness, uncertainty and
request snapshot. Private names, home addresses, travel logs, vehicle details and
media are excluded from public research queries. The planner sends only required
public place names, city coordinates, dates, route modes and search categories;
occupancy is included for stay/flight searches. Free-form conversations are not sent.

### Government sources and access

Which Indian government and other travel sources ALFRED can use, and how an individual gets access, is in
[research](#travel-intelligence-research-government-apis-access-and-repository-audit), the [access matrix](#travel-api-access-matrix),
[licensing](#travel-data-licensing), the [roadmap](#travel-implementation-roadmap-p0p7) and the
[acceptance criteria](#travel-intelligence-acceptance-criteria) (2026-11-25).

### Run and configuration

Keep runtime secrets in untracked `config/local.env` under the selected data
directory (the checkout for source runs). Both source and native startup load it.
Process environment variables take precedence, followed by `config/local.env`,
then legacy `.env`. Native `config/native.env` retains control of signing secrets.
Restart the source server and worker after changes. No cloud hosting or model API
key is required. Provider account decisions remain optional and explicit.

For source development, with the configured Python environment:

```powershell
python manage.py migrate
python manage.py runserver
```

Run the existing Celery worker **and beat** for background research in the normal
source/LAN profile. Its `travel-research-recovery` schedule runs every two minutes.
The native Windows launcher already starts its local Huey worker and scheduler;
it needs no Redis or external worker service. Research queued while a worker is
unavailable is retained in the database. Restart the worker or use Retry Research.

Before migrating a real installation, stop ALFRED and back up its data directory.
The migration changes nullability and adds tables; it does not clear destinations
or delete old plans. Reverting to the old non-null schema while drafts exist is
not a safe downgrade; use a consistent pre-upgrade backup for rollback.

### Verification

```powershell
python manage.py test tests.test_travel_planner tests.test_travel_continuation tests.test_travel_providers tests.test_travel_web tests.test_travel_http --noinput
python scripts/run_browser_regressions.py tests.test_travel_planner_browser --browser Chrome --require-browser
python scripts/verify_travel_runtime.py
```

The last command creates a disposable native data folder under
`artifacts/travel-runtime/`, uses synthetic account data, runs research according
to the supplied provider configuration, and verifies queued jobs and saved context after restart. It
does not migrate or write the user's live database. Evidence is written to
`artifacts/ops/travel-runtime-verification.json`.

Browser checks cover the exact discovery request, origin confirmation, cards,
comparison, selection, itinerary, targeted edits, saving, reopening, draft quick
chips, preference editing and actual 390/768-pixel emulated viewports. These use
deterministic weather fixtures. The native drill checks configured-provider behavior
and restart recovery; live-weather validation requires usable provider configuration.

The planner is included in **1.1.0-preview.1**. Earlier Windows installations
need the new installer; pulling source alone does not update a frozen executable.
To verify that executable in a disposable data folder:

```powershell
python scripts/verify_travel_runtime.py --executable dist/ALFRED/ALFRED.exe --report artifacts/ops/travel-packaged-verification.json
```

## Travel provider policy and architecture


### Offline country maps

Settings > Offline maps keeps chosen countries' maps on this PC. Source: the free daily
[Protomaps](https://docs.protomaps.com/basemaps/downloads) OpenStreetMap build (ODbL; shown as
"© OpenStreetMap contributors, Protomaps"), read with HTTP range requests from `build.protomaps.com`.
ALFRED first reads only the build's tile index and shows the exact size; it downloads only after the
person who manages ALFRED confirms that size. Zoom 0-14 inside the country's boxes (from Natural Earth,
including areas any side claims) is stored in `ALFRED_DATA_DIR/maps/<country>.sqlite`; the map overzooms
for street level. Downloads resume after an interruption. Removing a country deletes only its file.
No account, key or personal data is involved. Google tiles cannot be stored offline under Google's terms,
so the Travel map uses these files only when Google tiles are missing or fail.

### Request telemetry retention

Post-audit development only; this policy has not been deployed. It deletes only
expired `TravelProviderRequest` telemetry. Saved plans, research evidence, cached
provider results, financial records, owners and provider lease/backoff state remain.

| Setting | Default | Allowed |
| --- | --- | --- |
| `TRAVEL_PROVIDER_REQUEST_RETENTION_DAYS` | 7 | 1–3650 days, non-network logs |
| `TRAVEL_PROVIDER_NETWORK_RETENTION_DAYS` | 90 | 1–3650 days, network attempts |
| `TRAVEL_PROVIDER_CLEANUP_BATCH_SIZE` | 1000 | 1–10000 rows per run |

The current UTC billing month and at least the previous day of network attempts
remain even with shorter retention, preserving existing minute/hour/day/month
quotas. Active in-progress attempts are deferred while their provider lease is
valid; expired abandoned attempts can age out. Old completed attempts can expire
while a provider is busy. Cleanup is deterministic and restart-safe, oldest first.
The result reports remaining/deferred counts; a partial batch does not claim that
all expired rows have gone. Both source Celery beat and native Huey run it every
15 minutes. Configuration errors fail before deletion.

In an explicitly configured disposable runtime:

```powershell
& $python manage.py cleanup_travel_requests
& $python manage.py cleanup_travel_requests --apply
```

The first command only previews safe counts. `--apply` deletes one bounded batch;
repeat as needed. Production maintenance remains separately authorized. No command
deletes or rewrites backups. Historical backups may retain expired telemetry.
Full SQLite recovery checks include that table; post-start financial comparison
excludes only this operational table.

### What a saved trip keeps from Google

Google Maps Platform terms, read 2026-12-23. The rule and its reasons are in `apps/mobility/services/travel/google_keep.py`.

- A saved trip keeps the owner's words, choices, dates and rupee amounts, ALFRED's own estimates, and Google's place IDs. It never
  keeps Google's names, distances, tolls, weather, hotels or coordinates. A sight only Google named reads "Sight in <place>" with a
  Google Maps link. PDF, calendar and GPX files are made from the saved trip, so they carry none of it either.
- The open planner chat keeps Google's details for one day and coordinates for 30. Opening the trip loads them again in the
  background, once a day; a finished trip loads only its sight names. Without Google, ALFRED's labelled estimate stays.
- With the Geocoding API switched on for the key, the address and position of stops and sights stay for good inside that person's trip.
- Trips saved before this rule stay unchanged until the owner runs the clean-up. `python manage.py clean_saved_trips` only counts them;
  `--apply` first makes a checked copy of the database on this PC, then cleans them once.

### Selective research refresh

Post-audit development only. A specific follow-up such as **Refresh weather** or
**Show cheaper hotels** scopes the research job to that category. The scope comes
from the current message, not accumulated interests, and is not saved as a user
preference. **Recheck Trip** still explicitly refreshes the whole trip. Existing
provider quotas, backoff, shared leases, parameter validation and request limits
apply to every network attempt, including forced refreshes.

Unrelated providers use only their existing parameter/version/partition cache.
Fresh results retain their original timestamps and become RECENTLY_VERIFIED;
expired results remain CACHED with UNKNOWN confidence. A missing matching cache
entry is unavailable (`refresh_not_requested`), not a fresh network result. Changed
dates or route parameters cannot reuse an incompatible cache entry. Public web
research remains bounded to three topics; the latest requested topic has priority.

Rechecks reuse the saved destination, including explicitly selected coordinates,
without discovering new destinations first. A changed pending scope gets a new
revision, so an older job cannot overwrite the newer request. Edited itinerary
days and budget allowances survive background rechecks.

Date changes invalidate forecasts, offers, transport availability, permit/search
leads and selected price snapshots on both candidate cards and the itinerary.
Independent route/place evidence remains available with its actual expiry. The
previous research banner is marked **Recheck needed**; it cannot claim a current
forecast for the new dates. Historical evidence rows are retained. Plan/session
updates roll back together if invalidation fails. These changes do not activate a
provider, create a booking, alter canonical financial records or migrate a schema.
Current validation and release limitations are in [Project Status](PROJECT_STATUS.md).

### Verified booking links

ALFRED researches; the owner books on the external site. The planner shows the
`BOOKING_SITES` allow-list in `services/travel/links.py` for hotels, flights and
buses. Each entry is an HTTPS home page, so opening it sends nothing from the
trip. `booking_sites()` drops any entry that fails `normalized_link` or carries a
query or fragment. The list is static, so it also appears on saved and multi-stop
plans. Search links are separate: each label names the trip details in its URL
(dates, traveller and room counts, start city), and opening one is the owner's
choice. No inventory, price or availability is checked, and nothing is booked.

Reviewed 2 November 2026 with automated page reads, not a real browser:

| Site | Operator evidence |
| --- | --- |
| `www.ktdc.com` | Own page: "Official Website", book only through it. Booking runs on `booking.ktdcbooking.com` |
| `kstdc.co` | Linked from the Government of Karnataka's `karnatakatourism.org`, as a related link |
| `www.booking.com` | Wikipedia infobox only. Host answered over valid TLS with an empty 202, so its content was not read |
| `www.akasaair.com` | Own page: Akasa Air, flight booking |
| `www.airindiaexpress.com`, `www.spicejet.com` | Page title only; the body did not render for the reader |
| `www.ksrtc.in` | Linked for booking from the Government of Karnataka's `ksrtc.karnataka.gov.in` |
| `www.keralartc.com` | Own page: "Official Website of Kerala State Road Transport Corporation". Booking runs on `onlineksrtcswift.com` |
| `www.tnstc.in`, `www.tgsrtcbus.in` | Own page names the operator and offers booking; no government page confirmed it |

Left out until a person opens them in a real browser, because automated reads
timed out: `www.airindia.com`, `www.goindigo.in`, `www.makemytrip.com` and
`www.redbus.in`. Their domains match their Wikipedia infoboxes (`redbus.com` for
redBus). `www.apsrtconline.in` is left out because it redirected to plain HTTP.
`online.keralartc.com` refused the connection. Add a site only after the same
review.


Policy review: 29 September 2026. ALFRED remains a local/LAN application. The
planner sends public place/date/route search parameters, not conversations,
vehicle registrations, private history or photographs, to providers. Put secrets
in untracked `config/local.env`.

Source and native startup now read that file under the selected runtime data
directory. Process variables win over `config/local.env`, which wins over legacy
`.env`; native signing secrets remain in `config/native.env`. Restart the server
and worker after changing provider configuration. The staff usage panel displays
provider/category configuration status without credentials.

The existing planning session, research outbox, revision checks and evidence
models remain. `services/travel/cache.py` uses `VerifiedExternalInsight` for
normalized results and `TravelProviderState` / `TravelProviderRequest` for shared
leases, backoff, application budgets and usage. Fresh cache results are
RECENTLY_VERIFIED; expired fallback is CACHED with UNKNOWN confidence. LIVE means
a successful current API response, never guaranteed real-world conditions.

Money normalization preserves provider amounts as decimal strings, without assuming
that every currency has two decimal places. Values must be finite, nonnegative and
below the numerical input bounds in their supplied currency (one billion for the shared helper;
100 million for the selected whole-trip INR quote list). Quote serialization accepts
at most 28 fractional digits; excessive exponent expansion is rejected, not rounded.
Adapter normalization errors surface as `malformed_response`. Current compatible
selected quotes remain separate evidence and never replace estimated allowances.

Owner decision 2026-11-14: Google is the one travel data source wherever Google has the data, so one key
covers the map, place names, places, hotels, destinations, routes and weather. Flights wait for Skyscanner.
The key goes in Settings > Online services (or `TRAVEL_GOOGLE_MAPS_API_KEY` in `config/local.env`) and is
sent only in the `X-Goog-Api-Key` header. On that key enable **Map Tiles API, Places API (New), Routes API
and Weather API**; Geocoding is not needed because Places text search finds place names.

| Category | Adapter / configuration | Cache | Terms and limitations |
| --- | --- | --- | --- |
| Map | Google Map Tiles (2D roadmap) | Browser, one day | App cap 3000 tiles a day; offline country maps (Protomaps) are used only when Google tiles are missing or fail |
| Place names | `google_places`: Places text search | 1 day; the chosen place's coordinates stay in the open chat for 30 days | Ambiguous names ask you to choose |
| Places and hotels | `google_places_nearby`, `google_lodging`: Places nearby search | 1 day | Listings, ratings and price level only; no room rates or availability |
| Destination ideas | `google_destinations`: Places text search in a box around the start city | 1 day | Google Maps listings, not an official list; seed catalogue fallback |
| Routing | `google_routes`: Routes API | 1 hour | Two-wheeler, car or walking; up to three alternatives; distance and time only, no line on a non-Google map (Google terms); car routes also carry Google's FASTag toll estimate (Enterprise billing; India coverage unconfirmed, so "no tolls reported" keeps the budget allowance); motorcycle legality and closures unverified |
| Weather | `google_weather`: Weather API daily forecast | 2 hours | Today and the next nine days only; trips further out show "not checked". Official warnings: see the row below |
| Official alerts | `ndma_sachet`: NDMA SACHET CAP feed (state feed, else national), each alert's polygon matched on this PC | 30 minutes | Trips starting within three days; feed says "public domain"; only the state name is sent; expired, cancelled and exercise alerts dropped; a failed read says "not checked", never "none" |
| Flights | `skyscanner`: Flights Live Prices v3; `TRAVEL_SKYSCANNER_API_KEY` | 15 minutes | Waiting for Skyscanner partner approval, which Skyscanner gives to "an established business with a large audience (over 100k monthly traffic)", so a personal app is unlikely to qualify; Amadeus below is the practical source. Until a key exists each trip shows a Google Flights link |
| Flights (first when its key is saved) | `google_flights`: Google Flights through SerpApi, `GET https://serpapi.com/search?engine=google_flights`; `TRAVEL_SERPAPI_API_KEY` (each person's own, Settings > Online services; owner request 2026-12-02) | 1 hour | Every airline Google Flights shows, IndiGo, Akasa, SpiceJet and Air India Express included; one search per trip: outbound flights at Google's price for the whole trip, return flights not fetched. ALFRED keeps to 200 searches a month (free plan 250; cached repeats within an hour are free); Skyscanner, then Amadeus, answer when it fails, is over the cap or finds nothing. Only airport codes, dates, traveller count, cabin and the key are sent |
| Flights (when no SerpApi or Skyscanner key, or they find nothing) | `amadeus`: free Amadeus Travel Builder beta, `GET /api/v3/search/`; `TRAVEL_AMADEUS_API_KEY` | 15 minutes | Some airlines only; of Indian airlines only Air India (live check 2026-11-19; no IndiGo, Akasa, SpiceJet or Air India Express); search only, the airline's own link to buy |
| Permits | Dated official references | 6 hours near departure, otherwise 24 hours | No authorized live permit inventory API verified; opening remains unverified |
| Indian rail | Unavailable boundary | None | Authorized agreement/API required; timetable never implies seats, waitlist or fare |
| Bus | Reviewed state-operator links and a search link | None | No live inventory integration; availability unknown |

Every Google provider shares the app caps in code (10 a minute, 60 an hour, 200 a day, 3000 a month each),
well inside Google's monthly free usage. Removed on 2026-11-14 and no longer called: openrouteservice,
Valhalla, Open-Meteo forecast and geocoding, Overpass, Wikivoyage/Wikipedia, Brave, SearXNG, Duffel and Travelpayouts. Their old
keys in `config/local.env` are ignored and can be deleted. One Open-Meteo use remains: the archive API gives
same-dates climate for trips past Google's ten days (`weather.py::OpenMeteoClimate`). Its free tier is for
non-commercial use only and the data is CC BY 4.0, which fits a personal app; a paid plan is needed if ALFRED is ever sold.

#### Skyscanner live fares (not available)

Skyscanner's Travel API is only for established businesses with large traffic, so ALFRED cannot get a key
(checked 2026-11-26). Skyscanner stays a website link. The adapter (`providers/transport.py::SkyscannerFlights`)
and the Settings > Online services > Skyscanner field remain, and are used only if a key is ever pasted there.

#### Amadeus Travel Builder (free beta, added 2026-11-19)

1. Request a key with Amadeus's [access form](https://eu1.ironcladapp.com/public-launch/6aaa463f6f95614fe0f6db9d)
   (accepts the [Travel Builder terms](https://amadeus.com/en/policies/travel-builder/terms)); the key arrives by
   email. Beta seats are limited.
2. Paste it in Settings > Online services > Amadeus Travel Builder. It is used only while no Skyscanner key is set.
3. ALFRED sends only airport codes, dates, traveller count and cabin (`GET https://api.amadeus.com/api/v3/search/`,
   key in the `X-API-Key` header, at most five offers per airline) and shows the ten cheapest offers in INR, with
   local airport times as returned and the airline's own link. Offers in another currency are left out, never
   converted. Nothing is booked. The terms allow only caching needed to run, so offers expire after 15 minutes and
   a 15-minute cleanup (`travel/short_keep.py`) removes expired ones from the provider cache, research evidence,
   planning chats and saved plans, keeping only the search itself (airports, dates, travellers).
4. The terms say access is free, may be limited or ended by Amadeus at any time, and forbid using the data to
   train AI. The adapter (`providers/transport.py::AmadeusFlights`) is tested against fixtures and UNVERIFIED
   against a live key until the live check below.
5. Live check 2026-11-19 (owner's key, one adult, economy, 19 December 2026): offers on all six routes, all in INR with
   airline links and correct local times. Domestic (BLR-DEL, BLR-GOI, DEL-BOM, BLR-CCU): Air India non-stops plus
   Qatar Airways and Saudia offers routed through their hubs; IndiGo, Akasa, SpiceJet and Air India Express are not
   Amadeus merchants. International: BLR-DXB answered by 7 airlines, DEL-LHR by 11. About 22 airlines were queried.
6. Automatic airports (2026-11-19): when a plan names no airport codes, ALFRED asks Amadeus for the main airport within
   150 km of the start and of the destination (`GET /v1/reference-data/locations/airports`, coordinates only, `amadeus_airports`,
   kept one day and removed by the same short-keep cleanup) and searches flights between them. Trips under 350 km by
   road are not flight-searched and are listed as "not searched", not as missing data. Amadeus Travel Builder has no
   hotel search, so hotels stay on Google.

Choose a displayed route explicitly before using it in a draft. Selection checks
the owned session revision, route identity and source timestamps. An expired or
changed result requires rechecking; a missing confirmed choice is not silently
replaced. Selection recalculates allowances through the existing Decimal budget
service and rebuilds that destination's draft days. Save explicitly afterwards.
Home-to-destination geometries cannot be selected as inter-stop legs in a
multi-stop itinerary. Distinct geometries do not establish distinct legal roads;
motorcycle legality, closures, traffic, scenic quality and corridor stops remain
unverified. Local synthetic acceptance does not establish live-provider coverage.

### Motorcycle restriction references

The Travel route panel can retain an owner's reviewed **public reference** for
one exact route and trip context. This is a local manual workflow: no provider is
activated and no page is fetched, scraped or authenticated. It accepts only
HTTPS `.gov.in`/`.nic.in` links, a road/segment, a supporting quotation and either
`PROHIBITED` or `CONDITIONAL`. The owner must explicitly attest that the quote
applies to the displayed route, motorcycle mode and dates. Permission for the
whole route is unsupported. The host policy is deliberately limited to Indian
government reference domains; matching a host is not independent authentication.

| Status | Meaning |
| --- | --- |
| VERIFIED | A consistent current reference was reviewed by this owner for this route/context. It is not independently verified law or whole-route clearance. |
| UNKNOWN | No matching reviewed evidence, withdrawal, conflicting claims, changed context or an invalid receipt. |
| STALE | The retained review expired; the quote is historical and supplies no current restriction conclusion. |
| UNAVAILABLE | Current routing/identity is absent, expired or unsupported, so the reference cannot establish a current route conclusion. |

`motorcycle_legal` always remains `UNKNOWN`. A car route, absence of a prohibition,
highway avoidance or a manually reviewed reference never establishes motorcycle
permission. No live closures, scenic quality, authority authenticity or future
travel clearance is certified. Refresh before relying on a dated display;
statuses are revalidated on every session read and submission.

The existing owned planner-session POST accepts `action=restriction_review`,
`revision`, `candidate_index`, `route_id`, `restriction`, `road`, `quote`,
`source_url`, `checked_at`, `expires_at` and `reviewed=true`. Check/expiry must
be timezone-aware, current and at most 24 hours apart; times normalize to UTC
before receipt hashing. Quotes are limited to 1,200 characters, road labels to
160, URLs to 1,000, retained rows to 20 per route/context and 100 per session.
Unknown fields, clearance claims, changed routes, active research, unreviewed or
expired references are rejected. Failed submissions retain the input draft.

`action=restriction_withdraw` takes the current `revision` and an owned
`evidence_id`. It withdraws the review while retaining its quotation/source and
records a timestamped conversation event. Corrections require a new review;
receipt mismatches are not promoted. References in `TravelResearchEvidence` stay
session/owner-scoped, including when another session has identical geometry.
Route geometry/profile/constraints and trip inputs/dates are bound into the
receipt scope. Reads and reviews never mutate canonical finance, itinerary days
or saved-plan allowances. Existing account/session cascades remain unchanged.

Maps use provider-neutral GeoJSON. Google tiles show Google's attribution; offline OpenStreetMap
files show "© OpenStreetMap contributors, Protomaps".

Permit references are evidence, not access clearance. The dated Chembra
reference points to [Kerala Tourism](https://www.keralatourism.org/destination/chembra-peak-wayanad/508/).
No page contents or booking inventory are scraped. Kerala Tourism's
[copyright terms](https://www.keralatourism.org/copyright) restrict reuse;
the forest booking site's terms do not establish an open inventory API.
Verify opening, quota, fees, ID and restrictions directly with the authority.

Google (checked 2026-11-13): map tiles read the key from the `X-Goog-Api-Key` header; 2D tiles have
100,000 free requests a month (700,000 for India-billed accounts), and ALFRED caps them at 3000 a day.
Places nearby and lodging ask only for Nearby Search Pro fields.

Amadeus Self-Service was rejected for a new integration: the current
[official portal](https://developers.amadeus.com/self-service/category/hotels)
states that Self-Service was decommissioned on July 17. Old indexed tutorials
and historical free quotas are not treated as current availability.

Indian rail live inventory is unsupported without an authorized provider.
IRCTC publishes an [information enquiry integration policy](https://contents.irctc.co.in/en/TIES_Policy.pdf);
this is not an open anonymous seat API. A future adapter needs its actual
agreement, schema, limits and credentials. Do not substitute unofficial scraping.

## Travel intelligence acceptance criteria


Criteria for the [roadmap](#travel-implementation-roadmap-p0p7) tasks. Passing them makes a task **locally accepted**,
not owner accepted and not a promoted requirement. Every test uses synthetic fixtures; no test touches the owner's
runtime at `F:\ALFRED` or a live key.

### Rules for every task

1. **Provenance:** each shown fact names its source, links an official HTTPS page, and carries retrieved-at and
   expires-at times. The freshness label is one of the existing set (LIVE … UNKNOWN).
2. **Abstention:** if a source is off, failing, stale, over budget or not approved, the UI says "not checked" or
   "unknown". It never says "no warnings", "no permit needed", "no tolls" or "road is legal".
3. **No silent actions:** nothing is booked, paid, applied for or sent. Links open only after the owner clicks them.
4. **Privacy:** only place, coordinates, dates and public route parameters leave the PC. Never names, chats,
   documents, vehicle numbers or bookings.
5. **Budgets:** every network call goes through the existing provider lease, backoff and minute/hour/day/month caps.
   A forced refresh is still budgeted.
6. **Licence:** attribution is shown as listed in [Travel data licensing](#travel-data-licensing). Data with an
   unknown licence is not bundled in the installer.
7. **Security:** untrusted XML and JSON are size-bounded and parsed without entity expansion. Links pass
   `normalized_link`. Every new view is owner-scoped and CSRF-protected.
8. **Quality gates:** zero skipped tests in the touched modules. Browser checks pass axe in light and dark at desktop
   width with keyboard focus. `scripts/project_execution.py --check` passes. The CI duration file is updated for any
   new browser test.
9. **Money:** any cost (tolls, fees) is a Decimal string in the stated currency and never converted for calculations
   (the owner's currency contract). Travel never writes finance records.

### Per task

| ID | Task | Pass when |
| --- | --- | --- |
| A0 | Docs drift | The three stale rows are corrected; the TRAVEL-12 next step names Amadeus as the practical source; tracker check passes; counts unchanged |
| A1 | SACHET alerts | (a) A fixture with an active Karnataka alert covering the destination shows severity, event, agency, times and link. (b) Expired, out-of-area and malformed alerts are not shown. (c) A feed timeout shows "official warnings not checked". (d) Entity-expansion XML is refused. (e) Evidence is owner-scoped. (f) Browser block passes axe in light and dark. (g) A person confirms the live feed URL and records the check date |
| A2 | IMD | (a) Off by default; with the grant off, no request is sent. (b) Fixture district warning and nowcast parse correctly. (c) A 403 shows "IMD not reachable from this connection". (d) Budget caps hold. (e) The owner runs one live check from the whitelisted IP and compares it with mausam.imd.gov.in |
| A3 | Reference data | (a) Plazas within the corridor are counted from the fixture route, and the UI says "fees not known". (b) A toll amount appears only from a provider that returned one, labelled an estimate. (c) Each file shows `checked_on`; after 180 days it is labelled stale. (d) The monument badge requires name plus distance under 1 km. (e) Licences are confirmed by a person before bundling |
| A4 | Permits | (a) Every entry has an official HTTPS host, a quote, a reviewed date and a booking link. (b) It turns STALE after its window. (c) The PAP/RAP note appears only for a traveller flagged as a foreign national. (d) The drone note links to DigitalSky and says a UIN may be needed. (e) No permit is ever shown as granted or available |
| A5 | Bengaluru transit | (a) Five synthetic city trips return Google Transit legs or "not available". (b) Only an official GTFS feed with a licence is imported. (c) The timetable is labelled "scheduled, not live" |
| A6 | Local routing | (a) The owner decision is recorded. (b) The fallback order is Google, then local, then "no route". (c) A local route carries OSM attribution and is drawn only on the offline map. (d) `motorcycle_legal` stays UNKNOWN. (e) Package size, RAM use and graph build time are measured on the owner's PC and recorded. (f) Smart App Control does not block the bundled runtime |
| A7 | Held items | Existing tests still show TRAVEL-11/12/13 as BLOCKED_EXTERNAL and TRAVEL-14 deferred, with reviewed links only |

### Owner acceptance (after local acceptance)

For A1–A6 the owner opens one real trip (Bengaluru to Chikkamagaluru by motorcycle is the suggested scenario) and
compares each new section with the official site it links. They then answer "Works" or describe what is wrong.
Only then may the related PROJECT_STATUS row move, and only for the scope checked.

## Travel data licensing


Checked 2026-11-25. This is not legal advice. Where an official page could not be read, the row says so, and that
licence must be read by a person before the data is used.

| Source | Licence or terms | Attribution ALFRED must show | Offline or caching | Redistribution | AI training | ALFRED today |
| --- | --- | --- | --- | --- | --- | --- |
| OpenStreetMap data (Geofabrik extracts) | ODbL 1.0 | "© OpenStreetMap contributors", linked to openstreetmap.org/copyright, in a map corner | Allowed | An adapted database used publicly must be offered under ODbL | OSMF: a "substantial extraction" training set is a Derivative Database | Not used directly |
| Protomaps builds | "ODbL Produced Work (OpenStreetMap attribution required)" | "© OpenStreetMap contributors, Protomaps" | Copy the tileset; hotlinking discouraged | Through ODbL terms | As OSM | Used; attribution present |
| OSM tile server | OSMF tile usage policy | As OSM | **Offline and "download country" prohibited** | No | n/a | Not used, correctly |
| dr5hn world dataset | ODbL-1.0 (`static/vendor/world/LICENSE`) | As listed in that LICENSE | Bundled | ODbL | n/a | Bundled |
| Google Maps Platform (tiles, Places, Routes, Weather, Air Quality) | Google Maps Platform terms | "Powered by Google" / Google logo | Restricted. Place IDs for good; coordinates up to 30 days; the Geocoding API's address and position for good, per person; other content at most 1 day, and never in a saved trip or an export | No | Not allowed (Google terms; not re-read here) | Complies per the provider policy above |
| Government Open Data License – India (data.gov.in, AIKOSH) | GODL-India, gazetted 13 Feb 2017 | Licensor's attribution string | Allowed | Allowed, commercial and non-commercial (secondary summaries) | Not stated | Unused. **Read the official page by hand (403 to automated reads)** |
| IMD API | Not stated publicly; AWS data has a no-commercial-use rule | IMD as source (assumed; confirm in the grant) | Ask in the request | Assume no | Assume no | Unused |
| NDMA SACHET CAP | Not stated | "Source: NDMA SACHET" plus the issuing agency in each CAP alert | Short cache until the alert's `expires` | Link to the alert, no bulk republishing | Not stated; keep out of training | Unused |
| Open-Meteo | Free API for non-commercial use only; data CC BY 4.0 | "Weather data by Open-Meteo.com" (confirm on /en/licence) | Allowed | CC BY 4.0 | Not stated | Climate in use; personal use fits |
| USGS earthquakes | US federal public domain (not re-read) | "USGS" as courtesy | Allowed | Allowed | Allowed | In use |
| Nager.Date | Per its site (not re-read) | Link | Short cache | Not checked | Not checked | In use |
| Amadeus Travel Builder | Travel Builder terms (signed 2026-11-19) | Airline's own link; no Amadeus branding misuse | Only caching needed to run; ALFRED purges after 15 minutes | No bundling | **Forbidden** | Complies (`short_keep.py`) |
| Skyscanner Travel API | Partner terms (not granted) | Skyscanner attribution if granted | Per contract | No | Per contract | Adapter waiting |
| AeroDataBox | RapidAPI plan terms (not re-read) | Per plan | Short | No | Not checked | In use, per person |
| ASI monument list | Not stated | "Archaeological Survey of India" | Possible | **Unknown; do not bundle until confirmed** | Unknown | Unused |
| NPCI Plaza Master PDFs | Not stated | "NPCI NETC Plaza Master, [month]" | Possible | **Unknown; keep it a dated local reference** | Unknown | Unused |
| MoRTH accident reports | Not stated (government publication) | "MoRTH, Road Accidents in India [year]" | Possible | Quote figures, not whole tables | Unknown | Unused |
| Survey of India maps | Geospatial Data Guidelines 2021, NGP 2022, product licence | As the licence says | Per licence | Usually restricted | Unknown | Unused |
| Bhuvan | Not read | Per terms | Unknown | Unknown | Unknown | Unused |
| State portals (ILP, Aranya Vihaara, KSRTC, ASI tickets) | Website terms | Name and link the portal | Store only our own dated quote and link | Never mirror pages | No | Dated references only |

### Rules that follow for ALFRED

1. Show OSM attribution on every offline map, every self-hosted route and every GPX export built from OSM data.
2. Never draw a Google route on the offline map; that is already enforced.
3. Keep anything without a stated reuse licence (ASI, NPCI, MoRTH, SACHET) as a local, dated reference with a source
   link and the date checked. Do not bundle it in the installer until a person confirms the licence.
4. Keep provider content out of local-model training data unless its licence allows it. Amadeus and Google
   forbid it, and the rest are unknown. This narrows the 2026-11-20 training decision for Travel content: training
   uses the owner's chats, not provider payloads.
5. Open-Meteo's free tier is non-commercial. If ALFRED is ever sold or carries ads, it needs a paid plan or another
   source.

## Travel API access matrix


Checked 2026-11-25. The research notes and source links are in the [pinned earlier version](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/TRAVEL.md#travel-intelligence-research-government-apis-access-and-repository-audit).
"In ALFRED" refers to `master` 6a17def. Implemented is not accepted: this table promotes no requirement.

Individual access means a person without a registered company can lawfully get it. Cost is what the official page
states. Where an official page states nothing, the cell says "not stated".

### Tourism and places

| Source | Classification | Individual access | Cost | Quota or limit | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- | --- |
| Google Places (New), text, nearby and photos | PAID_PRODUCTION_API, with monthly free usage | Yes, with a Google Cloud billing account | India: free usage per SKU each month (Essentials 70,000; Pro 35,000; Enterprise 7,000), then per-1,000 rates | App caps 10 a minute, 60 an hour, 200 a day, 3,000 a month | Yes | Keep. TRAVEL-18 owner check |
| data.gov.in OGD API | VERIFIED_FREE_PUBLIC_SERVICE | Yes (sign up, key under My Account) | Free | Not stated | No | P3: pick datasets by hand |
| data.tourism.gov.in | VERIFIED_FREE_PUBLIC_DATASET (statistics) | Yes, no login (secondary) | Free | n/a | No | Postpone; no places data |
| ASI centrally protected monuments PDF | WEBSITE_ONLY (PDF); reuse UNVERIFIED | Yes, to read | Free | n/a | No | P3: dated reference list after licence check |
| Incredible India, Karnataka Tourism, KSTDC, other state portals | WEBSITE_ONLY | Read only | Free | n/a | KSTDC link | Links only |
| Wikivoyage | VERIFIED_FREE_PUBLIC_SERVICE (CC BY-SA) | Yes | Free | API etiquette | Removed 2026-11-14 | None (owner chose Google) |

### Maps

| Source | Classification | Individual access | Cost | Limit | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- | --- |
| Google Map Tiles | PAID_PRODUCTION_API, with free usage | Yes | India free usage 700,000 a month for Map Tiles SKUs | App cap 3,000 tiles a day | Yes (proxy) | Keep |
| Protomaps daily OSM build | VERIFIED_FREE_PUBLIC_DATASET (ODbL Produced Work) | Yes | Free; "hotlinking … discouraged" | Builds kept one week | Yes (offline country maps) | Keep; recheck attribution text |
| OSM tile.openstreetmap.org | VERIFIED_FREE_PUBLIC_SERVICE, no offline or bulk use | Yes | Free | Tile policy | No | Never use for offline |
| Geofabrik OSM extracts | VERIFIED_FREE_PUBLIC_DATASET (ODbL) | Yes | Free | n/a | No | P6 input |
| Bhuvan APIs (geocode, routing, LULC) | UNVERIFIED (service list official; token and terms not read) | Registration claimed optional for viewing; APIs need a token (secondary) | Not stated | Not stated | No | Register and read the terms before any decision |
| Survey of India online maps | WEBSITE_ONLY (store); "G2G Free, G2P Paid" | Yes, individual registration | Paid for the public (prices not checked) | n/a | No | Postpone |

### Routing (self-hosted software, not providers)

| Engine | Licence | Windows | Cost | Next action |
| --- | --- | --- | --- | --- |
| GraphHopper | Apache-2.0 (do not ship the AGPL Maps UI) | Native, Java 17 or later | Free; the PC's RAM and disk | P6, if the owner reverses "Google is the only router" |
| Valhalla | MIT | vcpkg build, incomplete | Free | Fallback candidate |
| OSRM | BSD-2-Clause | Build notes, stale Docker images | Free | Not recommended |
| Google Routes and Transit | PAID_PRODUCTION_API, with free usage | Yes | Free usage per SKU | In ALFRED; keep |

### Weather and safety

| Source | Classification | Individual access | Cost | Limit | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- | --- |
| IMD API platform (district warnings, nowcast, city forecast, highway warnings) | RESTRICTED_PRODUCTION_API (IP whitelist through a form and email) | Unclear: the form takes "external" users and one public IP; terms not stated | Not stated | Not stated | No | P2: owner applies if they have a static IP |
| NDMA SACHET CAP RSS (India and per state) | VERIFIED_FREE_PUBLIC_SERVICE (RSS is an official channel; exact URL to confirm) | Yes, no key | Free | Not stated | No | **P1: build first** |
| CWC flood forecasts (ffs.india-water.gov.in) | WEBSITE_ONLY (API for state nodal officers) | Read only | Free | n/a | No | Link; send the CWC email |
| KSNDMC / Varuna Mitra | WEBSITE_ONLY | Read only | Free | n/a | No | Link; send the KSNDMC email |
| Google Weather | PAID_PRODUCTION_API, with free usage | Yes | Free usage per SKU | 10 days ahead | Yes | Keep |
| Open-Meteo archive | VERIFIED_FREE_PUBLIC_SERVICE, **non-commercial only**, CC BY 4.0 | Yes | Free | 600 a minute, 5,000 an hour, 10,000 a day, 300,000 a month | Yes (climate) | Fix the doc drift (P0) |
| USGS earthquakes | VERIFIED_FREE_PUBLIC_SERVICE | Yes | Free | Not checked here | Yes | Keep |
| Google Air Quality | PAID_PRODUCTION_API, with free usage | Yes | Free usage per SKU | | Yes | Keep |

### Road safety and tolls

| Source | Classification | Individual access | Cost | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- |
| MoRTH Road Accidents in India (annual PDFs) | VERIFIED_FREE_PUBLIC_DATASET (aggregate; no black-spot locations) | Yes | Free | No | P3: state-level context line only |
| data.gov.in state top-ten black spots, 2016–18 | VERIFIED_FREE_PUBLIC_DATASET | Yes | Free | No | P3, labelled dated |
| NHAI TIS (tis.nhai.gov.in) | WEBSITE_ONLY (undocumented JSON is not an API) | Read only | Free | No | Link; no scraping |
| NPCI NETC Plaza Master PDFs | VERIFIED_FREE_PUBLIC_DATASET (plaza locations, no fees; licence not stated) | Yes | Free | No | P3: plazas near the route, "fees not known" |
| NETC FASTag APIs | RESTRICTED_PRODUCTION_API (banks and acquirers) | No | n/a | No | Unavailable |
| Google Routes toll estimate | PAID_PRODUCTION_API; `IN_FASTAG` pass documented, India coverage **UNVERIFIED** | Yes (user's Google key) | Compute Routes Enterprise SKU | Yes, car routes (2026-11-26) | Estimate only; "not reported" is never shown as toll-free |
| MoRTH VAHAN / SARATHI (Data Sharing Policy 2025) | RESTRICTED_PRODUCTION_API | No | n/a | No | Not needed; unavailable |

### Bus, train and flights

| Source | Classification | Individual access | Cost | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- |
| KSRTC, Kerala RTC, TNSTC, TGSRTC | WEBSITE_ONLY | Book on the site | Ticket price | Allow-list links | Keep; TRAVEL-14 deferred |
| BMTC / BMRCL GTFS | UNVERIFIED (no official public feed found) | Unknown | n/a | Google Transit | P5: email; use Google Transit meanwhile |
| Delhi Open Transit Data | VERIFIED_FREE_PUBLIC_DATASET (static GTFS); realtime needs a key (terms unread) | Static: yes. Realtime: not stated | Free | No | Postpone (not Karnataka) |
| NTES (CRIS) | WEBSITE_ONLY | Read only | Free | Link | Keep link |
| data.gov.in railway timetable | UNVERIFIED (listing stale) | Yes | Free | No | Postpone |
| IRCTC rail e-ticketing (PSPs and agents) | RESTRICTED_PRODUCTION_API | No (business, KYC, PSP contract) | PSP-specific fees | Link | Unavailable; TRAVEL-13 stays BLOCKED_EXTERNAL |
| Skyscanner Travel API | RESTRICTED_PRODUCTION_API ("established business", over 100k monthly traffic) | Unlikely | Free if approved (secondary) | Adapter waits for a key | Re-scope TRAVEL-12 next step to Amadeus |
| SerpApi Google Flights | VERIFIED_PRODUCTION_API (third-party reader of Google Flights' public results; free plan 250 searches a month, no API attribution rule; SerpApi keeps search data 31 days) | Yes (sign up with Google or GitHub) | Free plan; ALFRED caps at 200 a month | Yes (owner 2026-12-02, for IndiGo and other low-cost Indian airlines) | Keep; first flight source when its key is saved |
| Amadeus Travel Builder (beta) | VERIFIED_PRODUCTION_API (search only; no AI training; short cache) | Yes (owner holds a key) | Free beta | Yes | Keep; low-cost Indian airlines not covered |
| AeroDataBox (RapidAPI) | PAID_PRODUCTION_API (freemium, per person; tiers not checked) | Yes | Per the RapidAPI plan | Yes (booked-flight status) | Keep |
| AAI | WEBSITE_ONLY; AIKOSH flight-schedule dataset UNVERIFIED | Read only | Free | No | Postpone |

### Permits

| Source | Classification | Individual access | Cost | In ALFRED | Next action |
| --- | --- | --- | --- | --- | --- |
| Arunachal e-ILP, Nagaland, Manipur, Mizoram ILP; Lakshadweep e-permit | WEBSITE_ONLY | Apply on the site | Per portal | Dated references | Keep; review dates |
| Karnataka Aranya Vihaara (treks) | WEBSITE_ONLY | Login and booking | Varies by zone and group | Kudremukh only | P4: more treks as dated references |
| MHA PAP / RAP (foreign nationals; e-FRRO) | WEBSITE_ONLY | Foreign travellers apply | Not stated | No | P4: a note when a traveller is foreign |
| Wildlife safaris and forest stays | WEBSITE_ONLY / UNVERIFIED per park | Book on the site | Varies | No | P4: per-park reviewed links |
| DigitalSky airspace map (DGCA) | WEBSITE_ONLY; API UNVERIFIED | View the map; UIN for drones over 250 g (₹1,000 fee in one guidance excerpt) | Free to view | No | P4: drone note and link |
| API Setu | RESTRICTED (organisation PAN, GST, incorporation, domain email) | No | n/a | No | **Not chosen** (owner 2026-11-25) |

## Travel implementation roadmap (P0–P7)


**Owner approved P0, P1, P3 and P4 on 2026-11-25.** This work is merged into `master`.
P0 done; P1 built (implemented, not accepted); P4 built within what official pages could be read; P3 toll estimates
built from Google Routes on 2026-11-26 (owner's choice), while plazas, road safety and monuments stay unbuilt (see its
status line). P2, P5, P6 and P7 are not approved. Each task extends existing code on
`master` 6a17def; none recreates working providers. Status rules apply: implemented is not accepted, and the 143
original requirements and 13 extensions are tracked separately. Acceptance tests for each task are in
[Travel intelligence acceptance criteria](#travel-intelligence-acceptance-criteria).

Order: P0 → P1 → P3 → P4 are free and need no outside approval. P2 waits for IMD. P5 waits for BMTC and BMRCL. P6
needs an owner decision. P7 holds items that cannot be delivered.

---

### P0 — Fix the docs and tracker drift (no code)

Done 2026-11-25.

### P1 — Official disaster and weather warnings from NDMA SACHET (TRAVEL-16 gap, TRAVEL-15 partly)

- **Scope:** new provider `providers/sachet.py` (class `SachetAlerts`) that reads the national CAP RSS (or the
  Karnataka feed) and the linked CAP 1.2 XML for active alerts. It keeps alerts whose area polygon or circle contains
  or touches the trip's destination and stops. It shows severity, event, issuing agency, effective and expiry time,
  and a link. The provider is added to `proactive.safety_steps` and to the research weather section. Alerts past
  `expires` are dropped.
- **Dependencies:** person-confirmed feed URL and terms (see the licensing doc). The existing `Provider`, cache,
  budget and `public_http` code.
- **Files:** `apps/mobility/services/travel/providers/sachet.py` (new), `proactive.py`, `research.py`,
  `planner_views.py` (provider list), `static/js/travel_planner.js` (one warnings block), `docs/TRAVEL.md`,
  and `tests/test_travel_sachet.py` (new, fixture XML).
- **Database changes:** none. Results go through the existing `VerifiedExternalInsight` cache and
  `TravelResearchEvidence`.
- **Access:** none (no key).
- **Risks:** XML parsing of an untrusted feed (use `defusedxml` if installed, otherwise standard-library parsing with
  entity expansion off and the existing `max_bytes`); CAP areas given as names only (then match by state or district
  name, and say so); feed outages (show "warnings not checked", never "no warnings").
- **Tests:** fixture with an active Karnataka alert, an expired one, one outside the area and a malformed one; a
  billion-laughs XML is refused; budget and backoff reuse; owner isolation of the evidence; browser check of the
  block with axe light and dark.
- **Acceptance:** A1.
- **Status 2026-11-25:** built in `providers/safety.py` (`SachetAlerts`) and `proactive.py` (`official_alert_steps`),
  shown as trip steps within three days of departure, not in the research panel. `tests/test_travel_sachet.py`.
  Live read checked once (a Kerala alert matched a Kozhikode point). Browser check not run. Implemented, not accepted.

### P2 — IMD district warnings, nowcast and highway warnings (after IMD grants access)

- **Scope:** provider `providers/imd.py` for `districtwarning`, `districtnowcast` and `cityforecastloc`, and the NHAI
  highway warnings if granted. It is used only when the owner's IMD grant is configured, and it complements Google
  Weather without replacing it.
- **Dependencies:** IMD whitelisting granted (the email in the research doc) and a **static public IP** on the PC.
  Without both, P2 stays BLOCKED_EXTERNAL.
- **Files:** `providers/imd.py` (new), `research.py`, `proactive.py`, Settings > Online services (one on/off; no key
  if IMD uses only the IP), `docs/TRAVEL.md`, and `tests/test_travel_imd.py` (fixtures from the public
  reference samples).
- **Database changes:** none.
- **Access:** IMD approval, which is per IP. The IMD terms are unknown until the grant arrives.
- **Risks:** a dynamic IP breaks access silently (show "IMD not reachable from this connection"); unknown quotas (use
  a low budget, such as 60 a day); terms may forbid redistribution or caching.
- **Tests:** fixture parsing; a 403 response maps to `ip_not_whitelisted`; budget; no request is sent when the grant
  is off.
- **Acceptance:** A2.

### P3 — Official reference datasets: toll plazas, road safety and monuments

- **Scope:** three dated, local reference files loaded like `world.py`, with no network at run time.
  1. NPCI Plaza Master plazas within about 2 km of the Google route line, shown as "Toll plazas on this route: N (fees
     not known)". Optional: Google Routes toll estimate, **only after Google's docs confirm India coverage**.
  2. MoRTH state road-accident and black-spot context: one line per state crossed, with year and source.
  3. ASI centrally protected monuments in Karnataka as a "protected monument" badge on Google place results that
     match by name and distance.
- **Dependencies:** a person confirms each file's licence (none is stated; see the licensing doc). The owner approves
  data sources under the "rules may be updated" decision.
- **Files:** `apps/mobility/services/travel/reference_data.py` (new), `static/vendor/travel_reference/*.json` (new,
  each with `source`, `checked_on` and licence note), `research.py`, `travel_planner.js`, and
  `tests/test_travel_reference_data.py`.
- **Database changes:** none.
- **Access:** none. A data.gov.in key is needed only if a dataset is pulled through its API rather than downloaded
  once.
- **Risks:** stale data (show `checked_on`; warn after 180 days); PDF tables converted by hand need a checked script
  kept outside the app; name-matching false positives for monuments (require name plus distance under 1 km).
- **Tests:** plaza-near-route geometry; no fee is ever shown; stale-date warning; monument badge positive and negative
  cases.
- **Acceptance:** A3.
- **Status 2026-11-25:** not built. NPCI's plaza PDFs refuse automated downloads (403), so they can only be
  downloaded by a person; Google's toll estimate has an `IN_FASTAG` pass but India pricing coverage is not stated and
  toll requests bill at a higher rate; ASI's list downloads but states no reuse licence, and the repository is public.
  Owner decisions needed: bundle a hand-downloaded NPCI and ASI list despite no stated licence, try Google tolls with
  your key, or drop P3.
- **Status 2026-11-26:** the owner chose Google tolls. Built (implemented, not accepted): car routes from
  `GoogleRoutes` ask for `TOLLS` with the `IN_FASTAG` pass, and each route shows Google's one-way estimate as a
  Decimal in Google's currency. The car budget uses that estimate × 2 for a return trip, or the sum of every leg on a
  multi-stop trip, only when it is in rupees. Otherwise the INR 400 allowance stays and the formula says why. If Google
  reports no tolls, the trip is never called toll-free, because Google does not state its India coverage. Motorcycles
  (national-highway tolls exempt two-wheelers) and detour checks do not ask, so they stay on the cheaper request. Each
  car route request now bills at Google's Compute Routes Enterprise rate. Plaza lists, road-safety lines and the
  monument badge are still not built. Tests: `tests/test_travel_tolls.py`.

### P4 — More permits and drone, foreigner and safari notes (TRAVEL-15)

- **Scope:** extend the `permits.py` reference list (same shape, a person reads each official page):
  - Aranya Vihaara treks beyond Kudremukh.
  - Sikkim and Ladakh, if their official portals are reachable by a person.
  - A PAP/RAP note when a saved traveller is marked as a foreign national.
  - A DigitalSky note and link when "drone" appears in the trip text.
  - Reviewed links for wildlife-safari booking pages.
- **Dependencies:** a person reviews each official page and records `reviewed` dates. This needs no new provider.
- **Files:** `providers/permits.py`, the `travel/understanding.py` keyword for drone, `tests/test_travel_providers.py`
  (permit cases), and `docs/TRAVEL.md`.
- **Database changes:** none, unless "traveller nationality" is new. Check the existing traveller fields first; if a
  column is needed, the migration needs owner approval.
- **Access:** none.
- **Risks:** fire-season closures (show "booking may be closed; check the portal"); permits are never shown as granted.
- **Tests:** every entry has an HTTPS official host, a reviewed date and a stale label after its window; the
  foreign-national note appears only when flagged.
- **Acceptance:** A4.
- **Status 2026-11-25:** Aranya Vihaara treks named on the portal (Kudremukha, Nishani Motte, Nagamale, Netravathi,
  Bandaje, Skandagiri, Kurinjal) and Ladakh (LAHDC: inner line permit for foreign tourists only; fees apply) added.
  Not added because the official pages could not be read on 2026-11-25: Sikkim (expired certificate), Rohtang (domain
  does not resolve), MHA PAP/RAP (expired certificate), DigitalSky (403). Brahmagiri is left out as ambiguous.

### P5 — Bengaluru bus and metro (BMTC, BMRCL)

- **Scope:** check `GoogleTransit` results for BMTC and Namma Metro on five synthetic city trips. If BMTC or BMRCL
  publish an official GTFS feed with a licence, import it offline (stops and routes, then a timetable) as a fallback.
- **Dependencies:** an official feed (the email in the research doc). Community feeds are not used.
- **Files:** only if a feed exists: `services/travel/gtfs.py` (new) and `tests/test_travel_gtfs.py`.
- **Database changes:** possibly a GTFS table set, which would need an owner-approved migration. A packed JSON file
  may be enough.
- **Access:** none, or the operator's terms.
- **Risks:** the feed never appears (Google Transit stays); timetable accuracy.
- **Tests:** GTFS fixture parsing; stop search; "timetable, not live".
- **Acceptance:** A5. Status: BLOCKED_EXTERNAL until a feed exists.

### P6 — Offline routing with self-hosted GraphHopper (owner decision needed)

- **Scope:** a local GraphHopper server (Apache-2.0, Java 17 or later) on a Geofabrik southern-zone or India extract,
  with a motorcycle profile and an optional curvature preference. It is used when Google Routes fails or when offline,
  and draws on the offline map with OSM attribution. It never claims motorcycle legality.
- **Dependencies:** the **owner reverses or narrows the 2026-11-14 "Google is the only router" decision**; a JDK in
  the package (size and licence check, such as Eclipse Temurin GPLv2+CE); disk (an India graph is several GB, not
  measured here) and RAM; the launcher starting and stopping the server; and the existing Valhalla-style
  `TRAVEL_*_URL` pattern (removed 2026-11-14, recoverable from git).
- **Files:** `providers/routing.py` (`LocalGraphHopper`), `routing_chain`, the native launcher and worker scripts,
  Settings > Offline maps (download the routing data per region, size shown first, as offline maps do),
  `tests/test_travel_local_routing.py`, and `docs/TRAVEL.md`.
- **Database changes:** none.
- **Access:** none (OSM data, ODbL).
- **Risks:** installer size and RAM on a modest PC; graph build time (minutes to hours); the Smart App Control and
  unsigned-installer limits (no paid signing, so a bundled Java may be blocked: test first); stale OSM data.
- **Tests:** fixture HTTP responses; fallback order Google → local → "no route"; attribution present; local route
  never drawn on Google tiles and Google route never drawn on the offline map.
- **Acceptance:** A6.

### P7 — Not deliverable now (hold; no code)

| Item | Why | Re-open when |
| --- | --- | --- |
| TRAVEL-13 train seats, fares and waitlist (IRCTC, CRIS) | PSP or agent contract, business KYC | The owner has a business and signs with a PSP |
| TRAVEL-14 bus live inventory | No public RTC API; aggregators are commercial | An operator publishes an API |
| TRAVEL-11 hotel live rates | Google Places has no rates; Amadeus Travel Builder has no hotels | An approved free hotel API exists |
| Skyscanner live fares | Business with over 100k monthly traffic | Unlikely; Amadeus covers search |
| FASTag balance or toll charges | NETC is for banks and acquirers only | Never for individuals |
| VAHAN / SARATHI lookups | Authorised entities only; personal data | Not needed |
| API Setu documents | Needs GST and an organisation (owner said no on 2026-11-25) | The owner registers a business |
| CWC flood API | State nodal officers only | CWC answers the email with "yes" |
| Live permit availability or closures | No official API exists | A state publishes one |

- **Database changes:** none. **Tests:** existing tests already show that these stay "unavailable" with links.

## Travel intelligence research: government APIs, access and repository audit

The full research of 2026-11-25 (repository audit, findings per source and the source list) is in the
[pinned earlier version](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/TRAVEL.md#travel-intelligence-research-government-apis-access-and-repository-audit).
The [access matrix](#travel-api-access-matrix) and the [roadmap](#travel-implementation-roadmap-p0p7) carry its results.
What the owner may still need is below.

### Individual-developer access (no registered company)

| Can do now, free | Needs a person to apply | Needs a business | Paid |
| --- | --- | --- | --- |
| data.gov.in key; NDMA SACHET RSS; NPCI plaza PDFs; MoRTH reports; ASI list; Geofabrik and Protomaps OSM data; GraphHopper, OSRM and Valhalla software; Open-Meteo (non-commercial); USGS; Nager.Date | IMD whitelisting (email plus a static IP); Bhuvan token (registration); Survey of India portal account; Delhi OTD realtime key; DigitalSky UIN (only if flying a drone); Amadeus Travel Builder (done) | Skyscanner Travel API; IRCTC/PSP API; VAHAN/SARATHI; API Setu; NETC FASTag; CWC API (state nodal officers) | Google Maps Platform beyond the India free usage (70,000 Essentials, 35,000 Pro and 7,000 Enterprise requests a month per SKU); AeroDataBox beyond its free tier; Survey of India G2P products |

#### Application checklist (for the owner, when approved)

1. **data.gov.in:** sign up with your email, open My Account, copy the API key and put it in Settings (free keys ship
   encrypted; this one is personal). Keep the GODL-India attribution string with any dataset used.
2. **IMD:** confirm whether your connection has a fixed public IP (ask your ISP; a static IP is often a paid add-on).
   Without one, stop here. With one, send the IMD request form, then the email below.
3. **Bhuvan:** register at bhuvan.nrsc.gov.in, read the API terms page, and record the token lifetime and any
   usage cap before any code is written.
4. **Delhi OTD (only for a Delhi trip):** read the terms PDF and request a realtime key.
5. **BMTC and BMRCL:** send the request below, and use Google Transit until an official feed exists.
6. **CWC and KSNDMC:** send the request below (expect "no" for individuals), and link the websites meanwhile.

#### Draft emails (send only after approval; fill the brackets yourself)

**IMD API whitelisting.** To: the address IMD gives after the form (not stated publicly). Subject: Request for IMD API
access for a personal travel safety application.

> Dear Sir/Madam, I am an individual developer building a personal, non-commercial desktop application that warns a
> traveller of IMD district warnings and nowcasts for the places on their own trip. I request access to
> `districtwarning`, `districtnowcast` and `cityforecastloc` from public IP [static IP]. Expected use: at most
> [N] requests a day, cached for [hours], attributed to IMD and never resold or redistributed. Please let me know the
> usage terms, any rate limit and whether an individual can be whitelisted. Regards, [name], [city].

**CWC flood forecast data.** To: the CWC Flood Forecast Monitoring Directorate (address from cwc.gov.in). Subject:
Access to flood forecast data for personal travel safety.

> Dear Sir/Madam, I build a personal, non-commercial travel planner. Is the API mentioned for state nodal officers
> available to individuals? If not, may I show a link to ffs.india-water.gov.in station pages beside a trip near a
> forecast station? Regards, [name].

**BMTC / BMRCL GTFS.** To: the BMTC and BMRCL public information officers. Subject: Public GTFS feed for Bengaluru bus
and metro.

> Dear Sir/Madam, the June 2024 announcement said BMTC and BMRCL would publish GTFS data on a public portal. Could you
> share the official download location and licence? I would use it offline in a personal, non-commercial trip
> planner, with attribution. Regards, [name].

**KSNDMC.** To: KSNDMC (ksndmc.org contact page). Subject: Programmatic access to rainfall forecasts.

> Dear Sir/Madam, is there a documented feed or API for the 24–72 hour rainfall forecasts or alerts? I build a personal,
> non-commercial travel planner and would attribute KSNDMC. Regards, [name].

No draft is given for Skyscanner, IRCTC, VAHAN, API Setu or FASTag: each requires a business, which the owner has
said they do not have.

## Hotel prices and availability

Hotels come from Google only (owner decision). Google Places gives listings and attributed photos, but no room
prices or availability. The planner shows dated hotel searches and hands over to the booking website; nothing is
booked. Expired hotel evidence never shows old prices as current. Live hotel rates stay on hold (see P7 above).
Earlier notes on Nuitée Connect, Booking.com and Expedia Rapid are in the
[pinned earlier version](https://github.com/sourabh48/alfred_ai/blob/ef25bdcd26f231b9719b4daa7538d4073b543cdb/docs/TRAVEL.md#connecting-current-hotel-prices-and-availability).
