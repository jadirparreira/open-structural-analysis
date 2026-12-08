"""NBR 14762:2010 Annex F for a panel fastened to the tension flange."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PanelRestraint:
    flange: int
    span_m: float
    adjacent_span_ratio: float = 0.0

    def factor(self, family, geometry, flange_flat_mm, fy_mpa):
        depth, flange, thickness = (geometry[k] for k in ("d", "bf", "t"))
        if not (
            family in {"C Formado", "Z90 Formado"}
            and depth <= 292
            and 60 <= depth / thickness <= 170
            and 2.8 <= depth / flange <= 4.5
            and 16 <= flange_flat_mm / thickness <= 43
            and 0 < self.span_m < 10
            and fy_mpa <= 410
        ):
            return None
        is_z = family == "Z90 Formado"
        if 0 < self.adjacent_span_ratio <= 1.2:
            return 0.70 if is_z else 0.60
        if depth <= 165:
            return 0.70
        if depth <= 216:
            return 0.65
        return 0.50 if is_z else 0.40
