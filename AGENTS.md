# ALFRED — instructions for coding agents

This file is the shared rule book for every coding agent (Claude Code, Codex and others).
`CLAUDE.md` adds only Claude Code specifics.

## What ALFRED is

- A local Windows desktop app: Django, Python, SQLite, Waitress, Huey and a local Ollama engine.
- It runs on this PC or the home network (LAN). There is no cloud database.
- Do not add cloud deployment wiring, cloud credentials or cloud runtime templates without a new owner decision.
- Keep runtime secrets in untracked local files such as `config/local.env`.

## Rules that always apply

- Money maths uses `Decimal`. Never use floats for canonical figures.
- Keep each owner's data isolated. Authentication and privacy checks always apply.
- Sensitive data stays on the PC: financial records, documents, private history and keys.
- Preserve existing financial records and the signing and encryption keys.
- No silent money writes, trading, bookings or production changes.
- Never touch the owner's checkout (`F:\ALFRED\alfred_ai`) or personal runtime. Test with synthetic, isolated data.
- No production change, Pages or branch-protection change, unapproved merge, private history upload, new or paid
  credentials, currency or valuation change, privileged runtime change, destructive operation, or weakening of
  security or AI safeguards without the owner's explicit approval.
- Private knowledge Git sync stays disabled.
- Commits and pull requests carry only the owner's name. No co-author, tool or AI attribution lines.

## Where the truth lives

| File | Owns |
| --- | --- |
| `docs/EXECUTION_STATE.md` | The current checkpoint: what is in progress and how to resume |
| `docs/PROJECT_STATUS.md` | Exactly 143 original IDs and their evidence (generated views inside) |
| `docs/ALFRED_2_0_REQUIREMENTS.md` | Product intent and the separate 2.0 story ledgers |
| `docs/EXECUTION_QUEUE.md` | Which task is next (generated) |
| `docs/CI_PIPELINE_STATE.md` | Push and CI state for each pushed section |

- Track the 143 original requirements and the 13 extensions separately. New 2.0 stories have their own ledger.
- FIN-17 (credit score) is OWNER_DESCOPED. The count stays 143.
- Implemented is not accepted. Merged is not accepted. A green check applies only to its exact commit.
- Never claim verification just because source code exists.
- After tracker changes run `python scripts/project_execution.py --check` with the configured SDK.
  Use `--write` only to refresh its generated views. Do not regenerate unrelated docs.

## Commands

- Start every session with `docs/EXECUTION_STATE.md`, `git status -sb` and the actual HEAD.
  Read the relevant requirements and the queued task's scope before editing.
- `continue`: resume the current unfinished step. If it is finished, report READY_FOR_NEXT and stop.
  Never pick another task by yourself.
- `next`: finish, checkpoint or explicitly defer the current task. Then take one eligible task from the queue.
  Stop when it is done or blocked.
- `status`: a read-only report of Git, CI, task, baseline, extensions and blockers. Change nothing.
- `sprint`: keep taking eligible tasks during this active run only, using the branch and push flow below.
  Keep coding while CI runs. Reconcile at milestones. Never idle-poll. Never carry a green check over to
  another commit. CI_PENDING is never fully accepted.
- Work phase by phase, module by module: IMPLEMENTED_NOT_ACCEPTED, then PARTIALLY_IMPLEMENTED, then
  BLOCKED, then NOT_IMPLEMENTED. Skip only real blockers. Do not repeat verified work.
- After each milestone and before stopping, record progress, evidence, refs, dirty files and the next command
  in `docs/EXECUTION_STATE.md`. Keep uncertain or uncommitted work and the staging choices.

## Branch, commit and push (owner decision 2026-11-12)

