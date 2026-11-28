"""Locations of the SDLC model inside a repository."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SDLC_DIR = ".sdlc"

ARTIFACT_DIRECTORIES: dict[str, str] = {
    "requirement": "requirements",
    "nfr": "nfr",
    "component": "architecture",
    "contract": "contracts",
    "adr": "decisions",
}


@dataclass(frozen=True)
class SdlcPaths:
    """All well-known paths for one repository root."""

    root: Path

    @property
    def sdlc(self) -> Path:
        return self.root / SDLC_DIR

    @property
    def config(self) -> Path:
        return self.sdlc / "config.yaml"

    @property
    def schemas(self) -> Path:
        return self.sdlc / "schemas"

    @property
    def changes(self) -> Path:
        return self.sdlc / "changes"

    @property
    def graph(self) -> Path:
        return self.sdlc / "graph"

    def artifact_dir(self, kind: str) -> Path:
        return self.sdlc / ARTIFACT_DIRECTORIES[kind]

    def change_dir(self, change_id: str) -> Path:
        return self.changes / change_id

    def relative(self, path: Path) -> str:
        """Repository-relative POSIX path (falls back to the path as given)."""
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    @classmethod
    def discover(cls, start: Path) -> SdlcPaths | None:
        """Walk up from ``start`` to the first directory containing ``.sdlc/``."""
        current = start.resolve()
        for candidate in (current, *current.parents):
            if (candidate / SDLC_DIR).is_dir():
                return cls(candidate)
        return None
