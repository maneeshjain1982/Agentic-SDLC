"""Load and validate the SDLC model from ``.sdlc/``.

Checks performed (all deterministic):

1. every document parses as YAML and is a mapping;
2. every document validates against its kind's schema;
3. artifact file names equal their IDs; change directory names equal change IDs;
4. IDs are unique across the model;
5. every cross-reference points at an existing artifact of the expected kind;
6. repository schemas are compared with the harness built-ins (schema drift).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from sdlc_harness.model.artifacts import (
    ARTIFACT_KINDS,
    CHANGE_DOCUMENTS,
    CHANGE_PLAN_FILE,
    Artifact,
    ChangePackage,
    Issue,
    LoadResult,
    SdlcModel,
    Severity,
    kind_for_id,
)
from sdlc_harness.model.schema import (
    BUILTIN_SCHEMA_DIR,
    SchemaDefinitionError,
    SchemaRegistry,
    load_schema_documents,
)
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.yamlio import YamlError, load_yaml_file

CHANGE_ID_PATTERN = re.compile(r"^CHG-\d{4}-\d{4}$")

#: Fields holding references to other artifacts, per kind: field -> expected kind
#: (``None`` = any artifact kind).
REFERENCE_FIELDS: Mapping[str, Mapping[str, str | None]] = {
    "requirement": {"nfrs": "nfr", "components": "component", "contracts": "contract"},
    "nfr": {"applies_to": "component"},
    "component": {"owns_apis": "contract", "allowed_dependencies": "component"},
    "contract": {"owner_component": "component", "consumers": "component"},
    "adr": {"affects": None, "supersedes": "adr"},
}
CHANGE_AFFECTED_FIELDS: Mapping[str, str] = {
    "requirements": "requirement",
    "nfrs": "nfr",
    "architecture": "component",
    "contracts": "contract",
    "adrs": "adr",
}


class _Collector:
    def __init__(self, paths: SdlcPaths) -> None:
        self.paths = paths
        self.issues: list[Issue] = []

    def add(self, severity: Severity, where: Path | str, message: str) -> None:
        location = self.paths.relative(where) if isinstance(where, Path) else where
        self.issues.append(Issue(severity, location, message))


def resolve_registry(paths: SdlcPaths) -> tuple[SchemaRegistry, list[Issue]]:
    """Built-in schemas overlaid with the repository's own ``.sdlc/schemas``.

    Differences between the two are reported as warnings: the repository copy
    wins (it is the source of truth for that repository) but the divergence is
    made explicit rather than silent.
    """
    issues: list[Issue] = []
    builtin = load_schema_documents(BUILTIN_SCHEMA_DIR)
    documents: dict[str, dict[str, Any]] = dict(builtin)
    if paths.schemas.is_dir():
        repo_docs = load_schema_documents(paths.schemas)
        for name in sorted(builtin):
            location = paths.relative(paths.schemas / f"{name}.schema.yaml")
            if name not in repo_docs:
                issues.append(Issue("warning", location, "schema missing; using harness built-in"))
            elif repo_docs[name] != builtin[name]:
                issues.append(
                    Issue("warning", location, "schema differs from the harness built-in version")
                )
        documents.update(repo_docs)
    return SchemaRegistry(documents), issues


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def _load_document(
    path: Path, schema: str, registry: SchemaRegistry, out: _Collector
) -> dict[str, Any] | None:
    """Parse and validate one document. Returns the mapping (even if invalid) or None."""
    try:
        data = load_yaml_file(path)
    except YamlError as exc:
        out.add("error", path, exc.message)
        return None
    if not isinstance(data, dict):
        out.add("error", path, f"document must be a mapping, got {type(data).__name__}")
        return None
    for error in registry.validate(schema, data):
        out.add("error", path, str(error))
    return data


def _load_artifacts(
    paths: SdlcPaths, registry: SchemaRegistry, out: _Collector
) -> dict[str, Artifact]:
    artifacts: dict[str, Artifact] = {}
    for kind in ARTIFACT_KINDS:
        directory = paths.artifact_dir(kind)
        if not directory.is_dir():
            continue
        for stray in sorted(directory.glob("*.yml")):
            out.add("warning", stray, "ignored: SDLC artifacts must use the .yaml extension")
        for path in sorted(directory.glob("*.yaml")):
            data = _load_document(path, kind, registry, out)
            if data is None or not isinstance(data.get("id"), str):
                continue
            artifact_id: str = data["id"]
            if path.stem != artifact_id:
                out.add("error", path, f"file name must match id {artifact_id!r}")
            if artifact_id in artifacts:
                other = paths.relative(artifacts[artifact_id].path)
                out.add("error", path, f"duplicate id {artifact_id!r} (also defined in {other})")
                continue
            artifacts[artifact_id] = Artifact(kind=kind, id=artifact_id, path=path, data=data)
    return artifacts


def _load_changes(
    paths: SdlcPaths, registry: SchemaRegistry, out: _Collector
) -> dict[str, ChangePackage]:
    changes: dict[str, ChangePackage] = {}
    if not paths.changes.is_dir():
        return changes
    known_files = {*CHANGE_DOCUMENTS.values(), CHANGE_PLAN_FILE, ".gitkeep"}
    for directory in sorted(p for p in paths.changes.iterdir() if p.is_dir()):
        change_id = directory.name
        if not CHANGE_ID_PATTERN.match(change_id):
            out.add("error", directory, "change directory name must be a change ID (CHG-YYYY-NNNN)")
            continue
        documents: dict[str, dict[str, Any]] = {}
        for kind, filename in CHANGE_DOCUMENTS.items():
            path = directory / filename
            if not path.is_file():
                if kind == "change":
                    out.add("error", path, "change package has no change.yaml")
                continue
            data = _load_document(path, kind, registry, out)
            if data is None:
                continue
            id_field = "id" if kind == "change" else "change_id"
            if data.get(id_field) != change_id:
                out.add("error", path, f"{id_field} must equal the directory name {change_id!r}")
            documents[kind] = data
        for extra in sorted(p for p in directory.iterdir() if p.name not in known_files):
            out.add("warning", extra, "unexpected file in change package")
        changes[change_id] = ChangePackage(id=change_id, directory=directory, documents=documents)
    return changes


def _check_reference(
    source: Path,
    field: str,
    target: str,
    expected_kind: str | None,
    artifacts: Mapping[str, Artifact],
    out: _Collector,
) -> None:
    found = artifacts.get(target)
    if found is None:
        out.add("error", source, f"{field}: reference to unknown artifact {target!r}")
    elif expected_kind is not None and found.kind != expected_kind:
        out.add("error", source, f"{field}: {target!r} is a {found.kind}, expected {expected_kind}")


def _check_references(
    artifacts: Mapping[str, Artifact],
    changes: Mapping[str, ChangePackage],
    out: _Collector,
) -> None:
    for artifact in artifacts.values():
        data = artifact.data
        for field, expected in REFERENCE_FIELDS.get(artifact.kind, {}).items():
            for target in _as_list(data.get(field)):
                _check_reference(artifact.path, field, target, expected, artifacts, out)
        for link in data.get("links") or []:
            if isinstance(link, dict) and isinstance(link.get("target"), str):
                _check_reference(artifact.path, "links", link["target"], None, artifacts, out)
        if artifact.kind == "adr":
            for constraint in data.get("constraints") or []:
                if isinstance(constraint, dict) and isinstance(constraint.get("owner"), str):
                    _check_reference(
                        artifact.path,
                        "constraints.owner",
                        constraint["owner"],
                        "component",
                        artifacts,
                        out,
                    )
    for change in changes.values():
        change_doc = change.change
        if change_doc is None:
            continue
        affected = change_doc.get("affected")
        if not isinstance(affected, dict):
            continue
        source = change.directory / CHANGE_DOCUMENTS["change"]
        for field, expected in CHANGE_AFFECTED_FIELDS.items():
            for target in _as_list(affected.get(field)):
                _check_reference(source, f"affected.{field}", target, expected, artifacts, out)


def _check_id_prefixes(artifacts: Iterable[Artifact], out: _Collector) -> None:
    for artifact in artifacts:
        implied = kind_for_id(artifact.id)
        if implied != artifact.kind:
            out.add(
                "error", artifact.path, f"id prefix implies {implied}, found in {artifact.kind}"
            )


def load_model(paths: SdlcPaths, registry: SchemaRegistry | None = None) -> LoadResult:
    """Load every artifact and change package under ``paths.sdlc`` and validate them."""
    out = _Collector(paths)
    if not paths.sdlc.is_dir():
        out.add("error", paths.sdlc, "no .sdlc directory (run `sdlc init`)")
        return LoadResult(SdlcModel(root=paths.root), tuple(out.issues))

    if registry is None:
        try:
            registry, schema_issues = resolve_registry(paths)
        except SchemaDefinitionError as exc:
            out.add("error", paths.schemas, f"invalid schema: {exc}")
            return LoadResult(SdlcModel(root=paths.root), tuple(out.issues))
        out.issues.extend(schema_issues)

    config: dict[str, Any] = {}
    if paths.config.is_file():
        config = _load_document(paths.config, "config", registry, out) or {}
    else:
        out.add("error", paths.config, "missing harness configuration (run `sdlc init`)")

    artifacts = _load_artifacts(paths, registry, out)
    _check_id_prefixes(artifacts.values(), out)
    changes = _load_changes(paths, registry, out)
    _check_references(artifacts, changes, out)

    model = SdlcModel(root=paths.root, artifacts=artifacts, changes=changes, config=config)
    return LoadResult(model, tuple(out.issues))
