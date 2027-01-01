# memory-of-you — Agent Harness

This project carries the same agent harness DropTerm uses: the
[addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) pack, installed
under `.agents/` and `.opencode/`; reusable workflows (skills), shared checklists
(references), lifecycle slash commands, and specialist personas, all auto-discovered.
The stack it governs here is Python 3.12+ on uv, FastAPI, a Graphiti temporal
knowledge graph on an embedded Relate file, MCP connectors, and a React web UI.

## Locations

| Asset | Path |
|-------|------|
| Skills | `.agents/skills/<name>/SKILL.md` |
| Shared checklists | `.agents/references/*.md` |
| Slash commands | `.opencode/commands/*.md`, mirrored to `.zcode/commands/*.md` for ZCode (`/plan` renamed `/planning` there) |
| Personas (subagents) | `.opencode/agents/*.md` |
| OpenCode config | `.opencode/opencode.jsonc` |
| Pack provenance | `skills-lock.json` (source + hash per pack skill) |

## Core rules

- If a task matches a skill, load it with the `skill` tool before acting.
- Follow the skill workflow strictly — do not partially apply it.
- Never skip required steps (spec, plan, test) a skill demands.
- Every change clears the project-wide Definition of Done in
  `.agents/references/definition-of-done.md`.
- Commands are silent on success and announce on failure: justfile recipes echo
  nothing on success (see `set quiet` in the justfile) and fail loudly; slash
  commands give a concise result on success and surface failures prominently
  instead of burying them.
- Read `CONSTRAINTS.md` at the repo root when it exists, and never weaken a
  constraint to make a change pass.

## Intent → skill mapping

- New feature / significant change → `spec-driven-development`, then
  `incremental-implementation` + `test-driven-development`
- Implementing a chunk task, with or without `/build` → `staying-inside-the-task`
  (owner ruling carried from DropTerm, 2026-11-29: a task is done by what its text
  asks, and by that alone)
- Planning / breakdown → `planning-and-task-breakdown`
- Bug / failure / unexpected behavior → `debugging-and-error-recovery`
- Code review → `code-review-and-quality`
- Refactoring / simplification → `code-simplification`
- API or module boundary design → `api-and-interface-design`
- Anything touching stored memories, audio, transcripts, or connector payloads →
  `security-and-hardening` (this project's data is a person's life; treat every
  boundary as sensitive by default)
- Anything an LLM produces (extraction output, chat answers, citations) → treat as
  untrusted data; validate before it reaches the graph or the UI
- Performance requirements or suspected regressions → `performance-optimization`
- Browser/UI work on the web app → `frontend-ui-engineering` (+ `browser-testing-with-devtools`)
- Grounding an unfamiliar API in its docs (Graphiti, FastAPI, MCP) → `source-driven-development`
- Making a change (always) → `git-workflow-and-versioning`

The pack's `rust-best-practices` stays installed for pack integrity; it governs
nothing here unless a measured hot path later moves to Rust (the agreed service
boundary keeps that door open).

## Everything is proven headless

Owner ruling, 2027-01-01, replacing the walk rule carried from DropTerm. There is no
walk and no owner-run proof: every task, every row and every checkpoint is proven by
a test a headless run executes, and the agent ticks what its test proves. What a real
run would touch is faked at its boundary and the fake is tested: a microphone, a
speaker and a phone's browser are a fake capture, playback and device engine; a
browser session against the app is the component tests and the API's TestClient; an
install on a target platform is a container or a clean-checkout run the test makes.
A task that would have needed hardware names the fake it tests against, and the fake
lives under `tests/` alone. Nothing is left unticked for the owner to try, and no
checkpoint waits on a runtime review. A finding that only a real device could show
is written on the task's list for the owner, as a note and never as an open row.

## Slash commands

`/spec`, `/planning`, `/build [auto]`, `/test`, `/review`, `/constraints`,
`/code-simplify`, `/roadmap`. (ZCode: `/planning`; OpenCode: `/plan`.) `/ship`
runs a parallel fan-out review before merge. No `/release` yet: the release ritual
is added when this project makes its first release, adapted from DropTerm's
`dropterm-release` rather than invented here.

## Personas

`code-reviewer`, `security-auditor`, `test-engineer`, `web-performance-auditor` —
single-role subagents invoked by `/ship` (or directly). **Personas do not invoke
other personas**; orchestration belongs to slash commands and the main session (see
`.agents/references/orchestration-patterns.md`).

## Project notes (Python on uv)

- Run every gate through the just recipes, never raw tools. A task's gate is the
  tests of what it touched: `just test <path>` on each module the task changed, and
  nothing wider (owner ruling carried from DropTerm, 2026-12-06). `just check` runs
  once per module, at its checkpoint, and once before a change outside any module
  counts as done. `just test` / `just lint` / `just fmt` / `just check` for a single
  gate. The recipes run their tools under the justfile's `quietly` wrapper — output
  is captured and printed only on failure — so a green run is silent. A plain word
  to `just test` goes to pytest as a substring filter.
- Formatting is called on the change (owner ruling carried from DropTerm,
  2026-12-07): `just fmt <path>` on each changed file before the task's tests; a
  change that touched no Python file runs no format. `just fmt` with no path is the
  module's closing run, once per module that changed Python, right before
  `just check`.
- File-size cap: no `.py` file exceeds 800 lines. When a file approaches it, split
  by use case (`memory`, `voice`, `connectors`), never by kind (`utils`, `types`,
  `helpers`) — the pack's balanced-modules principle over line arithmetic.
- Unit tests live in `tests/` (pytest); engine/ingest integration tests that need a
  running Ollama skip automatically when it is unreachable, so the gate stays green
  offline. Ollama-dependent behavior is proven against a fake Ollama under `tests/`,
  never a unit-test claim about the real one; what the real model's answers are worth
  is a note for the owner.
- Secrets and personal data: the data directory (`MOY_DATA_DIR`), chat exports,
  audio, and the graph file are never committed, never logged, and never leave the
  machine. Cloud LLM/voice calls are opt-in features only, never defaults.

## Spec & task artifacts (local, gitignored)

- `SPEC.md` is the master index: the capability map (module ids, dependency
  direction, build order) and per-module status. Per-module specs live at
  `SPEC-<module-id>.md`; per-module task chunks at `tasks/<module-id>.md`.
  Global aggregates: `tasks/plan.md` and `tasks/todo.md`.
- The set is local working state, gitignored and never committed. Each checkout
  grows its own set as `/spec` and `/planning` write it; nothing crosses worktrees
  through git.
- Module ids come from the capability map in `SPEC.md`, are chosen once, and are
  never renamed mid-initiative.
- Before implementing: read `SPEC.md` for orientation, then load the module's
  `SPEC-<id>.md` and `tasks/<id>.md` chunk. Never implement a module whose spec is
  not approved or whose chunk is not written.
- `/build` consumes the chunk files; see `.opencode/commands/build.md` (mirrored at
  `.zcode/commands/build.md`).
- PRs copy the success criteria they need into the PR body — the spec set is not
  in-tree, so reviewers cannot follow links into it.
