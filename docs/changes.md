# Change Packages

Every material change gets a change package: `.sdlc/changes/CHG-YYYY-NNNN/`.
Code: `sdlc_harness/changes/` (`lifecycle.py`, `validation.py`, `package.py`).

## Commands

```
sdlc change create "Fix authentication timeout" --intent "..." --source incident --ref INC-1042 --risk HIGH
sdlc change list [--state STATE] [--json]
sdlc change show CHG-2026-0001 [--json]
sdlc change validate [CHG-2026-0001] [--strict] [--json]
sdlc change transition CHG-2026-0001 planned [--by NAME] [--note TEXT]
sdlc change approve CHG-2026-0001 --by NAME --role ROLE [--reject] [--scope ...] [--note ...]
```

(`sdlc` = `python -m sdlc_harness` when not installed.)

## IDs

`CHG-<year>-<NNNN>`, sequential per calendar year (UTC), allocated by scanning
`.sdlc/changes/`. The directory is created with an exclusive `mkdir`, so two
concurrent `create` calls cannot receive the same ID.

## Created contents

- `change.yaml` — state `draft`, empty `affected` lists, `history` with the creation entry.
  `risk` is provisional until impact analysis.
- `plan.md` — template with *Business intent*, *Implementation plan*, *Verification plan*,
  *Risks and rollback* sections. Sections starting with `TODO` count as not written.

If `--intent` is omitted, the intent is recorded as an explicit `TODO` placeholder —
the harness never invents business intent. It is a warning in `draft` and an error in
every later state.

## Lifecycle

```
draft -> planned -> in_progress -> implemented -> verified -> reconciled -> closed
any non-terminal state -> rejected
rework: planned->draft, in_progress->planned, implemented/verified/reconciled->in_progress
```

`closed` and `rejected` are terminal. A transition is applied only if the edge is
allowed **and** the package satisfies every precondition of the target state;
otherwise nothing is written and the reasons are printed (exit code 1).

| Target state reached | Preconditions |
|---|---|
| `planned` | intent stated; `impact.yaml` present (impact before implementation); `plan.md` implementation + verification sections written; affected artifacts recorded (warning) |
| `in_progress` | latest approval is not a rejection; if `risk >= approval_required_at` (config, default HIGH) a recorded approval exists |
| `verified` | `verification.yaml` has runs; the latest run of every check is not FAIL/ERROR |
| `reconciled` | `reconciliation.yaml` present and result is not FAIL |
| `closed` | reconciliation result is PASS |

Preconditions are cumulative: validating a `closed` change re-checks all of them.
Schema or reference errors inside the package also block transitions.

## Approvals

`sdlc change approve` appends a decision (`approved`/`rejected`) with who, role and
time; approvals are never edited or removed, and the latest decision wins.
Approvals represent **human** decisions — Claude Code agents must never run this
command (a hook will enforce this in Phase 7).
