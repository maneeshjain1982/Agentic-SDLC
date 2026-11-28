"""Change package state machine.

::

    draft -> planned -> in_progress -> implemented -> verified -> reconciled -> closed
      \\________\\___________\\______________\\____________\\____________\\-> rejected

Rework edges let a change step back (e.g. ``verified -> in_progress`` after a
failed review). ``closed`` and ``rejected`` are terminal. The *preconditions* of
each state live in :mod:`sdlc_harness.changes.validation`.
"""

from __future__ import annotations

from collections.abc import Mapping

STATES: tuple[str, ...] = (
    "draft",
    "planned",
    "in_progress",
    "implemented",
    "verified",
    "reconciled",
    "closed",
    "rejected",
)

#: The forward progression; ``rejected`` is outside it.
PROGRESSION: tuple[str, ...] = STATES[:7]

TERMINAL: frozenset[str] = frozenset({"closed", "rejected"})

TRANSITIONS: Mapping[str, frozenset[str]] = {
    "draft": frozenset({"planned", "rejected"}),
    "planned": frozenset({"in_progress", "draft", "rejected"}),
    "in_progress": frozenset({"implemented", "planned", "rejected"}),
    "implemented": frozenset({"verified", "in_progress", "rejected"}),
    "verified": frozenset({"reconciled", "in_progress", "rejected"}),
    "reconciled": frozenset({"closed", "in_progress", "rejected"}),
    "closed": frozenset(),
    "rejected": frozenset(),
}


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def reached(state: str, milestone: str) -> bool:
    """True if ``state`` is at or beyond ``milestone`` in the forward progression."""
    if state not in PROGRESSION:
        return False
    return PROGRESSION.index(state) >= PROGRESSION.index(milestone)
