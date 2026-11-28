"""Change packages: ID allocation, creation, lifecycle rules, approvals."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import pytest

from sdlc_harness.changes import (
    ChangeError,
    NewChange,
    create_change,
    next_change_id,
    read_change,
    record_approval,
    transition_change,
    validate_change,
)
from sdlc_harness.changes.lifecycle import PROGRESSION, STATES, TRANSITIONS, can_transition, reached
from sdlc_harness.changes.package import PLACEHOLDER_INTENT, write_change
from sdlc_harness.changes.validation import is_placeholder, plan_sections
from sdlc_harness.model import load_model
from sdlc_harness.model.levels import at_least, max_level
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.scaffold import init_repository
from sdlc_harness.yamlio import dump_yaml


def fixed_clock(year: int = 2026) -> Callable[[], datetime]:
    return lambda: datetime(year, 11, 29, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def repo(tmp_path: Path) -> SdlcPaths:
    init_repository(tmp_path)
    return SdlcPaths(tmp_path)


def _create(repo: SdlcPaths, **overrides: str) -> str:
    fields = {"title": "Fix authentication timeout", "intent": "Users can sign in reliably."}
    fields.update(overrides)
    return create_change(repo, NewChange(**fields), clock=fixed_clock()).id


GOOD_PLAN = """# plan

## Implementation plan

Bound the user-store call with a 50 ms timeout inside the auth service.

## Verification plan

