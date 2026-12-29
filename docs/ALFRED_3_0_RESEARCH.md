# ALFRED 3.0 — Phase 0 research

Research checkpoint, 2026-11-18. Documentation only: no code, dependency, migration or runtime change.
Branch `work/alfred3-research-2026-11-18`, worktree `F:/ALFRED_DEV/alfred3-research-1118`, based on local
master `abef168` (31 commits ahead of `origin/master` `1377eff`, not pushed). Tags: **[read]** seen on the
source page or in source code this session; **[unverified]** the page failed or was not read, so recheck it
before building on it. Product intent lives in [ALFRED_3_0_PROMPT](ALFRED_3_0_PROMPT.md).

### Update 2026-11-26 (prompt revision 3)

Rebased onto `origin/master` `2fab7b9` (branch `work/alfred3-prompt-2026-11-26`); 151 commits landed since `abef168`.
Rows in §1 below are as of 2026-11-18; these later facts supersede them:

- Offline-first retired (2026-11-19): only financial records, documents, private history and keys must stay offline.
- OpenAI dropped; Gemini with each person's own free key; Ask ALFRED decides public or private by itself; Ollama and
  Gemini may search the web without asking (2026-11-20, 11-25, 11-26).
- Flights: Duffel removed; Skyscanner when keyed, else Amadeus Travel Builder (personal key, search only, no training).
- Central brain (encrypted, per owner, in the R2 backup) and nightly fine-tune of `alfred-brain` (3.1 GB) on ROCm.
- Provider-only sign-in, per-person paid keys, encrypted built-in free keys, PostHog usage counts, Telegram bot,
  skills, A2A agent links, Google Calendar and Tasks sync, DigiLocker uploads instead of API Setu.
- Baseline 89/143 (OPENAI-* now describe Gemini), 0/13; next queue item OPENAI-05.

## 1. Where ALFRED actually stands

