# Research Intelligence: performance

Measured 2026-12-22 on the owner's PC, live network, no local model:

| Question | Time | Sources | Paid lookups |
| --- | --- | --- | --- |
| Java version for Spring Boot | 14–17 s | 10 | 0 |
| Vehicle registration transfer between states | 15–23 s | 9 | 0 |

- Tasks run one after another; most of the time is page and news requests. Running them in parallel is the first
  speed-up if this is too slow.
- Time with the local model adding queries: not measured.
- A ride or hospital run with a real Google key: not measured.
