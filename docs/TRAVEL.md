# Travel

The Travel planner, its providers, data licensing, acceptance criteria and roadmap.

## Chat-first Travel Planner

_Moved from `docs/TRAVEL_PLANNER.md` on 2026-12-03._

M16 development update: bounded provider-request retention, source/native cleanup
and category-specific refresh/date invalidation are implemented in the isolated
worktree. Current validation is in [Project Status](PROJECT_STATUS.md); a new full
integrated/package acceptance remains pending. See [retention policy](TRAVEL.md#travel-provider-policy-and-architecture)
and [selective refresh](TRAVEL.md#travel-provider-policy-and-architecture).
The dated deployed M15 scope below is unchanged.

**Current integrated scope — 2026-10-15:** Structured Travel conversation/preferences, saved plans, source freshness, estimates, day edits and map geometry are in deployed M15 source. General LLM trip reasoning, broad candidate/show-more pools, true alternate/scenic routes, verified bike legality and road-network detours remain partial. Photos are not video/social publication. Hotels/flights are disabled without approved provider access; rail/bus/permit links are not live inventory. T09/M16 development progress is recorded above; it has not been deployed. [Feature matrix](PROJECT_STATUS.md), [provider register](INTEGRATIONS.md#alfred-external-integration-register).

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
  within 15 days of departure. Rechecks preserve itinerary edits. In M16 development,
  narrow follow-ups reuse unrelated caches; date edits invalidate dated offers and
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
prices come from Amadeus Travel Builder, or Skyscanner if a partner key is ever granted (a Google Flights link when neither is set). See [provider configuration and limits](TRAVEL.md#travel-provider-policy-and-architecture). Their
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
[research](TRAVEL.md#travel-intelligence-research-government-apis-access-and-repository-audit), the [access matrix](TRAVEL.md#travel-api-access-matrix),
[licensing](TRAVEL.md#travel-data-licensing), the [roadmap](TRAVEL.md#travel-implementation-roadmap-p0p7) and the
[acceptance criteria](TRAVEL.md#travel-intelligence-acceptance-criteria) (2026-11-25).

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

_Moved from `docs/TRAVEL_PROVIDERS.md` on 2026-12-03._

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

**Provider status — 2026-10-15:** Code/fixture success is separate from configured and real-live-tested. No new provider credentials/calls were used in this audit. Provider pricing is in the [current register](INTEGRATIONS.md#alfred-external-integration-register); contract-specific limits remain unverified. Keep old dated limits below as historical guidance. Never treat wiki/POIs/link-outs as booking or road-legality evidence.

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
| Place names | `google_places`: Places text search | 30 days (Google allows keeping coordinates 30 days) | Ambiguous names ask you to choose |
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

#### Skyscanner, once the key is approved

1. Apply at the [Skyscanner Travel API](https://www.partners.skyscanner.net/product/travel-api) partner page.
2. When approved, paste the key in Settings > Online services > Skyscanner. Nothing else changes: the
   planner starts showing live fares on the next trip check.
3. ALFRED sends only airport codes, dates, traveller count and cabin (`POST .../flights/live/search/create`,
   then up to two `poll` calls), with the key in the `x-api-key` header. It shows the ten cheapest
   itineraries in INR with the agent's own link. Prices are quotes to recheck; nothing is booked.
4. The adapter (`providers/transport.py::SkyscannerFlights`) follows Skyscanner's v3 documentation and is
   tested against fixtures; it is UNVERIFIED against a live key until the first real search.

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

_Moved from `docs/TRAVEL_ACCEPTANCE_CRITERIA.md` on 2026-12-03._

Criteria for the [roadmap](TRAVEL.md#travel-implementation-roadmap-p0p7) tasks. Passing them makes a task **locally accepted**,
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
6. **Licence:** attribution is shown as listed in [TRAVEL_DATA_LICENSING.md](TRAVEL.md#travel-data-licensing). Data with an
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

_Moved from `docs/TRAVEL_DATA_LICENSING.md` on 2026-12-03._

Checked 2026-11-25. This is not legal advice. Where an official page could not be read, the row says so, and that
licence must be read by a person before the data is used.

| Source | Licence or terms | Attribution ALFRED must show | Offline or caching | Redistribution | AI training | ALFRED today |
| --- | --- | --- | --- | --- | --- | --- |
| OpenStreetMap data (Geofabrik extracts) | ODbL 1.0 | "© OpenStreetMap contributors", linked to openstreetmap.org/copyright, in a map corner | Allowed | An adapted database used publicly must be offered under ODbL | OSMF: a "substantial extraction" training set is a Derivative Database | Not used directly |
| Protomaps builds | "ODbL Produced Work (OpenStreetMap attribution required)" | "© OpenStreetMap contributors, Protomaps" | Copy the tileset; hotlinking discouraged | Through ODbL terms | As OSM | Used; attribution present |
| OSM tile server | OSMF tile usage policy | As OSM | **Offline and "download country" prohibited** | No | n/a | Not used, correctly |
| dr5hn world dataset | ODbL-1.0 (`static/vendor/world/LICENSE`) | As listed in that LICENSE | Bundled | ODbL | n/a | Bundled |
| Google Maps Platform (tiles, Places, Routes, Weather, Air Quality) | Google Maps Platform terms | "Powered by Google" / Google logo | Restricted. Coordinates up to 30 days; other content as the code TTLs set (1 hour for routes, 1 day for places) | No | Not allowed (Google terms; not re-read here) | Complies per TRAVEL_PROVIDERS |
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

_Moved from `docs/TRAVEL_API_ACCESS_MATRIX.md` on 2026-12-03._

Checked 2026-11-25. The evidence and source links are in [TRAVEL_INTELLIGENCE_RESEARCH.md](TRAVEL.md#travel-intelligence-research-government-apis-access-and-repository-audit).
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

_Moved from `docs/TRAVEL_IMPLEMENTATION_ROADMAP.md` on 2026-12-03._

**Owner approved P0, P1, P3 and P4 on 2026-11-25.** Status on branch `work/travel-intel-2026-11-25`:
P0 done; P1 built (implemented, not accepted); P4 built within what official pages could be read; P3 toll estimates
built from Google Routes on 2026-11-26 (owner's choice), while plazas, road safety and monuments stay unbuilt (see its
status line). P2, P5, P6 and P7 are not approved. Each task extends existing code on
`master` 6a17def; none recreates working providers. Status rules apply: implemented is not accepted, and the 143
original requirements and 13 extensions are tracked separately. Acceptance tests for each task are in
[TRAVEL_ACCEPTANCE_CRITERIA.md](TRAVEL.md#travel-intelligence-acceptance-criteria).

Order: P0 → P1 → P3 → P4 are free and need no outside approval. P2 waits for IMD. P5 waits for BMTC and BMRCL. P6
needs an owner decision. P7 holds items that cannot be delivered.

---

### P0 — Fix the docs and tracker drift (no code)

- **Scope:** correct `TRAVEL_PROVIDERS.md` (Open-Meteo archive is still called; non-commercial note);
  `ALFRED_EXTERNAL_INTEGRATIONS.md` Google Maps and Open-Meteo rows; TRAVEL-12 next step (Skyscanner requires an
  established business with over 100k monthly traffic, so Amadeus is the practical source); link the new research
  docs from `TRAVEL_PLANNER.md`.
- **Dependencies:** none. **Files:** the docs above, plus `docs/PROJECT_STATUS.md` TRAVEL-12 "Next" line only.
- **Database changes:** none. **Access:** none.
- **Risks:** editing PROJECT_STATUS by hand can break the tracker check.
- **Tests:** `scripts/project_execution.py --check` passes; counts stay at 85/143 and 0/13.
- **Acceptance:** A0 in the acceptance criteria.
- **Status 2026-11-25:** done.

### P1 — Official disaster and weather warnings from NDMA SACHET (TRAVEL-16 gap, TRAVEL-15 partly)

- **Scope:** new provider `providers/sachet.py` (class `SachetAlerts`) that reads the national CAP RSS (or the
  Karnataka feed) and the linked CAP 1.2 XML for active alerts. It keeps alerts whose area polygon or circle contains
  or touches the trip's destination and stops. It shows severity, event, issuing agency, effective and expiry time,
  and a link. The provider is added to `proactive.safety_steps` and to the research weather section. Alerts past
  `expires` are dropped.
- **Dependencies:** person-confirmed feed URL and terms (see the licensing doc). The existing `Provider`, cache,
  budget and `public_http` code.
- **Files:** `apps/mobility/services/travel/providers/sachet.py` (new), `proactive.py`, `research.py`,
  `planner_views.py` (provider list), `static/js/travel_planner.js` (one warnings block), `docs/TRAVEL_PROVIDERS.md`,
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
  if IMD uses only the IP), `docs/TRAVEL_PROVIDERS.md`, and `tests/test_travel_imd.py` (fixtures from the public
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
  (permit cases), and `docs/TRAVEL_PROVIDERS.md`.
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
  `tests/test_travel_local_routing.py`, and `docs/TRAVEL_PROVIDERS.md`.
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

_Moved from `docs/TRAVEL_INTELLIGENCE_RESEARCH.md` on 2026-12-03._

Research and docs only, 2026-11-25. Nothing was implemented, no migration was changed, nothing was committed or
pushed. No provider was called with a key, and the owner's runtime at `F:\ALFRED` was not touched.

Companion files:
[access matrix](TRAVEL.md#travel-api-access-matrix), [licensing](TRAVEL.md#travel-data-licensing),
[roadmap](TRAVEL.md#travel-implementation-roadmap-p0p7) and [acceptance criteria](TRAVEL.md#travel-intelligence-acceptance-criteria).

### How this was checked

- **Source of truth:** the code audited is `master` at `6a17def` (2026-11-25), read with `git show` and `git grep`.
  These files were first drafted in a stale worktree and then moved to `work/travel-intel-2026-11-25`, cut
  from `master` `6a17def`.
- **Graphify** was skipped (Windows Application Control blocks it), so Grep and Read were used instead.
- **Web evidence:** official pages were preferred. Each claim is marked as checked against an official page,
  official but only partly read, or secondary. Where an official page did not state a fact, it is called
  **not stated**. No endpoint, price, quota or approval rule was invented. A website is never called an API.
- **Constraints applied:** the owner decisions listed in memory (Google-only maps, places and hotels; Skyscanner then
  Amadeus for flights; no API Setu; no live booking; TRAVEL-11/12/13 BLOCKED_EXTERNAL; offline-first retired; free
  keys bundled encrypted; paid keys per person; no 3.0 code; finance, investments and family untouched).

### Phase 1: repository audit (master 6a17def)

#### What Travel already has

| Area | Where | What works | Requirement |
| --- | --- | --- | --- |
| Models | `apps/mobility/models.py` (migrations up to `0015_vehicle_and_travel_currency`) | TravelPlan, planning, research and evidence sessions, provider state and request telemetry, destination history, preferences, feedback, trip logs, photos and videos, bike models | TRAVEL-01..23, BIKE-* |
| Endpoints | `apps/mobility/urls.py`, `planner_views.py`, `views.py` | Planner sessions, affordability, savings, stay details, preferences, provider usage, feedback, media, plans, logs, bikes | |
| Provider base | `services/travel/providers/base.py`, `cache.py` | Typed results, freshness labels (LIVE … UNKNOWN), leases, backoff, minute/hour/day/month budgets, safe HTTP through `public_http` | TRAVEL-21/22/23 COMPLETE_VERIFIED |
| Map | `google_tiles.py` (same-origin proxy, key in header), `offline_maps.py` (Protomaps PMTiles per country, size shown first, resumable), `mapping.py` (GeoJSON) | Online Google tiles; offline OSM country map as fallback | TRAVEL-17 verified; TRAVEL-18 IMPLEMENTED_NOT_ACCEPTED |
| Places and hotels | `providers/geocoding.py`, `places.py`, `photos.py` | Google Places text and nearby search, lodging, destination ideas, one photo on demand | TRAVEL-02/03/10 verified |
| Routing | `providers/routing.py` | `GoogleRoutes` (two-wheeler, car, walk, three alternatives, avoid tolls and highways) and `GoogleTransit` | TRAVEL-07/08 partial, TRAVEL-09 not accepted |
| Route order | `route_optimiser.py` | Stop ordering inside ride-hour limits | TRAVEL-04 |
| Restrictions | `restrictions.py` | Owner-reviewed `.gov.in`/`.nic.in` reference per route; `motorcycle_legal` always UNKNOWN | TRAVEL-08 partial |
| Weather | `providers/weather.py` | `GoogleWeather` 10-day forecast; `OpenMeteoClimate` (archive API) for same-dates climate | TRAVEL-16 verified |
| Safety | `providers/safety.py`, `proactive.py` | USGS earthquakes near the destination, Google Air Quality, pre-trip steps | none |
| Flights | `providers/transport.py`, `flight_status.py`, `short_keep.py` | `SkyscannerFlights` (waits for key), `AmadeusFlights` and `AmadeusAirports` (live-checked 2026-11-19), AeroDataBox status of a booked flight, 15-minute purge of offers | TRAVEL-12 BLOCKED_EXTERNAL |
| Trains | `IndianRailProvider` | Unavailable boundary plus IRCTC and NTES links; never implies seats or fares | TRAVEL-13 BLOCKED_EXTERNAL |
| Buses | `links.py` `BOOKING_SITES` | Reviewed KSRTC, Kerala RTC, TNSTC and TGSRTC home pages | TRAVEL-14 NOT_IMPLEMENTED |
| Permits | `providers/permits.py` | Dated official references for Chembra, Kudremukh (Aranya Vihaara), Arunachal e-ILP, Nagaland, Manipur and Mizoram ILP, Lakshadweep | TRAVEL-15 partial |
| Holidays | `providers/holidays.py` | Nager.Date public holidays and long weekends | |
| Visited regions | `world.py` | Offline countries and states from the bundled dr5hn dataset (ODbL) | |
| Exports, packing, reminders | `pdf_export.py`, `gpx_export.py`, `ics_export.py`, `packing.py`, `reminders.py` | Private exports and opt-in reminders | TRAVEL2-003/004 |
| Tests | 46 Travel and mobility test modules on master, including `test_travel_google_maps`, `test_offline_maps`, `test_travel_short_keep`, `test_travel_route_optimiser` | | |

Status rows on master (`docs/PROJECT_STATUS.md`): COMPLETE_VERIFIED TRAVEL-01, 02, 03, 05, 06, 10, 16, 17, 19, 21, 22
and 23; IMPLEMENTED_NOT_ACCEPTED TRAVEL-04, 09, 18 and 20; PARTIALLY_IMPLEMENTED TRAVEL-07, 08 and 15; BLOCKED_EXTERNAL
TRAVEL-11, 12 and 13; NOT_IMPLEMENTED TRAVEL-14. BIKE-01, 02, 04 and 06 COMPLETE_VERIFIED; BIKE-03 and 05 partial.
Relevant RUNTIME rows: RUNTIME-06 (offline startup) and RUNTIME-10 (HTTP safeguards) are verified. Baseline 85/143,
extensions 0/13. This research changes none of these.

#### What is missing

1. **Official Indian weather warnings.** TRAVEL_PROVIDERS says "official warnings unavailable". No IMD, NDMA SACHET or
   CWC source is integrated (`git grep` finds no `imd.gov`, `sachet` or `ndma` in `apps/` or `alfred_ai/`).
2. **Offline routing.** Google Routes is the only router, and Google's terms forbid drawing its line on the offline
   map. With no network there is no route.
3. **Motorcycle legality.** This is still UNKNOWN by design. No authoritative machine-readable source exists (see
   Phase 2).
4. **Tolls.** There is an avoid-tolls switch but no toll cost or plaza list.
5. **Bus and train inventory.** Out of reach: deferred, blocked or restricted.
6. **Permits beyond seven places.** Ladakh, Sikkim, Rohtang, wildlife safaris and drone zones are not covered.
7. **Tourism data.** Destination ideas come from Google listings only. Official monument and tourism lists are unused.

#### Duplicates and drift found (docs only, not fixed)

- `docs/TRAVEL_PROVIDERS.md` says Open-Meteo was "removed on 2026-11-14 and no longer called", but `research.py`
  calls `OpenMeteoClimate` (archive API). It is a real, separate use. The doc should say so, and it should note that
  Open-Meteo's free tier is non-commercial only.
- `docs/ALFRED_EXTERNAL_INTEGRATIONS.md` still lists Google Maps as "link-outs, not authenticated Maps APIs" and
  Open-Meteo as the weather and geocoding provider. Both rows are stale.
- **TRAVEL-12 depends on Skyscanner approval.** Skyscanner's own acceptance criteria require "an established business
  with a large audience (over 100k monthly traffic)". A personal desktop app is unlikely to qualify, so Amadeus
  Travel Builder is in practice the flight source, and the TRAVEL-12 next step should say so.
- `world.json` (dr5hn) and `country_boxes.json` (Natural Earth) look like two country datasets, but they serve
  different jobs: names and states versus tile bounding boxes. This is not a real duplicate.
- **No recreation needed:** Google maps, places, routes and weather, offline country maps, Amadeus flights,
  permits references, holidays, the earthquake and air-quality safety notes and the booking-site allow-list already
  work. The roadmap below extends them and does not rebuild them.

### Phase 2–3: research findings (checked 2026-11-25)

Classification key: VERIFIED_PRODUCTION_API, VERIFIED_FREE_PUBLIC_DATASET, VERIFIED_FREE_PUBLIC_SERVICE,
RESTRICTED_PRODUCTION_API, PAID_PRODUCTION_API, SANDBOX_ONLY, WEBSITE_ONLY, UNVERIFIED. The full table is in the
[access matrix](TRAVEL.md#travel-api-access-matrix).

#### Tourism

- **data.tourism.gov.in** (Ministry of Tourism, Research & Analytics). Statistics only: foreign arrivals, domestic
  visits and earnings. It has no places or opening hours. Search results describe it as free and open, with no
  registration needed; the pages themselves were not opened. → VERIFIED_FREE_PUBLIC_DATASET (statistics), and of low
  value for trip planning.
- **data.gov.in (OGD platform).** A free API key comes from "My Account" after registering; an individual can
  register. Data is under the Government Open Data License – India (gazetted 13 Feb 2017). Secondary summaries say
  it allows commercial and non-commercial use with attribution. The official licence page returned 403 to automated
  reads, so the exact exemptions must be read by a person. → VERIFIED_FREE_PUBLIC_SERVICE. Dataset quality varies:
  the railway timetable listing showed "No Result Found", and flight schedule resources said the API "does not exist".
- **ASI.** It publishes "Centrally Protected Monuments/Sites: State-wise and Circle-wise" as a PDF (asi.nic.in). A
  Rajya Sabha answer counts 506 centrally protected sites in Karnataka, across the Bangalore, Hampi and Dharwad
  circles. No API and no reuse licence is stated. → WEBSITE_ONLY (PDF list), with reuse terms UNVERIFIED.
- **Incredible India, Karnataka Tourism (karnatakatourism.org), KSTDC, other state portals.** These are websites with
  no documented API. → WEBSITE_ONLY. ALFRED already links KSTDC from its allow-list.

#### Maps

- **Bhuvan (ISRO NRSC).** The official API page (bhuvan-app1.nrsc.gov.in/api) lists proximity, village geocoding and
  reverse geocoding, LULC statistics, shortest-path routing and geoid conversion. Registration and token rules come
  only from non-official sources (one says a token lasts 24 hours). → UNVERIFIED for production use. It needs a
  person to register and read the terms.
- **Survey of India.** The online maps portal (onlinemaps.surveyofindia.gov.in) requires registration and agreement
  to the Geospatial Data Guidelines (2021) and the National Geospatial Policy 2022. Its catalogue marks products
  "G2G Free, G2P Paid". It is a download store, not an API. → WEBSITE_ONLY (paid and free downloads).
- **OpenStreetMap.** Data is under ODbL: attribute "© OpenStreetMap contributors" and link openstreetmap.org/copyright.
  An adapted database that is used publicly must be offered under ODbL. The OSMF tile policy bans offline and
  "download country" use of tile.openstreetmap.org. ALFRED complies: it uses Protomaps builds, which are an "ODbL
  Produced Work", and never the OSMF tile server for bulk downloads. → VERIFIED_FREE_PUBLIC_DATASET (Geofabrik extracts
  and Protomaps builds).

#### Local routing on Windows

| Engine | Licence | Windows | Motorcycle | Fit |
| --- | --- | --- | --- | --- |
| OSRM | BSD-2-Clause (Debian packaging, CRAN copy) | Upstream has a Windows CI badge and wiki build notes. Docker images are Debian-based and reported to be over two years old | Profiles are Lua; no stock motorcycle profile | Fast but rigid; a heavy build on Windows |
| Valhalla | MIT | The library and tools build through vcpkg, but "support for Windows is not yet fully exploited" | Has a `motorcycle` costing | Good features; a fragile Windows build |
| GraphHopper | Apache-2.0 (core and server); the Maps UI uses an AGPL dependency, so do not ship that UI | Pure Java: `java -jar graphhopper-web-*.jar server config.yml` with JDK 17 or later runs natively | Stock `motorcycle` vehicle, a `curvature` preference, custom models | **Best Windows fit** |

All three read OSM extracts (for example the Geofabrik southern-zone or India extract). Their routes are ODbL Produced
Works and need OSM attribution. None of them makes a road legal for motorcycles: OSM tags such as
`motorroad=yes` and `motorcycle=no` are crowd-sourced hints, not law. The owner decided on 2026-11-14 that Google is the
only router, so a local router needs a new owner decision (roadmap P6).

#### Transport

- **MoRTH Data Sharing Policy (Aug 2025) for VAHAN and SARATHI.** It allows select verification fields for
  authorised entities, through API keys and IP whitelisting under DPDP rules. It does not cover individuals, and it
  concerns personal records that ALFRED does not need. → RESTRICTED_PRODUCTION_API. Parivahan services for
  citizens are websites (WEBSITE_ONLY).
- **API Setu.** Consumer registration needs an organisation PAN, a GST certificate, a certificate of incorporation
  and a domain-registered email; access is granted "only after the publisher's approval". → RESTRICTED. **Not chosen**
  (owner decision 2026-11-25, no GST). Documents arrive by DigiLocker download and upload instead.
- **NHAI and tolls.** The Toll Information System (tis.nhai.gov.in) is a website; the JSON behind its map is
  undocumented, so it is not an API and must not be scraped. NPCI publishes monthly "Plaza Master" PDFs with plaza
  code, name, state, district, operator and coordinates, but no fees. NETC FASTag APIs serve issuer and acquirer
  banks only. No public fee API was found. → NHAI: WEBSITE_ONLY; NPCI plaza list: VERIFIED_FREE_PUBLIC_DATASET
  (locations, licence not stated); FASTag: RESTRICTED. The Google Routes API can return estimated tolls as an extra
  computation, but whether it covers India was **not verified**.
- **KSRTC and other state RTCs.** These are booking websites with no public API (verified on 2026-11-02 for the
  allow-list). → WEBSITE_ONLY. TRAVEL-14 stays deferred.
- **Bengaluru BMTC and BMRCL.** The June 2024 announcement of an open GTFS portal led to app integrations (Namma Yatri,
  Tummoc), but no official public download page was found. Community feeds (Vonter, built from the app and timetable
  images) are unofficial. → UNVERIFIED. Delhi's Open Transit Data (otd.delhi.gov.in) is the working model: static
  GTFS, plus realtime "for authorised users" with a private key. Its terms PDF was not read. `GoogleTransit` already
  covers Bengaluru transit trips where Google has the data.
- **Indian Railways, CRIS and NTES.** NTES is a CRIS website and app with no public developer API. The data.gov.in
  timetable listing is stale. → NTES: WEBSITE_ONLY; timetable dataset: UNVERIFIED.
- **IRCTC.** Rail e-ticketing goes through Principal Service Providers and registered agents. Agent fees are set by
  each PSP (one advertises ₹3,999 a year, a third-party figure). Tourism-package API integration is free for PSPs.
  Every route needs a business identity and KYC. → RESTRICTED_PRODUCTION_API. TRAVEL-13 stays BLOCKED_EXTERNAL, and
  trains stay as links.
- **AAI and flight data.** No official AAI schedule API was found. AIKOSH lists a flight-schedule dataset under the
  Open Government License (download only, not opened). Live flight data is commercial: AeroDataBox on RapidAPI is
  already used, with each person's own key, and Aviation Edge and Cirium are alternatives. Skyscanner is
  RESTRICTED (business, over 100k monthly traffic). Amadeus Travel Builder is a free personal beta that is
  search-only, forbids AI training and limits caching. Its live check passed on 2026-11-19, per `TRAVEL_PROVIDERS.md`.
  → Amadeus: VERIFIED_PRODUCTION_API (beta); Skyscanner: RESTRICTED.

#### Weather and safety

- **IMD API platform (api.imd.gov.in).** The official reference lists `cityforecast`, `cityforecastloc`,
  `current_wx`, `districtnowcast`, `stationnowcast`, `districtwarning`, `subdivisionwarning`,
  `state_district_rainfall_forecast`, `districtrainfall`, `aws_data`, cyclone, port and coastal bulletins, `sunmoon`,
  and "NHAI Highway Nowcast Warning / Highway Warning – 5 Days". Access is by IP whitelisting: the
  city.imd.gov.in request form asks for one public IP, internal or external status and purpose, then says "Kindly
  contact through mail". The platform now shows Register and Login, but those pages returned 404. **Quotas, fees,
  terms and the contact email are not stated.** IMD has restricted AWS data to designated users and bars commercial
  use of it. → RESTRICTED_PRODUCTION_API. Risk: a home connection usually has a changing public IP, so an IP
  whitelist suits a server and fits a desktop app poorly.
- **NDMA SACHET (CAP).** A PIB release lists RSS among SACHET's official channels. Feeds are national and per state
  (for example Karnataka), and each item links to a CAP 1.2 XML alert. The national feed URL
  `https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml` comes from an aggregator and still needs a check
  by a person. Reuse terms are not stated. → VERIFIED_FREE_PUBLIC_SERVICE (with the URL and terms still to confirm).
  It needs no key, so it is **the best free source of official warnings**.
- **CWC.** ffs.india-water.gov.in gives flood monitoring and short-range forecasts. A 2026 CWC presentation mentions
  an API mechanism for state nodal officers only. → WEBSITE_ONLY for individuals.
- **KSNDMC (Karnataka).** The website, the Varuna Mitra helpdesk and the Megha Sandesha app give 24–72 hour forecasts.
  No API was found. → WEBSITE_ONLY.
- **Already in ALFRED:** Google Weather (10 days), Open-Meteo archive climate (non-commercial, CC BY 4.0), USGS
  earthquakes and Google Air Quality.

#### Road safety

- **MoRTH "Road Accidents in India".** Annual PDFs from 2008 to 2023, with state counts of black spots (5,803 for
  2016–18 and 9,733 across three series). Black-spot locations are not published. A data.gov.in resource gives the
  state top-ten black spots for 2016–18. → VERIFIED_FREE_PUBLIC_DATASET (aggregate only; no locations).
- The IMD NHAI highway warnings are listed under IMD above and are restricted.

#### Permits

- **Inner Line Permits:** Arunachal e-ILP, Nagaland, Manipur and Mizoram portals, plus the Lakshadweep e-permit. All
  are WEBSITE_ONLY and already referenced in `permits.py` (reviewed 2026-11-25).
- **PAP and RAP (MHA Foreigners Division).** Foreign nationals need them; inside India they apply through e-FRRO. →
  WEBSITE_ONLY. This matters only when a traveller on the plan is a foreign national.
- **Karnataka treks (Aranya Vihaara).** The official portal, aranyavihaara.karnataka.gov.in (launched October 2024),
  takes bookings with a login and fees that vary by zone and group. Certified guides are mandatory, and slot booking
  has been suspended during fire seasons. → WEBSITE_ONLY. Treks other than Kudremukh can be added as dated references.
- **Wildlife and forest safaris.** No official API was found. → WEBSITE_ONLY / UNVERIFIED per park.
- **Drones (DigitalSky, DGCA).** The airspace map shows green, yellow and red zones (Drone Rules 2021). A UIN is
  needed for drones heavier than 250 g; one guidance excerpt gives the fee as ₹1,000; individuals are eligible ("Except
  foreign entity all others are eligible"). No public API is documented. → WEBSITE_ONLY (map); API UNVERIFIED.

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

### Sources (opened or returned by search on 2026-11-25)

- IMD API reference: https://api.imd.gov.in/public/api_reference.html · platform: https://api.imd.gov.in/ ·
  whitelisting form: https://city.imd.gov.in/citywx/api_request.php · AWS restriction report:
  https://www.downtoearth.org.in/amp/story/climate-change/imd-locking-up-its-awsarg-data-portal-hampers-public-weather-alerts-experts
- NDMA SACHET: https://sachet.ndma.gov.in · PIB channels: https://pib.gov.in/PressReleasePage.aspx?PRID=1855808 ·
  CAP note: https://thejeshgn.com/?p=34865
- CWC: https://nidm.gov.in/pdf/acrc26/Preparatory%20Session/2.%20CWC.pdf · KSNDMC: https://ksndmc.org/en/Activities/Weather
- data.gov.in licence: https://data.gov.in/government-open-data-license-india (403 to automated read) · summary:
  https://www.wikipedia.org/wiki/Template:GODL-India-text
- data.tourism.gov.in: https://data.tourism.gov.in/ · ASI list: https://asi.nic.in/pdf/CPM_List.pdf
- Bhuvan API: https://bhuvan-app1.nrsc.gov.in/api · Survey of India portal: https://onlinemaps.surveyofindia.gov.in
- OSM tiles: https://operations.osmfoundation.org/policies/tiles/ · ODbL summary:
  https://opendatacommons.org/licenses/odbl/summary/ · attribution:
  https://osmfoundation.org/wiki/Licence/Attribution_Guidelines · Protomaps: https://docs.protomaps.com/basemaps/downloads
- GraphHopper: https://github.com/graphhopper/graphhopper · Valhalla: https://github.com/valhalla/valhalla · OSRM:
  https://github.com/Project-OSRM/osrm-backend
- Google India pricing: https://developers.google.com/maps/billing-and-pricing/pricing-categories ·
  https://developers.google.com/maps/billing-and-pricing/india
- MoRTH data sharing policy: https://morth.nic.in/sites/default/files/circulars_document/Data-Sharing-policy-20082025-merged.pdf
- API Setu: https://docs.apisetu.gov.in/document-central/explore-apisetu/Overview.html · SOP:
  https://cdn.apisetu.gov.in/portal/assets/sop-apisetu-v0.pdf
- NPCI plaza master: https://www.npci.org.in/PDF/netc/Plaza-Master-May-2025.pdf · NETC FAQ:
  https://npci.org.in/what-we-do/netc-fastag/faqs
- IRCTC PSPs: https://irctctourism.com/TravelAgents/InternetTicketingAgents.html · rail timetable listing:
  https://www.data.gov.in/catalog/indian-railways-train-time-table
- Skyscanner criteria: https://skyscannerpartnersupport.zendesk.com/hc/en-us/articles/10881149122717-What-is-the-acceptance-criteria-for-the-Travel-API
- AIKOSH flight schedule: https://aikosh.indiaai.gov.in/home/datasets/details/flight_schedule.html
- Delhi OTD: https://otd.delhi.gov.in/documentation · BMTC/BMRCL announcement:
  https://deccanherald.com/india/karnataka/bengaluru/in-historic-first-namma-metro-bmtc-open-up-their-data-to-help-public-transport-users-in-bengaluru-3160955
- MHA PAP/RAP: https://www.mha.gov.in/en/divisionofmha/foreigners-division/protected-area-permit-pap-restricted-area-permit-rap
- Aranya Vihaara: https://aranyavihaara.karnataka.gov.in/ · news:
  https://newskarnataka.com/karnataka/aranya-vihaara-new-online-portal-for-regulated-trekking-in-karnataka/05102024/
- DigitalSky map: https://www.inkl.com/news/govt-releases-drone-map-for-users · UTM framework:
  https://www.civilaviation.gov.in/sites/default/files/migration/National-UTM-Policy-Framework-2021_24_Oct_2021.pdf
- MoRTH accident reports: https://morth.nic.in/sites/default/files/Road-Accident-in-India-2023-Publications.pdf ·
  black spots: https://data.gov.in/resource/states-wise-list-top-ten-black-spots-2016-2018
- Open-Meteo terms: https://open-meteo.com/en/terms

## Connecting current hotel prices and availability

_Moved from `docs/LIVE_TRAVEL_SETUP_20261116.md` on 2026-12-03._

Provider key, prebook and pricing documentation rechecked on 17 November 2026; alternative provider prerequisites checked on 16 November. No provider account was created, credentials inspected, subscription purchased or real booking attempted.

### Recommended next step: evaluate Nuitée Connect

Nuitée Connect (formerly LiteAPI) has a self-service sandbox and a Rates → Prebook → Book workflow. This is a practical candidate for ALFRED, subject to production eligibility, Indian destination coverage, payment/support needs and its usage terms. It is not connected in this branch.

1. Create an account at [Nuitée Connect](https://connect.nuitee.com). The [official setup guide](https://docs.nuitee.com/docs/getting-a-sandbox-key) says a sandbox key requires no credit card.
2. In Developer tools → API Keys, obtain a **sandbox** key. Keep it out of chat, source control and screenshots. Sandbox results are test data, never a real availability promise.
3. Before enabling live service, review [usage conditions and pricing](https://docs.nuitee.com/reference/api-pricing-usage-costs). Core booking calls are subject to the documented 5000:1 search-to-book ratio; excess searches may be billed; location/index and optional dashboard services may cost money. Do not turn a personal research bot into frequent inventory polling.
4. Production setup is separate. The setup guide currently requires attaching a credit card for a production key. Review eligibility and terms with the provider before doing that.
5. Once account access is available, implement the adapter using ALFRED's private key storage, pinned HTTP boundary, request budgets and Health diagnostics. Do not paste its key into the Google Maps field. No Nuitée credential field or working booking adapter exists yet.

### Required integration contract

- Request rates only after hotel identity, check-in/out, rooms, adults, child ages if applicable, currency and guest nationality are known. Nationality cannot be inferred from a starting city.
- Show provider identity, exact stay/occupancy, room and board type, currency, total/taxes/fees, payment and cancellation terms, and original fetch time. Match the response to those exact request inputs.
- A successful HTTP status alone is insufficient: the [Rates guide](https://docs.nuitee.com/docs/step-2-requesting-room-rates) documents error objects inside HTTP 200 responses. An error or empty result means unavailable.
- Recheck the selected offer using [Prebook](https://docs.nuitee.com/docs/step-3-pre-booking-a-room). If the price changes or inventory disappears, present the new result and request confirmation again. Do not reuse an expired offer.
- Confirm the exact reservation before submitting it. Use hosted/tokenized payment, provider-supported idempotency and booking-status reconciliation after timeouts. A timeout is never proof that booking failed; avoid duplicate reservations.
- Keep research, quote review, reservation confirmation, cancellation and refund states distinct. Only a verified provider booking identifier/confirmation establishes a booked stay.
- Test rate changes, sold-out offers, changed dates/guests, session ownership, concurrent clicks, cancellation, payment failures, retries and outages before enabling production.

### What this branch actually provides

The Google Places integration supplies listings and attributed photos. It does not establish room prices or availability. The planner builds drafts automatically, shows attraction/stay/map research and dated external hotel searches, and offers a stay review with booking-site continuation. Expired hotel evidence does not display old prices or availability as current.

The stock research flow refreshes public data when searching and keeps original fetch timestamps when cached. It uses daily Yahoo market observations, not an exchange real-time quote feed; stale evidence cannot produce a positive research summary. Executable trade prices need a separately authorized broker/exchange feed.

Booking.com requires a managed affiliate account and contract: [prerequisites](https://developers.booking.com/demand/docs/getting-started/prerequisites). Expedia Rapid requires partner credentials and production enablement: [getting started](https://developers.expediagroup.com/docs/products/rapid/setup/getting-started). These are alternatives if an appropriate commercial relationship becomes available.
