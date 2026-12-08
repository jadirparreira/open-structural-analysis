"""Estados-limites de elementos formados a frio, em unidades N e mm.

As funções recebem esforços críticos já determinados. Elas não substituem a
determinação da flambagem local, distorcional ou global da seção.
"""

from math import isfinite, sqrt


def _positive(*values: float) -> None:
    if any(not isfinite(value) or value <= 0 for value in values):
        raise ValueError("Os parâmetros devem ser números finitos e positivos.")


def web_shear_resistance(
    height_mm: float, thickness_mm: float, fy_mpa: float, elastic_modulus_mpa: float, kv: float = 5.0
) -> float:
    """Cortante resistente de uma alma, em kN, conforme 9.8.3."""
    _positive(height_mm, thickness_mm, fy_mpa, elastic_modulus_mpa, kv)
    ratio = height_mm / thickness_mm
    scale = sqrt(elastic_modulus_mpa * kv / fy_mpa)
    if ratio <= 1.08 * scale:
        nominal_n = 0.6 * fy_mpa * height_mm * thickness_mm
    elif ratio <= 1.4 * scale:
        nominal_n = 0.65 * thickness_mm**2 * sqrt(kv * fy_mpa * elastic_modulus_mpa)
    else:
        nominal_n = 0.905 * elastic_modulus_mpa * kv * thickness_mm**3 / height_mm
    return nominal_n / 1100.0


def global_compression_resistance(
    gross_area_mm2: float, effective_area_mm2: float, fy_mpa: float, critical_force_kn: float
) -> float:
    """Compressão global resistente em kN, conforme 9.7.2.

    A área efetiva deve ser calculada de forma consistente com a tensão de
    compressão e com o método de dimensionamento escolhido.
    """
    _positive(gross_area_mm2, effective_area_mm2, fy_mpa, critical_force_kn)
    if effective_area_mm2 > gross_area_mm2:
        raise ValueError("A área efetiva não pode superar a área bruta.")
    slenderness_squared = gross_area_mm2 * fy_mpa / (critical_force_kn * 1000.0)
    reduction = 0.658**slenderness_squared if slenderness_squared <= 2.25 else 0.877 / slenderness_squared
    return reduction * effective_area_mm2 * fy_mpa / 1200.0


def distortional_compression_resistance(gross_area_mm2: float, fy_mpa: float, critical_force_kn: float) -> float:
    """Compressão resistente por flambagem distorcional, em kN, conforme 9.7.3."""
    _positive(gross_area_mm2, fy_mpa, critical_force_kn)
    slenderness = sqrt(gross_area_mm2 * fy_mpa / (1000.0 * critical_force_kn))
    if slenderness <= 0.561:
        reduction = 1.0
    else:
        power = slenderness**1.2
        reduction = (1.0 - 0.25 / power) / power
    return reduction * gross_area_mm2 * fy_mpa / 1200.0
