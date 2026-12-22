# Research Intelligence: sources

| Source | Needs | Sends out | Paid | State |
| --- | --- | --- | --- | --- |
| General web search | a provider | question | — | **BLOCKED**: none chosen |
| Wikipedia and Google News | nothing | question | no | Available; checked live 2026-12-22 |
| Official pages | nothing | the page address | no | Available; checked live 2026-12-22 |
| Bharatiya Nyaya Sanhita | on this PC | nothing | no | Available |
| Public job sites | nothing | question | no | Reuses Career; mocked here |
| SEC EDGAR | your e-mail as contact | symbol, contact | no | Reuses the desk; mocked here |
| Stock evidence | nothing (Yahoo) | symbol | no | Reuses the desk; mocked here |
| Google Places search, nearby, Routes | your Google Maps key | place names, coordinates | yes | Mocked here; not run live |

Every call returns the same `Source` shape (title, address, category, times, excerpt, organisation, provider) or a
stable error code. Google calls go through the travel cache, so travel budgets, caching and the request log apply.

## Why there is no Google-grounded search

The Gemini API terms (effective 2026-03-23, "Grounding with Google Search") forbid collecting the returned links
programmatically or using them to find pages to fetch, and limit storing the results. Searching and then opening the
pages, which this engine does, is therefore not allowed, so it was not built.

To add search: choose a provider whose terms allow storing and opening results (Brave's standard terms forbid storing them) and
replace the `web_search` adapter. Nothing else changes.

## Opening hours

Google Places results now ask for current and regular opening hours and the website (owner, 2026-12-22). This uses a
higher Google billing tier; ALFRED's 3,000-a-month cap may be above Google's free allowance for that tier. Check the
Google Cloud console.