| Fact | Old prompt said | Actual on 2026-11-18 |
| --- | --- | --- |
| Main checkout | `F:\ALFRED_DEV\post-audit`, branch `development/alfred-integrated` | `F:\ALFRED\alfred_ai` runs `master`. `post-audit` is an old worktree on `feat/travel-world-dataset` |
| Branch model | Feature branch, PRs | Fresh worktree per task from master. Commit locally; push to master only after a whole phase or a CI fix, with the owner's OK. No PRs unless asked |
| Python / Django | 3.10 | Python 3.12.10, Django 6.0.9, DRF 3.18.3, Huey 3.4.0 |
| Baseline | 75/143 verified, 0/13 extensions | 89/143 verified, 0/13 extensions. FIN-17 owner-descoped; the count stays 143 |
| Hardware | RX 6700 XT 12 GB, 16 GB RAM | Same; confirmed. CPU Ryzen 5 3500X (6 cores). Free disk: F: 568 GB, C: 211 GB |
| Ollama models | — | `alfred` (22 GB), `qwen3.5:35b-a3b` (22 GB), `gemma4:26b-a4b-it-qat` (15 GB), `gpt-oss:20b` (13 GB), `qwen3.8:27b` (17 GB), `qwen3.5:9b`, `qwen3.5:4b`, `alfred-routine` (3.3 GB), `all-minilm`. Several do not fit 12 GB VRAM and spill to CPU and RAM; benchmark before routing to them |
| Cloud | "No cloud" | Encrypted cloud backup and sync were approved 2026-11-06 (free, encrypted; R2 adapter built). Own-key OpenAI is allowed, opt-in from Settings |
| Travel | Google Maps "not assumed free" | Owner decision 2026-11-13: map, places and hotels from Google only, with no fallback chains. Flights stay on Duffel. Links go to verified websites; no live booking |
| Currency | "Do not silently convert" | Owner decision 2026-11-18 (FIN-15): a record with no currency uses the home currency (profile country, else the PC's time zone). Daily ECB rates are stored by date for display only |

### Existing pieces 3.0 must reuse, not rebuild

| 3.0 need | Already in ALFRED | Gap |
| --- | --- | --- |
| Secure tool gateway | `apps/ml_engine/services/assistant_tools.py`: 7 read-only tools with typed DRF schemas, consent per call, owner re-check, a 5 s deadline, a 128 KiB cap and redacted audit ([LOCAL_TOOL_REGISTRY](ARCHITECTURE.md#local-assistant-tools)) | Only finance, documents, travel and career reads. No write or propose tools, no permission levels as data |
| MCP | `manage.py alfred_mcp` local stdio server over the same registry (on master since `456e841`) | Read-only, single owner; that is correct for now |
| Propose-then-confirm (Level 2) | `task_bots.py`: 21 deterministic bots write reviewable proposals. Nothing changes until the owner confirms; fingerprinted stale checks (WEALTH2-002) | Bots are code-registered; no agent can create a proposal type |
| Scheduler | Huey + `native_tasks.py`, daily jobs with catch-up, network bots gated | None for 3.0 |
| Memory and evidence | Encrypted persistent memory, embeddings, corrections, delete/reset (AI-03..AI-08 verified) | No household-shared vs personal split beyond family opt-in |
| Multi-role research | Research desk with the investment-research reference roles as fixed rules; personal-fit check | Pattern to copy for shopping and legal "challenger" roles |
| Daily briefing | `daily_review` bot: the three most pressing items | Becomes the 3.0 briefing; extend it, do not add a second |
| Documents and OCR | DOC-01..06, 08 verified; invoices for vehicles (BIKE-04) | Generalise invoice → asset/warranty |
| Assets and maintenance | Vehicle profiles, service records, part windows (BIKE-01..06) | Only vehicles. FUTURE_SCOPE already proposes generalising `VehicleProfile` |
| Household | `apps/family`: `Dependent`, `FamilyAccountLink`, explicit financial opt-in (FAMILY-01..05 verified) | No per-person taste, diet or notification preferences; no shared household inventory |
| Voice | Whisper + Piper offline (AI-18, implemented, not accepted) | — |
| Locale | `UserProfile.country` (free text), `display_currency`, Windows time zone | **No Django i18n at all**: no `LANGUAGE_CODE`/`LANGUAGES`/`LOCALE_PATHS`, no translation files, no unit system, country not an ISO code |

## 2. Assistant reference audit

Pinned for this audit: `main` @ `c3ed63f1d2a2c0c1f7dabbc69050e1968a11dc10`
(2026-11-18). Python release v1.0.0 (2026-05-15, `e97088f`); desktop-v1.0.5 (2026-11-11).

| Topic | Finding |
| --- | --- |
| Licence | Apache-2.0, "Copyright 2025 its authors"; no NOTICE file in the root listing [read]. Compatible; keep the licence and mark modified files if code is ever copied |
| Maturity | pyproject says "Development Status :: 3 - Alpha"; v1.0 renamed learning modules and removed commands [read]. Stanford Hazy Research / SAIL; 16.7k stars |
| Python | `>=3.11,<3.14` [read]. Overlaps ALFRED's 3.12 |
| Core dependencies | aiohttp, click, croniter, **datasets** (pulls pandas/pyarrow), ddgs, httpx, lxml, **openai**, nvidia-ml-py, **posthog**, psutil, **python-telegram-bot**, rich, websockets, tzdata and more [read]. Heavy for a library import |
| Native parts | Optional Rust extension (maturin); bundled Node bridges; Tauri desktop app [read] |
| Install | `curl … | bash` and `irm … | iex` scripts that install uv, Ollama and a model [read]. Not allowed here (unaudited remote scripts) |
| Engines | Ollama, vLLM, SGLang, llama.cpp, plus MLX, LM Studio, Lemonade and cloud engines. Consumer AMD GPUs are mapped to **Lemonade**, not Ollama; there is no Vulkan path [read via docs summary] |
| Analytics | PostHog to the assistant reference team; `AnalyticsConfig.enabled = False`, opt-in, with tests `test_missing_analytics_section_defaults_off` [read in source]. Off by default, but the SDK is still a core dependency and the host is a raw IP address |
| State | Its own SQLite stores under its home folder (memory, traces, audit) [read via docs summary]. A second store would break "one source of truth" |
| Security | Guardrails (warn/redact/block) are opt-in. No per-call approval gate is documented. Shell exec, code interpreter and apply_patch tools exist; Docker sandbox is opt-in [read via docs summary] |
| Skills | Imports agentskills.io skills from GitHub (Hermes ~150, OpenClaw ~13,700) [read]. Supply-chain risk; never enable |
| Learning | `TraceCollector` → local trace store. Router by query class (code, math, short, long, general) after 5 samples, scored 60% success / 40% feedback. "SFT router" is a mapping, not weight training; GRPO is a stub. Spec search uses a frontier "teacher" model, so traces would leave the PC [read via docs summary] |
| Port | Serves on 8000 by default, the same as ALFRED [read] |

**2026-11-25 follow-up:** at the owner's request a second scan at `86f75ef` adapted complexity routing, per-answer
model and timing, the injection filter and the spoken briefing, and built Telegram, skills, A2A and analytics
independently; mining, Docker tools and the skill market were excluded (the private reference notes section J).
That confirms the disposition below; items 1, 3 and 5 of the list remain partly open for 3.0.

**Disposition (recommended): PATTERN_ONLY.** Do not add the assistant reference as a dependency or sidecar now. The reasons:
it is alpha with a heavy core, it keeps second data stores, it has no approval gate, it routes this GPU away
from Ollama, and ALFRED already has the registry, MCP, scheduler, bots and memory it would replace. Adopt these
ideas in ALFRED code, written independently:

1. **Trace record** per assistant turn: task class, tool names, outcome, latency, model, tokens, owner feedback.
   No content, so it fits the existing redacted audit.
2. **Query-class model router** that learns from those traces, with a fixed fallback and a minimum sample count.
   Prove it on a held-out set before it changes any default (ties to AI-15/AI-16).
3. **Agent → tool loop** with the registry as the only door and permission level as data on each tool.
4. **Local eval harness**: curated cases per module, run on demand, results stored by model and commit.
5. **Hardware probe**: VRAM, RAM and model size before choosing a model, and refuse models that would swap.

Reconsider an isolated sidecar only if a measured gap appears that these five cannot close.

## 3. External data sources

### Shopping and prices

| Source | Status [read unless noted] | Usable? |
| --- | --- | --- |
| Amazon PA-API 5.0 | Deprecated; calls return 403 "deprecated". Replaced by the Creators API | No |
| Amazon Creators API | Needs Associates enrolment and **10 qualifying sales in 30 days**, approved per region; OAuth tokens | No (owner is not an affiliate) |
| Flipkart Affiliate API | Docs page 404 [unverified] | No, until rechecked |
| Best Buy API | Free key; caching "only on a temporary basis"; links expire after 7 days; likely US/Canada | Later, for a US pack only |
| Walmart | Data re-use prohibited in the terms read; affiliate API not found | No |
| Keepa | Page unreadable; believed paid [unverified] | No (paid) |
| Open Products Facts | Free; ODbL; nightly exports; non-food only | Yes, for product identity by barcode |

Conclusion: no free, legitimate live-price API exists for India. Shopping 3.0 should work on **prices the
owner enters, imports (order emails, invoices, statements) or pastes from a page**, compare them deterministically,
and link to verified retailer pages, just as Travel links to verified sites. Price history means observed history
only. Any scraping needs a new owner decision; Scrapling is approved only for the Career pilot.

### Food and nutrition

| Source | Status | Usable? |
| --- | --- | --- |
| USDA FoodData Central | Free data.gov key, 1,000 req/hour, **CC0** [read] | Yes, as a nutrition reference (US foods) |
| Open Food Facts | Free; ODbL, share-alike; 15 reads/min; asks for bulk exports for offline use [read] | Yes, via a local export; keep it private and do not redistribute derived data |
| IFCT 2017 (India) | Page 404 [unverified] | Recheck; Indian nutrition values are needed for the owner |
| Recipe datasets | Not researched; many public sets (for example RecipeNLG) are non-commercial | Start with owner-written recipes plus model drafts that the owner saves; scale them with deterministic code |

### Recalls and product safety

| Source | Status | Usable? |
| --- | --- | --- |
| US CPSC | Free JSON at `saferproducts.gov/RestWebServices/Recall?format=json`, no key stated [read] | US pack |
| US NHTSA | Vehicle recalls; bulk VIN lookups prohibited [read] | US pack, per vehicle |
| Japan CAA | Recall site, no API or feed; Public Data License 1.0 with source credit [read] | Manual or link only |
| EU Safety Gate, UK OPSS, FSSAI (India) | Pages 404 or unreadable [unverified] | Recheck in a normal browser |

For the owner (India) there is **no confirmed machine-readable recall source**. Show recall checks as
"not available for India" rather than "no recalls found".

### Legal sources

| Source | Status | Notes |
| --- | --- | --- |
| Germany gesetze-im-internet.de | XML, daily XML table of contents, free use and re-use [read] | Current text only; not the official version (that is recht.bund.de) |
| Japan e-Gov law API v1 | XML, no key seen; current in-force text; revision IDs `LawId_YYYYMMDD_…` [read] | Site marked alpha; v2 not read |
| India Code, eGazette | India Code 403; eGazette web portal only [read] | No API found; gazettes carry publish dates |
| UK legislation.gov.uk, EUR-Lex, US govinfo/eCFR, UAE | Fetches failed or were blocked [unverified] | Recheck in a normal browser |
| India consumer complaints | National Consumer Helpline: portal, app, WhatsApp, SMS, phone 1915; integration only through a "Convergence Partner" scheme [read]. e-Daakhil host did not resolve [unverified] | Drafts only; the owner files them |

No official source read here gives point-in-time law. ALFRED must store each provision with its own effective
date, retrieval date and source, and must say "current as retrieved on <date>", not "in force".

### Privacy-law register

DPDP (India), GDPR, UK GDPR / Data (Use and Access) Act 2025, APPI (Japan) and UAE PDPL pages all failed or gave
no household scope this session [unverified]. Do not write applicability claims until they are read. Known from
general knowledge, to verify: GDPR Art. 2(2)(c) household exemption; Japan's APPI triennial review policy was
decided on 2026-01-09 [read on ppc.go.jp].

### Libraries (all pure-Python or with cp312 Windows wheels)

| Library | Version [read] | Use | Add now? |
| --- | --- | --- | --- |
| Babel | 2.18.0 changelog, CLDR 47 (CLDR 49 is current) | Locale number, date and currency formatting | Yes, at Phase 1 (PyPI version unverified) |
| tzdata | 2026.6, Apache-2.0 | IANA zones on Windows | Already pinned: 2025.3 (Windows), 2026.6 (Linux). Align the Windows pin in its own reviewed change |
| pint | 0.26.2, BSD-3, Python ≥ 3.12 | Kitchen and unit conversion | Only if a hand-written unit table proves insufficient |
| OR-Tools | 9.15.6755, cp312 win_amd64, 23.9 MB | Meal-plan optimisation | No; a scoring loop is enough until proven otherwise |

## 3b. India API review — 2026-11-26

Source list: `pawapawa007/awesome-india-apis` (MIT, 0 stars, last push 2026-08-12). Of its 81 doc links, 39 answered
HTTP 200, 6 redirected, and the rest returned 403, 404 or no answer. Already covered in ALFRED: Google Weather and
Air Quality, Open-Meteo, NDMA SACHET, CoinGecko, ECB rates, NSE's Nifty list, Finnhub, FRED, World Bank, AMFI, Nager.

| Finding | Status |
| --- | --- |
| India PIN codes, `api.postalpincode.in` | Works without a key (tested with 110001); third-party operator. Prefer India Post's PIN directory on data.gov.in (GODL-India) kept on the PC |
| data.gov.in API (Agmarknet mandi prices) | Needs an API key (400 without one); dataset licence GODL-India [read]; individual key terms unverified |
| Indian news RSS | Times of India responds; The Hindu did not |
| Zerodha Kite Connect | Personal API free for orders, GTT, alerts and portfolio; data plan INR 500 a month [search, Zerodha pages] |
| UPI deep links | `upi://pay` with `pa`, `pn`, `am`, `cu`, `tn`; NPCI linking spec 1.6 (old draft) [search] |
| Razorpay | Unregistered individuals can onboard with PAN plus two business proofs (Udyam accepted); for receiving money [search] |
| SMS OTP | TRAI DLT needed; Firebase phone auth about USD 0.07 per Indian SMS, first 10 a day free [search, Google pricing page] |
| Gov ID and data | See prompt §5.15: AA, AUA/KUA and GST closed to individuals; API Setu needs an approved organisation |
| Flipkart Affiliate API | Still documented (product feed v1.1.0, search, 20 calls a second); the index URL 404s but inner pages exist [search] |
| Swiggy MCP (Food, Instamart, Dineout) | Builders Club since 2026-04-17: individual-developer applications, staging first, production by invite [search, mcp.swiggy.com] |
| Zomato MCP | Hosted MCP with OAuth for AI clients; scope reports conflict [search] |
| Health | ABDM sandbox open on paper, individuals often rejected; NPPA ceiling-price lists are official PDFs; no current Jan Aushadhi list found |
| SWAYAM / NPTEL | No API; official semester course lists as PDFs |

## 3c. Smart display, wake word and smart home — 2026-11-27

Scope from the owner (passed on from the 2.0 audit session): a smart-display theme toggled in Settings, widgets built
from the dashboard, a "Hey ALFRED" wake word, smart-home control and a photo frame, with a video lock screen. Prompt
§5.17 holds the design; this table holds the evidence. Sources are search results unless marked; recheck each before
adding a dependency.

| Option | Licence and cost | Fit | Disposition |
| --- | --- | --- | --- |
| sherpa-onnx keyword spotting | Code Apache-2.0 (PyPI, SourceForge listings); cp312 Windows x64 wheels; model licences not yet read | Open vocabulary: "hey alfred" as text, no training; CPU, ONNX | **Recommended**, pending the model licence and a measured false-wake test |
| openWakeWord | Code Apache-2.0; official pretrained models CC BY-NC-SA 4.0 (Hugging Face model card); custom models may inherit NC from training features (third-party reading) | Needs a trained "hey alfred" model | Fallback only if the NC terms are acceptable for a free, non-commercial ALFRED; owner decision |
| Picovoice Porcupine | Needs an AccessKey checked online at start; forum reports say free-tier keys stop after 2026-06-30 (secondhand, conflicts with the pricing page) | Good accuracy, but a key and a server check | **Rejected**: online key check and an uncertain free tier |
| microWakeWord | Licence of the library not confirmed; built for microcontrollers (TensorFlow training) | ESP32 satellites, not the PC | Not adopted; UNVERIFIED |
| Whisper always listening | Already installed (AI-18) | Too heavy to run all the time | Rejected for wake; Whisper still transcribes after the wake word |
| Home Assistant REST API | HA is Apache-2.0; ALFRED calls `POST /api/services/<domain>/<service>` with a long-lived token over the LAN using the installed `requests` (developers.home-assistant.io) | One hub for Matter, Zigbee, Hue, Shelly, Tuya-local and the rest; no new Python dependency | **Recommended** |
| Direct Matter (python-matter-server) | Licence not confirmed in results; needs IPv6, link-local multicast, Bluetooth for commissioning, a container with host networking | Heavy for a Windows desktop app; Home Assistant already ships it | Not adopted; UNVERIFIED |
| Per-brand libraries (Kasa, Tuya, WiZ) | Licences vary (to check); Tuya local keys need a one-time cloud login | One library per brand | Not adopted; go through Home Assistant |

False-wake and CPU targets to measure before acceptance (targets, not results): at most one false wake in 24 hours of
ordinary household audio, at least 90% detection across the household's voices at 2 metres, under 5% of one CPU core
while listening.

## 3d. Slate Desktop review, EU law and rival assistants — 2026-11-27

**Slate Desktop for Windows 11** (`QuiteAFancyEmerald/Slate-Desktop-for-Windows-11`, `main` read 2026-11-27, GPL-3.0):
a Python CLI that downloads Windows "ricing" tools listed in `sources.json`; the user then runs each one. Its own
Python libraries are `requests`, `colorama` and `py7zr` (unpinned).

| Item | What it is | Disposition |
| --- | --- | --- |
| The project as a whole | OS-modification setup tool (GPL-3.0); patches theme files, changes registry and services; says it cannot be fully uninstalled | NOT ADOPTED: ALFRED is an app and never modifies Windows |
| `requests` | HTTP client | Already in ALFRED (`requests==2.34.2`) |
| `colorama`, `py7zr` | Coloured console text; 7-Zip archives | Not needed |
| AME Wizard + ReviOS, Optimizer, winutil, Windows-On-Reins, WinMemoryCleaner, TCP Optimizer | System tweak and "debloat" playbooks | REJECTED: system-wide changes, against the security rules |
| SecureUXTheme, UXThemePatcher, 7TSP, Windhawk, ExplorerPatcher, StartAllBack, Mica For Everyone, DWMBlurGlass, ExplorerBlurMica, TranslucentTB, MacType | Patch or inject into Windows shell and system files | REJECTED for the same reason |
| Rainmeter (and Zephyr, Sonder skins) | Desktop widget engine and clock skins | IDEA ONLY: ALFRED's own widgets (§5.17); no code or skins copied (skin licences unknown) |
| Wallpaper Engine | Paid video wallpaper (Steam) | IDEA ONLY: ALFRED's own video lock screen from the person's files |
| Acrylic and Mica look | Visual style | IDEA ONLY: CSS `backdrop-filter` in the display theme |
| FFmpeg, ImageGlass, K-Lite | Media tools | Not needed: the browser plays the person's MP4 and images; reconsider FFmpeg only if a common video will not play |
| NextDNS, Startpage, Ungoogled Chromium, uBlock Origin | Privacy tools on the user's own PC | Out of scope; the person's own choice |
| Massgrave activation, StartAllBack "seven seas", Bypass Paywalls Clean, Medium Parser | Piracy or paywall bypass recommended in the README | REJECTED; ALFRED never recommends or uses them |
| PowerToys, winget, UniGetUI, PowerShell 7, Obsidian, ShareX, Peazip, Czkawka | General utilities | Not relevant to ALFRED |

**EU law** (search results, mostly law-firm summaries; check EUR-Lex before an EU release):
- AI Act Article 50 transparency applies from 2 Aug 2026. The Digital Omnibus (reported as Regulation (EU) 2026/1744,
  in force 27 July 2026) moved high-risk deadlines to 2 Dec 2027 and 2 Aug 2028 but not Article 50; marking for
  systems already on the market has a grace period to 2 Dec 2026 [Gibson Dunn; Jones Walker; legalithm].
- Cyber Resilience Act: reporting of actively exploited vulnerabilities and severe incidents since 11 Sept 2026 through
  ENISA's Single Reporting Platform; unmonetised free and open-source software is outside the Act [European Commission
  CRA reporting page; ENISA SRP factsheet; Travers Smith].
- EU–US Data Privacy Framework: upheld by the General Court in Latombe (3 Sept 2025); appeal pending at the Court of
  Justice; still a valid transfer route for now [IAPP; Baker McKenzie; WilmerHale].
- GDPR household exemption Art. 2(2)(c), Art. 9, 15–22, 25, 32–34 and Chapter V are from the regulation itself
  (known text; re-read before release).

**Rival assistants** (reviews of varying quality, no measured latency found): Alexa+ leads smart-home control (one
review cites a 96% first-attempt rate; original benchmark not found) and is cloud-only; Gemini for Home replaced Google
Assistant on supported Nest devices; ChatGPT voice uses chat memory and connectors (Gmail, Calendar) but has no native
home control [krater.ai; aiomnifeed; digitaltatva]. These feed prompt §5.18 only as targets, not as facts about ALFRED.

## 3e. Wellbeing companion sources — 2026-11-27

- Tele-MANAS, India's national tele-mental-health helpline: 14416 or 1-800-891-4416, free, 24×7, launched 10 Oct 2022,
  about 20 languages, 53 cells (jipmer.edu.in, iitk.ac.in, PIB documents 2024–2025, Oct 2026 news reports). Emergency
  number 112. Recheck before release.
- Professional guidance: the American Psychological Association says AI is not regulated like licensed clinicians and
  should not be relied on in a crisis; the American Psychiatric Association's 2026 position calls for oversight; the
  AMA asks that chatbots make clear they are not human and never present themselves as licensed clinicians
  (apa.org, psychiatry.org, ama-assn.org).
- Evidence of risk: a 2026 study found mental-health chatbots struggle with suicidal behaviour (arXiv 2605.04321); the
  World Economic Forum (June 2026) warns that content filters do not address AI dependency.
- Voice-tone model candidate: SpeechBrain `emotion-recognition-wav2vec2-IEMOCAP`, model card licence Apache-2.0,
  trained on IEMOCAP (acted English speech; a third-party listing reports about 75–79% accuracy on that data). The
  IEMOCAP corpus terms, emotion2vec and audeering licences are not yet checked (huggingface.co, promptlayer.com).
- AI Act on emotion recognition: Art. 5(1)(f) bans it in workplaces and education (medical and safety exceptions);
  elsewhere Art. 50(3) requires telling the people exposed. No source addresses home use directly; treating home use
  as allowed with notice is an inference (stibbe.com, artificialintelligenceact.eu, ai-act-service-desk.ec.europa.eu).
- Not found: WHO safe-messaging guidance written for chatbots, and any Indian rule specific to AI mental-health tools
  (ICMR or otherwise). Search again before acceptance. India's Mental Healthcare Act 2017 and RCI registration of
  clinical psychologists are known background; re-read before relying on them.

## 3f. Everyday life pack sources — 2026-11-27

- Scam reporting: Sanchar Saathi **Chakshu** (sancharsaathi.gov.in/sfc/) is for suspected fraud calls, SMS and
  WhatsApp messages where no money was lost, received in the last 30 days, with OTP verification; once money is lost,
  report at **cybercrime.gov.in** or call **1930** (services.india.gov.in, sancharsaathi.gov.in advisories, bank
  notices). Sanchar Saathi's own scam leaflets (loan apps, investment, credit card) are useful for the explanations.
- Jeevan Pramaan: pensioners aged 80 and over from 1 October, others 1–30 November; news reports for 2026 note that
  this rests on a standing order rather than a fresh notice (Business Today, Kotak Neo, Outlook Money). Recheck with
  the Jeevan Pramaan portal each year.
- Air quality: data.gov.in lists CPCB real-time AQI and SAMEER AQI, but says "the API for this resource does not exist";
  CPCB publishes a daily city AQI bulletin as a PDF (cpcb.nic.in); aggregators such as aqicn.org and IQAir copy CPCB
  data, licences unchecked. Heatwaves: reuse NDMA SACHET alerts already in Travel.
- Not yet checked: Bharat BillPay access rules for an individual developer (assumed closed), Parivahan e-challan and
  FASTag page terms (links only), the national immunisation schedule source for vaccination reminders.

## 3g. Household pack two sources — 2026-11-27

- myScheme (NeGD): a search and eligibility-check site for central and state schemes (counts differ by source:
  about 1,360 to 4,000+); no public developer API or data.gov.in dataset found; support contact on the site
  (myscheme.gov.in, negd.gov.in, PIB 2022 factsheet). ALFRED keeps its own dated scheme rules from official pages.
- HUID: a six-digit alphanumeric code on each hallmarked item, verifiable with "Verify HUID" in the BIS Care app
  (Android and iOS) or on the BIS site; HUID is now also compulsory for hallmarked silver (bis.gov.in FAQ, PIB, Business
  Today Dec 2025 and Nov 2026).
- Argos Translate: MIT or CC0 dual licence; Hindi and English models; an older PyPI page says its CTranslate2 engine had
  no Windows binaries, which must be rechecked for current releases (pypi.org, GitHub README).
- Not yet checked: BESCOM or other utilities' outage pages and terms; LPG providers' booking pages (links only).

### 3h. Pack four sources (2026-12-02)

- Have I Been Pwned ([API v3 documentation](https://haveibeenpwned.com/API/v3)): the Pwned Passwords range API is free
  with no key and takes only the first 5 characters of a SHA-1 hash (k-anonymity). The email lookup
  (`breachedaccount`) needs a paid API key and receives the address itself. Breach data that is displayed must credit
  HIBP with a visible link (CC BY 4.0). Decision: the password check and a link only; email monitoring is not adopted.
- Not checked yet, to verify when L3-ITR, L3-ENERGY and L3-NOMINEE are built: the AIS and Form 26AS download formats,
  state electricity tariff orders, and the current SEBI and AMFI nomination rules.

## 4. Owner decisions

1. **Timing — DECIDED 2026-11-18**: the owner chose "Wait for 2.0 gates". No 3.0 code starts until the owner says
   the 2.0 release gates are met. Research and documentation may continue.
2. **The assistant reference — SETTLED 2026-11-25**: ideas were adopted into ALFRED code and nothing of the assistant reference is run
   (the private reference notes section J).
3. **Shopping prices — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: prices the person enters or imports, plus web-found prices, each a dated
   observation labelled by trust (recorded, imported, web-found) with a link. No paid price source.
4. **Country packs — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: India in full first. US, UK, DE, JP and AE are tested formatting, unit, time-zone,
   holiday and currency packs only, with no provider or legal claims until their sources pass the same checks.
5. **Languages — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: English first, Hindi second. Hindi UI text is translated, then reviewed by a Hindi reader
   before it ships; until then Hindi is labelled "preview". Babel already covers Hindi number and date formats.
6. **Recipes — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: the person's own recipes plus model or web drafts they choose to save, each with its source.
   No bulk recipe dataset.
7. **Wake word engine — DECIDED 2026-11-27 (owner delegated: "do whats best u dont need my decision")**: sherpa-onnx
   keyword spotting (Apache-2.0) with its English GigaSpeech zipformer KWS model (3.3M, published as Apache-2.0; the
   licence inside the pinned release tarball is read when it is pinned). The keyword is plain text, so no training.
   openWakeWord is not used (its models are CC BY-NC-SA). Accepted only after the measured false-wake and CPU test.
8. **Smart-home hub — DECIDED 2026-11-27 (owner delegated)**: Home Assistant on the home network is the only bridge.
   Allowed: lights, plugs and switches, fans and scenes made only of those; sensors are read-only. Never: locks, garage
   doors and gates, alarms, cameras, heaters, geysers, gas and water valves, or a plug labelled as one of them.
9. **Photo frame source — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: trip photos already in ALFRED plus one local folder each person picks. Google
   Photos is not used (it would need a new Google permission).
10. **EU users — DECIDED 2026-11-27**: the owner chose "India first". 3.0 is built and accepted for India; prompt §7.3
    is kept as the checklist for a later EU review, which must happen before any EU release.
11. **Voice tone — DECIDED 2026-11-27**: the owner chose "Add voice tone". The companion may read the tone of the
    consenting person's own voice, under the rules in prompt §5.19; faces are never analysed. Model DECIDED 2026-11-27
    (owner delegated): `emotion2vec_plus_base`, FunASR Model License 1.1 (read 2026-11-27 at
    github.com/modelscope/FunASR MODEL_LICENSE: free use, copying, modification and sharing with credit and the model
    name kept). Not SpeechBrain's IEMOCAP model, because the corpus has its own research terms. Tone stays off until a
    measured test on consenting voices passes.
12. **Professional review — DECIDED 2026-12-02 (owner: "Settle 3.0 decisions")**: the companion stays labelled "preview" until a qualified mental-health
    professional reviews its case set and answers. The crisis check and helplines work in preview from the start.
13. **Digital legacy — DECIDED 2026-11-27**: after comparing Google's Inactive Account Manager (inactivity timer,
    3–18 months, warnings, SMS-verified download) and Apple's Legacy Contact (access key plus a death certificate checked
    by Apple), the owner said it was not needed and asked for a suggestion. Chosen: no trusted-person or remote unlock
    (a second door into S2 data for a rare need, and ALFRED has no server to verify a death); instead a printable family
    information sheet with no balances, numbers or secrets. Data recovery stays with the passphrase-locked backup key.
14. **Translation — DECIDED 2026-11-27 (owner delegated)**: Argos Translate (MIT) on CTranslate2 (MIT). PyPI
    `ctranslate2` 4.8.1 ships win_amd64 wheels for CPython 3.10–3.14, so the Windows check is met. Each language
    model's licence is shown before download; English↔Hindi first, quality measured.
15. **Payments and trading — DECIDED 2026-11-27 (owner delegated)**: payments are UPI links and QR only (no provider,
    ALFRED never moves money), in 3.1. Trading uses each person's own free Kite Connect Personal key (orders, GTT,
    holdings; no market data) behind its toggle and per-ticket confirmation, in 3.2, after SEBI's retail algo rules
    for API orders are checked.
16. **SMS sign-up — DECIDED 2026-11-27 (owner delegated)**: Firebase phone authentication. Google delivers the SMS, so
    no DLT registration; SMS codes need the Blaze plan (since September 2024), so the key can charge and is never
    bundled. Each household connects its own project with a budget alert; off by default; in 3.2.
17. **Windows Hello step-up — DECIDED 2026-11-27 (owner delegated)**: `webauthn` (duo-labs py_webauthn,
    BSD-3-Clause), built in the 3.0 security slices.
18. **Career 3.0 — DECIDED 2026-11-27 (owner delegated)**: opened and placed in release 3.2 (prompt §11a).

No owner decision is open. The reviewer for decision 12 is still to be found.
The DigiLocker API waits only on NeGD's partner approval.
