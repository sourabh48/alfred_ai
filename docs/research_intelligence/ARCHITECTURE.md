# Research Intelligence: architecture

A public question is planned, worked through in the background, turned into quoted findings and shown with its
sources. It reuses ALFRED's own privacy gate, HTTPS transport, job queue, travel providers, investment desk, job
sites and memory. It adds no new dependency, orchestrator or provider base.

```
/research/ page ── /api/ai/research/ (owner-scoped)
        │ question: web_lookup.check_public + about_someone
        ▼
research/runner.py ── one ResearchRun row; Huey job with a lease; resumed every 2 minutes if the app stopped
        │   planner.py   fixed source menu, budgets
        │   workflows.py kind of question, official pages, later steps (ride: places → route → stops)
        ▼
research/providers.py ── Wikipedia + News, BNS law, job sites, SEC, stock packet, Google Places / Routes
research/pages.py     ── official and result pages over public_http, robots, redirects re-checked
        ▼
research/claims.py  ── quoted sentences grouped into support / against
research/evidence.py ── status and reasons, judged on the day they are read
        ▼
report, Markdown export, "save to memory" (verified findings only)
```

| File | Owns |
| --- | --- |
| `apps/ml_engine/services/research/` | The engine |
| `apps/ml_engine/models/research.py` | `ResearchRun` (migration `0006_research_run`) |
| `apps/ml_engine/api/research.py` | List, start, read, cancel, export |
| `templates/research.html`, `static/js/research.js` | The workspace page |

Tasks, sources and claims are JSON on the run row. There are no separate task or claim tables: nothing queries
across runs except recall of the owner's last 50 questions.

The local model has one job: at most three extra search queries from the question. It never reads a fetched page
and never writes a finding.
