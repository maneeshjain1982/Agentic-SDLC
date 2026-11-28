"""The impact analyzer: "what else could become stale because of this change?".

1. **Seeds** - changed files are mapped to graph nodes (code areas, tests, docs,
   artifact YAML files); explicit seed IDs are added; interface changes seed the
   contracts whose operations they touch.
2. **Propagation** - a cheapest-path search from all seeds over the graph using
   the direction-aware costs in :mod:`propagation`.
3. **Classification and risk** - cost gives DIRECT / INDIRECT / POTENTIAL; risk
   comes from the nearest artifact's criticality (a code area inherits its
   owners'), lowered by distance and raised by rules that need no judgement
   (security/privacy NFRs, contract interface changes, deleted tests). The
   overall risk is the highest DIRECT risk, raised by those rules and by
   material files no artifact owns.
"""

from __future__ import annotations

import heapq
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from sdlc_harness.graph.codemap import FileMapper, match_any
from sdlc_harness.graph.model import Node, SdlcGraph
from sdlc_harness.impact.inputs import ChangedFile, ChangedInterface, ImpactRequest
from sdlc_harness.impact.propagation import MAX_COST, PROPAGATION, RISK_DECAY, classify
from sdlc_harness.model.artifacts import ARTIFACT_KINDS, SdlcModel
from sdlc_harness.model.levels import LEVELS, level_rank, max_level

DEFAULT_MATERIAL = ("**/*.py",)
DEFAULT_EXEMPT = (".sdlc/**", "docs/**", "**/*.md")
SENSITIVE_NFR_CATEGORIES = frozenset({"security", "privacy"})
#: Stale documentation matters, but on its own it is never more than MEDIUM risk.
RISK_CAPS: Mapping[str, str] = {"doc": "MEDIUM"}


class ImpactError(Exception):
    """The analysis cannot be performed with the given input."""


@dataclass(frozen=True)
class ImpactItem:
    node: str
    node_kind: str
    classification: str
    risk: str
    reason: str
    path: tuple[str, ...]
    cost: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "node": self.node,
            "node_kind": self.node_kind,
            "classification": self.classification,
            "risk": self.risk,
            "reason": self.reason,
            "path": list(self.path),
        }


@dataclass(frozen=True)
class ImpactReport:
    request: ImpactRequest
    seeds: tuple[str, ...]
    items: tuple[ImpactItem, ...]
    unmapped_files: tuple[str, ...]
    overall_risk: str
    risk_reasons: tuple[str, ...] = field(default=())

    def by_classification(self, classification: str) -> list[ImpactItem]:
        return [i for i in self.items if i.classification == classification]

    def artifacts(self, *classifications: str) -> list[ImpactItem]:
        wanted = set(classifications or ("DIRECT", "INDIRECT", "POTENTIAL"))
        return [i for i in self.items if i.classification in wanted]

    def to_document(self, change_id: str, generated_at: str) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "change_id": change_id,
            "kind": "impact",
            "generated_at": generated_at,
        }
        if self.request.git_base or self.request.git_head:
            git = {"base": self.request.git_base, "head": self.request.git_head}
            doc["git"] = {k: v for k, v in git.items() if v}
        doc["changed_files"] = [f.to_dict() for f in self.request.changed_files]
        doc["changed_interfaces"] = [i.to_dict() for i in self.request.changed_interfaces]
        doc["seeds"] = list(self.seeds)
        doc["items"] = [i.to_dict() for i in self.items]
        doc["overall_risk"] = self.overall_risk
        doc["unmapped_files"] = list(self.unmapped_files)
        return doc


@dataclass
class _Reach:
    cost: int
    path: tuple[str, ...]
    reason: str


def _lower(level: str, steps: int) -> str:
    return LEVELS[max(0, level_rank(level) - steps)]


def _raise_to(level: str, floor: str) -> str:
    return max_level([level, floor])


