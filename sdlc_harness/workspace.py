"""Read-only view of the repository's files.

Engines depend on the :class:`Workspace` protocol rather than the filesystem so a
git-backed implementation (Phase 9: files at a given revision) or a remote one
(MCP) can be substituted without changing them.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

EXCLUDED_DIRECTORIES = frozenset(
    {
        ".git",
        ".hg",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
        "build",
        "dist",
    }
)


class Workspace(Protocol):
    @property
    def root(self) -> Path: ...

    def files(self) -> tuple[str, ...]:
        """All repository-relative POSIX paths, sorted."""
        ...

    def exists(self, path: str) -> bool: ...

    def read_text(self, path: str) -> str | None:
        """File contents, or None if the file is absent or unreadable."""
        ...


class FilesystemWorkspace:
    """The working tree on disk."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._files: tuple[str, ...] | None = None

    @property
    def root(self) -> Path:
        return self._root

    def files(self) -> tuple[str, ...]:
        if self._files is None:
            found: list[str] = []
            for directory, subdirs, filenames in os.walk(self._root):
                subdirs[:] = sorted(
                    d
                    for d in subdirs
                    if d not in EXCLUDED_DIRECTORIES and not d.endswith(".egg-info")
                )
                base = Path(directory).relative_to(self._root)
                found.extend((base / name).as_posix() for name in filenames)
            self._files = tuple(sorted(found))
        return self._files

    def exists(self, path: str) -> bool:
        return (self._root / path).is_file()

    def read_text(self, path: str) -> str | None:
        try:
            return (self._root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
