# Research Intelligence: sources

| Source | Needs | Sends out | Paid | State |
| --- | --- | --- | --- | --- |
| Web search (Tavily) | your free Tavily key | question | no: 1,000 a month, then it stops | Built 2026-12-23; not run live |
| Wikipedia and Google News | nothing | question | no | Available; checked live 2026-12-22 |
| Official pages | nothing | the page address | no | Available; checked live 2026-12-22 |
| Bharatiya Nyaya Sanhita | on this PC | nothing | no | Available |
| Public job sites | nothing | question | no | Reuses Career; mocked here |
| SEC EDGAR | your e-mail as contact | symbol, contact | no | Reuses the desk; mocked here |
| Stock evidence | nothing (Yahoo) | symbol | no | Reuses the desk; mocked here |
| Google Places search, nearby, Routes | your Google Maps key | place names, coordinates | yes | Mocked here; not run live |

Every call returns the same `Source` shape (title, address, category, times, excerpt, organisation, provider) or a
stable error code. Google calls go through the travel cache, so travel budgets, caching and the request log apply.

## Web search: Tavily

Chosen by the owner 2026-12-23. Create a free account at app.tavily.com and save the key in Settings (no card; leave
pay-as-you-go off and it never charges). A research run uses one search. Without a key the step shows as blocked.

Its terms grant use for "internal business purposes" and its use policy bars automated harvesting "except as expressly
permitted". Neither mentions personal use. Keeping a few results in your own research history was judged ordinary use;
that is a judgement, not something Tavily has confirmed.

Not used: Google grounding (the Gemini terms forbid collecting its links or fetching those pages), Brave (standard terms
forbid storing results), Google Custom Search (closed to new customers).

## Opening hours

Google Places results now ask for current and regular opening hours and the website (owner, 2026-12-22). This uses a
higher Google billing tier; ALFRED's 3,000-a-month cap may be above Google's free allowance for that tier. Check the
Google Cloud console.
