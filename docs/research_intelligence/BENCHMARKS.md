# Research Intelligence: benchmarks

```powershell
python manage.py test tests.test_research_benchmarks
```

Every source in these cases is synthetic. They measure what ALFRED does with evidence, not whether the world agrees.

| Case | Accepted when | Mocked | Live 2026-12-22 |
| --- | --- | --- | --- |
| Night ride Whitefield → Pondicherry (Hunter 350, pillion, ≤320 km, by 7 AM) | Distance checked against the limit, departure time, stops with hours, closed and unknown stops flagged, nothing uncited | Pass | BLOCKED: not run; needs the owner's Google key |
| Same, business site silent / no key | Single source with a warning / reported blocked, no invented stop | Pass | — |
| Java and Spring Boot | Official page agrees with a second source | Pass | Official page's own sentence leads; SINGLE_SOURCE (no search provider) |
| Sources disagree | CONFLICTING with both sides | Pass | — |
| Government registration rule | Not VERIFIED without an official source | Pass | No finding: the portal's home page does not state the rule |
| Product compatibility | One shop page stays SINGLE_SOURCE | Pass | BLOCKED: needs web search |
| Job market | Listings used | Pass | Not run |
| Stock data | Old statements OUTDATED | Pass | Not run |
| Hospitals and emergency | Listed with hours, "phone ahead" gap | Pass | BLOCKED: not run; needs the Google key |
| Old research | OUTDATED later; recalled only to its owner | Pass | — |

Without a general web search, live answers lean on Wikipedia, news headlines and the fixed official pages. Questions
outside those often end with few or no findings. That is the main gap.
