"""In-memory representation of the SDLC model.

Artifacts are kept as validated mappings rather than one dataclass per kind:
the YAML schemas are the single definition of each kind's structure, and the
engines (graph, impact, reconciliation) read the fields they need.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

ARTIFACT_KINDS: tuple[str, ...] = ("requirement", "nfr", "component", "contract", "adr")

ID_PREFIXES: Mapping[str, str] = {
    "REQ": "requirement",
    "NFR": "nfr",
    "ARCH": "component",
    "API": "contract",
    "ADR": "adr",
    "CHG": "change",
}

CHANGE_DOCUMENTS: Mapping[str, str] = {
    "change": "change.yaml",
    "impact": "impact.yaml",
    "verification": "verification.yaml",
    "reconciliation": "reconciliation.yaml",
}
CHANGE_PLAN_FILE = "plan.md"


def kind_for_id(artifact_id: str) -> str | None:
    """Return the artifact kind implied by an ID prefix (``REQ-...`` -> requirement)."""
    prefix = artifact_id.split("-", 1)[0]
    return ID_PREFIXES.get(prefix)


@dataclass(frozen=True)
class Artifact:
    kind: str
    id: str
    path: Path
    data: Mapping[str, Any]

    @property
    def title(self) -> str:
        return str(self.data.get("title", ""))


@dataclass(frozen=True)
class ChangePackage:
    id: str
    directory: Path
    documents: Mapping[str, Mapping[str, Any]]

    @property
    def change(self) -> Mapping[str, Any] | None:
        return self.documents.get("change")

    @property
    def plan_path(self) -> Path:
        return self.directory / CHANGE_PLAN_FILE

    @property
    def has_plan(self) -> bool:
        return self.plan_path.is_file()


@dataclass(frozen=True)
class SdlcModel:
    root: Path
    artifacts: Mapping[str, Artifact] = field(default_factory=dict)
    changes: Mapping[str, ChangePackage] = field(default_factory=dict)
    config: Mapping[str, Any] = field(default_factory=dict)

    def get(self, artifact_id: str) -> Artifact | None:
        return self.artifacts.get(artifact_id)

    def of_kind(self, kind: str) -> list[Artifact]:
        return sorted((a for a in self.artifacts.values() if a.kind == kind), key=lambda a: a.id)


Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class Issue:
    """A problem found while loading the model."""

    severity: Severity
    location: str
    message: str
    code: str = ""

    def __str__(self) -> str:
        tag = f" [{self.code}]" if self.code else ""
        return f"{self.severity.upper()}{tag} {self.location}: {self.message}"


@dataclass(frozen=True)
class LoadResult:
    model: SdlcModel
    issues: tuple[Issue, ...]

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors
