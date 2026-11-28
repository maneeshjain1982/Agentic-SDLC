"""What an impact analysis starts from.

An :class:`ImpactRequest` can be built from a change request (seed artifact IDs),
an explicit list of changed files, or - in Phase 9 - a git diff. The analyzer
does not care which: every source produces the same request.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

FileStatus = Literal["A", "M", "D", "R"]
InterfaceChange = Literal["added", "removed", "signature_changed"]


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: FileStatus = "M"
    old_path: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", normalise(self.path))
        if self.old_path is not None:
            object.__setattr__(self, "old_path", normalise(self.old_path))

    def to_dict(self) -> dict[str, str]:
        data = {"path": self.path, "status": self.status}
        if self.old_path:
            data["old_path"] = self.old_path
        return data


@dataclass(frozen=True)
class ChangedInterface:
    file: str
    symbol: str
    change: InterfaceChange
    before: str | None = None
    after: str | None = None

    def to_dict(self) -> dict[str, str]:
        data = {"file": normalise(self.file), "symbol": self.symbol, "change": self.change}
        if self.before is not None:
            data["before"] = self.before
        if self.after is not None:
            data["after"] = self.after
        return data


@dataclass(frozen=True)
class ImpactRequest:
    changed_files: tuple[ChangedFile, ...] = ()
    changed_interfaces: tuple[ChangedInterface, ...] = ()
    seed_ids: tuple[str, ...] = ()
    git_base: str | None = None
    git_head: str | None = None
    notes: tuple[str, ...] = field(default=())

    @property
    def is_empty(self) -> bool:
        return not (self.changed_files or self.changed_interfaces or self.seed_ids)


def normalise(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")
