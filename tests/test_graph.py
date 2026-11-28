"""SDLC graph: construction, glob mapping, traceability checks, persistence, CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sdlc_harness.cli import EXIT_FAILED, EXIT_OK, EXIT_USAGE, main
from sdlc_harness.graph import (
    FileMapper,
    GraphError,
    Node,
    SdlcGraph,
    build_graph,
    check_traceability,
    glob_match,
)
from sdlc_harness.graph.store import is_current, read_graph, to_mermaid, write_graph
from sdlc_harness.model import load_model
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.pyast import defined_symbols, defined_tests, imported_modules, resolve_module
from sdlc_harness.workspace import FilesystemWorkspace

from .conftest import AUTH_REPO

AUTH_CODE = "code:app/auth/**/*.py"
GATEWAY_CODE = "code:app/gateway/**/*.py"
USERS_CODE = "code:app/users/**/*.py"
LATENCY_TEST = "test:tests/test_auth_latency.py::test_p95_latency_under_budget"
AUTH_TEST = "test:tests/test_auth.py::test_valid_token_authenticates"


def _graph(paths: SdlcPaths) -> SdlcGraph:
    result = load_model(paths)
    assert result.ok, [str(i) for i in result.errors]
    return build_graph(result.model, FilesystemWorkspace(paths.root))


def _codes(paths: SdlcPaths) -> list[str]:
    model = load_model(paths).model
    graph = build_graph(model, FilesystemWorkspace(paths.root))
    return [
        f"{i.severity}:{i.code}"
        for i in check_traceability(model, graph, FilesystemWorkspace(paths.root))
    ]


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new), encoding="utf-8")


# -- globs and python analysis -------------------------------------------------


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("app/auth/**/*.py", "app/auth/service.py", True),
        ("app/auth/**/*.py", "app/auth/deep/nested/x.py", True),
        ("app/auth/**/*.py", "app/authx/service.py", False),
        ("app/auth/**/*.py", "app/auth/service.pyc", False),
        ("app/*.py", "app/x.py", True),
        ("app/*.py", "app/sub/x.py", False),
        ("**/*.md", "README.md", True),
        ("**/*.md", "docs/a/b.md", True),
        ("docs/**", "docs/a/b.md", True),
        ("file?.txt", "file1.txt", True),
        ("file?.txt", "file12.txt", False),
        ("a.b/c", "aXb/c", False),  # dots are literal
    ],
)
def test_glob_match(pattern: str, path: str, expected: bool) -> None:
    assert glob_match(pattern, path) is expected


def test_python_analysis() -> None:
    source = (
        "import os\nfrom app.auth import service\nfrom .rel import x\n"
        "def test_a(): pass\nasync def test_b(): pass\ndef helper(): pass\n"
        "class TestGroup:\n    def test_c(self): pass\n    def helper(self): pass\n"
        "class Other:\n    def test_d(self): pass\n"
    )
    assert imported_modules(source) == {"os", "app.auth", "app.auth.service"}
    assert defined_tests(source) == {"test_a", "test_b", "TestGroup::test_c"}
    assert {"helper", "TestGroup", "TestGroup.helper", "Other.test_d"} <= defined_symbols(source)
    assert imported_modules("def broken(:") == set()
    files = {"app/auth/service.py", "app/auth/__init__.py"}
    assert resolve_module("app.auth.service", files) == ["app/auth/service.py"]
    assert resolve_module("app.auth", files) == ["app/auth/__init__.py"]
    assert resolve_module("os", files) == []


# -- graph model ---------------------------------------------------------------


def test_graph_model_rules() -> None:
    graph = SdlcGraph()
    graph.add_node(Node("REQ-A-001", "requirement", "a"))
    graph.add_node(Node("ARCH-A", "component", "a"))
    with pytest.raises(GraphError, match="unknown node kind"):
        graph.add_node(Node("X", "spaceship", "x"))
    with pytest.raises(GraphError, match="is a requirement"):
        graph.add_node(Node("REQ-A-001", "nfr", "a"))
    with pytest.raises(GraphError, match="unknown relation"):
        graph.add_edge("REQ-A-001", "ARCH-A", "likes")
    with pytest.raises(GraphError, match="unknown node 'ARCH-B'"):
        graph.add_edge("REQ-A-001", "ARCH-B", "implemented_by")
    graph.add_edge("REQ-A-001", "ARCH-A", "implemented_by", derived=True)
    edge = graph.add_edge("REQ-A-001", "ARCH-A", "implemented_by")  # explicit replaces derived
    assert not edge.derived
    assert graph.add_edge("REQ-A-001", "ARCH-A", "implemented_by", derived=True) is edge
    assert len(graph.edges) == 1
    assert graph.neighbors("ARCH-A") == ["REQ-A-001"]
    assert graph.sources("ARCH-A", "implemented_by") == ["REQ-A-001"]


def test_serialisation_round_trip(auth_repo: SdlcPaths) -> None:
    graph = _graph(auth_repo)
    clone = SdlcGraph.from_dict(graph.to_dict())
    assert clone.to_dict() == graph.to_dict()
    assert clone.fingerprint() == graph.fingerprint()


# -- construction from the auth scenario -------------------------------------------


def test_auth_graph_nodes(auth_repo: SdlcPaths) -> None:
    graph = _graph(auth_repo)
    assert graph.stats() == {
        "requirement": 1,
        "nfr": 1,
        "component": 3,
        "contract": 1,
        "adr": 1,
        "test": 2,
        "code": 3,
        "doc": 2,
        "metric": 1,
    }
    auth = graph.node(AUTH_CODE)
    assert auth is not None
    assert auth.attrs["files"] == ["app/auth/__init__.py", "app/auth/service.py"]
    assert auth.attrs["owners"] == ["ARCH-AUTH-SERVICE"]


@pytest.mark.parametrize(
    ("source", "rel", "target", "derived"),
    [
        # Requirement -> Architecture / NFR / API / Code / Test
        ("REQ-AUTH-001", "implemented_by", "ARCH-AUTH-SERVICE", False),
        ("REQ-AUTH-001", "constrained_by", "NFR-PERF-001", False),
        ("REQ-AUTH-001", "specifies", "API-AUTH-TOKEN", False),
        ("REQ-AUTH-001", "implemented_in", AUTH_CODE, True),
        ("REQ-AUTH-001", "verified_by", LATENCY_TEST, False),
        # Architecture -> Component / API / Code (ADR via incoming governs)
        ("ARCH-API-GATEWAY", "depends_on", "ARCH-AUTH-SERVICE", False),
        ("ARCH-AUTH-SERVICE", "owns", "API-AUTH-TOKEN", False),
        ("ARCH-AUTH-SERVICE", "implemented_in", AUTH_CODE, False),
        # NFR -> Component / Code / Test / Runtime evidence
        ("NFR-PERF-001", "applies_to", "ARCH-AUTH-SERVICE", False),
        ("NFR-PERF-001", "implemented_in", AUTH_CODE, True),
        ("NFR-PERF-001", "checks", AUTH_CODE, False),
        ("NFR-PERF-001", "verified_by", LATENCY_TEST, False),
        ("NFR-PERF-001", "measured_by", "metric:auth_latency_p95_ms", False),
        # API -> Code / Tests / Consumers
        ("API-AUTH-TOKEN", "implemented_in", AUTH_CODE, True),
        ("API-AUTH-TOKEN", "verified_by", AUTH_TEST, False),
        ("API-AUTH-TOKEN", "consumed_by", "ARCH-API-GATEWAY", False),
        # ADR -> Architecture / Code
        ("ADR-0001", "governs", "ARCH-AUTH-SERVICE", False),
        ("ADR-0001", "constrains", GATEWAY_CODE, True),
        # Test -> Code, Code -> Code (observed)
        (AUTH_TEST, "exercises", AUTH_CODE, True),
        (GATEWAY_CODE, "imports", AUTH_CODE, True),
        (AUTH_CODE, "imports", USERS_CODE, True),
        # Docs
        ("REQ-AUTH-001", "documented_in", "doc:docs/authentication.md", False),
    ],
)
def test_auth_graph_edges(
    auth_repo: SdlcPaths, source: str, rel: str, target: str, derived: bool
) -> None:
    graph = _graph(auth_repo)
    matches = [e for e in graph.outgoing(source, [rel]) if e.target == target]
    assert matches, f"missing {source} -{rel}-> {target}"
    assert matches[0].derived is derived


def test_test_to_requirement_is_queryable_in_reverse(auth_repo: SdlcPaths) -> None:
    graph = _graph(auth_repo)
    assert graph.sources(LATENCY_TEST, "verified_by") == ["NFR-PERF-001", "REQ-AUTH-001"]


def test_links_become_edges(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    path.write_text(
        path.read_text(encoding="utf-8") + "links:\n  - {rel: relates_to, target: ADR-0001}\n",
        encoding="utf-8",
    )
    edges = _graph(auth_repo).outgoing("REQ-AUTH-001", ["relates_to"])
    assert [(e.target, e.origin) for e in edges] == [("ADR-0001", "REQ-AUTH-001")]


def test_build_is_deterministic(auth_repo: SdlcPaths) -> None:
    assert _graph(auth_repo).to_dict() == _graph(auth_repo).to_dict()


# -- file mapping --------------------------------------------------------------


def test_file_mapper(auth_repo: SdlcPaths) -> None:
    mapper = FileMapper(_graph(auth_repo))
    assert mapper.map("app/auth/service.py").nodes == [AUTH_CODE]
    assert mapper.map(".\\app\\gateway\\router.py").nodes == [GATEWAY_CODE]
    assert mapper.map("tests/test_auth.py").nodes == [AUTH_TEST]
    assert mapper.map("docs/authentication.md").nodes == ["doc:docs/authentication.md"]
    assert mapper.map(".sdlc/nfr/NFR-PERF-001.yaml").nodes == ["NFR-PERF-001"]
    mapped, unmapped = mapper.map_all(["app/auth/service.py", "README.md", "setup.cfg"])
    assert [m.path for m in mapped] == ["app/auth/service.py"]
    assert unmapped == ["README.md", "setup.cfg"]


# -- traceability ----------------------------------------------------------------


def test_fixture_is_fully_traceable(auth_repo: SdlcPaths) -> None:
    assert _codes(auth_repo) == []


def test_requirement_without_implementation_or_tests(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    _edit(path, "components: [ARCH-AUTH-SERVICE]\n", "")
    text = path.read_text(encoding="utf-8")
    start = text.index("verified_by:")
    end = text.index("documented_in:")
    path.write_text(text[:start] + text[end:], encoding="utf-8")
    codes = _codes(auth_repo)
    assert "error:TRACE-REQ-NO-IMPL" in codes
    assert "warning:TRACE-REQ-NO-TEST" in codes


def test_draft_requirement_gaps_are_warnings(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml"
    _edit(path, "components: [ARCH-AUTH-SERVICE]\n", "")
    _edit(path, "status: approved", "status: draft")
    assert "warning:TRACE-REQ-NO-IMPL" in _codes(auth_repo)


def test_nfr_without_test_evidence(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("nfr") / "NFR-PERF-001.yaml"
    _edit(path, "verified_by: [tests/test_auth_latency.py::test_p95_latency_under_budget]\n", "")
    _edit(path, "metric: auth_latency_p95_ms\n", "")
    codes = _codes(auth_repo)
    assert "error:TRACE-NFR-NO-TEST" in codes
    assert "warning:TRACE-NFR-NO-METRIC" in codes


def test_missing_test_file_and_function(auth_repo: SdlcPaths) -> None:
    (auth_repo.root / "tests" / "test_auth_latency.py").unlink()
    _edit(
        auth_repo.root / "tests" / "test_auth.py",
        "def test_valid_token_authenticates",
        "def test_renamed",
    )
    codes = _codes(auth_repo)
    assert "error:TRACE-TEST-NO-FILE" in codes
    assert "error:TRACE-TEST-NO-FUNC" in codes


def test_empty_and_overlapping_code_areas(auth_repo: SdlcPaths) -> None:
    store = auth_repo.artifact_dir("component") / "ARCH-USER-STORE.yaml"
    _edit(
        store, 'code: ["app/users/**/*.py"]', 'code: ["app/users/**/*.py", "app/auth/service.py"]'
    )
    gateway = auth_repo.artifact_dir("component") / "ARCH-API-GATEWAY.yaml"
    _edit(gateway, 'code: ["app/gateway/**/*.py"]', 'code: ["app/gw/**/*.py"]')
    codes = _codes(auth_repo)
    assert "warning:TRACE-CODE-OVERLAP" in codes
    assert "warning:TRACE-CODE-EMPTY" in codes


def test_missing_documentation(auth_repo: SdlcPaths) -> None:
    (auth_repo.root / "docs" / "authentication.md").unlink()
    assert "warning:TRACE-DOC-MISSING" in _codes(auth_repo)


def test_api_ownership_disagreement(auth_repo: SdlcPaths) -> None:
    path = auth_repo.artifact_dir("contract") / "API-AUTH-TOKEN.yaml"
    _edit(path, "owner_component: ARCH-AUTH-SERVICE", "owner_component: ARCH-USER-STORE")
    assert "error:TRACE-API-OWNER" in _codes(auth_repo)
    _edit(path, "owner_component: ARCH-USER-STORE", "owner_component: ARCH-AUTH-SERVICE")
    component = auth_repo.artifact_dir("component") / "ARCH-AUTH-SERVICE.yaml"
    _edit(component, "owns_apis: [API-AUTH-TOKEN]\n", "")
    assert "warning:TRACE-API-OWNER" in _codes(auth_repo)


# -- persistence -------------------------------------------------------------------


def test_write_read_and_staleness(auth_repo: SdlcPaths) -> None:
    graph = _graph(auth_repo)
    path = write_graph(auth_repo, graph)
    assert path.read_text(encoding="utf-8").startswith("# GENERATED")
    assert b"\r" not in path.read_bytes()
    stored = read_graph(auth_repo)
    assert stored is not None
    assert stored.fingerprint() == graph.fingerprint()
    assert is_current(auth_repo, graph)
    (auth_repo.root / "app" / "auth" / "cache.py").write_text("X = 1\n", encoding="utf-8")
    assert not is_current(auth_repo, _graph(auth_repo))  # new file joins a code area


def test_committed_fixture_graph_is_current() -> None:
    paths = SdlcPaths(AUTH_REPO)
    assert is_current(paths, _graph(paths)), "run: sdlc graph build --root tests/fixtures/auth_repo"


def test_mermaid_export(auth_repo: SdlcPaths) -> None:
    text = to_mermaid(_graph(auth_repo))
    assert text.startswith("flowchart LR\n")
    assert "|implemented_by|" in text
    assert "-.->|exercises|" in text
    assert "|exercises|" not in to_mermaid(_graph(auth_repo), include_observed=False)


# -- CLI ---------------------------------------------------------------------------


def test_cli_build_and_check(auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]) -> None:
    root = str(auth_repo.root)
    (auth_repo.graph / "sdlc-graph.yaml").unlink()
    assert main(["graph", "build", "--check", "--root", root]) == EXIT_FAILED
    assert main(["graph", "build", "--root", root]) == EXIT_OK
    assert main(["graph", "build", "--check", "--root", root]) == EXIT_OK
    assert "33 edges" in capsys.readouterr().out


def test_cli_refuses_invalid_model(
    auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]
) -> None:
    (auth_repo.artifact_dir("requirement") / "REQ-AUTH-001.yaml").write_text("id: REQ-AUTH-001\n")
    assert main(["graph", "build", "--root", str(auth_repo.root)]) == EXIT_FAILED
    assert "fix them" in capsys.readouterr().err


def test_cli_show_map_lint_export(auth_repo: SdlcPaths, capsys: pytest.CaptureFixture[str]) -> None:
    root = str(auth_repo.root)
    assert main(["graph", "show", "REQ-AUTH-001", "--root", root, "--json"]) == EXIT_OK
    shown = json.loads(capsys.readouterr().out)
    assert {
        "direction": "out",
        "rel": "implemented_by",
        "node": "ARCH-AUTH-SERVICE",
        "derived": False,
    } in shown["edges"]
    assert main(["graph", "show", "REQ-NOPE-001", "--root", root]) == EXIT_USAGE
    capsys.readouterr()

    assert main(["graph", "map", "app/auth/service.py", "README.md", "--root", root, "--json"]) == 0
    mapped = json.loads(capsys.readouterr().out)
    assert mapped["unmapped"] == ["README.md"]
    assert mapped["mapped"]["app/auth/service.py"][0]["node"] == AUTH_CODE

    assert main(["graph", "lint", "--root", root, "--strict"]) == EXIT_OK
    assert "OK: 0 error(s), 0 warning(s)" in capsys.readouterr().out
    (auth_repo.root / "tests" / "test_auth_latency.py").unlink()
    assert main(["graph", "lint", "--root", root, "--json"]) == EXIT_FAILED
    linted = json.loads(capsys.readouterr().out)
    assert linted["ok"] is False
    assert linted["issues"][0]["code"] == "TRACE-TEST-NO-FILE"

    assert main(["graph", "export", "--root", root, "--format", "json"]) == EXIT_OK
    assert json.loads(capsys.readouterr().out)["kind"] == "graph"
