"""Build the SDLC graph from the model and the repository.

Declared edges come from artifact fields; derived edges are inferred through
components; observed edges come from static analysis of Python imports.

==========================  =====================================  ==========
edge                        source of truth                        kind
==========================  =====================================  ==========
REQ -implemented_by-> ARCH  requirement.components                 declared
REQ -constrained_by-> NFR   requirement.nfrs                       declared
REQ -specifies-> API        requirement.contracts                  declared
REQ -implemented_in-> code  code of requirement.components         derived
X -verified_by-> test       *.verified_by                          declared
X -documented_in-> doc      *.documented_in                        declared
ARCH -implemented_in-> code component.code                         declared
ARCH -owns-> API            component.owns_apis / owner_component  declared
ARCH -depends_on-> ARCH     component.allowed_dependencies         declared
NFR -applies_to-> ARCH      nfr.applies_to                         declared
NFR -implemented_in-> code  code of nfr.applies_to                 derived
NFR -checks-> code          nfr.code_rules[].paths                 declared
NFR -measured_by-> metric   nfr.metric                             declared
API -implemented_in-> code  code of contract.owner_component       derived
API -consumed_by-> ARCH     contract.consumers                     declared
ADR -governs-> X            adr.affects                            declared
ADR -constrains-> code      adr.constraints[].paths                declared
ADR -constrains-> code      code of components the ADR governs     derived
ADR -supersedes-> ADR       adr.supersedes                         declared
X -<rel>-> Y                *.links                                declared
test -exercises-> code      imports in the test file               observed
code -imports-> code        imports between code areas             observed
==========================  =====================================  ==========
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sdlc_harness.graph.codemap import glob_match
from sdlc_harness.graph.model import Node, SdlcGraph
from sdlc_harness.model.artifacts import Artifact, SdlcModel
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.pyast import imported_modules, resolve_module
from sdlc_harness.workspace import Workspace


def code_id(glob: str) -> str:
    return f"code:{glob}"


def test_id(ref: str) -> str:
    return f"test:{ref}"


def doc_id(path: str) -> str:
    return f"doc:{path}"


def metric_id(name: str) -> str:
    return f"metric:{name}"


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


class _Builder:
    def __init__(self, model: SdlcModel, workspace: Workspace) -> None:
        self.model = model
        self.workspace = workspace
        self.files = workspace.files()
        self.file_set = set(self.files)
        self.paths = SdlcPaths(model.root)
        self.graph = SdlcGraph()

    # -- nodes ---------------------------------------------------------------

    def artifact_nodes(self) -> None:
        for artifact in sorted(self.model.artifacts.values(), key=lambda a: a.id):
            data = artifact.data
            attrs: dict[str, Any] = {"path": self.paths.relative(artifact.path)}
            for key in ("status", "criticality", "version"):
                if key in data:
                    attrs[key] = data[key]
            if artifact.kind == "component":
                attrs["layer"] = data.get("layer")
            self.graph.add_node(Node(artifact.id, artifact.kind, artifact.title, attrs))

    def code_node(self, glob: str, owner: str | None = None) -> str:
        node_id = code_id(glob)
        if node_id not in self.graph:
            matched = [f for f in self.files if glob_match(glob, f)]
            self.graph.add_node(
                Node(node_id, "code", glob, {"glob": glob, "owners": [], "files": matched})
            )
        node = self.graph.node(node_id)
        assert node is not None
        owners: list[str] = node.attrs["owners"]
        if owner and owner not in owners:
            owners.append(owner)
            owners.sort()
        return node_id

    def test_node(self, ref: str) -> str:
        node_id = test_id(ref)
        file, _, name = ref.partition("::")
        attrs = {"file": file, "name": name} if name else {"file": file}
        self.graph.add_node(Node(node_id, "test", ref, attrs))
        return node_id

    def doc_node(self, path: str) -> str:
        node_id = doc_id(path)
        self.graph.add_node(Node(node_id, "doc", path, {"path": path}))
        return node_id

    def metric_node(self, name: str) -> str:
        node_id = metric_id(name)
        self.graph.add_node(Node(node_id, "metric", name, {"metric": name}))
        return node_id

    # -- edges ---------------------------------------------------------------

    def edge(
        self, source: str, target: str, rel: str, *, derived: bool = False, origin: str = ""
    ) -> None:
        if target in self.graph:  # dangling references are reported by the loader
            self.graph.add_edge(source, target, rel, derived=derived, origin=origin)

    def component_code(self, component_id: str) -> list[str]:
        return (
            self.graph.targets(component_id, "implemented_in") if component_id in self.graph else []
        )

    def common_edges(self, artifact: Artifact) -> None:
        data = artifact.data
        for ref in _strings(data.get("verified_by")):
            self.edge(artifact.id, self.test_node(ref), "verified_by", origin=artifact.id)
        for path in _strings(data.get("documented_in")):
            self.edge(artifact.id, self.doc_node(path), "documented_in", origin=artifact.id)
        for link in data.get("links") or []:
            if isinstance(link, dict) and isinstance(link.get("target"), str):
                self.edge(artifact.id, link["target"], str(link.get("rel")), origin=artifact.id)

    def component_edges(self, component: Artifact) -> None:
        data = component.data
        for glob in _strings(data.get("code")):
            node = self.code_node(glob, owner=component.id)
            self.edge(component.id, node, "implemented_in", origin=component.id)
        for api in _strings(data.get("owns_apis")):
            self.edge(component.id, api, "owns", origin=component.id)
        for dependency in _strings(data.get("allowed_dependencies")):
            self.edge(component.id, dependency, "depends_on", origin=component.id)

    def requirement_edges(self, req: Artifact) -> None:
        data = req.data
        for component in _strings(data.get("components")):
            self.edge(req.id, component, "implemented_by", origin=req.id)
            for code in self.component_code(component):
                self.edge(req.id, code, "implemented_in", derived=True, origin=component)
        for nfr in _strings(data.get("nfrs")):
            self.edge(req.id, nfr, "constrained_by", origin=req.id)
        for api in _strings(data.get("contracts")):
            self.edge(req.id, api, "specifies", origin=req.id)

    def nfr_edges(self, nfr: Artifact) -> None:
        data = nfr.data
        for component in _strings(data.get("applies_to")):
            self.edge(nfr.id, component, "applies_to", origin=nfr.id)
            for code in self.component_code(component):
                self.edge(nfr.id, code, "implemented_in", derived=True, origin=component)
        for rule in data.get("code_rules") or []:
            if isinstance(rule, dict):
                for glob in _strings(rule.get("paths")):
                    self.edge(nfr.id, self.code_node(glob), "checks", origin=str(rule.get("id")))
        if isinstance(data.get("metric"), str):
            self.edge(nfr.id, self.metric_node(data["metric"]), "measured_by", origin=nfr.id)

    def contract_edges(self, api: Artifact) -> None:
        data = api.data
        owner = data.get("owner_component")
        if isinstance(owner, str):
            self.edge(owner, api.id, "owns", origin=api.id)
            for code in self.component_code(owner):
                self.edge(api.id, code, "implemented_in", derived=True, origin=owner)
        for consumer in _strings(data.get("consumers")):
            self.edge(api.id, consumer, "consumed_by", origin=api.id)

    def adr_edges(self, adr: Artifact) -> None:
        data = adr.data
        for target in _strings(data.get("affects")):
            self.edge(adr.id, target, "governs", origin=adr.id)
            target_node = self.graph.node(target)
            if target_node is not None and target_node.kind == "component":
                for code in self.component_code(target):
                    self.edge(adr.id, code, "constrains", derived=True, origin=target)
        for constraint in data.get("constraints") or []:
            if isinstance(constraint, dict):
                for glob in _strings(constraint.get("paths")):
                    node = self.code_node(glob)
                    self.edge(adr.id, node, "constrains", origin=str(constraint.get("id")))
        for older in _strings(data.get("supersedes")):
            self.edge(adr.id, older, "supersedes", origin=adr.id)

    # -- observed edges ------------------------------------------------------

    def code_areas_for(self, path: str) -> list[str]:
        return [n.id for n in self.graph.of_kind("code") if path in n.attrs["files"]]

    def imports_of(self, path: str) -> set[str]:
        source = self.workspace.read_text(path)
        if source is None:
            return set()
        targets: set[str] = set()
        for module in imported_modules(source):
            for resolved in resolve_module(module, self.file_set):
                targets.update(self.code_areas_for(resolved))
        return targets

    def observed_edges(self) -> None:
        for test in self.graph.of_kind("test"):
            file = str(test.attrs["file"])
            if file.endswith(".py"):
                for area in sorted(self.imports_of(file)):
                    self.edge(test.id, area, "exercises", derived=True, origin=file)
        for code_node in self.graph.of_kind("code"):
            for source_file in code_node.attrs["files"]:
                if source_file.endswith(".py"):
                    for target in sorted(self.imports_of(source_file) - {code_node.id}):
                        self.edge(code_node.id, target, "imports", derived=True, origin=source_file)

    def build(self) -> SdlcGraph:
        self.artifact_nodes()
        by_kind: Mapping[str, list[Artifact]] = {
            kind: self.model.of_kind(kind)
            for kind in ("component", "requirement", "nfr", "contract", "adr")
        }
        # components first: other artifacts derive code edges through them
        for component in by_kind["component"]:
            self.component_edges(component)
        for req in by_kind["requirement"]:
            self.requirement_edges(req)
        for nfr in by_kind["nfr"]:
            self.nfr_edges(nfr)
        for api in by_kind["contract"]:
            self.contract_edges(api)
        for adr in by_kind["adr"]:
            self.adr_edges(adr)
        for artifact in sorted(self.model.artifacts.values(), key=lambda a: a.id):
            self.common_edges(artifact)
        self.observed_edges()
        return self.graph


def build_graph(model: SdlcModel, workspace: Workspace) -> SdlcGraph:
    return _Builder(model, workspace).build()
