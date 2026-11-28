"""Creating and mutating change packages on disk.

All mutations go through this module so that every write is validated:
``transition_change`` refuses to move a change into a state whose
preconditions are not met, and ``record_approval`` only appends.
"""

from __future__ import annotations

import getpass
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sdlc_harness.changes.lifecycle import TERMINAL, TRANSITIONS, can_transition
from sdlc_harness.changes.validation import validate_change
from sdlc_harness.model.artifacts import CHANGE_DOCUMENTS, CHANGE_PLAN_FILE, Issue
from sdlc_harness.model.levels import is_level
from sdlc_harness.model.loader import load_model
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.yamlio import YamlError, load_yaml_file, write_text_file, write_yaml_file

Clock = Callable[[], datetime]

PLACEHOLDER_INTENT = "TODO: state the business intent of this change"
SOURCE_TYPES: tuple[str, ...] = (
    "incident",
    "requirement",
    "enhancement",
    "defect",
    "refactor",
    "security",
    "other",
)
_ID_RE = re.compile(r"^CHG-(\d{4})-(\d{4})$")
_MAX_ALLOCATION_ATTEMPTS = 100


class ChangeError(Exception):
    """A change package operation could not be performed."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def format_timestamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def next_change_id(paths: SdlcPaths, year: int) -> str:
    """The next unused ``CHG-<year>-NNNN`` (numbering restarts every year)."""
    highest = 0
    if paths.changes.is_dir():
        for entry in paths.changes.iterdir():
            match = _ID_RE.match(entry.name)
            if match and int(match.group(1)) == year:
                highest = max(highest, int(match.group(2)))
    if highest >= 9999:
        raise ChangeError(f"change ID space for {year} is exhausted")
    return f"CHG-{year:04d}-{highest + 1:04d}"


def plan_template(change_id: str, title: str, intent: str) -> str:
    return f"""# {change_id}: {title}

## Business intent

{intent}

## Implementation plan

TODO: the implementation steps, in order, and the components they touch.

## Verification plan

TODO: the tests, measurements and evidence that will prove the change and every
affected requirement / NFR still holds.

## Risks and rollback

