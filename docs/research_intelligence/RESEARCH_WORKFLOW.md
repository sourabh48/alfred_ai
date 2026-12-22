# Research Intelligence: workflow

1. **Start.** The question (300 characters at most) passes the privacy gate. A question about a person you know, or
   with an e-mail address, amount or account number, is refused. Limits: 2 open runs, 20 an hour.
2. **Detect the kind** by fixed words: travel and route, hospitals, stocks, career, government, software, product,
   general. The kind sets how fresh and authoritative facts must be.
3. **Plan.** Wikipedia and News for the question (and up to three model-suggested queries), BNS for legal words, the
   workflow's own sources, and official pages for Spring Boot, Java, Python, Django, vehicle registration.
4. **Work.** One task at a time. Each result is saved before the next, so a restart continues where it stopped.
5. **Follow up (depth 2).** Route after both places are found, stops after the route, result pages after search.
6. **Finish.** `ready` (every step worked), `partial` (something failed, was blocked or hit a limit, and there are
   sources), `failed` (no source at all) or `cancelled`.

| Limit | Default | Ceiling |
| --- | --- | --- |
| Depth | 2 | 2 |
| Queries | 8 (ride 20) | 30 |
| Sources | 20 (ride 60, hospitals 30) | 60 |
| Seconds | 300 | 900 |
| Retries of a passing error | 1 | 3 |
| Paid lookups | 0 (ride 8, hospitals 2) | 10 |
| Pages opened | 4 (ride 6) | 12 |

Browser operations: none. Pages are read over HTTPS; no browser is driven.

## Night ride

"From A to B … 320 km … by 7 AM" gives: both places, a two-wheeler route, distance against your limit, latest
departure (riding time plus one hour of stops, for tomorrow), and fuel, food, shop and hospital searches about every
80 km. Each stop shows Google's listed hours and whether that means open when you pass. A stop with a website is
opened; only a "24 hours" statement there counts as confirmation. Missing or closed stops are listed as gaps.

Not considered: the bike's fuel range, the pillion's effect, road safety at night, weather.
