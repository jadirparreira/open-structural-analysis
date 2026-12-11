"""NBR 14762:2010 effective widths and effective section coefficients."""

from math import pi, sqrt

import numpy as np


class WidthMethodLimit(ValueError):
    """Stress distribution outside the provisions for a simple edge stiffener."""


def section_factor(slenderness):
    if slenderness <= 0.673:
        return 1.0
    inverse = 1 / slenderness
    return inverse * (1 - 0.22 * inverse)


def _plate_factor(width, t, k, e, compression):
    return section_factor(width / t / 0.95 * sqrt(compression / (k * e)))


def _reverse(spans, width):
    return [(width - b, width - a) for a, b in reversed(spans)]


def _lip_stiffener_ratio(width, lip, t, e, stress):
    """Return Is/Ia for a simple edge stiffener at its maximum compression."""
    slenderness = width / t / 0.623 * sqrt(stress / e)
    if slenderness <= 0.673:
        return 1.0, slenderness, False
    clipped = lip / width > 0.8
    inertia = t * lip**3 / 12
    required = t**4 * min(399 * max(0.0, 0.487 * slenderness - 0.328) ** 3, 56 * slenderness + 5)
    ratio = min(1.0, inertia / required) if required > 0 else 1.0
    return ratio, slenderness, clipped


def _trace_warning(trace, warning):
    if trace is None:
        return
    warnings = trace.setdefault("warnings", [])
    if warning not in warnings:
        warnings.append(warning)


def _plate_width(width, t, e, stresses, free_edge):
    first, second = stresses
    if max(stresses) <= 0:
        return [(0.0, width)]
    if free_edge is not None:
        support, tip = (second, first) if free_edge == 0 else (first, second)
        psi = min(support, tip) / max(support, tip)
        if support < tip:
            k = 0.57 - 0.21 * psi + 0.07 * psi**2
        elif psi >= 1 - 1e-9:
            k = 0.43
        elif psi >= 0:
            k = 0.578 / (psi + 0.34)
        else:
            k = 1.7 - 5 * psi + 17.1 * psi**2
        rho = _plate_factor(width, t, k, e, max(stresses))
        compressed = width if psi >= 0 else width / (1 - psi)
        kept = rho * compressed
        spans = [(0.0, kept), (compressed, width)] if psi < 0 and support >= tip else [(0.0, width - compressed + kept)]
        return _reverse(spans, width) if free_edge == 0 else spans

    psi = min(stresses) / max(stresses)
    gradient = 1 - psi
    k = 4 + 2 * gradient + 2 * gradient**3
    effective = width * _plate_factor(width, t, k, e, max(stresses))
    near = effective / (3 - psi)
    far = effective - near if psi > -0.236 else effective / 2
    compressed = width if psi >= 0 else width / gradient
    if near + far >= compressed - 1e-10:
        return [(0.0, width)]
    spans = [(0.0, near), (compressed - far, width)]
    return _reverse(spans, width) if second > first else spans


