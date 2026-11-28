"""Command-line interface: ``sdlc <command>`` / ``python -m sdlc_harness <command>``.

Exit codes: 0 = success, 1 = the model has errors (or warnings with --strict),
2 = usage / environment problem.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from sdlc_harness import __version__, cli_change, cli_graph, cli_impact
from sdlc_harness.cli_support import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    add_root_argument,
    require_paths,
)
from sdlc_harness.model.loader import load_model
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.scaffold import init_repository

__all__ = ["EXIT_FAILED", "EXIT_OK", "EXIT_USAGE", "build_parser", "main"]


def _cmd_init(args: argparse.Namespace) -> int:
    root: Path = args.path.resolve()
    if not root.is_dir():
        print(f"error: {root} is not a directory", file=sys.stderr)
        return EXIT_USAGE
    report = init_repository(root, force=args.force)
    paths = SdlcPaths(root)
    for label, items in (("created", report.created), ("overwritten", report.overwritten)):
        for item in items:
            print(f"{label:11} {paths.relative(item)}")
    print(
        f"initialised {paths.relative(paths.sdlc)}: {len(report.created)} created, "
        f"{len(report.overwritten)} overwritten, {len(report.kept)} kept"
    )
    return EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    result = load_model(paths)
    counts = Counter(a.kind for a in result.model.artifacts.values())
    failed = bool(result.errors) or (args.strict and bool(result.warnings))

    if args.json:
        payload = {
            "ok": not failed,
            "artifacts": dict(sorted(counts.items())),
            "changes": len(result.model.changes),
            "issues": [
                {"severity": i.severity, "location": i.location, "message": i.message}
                for i in result.issues
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        for issue in result.issues:
            print(issue)
        summary = ", ".join(f"{n} {kind}" for kind, n in sorted(counts.items())) or "no artifacts"
        print(
            f"{'FAIL' if failed else 'OK'}: {summary}; {len(result.model.changes)} change(s); "
            f"{len(result.errors)} error(s), {len(result.warnings)} warning(s)"
        )
    return EXIT_FAILED if failed else EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sdlc", description="AI-native SDLC synchronization harness"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    init = commands.add_parser("init", help="create the .sdlc/ model skeleton")
    init.add_argument("path", nargs="?", type=Path, default=Path.cwd(), help="repository root")
    init.add_argument("--force", action="store_true", help="overwrite config and schemas")
    init.set_defaults(handler=_cmd_init)

    validate = commands.add_parser("validate", help="validate all SDLC artifacts")
    add_root_argument(validate)
    validate.add_argument("--json", action="store_true", help="machine-readable output")
    validate.add_argument("--strict", action="store_true", help="treat warnings as failures")
    validate.set_defaults(handler=_cmd_validate)

    cli_change.register(commands)
    cli_graph.register(commands)
    cli_impact.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler = args.handler
    code: int = handler(args)
    return code
