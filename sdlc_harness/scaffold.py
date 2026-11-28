"""``sdlc init``: create the ``.sdlc/`` model skeleton in a repository.

Idempotent: existing files are never overwritten unless ``force`` is set, so
running init on a populated repository cannot destroy lifecycle artifacts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from sdlc_harness.model.schema import BUILTIN_SCHEMA_DIR, SCHEMA_SUFFIX
from sdlc_harness.paths import ARTIFACT_DIRECTORIES, SdlcPaths

DEFAULT_CONFIG = """\
# SDLC harness configuration. Validated against .sdlc/schemas/config.schema.yaml.
version: 1

# Branch that git diffs are computed against.
base_branch: main

# Files whose modification is a material change and requires a change package.
material_paths:
  - "**/*.py"

# Never material (takes precedence over material_paths).
exempt_paths:
  - ".sdlc/**"
  - "docs/**"
  - "**/*.md"

# Changes at or above this risk need a recorded human approval in change.yaml.
approval_required_at: HIGH
"""


@dataclass
class InitReport:
    created: list[Path] = field(default_factory=list)
    overwritten: list[Path] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)


def _write(path: Path, content: bytes, force: bool, report: InitReport) -> None:
    if path.exists():
        if not force or path.read_bytes() == content:
            report.kept.append(path)
            return
        report.overwritten.append(path)
    else:
        report.created.append(path)
    path.write_bytes(content)


def init_repository(root: Path, *, force: bool = False) -> InitReport:
    paths = SdlcPaths(root)
    report = InitReport()
    directories = [
        *(paths.artifact_dir(kind) for kind in ARTIFACT_DIRECTORIES),
        paths.changes,
        paths.graph,
    ]
    for directory in [paths.sdlc, paths.schemas, *directories]:
        if not directory.is_dir():
            directory.mkdir(parents=True)
            report.created.append(directory)
    for directory in directories:
        if not any(directory.iterdir()):
            _write(directory / ".gitkeep", b"", force=False, report=report)

    _write(paths.config, DEFAULT_CONFIG.encode("utf-8"), force, report)
    for schema in sorted(BUILTIN_SCHEMA_DIR.glob(f"*{SCHEMA_SUFFIX}")):
        _write(paths.schemas / schema.name, schema.read_bytes(), force, report)
    return report
