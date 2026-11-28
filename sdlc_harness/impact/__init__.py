"""Impact analysis: what else could become stale because of a change."""

from sdlc_harness.impact.analyzer import (
    ImpactError,
    ImpactItem,
    ImpactReport,
    analyze_impact,
    is_material,
)
from sdlc_harness.impact.inputs import ChangedFile, ChangedInterface, ImpactRequest
from sdlc_harness.impact.record import RecordResult, record_impact, seeds_from_change

__all__ = [
    "ChangedFile",
    "ChangedInterface",
    "ImpactError",
    "ImpactItem",
    "ImpactReport",
    "ImpactRequest",
    "RecordResult",
    "analyze_impact",
    "is_material",
    "record_impact",
    "seeds_from_change",
]
