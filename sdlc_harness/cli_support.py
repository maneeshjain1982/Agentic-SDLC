"""Helpers shared by CLI command modules."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sdlc_harness.paths import SdlcPaths

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


def add_root_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root", type=Path, default=None, help="repository root (default: discovered from cwd)"
    )


def resolve_paths(root: Path | None) -> SdlcPaths | None:
    if root is not None:
        return SdlcPaths(root.resolve())
    return SdlcPaths.discover(Path.cwd())


def require_paths(args: argparse.Namespace) -> SdlcPaths | None:
    """Resolve the repository or print the standard error (caller returns EXIT_USAGE)."""
    paths = resolve_paths(args.root)
    if paths is None:
        fail("not inside an SDLC repository (run `sdlc init`)")
    return paths


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
