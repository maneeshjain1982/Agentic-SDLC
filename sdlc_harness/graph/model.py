"""The SDLC graph: typed nodes and typed, directed edges.

Node IDs
--------
Artifacts use their own IDs (``REQ-AUTH-001``). Other nodes are prefixed:
``code:<glob>``, ``test:<path>::<name>``, ``doc:<path>``, ``metric:<name>``.

Edges are directed (``source -rel-> target``) but queries can walk either way,
so "which tests verify REQ-X" and "which requirements does test T verify" use
the same ``verified_by`` edges. Derived edges are inferred by the builder (e.g.
requirement -> code through its components) and are marked ``derived``.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

NODE_KINDS: tuple[str, ...] = (
    "requirement",
    "nfr",
    "component",
    "contract",
    "adr",
    "test",
    "code",
    "doc",
    "metric",
)

#: Relation vocabulary: rel -> human description (source -rel-> target).
RELATIONS: Mapping[str, str] = {
    "implemented_by": "requirement is implemented by component",
    "constrained_by": "requirement is constrained by NFR",
    "specifies": "requirement specifies behaviour of contract",
    "implemented_in": "artifact is implemented in code area",
    "verified_by": "artifact is verified by test",
    "documented_in": "artifact is documented in doc",
    "owns": "component owns contract",
    "depends_on": "component may depend on component",
    "applies_to": "NFR applies to component",
    "checks": "NFR/ADR rule is checked against code area",
    "measured_by": "NFR is measured by runtime metric",
    "consumed_by": "contract is consumed by component",
    "governs": "ADR governs artifact",
    "constrains": "ADR constrains code area",
    "supersedes": "ADR supersedes ADR",
    "exercises": "test exercises code area (observed imports)",
    "imports": "code area imports code area (observed imports)",
    # generic `links:` relations declared in artifacts
    "refines": "artifact refines artifact",
    "implements": "artifact implements artifact",
    "verifies": "artifact verifies artifact",
    "documents": "artifact documents artifact",
    "consumes": "artifact consumes artifact",
    "relates_to": "artifact relates to artifact",
}


class GraphError(Exception):
    """The graph would become inconsistent."""


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    label: str
    attrs: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "kind": self.kind, "label": self.label}
        if self.attrs:
            data["attrs"] = dict(self.attrs)
        return data


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    rel: str
    derived: bool = False
    origin: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.source, self.rel, self.target)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"source": self.source, "rel": self.rel, "target": self.target}
        if self.derived:
            data["derived"] = True
        if self.origin:
            data["origin"] = self.origin
        return data


class SdlcGraph:
    def __init__(self) -> None:
        self._nodes: dict[str, Node] = {}
        self._edges: dict[tuple[str, str, str], Edge] = {}
        self._out: dict[str, dict[tuple[str, str, str], Edge]] = {}
        self._in: dict[str, dict[tuple[str, str, str], Edge]] = {}

    # -- construction --------------------------------------------------------

    def add_node(self, node: Node) -> Node:
        """Add ``node``; adding an existing ID returns the existing node."""
        if node.kind not in NODE_KINDS:
            raise GraphError(f"unknown node kind {node.kind!r}")
        existing = self._nodes.get(node.id)
        if existing is not None:
            if existing.kind != node.kind:
                raise GraphError(f"node {node.id!r} is a {existing.kind}, not a {node.kind}")
            return existing
        self._nodes[node.id] = node
        self._out[node.id] = {}
        self._in[node.id] = {}
        return node

    def add_edge(
        self, source: str, target: str, rel: str, *, derived: bool = False, origin: str = ""
    ) -> Edge:
        """Add an edge; duplicates are merged and an explicit edge beats a derived one."""
        if rel not in RELATIONS:
            raise GraphError(f"unknown relation {rel!r}")
        for end in (source, target):
            if end not in self._nodes:
                raise GraphError(f"edge {source} -{rel}-> {target}: unknown node {end!r}")
        edge = Edge(source, target, rel, derived, origin)
        existing = self._edges.get(edge.key)
        if existing is not None and (existing.derived <= edge.derived):
            return existing
        self._edges[edge.key] = edge
        self._out[source][edge.key] = edge
        self._in[target][edge.key] = edge
        return edge

    # -- queries -------------------------------------------------------------

    def __contains__(self, node_id: object) -> bool:
        return node_id in self._nodes

    def node(self, node_id: str) -> Node | None:
        return self._nodes.get(node_id)

    @property
    def nodes(self) -> list[Node]:
        return [self._nodes[k] for k in sorted(self._nodes)]

    @property
    def edges(self) -> list[Edge]:
        return [self._edges[k] for k in sorted(self._edges)]

    def of_kind(self, kind: str) -> list[Node]:
        return [n for n in self.nodes if n.kind == kind]

    def outgoing(self, node_id: str, rels: Iterable[str] | None = None) -> list[Edge]:
        return self._select(self._out.get(node_id, {}), rels)

    def incoming(self, node_id: str, rels: Iterable[str] | None = None) -> list[Edge]:
        return self._select(self._in.get(node_id, {}), rels)

    def neighbors(self, node_id: str, rels: Iterable[str] | None = None) -> list[str]:
        """Adjacent node IDs in either direction."""
        found = {e.target for e in self.outgoing(node_id, rels)}
        found |= {e.source for e in self.incoming(node_id, rels)}
        return sorted(found)

    def targets(self, node_id: str, rel: str) -> list[str]:
        return [e.target for e in self.outgoing(node_id, [rel])]

    def sources(self, node_id: str, rel: str) -> list[str]:
        return [e.source for e in self.incoming(node_id, [rel])]

    @staticmethod
    def _select(
        edges: Mapping[tuple[str, str, str], Edge], rels: Iterable[str] | None
    ) -> list[Edge]:
        wanted = None if rels is None else set(rels)
        return [edges[k] for k in sorted(edges) if wanted is None or edges[k].rel in wanted]

    def stats(self) -> dict[str, int]:
        counts = Counter(n.kind for n in self._nodes.values())
        return {kind: counts[kind] for kind in NODE_KINDS if counts[kind]}

    # -- serialisation -------------------------------------------------------

    def _content(self) -> dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
        }

    def fingerprint(self) -> str:
        canonical = json.dumps(self._content(), sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {"kind": "graph", "version": 1, "fingerprint": self.fingerprint(), **self._content()}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SdlcGraph:
        graph = cls()
        for raw in data.get("nodes") or []:
            graph.add_node(Node(raw["id"], raw["kind"], raw.get("label", ""), raw.get("attrs", {})))
        for raw in data.get("edges") or []:
            graph.add_edge(
                raw["source"],
                raw["target"],
                raw["rel"],
                derived=bool(raw.get("derived", False)),
                origin=raw.get("origin", ""),
            )
        return graph