def is_material(path: str, config: Mapping[str, Any]) -> bool:
    material = config.get("material_paths") or DEFAULT_MATERIAL
    exempt = config.get("exempt_paths") or DEFAULT_EXEMPT
    return match_any(material, path) and not match_any(exempt, path)


class _Analyzer:
    def __init__(self, model: SdlcModel, graph: SdlcGraph, request: ImpactRequest) -> None:
        self.model = model
        self.graph = graph
        self.request = request
        self.mapper = FileMapper(graph)
        self.seed_reasons: dict[str, str] = {}
        self.floors: dict[str, tuple[str, str]] = {}  # node -> (minimum risk, why)
        self.unmapped: list[str] = []
        self.risk_reasons: list[str] = []

    # -- seeding ---------------------------------------------------------------

    def seed(self, node_id: str, reason: str) -> None:
        self.seed_reasons.setdefault(node_id, reason)

    def floor(self, node_id: str, level: str, why: str) -> None:
        current = self.floors.get(node_id)
        if current is None or level_rank(level) > level_rank(current[0]):
            self.floors[node_id] = (level, why)

    def seed_files(self, files: Sequence[ChangedFile]) -> None:
        verb = {"A": "added", "M": "modified", "D": "deleted", "R": "renamed"}
        for changed in files:
            paths = [changed.path] + ([changed.old_path] if changed.old_path else [])
            matched = False
            for path in paths:
                for match in self.mapper.map(path).matches:
                    matched = True
                    self.seed(match.node, f"{verb[changed.status]} {path} ({match.reason})")
                    node = self.graph.node(match.node)
                    if changed.status == "D" and node is not None and node.kind == "test":
                        self.floor(match.node, "HIGH", f"verifying test file {path} was deleted")
            if not matched and is_material(changed.path, self.model.config):
                self.unmapped.append(changed.path)

    def seed_interfaces(self, interfaces: Sequence[ChangedInterface]) -> None:
        for interface in interfaces:
            areas = set(self.mapper.map(interface.file).nodes)
            for contract in self.graph.of_kind("contract"):
                operations = {
                    op.get("name")
                    for op in self.model.artifacts[contract.id].data.get("operations") or []
                    if isinstance(op, dict)
                }
                code = set(self.graph.targets(contract.id, "implemented_in"))
                if interface.symbol in operations and areas & code:
                    why = f"interface {interface.symbol} {interface.change} in {interface.file}"
                    self.seed(contract.id, why)
                    self.floor(contract.id, "CRITICAL", why)
                    for consumer in self.graph.targets(contract.id, "consumed_by"):
                        self.floor(consumer, "HIGH", f"consumes {contract.id} ({why})")

    def seed_ids(self, ids: Sequence[str]) -> None:
        for node_id in ids:
            if node_id not in self.graph:
                raise ImpactError(f"unknown seed {node_id!r}: not a node of the SDLC graph")
            self.seed(node_id, "named in the change request")

    # -- propagation -----------------------------------------------------------

    def propagate(self) -> dict[str, _Reach]:
        best: dict[str, _Reach] = {}
        queue: list[tuple[int, str, tuple[str, ...], str]] = []
        for node_id, reason in sorted(self.seed_reasons.items()):
            heapq.heappush(queue, (0, node_id, (node_id,), reason))
        while queue:
            cost, node_id, path, reason = heapq.heappop(queue)
            if node_id in best:
                continue
            best[node_id] = _Reach(cost, path, reason)
            for edge in self.graph.outgoing(node_id):
                step = PROPAGATION[edge.rel][0]
                if step is not None and cost + step <= MAX_COST and edge.target not in best:
                    why = f"{node_id} {edge.rel} {edge.target}"
                    heapq.heappush(queue, (cost + step, edge.target, (*path, edge.target), why))
            for edge in self.graph.incoming(node_id):
                step = PROPAGATION[edge.rel][1]
                if step is not None and cost + step <= MAX_COST and edge.source not in best:
                    why = f"{edge.source} {edge.rel} {node_id}"
                    heapq.heappush(queue, (cost + step, edge.source, (*path, edge.source), why))
        return best

    # -- risk ------------------------------------------------------------------

    def criticality(self, node_id: str) -> str | None:
        node = self.graph.node(node_id)
        if node is None:
            return None
        if node.attrs.get("criticality") in LEVELS:
            return str(node.attrs["criticality"])
        if node.kind == "code":  # a code area is as critical as its owners
            owners = [self.criticality(o) for o in node.attrs.get("owners", [])]
            levels = [level for level in owners if level is not None]
            return max_level(levels) if levels else None
        return None

    def base_risk(self, path: tuple[str, ...]) -> str:
        for node_id in reversed(path):
            level = self.criticality(node_id)
            if level is not None:
                return level
        return "MEDIUM"

    def item_risk(self, node: Node, classification: str, path: tuple[str, ...]) -> str:
        risk = _lower(self.base_risk(path), RISK_DECAY[classification])
        if node.kind == "nfr" and classification == "DIRECT":
            category = self.model.artifacts[node.id].data.get("category")
            if category in SENSITIVE_NFR_CATEGORIES:
                risk = _raise_to(risk, "HIGH")
        if node.kind in RISK_CAPS and level_rank(risk) > level_rank(RISK_CAPS[node.kind]):
            risk = RISK_CAPS[node.kind]
        if node.id in self.floors:
            risk = _raise_to(risk, self.floors[node.id][0])
        return risk

    def run(self) -> ImpactReport:
        if self.request.is_empty:
            raise ImpactError("nothing to analyze: give changed files, interfaces or seed IDs")
        self.seed_files(self.request.changed_files)
        self.seed_interfaces(self.request.changed_interfaces)
        self.seed_ids(self.request.seed_ids)
        reached = self.propagate()

        items: list[ImpactItem] = []
        for node_id, reach in reached.items():
            node = self.graph.node(node_id)
            assert node is not None
            classification = classify(reach.cost)
            risk = self.item_risk(node, classification, reach.path)
            reason = reach.reason
            if node_id in self.floors and self.floors[node_id][1] not in reason:
                reason = f"{reason}; {self.floors[node_id][1]}"
            items.append(
                ImpactItem(node_id, node.kind, classification, risk, reason, reach.path, reach.cost)
            )
        kind_order = {
            kind: i for i, kind in enumerate((*ARTIFACT_KINDS, "test", "code", "doc", "metric"))
        }
        items.sort(key=lambda i: (i.cost, kind_order.get(i.node_kind, 99), i.node))

        # The change's own risk is what it touches directly (plus the floor rules);
        # INDIRECT / POTENTIAL risks prioritise follow-up work but do not drive it.
        overall = max_level([i.risk for i in items if i.classification == "DIRECT"])
        for node_id, (level, _why) in self.floors.items():
            if node_id in reached:
                overall = _raise_to(overall, level)
        if self.unmapped:
            overall = _raise_to(overall, "MEDIUM")
            self.risk_reasons.append(
                f"{len(self.unmapped)} material file(s) are not traceable to any artifact"
            )
        direct = [i for i in items if i.classification == "DIRECT"]
        if direct:
            top = max(direct, key=lambda i: level_rank(i.risk))
            self.risk_reasons.append(f"highest DIRECT risk {top.risk}: {top.node}")
        return ImpactReport(
            request=self.request,
            seeds=tuple(sorted(self.seed_reasons)),
            items=tuple(items),
            unmapped_files=tuple(sorted(self.unmapped)),
            overall_risk=overall,
            risk_reasons=tuple(self.risk_reasons),
        )


def analyze_impact(model: SdlcModel, graph: SdlcGraph, request: ImpactRequest) -> ImpactReport:
    return _Analyzer(model, graph, request).run()