TODO: what can go wrong and how to back the change out.
"""


@dataclass(frozen=True)
class NewChange:
    title: str
    intent: str | None = None
    description: str | None = None
    source_type: str = "other"
    source_reference: str | None = None
    risk: str = "MEDIUM"
    created_by: str | None = None


@dataclass(frozen=True)
class CreatedChange:
    id: str
    data: dict[str, Any]
    warnings: list[str] = field(default_factory=list)


def create_change(paths: SdlcPaths, request: NewChange, *, clock: Clock = utc_now) -> CreatedChange:
    """Allocate an ID and write ``change.yaml`` + ``plan.md`` in state ``draft``."""
    if not paths.sdlc.is_dir():
        raise ChangeError("no .sdlc directory (run `sdlc init`)")
    title = request.title.strip()
    if not title:
        raise ChangeError("a change needs a title")
    if request.source_type not in SOURCE_TYPES:
        raise ChangeError(f"unknown source type {request.source_type!r}")
    if not is_level(request.risk):
        raise ChangeError(f"unknown risk level {request.risk!r}")

    now = clock()
    paths.changes.mkdir(parents=True, exist_ok=True)
    for _ in range(_MAX_ALLOCATION_ATTEMPTS):
        change_id = next_change_id(paths, now.year)
        try:
            paths.change_dir(change_id).mkdir()
        except FileExistsError:  # allocated concurrently; try the next number
            continue
        break
    else:  # pragma: no cover - only reachable under pathological contention
        raise ChangeError("could not allocate a change ID")

    intent = (request.intent or "").strip() or PLACEHOLDER_INTENT
    source: dict[str, Any] = {"type": request.source_type}
    if request.source_reference:
        source["reference"] = request.source_reference
    data: dict[str, Any] = {
        "id": change_id,
        "kind": "change",
        "title": title,
        "intent": intent,
        "description": (request.description or "").strip() or title,
        "source": source,
        "state": "draft",
        "risk": request.risk,
        "material": True,
        "created_at": format_timestamp(now),
        "created_by": request.created_by or getpass.getuser(),
        "affected": {
            "requirements": [],
            "nfrs": [],
            "architecture": [],
            "contracts": [],
            "adrs": [],
            "tests": [],
            "docs": [],
        },
        "approvals": [],
        "history": [{"state": "draft", "at": format_timestamp(now), "note": "created"}],
    }
    directory = paths.change_dir(change_id)
    write_yaml_file(directory / CHANGE_DOCUMENTS["change"], data)
    write_text_file(directory / CHANGE_PLAN_FILE, plan_template(change_id, title, intent))
    warnings = []
    if intent == PLACEHOLDER_INTENT:
        warnings.append("business intent not stated: pass --intent or edit change.yaml")
    return CreatedChange(id=change_id, data=data, warnings=warnings)


def read_change(paths: SdlcPaths, change_id: str) -> dict[str, Any]:
    path = paths.change_dir(change_id) / CHANGE_DOCUMENTS["change"]
    if not path.is_file():
        raise ChangeError(f"no such change package: {change_id}")
    try:
        data = load_yaml_file(path)
    except YamlError as exc:
        raise ChangeError(str(exc)) from exc
    if not isinstance(data, dict):
        raise ChangeError(f"{change_id}: change.yaml is not a mapping")
    return data


def write_change(paths: SdlcPaths, change_id: str, data: dict[str, Any]) -> None:
    path = paths.change_dir(change_id) / CHANGE_DOCUMENTS["change"]
    write_yaml_file(path, data)


@dataclass(frozen=True)
class TransitionResult:
    change_id: str
    source: str
    target: str
    applied: bool
    issues: list[Issue]

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]


def transition_change(
    paths: SdlcPaths,
    change_id: str,
    target: str,
    *,
    by: str | None = None,
    note: str | None = None,
    clock: Clock = utc_now,
) -> TransitionResult:
    """Move a change to ``target`` if the edge is allowed and its preconditions hold."""
    result = load_model(paths)
    package = result.model.changes.get(change_id)
    if package is None or package.change is None:
        raise ChangeError(f"no such change package: {change_id}")
    source = str(package.change.get("state"))
    if source in TERMINAL:
        raise ChangeError(f"{change_id} is {source}; terminal states cannot change")
    if not can_transition(source, target):
        allowed = ", ".join(sorted(TRANSITIONS.get(source, frozenset()))) or "none"
        raise ChangeError(f"cannot move {change_id} from {source} to {target} (allowed: {allowed})")

    issues = validate_change(result.model, change_id, load_issues=result.issues, as_state=target)
    if any(i.severity == "error" for i in issues):
        return TransitionResult(change_id, source, target, applied=False, issues=issues)

    data = read_change(paths, change_id)
    data["state"] = target
    entry: dict[str, Any] = {"from": source, "state": target, "at": format_timestamp(clock())}
    if by:
        entry["by"] = by
    if note:
        entry["note"] = note
    data.setdefault("history", []).append(entry)
    write_change(paths, change_id, data)
    return TransitionResult(change_id, source, target, applied=True, issues=issues)


def record_approval(
    paths: SdlcPaths,
    change_id: str,
    *,
    by: str,
    role: str,
    decision: str = "approved",
    scope: str | None = None,
    note: str | None = None,
    clock: Clock = utc_now,
) -> dict[str, Any]:
    """Append a human approval decision. Approvals are never edited or removed."""
    if decision not in ("approved", "rejected"):
        raise ChangeError(f"decision must be 'approved' or 'rejected', not {decision!r}")
    if not by.strip() or not role.strip():
        raise ChangeError("an approval needs both --by and --role")
    data = read_change(paths, change_id)
    if data.get("state") in TERMINAL:
        raise ChangeError(f"{change_id} is {data.get('state')}; it can no longer be approved")
    approval: dict[str, Any] = {
        "by": by.strip(),
        "role": role.strip(),
        "at": format_timestamp(clock()),
        "decision": decision,
    }
    if scope:
        approval["scope"] = scope
    if note:
        approval["note"] = note
    data.setdefault("approvals", []).append(approval)
    write_change(paths, change_id, data)
    return approval
