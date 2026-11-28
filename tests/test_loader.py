"""Loading the SDLC model from a repository and its integrity checks."""

from __future__ import annotations

import shutil
from pathlib import Path

from sdlc_harness.model import kind_for_id, load_model
from sdlc_harness.paths import SdlcPaths


def _messages(paths: SdlcPaths) -> list[str]:
    return [str(i) for i in load_model(paths).issues]


def test_fixture_repository_loads_cleanly(auth_repo: SdlcPaths) -> None:
    result = load_model(auth_repo)
    assert result.issues == ()
    model = result.model
    assert [a.id for a in model.of_kind("component")] == [
        "ARCH-API-GATEWAY",
        "ARCH-AUTH-SERVICE",
        "ARCH-USER-STORE",
    ]
    assert model.get("REQ-AUTH-001") is not None
    assert model.get("REQ-AUTH-001").title == "Fast user authentication"  # type: ignore[union-attr]
    change = model.changes["CHG-2026-0001"]
    assert set(change.documents) == {"change", "impact", "verification", "reconciliation"}
    assert change.has_plan
    assert model.config["base_branch"] == "main"


def test_dates_stay_strings(auth_repo: SdlcPaths) -> None:
    adr = load_model(auth_repo).model.get("ADR-0001")
    assert adr is not None
    assert adr.data["date"] == "2026-01-15"


def test_missing_sdlc_directory(tmp_path: Path) -> None:
    result = load_model(SdlcPaths(tmp_path))
    assert not result.ok
    assert "run `sdlc init`" in result.errors[0].message


def test_schema_violation_is_reported_with_location(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("nfr") / "NFR-PERF-001.yaml"
    path.write_text(path.read_text().replace("category: performance", "category: speed"))
    messages = _messages(auth_repo)
    assert any(
        m.startswith("ERROR .sdlc/nfr/NFR-PERF-001.yaml: $.category: 'speed'") for m in messages
    )


def test_invalid_yaml(auth_repo: SdlcPaths) -> None:
    (auth_repo.artifact_dir("requirement") / "REQ-BAD-001.yaml").write_text("id: [unclosed\n")
    assert any("invalid YAML" in m for m in _messages(auth_repo))


def test_non_mapping_document(auth_repo: SdlcPaths) -> None:
    (auth_repo.artifact_dir("requirement") / "REQ-BAD-001.yaml").write_text("- a\n- b\n")
    assert any("document must be a mapping" in m for m in _messages(auth_repo))


def test_file_name_must_match_id(auth_repo: SdlcPaths) -> None:
    directory = auth_repo.artifact_dir("requirement")
    (directory / "REQ-AUTH-001.yaml").rename(directory / "REQ-AUTH-999.yaml")
    assert any("file name must match id 'REQ-AUTH-001'" in m for m in _messages(auth_repo))


def test_duplicate_ids(auth_repo: SdlcPaths) -> None:
    directory = auth_repo.artifact_dir("requirement")
    shutil.copy(directory / "REQ-AUTH-001.yaml", directory / "REQ-AUTH-002.yaml")
    messages = _messages(auth_repo)
    assert any("duplicate id 'REQ-AUTH-001'" in m for m in messages)


def test_artifact_in_wrong_directory(auth_repo: SdlcPaths) -> None:
    source = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    shutil.move(source, auth_repo.artifact_dir("nfr") / "REQ-AUTH-001.yaml")
    assert not load_model(auth_repo).ok  # fails the nfr schema (id pattern, kind const)


def test_dangling_reference(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    path.write_text(path.read_text().replace("nfrs: [NFR-PERF-001]", "nfrs: [NFR-PERF-404]"))
    assert any("unknown artifact 'NFR-PERF-404'" in m for m in _messages(auth_repo))


def test_reference_of_wrong_kind(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("adr") / "ADR-0001.yaml"
    path.write_text(path.read_text().replace("owner: ARCH-AUTH-SERVICE", "owner: ARCH-NOPE"))
    assert any("constraints.owner" in m and "ARCH-NOPE" in m for m in _messages(auth_repo))


def test_adr_affects_any_kind_but_must_exist(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("adr") / "ADR-0001.yaml"
    text = path.read_text().replace("API-AUTH-TOKEN]", "API-AUTH-TOKEN, REQ-AUTH-001, REQ-X-1]")
    path.write_text(text)
    messages = _messages(auth_repo)
    assert any("affects: reference to unknown artifact 'REQ-X-1'" in m for m in messages)
    assert not any("REQ-AUTH-001" in m for m in messages)


def test_change_affected_references_checked(auth_repo: SdlcPaths) -> None:
    path = auth_repo.change_dir("CHG-2026-0001") / "change.yaml"
    path.write_text(path.read_text().replace("adrs: [ADR-0001]", "adrs: [ADR-0099]"))
    assert any("affected.adrs" in m and "ADR-0099" in m for m in _messages(auth_repo))


def test_change_directory_rules(auth_repo: SdlcPaths) -> None:
    (auth_repo.changes / "not-a-change").mkdir()
    (auth_repo.changes / "CHG-2026-0002").mkdir()
    (auth_repo.change_dir("CHG-2026-0001") / "notes.txt").write_text("x")
    messages = _messages(auth_repo)
    assert any("must be a change ID" in m for m in messages)
    assert any(
        "CHG-2026-0002/change.yaml: change package has no change.yaml" in m for m in messages
    )
    assert any("WARNING" in m and "unexpected file" in m for m in messages)


def test_change_document_id_must_match_directory(auth_repo: SdlcPaths) -> None:
    path = auth_repo.change_dir("CHG-2026-0001") / "impact.yaml"
    path.write_text(
        path.read_text().replace("change_id: CHG-2026-0001", "change_id: CHG-2026-0007")
    )
    assert any("change_id must equal the directory name" in m for m in _messages(auth_repo))


def test_missing_config(auth_repo: SdlcPaths) -> None:
    auth_repo.config.unlink()
    assert any("missing harness configuration" in m for m in _messages(auth_repo))


def test_repository_schema_divergence_is_a_warning(auth_repo: SdlcPaths) -> None:
    auth_repo.schemas.mkdir()
    builtin = Path(__file__).parent.parent / "sdlc_harness" / "schemas"
    for schema in builtin.glob("*.schema.yaml"):
        shutil.copy(schema, auth_repo.schemas / schema.name)
    nfr = auth_repo.schemas / "nfr.schema.yaml"
    nfr.write_text(nfr.read_text().replace("cost, observability", "cost, speed, observability"))
    (auth_repo.schemas / "drift.schema.yaml").unlink()
    result = load_model(auth_repo)
    assert result.ok
    warnings = [str(w) for w in result.warnings]
    assert any("nfr.schema.yaml" in w and "differs" in w for w in warnings)
    assert any("drift.schema.yaml" in w and "missing" in w for w in warnings)


def test_invalid_repository_schema_is_an_error(auth_repo: SdlcPaths) -> None:
    auth_repo.schemas.mkdir()
    (auth_repo.schemas / "nfr.schema.yaml").write_text("$id: nfr\nformat: date\n")
    result = load_model(auth_repo)
    assert not result.ok
    assert "unsupported keyword" in result.errors[0].message


def test_kind_for_id() -> None:
    assert kind_for_id("REQ-AUTH-001") == "requirement"
    assert kind_for_id("ARCH-AUTH-SERVICE") == "component"
    assert kind_for_id("CHG-2026-0001") == "change"
    assert kind_for_id("FOO-1") is None
