"""Mapping repository paths onto graph nodes.

This is the bridge from "files changed" to "lifecycle artifacts affected":

- code nodes match by glob (``app/auth/**/*.py``);
- test nodes match by their file (``tests/test_auth.py``);
- doc nodes match by path;
- artifact nodes match by their own YAML file (a spec edit is a change too).

Glob syntax: ``*`` (any chars except ``/``), ``?`` (one char except ``/``),
``**`` (any chars including ``/``), ``**/`` (zero or more directories).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache

from sdlc_harness.graph.model import SdlcGraph


@lru_cache(maxsize=1024)
def glob_regex(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            out.append(".*")
            index += 2
        elif pattern[index] == "*":
            out.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(pattern[index]))
            index += 1
    return re.compile("^" + "".join(out) + "$")


def glob_match(pattern: str, path: str) -> bool:
    return glob_regex(pattern).match(path) is not None


def match_any(patterns: Iterable[str], path: str) -> bool:
    return any(glob_match(p, path) for p in patterns)


@dataclass(frozen=True)
class Match:
    node: str
    reason: str


@dataclass(frozen=True)
class FileMapping:
    path: str
    matches: tuple[Match, ...]

    @property
    def nodes(self) -> list[str]:
        return [m.node for m in self.matches]


class FileMapper:
    """Answers "which graph nodes does this path belong to?"."""

    def __init__(self, graph: SdlcGraph) -> None:
        self._code = [(n.id, str(n.attrs.get("glob", ""))) for n in graph.of_kind("code")]
        self._by_path: dict[str, list[Match]] = {}
        for node in graph.nodes:
            if node.kind == "test":
                self._add(str(node.attrs.get("file", "")), Match(node.id, "test file"))
            elif node.kind == "doc":
                self._add(str(node.attrs.get("path", "")), Match(node.id, "documentation file"))
            elif "path" in node.attrs and node.kind not in ("code", "metric"):
                self._add(str(node.attrs["path"]), Match(node.id, f"{node.kind} definition"))

    def _add(self, path: str, match: Match) -> None:
        if path:
            self._by_path.setdefault(path, []).append(match)

    def map(self, path: str) -> FileMapping:
        path = path.replace("\\", "/").removeprefix("./")
        matches = [
            Match(node, f"matches {glob}") for node, glob in self._code if glob_match(glob, path)
        ]
        matches.extend(self._by_path.get(path, []))
        return FileMapping(path, tuple(matches))

    def map_all(self, paths: Iterable[str]) -> tuple[list[FileMapping], list[str]]:
        """(mappings for paths that matched, paths that no node claims)."""
        mapped: list[FileMapping] = []
        unmapped: list[str] = []
        for path in paths:
            mapping = self.map(path)
            (mapped.append(mapping) if mapping.matches else unmapped.append(mapping.path))
        return mapped, unmapped
