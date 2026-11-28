"""The shipped SDLC schemas: well-formed, accept the fixture documents, reject bad ones."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from sdlc_harness.model.schema import BUILTIN_SCHEMA_DIR, SchemaRegistry
from sdlc_harness.yamlio import load_yaml_file

from .conftest import AUTH_REPO

SDLC = AUTH_REPO / ".sdlc"
CHANGE = SDLC / "changes" / "CHG-2026-0001"

REQUIRED_SCHEMAS = {
    "requirement",
    "nfr",
    "component",
    "contract",
    "adr",
    "change",
    "impact",
    "verification",
    "reconciliation",
    "drift",
}

FIXTURE_DOCUMENTS = {
    "requirement": SDLC / "requirements" / "REQ-AUTH-001.yaml",
    "nfr": SDLC / "nfr" / "NFR-PERF-001.yaml",
    "component": SDLC / "architecture" / "ARCH-AUTH-SERVICE.yaml",
    "contract": SDLC / "contracts" / "API-AUTH-TOKEN.yaml",
    "adr": SDLC / "decisions" / "ADR-0001.yaml",
    "change": CHANGE / "change.yaml",
    "impact": CHANGE / "impact.yaml",
    "verification": CHANGE / "verification.yaml",
    "reconciliation": CHANGE / "reconciliation.yaml",
    "config": SDLC / "config.yaml",
}


def _load(path: Path) -> dict[str, Any]:
    data = load_yaml_file(path)
    assert isinstance(data, dict)
    return data


def test_all_required_schemas_ship(registry: SchemaRegistry) -> None:
    assert set(registry.names) >= REQUIRED_SCHEMAS | {"common", "config"}


def test_repository_schemas_match_builtin() -> None:
    """This repository's own .sdlc/schemas must not drift from the shipped schemas."""
    repo_schemas = Path(__file__).parent.parent / ".sdlc" / "schemas"
    for builtin in sorted(BUILTIN_SCHEMA_DIR.glob("*.schema.yaml")):
        copy_path = repo_schemas / builtin.name
        assert copy_path.is_file(), f"missing {copy_path}"
        assert copy_path.read_bytes() == builtin.read_bytes(), f"{builtin.name} drifted"


@pytest.mark.parametrize("kind", sorted(FIXTURE_DOCUMENTS))
def test_fixture_documents_are_valid(registry: SchemaRegistry, kind: str) -> None:
    assert registry.validate(kind, _load(FIXTURE_DOCUMENTS[kind])) == []


def test_drift_schema_accepts_reconciliation_findings(registry: SchemaRegistry) -> None:
    for finding in _load(CHANGE / "reconciliation.yaml")["drift"]:
        assert registry.validate("drift", finding) == []


def _mutated(kind: str, path: tuple[str | int, ...], value: Any) -> dict[str, Any]:
    data = copy.deepcopy(_load(FIXTURE_DOCUMENTS[kind]))
    target: Any = data
    for key in path[:-1]:
        target = target[key]
    if value is _DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


_DELETE = object()


@pytest.mark.parametrize(
    ("kind", "path", "value", "expected"),
    [
        ("requirement", ("id",), "AUTH-001", "does not match pattern"),
        ("requirement", ("statement",), _DELETE, "missing required property 'statement'"),
        ("requirement", ("criticality",), "SEVERE", "is not one of"),
        ("requirement", ("nfrs",), ["PERF-001"], "does not match pattern"),
        ("requirement", ("verified_by",), ["has space.py"], "does not match pattern"),
        ("requirement", ("owner_team",), "x", "unexpected property 'owner_team'"),
        ("nfr", ("threshold", "op"), "~", "is not one of"),
        ("nfr", ("evidence_required",), [], "at least 1 item"),
        ("nfr", ("category",), "speed", "is not one of"),
        ("component", ("code",), _DELETE, "missing required property 'code'"),
        ("component", ("security_boundary",), "yes", "expected boolean"),
        ("contract", ("operations",), [], "at least 1 item"),
        ("contract", ("owner_component",), "AUTH", "does not match pattern"),
        ("adr", ("id",), "ADR-1", "does not match pattern"),
        ("adr", ("constraints", 0, "type"), "vibes", "is not one of"),
        ("change", ("id",), "CHG-26-1", "does not match pattern"),
        ("change", ("state",), "done", "is not one of"),
        ("change", ("intent",), _DELETE, "missing required property 'intent'"),
        ("change", ("approvals", 0, "decision"), "maybe", "is not one of"),
        ("impact", ("items", 0, "classification"), "MAYBE", "is not one of"),
        ("impact", ("changed_files", 0, "status"), "X", "is not one of"),
        ("verification", ("runs", 0, "status"), "OK", "is not one of"),
        ("verification", ("runs", 0, "git_sha"), 123, "expected string"),
        ("reconciliation", ("result",), "DRIFT", "is not one of"),
        ("reconciliation", ("dimensions", "docs"), _DELETE, "missing required property 'docs'"),
        ("reconciliation", ("drift", 0, "evidence"), [], "at least 1 item"),
        ("reconciliation", ("drift", 0, "type"), "VIBE-CODE", "is not one of"),
        ("config", ("version",), 2, "is not one of"),
    ],
)
def test_invalid_documents_are_rejected(
    registry: SchemaRegistry, kind: str, path: tuple[str | int, ...], value: Any, expected: str
) -> None:
    errors = [str(e) for e in registry.validate(kind, _mutated(kind, path, value))]
    assert any(expected in e for e in errors), errors
