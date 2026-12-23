"""Pure object size grading and color-ramp helpers (Tier A candidate).

No ``bpy`` dependency so grading logic can be unit-tested in plain Python and
reused by both the N-Panel Size Inspector and the temporary GPU overlay.
"""

from __future__ import annotations

from dataclasses import dataclass

CATEGORY_SMALL = "SMALL"
CATEGORY_IDEAL = "IDEAL"
CATEGORY_LARGE = "LARGE"

COLOR_IDEAL = (0.15, 0.85, 0.25, 0.9)
_COLOR_CYAN = (0.10, 0.85, 0.95, 0.9)
_COLOR_DEEP_BLUE = (0.05, 0.20, 0.90, 0.95)
_COLOR_ORANGE = (1.00, 0.55, 0.10, 0.9)
_COLOR_DEEP_RED = (0.90, 0.08, 0.08, 0.95)


@dataclass(frozen=True)
class SizeGrade:
    """Graded bounding-box size entry for one object."""

    object_name: str
    size: float
    category: str
    color_rgba: tuple[float, float, float, float]
    ratio: float

    def to_dict(self) -> dict:
        return {
            "name": self.object_name,
            "size": round(float(self.size), 4),
            "category": self.category,
            "color": list(self.color_rgba),
            "ratio": round(float(self.ratio), 3),
        }


def _lerp_color(
    start: tuple[float, float, float, float],
    end: tuple[float, float, float, float],
    t: float,
) -> tuple[float, float, float, float]:
    clamped = max(0.0, min(1.0, float(t)))
    return (
        start[0] + (end[0] - start[0]) * clamped,
        start[1] + (end[1] - start[1]) * clamped,
        start[2] + (end[2] - start[2]) * clamped,
        start[3] + (end[3] - start[3]) * clamped,
    )


def grade_size(
    object_name: str,
    size: float,
    size_min: float = 0.05,
    size_max: float = 2.0,
) -> SizeGrade:
    """Classify ``size`` against ``[size_min, size_max]`` with a gradient color.

    - Ideal (``size_min <= size <= size_max``): green
    - Small (``size < size_min``): cyan -> deep blue
    - Large (``size > size_max``): orange -> deep red
    """
    val = max(0.0, float(size))
    lo = max(1e-6, float(size_min))
    hi = max(lo, float(size_max))
    if val < lo:
        t = 1.0 - (val / lo)
        return SizeGrade(object_name, val, CATEGORY_SMALL, _lerp_color(_COLOR_CYAN, _COLOR_DEEP_BLUE, t), val / lo)
    if val > hi:
        # Ramp smoothly from 1x hi (orange) to 3x hi (deep red)
        t = (val - hi) / (hi * 2.0)
        return SizeGrade(object_name, val, CATEGORY_LARGE, _lerp_color(_COLOR_ORANGE, _COLOR_DEEP_RED, t), val / hi)
    return SizeGrade(object_name, val, CATEGORY_IDEAL, COLOR_IDEAL, 1.0)


def build_size_report(
    items: list[tuple[str, float]],
    size_min: float = 0.05,
    size_max: float = 2.0,
) -> list[SizeGrade]:
    """Grade every ``(name, size)`` item and sort ascending by size."""
    graded = [grade_size(name, size, size_min, size_max) for name, size in items]
    graded.sort(key=lambda item: (item.size, item.object_name.lower()))
    return graded


def summarize_grades(grades: list[SizeGrade]) -> dict[str, int]:
    """Count total / small / ideal / large entries."""
    out = {"total": len(grades), "small": 0, "ideal": 0, "large": 0}
    for item in grades:
        if item.category == CATEGORY_SMALL:
            out["small"] += 1
        elif item.category == CATEGORY_LARGE:
            out["large"] += 1
        else:
            out["ideal"] += 1
    return out
