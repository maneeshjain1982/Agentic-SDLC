# SDLC Graph

The graph connects every lifecycle artifact to the others and to the repository's
code, tests and documentation, so that a change anywhere can be traced to
everything that may have become stale. Code: `sdlc_harness/graph/`.

```
sdlc graph build [--check]          write / verify .sdlc/graph/sdlc-graph.yaml
sdlc graph show NODE [--json]       a node, its attributes and all its edges
sdlc graph map FILE... [--json]     which nodes own these files (UNMAPPED = gap)
sdlc graph lint [--strict] [--json] deterministic traceability checks
sdlc graph export [--format mermaid|json] [--declared-only]
```

The graph is only built from a model that passes `sdlc validate`.

## Nodes

| Kind | ID | Created from |
|---|---|---|
| requirement, nfr, component, contract, adr | the artifact ID | `.sdlc/` artifacts (`attrs.path` = its YAML file) |
| code | `code:<glob>` | `component.code`, `nfr.code_rules[].paths`, `adr.constraints[].paths`; `attrs.files` = files the glob matches now, `attrs.owners` = claiming components |
| test | `test:<file>::<name>` | every `verified_by` reference |
| doc | `doc:<path>` | every `documented_in` path |
| metric | `metric:<name>` | `nfr.metric` (the runtime-evidence hook for NFR-RUNTIME checks) |

## Edges

Edges are directed and typed; queries walk both directions (for example
*Test → Requirement* is the incoming side of `verified_by`).

| Edge | From | Kind |
|---|---|---|
| REQ `implemented_by` ARCH | `requirement.components` | declared |
| REQ `constrained_by` NFR | `requirement.nfrs` | declared |
| REQ `specifies` API | `requirement.contracts` | declared |
| REQ / NFR / API `implemented_in` code | code areas of the related components | derived |
| X `verified_by` test | `verified_by` | declared |
| X `documented_in` doc | `documented_in` | declared |
| ARCH `implemented_in` code | `component.code` | declared |
| ARCH `owns` API | `owns_apis`, `owner_component` | declared |
| ARCH `depends_on` ARCH | `allowed_dependencies` | declared |
| NFR `applies_to` ARCH, `checks` code, `measured_by` metric | NFR fields | declared |
| API `consumed_by` ARCH | `contract.consumers` | declared |
| ADR `governs` X, `constrains` code, `supersedes` ADR | ADR fields (+ code of governed components: derived) | declared / derived |
| X `<rel>` Y | `links:` | declared |
| test `exercises` code | imports in the test file | observed |
| code `imports` code | imports between code areas | observed |

*Declared* edges come straight from artifact fields. *Derived* edges are inferred
through components and *observed* edges come from parsing Python imports with
`ast`. Both are marked `derived: true` and carry an `origin`. If an edge is both
declared and derived, the declared one wins.

## File mapping

`FileMapper` (`codemap.py`) turns a repository path into graph nodes:
- code areas match by glob;
- test, doc and artifact nodes match by exact path.

So `app/auth/service.py` maps to `code:app/auth/**/*.py`, and
`.sdlc/nfr/NFR-PERF-001.yaml` maps to `NFR-PERF-001`, because a spec edit is a
change too. Paths that no node claims are reported as unmapped, which is a
traceability gap in its own right.

Glob syntax: `*` (within one directory), `?`, `**` (across directories), `**/` (zero
or more directories). Dots and other characters are literal.

## Traceability checks (`sdlc graph lint`)

| Code | Severity | Finding |
|---|---|---|
| TRACE-REQ-NO-IMPL | error* | requirement has no implementing component |
| TRACE-REQ-NO-TEST | warning | requirement has no verifying test |
| TRACE-NFR-NO-TEST | error* | NFR requires test evidence but names no test |
| TRACE-NFR-NO-METRIC | warning | NFR has a threshold but no metric |
| TRACE-TEST-NO-FILE | error | referenced test file does not exist |
| TRACE-TEST-NO-FUNC | error | referenced test function is not defined (checked with `ast`) |
| TRACE-CODE-EMPTY | warning | code glob matches no files |
| TRACE-CODE-OVERLAP | warning | file claimed by more than one component |
| TRACE-DOC-MISSING | warning | referenced documentation file does not exist |
| TRACE-API-OWNER | error / warning | `owner_component` and `owns_apis` disagree / are one-sided |

\* An error for `approved`/`active` artifacts and a warning while `draft`/`proposed`.

## The stored graph

`.sdlc/graph/sdlc-graph.yaml` is generated and deterministic: it has no
timestamps, sorted nodes and edges, and a `sha256` fingerprint. Commit it. Its
diff in a PR shows exactly how lifecycle relationships changed, and
`sdlc graph build --check` fails when it no longer matches the artifacts and
code. For example, it fails when a new file joins a component's code area.

## Interfaces

The builder reads files through the `Workspace` protocol (`workspace.py`).
`FilesystemWorkspace` is the working tree. A git-revision workspace (Phase 9)
or a remote one (MCP) can be swapped in without changing the graph code.
