# SDLC Data Model

The machine-readable lifecycle model lives in `.sdlc/` and is validated by
`python -m sdlc_harness validate`.

## Layout

```
.sdlc/
  config.yaml                 harness configuration          (schema: config)
  schemas/*.schema.yaml       copies of the shipped schemas
  requirements/REQ-*.yaml     requirements                   (schema: requirement)
  nfr/NFR-*.yaml              non-functional requirements    (schema: nfr)
  architecture/ARCH-*.yaml    architecture components        (schema: component)
  contracts/API-*.yaml        APIs / contracts               (schema: contract)
  decisions/ADR-NNNN.yaml     architecture decision records  (schema: adr)
  changes/CHG-YYYY-NNNN/      one change package per material change
    change.yaml               intent, scope, risk, approvals (schema: change)
    impact.yaml               impact analysis output         (schema: impact)
    plan.md                   implementation + verification plan (free text)
    verification.yaml         recorded evidence              (schema: verification)
    reconciliation.yaml       final verdict + drift          (schema: reconciliation, drift)
  graph/sdlc-graph.yaml       SDLC graph (Phase 3)
```

Artifact file names must equal their `id`. Dates/timestamps are strings (ISO-8601).

## Artifact kinds

| Kind | ID pattern | Key fields |
|---|---|---|
| requirement | `REQ-<AREA>-NNN` | `statement`, `business_intent`, `acceptance_criteria`, `nfrs`, `components`, `contracts`, `verified_by`, `documented_in` |
| nfr | `NFR-<CAT>-NNN` | `category`, `metric`, `threshold{op,value,unit}`, `evidence_required`, `applies_to`, `code_rules` |
| component | `ARCH-<NAME>` | `layer`, `code` (globs), `owns_apis`, `allowed_dependencies`, `forbidden_imports`, `security_boundary`, `assumptions` |
| contract | `API-<NAME>` | `owner_component`, `style`, `operations[{name,signature,...}]`, `consumers`, `compatibility` |
| adr | `ADR-NNNN` | `status`, `context`, `decision`, `affects`, `constraints` (checkable rules) |

All artifacts may carry `links: [{rel, target}]` for relationships not covered by a
dedicated field.

Bridges from the model to the repository:

- `component.code` globs map changed files to components (input to impact analysis).
- `verified_by` test references (`path::test_name`) provide requirement → test traceability.
- `documented_in` paths connect artifacts to documentation (DOC-CODE drift).
- `nfr.code_rules` and `adr.constraints` are deterministic, checkable rules.

## Change-package documents

- **change** — `intent` (business intent), `description`, `source`, `state`
  (`draft → planned → in_progress → implemented → verified → reconciled → closed`),
  `risk`, `affected{requirements,nfrs,architecture,contracts,adrs,tests,docs}`, `approvals`.
- **impact** — `changed_files` (A/M/D/R), `changed_interfaces`, `seeds`, `items` with
  `classification` (DIRECT/INDIRECT/POTENTIAL) and `risk`, `unmapped_files`.
- **verification** — append-only `runs`, each with `status` and `evidence` items.
- **reconciliation** — `result` (PASS/WARNING/FAIL), per-dimension verdicts, `drift`,
  and `advisory` guardian verdicts that never influence `result`.
- **drift** — `type` (REQ-CODE, REQ-TEST, ARCH-CODE, ARCH-API, NFR-CODE, NFR-RUNTIME,
  API-CODE, API-TEST, ADR-CODE, DOC-CODE, TEST-CODE, SPEC-CHANGED, EVIDENCE-MISSING),
  `severity`, `subject`, `constraint`, `evidence` (≥ 1 item; absent evidence is recorded
  as `kind: missing`), `recommendation`, `blocking`.

## Schema language

Schemas are YAML documents in a JSON-Schema subset, validated by
`sdlc_harness/model/schema.py` (no third-party dependency).

Supported: `$ref`, `type` (incl. unions), `enum`, `const`, `pattern`, `minLength`,
`minimum`, `maximum`, `required`, `properties`, `additionalProperties`, `items`,
`minItems`, `uniqueItems`, `anyOf`; annotations `$id`, `$defs`, `$comment`, `title`,
`description`, `default`, `examples`.

Any other keyword is rejected when the schema is loaded, so a schema can never appear
to enforce a constraint the validator ignores. References: `common#/$defs/name`
(other schema), `#/$defs/name` (same schema), `drift#` (whole schema). Booleans are
never accepted as integers/numbers.

## Loader integrity checks

`load_model()` (in `sdlc_harness/model/loader.py`) reports, with file locations:

1. YAML parse errors and non-mapping documents;
2. schema violations (with a `$.path` into the document);
3. file name ≠ `id`; change directory ≠ change ID; change document `change_id` mismatch;
4. duplicate IDs; ID prefix inconsistent with the directory;
5. dangling or wrongly-typed references (`nfrs`, `components`, `owns_apis`,
   `owner_component`, `consumers`, `affects`, `constraints.owner`, `links`,
   `change.affected.*`);
6. **schema drift**: a repository schema that differs from, or is missing relative to,
   the harness built-in is a warning (the repository copy wins, but explicitly).
