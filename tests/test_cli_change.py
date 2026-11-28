"""``sdlc change ...`` CLI surface."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from sdlc_harness.cli import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.scaffold import init_repository

# IDs allocated with the real clock embed the current year.
CID = f"CHG-{datetime.now(UTC).year}-0001"


@pytest.fixture
def root(tmp_path: Path) -> str:
    init_repository(tmp_path)
    return str(tmp_path)


def _json(capsys: pytest.CaptureFixture[str]) -> object:
    return json.loads(capsys.readouterr().out)


def test_create_list_show(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["change", "create", "Fix authentication timeout", "--root", root]
    assert main([*args, "--intent", "Reliable sign-in", "--source", "incident", "--json"]) == 0
    created = _json(capsys)
    assert created == {"id": CID, "path": f".sdlc/changes/{CID}", "warnings": []}

    assert main(["change", "list", "--root", root, "--json"]) == EXIT_OK
    assert _json(capsys) == [{"id": CID, "state": "draft", "risk": "MEDIUM", "title": args[2]}]
    assert main(["change", "list", "--root", root, "--state", "closed"]) == EXIT_OK
    assert "no change packages" in capsys.readouterr().out

    assert main(["change", "show", CID, "--root", root, "--json"]) == EXIT_OK
    shown = _json(capsys)
    assert isinstance(shown, dict)
    assert shown["state"] == "draft"
    assert shown["documents"] == {
        "impact": False,
        "verification": False,
        "reconciliation": False,
        "plan": True,
    }
    assert main(["change", "show", CID, "--root", root]) == EXIT_OK
    assert "intent: Reliable sign-in" in capsys.readouterr().out


def test_create_warns_without_intent(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["change", "create", "Quick fix", "--root", root]) == EXIT_OK
    assert "business intent not stated" in capsys.readouterr().out


def test_transition_refused_then_reported(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    main(["change", "create", "x", "--intent", "y", "--root", root])
    capsys.readouterr()
    assert main(["change", "transition", CID, "planned", "--root", root]) == EXIT_FAILED
    out = capsys.readouterr().out
    assert "REFUSED" in out
    assert "impact analysis is required" in out


def test_transition_illegal_edge_is_usage_error(
    root: str, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["change", "create", "x", "--intent", "y", "--root", root])
    assert main(["change", "transition", CID, "closed", "--root", root]) == EXIT_USAGE
    assert "cannot move" in capsys.readouterr().err


def test_transition_applied(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    main(["change", "create", "x", "--intent", "y", "--root", root])
    capsys.readouterr()
    code = main(["change", "transition", CID, "rejected", "--root", root, "--by", "me"])
    assert code == EXIT_OK
    assert "draft -> rejected" in capsys.readouterr().out


def test_approve_and_reject(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    main(["change", "create", "x", "--intent", "y", "--root", root])
    capsys.readouterr()
    base = ["change", "approve", CID, "--root", root, "--by", "ana", "--role", "arch"]
    assert main(base) == EXIT_OK
    assert main([*base, "--reject", "--note", "too risky"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "approved by ana (arch)" in out
    assert "rejected by ana (arch)" in out


def test_approve_requires_by_and_role(root: str) -> None:
    with pytest.raises(SystemExit):
        main(["change", "approve", CID, "--root", root])


def test_validate_all_and_strict(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["change", "validate", "--root", root]) == EXIT_OK
    assert "no change packages" in capsys.readouterr().out
    main(["change", "create", "x", "--root", root])  # no intent -> warning in draft
    assert main(["change", "validate", "--root", root]) == EXIT_OK
    assert main(["change", "validate", CID, "--root", root, "--strict"]) == EXIT_FAILED
    assert main(["change", "validate", "--root", root, "--json"]) == EXIT_OK
    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") :])
    assert payload["changes"][CID][0]["message"] == "business intent is not stated"


def test_fixture_change_validates(auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["change", "validate", "--root", str(auth_repo.root), "--strict"]) == EXIT_OK
    assert "OK: CHG-2026-0001" in capsys.readouterr().out


def test_unknown_change(root: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["change", "show", "CHG-2026-0404", "--root", root]) == EXIT_USAGE
    approve = ["change", "approve", "CHG-2026-0404", "--root", root, "--by", "a", "--role", "b"]
    assert main(approve) == EXIT_USAGE
    assert "no such change package" in capsys.readouterr().err
