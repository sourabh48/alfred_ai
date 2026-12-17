# ALFRED — Claude Code instructions

@AGENTS.md

`AGENTS.md` is the shared rule book. This file adds only what is specific to Claude Code.

## Start of work

- Read `docs/EXECUTION_STATE.md`, then check `git status -sb` and the actual HEAD.
- Follow the `continue`, `next` and `status` rules in `AGENTS.md`. Never pick a task by yourself.
- Treat documentation and earlier reports as claims. Check them against the source and the exact-HEAD CI.

## Claude Code tooling

- Domain guidance loads on demand from `.claude/skills/`. Start with `alfred-project-context`.
- Read-only review agents are in `.claude/agents/`. Use them only when isolation helps.
- How the tooling is laid out: [Agent tooling](docs/DEVELOPMENT.md#agent-tooling).
- Run graphify through the uv tool's Python, because Windows Application Control blocks `graphify.exe`:
  `~/AppData/Roaming/uv/tools/graphifyy/Scripts/python.exe -m graphify update .`
