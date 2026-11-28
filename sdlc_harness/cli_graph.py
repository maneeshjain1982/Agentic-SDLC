"""``sdlc graph ...`` commands."""

from __future__ import annotations

import argparse
import json
from typing import Any

from sdlc_harness.cli_support import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    add_root_argument,
    fail,
    require_paths,
)
from sdlc_harness.graph import FileMapper, SdlcGraph, check_traceability
from sdlc_harness.graph.store import build_for, graph_path, is_current, to_mermaid, write_graph
from sdlc_harness.model.loader import load_model
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.workspace import FilesystemWorkspace


def _load_graph(args: argparse.Namespace) -> tuple[SdlcPaths, SdlcGraph] | int:
    """Build the graph from a valid model, or return an exit code."""
    paths = require_paths(args)
    if paths is None:
        return EXIT_USAGE
    result = load_model(paths)
    if not result.ok:
        for issue in result.errors:
            print(issue)
        fail("the SDLC model has errors; fix them (sdlc validate) before building the graph")
        return EXIT_FAILED
    return paths, build_for(result.model)


def _cmd_build(args: argparse.Namespace) -> int:
    loaded = _load_graph(args)
    if isinstance(loaded, int):
        return loaded
    paths, graph = loaded
    location = paths.relative(graph_path(paths))
    stats = ", ".join(f"{n} {kind}" for kind, n in graph.stats().items()) or "empty"
    if args.check:
        if is_current(paths, graph):
            print(f"OK: {location} is up to date ({graph.fingerprint()})")
            return EXIT_OK
        print(f"STALE: {location} does not match the model; run `sdlc graph build`")
        return EXIT_FAILED
    write_graph(paths, graph)
    print(f"wrote {location}: {stats}; {len(graph.edges)} edges")
    print(f"fingerprint {graph.fingerprint()}")
    return EXIT_OK


def _edge_rows(graph: SdlcGraph, node_id: str) -> list[dict[str, Any]]:
    rows = [
        {"direction": "out", "rel": e.rel, "node": e.target, "derived": e.derived}
        for e in graph.outgoing(node_id)
    ]
    rows += [
        {"direction": "in", "rel": e.rel, "node": e.source, "derived": e.derived}
        for e in graph.incoming(node_id)
    ]
    return rows


def _cmd_show(args: argparse.Namespace) -> int:
    loaded = _load_graph(args)
    if isinstance(loaded, int):
        return loaded
    _, graph = loaded
    node = graph.node(args.node)
    if node is None:
        fail(f"no graph node {args.node!r}")
        return EXIT_USAGE
    rows = _edge_rows(graph, node.id)
    if args.json:
        print(json.dumps({**node.to_dict(), "edges": rows}, indent=2))
        return EXIT_OK
    print(f"{node.id} ({node.kind}) {node.label}")
    for key, value in sorted(node.attrs.items()):
        print(f"  {key}: {value}")
    for row in rows:
        arrow = f"-{row['rel']}->" if row["direction"] == "out" else f"<-{row['rel']}-"
        print(f"  {arrow} {row['node']}{'  (derived)' if row['derived'] else ''}")
    return EXIT_OK


def _cmd_map(args: argparse.Namespace) -> int:
    loaded = _load_graph(args)
    if isinstance(loaded, int):
        return loaded
    _, graph = loaded
    mapper = FileMapper(graph)
    mapped, unmapped = mapper.map_all(args.files)
    if args.json:
        payload = {
            "mapped": {
                m.path: [{"node": x.node, "reason": x.reason} for x in m.matches] for m in mapped
            },
            "unmapped": unmapped,
        }
        print(json.dumps(payload, indent=2))
        return EXIT_OK
    for mapping in mapped:
        print(mapping.path)
        for match in mapping.matches:
            print(f"  -> {match.node}  ({match.reason})")
    for path in unmapped:
        print(f"{path}\n  -> UNMAPPED (no lifecycle artifact claims this file)")
    return EXIT_OK


def _cmd_lint(args: argparse.Namespace) -> int:
    loaded = _load_graph(args)
    if isinstance(loaded, int):
        return loaded
    paths, graph = loaded
    model = load_model(paths).model
    issues = check_traceability(model, graph, FilesystemWorkspace(paths.root))
    errors = [i for i in issues if i.severity == "error"]
    failed = bool(errors) or (args.strict and bool(issues))
    if args.json:
        payload = {
            "ok": not failed,
            "issues": [
                {
                    "severity": i.severity,
                    "code": i.code,
                    "location": i.location,
                    "message": i.message,
                }
                for i in issues
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        for issue in issues:
            print(issue)
        status = "FAIL" if failed else "OK"
        print(f"{status}: {len(errors)} error(s), {len(issues) - len(errors)} warning(s)")
    return EXIT_FAILED if failed else EXIT_OK


def _cmd_export(args: argparse.Namespace) -> int:
    loaded = _load_graph(args)
    if isinstance(loaded, int):
        return loaded
    _, graph = loaded
    if args.format == "mermaid":
        print(to_mermaid(graph, include_observed=not args.declared_only), end="")
    else:
        print(json.dumps(graph.to_dict(), indent=2))
    return EXIT_OK


def register(commands: Any) -> None:
    graph = commands.add_parser("graph", help="build and query the SDLC graph")
    sub = graph.add_subparsers(dest="graph_command", required=True, metavar="<subcommand>")

    build = sub.add_parser("build", help="build .sdlc/graph/sdlc-graph.yaml")
    build.add_argument("--check", action="store_true", help="fail if the stored graph is stale")
    add_root_argument(build)
    build.set_defaults(handler=_cmd_build)

    show = sub.add_parser("show", help="show a node and its edges")
    show.add_argument("node", help="node ID, e.g. REQ-AUTH-001 or code:app/auth/**/*.py")
    show.add_argument("--json", action="store_true")
    add_root_argument(show)
    show.set_defaults(handler=_cmd_show)

    map_ = sub.add_parser("map", help="map repository files to graph nodes")
    map_.add_argument("files", nargs="+")
    map_.add_argument("--json", action="store_true")
    add_root_argument(map_)
    map_.set_defaults(handler=_cmd_map)

    lint = sub.add_parser("lint", help="check traceability (deterministic)")
    lint.add_argument("--strict", action="store_true", help="treat warnings as failures")
    lint.add_argument("--json", action="store_true")
    add_root_argument(lint)
    lint.set_defaults(handler=_cmd_lint)

    export = sub.add_parser("export", help="print the graph as mermaid or json")
    export.add_argument("--format", choices=("mermaid", "json"), default="mermaid")
    export.add_argument("--declared-only", action="store_true", help="omit observed import edges")
    add_root_argument(export)
    export.set_defaults(handler=_cmd_export)
