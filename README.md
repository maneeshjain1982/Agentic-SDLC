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
```

(`pip install -e .` additionally provides the `sdlc` command.)

## Documentation

- [CLAUDE.md](CLAUDE.md) — operating rules for Claude Code
- [docs/model.md](docs/model.md) — data model, schemas, validator, loader integrity checks
- [docs/changes.md](docs/changes.md) — change packages, lifecycle and preconditions

## Status

Phase 1 (foundation, schemas, loader) and Phase 2 (change packages) are implemented.
See CLAUDE.md for the command roadmap.
