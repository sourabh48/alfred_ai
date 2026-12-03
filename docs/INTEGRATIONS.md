# Integrations

External services ALFRED can use and how each is set up.

## ALFRED external integration register

_Moved from `docs/ALFRED_EXTERNAL_INTEGRATIONS.md` on 2026-12-03._

Reviewed 2026-10-15 against source 3932f391aa4eed7b3200ad3b034f7991435e01e4. This is a code/authorization/contract register, not proof that any credential is configured. No secret values, authenticated provider calls, paid requests or private uploads were inspected or executed.

**IMPLEMENTED** means source adapter; **CONFIGURED** requires a safe actual runtime configuration check; **REAL-LIVE-TESTED** requires a dated receipt with actual provider/account scope. Mock acceptance never becomes real acceptance. Account-specific limits, regions and contracts remain unverified unless explicitly stated.

Update 2026-11-12 (source e548d42): rows added for the free job-board APIs, reviewed SMTP sending and property
websites; the rest of the register was not re-reviewed and keeps its 2026-10-15 status.

### Register

| Provider | Feature / source | Code status | Authorization / actual verification | Credential / cost / free usage | Limits, cache, privacy and next action |
| --- | --- | --- | --- | --- | --- |
| Ollama, loopback only | Inference/embeddings; local_embeddings.py, hybrid_intelligence.py | IMPLEMENTED | Historical actual local restart/retrieval plus synthetic contracts; current live app unavailable | Installed local models; no paid API; device compute/storage cost | Fixed loopback, no remote/cloud model; context/response/digest validation. Accept model availability on each target PC |
| Google Gemini (replaced OpenAI 2026-11-19) | memory_reasoning.py (`GeminiReasoner`) | IMPLEMENTED, synthetic tests only | Each person's own free key in Settings; owner opt-in plus per-question public consent | Free key from Google AI Studio; daily limits; on the free tier Google may keep and review prompts | Public questions only; the privacy filter keeps personal and financial text local; no tools or grounding; model set by ALFRED_GEMINI_MODEL, not yet checked with a live key |
| AWS (all services) | Removed from runtime memory_cloud.py; historical fixture in tests only | DECOMMISSIONED by user, 2026-10-15 | No activation or provisioning permitted; old flags cannot reactivate it in development | Existing encrypted profiles retained without mutation; no credential prompts | Legacy wire fixture has no network transport. M15 production remains unchanged with cloud OFF |
| Cloudflare R2 | Provider-neutral memory_sync.py to reuse; adapter not yet implemented | Selected implementation candidate | BLOCKED_APPROVAL for any account/private upload; mock development only | Bucket-scoped object token; distinct private bucket per owner recommended; published costs below | Atomic conditional writes verified in official contract; private-bucket proof, permission/recovery acceptance still required |
| Mock cloud / local S3 wire fixture | memory_sync.py, tests/memory_s3_fixture.py | IMPLEMENTED / SYNTHETIC | Synthetic only; not off-device protection | No real credential/billing | Exercises corruption, conflicts, delete/retry/restart. Do not display as real sync |
| Azure / Google Drive / OneDrive memory sync | No adapter demonstrated | NOT AVAILABLE | Not approved/selected | Unknown; requires product/provider choice | Existing manual recovery staging is not a sync adapter; do not add cloud wiring implicitly |
| Open-Meteo (forecast and geocoding replaced by Google 2026-11-14; archive climate still used) | travel/providers/weather.py `OpenMeteoClimate`; verified_intelligence.py | IMPLEMENTED (archive only) | Public source historical/fixture evidence; new real requests NOT_RUN | Free noncommercial API; paid commercial plans; no key on basic free endpoint | Current published free limits below. Forecast horizon, cache and UNKNOWN guards; query locations leave device |
| OpenRouteService | travel/providers/routing.py | IMPLEMENTED, REQUIRES CREDENTIALS | Current account/key/live acceptance not established | API key; account plan governs costs/quotas | Current plans page requires interactive rendering; quotas are UNVERIFIED here. Earlier 2,000/day and 40/min are dated guidance, not guaranteed current rights. Real alternate/bike-legal routes incomplete |
| Duffel Stays | removed 2026-11-13; hotels come from Google Places (travel/providers/places.py) | REMOVED | Disabled without approved account/service access; NOT_REAL_LIVE_TESTED | Bearer token, commercial service/contract/search charges | Source result freshness/expiry and disabled states; no fake hotel availability. Accept private synthetic traveler searches only after approval |
| Duffel Flights | travel/providers/transport.py | IMPLEMENTED, REQUIRES CREDENTIALS/CONTRACT | Disabled without authorization; NOT_REAL_LIVE_TESTED | Bearer token, commercial/search/booking charges | No automatic booking/payment; search-budget opt-in and freshness. Current excess-search policy below |
| Indian Rail / IRCTC | IndianRailProvider | UNAVAILABLE for live inventory | REQUIRES CONTRACT; provider always reports unavailable | Authorized distribution/API contract; price/rate unverified | User-provided timetable ≠ available seat/fare/waitlist. No unauthorized scraping |
| Bus operators / aggregators | travel/links.py | Link-outs only; no inventory adapter | NOT AVAILABLE / provider decision needed | Unknown contract/API | Link-outs cannot be advertised as live availability |
| Permit authorities | travel/providers/permits.py | Dated reference lookup | No verified live permit-availability provider | Official authority-specific rights/fees | Cite effective date/URL; no invented permit/road closure availability |
| Brave Search | travel/providers/web.py | IMPLEMENTED | Keyed contact/paid/storage opt-ins required; real acceptance not established | API key; published search pricing below | Query privacy and plan-specific storage rights. Third-party page rights are separate; do not train/cache unlawfully |
| SearXNG | travel/providers/web.py | IMPLEMENTED | Operator-selected approved instance required; no blanket instance consent | Instance authentication/hosting costs as configured | Instance/upstream engine terms, destination allowlist and retention must be checked |
| Wikivoyage / Wikimedia | travel/providers/web.py | IMPLEMENTED public research | Historical public discovery evidence; this audit made no new Travel query | Generally public read APIs, no purchased inventory | Attribution/license and current endpoint limits matter; travel prose is research, not real-time booking evidence |
| Overpass / OpenStreetMap POIs | travel/providers/places.py | IMPLEMENTED | Optional queries; no booking inventory | Public fair-use endpoints; no quota/SLA promise | Bounded query, attribution, freshness; no verified camping availability from a POI |
| OpenStreetMap tiles / Leaflet | travel/mapping.py; static UI | IMPLEMENTED opt-in tiles/local geometry | Actual current provider acceptance NOT_RUN | Public policy applies; not unrestricted free bulk map storage | No bulk offline prefetch; attribution. Geometry usable without external tiles |
| Google Maps Platform (Map Tiles, Places, Routes, Weather, Air Quality) | travel/google_tiles.py, providers/geocoding.py, places.py, photos.py, routing.py, weather.py, safety.py; links.py for link-outs | IMPLEMENTED (owner decision 2026-11-14); TRAVEL-18 IMPLEMENTED_NOT_ACCEPTED | Owner key check pending | India pricing: free monthly usage per SKU (Essentials 70,000, Pro 35,000, Enterprise 7,000; Map Tiles 700,000), then per-1,000 rates | App caps 10/min, 60/h, 200/day, 3000/month per provider; Google route lines never drawn on the offline map |
| AMFI NAV/history | investments/services/portfolio_intelligence.py | IMPLEMENTED bounded public fetch/cache | Historical/fixture evidence; current real check NOT_RUN | Public data; permission/terms/current throttles unverified | Eight-hour application cache and failure cache are implementation settings, not licensed redistribution rights |
| Yahoo Finance / yfinance | verified_intelligence.py, portfolio_intelligence.py | IMPLEMENTED optional adapter | Current reliability/terms acceptance NOT_RUN | Public/third-party library behavior; no commercial entitlement inferred | Quotes/history may be cached/stale/unavailable; not broker execution or guaranteed live market feed |
| World Bank | verified_intelligence.py | IMPLEMENTED public indicator | Current real provider check NOT_RUN | Public indicator API; no commercial rate assumed | Macro publication lag is not real-time finance; show source/year/freshness |
| Google News RSS | verified_intelligence.py | IMPLEMENTED public news discovery | Current terms/reliability acceptance NOT_RUN | No account contract proven | Headlines/context are not licensed full-text training or proven forecasts |
| Remotive / Arbeitnow / RemoteOK | verified_intelligence.py and career/job_intelligence.py | IMPLEMENTED feeds | Actual geography/coverage/current terms acceptance incomplete | Public feeds, terms/rates not currently verified | Role/geography filtering and source links; no automatic job applications or comprehensive local market |
| JSON-LD / Greenhouse / Lever / Workday / Ashby job pages | career/job_intelligence.py | IMPLEMENTED parsing adapters | URL-specific permission/current layouts need acceptance | Public accessible page does not imply unrestricted automation rights | Shared safe HTTP, bounded parse and no login bypass/scraping escalation |
| Greenhouse / Lever / Ashby public job-board APIs | career/job_intelligence.py (`_board_json`) | IMPLEMENTED, used before any page read | Synthetic tests only; current real responses NOT_RUN in this audit | Free public JSON, no key | One posting per owner request; an API failure never falls back to reading the page |
| Direct job and property pages | job_intelligence.py, travel/providers/web.py (HotelWebsite), verified_intelligence.py Budget notice | IMPLEMENTED, owner request only; listed in data_sources.PUBLIC_PAGE_READS | Synthetic tests; 2026-11-12: robots.txt must be readable plain text (404/410 = no file), anything uncertain refuses | Free public pages | robots.txt permission is not permission under a site's terms. Sites that serve HTML at /robots.txt are now refused |
| Each person's own mailbox (Gmail API / Microsoft Graph; SMTP removed 2026-11-19) | career/services/career_mail.py, application_send.py | IMPLEMENTED, per-email review and confirmation; the person grants gmail.send or Mail.Send on the provider's screen | SMTP path was LIVE_TESTED 2026-11-12; the Gmail/Graph path is synthetic-tested only (NOT_RUN live); CAREER2-002 acceptance rests with the owner | Encrypted per-person refresh token in artifacts/career-mail/; no app password | No automatic sending. 2026-11-12: a lost server answer is recorded as unconfirmed and blocks a resend until the owner checks the Sent folder |
| Credit bureaus | none (removed 2026-11-06) | Dropped by the owner: no bureau access, no credit report uploads or scores | OWNER DROPPED | None | Credit score tables dropped by migration integrations 0007 (applied to the owner runtime 2026-11-13 after a backup); report files already uploaded stay on disk under media/credit_reports/ |
| Gmail / Outlook / IMAP | EmailConnection (model only) | IMAP scanner and portfolio import removed 2026-11-12 (nothing called them); legacy interactive OAuth/token writer retired in post-audit development | Mocked acceptance only; automatic OAuth onboarding/live acceptance absent | Approved IMAP credentials; encrypted EmailConnection retained | Per-import connection isolation; attachments supplied by the scan. Standalone refetch unavailable. No token migration/deletion; future OAuth needs approved encrypted onboarding |
| Google speech / gTTS | Historical unrouted voice_assistant.py prototype | Retired from post-audit development and automatic package collection | No supported voice workflow or approved live acceptance | No provider activation; cost/retention unverified | Future local speech/consented external voice is a separate implementation, not completed by retiring this prototype |
| GitHub Actions / Pages | .github/workflows/browser-regression.yml; docs site | IMPLEMENTED PR/manual CI + documentation site | Fresh remote SHA matches M15; Pages run does not prove application CI | Account CI minutes/storage rules; current limits unverified | No runtime/private source upload; M20 CI publish/settings need authorization. Documentation hosting is not app hosting |