def effective_properties(sec, e, uniform, gradient, axis, lip, *, trace=None):
    """Integrate the surviving portions of the flats and all of the bends."""
    t = sec.thickness
    last = len(sec.points) - 1
    starts = [0, *(right for _, right in sec.folds)]
    ends = [*(left for left, _ in sec.folds), last]
    stresses, widths = [], []
    for i, (width, direction, _) in enumerate(sec.flats):
        face = abs(gradient * t * direction[1 - axis] / 2)
        stress = uniform + gradient * sec.points[[starts[i], ends[i]], axis] + face
        stresses.append(stress)
        free = 0 if i == 0 else 1 if i == len(starts) - 1 else None
        widths.append(_plate_width(width, t, e, stress, free))

    gradient_lips = set()
    if lip:
        for flange, edge in ((1, 0), (len(starts) - 2, len(starts) - 1)):
            stress = max(stresses[flange])
            if stress <= 0:
                continue
            b, d = sec.flats[flange][0], sec.flats[edge][0]
            nonuniform = abs(np.diff(stresses[flange])[0]) > 1e-6 * max(abs(stresses[flange]))
            if nonuniform:
                ratio, slenderness, clipped = _lip_stiffener_ratio(b, d, t, e, stress)
                free = 0 if edge == 0 else 1
                widths[flange] = _plate_width(b, t, e, stresses[flange], None if ratio >= 1 else free)
                gradient_lips.add(edge)
                treatment = "AA" if ratio >= 1 else "AL"
                _trace_warning(
                    trace,
                    f"chapa com enrijecedor de borda sob tensão não uniforme tratada como {treatment} pela razão Is/Ia (hipótese do método)",
                )
                if clipped:
                    _trace_warning(trace, "relação D/b limitada a 0,8 no cálculo do enrijecedor de borda")
                width = sum(v - u for u, v in widths[edge])
                widths[edge] = [(d - width, d)] if edge == 0 else [(0.0, width)]
                continue
            slenderness = b / t / 0.623 * sqrt(stress / e)
            ratio = 1.0
            if slenderness > 0.673:
                if lip / b > 0.8:
                    _trace_warning(trace, "relação D/b limitada a 0,8 no cálculo do enrijecedor de borda")
                required = t**4 * min(399 * (0.487 * slenderness - 0.328) ** 3, 56 * slenderness + 5)
                ratio = min(1.0, t * d**3 / (12 * required)) if required > 0 else 1.0
                ratio_db = min(lip / b, 0.8)
                coefficient = 3.57 if ratio_db <= 0.25 else 4.82 - 5 * ratio_db
                k = min(4.0, 0.43 + coefficient * ratio ** max(1 / 3, 0.582 - 0.122 * slenderness))
                effective = b * _plate_factor(b, t, k, e, stress)
                beside_lip = ratio * effective / 2
                if effective < b:
                    spans = [(0.0, beside_lip), (b - effective + beside_lip, b)]
                    widths[flange] = spans if edge == 0 else _reverse(spans, b)
            width = sum(v - u for u, v in widths[edge]) * ratio
            if edge not in gradient_lips:
                widths[edge] = [(d - width, d)] if edge == 0 else [(0.0, width)]

    if trace is not None:
        trace["plates"] = [
            {"b_mm": float(plate[0]), "b_eff_mm": float(sum(b - a for a, b in spans))}
            for plate, spans in zip(sec.flats, widths, strict=True)
        ]
        trace["t_mm"] = t
    segments = [(sec.points[i], sec.points[i + 1]) for a, b in sec.folds for i in range(a, b)]
    for i, spans in enumerate(widths):
        start = sec.points[starts[i]]
        direction = np.asarray(sec.flats[i][1])
        segments.extend((start + a * direction, start + b * direction) for a, b in spans if b > a)
    segments = np.asarray(segments)
    delta = segments[:, 1] - segments[:, 0]
    length = np.linalg.norm(delta, axis=1)
    masses = length * t
    coordinates = segments[:, :, axis]
    midpoint = coordinates.mean(axis=1)
    area = masses.sum()
    centroid = masses @ midpoint / area
    inertia = masses @ ((midpoint - centroid) ** 2 + delta[:, axis] ** 2 / 12)
    face = abs(delta[:, 1 - axis] / length) * t / 2
    low = np.min(coordinates.min(axis=1) - face)
    high = np.max(coordinates.max(axis=1) + face)
    return area, centroid, inertia, low, high


def effective_modulus(sec, e, axis, sign, stress, compression_only, lip, *, trace=None):
    extents = sec.fibres[:, axis] * sign
    neutral = 0.0
    for _ in range(60):
        distance = extents - neutral * sign
        fibre = distance.max() if compression_only else abs(distance).max()
        slope = sign * stress / fibre
        _, center, inertia, low, high = effective_properties(sec, e, -slope * neutral, slope, axis, lip, trace=trace)
        if abs(center - neutral) <= 1e-6:
            comp = high - center if sign > 0 else center - low
            radius = comp if compression_only else max(high - center, center - low)
            if trace is not None:
                trace.update(I_mm4=float(inertia), fibre_mm=float(radius))
            return float(inertia / radius)
        neutral = center
    raise WidthMethodLimit("linha neutra da seção efetiva não convergiu")


