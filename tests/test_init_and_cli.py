"""``sdlc init`` scaffolding and the CLI surface."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sdlc_harness.cli import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main
from sdlc_harness.model import load_model
from sdlc_harness.paths import ARTIFACT_DIRECTORIES, SdlcPaths
from sdlc_harness.scaffold import init_repository


def test_init_creates_a_valid_empty_model(tmp_path: Path) -> None:
    report = init_repository(tmp_path)
    paths = SdlcPaths(tmp_path)
    for kind in ARTIFACT_DIRECTORIES:
        assert (paths.artifact_dir(kind) / ".gitkeep").is_file()
    assert paths.config.is_file()
    assert (paths.schemas / "requirement.schema.yaml").is_file()
    assert report.created
    result = load_model(paths)
    assert result.issues == ()


def test_init_is_idempotent_and_never_clobbers(tmp_path: Path) -> None:
    init_repository(tmp_path)
    paths = SdlcPaths(tmp_path)
    paths.config.write_text("version: 1\nbase_branch: develop\n")
    report = init_repository(tmp_path)
    assert report.created == []
    assert report.overwritten == []
    assert "develop" in paths.config.read_text()


def test_init_force_restores_defaults(tmp_path: Path) -> None:
    init_repository(tmp_path)
    paths = SdlcPaths(tmp_path)
    paths.config.write_text("version: 1\nbase_branch: develop\n")
    report = init_repository(tmp_path, force=True)
    assert report.overwritten == [paths.config]
    assert "base_branch: main" in paths.config.read_text()


def test_cli_init_then_validate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", str(tmp_path)]) == EXIT_OK
    assert main(["validate", "--root", str(tmp_path)]) == EXIT_OK
    assert "OK: no artifacts" in capsys.readouterr().out


def test_cli_validate_json(auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--root", str(auth_repo.root), "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["artifacts"] == {
        "adr": 1,
        "component": 3,
        "contract": 1,
        "nfr": 1,
        "requirement": 1,
    }
    assert payload["changes"] == 1


def test_cli_validate_reports_errors(
    auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    (auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml").write_text("id: REQ-AUTH-001\n")
    assert main(["validate", "--root", str(auth_repo.root)]) == EXIT_FAILED
    assert "FAIL" in capsys.readouterr().out


def test_cli_strict_fails_on_warnings(auth_repo: SdlcPaths) -> None:
    (auth_repo.change_dir("CHG-2026-0001") / "notes.txt").write_text("x")
    assert main(["validate", "--root", str(auth_repo.root)]) == EXIT_OK
    assert main(["validate", "--root", str(auth_repo.root), "--strict"]) == EXIT_FAILED


def test_cli_validate_outside_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["validate"]) == EXIT_USAGE
    assert "not inside an SDLC repository" in capsys.readouterr().err


def test_cli_discovers_root_from_subdirectory(
    auth_repo: SdlcPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    nested = auth_repo.root / "app" / "auth"
    nested.mkdir(parents=True, exist_ok=True)
    monkeypatch.chdir(nested)
    assert main(["validate"]) == EXIT_OK
