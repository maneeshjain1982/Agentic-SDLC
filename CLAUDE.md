# SDLC Synchronization Harness — Operating Rules for Claude Code

This repository is an **AI-native SDLC synchronization harness**. Claude Code is the
implementation worker; the harness (`sdlc` CLI + `.sdlc/` model) is the control plane;
`.sdlc/` is the source of truth for the machine-readable lifecycle model; git is the audit trail.

## Core rule

A material code change is never an isolated event. Before changing code, establish what
else could become stale (requirements, NFRs, architecture, contracts, tests, docs, ADRs);
after changing it, verify and reconcile.

**Definition of Done** — all of: requirement, architecture, NFR, API/contract, tests,
documentation and ADR synchronized; implementation verified; reconciliation passed.
If any synchronization cannot be established, **report the drift explicitly**.

## Non-negotiables

1. **Never edit a specification just to make reconciliation pass.** If code and spec
   disagree, report the drift and ask. Spec changes in a HIGH/CRITICAL change need a
   recorded human approval in `change.yaml` (`approvals:`).
2. **Evidence over opinion.** Gate decisions come from deterministic checks and recorded
   evidence (`verification.yaml`). Agent judgements are advisory.
3. **Impact analysis happens before implementation; verification and reconciliation after.**
4. **Agents keep narrow responsibilities** (see `.claude/agents/`). Planning and guardian
   agents do not modify source code.
5. Humans approve high-risk lifecycle changes. **Never run `sdlc change approve`** and never
   add entries to `approvals:` yourself — ask the human to do it.
6. Never hand-edit `state:` or `history:` in `change.yaml`; use `sdlc change transition`,
   which checks the state's preconditions. If a transition is refused, report the reasons.

## Workflow for "fix this issue" / "implement this requirement"

1. Understand the intent → create a change package (`.sdlc/changes/CHG-YYYY-NNNN/`).
2. Analyze impact → `sdlc change impact <ID> --files <paths you will touch>`; read every
   DIRECT and INDIRECT item: those are the artifacts that may become stale.
3. Plan (`plan.md`) including a verification plan.
4. Implement.
5. Verify → record evidence in `verification.yaml`.
6. Reconcile → `reconciliation.yaml`; report drift; produce the SDLC evidence summary.

## Implementation status

| Command | Status |
|---|---|
| `python -m sdlc_harness init [path]` | available (Phase 1) |
| `python -m sdlc_harness validate [--json] [--strict]` | available (Phase 1) |
| `change create / list / show / validate / transition / approve` | available (Phase 2) |
| `graph build [--check] / show / map / lint / export` | available (Phase 3) |
| `change impact CHG [--files/--added/--deleted/--renamed/--seed]`, `impact` (preview) | available (Phase 4) |
| `change plan / verify`, `reconcile`, `drift`, `status` | planned (Phases 5–8) |

Until a command exists, do not claim its result. Say what is not yet automated.

## Development commands

```
python -m pytest              # unit tests
python -m ruff check .        # lint
python -m ruff format --check .
python -m mypy                # strict type checking
python -m sdlc_harness validate --strict
python -m sdlc_harness graph build --check   # stored graph matches artifacts + code
python -m sdlc_harness graph lint            # traceability
```

When you change artifacts in `.sdlc/` or add/move code files, run
`python -m sdlc_harness graph build` and commit the regenerated graph.

Every phase ends with all of the above passing; never declare a phase complete without
that evidence.

## Code layout

- `sdlc_harness/model/` — schemas validator (`schema.py`), loader (`loader.py`), artifact types
- `sdlc_harness/schemas/` — shipped YAML schemas (copied into `.sdlc/schemas/` by `init`)
- `sdlc_harness/changes/` — change package lifecycle, preconditions, ID allocation
- `sdlc_harness/graph/` — SDLC graph builder, file→node mapping, traceability lint, store
- `sdlc_harness/impact/` — impact analyzer (seeding, propagation rules, risk, recording)
- `sdlc_harness/workspace.py` (file access protocol), `pyast.py` (imports/tests/symbols)
- `sdlc_harness/cli.py` — CLI (`cli_change.py` for `sdlc change`); `scaffold.py` — `sdlc init`; `paths.py` — repository layout
- `tests/fixtures/auth_repo/` — authentication scenario used by tests and the demo
- `docs/` — component documentation

Keep modules separated by responsibility (model, graph, impact, reconciliation, CLI, git,
CI). Runtime dependency is PyYAML only. Prefer a working vertical slice over abstractions.
