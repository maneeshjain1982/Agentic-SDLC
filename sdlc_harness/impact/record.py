"""Recording an impact analysis in a change package.

``impact.yaml`` is (re)written from the report and validated against the impact
schema. ``change.yaml`` is then reconciled with it conservatively:

- DIRECT and INDIRECT findings are *added* to ``affected`` (never removed - a
  human or the planner may have listed more than the graph can see);
- ``risk`` is *raised* to the analysed overall risk, never lowered;
- the lifecycle ``state`` is never touched.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sdlc_harness.changes.lifecycle import TERMINAL
from sdlc_harness.changes.package import (
    ChangeError,
    Clock,
    format_timestamp,
    read_change,
    utc_now,
    write_change,
)
from sdlc_harness.graph.model import SdlcGraph
from sdlc_harness.impact.analyzer import ImpactReport
from sdlc_harness.impact.inputs import ImpactRequest
from sdlc_harness.model.artifacts import CHANGE_DOCUMENTS
from sdlc_harness.model.levels import is_level, level_rank
from sdlc_harness.model.schema import SchemaRegistry
from sdlc_harness.paths import SdlcPaths
from sdlc_harness.yamlio import write_yaml_file

#: node kind -> change.yaml ``affected`` key
AFFECTED_KEYS: Mapping[str, str] = {
    "requirement": "requirements",
    "nfr": "nfrs",
    "component": "architecture",
    "contract": "contracts",
    "adr": "adrs",
    "test": "tests",
    "doc": "docs",
}
RECORDED_CLASSES = ("DIRECT", "INDIRECT")


def affected_value(graph: SdlcGraph, node_id: str) -> str:
    """The value used in ``affected``: artifact ID, test reference or doc path."""
    node = graph.node(node_id)
    if node is not None and node.kind in ("test", "doc"):
        return node.label
    return node_id


def seeds_from_change(change: Mapping[str, Any]) -> ImpactRequest:
    """Seed IDs from a change request's declared ``affected`` artifacts."""
    affected = change.get("affected") or {}
    ids: list[str] = []
    for key, values in affected.items():
        for value in values or []:
            if key == "tests":
                ids.append(f"test:{value}")
            elif key == "docs":
                ids.append(f"doc:{value}")
            else:
                ids.append(value)
    return ImpactRequest(seed_ids=tuple(ids))


@dataclass
class RecordResult:
    impact_path: str
    added: dict[str, list[str]] = field(default_factory=dict)
    risk_before: str = ""
    risk_after: str = ""


def record_impact(
    paths: SdlcPaths,
    change_id: str,
    report: ImpactReport,
    graph: SdlcGraph,
    *,
    update_change: bool = True,
    registry: SchemaRegistry | None = None,
    clock: Clock = utc_now,
) -> RecordResult:
    change = read_change(paths, change_id)
    if change.get("state") in TERMINAL:
        raise ChangeError(f"{change_id} is {change.get('state')}; impact can no longer change")
    document = report.to_document(change_id, format_timestamp(clock()))
    errors = (registry or SchemaRegistry.builtin()).validate("impact", document)
    if errors:  # a bug in the analyzer, never in user input
        raise ChangeError("impact document failed validation: " + "; ".join(map(str, errors)))
    impact_file = paths.change_dir(change_id) / CHANGE_DOCUMENTS["impact"]
    write_yaml_file(impact_file, document)
    result = RecordResult(impact_path=paths.relative(impact_file))

    risk = str(change.get("risk", "LOW"))
    result.risk_before = result.risk_after = risk
    if not update_change:
        return result

    affected: dict[str, list[str]] = change.setdefault("affected", {})
    for item in report.artifacts(*RECORDED_CLASSES):
        key = AFFECTED_KEYS.get(item.node_kind)
        if key is None:
            continue
        value = affected_value(graph, item.node)
        values = affected.setdefault(key, [])
        if value not in values:
            values.append(value)
            result.added.setdefault(key, []).append(value)
    for values in affected.values():
        values.sort()
    if is_level(risk) and level_rank(report.overall_risk) > level_rank(risk):
        change["risk"] = report.overall_risk
        result.risk_after = report.overall_risk
    write_change(paths, change_id, change)
    return result
