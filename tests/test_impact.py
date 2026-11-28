"""Impact analysis: seeding, propagation, classification, risk, recording, CLI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from sdlc_harness.changes import (
    ChangeError,
    NewChange,
    create_change,
    read_change,
    transition_change,
)
from sdlc_harness.changes.package import write_change
from sdlc_harness.cli import EXIT_OK, EXIT_USAGE, main
from sdlc_harness.graph import SdlcGraph, build_graph
from sdlc_harness.graph.model import RELATIONS
from sdlc_harness.impact import (
    ChangedFile,
    ChangedInterface,
    ImpactError,
    ImpactReport,
    ImpactRequest,
    analyze_impact,
    is_material,
    record_impact,
    seeds_from_change,
)
from sdlc_harness.impact.propagation import PROPAGATION, classify
from sdlc_harness.model import SdlcModel, load_model
from sdlc_harness.model.schema import SchemaRegistry
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.workspace import FilesystemWorkspace

AUTH_CODE = "code:app/auth/**/*.py"
GATEWAY_CODE = "code:app/gateway/**/*.py"
USERS_CODE = "code:app/users/**/*.py"
AUTH_TEST = "test:tests/test_auth.py::test_valid_token_authenticates"
LATENCY_TEST = "test:tests/test_auth_latency.py::test_p95_latency_under_budget"


def _setup(paths: SdlcPaths) -> tuple[SdlcModel, SdlcGraph]:
    result = load_model(paths)
    assert result.ok, [str(i) for i in result.errors]
    return result.model, build_graph(result.model, FilesystemWorkspace(paths.root))


def _analyze(paths: SdlcPaths, **request: object) -> ImpactReport:
    model, graph = _setup(paths)
    return analyze_impact(model, graph, ImpactRequest(**request))  # type: ignore[arg-type]


def _classes(report: ImpactReport) -> dict[str, str]:
    return {i.node: i.classification for i in report.items}


def _risks(report: ImpactReport) -> dict[str, str]:
    return {i.node: i.risk for i in report.items}


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


# -- propagation table -----------------------------------------------------------


def test_every_relation_has_propagation_rules() -> None:
    assert set(PROPAGATION) == set(RELATIONS)
    assert classify(0) == classify(1) == "DIRECT"
    assert classify(2) == "INDIRECT"
    assert classify(3) == "POTENTIAL"


# -- seeding and classification ----------------------------------------------------


def test_code_change_in_auth_service(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile("app/auth/service.py"),))
    classes = _classes(report)
    assert report.seeds == (AUTH_CODE,)
    for node in (
        AUTH_CODE,
        "REQ-AUTH-001",
        "NFR-PERF-001",
        "ARCH-AUTH-SERVICE",
        "API-AUTH-TOKEN",
        "ADR-0001",
        AUTH_TEST,
        LATENCY_TEST,
    ):
        assert classes[node] == "DIRECT", node
    for node in (
        "ARCH-API-GATEWAY",
        GATEWAY_CODE,
        "doc:docs/authentication.md",
        "metric:auth_latency_p95_ms",
    ):
        assert classes[node] == "INDIRECT", node
    # the auth service depends on the user store, not the other way round
    assert "ARCH-USER-STORE" not in classes
    assert USERS_CODE not in classes
    assert report.overall_risk == "CRITICAL"
    assert report.unmapped_files == ()


def test_dependency_change_reaches_dependents(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile("app/users/store.py"),))
    classes = _classes(report)
    assert classes["ARCH-USER-STORE"] == "DIRECT"
    assert classes[AUTH_CODE] == "INDIRECT"  # auth imports the user store
    assert classes["REQ-AUTH-001"] == "POTENTIAL"
    assert report.overall_risk == "HIGH"


def test_spec_change_seeds_from_artifact_file(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile(".sdlc/nfr/NFR-PERF-001.yaml"),))
    classes = _classes(report)
    assert report.seeds == ("NFR-PERF-001",)
    assert classes["REQ-AUTH-001"] == "DIRECT"
    assert classes[LATENCY_TEST] == "DIRECT"
    assert classes[AUTH_CODE] == "DIRECT"


def test_test_change_marks_verified_artifacts(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile("tests/test_auth_latency.py"),))
    classes = _classes(report)
    assert classes["NFR-PERF-001"] == "DIRECT"
    assert classes["REQ-AUTH-001"] == "DIRECT"
    assert classes.get(AUTH_CODE) != "DIRECT"  # exercises does not travel test -> code


def test_seed_ids_and_errors(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, seed_ids=("API-AUTH-TOKEN",))
    assert _classes(report)["ARCH-API-GATEWAY"] == "DIRECT"  # consumers of a contract
    with pytest.raises(ImpactError, match="unknown seed"):
        _analyze(auth_repo, seed_ids=("REQ-NOPE-001",))
    with pytest.raises(ImpactError, match="nothing to analyze"):
        _analyze(auth_repo)


def test_rename_maps_both_paths(auth_repo: SdlcPaths) -> None:
    moved = ChangedFile("lib/service.py", "R", old_path="app/auth/service.py")
    report = _analyze(auth_repo, changed_files=(moved,))
    assert AUTH_CODE in report.seeds
    assert report.unmapped_files == ()  # the old path is still owned


def test_items_are_ordered_and_have_paths(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile("app/auth/service.py"),))
    costs = [i.cost for i in report.items]
    assert costs == sorted(costs)
    gateway = next(i for i in report.items if i.node == "ARCH-API-GATEWAY")
    assert gateway.path[0] == AUTH_CODE
    assert gateway.path[-1] == "ARCH-API-GATEWAY"
    assert len(gateway.path) == 3


def test_analysis_is_deterministic(auth_repo: SdlcPaths) -> None:
    request = {"changed_files": (ChangedFile("app/auth/service.py"), ChangedFile("docs/x.md"))}
    first = _analyze(auth_repo, **request).to_document("CHG-2026-0001", "t")
    assert first == _analyze(auth_repo, **request).to_document("CHG-2026-0001", "t")


# -- risk --------------------------------------------------------------------------


def test_code_area_inherits_owner_criticality(auth_repo: SdlcPaths) -> None:
    risks = _risks(_analyze(auth_repo, changed_files=(ChangedFile("app/auth/service.py"),)))
    assert risks[AUTH_CODE] == "CRITICAL"  # ARCH-AUTH-SERVICE is CRITICAL
    assert risks["REQ-AUTH-001"] == "HIGH"  # its own criticality
    assert risks["ARCH-API-GATEWAY"] == "MEDIUM"  # HIGH, lowered one level (INDIRECT)


def test_docs_are_capped_and_doc_only_change_is_moderate(auth_repo: SdlcPaths) -> None:
    report = _analyze(auth_repo, changed_files=(ChangedFile("docs/authentication.md"),))
    assert _risks(report)["doc:docs/authentication.md"] == "MEDIUM"
    assert report.overall_risk == "MEDIUM"  # INDIRECT items do not drive overall risk


def test_security_nfr_is_at_least_high(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("nfr") / "NFR-PERF-001.yaml"
    _edit(path, "criticality: HIGH", "criticality: LOW")
    _edit(path, "category: performance", "category: security")
    risks = _risks(_analyze(auth_repo, seed_ids=("NFR-PERF-001",)))
    assert risks["NFR-PERF-001"] == "HIGH"


def test_interface_change_is_critical_for_contract_and_high_for_consumers(
    auth_repo: SdlcPaths,
) -> None:
    change = ChangedInterface("app/auth/service.py", "validate_token", "signature_changed")
    report = _analyze(auth_repo, changed_interfaces=(change,))
    risks, classes = _risks(report), _classes(report)
    assert risks["API-AUTH-TOKEN"] == "CRITICAL"
    assert classes["ARCH-API-GATEWAY"] == "DIRECT"
    assert risks["ARCH-API-GATEWAY"] == "HIGH"
    gateway = next(i for i in report.items if i.node == "ARCH-API-GATEWAY")
    assert "consumes API-AUTH-TOKEN" in gateway.reason


def test_interface_change_to_non_contract_symbol_seeds_nothing(auth_repo: SdlcPaths) -> None:
    change = ChangedInterface("app/auth/service.py", "_private_helper", "added")
    report = _analyze(auth_repo, changed_interfaces=(change,))
    assert report.items == ()


def test_deleted_verifying_test_is_high(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("nfr") / "NFR-PERF-001.yaml"
    _edit(path, "criticality: HIGH", "criticality: LOW")
    req = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    _edit(req, "criticality: HIGH", "criticality: LOW")
    report = _analyze(auth_repo, changed_files=(ChangedFile("tests/test_auth_latency.py", "D"),))
    item = next(i for i in report.items if i.node == LATENCY_TEST)
    assert item.risk == "HIGH"
    assert "was deleted" in item.reason
    assert report.overall_risk == "HIGH"


def test_unmapped_material_files(auth_repo: SdlcPaths) -> None:
    report = _analyze(
        auth_repo,
        changed_files=(
            ChangedFile("scripts/migrate.py", "A"),  # material, unowned
            ChangedFile("README.md"),  # not material
            ChangedFile("docs/new-page.md", "A"),  # exempt
        ),
    )
    assert report.unmapped_files == ("scripts/migrate.py",)
    assert report.items == ()
    assert report.overall_risk == "MEDIUM"
    assert "not traceable" in report.risk_reasons[0]


def test_material_rules_follow_config(auth_repo: SdlcPaths) -> None:
    config = load_model(auth_repo).model.config
    assert is_material("app/x.py", config)
    assert not is_material(".sdlc/requirements/REQ-X-001.yaml", config)
    assert not is_material("docs/x.md", config)
    assert is_material("x.go", {"material_paths": ["**/*.go"], "exempt_paths": []})


# -- change request mode & recording -------------------------------------------------


def test_seeds_from_change() -> None:
    change = {
        "affected": {
            "requirements": ["REQ-AUTH-001"],
            "tests": ["tests/test_auth.py::test_valid_token_authenticates"],
            "docs": ["docs/authentication.md"],
        }
    }
    assert seeds_from_change(change).seed_ids == (
        "REQ-AUTH-001",
        AUTH_TEST,
        "doc:docs/authentication.md",
    )


@pytest.fixture
def fresh_change(auth_repo: SdlcPaths) -> tuple[SdlcPaths, str]:
    shutil.rmtree(auth_repo.changes)
    auth_repo.changes.mkdir()
    created = create_change(
        auth_repo,
        NewChange(title="Fix authentication timeout", intent="Reliable sign-in", risk="MEDIUM"),
    )
    return auth_repo, created.id


def _record(paths: SdlcPaths, change_id: str, **kwargs: object) -> object:
    model, graph = _setup(paths)
    report = analyze_impact(
        model, graph, ImpactRequest(changed_files=(ChangedFile("app/auth/service.py"),))
    )
    return record_impact(paths, change_id, report, graph, **kwargs)  # type: ignore[arg-type]


def test_record_writes_valid_impact_and_updates_change(
    fresh_change: tuple[SdlcPaths, str],
) -> None:
    paths, change_id = fresh_change
    result = _record(paths, change_id)
    assert load_model(paths).ok
    impact = load_model(paths).model.changes[change_id].documents["impact"]
    assert SchemaRegistry.builtin().validate("impact", impact) == []
    assert impact["seeds"] == [AUTH_CODE]
    change = read_change(paths, change_id)
    assert change["risk"] == "CRITICAL"
    assert change["state"] == "draft"  # never touched
    affected = change["affected"]
    assert affected["requirements"] == ["REQ-AUTH-001"]
    assert affected["nfrs"] == ["NFR-PERF-001"]
    assert affected["architecture"] == ["ARCH-API-GATEWAY", "ARCH-AUTH-SERVICE"]
    assert "tests/test_auth_latency.py::test_p95_latency_under_budget" in affected["tests"]
    assert "docs/authentication.md" in affected["docs"]
    assert result.added["contracts"] == ["API-AUTH-TOKEN"]  # type: ignore[attr-defined]


def test_record_never_removes_or_lowers(fresh_change: tuple[SdlcPaths, str]) -> None:
    paths, change_id = fresh_change
    change = read_change(paths, change_id)
    change["affected"]["requirements"] = ["REQ-AUTH-001"]
    change["affected"]["docs"] = ["docs/runbook.md"]
    change["risk"] = "CRITICAL"
    write_change(paths, change_id, change)
    model, graph = _setup(paths)
    report = analyze_impact(model, graph, ImpactRequest(changed_files=(ChangedFile("docs/x.md"),)))
    record_impact(paths, change_id, report, graph)
    after = read_change(paths, change_id)
    assert after["risk"] == "CRITICAL"
    assert "docs/runbook.md" in after["affected"]["docs"]
    assert after["affected"]["requirements"] == ["REQ-AUTH-001"]


def test_record_without_update(fresh_change: tuple[SdlcPaths, str]) -> None:
    paths, change_id = fresh_change
    _record(paths, change_id, update_change=False)
    change = read_change(paths, change_id)
    assert change["risk"] == "MEDIUM"
    assert change["affected"]["requirements"] == []
    assert (paths.change_dir(change_id) / "impact.yaml").is_file()


def test_record_refused_for_terminal_change(fresh_change: tuple[SdlcPaths, str]) -> None:
    paths, change_id = fresh_change
    transition_change(paths, change_id, "rejected")
    with pytest.raises(ChangeError, match="impact can no longer change"):
        _record(paths, change_id)


def test_impact_unlocks_planning(fresh_change: tuple[SdlcPaths, str]) -> None:
    paths, change_id = fresh_change
    plan = paths.change_dir(change_id) / "plan.md"
    plan.write_text(
        "## Implementation plan\n\nBound the lookup.\n\n## Verification plan\n\nLatency test.\n",
        encoding="utf-8",
    )
    refused = transition_change(paths, change_id, "planned")
    assert not refused.applied
    assert any("impact analysis is required" in i.message for i in refused.errors)
    _record(paths, change_id)
    assert transition_change(paths, change_id, "planned").applied


# -- CLI ---------------------------------------------------------------------------


def test_cli_change_impact(
    fresh_change: tuple[SdlcPaths, str], capsys: pytest.CaptureFixture[str]
) -> None:
    paths, change_id = fresh_change
    args = [
        "change",
        "impact",
        change_id,
        "--files",
        "app/auth/service.py",
        "--root",
        str(paths.root),
    ]
    assert main([*args, "--json"]) == EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["overall_risk"] == "CRITICAL"
    assert payload["risk"] == {"before": "MEDIUM", "after": "CRITICAL"}
    assert main(args) == EXIT_OK
    out = capsys.readouterr().out
    assert "DIRECT (8)" in out
    assert "wrote .sdlc/changes/" in out


def test_cli_change_impact_from_change_request(
    fresh_change: tuple[SdlcPaths, str], capsys: pytest.CaptureFixture[str]
) -> None:
    paths, change_id = fresh_change
    root = ["--root", str(paths.root)]
    assert main(["change", "impact", change_id, *root]) == EXIT_USAGE  # nothing declared yet
    assert "nothing to analyze" in capsys.readouterr().err
    change = read_change(paths, change_id)
    change["affected"]["requirements"] = ["REQ-AUTH-001"]
    write_change(paths, change_id, change)
    assert main(["change", "impact", change_id, *root, "--json"]) == EXIT_OK
    assert "REQ-AUTH-001" in json.dumps(json.loads(capsys.readouterr().out)["items"])


def test_cli_preview_and_input_validation(
    auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    root = ["--root", str(auth_repo.root)]
    before = (auth_repo.change_dir("CHG-2026-0001") / "impact.yaml").read_bytes()
    assert main(["impact", "--files", "app/auth/service.py", "scripts/x.py", *root]) == EXIT_OK
    out = capsys.readouterr().out
    assert "Impact preview (overall risk: CRITICAL)" in out
    assert "UNMAPPED material files (1)" in out
    assert (auth_repo.change_dir("CHG-2026-0001") / "impact.yaml").read_bytes() == before
    assert main(["impact", "--renamed", "nocolon", *root]) == EXIT_USAGE
    assert main(["impact", "--seed", "REQ-NOPE-001", *root]) == EXIT_USAGE
    assert (
        main(["change", "impact", "CHG-2026-0404", "--seed", "REQ-AUTH-001", *root]) == EXIT_USAGE
    )
