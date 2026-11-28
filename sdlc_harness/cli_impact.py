"""``sdlc change impact`` (records into a change package) and ``sdlc impact`` (preview)."""

from __future__ import annotations

import argparse
import json
from typing import Any

from sdlc_harness.changes import ChangeError, read_change
from sdlc_harness.cli_support import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    add_root_argument,
    fail,
    require_paths,
)
from sdlc_harness.graph.store import build_for
from sdlc_harness.impact import (
    ChangedFile,
    ImpactError,
    ImpactReport,
    ImpactRequest,
    analyze_impact,
    record_impact,
    seeds_from_change,
)
from sdlc_harness.model.loader import load_model


def _request_from_args(args: argparse.Namespace) -> ImpactRequest:
    files = [ChangedFile(p, "M") for p in args.files]
    files += [ChangedFile(p, "A") for p in args.added]
    files += [ChangedFile(p, "D") for p in args.deleted]
    for spec in args.renamed:
        old, sep, new = spec.partition(":")
        if not sep or not old or not new:
            raise ImpactError(f"--renamed expects OLD:NEW, got {spec!r}")
        files.append(ChangedFile(new, "R", old_path=old))
    return ImpactRequest(changed_files=tuple(files), seed_ids=tuple(args.seed))


def _print_report(title: str, report: ImpactReport) -> None:
    print(f"{title} (overall risk: {report.overall_risk})")
    print(f"  seeds: {', '.join(report.seeds) or '-'}")
    for classification in ("DIRECT", "INDIRECT", "POTENTIAL"):
        items = report.by_classification(classification)
        if not items:
            continue
        print(f"  {classification} ({len(items)})")
        for item in items:
            print(f"    {item.risk:<8} {item.node_kind:<11} {item.node}")
            print(f"             {item.reason}")
    if report.unmapped_files:
        print(f"  UNMAPPED material files ({len(report.unmapped_files)}) - traceability gap:")
        for path in report.unmapped_files:
            print(f"    {path}")
    for reason in report.risk_reasons:
        print(f"  risk: {reason}")


def _analyze(args: argparse.Namespace, change: dict[str, Any] | None) -> tuple[Any, Any, Any] | int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    result = load_model(paths)
    if not result.ok:
        for issue in result.errors:
            print(issue)
        fail("the SDLC model has errors; fix them (sdlc validate) before analysing impact")
        return EXIT_FAILED
    graph = build_for(result.model)
    try:
        request = _request_from_args(args)
        if request.is_empty and change is not None:
            request = seeds_from_change(change)
        report = analyze_impact(result.model, graph, request)
    except ImpactError as exc:
        fail(str(exc))
        return EXIT_USAGE
    return paths, graph, report


def _cmd_preview(args: argparse.Namespace) -> int:
    analysed = _analyze(args, None)
    if isinstance(analysed, int):
        return analysed
    _, _, report = analysed
    if args.json:
        print(json.dumps(report.to_document("CHG-0000-0000", "preview"), indent=2))
    else:
        _print_report("Impact preview", report)
    return EXIT_OK


def _cmd_change_impact(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    try:
        change = read_change(paths, args.change_id)
    except ChangeError as exc:
        fail(str(exc))
        return EXIT_USAGE
    analysed = _analyze(args, change)
    if isinstance(analysed, int):
        return analysed
    _, graph, report = analysed
    try:
        recorded = record_impact(
            paths, args.change_id, report, graph, update_change=not args.no_update
        )
    except ChangeError as exc:
        fail(str(exc))
        return EXIT_USAGE
    if args.json:
        payload = {
            "impact": recorded.impact_path,
            "overall_risk": report.overall_risk,
            "added_to_affected": recorded.added,
            "risk": {"before": recorded.risk_before, "after": recorded.risk_after},
            "items": [i.to_dict() for i in report.items],
            "unmapped_files": list(report.unmapped_files),
        }
        print(json.dumps(payload, indent=2))
        return EXIT_OK
    _print_report(f"Impact of {args.change_id}", report)
    print(f"wrote {recorded.impact_path}")
    for key, values in sorted(recorded.added.items()):
        print(f"change.yaml affected.{key} += {', '.join(values)}")
    if recorded.risk_after != recorded.risk_before:
        print(f"change.yaml risk raised {recorded.risk_before} -> {recorded.risk_after}")
    return EXIT_OK


def _add_input_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--files", nargs="+", default=[], metavar="PATH", help="modified files")
    parser.add_argument("--added", nargs="+", default=[], metavar="PATH")
    parser.add_argument("--deleted", nargs="+", default=[], metavar="PATH")
    parser.add_argument("--renamed", nargs="+", default=[], metavar="OLD:NEW")
    parser.add_argument(
        "--seed", nargs="+", default=[], metavar="ID", help="graph node IDs named by the request"
    )
    parser.add_argument("--json", action="store_true")
    add_root_argument(parser)


def register_change_subcommand(sub: Any) -> None:
    impact = sub.add_parser(
        "impact",
        help="analyze impact and record impact.yaml (inputs default to change.yaml affected)",
    )
    impact.add_argument("change_id", metavar="CHANGE-ID")
    impact.add_argument(
        "--no-update", action="store_true", help="do not add findings to change.yaml"
    )
    _add_input_arguments(impact)
    impact.set_defaults(handler=_cmd_change_impact)


def register(commands: Any) -> None:
    preview = commands.add_parser("impact", help="preview impact of files/IDs without recording")
    _add_input_arguments(preview)
    preview.set_defaults(handler=_cmd_preview)
