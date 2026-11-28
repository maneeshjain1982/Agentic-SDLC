# SDLC Synchronization Harness

Prevents lifecycle drift between business intent, requirements, NFRs, architecture,
contracts, code, tests, documentation and ADRs. Claude Code does the implementation;
this harness is the control plane that forces impact analysis before a change and
verification + reconciliation after it.

## Quick start

```
python -m sdlc_harness init            # create .sdlc/ in the current repository
python -m sdlc_harness validate        # validate every lifecycle artifact
python -m sdlc_harness change create "Fix authentication timeout" --intent "Reliable sign-in"
python -m sdlc_harness change show CHG-2026-0001
python -m sdlc_harness graph build && python -m sdlc_harness graph lint
python -m sdlc_harness graph map app/auth/service.py     # which nodes own this file?
python -m sdlc_harness change impact CHG-2026-0001 --files app/auth/service.py   # what may go stale?
```

(`pip install -e .` additionally provides the `sdlc` command.)

## Documentation

- [CLAUDE.md](CLAUDE.md) — operating rules for Claude Code
- [docs/model.md](docs/model.md) — data model, schemas, validator, loader integrity checks
- [docs/changes.md](docs/changes.md) — change packages, lifecycle and preconditions
- [docs/graph.md](docs/graph.md) — SDLC graph, file mapping, traceability checks
- [docs/impact.md](docs/impact.md) — impact analyzer: propagation, classification, risk

## Status

Implemented: Phase 1 (foundation, schemas, loader), Phase 2 (change packages), Phase 3 (SDLC graph), Phase 4 (impact analyzer).
See CLAUDE.md for the command roadmap.
