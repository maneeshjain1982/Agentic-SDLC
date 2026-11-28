"""Change package validation: the preconditions of each lifecycle state.

Schema validation (structure) is done by the loader. This module adds the
*process* rules - what must exist before a change may be in a given state:

==============  ===========================================================
state reached   requires
==============  ===========================================================
draft           business intent stated (warning only while draft)
planned         impact.yaml present; plan.md with real implementation and
                verification plans; affected artifacts recorded (warning)
in_progress     human approval if risk >= ``approval_required_at``; the most
                recent approval decision must not be a rejection
verified        verification evidence; latest run of every check not FAIL/ERROR
reconciled      reconciliation.yaml present with result PASS or WARNING
closed          reconciliation result PASS
==============  ===========================================================
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from sdlc_harness.changes.lifecycle import STATES, reached
from sdlc_harness.model.artifacts import (
    CHANGE_PLAN_FILE,
    ChangePackage,
    Issue,
    SdlcModel,
    Severity,
)
from sdlc_harness.model.levels import at_least, is_level
from sdlc_harness.paths import SdlcPaths

PLACEHOLDER_PREFIX = "TODO"
PLAN_SECTIONS: tuple[str, ...] = ("Implementation plan", "Verification plan")
DEFAULT_APPROVAL_THRESHOLD = "HIGH"

_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)


def is_placeholder(text: object) -> bool:
    return (
        not isinstance(text, str) or not text.strip() or text.strip().startswith(PLACEHOLDER_PREFIX)
    )


def plan_sections(text: str) -> dict[str, str]:
    """Split a markdown plan into ``{heading (lower-case): body}`` by ``##`` headings."""
    sections: dict[str, str] = {}
    matches = list(_HEADING.finditer(text))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[match.group(1).strip().lower()] = text[match.end() : end].strip()
    return sections


def latest_runs(verification: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    """The most recent run per check (runs are append-only, so last wins)."""
    latest: dict[str, Mapping[str, Any]] = {}
    for run in (verification or {}).get("runs") or []:
        if isinstance(run, dict) and isinstance(run.get("check"), str):
            latest[run["check"]] = run
    return latest


def latest_approval(change: Mapping[str, Any]) -> Mapping[str, Any] | None:
    approvals = [a for a in change.get("approvals") or [] if isinstance(a, dict)]
    return approvals[-1] if approvals else None


def _has_affected(change: Mapping[str, Any]) -> bool:
    affected = change.get("affected")
    return isinstance(affected, dict) and any(affected.get(key) for key in affected)


def validate_change(
    model: SdlcModel,
    change_id: str,
    *,
    load_issues: Sequence[Issue] = (),
    as_state: str | None = None,
) -> list[Issue]:
    """Validate one change package, optionally as if it were in ``as_state``.

    ``load_issues`` are the loader's issues; those located inside this change
    package are included so the result is the complete picture for the change.
    """
    paths = SdlcPaths(model.root)
    package = model.changes.get(change_id)
    if package is None:
        return [Issue("error", f".sdlc/changes/{change_id}", "no such change package")]
    location = paths.relative(package.directory)
    issues = [
        i for i in load_issues if i.location == location or i.location.startswith(location + "/")
    ]
    change = package.change
    if change is None:
        return issues
    state = as_state if as_state is not None else change.get("state")
    if not isinstance(state, str) or state not in STATES:
        return issues
    issues.extend(_process_rules(model, package, change, state, f"{location}/"))
    return issues


def _process_rules(
    model: SdlcModel,
    package: ChangePackage,
    change: Mapping[str, Any],
    state: str,
    prefix: str,
) -> list[Issue]:
    issues: list[Issue] = []
    change_loc = f"{prefix}change.yaml"

    if is_placeholder(change.get("intent")):
        severity: Severity = "warning" if state in ("draft", "rejected") else "error"
        issues.append(Issue(severity, change_loc, "business intent is not stated"))

    if reached(state, "planned"):
        if "impact" not in package.documents:
            issues.append(
                Issue(
                    "error",
                    f"{prefix}impact.yaml",
                    "impact analysis is required before a change is planned",
                )
            )
        issues.extend(_plan_rules(package, prefix))
        if not _has_affected(change):
            issues.append(Issue("warning", change_loc, "no affected lifecycle artifacts recorded"))

    if reached(state, "in_progress"):
        issues.extend(_approval_rules(model, change, change_loc))

    if reached(state, "verified"):
        issues.extend(_verification_rules(package, prefix))

    if reached(state, "reconciled"):
        reconciliation = package.documents.get("reconciliation")
        rec_loc = f"{prefix}reconciliation.yaml"
        if reconciliation is None:
            issues.append(Issue("error", rec_loc, "reconciliation has not been run"))
        elif reconciliation.get("result") == "FAIL":
            issues.append(Issue("error", rec_loc, "reconciliation result is FAIL"))
        elif state == "closed" and reconciliation.get("result") != "PASS":
            issues.append(
                Issue(
                    "error",
                    rec_loc,
                    f"closing requires reconciliation PASS (got {reconciliation.get('result')})",
                )
            )
    return issues


def _plan_rules(package: ChangePackage, prefix: str) -> list[Issue]:
    location = f"{prefix}{CHANGE_PLAN_FILE}"
    if not package.has_plan:
        return [Issue("error", location, "plan.md is required before a change is planned")]
    sections = plan_sections(package.plan_path.read_text(encoding="utf-8"))
    return [
        Issue("error", location, f"'{name}' section is missing or still a placeholder")
        for name in PLAN_SECTIONS
        if is_placeholder(sections.get(name.lower()))
    ]


def _approval_rules(model: SdlcModel, change: Mapping[str, Any], location: str) -> list[Issue]:
    threshold = model.config.get("approval_required_at", DEFAULT_APPROVAL_THRESHOLD)
    risk = change.get("risk")
    latest = latest_approval(change)
    if latest is not None and latest.get("decision") == "rejected":
        return [Issue("error", location, f"change was rejected by {latest.get('by')}")]
    if not (isinstance(risk, str) and isinstance(threshold, str)):
        return []
    if not (is_level(risk) and is_level(threshold)) or not at_least(risk, threshold):
        return []
    if latest is None:
        return [
            Issue(
                "error",
                location,
                f"risk {risk} requires a recorded human approval "
                f"(approval_required_at: {threshold})",
            )
        ]
    return []


def _verification_rules(package: ChangePackage, prefix: str) -> list[Issue]:
    location = f"{prefix}verification.yaml"
    runs = latest_runs(package.documents.get("verification"))
    if not runs:
        return [Issue("error", location, "no verification evidence recorded")]
    return [
        Issue("error", location, f"latest '{check}' run is {run.get('status')}")
        for check, run in sorted(runs.items())
        if run.get("status") in ("FAIL", "ERROR")
    ]
