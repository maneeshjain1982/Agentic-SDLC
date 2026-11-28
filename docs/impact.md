# Impact Analyzer

Answers **"what else could become stale because of this change?"** before
implementation starts. Code: `sdlc_harness/impact/`.

```
sdlc change impact CHG-2026-0001 --files app/auth/service.py   # record into the change package
sdlc change impact CHG-2026-0001                               # seeds = change.yaml `affected`
sdlc impact --files app/auth/service.py --seed NFR-PERF-001     # preview, writes nothing
  inputs: --files (modified) --added --deleted --renamed OLD:NEW --seed ID...   [--json]
```

## Inputs

An `ImpactRequest` (`inputs.py`) holds changed files (A/M/D/R), changed
interfaces (`file`, `symbol`, `added|removed|signature_changed`) and seed node
IDs. It can come from:
- a **change request**: the `affected` lists in `change.yaml`;
- **explicit files**: the `--files` style options;
- a **git diff**: Phase 9 builds the same request from `git diff`.

## Algorithm

1. **Seed.**
   - Each changed file is mapped to graph nodes: code areas by glob; tests,
     docs and artifact YAML files by path. Renames map both paths.
   - An interface change seeds every contract that has an operation with that
     symbol and is implemented in that code.
2. **Propagate.** A cheapest-path search runs from all seeds. Each relation has
   a *forward* and *backward* cost (`propagation.py`); `None` means impact does
   not travel that way:

   | Relation | Forward | Backward | Why |
   |---|---|---|---|
   | `implemented_in`, `implemented_by`, `verified_by`, `owns`, `governs`, `constrains`, `checks`, `applies_to`, `constrained_by`, `specifies`, `measured_by` | 1 | 1 | direct traceability |
   | `documented_in` | 1 | 2 | a doc edit rarely invalidates the spec |
   | `consumed_by` | 1 | – | a contract change affects consumers, not vice versa |
   | `depends_on` | – | 2 | dependents of a changed component are affected |
   | `exercises` | – | 1 | tests exercising changed code must be rerun |
   | `imports` | – | 2 | code importing changed code is affected |
   | `supersedes` | 3 | 3 | historical |
   | generic `links` | 2 | 2 | declared but untyped |

3. **Classify.** Accumulated cost ≤ 1 is **DIRECT**, 2 is **INDIRECT** and 3 is
   **POTENTIAL**. Anything costlier is not reported.
4. **Risk.**
   - **Base:** the criticality of the nearest artifact on the path. A code area
     inherits its owning components' criticality.
   - **Distance:** lowered one level for INDIRECT and two for POTENTIAL.
   - **Caps:** documentation is capped at MEDIUM.
   - **Floors** (deterministic):
     - a DIRECT security or privacy NFR is at least HIGH;
     - a contract whose interface changed is CRITICAL, and its consumers are at
       least HIGH;
     - a deleted verifying test is at least HIGH.
   - **Overall risk:** the highest **DIRECT** risk, raised by the floors.
     *Material* files that no artifact owns are reported as `unmapped_files`
     and raise overall risk to at least MEDIUM. "Material" is defined by
     `material_paths` / `exempt_paths` in `.sdlc/config.yaml`.

## Recording (`record.py`)

`sdlc change impact`:
- writes `impact.yaml`, validated against the impact schema;
- **adds** DIRECT and INDIRECT findings to `change.yaml` `affected`: artifact
  IDs, test references and doc paths;
- **raises** `risk` to the analysed overall risk.

It never removes entries, never lowers risk and never changes the lifecycle
state. Use `--no-update` to write only `impact.yaml`. A recorded analysis is what
allows `sdlc change transition <id> planned`.

## Example (auth scenario, `app/auth/service.py` modified)

| Classification | Nodes |
|---|---|
| DIRECT | the auth code area, REQ-AUTH-001, NFR-PERF-001, ARCH-AUTH-SERVICE, API-AUTH-TOKEN, ADR-0001, both auth tests |
| INDIRECT | ARCH-API-GATEWAY (governed by ADR-0001), gateway code, both docs, metric `auth_latency_p95_ms` |
| not affected | ARCH-USER-STORE (the auth service depends on it, not the reverse) |

Overall risk is **CRITICAL**, because ARCH-AUTH-SERVICE is a CRITICAL security
boundary.