Paths abbreviated in the table resolve under apps/ unless otherwise stated; full verified source references are in the [feature matrix](PROJECT_STATUS.md).

### Verified official pricing/lifecycle facts

(Historical, OpenAI removed 2026-11-19.) The pinned OpenAI model is gpt-4.1-mini-2025-04-14. Official documentation lists $0.40 uncached input and $1.60 output per million tokens, matching the current conservative reservation constants. It was deprecated on 2026-10-14 with removal scheduled for 2027-01-14. A replacement requires an explicit model/quality/rate decision; no adapter model was changed. [Model page](https://developers.openai.com/api/docs/models/gpt-4.1-mini), [deprecation schedule](https://developers.openai.com/api/docs/deprecations).

(Historical, OpenAI removed 2026-11-19.) OpenAI store:false is not a guarantee of zero retention: default abuse-monitoring logs can retain content up to 30 days, with account-specific controls/exceptions. The public-only gate remains necessary. [Official data controls](https://developers.openai.com/api/docs/guides/your-data).

Open-Meteo currently publishes free noncommercial limits of 600/minute, 5,000/hour, 10,000/day and 300,000/month, without an uptime guarantee. Paid commercial access is a separate plan/account. Request weights and actual account rights must be considered before activation. [Official pricing](https://open-meteo.com/en/pricing).

Brave advertises Search at $5 per 1,000 requests with $5 monthly credits and 50 queries/second. These are published plan facts, not a verified user entitlement or unrestricted content-storage right. Its privacy notice describes query logging for up to 90 days; storage/training rights require review of the applicable plan/terms. [Official Search pricing](https://brave.com/search/api/), [privacy notice](https://api-dashboard.search.brave.com/documentation/resources/privacy-notice).

Duffel's documented excess-search allowance is one booking per 1,500 searches, with $0.005 per excess search. Specific Stays/Flights services, fees and account eligibility need approved contract review; the application should not assume its requests are free. [Official excess-search policy](https://help.duffel.com/hc/en-gb/articles/4412912264466-What-is-Excess-Search), [pricing](https://duffel.com/pricing).

The AWS implementation and acceptance proposal are superseded by the user's
decommission decision. Historical test evidence is retained, not activation advice.

### Non-AWS intelligence storage decision

Reviewed official public contracts on 2026-10-15; no credentials or provider
connections were tested. **Cloudflare R2 is the implementation candidate only.**
Reuse MemorySynchronizer/encrypted packets/queues/checkpoints, not AWS runtime
provisioning, IAM, bucket-owner checks or unsupported server-encryption headers.

R2 documents atomic `If-Match`/`If-None-Match` object writes, suitable for the
existing conditional head update. Its compatibility table explicitly does not
support AWS bucket-owner and ordinary SSE request headers. Use the account-bound
Cloudflare HTTPS endpoint, client-side authenticated encryption and bounded reads.
[API contract](https://developers.cloudflare.com/r2/api/s3/api/),
[storage security](https://developers.cloudflare.com/r2/reference/data-security/).

R2 object tokens can be limited to selected buckets. Plan one private bucket per
owner; a client prefix alone is not a remote authorization boundary. Public
`r2.dev` access and custom domains must be disabled and independently checked.
Object credentials do not authorize Cloudflare's configuration REST API: determine
the least-privilege configuration verification method before coding activation.
Do not replace this check with an unverified checkbox or reuse AWS ACL APIs.
[Authentication/permissions](https://developers.cloudflare.com/r2/api/tokens/),
[public access controls](https://developers.cloudflare.com/r2/buckets/public-buckets/).

Published Standard pricing: $0.015/GB-month, $4.50/million Class A operations and
$0.36/million Class B; direct R2 egress is free. The monthly Standard free tier is
10 GB-month, one million Class A and ten million Class B operations. Other
services/account use may still cost money; no user entitlement or hard billing cap
is established. Single-key concurrent writes are limited to one/second and can
return 429. Retain local retry/backoff, CAS conflicts and bounded shutdown behavior.
ALFRED's encrypted-object limits stay far below provider object limits.
[Pricing](https://developers.cloudflare.com/r2/pricing/),
[limits](https://developers.cloudflare.com/r2/platform/limits/).
An approved account must accept the applicable
[service-specific terms](https://www.cloudflare.com/service-specific-terms-application-services/)
and jurisdiction/privacy/billing requirements before any live acceptance.

| Alternative | Current disposition | Required proof before reconsideration |
| --- | --- | --- |
| Google Drive | Not implemented; retain as an alternative | OAuth least privilege, private app files, immutable revision handling and a proven atomic concurrent-head contract; revisions alone do not establish the current protocol's CAS guarantee. [Revisions](https://developers.google.com/workspace/drive/api/guides/manage-revisions), [usage/cost limits](https://developers.google.com/workspace/drive/api/guides/limits) |
| Backblaze B2 | Not implemented; retain as an alternative | Restricted application keys, exact conditional-write semantics, deletion/version retention and approved request/egress budget. Compatibility is not acceptance. [API](https://www.backblaze.com/docs/cloud-storage-s3-compatible-api), [pricing](https://www.backblaze.com/cloud-storage/pricing) |
| User-managed encrypted folder | Limited fallback, not cloud synchronization | Approved destination, private ACLs, single-writer discipline and independent key/restore proof; do not promise multi-device CAS from file copying |

R2 implementation remains pending. Mock-first tests must cover two owners/devices,
private-configuration rejection, interrupted publication, 429/412, tamper/replay,
deletions, startup/periodic/shutdown retries and recovery checkpoints. Real account,
billing, credentials, portable key recovery and private uploads remain approval
gated. No database/document/media/key upload is part of intelligence sync.

Current ORS plan numbers were not readable from the fetched interactive [official plans page](https://account.heigit.org/info/plans); keep them UNVERIFIED rather than recycling old limits.

### Safe activation procedure

1. User selects provider/account/location and explicitly approves the operation scope and cost.
2. Review current model/contract/license, per-account quotas, data retention and cache/storage rights.
3. Provision least-privilege credentials through masked/encrypted house tooling; never chat, Git, markup, process arguments or plaintext files.
4. Prove owner namespace/consent, authenticated encryption, key/checkpoint recovery and deletion/retention behavior.
5. Run capped synthetic-only real acceptance: timeouts, offline/retry, partial/corrupt response, conflicts, account isolation and source freshness.
6. Record exact source, provider/account reference without secrets, date, costs and limitations.
7. Keep activation separate from application release approval. Never export raw private SQLite/WAL/SHM or recovery keys through memory synchronization.

No new external storage destination was invented and no cancelled key-sealing dialog was restarted.
