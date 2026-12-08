"""Tração da barra de perfil formado a frio, NBR 14762:2010, 9.6.2 a) e b)."""

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class TensionResistance:
    gross_yield_kn: float
    net_fracture_kn: float

    @property
    def resistance_kn(self):
        return min(self.gross_yield_kn, self.net_fracture_kn)


def tension_resistance(area_mm2, net_area_mm2, fy_mpa, fu_mpa):
    values = (area_mm2, net_area_mm2, fy_mpa, fu_mpa)
    if any(not isfinite(x) or x <= 0 for x in values) or net_area_mm2 > area_mm2:
        raise ValueError("Áreas e resistências devem ser positivas e a área líquida não pode superar a bruta.")
    return TensionResistance(area_mm2 * fy_mpa / 1100.0, net_area_mm2 * fu_mpa / 1350.0)
