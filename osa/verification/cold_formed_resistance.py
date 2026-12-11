"""Estados-limites de elementos formados a frio, em unidades N e mm.

As funções recebem esforços críticos já determinados. Elas não substituem a
determinação da flambagem local, distorcional ou global da seção.
"""

from math import isfinite, pi, sqrt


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


def distortional_critical_stress(
    family: str,
    geometry: dict[str, float],
    thickness_mm: float,
    elastic_modulus_mpa: float,
    shear_modulus_mpa: float,
    poisson: float,
    *,
    bending: bool = False,
    restraint_length_mm: float | None = None,
    rotational_spring_n: float = 0.0,
    beta: float = 1.0,
    xi: float = 2.0,
) -> float | None:
    """Analytical elastic distortional stress for supported lipped profiles.

    The restrained-flange idealization uses the gross dimensions from the
    profile definition. The returned stress is in MPa.
    """
    if family in {"C Formado", "Z90 Formado"}:
        b = geometry["bf"] - thickness_mm
        d = geometry["c"] - thickness_mm / 2
        h0 = geometry["d"]
    elif family == "Cartola Formado":
        b = geometry["d"] - thickness_mm
        d = geometry["c"] - thickness_mm / 2
        h0 = geometry["bf"]
    else:
        return None
    values = (b, d, h0, thickness_mm, elastic_modulus_mpa, shear_modulus_mpa, poisson, beta, xi)
    if any(not isfinite(value) for value in values) or min(b, d, h0, thickness_mm, elastic_modulus_mpa, shear_modulus_mpa, beta) <= 0:
        return None
    t = thickness_mm
    c, s = 0.0, 1.0
    area = (b + d) * t
    torsion = (b + d) * t**3 / 3
    ix = t * (t**2*b**2 + 4*b*d**3 - 4*b*d**3*c**2 + t**2*b*d + d**4 - d**4*c**2) / (12*(b + d))
    iy = t * (b**4 + 4*d*b**3 + 6*d**2*b**2*c + 4*d**3*b*c**2 + d**4*c**2) / (12*(b + d))
    ixy = t * b * d**2 * s * (b + d*c) / (4*(b + d))
    x0 = (b**2 - d**2*c) / (2*(b + d))
    hx = -(b**2 + 2*d*b + d**2*c) / (2*(b + d))
    y0 = -d**2*s / (2*(b + d))
    eccentricity = x0 - hx
    x_term = ix * eccentricity**2 - ixy**2 / iy * eccentricity**2
    critical_length_fourth = 6*pi**4*h0*(1 - poisson**2)*x_term/t**3
    if bending:
        critical_length_fourth = 4*pi**4*h0*(1 - poisson**2)*x_term/t**3 + pi**4*h0**4/720
    critical_length = critical_length_fourth**0.25
    if restraint_length_mm is not None:
        if not isfinite(restraint_length_mm) or restraint_length_mm <= 0:
            raise ValueError("O comprimento de contenção distorcional deve ser positivo.")
        critical_length = min(critical_length, restraint_length_mm)
    k_elastic = (pi/critical_length)**4*elastic_modulus_mpa*x_term + (pi/critical_length)**2*shear_modulus_mpa*torsion
    k_geometric = (pi/critical_length)**2 * (
        area * (eccentricity**2 * (ixy/iy)**2 - 2*y0*eccentricity*(ixy/iy) + hx**2 + y0**2)
        + ix + iy
    )
    if bending:
        k_web_elastic = elastic_modulus_mpa*t**3/(12*(1-poisson**2)) * (
            3/h0 + (pi/critical_length)**2*19*h0/60 + (pi/critical_length)**4*h0**3/240
        )
        ratio = critical_length/h0
        k_web_geometric = h0*t*pi**2/13440 * (
            (45360*(1-xi) + 62160)*ratio**2 + 448*pi**2
            + (53 + 3*(1-xi))*pi**4/ratio**2
        ) / (pi**4 + 28*pi**2*ratio**2 + 420*ratio**4)
    else:
        k_web_elastic = elastic_modulus_mpa*t**3/(6*h0*(1-poisson**2))
        k_web_geometric = (pi/critical_length)**2*t*h0**3/60
    denominator = k_geometric + k_web_geometric
    if rotational_spring_n:
        if not isfinite(rotational_spring_n) or rotational_spring_n < 0:
            raise ValueError("A rigidez rotacional distorcional deve ser não negativa.")
        k_elastic += rotational_spring_n
    stress = beta * (k_elastic + k_web_elastic) / denominator if denominator > 0 else None
    return float(stress) if stress is not None and isfinite(stress) and stress > 0 else None
