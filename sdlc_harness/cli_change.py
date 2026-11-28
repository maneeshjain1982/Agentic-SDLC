"""``sdlc change ...`` commands."""

from __future__ import annotations

import argparse
import json
from typing import Any

from sdlc_harness import cli_impact
from sdlc_harness.changes import (
    STATES,
    ChangeError,
    NewChange,
    create_change,
    record_approval,
    transition_change,
    validate_change,
)
from sdlc_harness.changes.package import SOURCE_TYPES
from sdlc_harness.changes.validation import latest_approval
from sdlc_harness.cli_support import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    add_root_argument,
    fail,
    require_paths,
)
from sdlc_harness.model.levels import LEVELS
from sdlc_harness.model.loader import load_model
from sdlc_harness.paths import SdlcPaths


def _issue_dicts(issues: list[Any]) -> list[dict[str, str]]:
    return [{"severity": i.severity, "location": i.location, "message": i.message} for i in issues]


def _cmd_create(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    request = NewChange(
        title=args.title,
        intent=args.intent,
        description=args.description,
        source_type=args.source,
        source_reference=args.ref,
        risk=args.risk,
        created_by=args.by,
    )
    try:
        created = create_change(paths, request)
    except ChangeError as exc:
        fail(str(exc))
        return EXIT_USAGE
    directory = paths.relative(paths.change_dir(created.id))
    if args.json:
        print(json.dumps({"id": created.id, "path": directory, "warnings": created.warnings}))
    else:
        print(f"created {created.id} ({directory})")
        print(f"  state: draft   risk: {created.data['risk']} (provisional until impact analysis)")
        for warning in created.warnings:
            print(f"  warning: {warning}")
        print("next: analyze impact (impact.yaml), then complete plan.md")
    return EXIT_OK


def _cmd_list(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    model = load_model(paths).model
    rows = []
    for change_id, package in sorted(model.changes.items()):
        change = package.change or {}
        rows.append(
            {
                "id": change_id,
                "state": change.get("state", "?"),
                "risk": change.get("risk", "?"),
                "title": change.get("title", ""),
            }
        )
    if args.state:
        rows = [r for r in rows if r["state"] == args.state]
    if args.json:
        print(json.dumps(rows, indent=2))
    elif not rows:
        print("no change packages")
    else:
        for row in rows:
            print(f"{row['id']}  {row['state']:<11} {row['risk']:<8} {row['title']}")
    return EXIT_OK


def _cmd_show(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    result = load_model(paths)
    package = result.model.changes.get(args.change_id)
    if package is None or package.change is None:
        fail(f"no such change package: {args.change_id}")
        return EXIT_USAGE
    change = package.change
    issues = validate_change(result.model, args.change_id, load_issues=result.issues)
    documents = {
        name: name in package.documents for name in ("impact", "verification", "reconciliation")
    }
    documents["plan"] = package.has_plan
    reconciliation = package.documents.get("reconciliation") or {}
    summary = {
        "id": args.change_id,
        "title": change.get("title"),
        "state": change.get("state"),
        "risk": change.get("risk"),
        "intent": change.get("intent"),
        "source": change.get("source"),
        "affected": change.get("affected", {}),
        "approval": latest_approval(change),
        "documents": documents,
        "reconciliation": reconciliation.get("result"),
        "issues": _issue_dicts(issues),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
        return EXIT_OK
    print(f"{args.change_id}: {change.get('title')}")
    print(f"  state: {change.get('state')}   risk: {change.get('risk')}")
    print(f"  intent: {change.get('intent')}")
    affected = change.get("affected") or {}
    for key in ("requirements", "nfrs", "architecture", "contracts", "adrs", "tests", "docs"):
        values = affected.get(key) or []
        print(f"  {key + ':':<14}{', '.join(values) if values else '-'}")
    approval = summary["approval"]
    print(
        "  approval:     "
        + (f"{approval['decision']} by {approval['by']} ({approval['role']})" if approval else "-")
    )
    present = [name for name, ok in documents.items() if ok]
    print(f"  documents:    {', '.join(present) if present else '-'}")
    print(f"  reconciliation: {summary['reconciliation'] or 'not run'}")
    for issue in issues:
        print(f"  {issue}")
    return EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    result = load_model(paths)
    ids = [args.change_id] if args.change_id else sorted(result.model.changes)
    failed = False
    report: dict[str, list[dict[str, str]]] = {}
    for change_id in ids:
        issues = validate_change(result.model, change_id, load_issues=result.issues)
        report[change_id] = _issue_dicts(issues)
        if any(i.severity == "error" for i in issues) or (args.strict and issues):
            failed = True
        if not args.json:
            status = "FAIL" if any(i.severity == "error" for i in issues) else "OK"
            print(f"{status}: {change_id}")
            for issue in issues:
                print(f"  {issue}")
    if args.json:
        print(json.dumps({"ok": not failed, "changes": report}, indent=2))
    elif not ids:
        print("no change packages")
    return EXIT_FAILED if failed else EXIT_OK


def _cmd_transition(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    try:
        result = transition_change(paths, args.change_id, args.state, by=args.by, note=args.note)
    except ChangeError as exc:
        fail(str(exc))
        return EXIT_USAGE
    if result.applied:
        print(f"{result.change_id}: {result.source} -> {result.target}")
    else:
        print(f"REFUSED: {result.change_id} cannot enter '{result.target}':")
    for issue in result.issues:
        print(f"  {issue}")
    return EXIT_OK if result.applied else EXIT_FAILED


def _cmd_approve(args: argparse.Namespace) -> int:
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    decision = "rejected" if args.reject else "approved"
    try:
        approval = record_approval(
            paths,
            args.change_id,
            by=args.by,
            role=args.role,
            decision=decision,
            scope=args.scope,
            note=args.note,
        )
    except ChangeError as exc:
        fail(str(exc))
        return EXIT_USAGE
    print(f"{args.change_id}: {approval['decision']} by {approval['by']} ({approval['role']})")
    return EXIT_OK


def _change_id(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("change_id", metavar="CHANGE-ID")


def register(commands: Any) -> None:
    """Attach the ``change`` command group to the top-level subparsers."""
    change = commands.add_parser("change", help="create and manage change packages")
    sub = change.add_subparsers(dest="change_command", required=True, metavar="<subcommand>")

    create = sub.add_parser("create", help="create a change package (state: draft)")
    create.add_argument("title")
    create.add_argument("--intent", help="business intent: why this change matters")
    create.add_argument("--description")
    create.add_argument("--source", choices=SOURCE_TYPES, default="other")
    create.add_argument("--ref", help="external reference, e.g. an incident or ticket ID")
    create.add_argument("--risk", choices=LEVELS, default="MEDIUM", help="provisional risk")
    create.add_argument("--by", help="author (default: current OS user)")
    create.add_argument("--json", action="store_true")
    add_root_argument(create)
    create.set_defaults(handler=_cmd_create)

    list_ = sub.add_parser("list", help="list change packages")
    list_.add_argument("--state", choices=STATES)
    list_.add_argument("--json", action="store_true")
    add_root_argument(list_)
    list_.set_defaults(handler=_cmd_list)

    show = sub.add_parser("show", help="summarise one change package")
    _change_id(show)
    show.add_argument("--json", action="store_true")
    add_root_argument(show)
    show.set_defaults(handler=_cmd_show)

    validate = sub.add_parser("validate", help="check change packages against state rules")
    validate.add_argument("change_id", metavar="CHANGE-ID", nargs="?")
    validate.add_argument("--strict", action="store_true", help="treat warnings as failures")
    validate.add_argument("--json", action="store_true")
    add_root_argument(validate)
    validate.set_defaults(handler=_cmd_validate)

    transition = sub.add_parser("transition", help="move a change to a new lifecycle state")
    _change_id(transition)
    transition.add_argument("state", choices=STATES)
    transition.add_argument("--by")
    transition.add_argument("--note")
    add_root_argument(transition)
    transition.set_defaults(handler=_cmd_transition)

    approve = sub.add_parser(
        "approve", help="record a HUMAN approval decision (agents must never run this)"
    )
    _change_id(approve)
    approve.add_argument("--by", required=True, help="name of the approving human")
    approve.add_argument("--role", required=True, help="e.g. architecture, security, product")
    approve.add_argument("--reject", action="store_true", help="record a rejection instead")
    approve.add_argument("--scope")
    approve.add_argument("--note")
    add_root_argument(approve)
    approve.set_defaults(handler=_cmd_approve)

    cli_impact.register_change_subcommand(sub)


__all__ = ["SdlcPaths", "register"]
