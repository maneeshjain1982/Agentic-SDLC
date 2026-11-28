"""Deterministic traceability checks over the SDLC graph.

These are structural gaps visible without running anything; reconciliation
(Phase 4+) and the PR gate (Phase 10) build on them.

===================  ========  ================================================
code                 severity  finding
===================  ========  ================================================
TRACE-REQ-NO-IMPL    error*    requirement has no implementing component
TRACE-REQ-NO-TEST    warning   requirement has no verifying test
TRACE-NFR-NO-TEST    error*    NFR requires test evidence but names no test
TRACE-NFR-NO-METRIC  warning   NFR has a threshold but no metric to measure
TRACE-TEST-NO-FILE   error     referenced test file does not exist
TRACE-TEST-NO-FUNC   error     referenced test function is not defined
TRACE-CODE-EMPTY     warning   code glob matches no files
TRACE-CODE-OVERLAP   warning   a file is claimed by more than one component
TRACE-DOC-MISSING    warning   referenced documentation file does not exist
TRACE-API-OWNER      error     contract owner and component owns_apis disagree
===================  ========  ================================================

``*`` = error for approved/active artifacts, warning while draft/proposed.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sdlc_harness.graph.model import SdlcGraph
from sdlc_harness.model.artifacts import Issue, SdlcModel, Severity
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.pyast import defined_tests
from sdlc_harness.workspace import Workspace

ENFORCED_STATUSES = frozenset({"approved", "active"})


def _severity(status: Any) -> Severity:
    return "error" if status in ENFORCED_STATUSES else "warning"


def check_traceability(model: SdlcModel, graph: SdlcGraph, workspace: Workspace) -> list[Issue]:
    issues: list[Issue] = []

    def add(severity: Severity, location: str, code: str, message: str) -> None:
        issues.append(Issue(severity, location, message, code))

    for node in graph.of_kind("requirement"):
        location, status = str(node.attrs["path"]), node.attrs.get("status")
        if not graph.targets(node.id, "implemented_by"):
            add(
                _severity(status),
                location,
                "TRACE-REQ-NO-IMPL",
                f"{node.id} has no implementing component",
            )
        if not graph.targets(node.id, "verified_by"):
            add("warning", location, "TRACE-REQ-NO-TEST", f"{node.id} has no verifying test")

    for node in graph.of_kind("nfr"):
        artifact = model.artifacts[node.id]
        location, status = str(node.attrs["path"]), node.attrs.get("status")
        required = artifact.data.get("evidence_required") or []
        if "test" in required and not graph.targets(node.id, "verified_by"):
            add(
                _severity(status),
                location,
                "TRACE-NFR-NO-TEST",
                f"{node.id} requires test evidence but names no test",
            )
        if "threshold" in artifact.data and "metric" not in artifact.data:
            add(
                "warning",
                location,
                "TRACE-NFR-NO-METRIC",
                f"{node.id} has a threshold but no metric",
            )

    defined_cache: dict[str, set[str] | None] = {}
    for node in graph.of_kind("test"):
        file, name = str(node.attrs["file"]), str(node.attrs.get("name", ""))
        verifiers = ", ".join(graph.sources(node.id, "verified_by"))
        if not workspace.exists(file):
            add(
                "error",
                file,
                "TRACE-TEST-NO-FILE",
                f"test file referenced by {verifiers} does not exist",
            )
            continue
        if not name or not file.endswith(".py"):
            continue
        if file not in defined_cache:
            source = workspace.read_text(file)
            defined_cache[file] = None if source is None else defined_tests(source)
        defined = defined_cache[file]
        if defined is not None and name.split("[", 1)[0] not in defined:
            add(
                "error",
                file,
                "TRACE-TEST-NO-FUNC",
                f"{name} (referenced by {verifiers}) is not defined",
            )

    claims: dict[str, set[str]] = defaultdict(set)
    for node in graph.of_kind("code"):
        if not node.attrs["files"]:
            claimants = ", ".join(node.attrs["owners"]) or "a rule"
            add(
                "warning",
                str(node.attrs["glob"]),
                "TRACE-CODE-EMPTY",
                f"code glob of {claimants} matches no files",
            )
        for claimed in node.attrs["files"]:
            claims[claimed].update(node.attrs["owners"])
    for claimed, components in sorted(claims.items()):
        if len(components) > 1:
            add(
                "warning",
                claimed,
                "TRACE-CODE-OVERLAP",
                f"claimed by several components: {', '.join(sorted(components))}",
            )

    for node in graph.of_kind("doc"):
        path = str(node.attrs["path"])
        if not workspace.exists(path):
            referrers = ", ".join(graph.sources(node.id, "documented_in"))
            add(
                "warning",
                path,
                "TRACE-DOC-MISSING",
                f"documentation referenced by {referrers} does not exist",
            )

    for artifact in model.of_kind("contract"):
        owner = artifact.data.get("owner_component")
        claiming = {
            a.id
            for a in model.of_kind("component")
            if artifact.id in (a.data.get("owns_apis") or [])
        }
        location = SdlcPaths(model.root).relative(artifact.path)
        if claiming and owner not in claiming:
            add(
                "error",
                location,
                "TRACE-API-OWNER",
                f"{artifact.id} owner_component is {owner} but owns_apis lists it under "
                f"{', '.join(sorted(claiming))}",
            )
        elif isinstance(owner, str) and owner in model.artifacts and not claiming:
            add(
                "warning",
                location,
                "TRACE-API-OWNER",
                f"{owner} does not list {artifact.id} in owns_apis",
            )
    return issues