_SIMPLE = {"U Formado", "Z Formado"}
_STIFFENED = {"C Formado", "Z90 Formado"}
_TAB10_SIMPLE = (4.25, 4.52, 4.33, 3.71, 2.88, 2.17, 1.67, 1.32, 1.06, 0.88)
_TAB10_LIPPED = (6.04, 5.73, 5.55, 5.40, 5.26, 5.11, 4.89, 4.56, 4.10)
_TAB13_SIMPLE = (18.4, 9.6, 5.6, 3.6, 2.6, 1.9, 1.5, 1.2, 1.0)
_TAB13_LIPPED = (
    (32, 25.8, 21.2),
    (29.3, 23.8, 19.7),
    (24.8, 20.7, 18.2),
    (18.7, 17.6, 16),
    (13.6, 13.3, 13),
    (10.2, 10.1, 10.1),
    (7.9, 7.9, 7.9),
    (6.2, 6.3, 6.3),
    (5.1, 5.1, 5.1),
)
_TAB11 = (
    (0.08, 0.04, 0.04, 0.03, 0.02),
    (0.15, 0.06, 0.06, 0.04, 0.03),
    (0.22, 0.1, 0.08, 0.06, 0.05),
    (0.27, 0.12, 0.1, 0.07, 0.06),
    (0.27, 0.15, 0.12, 0.07, 0.06),
    (0.27, 0.15, 0.12, 0.08, 0.06),
    (0.27, 0.15, 0.12, 0.08, 0.07),
    (0.27, 0.15, 0.12, 0.08, 0.07),
    (0.27, 0.15, 0.12, 0.08, 0.07),
)
_TAB14 = (
    (0.25, 0.12, 0.1, 0.06, 0.05),
    (0.25, 0.12, 0.1, 0.06, 0.05),
    (0.22, 0.12, 0.09, 0.06, 0.05),
    (0.22, 0.11, 0.09, 0.06, 0.05),
    (0.20, 0.11, 0.09, 0.06, 0.05),
    (0.20, 0.10, 0.09, 0.06, 0.05),
    (0.20, 0.10, 0.09, 0.06, 0.05),
    (0.19, 0.10, 0.09, 0.06, 0.05),
    (0.19, 0.10, 0.09, 0.06, 0.05),
)


def _interpolate(axis, values, x):
    if axis[0] - 1e-10 <= x <= axis[-1] + 1e-10:
        return float(np.interp(x, axis, values))
    return None


def tabulated_local_stress(family, g, e, nu, bending=False):
    eta, mu = g["bf"] / g["d"], g.get("c", 0.0) / g["d"]
    eta_grid = np.arange(2, 11) / 10
    if family in _SIMPLE:
        if bending:
            k = _interpolate(eta_grid, _TAB13_SIMPLE, eta)
        else:
            k = _interpolate(np.arange(1, 11) / 10, _TAB10_SIMPLE, eta)
    elif 0.1 - 1e-12 <= mu <= 0.3 + 1e-12 and family in (_STIFFENED | {"Cartola Formado"}):
        if bending and family not in _STIFFENED:
            return None
        values = [np.interp(mu, (0.2, 0.25, 0.3), row) for row in _TAB13_LIPPED] if bending else _TAB10_LIPPED
        k = _interpolate(eta_grid, values, eta)
    else:
        return None
    return None if k is None else k * pi**2 * e / (12 * (1 - nu**2) * (g["d"] / g["t"]) ** 2)


def distortional_exempt(family, g, bending=False):
    if family not in _STIFFENED:
        return False
    eta, web = g["bf"] / g["d"], g["d"] / g["t"]
    if not 50 <= web <= 250:
        return False
    thresholds = [np.interp(web, (50, 100, 125, 200, 250), row) for row in (_TAB14 if bending else _TAB11)]
    minimum = _interpolate(np.arange(2, 11) / 5, thresholds, eta)
    return minimum is not None and g["c"] / g["d"] >= minimum