Run the latency test; record P95 as evidence for NFR-PERF-001.
"""

IMPACT = {
    "kind": "impact",
    "generated_at": "2026-11-29T12:00:00Z",
    "seeds": ["ARCH-X"],
    "items": [],
    "overall_risk": "MEDIUM",
}


def _make_plannable(repo: SdlcPaths, change_id: str) -> None:
    directory = repo.change_dir(change_id)
    (directory / "plan.md").write_text(GOOD_PLAN)
    (directory / "impact.yaml").write_text(dump_yaml({"change_id": change_id, **IMPACT}))
    data = read_change(repo, change_id)
    data["affected"]["docs"] = ["docs/authentication.md"]
    write_change(repo, change_id, data)


def _write_verification(repo: SdlcPaths, change_id: str, *statuses: tuple[str, str]) -> None:
    runs = [
        {"id": f"VER-{n}", "check": check, "status": status, "recorded_at": "2026-11-29"}
        for n, (check, status) in enumerate(statuses, start=1)
    ]
    doc = {"change_id": change_id, "kind": "verification", "runs": runs}
    (repo.change_dir(change_id) / "verification.yaml").write_text(dump_yaml(doc))


def _write_reconciliation(repo: SdlcPaths, change_id: str, result: str) -> None:
    dims = dict.fromkeys(
        ("requirements", "architecture", "nfr", "contracts", "tests", "adr", "docs"), "PASS"
    )
    doc = {
        "change_id": change_id,
        "kind": "reconciliation",
        "generated_at": "2026-11-29T12:00:00Z",
        "result": result,
        "dimensions": dims,
        "drift": [],
    }
    (repo.change_dir(change_id) / "reconciliation.yaml").write_text(dump_yaml(doc))


def _move(repo: SdlcPaths, change_id: str, *states: str) -> None:
    for state in states:
        result = transition_change(repo, change_id, state, clock=fixed_clock())
        assert result.applied, [str(i) for i in result.issues]


def _errors(repo: SdlcPaths, change_id: str, target: str) -> list[str]:
    result = transition_change(repo, change_id, target, clock=fixed_clock())
    assert not result.applied
    return [i.message for i in result.errors]


# -- levels & lifecycle ------------------------------------------------------


def test_levels() -> None:
    assert at_least("HIGH", "HIGH")
    assert at_least("CRITICAL", "HIGH")
    assert not at_least("MEDIUM", "HIGH")
    assert max_level(["LOW", "CRITICAL", "MEDIUM"]) == "CRITICAL"
    assert max_level([]) == "LOW"
    with pytest.raises(ValueError, match="unknown level"):
        at_least("SEVERE", "LOW")


def test_state_machine_shape() -> None:
    assert set(TRANSITIONS) == set(STATES)
    for state, targets in TRANSITIONS.items():
        assert targets <= set(STATES), state
    # every non-terminal state can be rejected; the happy path is a chain
    for current, nxt in pairwise(PROGRESSION):
        assert can_transition(current, nxt)
        assert can_transition(current, "rejected")
    assert not can_transition("draft", "in_progress")  # no skipping planning
    assert not can_transition("in_progress", "verified")  # no skipping implementation
    assert not can_transition("closed", "in_progress")
    assert reached("verified", "planned")
    assert not reached("planned", "verified")
    assert not reached("rejected", "planned")


def test_plan_parsing_and_placeholders() -> None:
    sections = plan_sections(GOOD_PLAN)
    assert set(sections) == {"implementation plan", "verification plan"}
    assert is_placeholder("TODO: later")
    assert is_placeholder("   ")
    assert is_placeholder(None)
    assert not is_placeholder("Do the thing")


# -- ID allocation & creation --------------------------------------------------


def test_ids_are_sequential_per_year(repo: SdlcPaths) -> None:
    assert next_change_id(repo, 2026) == "CHG-2026-0001"
    assert _create(repo) == "CHG-2026-0001"
    assert _create(repo) == "CHG-2026-0002"
    (repo.changes / "CHG-2026-0041").mkdir()
    (repo.changes / "CHG-2025-0900").mkdir()
    (repo.changes / "unrelated").mkdir()
    assert next_change_id(repo, 2026) == "CHG-2026-0042"
    assert next_change_id(repo, 2027) == "CHG-2027-0001"


def test_ids_skip_directories_allocated_concurrently(
    repo: SdlcPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}
    real = next_change_id

    def racing(paths: SdlcPaths, year: int) -> str:
        calls["n"] += 1
        if calls["n"] == 1:  # another process grabs 0001 between scan and mkdir
            (paths.changes / "CHG-2026-0001").mkdir()
            return "CHG-2026-0001"
        return real(paths, year)

    monkeypatch.setattr("sdlc_harness.changes.package.next_change_id", racing)
    assert _create(repo) == "CHG-2026-0002"


def test_created_package_is_schema_valid(repo: SdlcPaths) -> None:
    change_id = _create(repo, source_type="incident", source_reference="INC-1", risk="HIGH")
    result = load_model(repo)
    assert result.issues == ()
    change = result.model.changes[change_id].change
    assert change is not None
    assert change["state"] == "draft"
    assert change["source"] == {"type": "incident", "reference": "INC-1"}
    assert change["created_at"] == "2026-11-29T12:00:00Z"
    assert result.model.changes[change_id].has_plan


def test_written_files_use_lf_line_endings(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    record_approval(repo, change_id, by="ana", role="architecture")
    for name in ("change.yaml", "plan.md"):
        assert b"\r" not in (repo.change_dir(change_id) / name).read_bytes(), name


def test_missing_intent_is_explicit_not_invented(repo: SdlcPaths) -> None:
    created = create_change(repo, NewChange(title="Quick fix"), clock=fixed_clock())
    assert created.data["intent"] == PLACEHOLDER_INTENT
    assert created.warnings
    issues = validate_change(load_model(repo).model, created.id)
    assert [(i.severity, i.message) for i in issues] == [
        ("warning", "business intent is not stated")
    ]


@pytest.mark.parametrize(
    ("request_", "message"),
    [
        (NewChange(title="  "), "needs a title"),
        (NewChange(title="x", risk="SEVERE"), "unknown risk"),
        (NewChange(title="x", source_type="rumour"), "unknown source"),
    ],
)
def test_create_rejects_bad_input(repo: SdlcPaths, request_: NewChange, message: str) -> None:
    with pytest.raises(ChangeError, match=message):
        create_change(repo, request_)


def test_create_requires_initialised_repo(tmp_path: Path) -> None:
    with pytest.raises(ChangeError, match="sdlc init"):
        create_change(SdlcPaths(tmp_path), NewChange(title="x"))


# -- lifecycle preconditions -----------------------------------------------------


def test_cannot_plan_without_impact_and_plan(repo: SdlcPaths) -> None:
    change_id = _create(repo, intent="")
    errors = _errors(repo, change_id, "planned")
    assert "business intent is not stated" in errors
    assert "impact analysis is required before a change is planned" in errors
    assert "'Implementation plan' section is missing or still a placeholder" in errors
    assert "'Verification plan' section is missing or still a placeholder" in errors
    assert read_change(repo, change_id)["state"] == "draft"  # nothing written


def test_missing_plan_file(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    (repo.change_dir(change_id) / "plan.md").unlink()
    assert "plan.md is required before a change is planned" in _errors(repo, change_id, "planned")


def test_happy_path_records_history(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned", "in_progress", "implemented")
    _write_verification(repo, change_id, ("unit_tests", "PASS"), ("performance", "PASS"))
    _move(repo, change_id, "verified")
    _write_reconciliation(repo, change_id, "PASS")
    _move(repo, change_id, "reconciled", "closed")
    data = read_change(repo, change_id)
    assert data["state"] == "closed"
    assert [h["state"] for h in data["history"]] == [
        "draft",
        "planned",
        "in_progress",
        "implemented",
        "verified",
        "reconciled",
        "closed",
    ]
    assert data["history"][1]["from"] == "draft"
    assert load_model(repo).ok


def test_illegal_edges_and_terminal_states(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    with pytest.raises(ChangeError, match=r"cannot move .* from draft to implemented"):
        transition_change(repo, change_id, "implemented")
    _move(repo, change_id, "rejected")
    with pytest.raises(ChangeError, match="terminal"):
        transition_change(repo, change_id, "draft")
    with pytest.raises(ChangeError, match="no longer be approved"):
        record_approval(repo, change_id, by="ana", role="architecture")
    with pytest.raises(ChangeError, match="no such change"):
        transition_change(repo, "CHG-2026-0999", "planned")


def test_high_risk_needs_human_approval_before_implementation(repo: SdlcPaths) -> None:
    change_id = _create(repo, risk="HIGH")
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned")  # planning does not need approval
    errors = _errors(repo, change_id, "in_progress")
    assert errors == ["risk HIGH requires a recorded human approval (approval_required_at: HIGH)"]
    record_approval(repo, change_id, by="ana", role="architecture", clock=fixed_clock())
    _move(repo, change_id, "in_progress")


def test_low_risk_needs_no_approval(repo: SdlcPaths) -> None:
    change_id = _create(repo, risk="MEDIUM")
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned", "in_progress")


def test_approval_threshold_comes_from_config(repo: SdlcPaths) -> None:
    repo.config.write_text(repo.config.read_text().replace("at: HIGH", "at: MEDIUM"))
    change_id = _create(repo, risk="MEDIUM")
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned")
    assert "requires a recorded human approval" in _errors(repo, change_id, "in_progress")[0]


def test_latest_rejection_blocks_even_after_earlier_approval(repo: SdlcPaths) -> None:
    change_id = _create(repo, risk="LOW")
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned")
    record_approval(repo, change_id, by="ana", role="architecture")
    record_approval(repo, change_id, by="raj", role="security", decision="rejected")
    assert _errors(repo, change_id, "in_progress") == ["change was rejected by raj"]
    approvals = read_change(repo, change_id)["approvals"]
    assert [a["decision"] for a in approvals] == ["approved", "rejected"]  # append-only


def test_approval_validation(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    with pytest.raises(ChangeError, match="approved' or 'rejected"):
        record_approval(repo, change_id, by="a", role="b", decision="maybe")
    with pytest.raises(ChangeError, match="--by and --role"):
        record_approval(repo, change_id, by=" ", role="b")


def test_verification_evidence_required(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned", "in_progress", "implemented")
    assert _errors(repo, change_id, "verified") == ["no verification evidence recorded"]
    _write_verification(repo, change_id, ("unit_tests", "PASS"), ("performance", "FAIL"))
    assert _errors(repo, change_id, "verified") == ["latest 'performance' run is FAIL"]
    # a later passing run supersedes the earlier failure
    _write_verification(
        repo, change_id, ("unit_tests", "PASS"), ("performance", "FAIL"), ("performance", "PASS")
    )
    _move(repo, change_id, "verified")


def test_reconciliation_gates(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned", "in_progress", "implemented")
    _write_verification(repo, change_id, ("unit_tests", "PASS"))
    _move(repo, change_id, "verified")
    assert _errors(repo, change_id, "reconciled") == ["reconciliation has not been run"]
    _write_reconciliation(repo, change_id, "FAIL")
    assert _errors(repo, change_id, "reconciled") == ["reconciliation result is FAIL"]
    _write_reconciliation(repo, change_id, "WARNING")
    _move(repo, change_id, "reconciled")
    assert _errors(repo, change_id, "closed") == [
        "closing requires reconciliation PASS (got WARNING)"
    ]


def test_rework_edge_back_to_in_progress(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    _move(repo, change_id, "planned", "in_progress", "implemented")
    _write_verification(repo, change_id, ("unit_tests", "PASS"))
    _move(repo, change_id, "verified", "in_progress")
    assert read_change(repo, change_id)["state"] == "in_progress"


def test_schema_errors_in_package_block_transitions(repo: SdlcPaths) -> None:
    change_id = _create(repo)
    _make_plannable(repo, change_id)
    data = read_change(repo, change_id)
    data["affected"]["requirements"] = ["REQ-NOPE-001"]
    write_change(repo, change_id, data)
    errors = _errors(repo, change_id, "planned")
    assert any("unknown artifact 'REQ-NOPE-001'" in e for e in errors)


def test_validate_unknown_change(repo: SdlcPaths) -> None:
    issues = validate_change(load_model(repo).model, "CHG-2026-0404")
    assert [i.message for i in issues] == ["no such change package"]


def test_fixture_change_is_consistent_with_its_state(auth_repo: SdlcPaths) -> None:
    result = load_model(auth_repo)
    assert validate_change(result.model, "CHG-2026-0001", load_issues=result.issues) == []
