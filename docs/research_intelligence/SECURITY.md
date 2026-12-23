# Research Intelligence: security

| Risk | Control |
| --- | --- |
| Private data sent out | Only the public question is sent; `check_public` and `about_someone` refuse private ones, again before each text source. Tavily says it may use queries to improve its service and pass them to other search providers. SEC lookups also send your e-mail as the contact SEC asks for (owner approved) |
| Own-site index | Each person's sites and results are filtered by their id; pages go through the same reader checks; the index holds only public pages and is not backed up |
| Another person's research | Every read, cancel, export and recall filters by the signed-in owner |
| SSRF | Existing pinned transport: HTTPS only, public addresses only; every redirect is checked again |
| Robots and size | robots.txt obeyed (unreadable means no); 2 MB per page, 20,000 characters kept |
| Prompt injection | No model reads page text. Lines that instruct an AI are removed from pages and are never findings |
| Script in page text | Page script, forms and hidden text dropped; the page escapes all source text and links only HTTPS; export escapes Markdown and HTML |
| Runaway use | Budgets above, 2 open runs, 20 an hour, one lease per run, at most 3 starts |
| Audit | One log line per task (run, source, status, code, count; no question text). Google calls are also in the travel request log |

Known limits: a saved finding is page text that Ask ALFRED may later read as memory; save only what you have checked.
The injection filter is a pattern list and can be evaded.
