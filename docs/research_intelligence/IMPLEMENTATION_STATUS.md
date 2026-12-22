# Research Intelligence: implementation status

As of 2026-12-23, on master at `88b5e479`; CI run #354 passed (all jobs, full browser suite included).

| Component | Status | What is missing or true |
| --- | --- | --- |
| Repository audit | COMPLETE | |
| Planner and runner with limits | COMPLETE | Spend is limited by number of paid calls, not money. No browser operations are used |
| Source adapters | COMPLETE | Over existing services; Google uses travel budgets and cache |
| Own-site search on this PC | COMPLETE | Only the sites you list; no PDFs or script-only pages |
| General web search | PARTIAL | Tavily built and mocked; needs your free key; not run live |
| Page reader | COMPLETE | Pages that need scripts give no text |
| Evidence model and statuses | COMPLETE | |
| Claim extraction and cross-checking | PARTIAL | Word and figure matching; English only |
| Research memory | PARTIAL | History, recall, check again, save verified. No scheduled re-check; Ask ALFRED does not search past runs |
| Workflow: travel and route | PARTIAL | Mocked only; no fuel range, safety or weather |
| Workflow: hospitals and emergency | PARTIAL | Mocked only; does not confirm a casualty department |
| Workflow: technical | PARTIAL | Official pages plus web search; search not run live |
| Workflow: government and compliance | PARTIAL | Vehicle portal home page only; live run found no rule |
| Workflow: product | PARTIAL | Relies on web search, not run live |
| Workflow: financial | PARTIAL | Needs a typed symbol (for example INFY.NS); mocked only |
| Workflow: career | PARTIAL | Lists job-site results; no market summary; mocked only |
| Workspace page | COMPLETE | Export is Markdown only |
| Security | COMPLETE | Known limits in [SECURITY](SECURITY.md) |
| Tests | COMPLETE | One new Chrome test; only part of the browser suite was rerun |
| Benchmarks | PARTIAL | Synthetic cases pass; live ride and hospital cases not run |
| Documentation | COMPLETE | |
| Research from Ask ALFRED chat | NOT STARTED | The Research page is the only entry |

## Commands run

```powershell
python manage.py test tests.test_research_evidence tests.test_research_pages tests.test_research_runs tests.test_research_benchmarks
```

```powershell
python manage.py test tests.test_user_data_browser.UserDataBrowserTests.test_research_workspace_progress_citations_memory_export_and_accessibility
```

- The first: 64 tests OK. The second (real Chrome, faked model, accessibility at 1440 and 390 px, light and dark): OK.
- Full backend suite in four shards: 3,890 tests, 10 failing. Eight passed when run alone (load from running four
  shards at once), one was the missing page-reader listing (fixed), one was already fixed on master (merged).
- Two public questions run live on a throwaway database ([BENCHMARKS](BENCHMARKS.md)).
- The 21 Chrome tests touching navigation, trips and the phone page, plus the travel planner ones: 39 tests OK, 2 skipped.
- Hosted CI run #354 on `88b5e479`: all 11 jobs passed.
- Added 2026-12-23, after that run: Tavily search; research, settings and three Chrome tests OK locally.
- Not run: any live Google or Tavily call.
