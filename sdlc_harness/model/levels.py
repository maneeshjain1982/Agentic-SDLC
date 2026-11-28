"""The LOW < MEDIUM < HIGH < CRITICAL scale used for criticality, risk and severity."""

from __future__ import annotations

from collections.abc import Iterable

LEVELS: tuple[str, ...] = ("LOW", "MEDIUM", "HIGH", "CRITICAL")


def is_level(value: object) -> bool:
    return isinstance(value, str) and value in LEVELS


def level_rank(level: str) -> int:
    try:
        return LEVELS.index(level)
    except ValueError:
        raise ValueError(f"unknown level {level!r}; expected one of {', '.join(LEVELS)}") from None


def at_least(level: str, threshold: str) -> bool:
    return level_rank(level) >= level_rank(threshold)


def max_level(levels: Iterable[str], default: str = "LOW") -> str:
    ranked = [level_rank(level) for level in levels]
    return LEVELS[max(ranked)] if ranked else default
