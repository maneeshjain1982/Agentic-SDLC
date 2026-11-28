"""How impact travels along each relation.

For an edge ``source -rel-> target``:

- *forward* cost applies when the impact is on ``source`` and moves to ``target``;
- *backward* cost applies when the impact is on ``target`` and moves to ``source``;
- ``None`` means impact does not travel that way.

Examples: code that *imports* changed code is affected (backward), but code
imported by the changed code is not (forward = None). A change to a contract
affects its consumers (forward), but a change in a consumer does not make the
contract stale (backward = None).

Accumulated cost classifies the reached node: 0-1 DIRECT, 2 INDIRECT,
3 POTENTIAL; nothing beyond :data:`MAX_COST` is reported.
"""

from __future__ import annotations

from collections.abc import Mapping

MAX_COST = 3

#: rel -> (forward cost, backward cost)
PROPAGATION: Mapping[str, tuple[int | None, int | None]] = {
    "implemented_in": (1, 1),
    "implemented_by": (1, 1),
    "constrained_by": (1, 1),
    "specifies": (1, 1),
    "verified_by": (1, 1),
    "documented_in": (1, 2),
    "owns": (1, 1),
    "applies_to": (1, 1),
    "checks": (1, 1),
    "measured_by": (1, 1),
    "governs": (1, 1),
    "constrains": (1, 1),
    "consumed_by": (1, None),
    "depends_on": (None, 2),
    "exercises": (None, 1),
    "imports": (None, 2),
    "supersedes": (3, 3),
    "refines": (2, 2),
    "implements": (2, 2),
    "verifies": (2, 2),
    "documents": (2, 2),
    "consumes": (2, 2),
    "relates_to": (2, 2),
}


def classify(cost: int) -> str:
    if cost <= 1:
        return "DIRECT"
    if cost == 2:
        return "INDIRECT"
    return "POTENTIAL"


#: How many levels risk is lowered for each classification.
RISK_DECAY: Mapping[str, int] = {"DIRECT": 0, "INDIRECT": 1, "POTENTIAL": 2}