- Work in a fresh Git worktree branched from the current `origin/master`.
- Commit locally after each fix or phase.
- Push to master only after a whole phase is done, or to fix CI, and only with the owner's OK for that push.
- Do not create or reopen a pull request unless the owner asks. Keep all source branches and commits.
- Before every push recheck: source, base and merge base; the full diff; required CI with no invalid skips;
  reviews against these rules; branch protection; privacy and security; rollback; dependencies; publication.
  A newer master HEAD makes an older readiness check invalid.
- Keep the existing CI cancellation and coverage policy unless a measured regression justifies a reviewed change.
- GitHub Pages publishes `master:/docs`. A push that changes `docs/` changes the public site, so it needs the
  owner's publishing OK for that exact scope. Application deployment is always a separate decision.
- Do not retry denied access again and again. Never waive a review or rule silently.
- After a push, confirm master contains the work and read its CI. Investigate failures before calling it healthy.
  Never reset, rebase or force-push. Update README, status, state and pipeline files.
- Remove temporary worktrees or branches only after their work is verified on master. Never delete unmerged work.

CI states, in order: SELECTED, IMPLEMENTING, LOCAL_TESTING, LOCAL_ACCEPTED, COMMITTED_PUSHED, CI_PENDING,
CI_PASSED or CI_FAILED, then MERGE_BLOCKED or MERGE_READY, MERGED, POST_MERGE_VERIFYING, MERGED_VERIFIED.
BLOCKED_APPROVAL and BLOCKED_EXTERNAL stay explicit. CI_PENDING counts as 95% at most. Accepting a bounded
slice never verifies its parent capability.

## Upstream projects

- Before adopting anything from an upstream project, read the private reference notes
  (`F:\ALFRED_DEV\private-reference\UPSTREAM_REFERENCE_MATRIX.md`, on the owner's PC only) and
  `docs/ARCHITECTURE.md`. Pin the branch and SHA, check the licence, read the source, tests and dependencies,
  compare with accepted ALFRED behaviour, and record one disposition with target IDs and validation.
  Anything not inspected is UNVERIFIED. Do not duplicate accepted services.
- The wealth reference: algorithm reference only. Never integrate its app, runtime or FX policy.
- The investment-research reference (Apache-2.0): the owner approved (2026-11-12) an independent version of its analyst,
  bull and bear researcher and risk-manager roles on the local model. Reusing its engine through a thin
  adapter is optional; isolate and test any dependency conflict.
- The travel reference (AGPL-3.0): ideas only, built independently in Django. No copied source, bundles or assets.
  Leave out collaboration, public sharing, settlements and mobile-only features.
- The career reference (MIT, credited in `NOTICE.txt`): port useful workflows into the existing
  Django Career app, with attribution. No Node or Go backend.
- Public docs, screens and pictures never name the reference projects (owner 2026-12-23). Required licence credits stay in
  `NOTICE.txt` and in the ported files.
- Mapping an upstream feature is not integration and not live accuracy.

## Owner decisions in force

- Sign-in and keys (2026-11-19): offline-first is retired; only sensitive data must stay offline. Sign-in is only
  through Google, GitHub or Microsoft with a verified email. No passwords. A phone on the home network signs in
  with a code approved on the signed-in PC. Free keys that can never charge (sign-in clients, FRED, Alpha Vantage,
  Reddit, OpenRouteService) are sealed into the installer at build time from the builder's private config and
  never committed. Paid keys such as Google Maps are never bundled.
- Credit score is descoped (2026-11-12). A card's credit limit is not a credit score.
- Local AI limits are set in `config/local.env` (`ALFRED_OLLAMA_*`, `ALFRED_LOCAL_AI_*`,
  `ALFRED_DOCUMENT_KNOWLEDGE_*`) with generous defaults. Ollama stays on this PC or a private LAN address.
  Owner isolation and citations always apply.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost). On this Windows host run graphify through the uv tool's Python (`~/AppData/Roaming/uv/tools/graphifyy/Scripts/python.exe -m graphify ...`), because Application Control blocks `graphify.exe`.
