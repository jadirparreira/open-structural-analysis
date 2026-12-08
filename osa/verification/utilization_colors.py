"""Shared colors for structural verification utilization."""

from __future__ import annotations

import math

UTILIZATION_COLOR_BANDS = (
    "#2563EB", "#1E7FD9", "#1999C4", "#17ACAA", "#20B987",
    "#35BD61", "#68BF3D", "#9FC32A", "#D0C52A", "#F2D426",
)
UTILIZATION_LIMIT_COLOR = "#FF1717"
UNAVAILABLE_UTILIZATION_COLOR = "#D3D3D3"

_DEMAND_CHECKS = frozenset({
    "axial_tension", "axial_compression", "flexion_y", "flexion_z",
    "shear_y", "shear_z", "flexao_obliqua", "flexotracao", "flexocompressao",
})


def display_utilization(result: dict | None):
    """Show zero only when all implemented demand checks found no demand."""
    if not result:
        return None
    checks = result.get("checks") or {}
    if (result.get("status") == "not_applicable" and _DEMAND_CHECKS <= checks.keys()
            and all(checks[key].get("status") == "not_applicable" for key in _DEMAND_CHECKS)):
        return 0.0
    return result.get("utilization")


def utilization_band_color(utilization: object) -> str | None:
    """Return the model's thermometer color for a utilization ratio."""
    try:
        percent = float(utilization) * 100.0
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isnan(percent):
        return None
    if percent >= 100.0:
        return UTILIZATION_LIMIT_COLOR
    band = min(max(int(max(percent, 0.0) // 10.0), 0), 9)
    return UTILIZATION_COLOR_BANDS[band]
