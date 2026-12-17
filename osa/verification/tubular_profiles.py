"""Member checks for tubular steel sections.

Cold-formed square and rectangular tubes follow ABNT NBR 14762:2010. Circular
tubes follow the tubular provisions in ABNT NBR 8800:2024. Connection rupture
is intentionally kept outside the member checks because connection geometry
is not part of the structural model.
"""

from __future__ import annotations

from math import inf, isfinite, pi, sqrt

from osa.sections import calculate_section_properties
from osa.verification.calculation_properties import calculation_property
from osa.verification.cold_formed_tension import tension_resistance
from osa.verification.restraints import restraint_lengths

FAMILIES = frozenset({"Tubular Circular", "Tubular Quadrado", "Tubular Retangular"})
RECTANGULAR_FAMILIES = frozenset({"Tubular Quadrado", "Tubular Retangular"})

GAMMA_A1 = 1.10
MIN_FORCE_KN = 0.001
MIN_MOMENT_KN_M = 0.001
MIN_SHEAR_KN = 0.001
MIN_TORQUE_KN_M = 0.001

MEMORIAL_KEYS = (
    "axial_tension", "axial_compression", "flexion_y", "flexion_z", "torsion",
    "shear_y", "shear_z", "flexao_obliqua", "flexotracao", "flexocompressao",
    "moment_shear", "torsion_interaction",
)
CHECK_KEYS = MEMORIAL_KEYS

RULES = {
    "axial_tension": ("Tração axial", "9.6"),
    "axial_compression": ("Compressão axial", "9.7"),
    "flexion_y": ("Flexão em y", "9.8.2"),
    "flexion_z": ("Flexão em z", "9.8.2"),
    "shear_y": ("Cortante em y", "9.8.3"),
    "shear_z": ("Cortante em z", "9.8.3"),
    "moment_shear": ("Cortantes simultâneos", "9.8.3"),
    "flexao_obliqua": ("Flexão oblíqua", "9.9"),
    "flexotracao": ("Flexotração", "9.9"),
    "flexocompressao": ("Flexocompressão", "9.9"),
    "torsion": ("Torção", "NBR 8800:2024, 5.5.2.1"),
    "torsion_interaction": ("Interação com torção", "NBR 8800:2024, 5.5.2.2"),
}
CIRCULAR_RULES = {
    "axial_tension": ("Tração axial", "5.2"),
    "axial_compression": ("Compressão axial", "5.3.2–5.3.4.3"),
    "flexion_y": ("Flexão em y", "5.4.2; Anexo D, D.2.6"),
    "flexion_z": ("Flexão em z", "5.4.2; Anexo D, D.2.6"),
    "shear_y": ("Cortante em y", "5.4.3.6"),
    "shear_z": ("Cortante em z", "5.4.3.6"),
    "moment_shear": ("Cortantes simultâneos", "5.5.1.3; 5.5.2.3-b/d"),
    "flexao_obliqua": ("Flexão oblíqua", "5.5.1.2"),
    "flexotracao": ("Flexotração", "5.5.1.2"),
    "flexocompressao": ("Flexocompressão", "5.5.1.2"),
    "torsion": ("Torção", "5.5.2.1.2"),
    "torsion_interaction": ("Interação com torção", "5.5.2.2"),
}


def _dimension(geometry, *names):
    for name in names:
        value = geometry.get(name, geometry.get(f"{name}_mm"))
        if value is not None:
            value = float(value)
            if not isfinite(value) or value <= 0.0:
                raise ValueError(f"a dimensão {name} deve ser positiva")
            return value
    raise ValueError(f"dimensão '{names[0]}' ausente na seção")


def _tube_section(member):
    family = member.section
    source = member.geometry_dict()
    if family == "Tubular Circular":
        diameter = _dimension(source, "D", "d", "De")
        thickness = _dimension(source, "t")
        dimensions = {"D": diameter, "t": thickness}
        width = height = diameter
        flat_width = flat_height = None
    else:
        thickness = _dimension(source, "t")
        width = _dimension(source, "b", "bf")
        height = width if family == "Tubular Quadrado" else _dimension(source, "h", "d")
        if width <= 4.0 * thickness or height <= 4.0 * thickness:
            raise ValueError("as dimensões externas do tubo devem ser maiores que 4t")
        dimensions = {"b": width, "h": height, "t": thickness}
        flat_width = width - 4.0 * thickness
        flat_height = height - 4.0 * thickness
    if family == "Tubular Circular" and diameter <= 2.0 * thickness:
        raise ValueError("o diâmetro externo deve ser maior que 2t")

    section = calculate_section_properties(family, dimensions)
    area_cm2 = section.area_mm2 / 100.0
    iy_cm4 = section.iy_mm4 / 10_000.0
    iz_cm4 = section.iz_mm4 / 10_000.0
    j_cm4 = section.j_mm4 / 10_000.0
    if family == "Tubular Circular":
        wy_cm3 = wz_cm3 = iy_cm4 / (diameter / 20.0)
        inner_diameter = diameter - 2.0 * thickness
        zp_cm3 = (diameter**3 - inner_diameter**3) / 6_000.0
        ry_cm = rz_cm = sqrt(iy_cm4 / area_cm2)
        r0_cm = sqrt(ry_cm**2 + rz_cm**2)
    else:
        wy_cm3 = iy_cm4 / (height / 20.0)
        wz_cm3 = iz_cm4 / (width / 20.0)
        zp_cm3 = None
        ry_cm = sqrt(iy_cm4 / area_cm2)
        rz_cm = sqrt(iz_cm4 / area_cm2)
        r0_cm = sqrt(ry_cm**2 + rz_cm**2)
    if min(area_cm2, iy_cm4, iz_cm4, j_cm4, wy_cm3, wz_cm3, ry_cm, rz_cm) <= 0.0:
        raise ValueError("propriedades geométricas inválidas")
    return {
        "family": family, "dimensions": dimensions,
        "D_mm": width if family == "Tubular Circular" else None,
        "b_mm": width, "h_mm": height, "t_mm": thickness,
        "flat_b_mm": flat_width, "flat_h_mm": flat_height,
        "Ag_cm2": area_cm2, "Iy_cm4": iy_cm4, "Iz_cm4": iz_cm4,
        "J_cm4": j_cm4, "Wy_cm3": wy_cm3, "Wz_cm3": wz_cm3,
        "Zp_cm3": zp_cm3, "ry_cm": ry_cm, "rz_cm": rz_cm,
        "r0_cm": r0_cm,
    }


def _base(element, model, results):
    members = [model.bars.get(name) for name in element.member_names]
    if not members or any(member is None for member in members):
        raise ValueError("barra não encontrada no modelo")
    family = members[0].section
    if family not in FAMILIES or any(member.section != family for member in members):
        raise ValueError("o grupo deve conter apenas tubos da mesma família")
    if any(not member.section_geometry for member in members):
        raise ValueError("geometria da seção incompleta")
    if len({(member.profile, member.section_geometry, member.material) for member in members}) != 1:
        raise ValueError("grupo com seções ou materiais diferentes")
    if not results or any(
        member.name not in result.member_results
        for result in results for member in members
    ):
        raise ValueError("resultados de análise indisponíveis")
    material = model.materials.get(members[0].material, ())
    if len(material) < 6:
        raise ValueError("propriedades do material não definidas")
    e, g, nu, fy, fu = (
        float(material[index]) / 10_000.0 for index in (0, 1, 2, 4, 5)
    )
    if min(e, g, fy, fu) <= 0.0 or not 0.0 < nu < 0.5:
        raise ValueError("propriedades do material inválidas")
    section = _tube_section(members[0])
    # The model's local y and z axes are the principal axes of these symmetric
    # sections. Iy/Iz are reported in the same axes as moment_y/moment_z.
    lengths = restraint_lengths(
        model, element, results,
        {"Iy": section["Iz_cm4"], "tw": section["t_mm"] / 10.0},
    )
    ly, lz, lt, lb = (
        float(lengths.lengths_m[key]) * 100.0 for key in ("Ly", "Lz", "Lt", "Lb")
    )
    if min(ly, lz, lt, lb) <= 0.0:
        raise ValueError("comprimentos de flambagem devem ser positivos")
    # Normative Cb=1.0 is permitted and conservative. Existing explicit
    # calculation-property overrides are honored for each bending axis.
    cb_y = calculation_property(model, element, "Cby", None)
    cb_z = calculation_property(model, element, "Cbz", None)
    cb = calculation_property(model, element, "Cb", 1.0)
    cb_y = cb if cb_y is None else cb_y
    cb_z = cb if cb_z is None else cb_z
    if min(cb_y, cb_z) <= 0.0:
        raise ValueError("Cb deve ser positivo")
    return members, section, e, g, nu, fy, fu, lengths, (ly, lz, lt, lb), (cb_y, cb_z)


def _euler_values(section, e, g, lengths_cm):
    ly, lz, _lt, _lb = lengths_cm
    ney = pi**2 * e * section["Iy_cm4"] / ly**2
    nez = pi**2 * e * section["Iz_cm4"] / lz**2
    # Cw is zero for the circular tube model and omitted for the closed
    # rectangular section. Omitting positive warping stiffness is conservative.
    net = g * section["J_cm4"] / section["r0_cm"]**2
    return ney, nez, net, min(ney, nez, net)


def _compression_reduction(lambda0):
    return 0.658 ** lambda0**2 if lambda0 <= 1.5 else 0.877 / lambda0**2


def _rect_local_k(eta):
    if not 0.1 <= eta <= 1.0:
        raise ValueError("a relação entre as partes planas do tubo deve estar entre 0,1 e 1,0")
    # NBR 14762:2010, Table 9, case d, closed rectangular tube with a
    # continuous longitudinal seam. Used for the compression MSE route.
    return 6.6 - 5.8 * eta + 8.6 * eta**2 - 5.4 * eta**3


def _rect_bending_local_k(eta):
    if not 0.1 <= eta <= 1.0:
        raise ValueError("a relação entre as partes planas do tubo deve estar entre 0,1 e 1,0")
    # NBR 14762:2010, Table 12, case c, for bending about the major axis.
    return 14.5 + 178.0 * eta - 602.0 * eta**2 + 649.0 * eta**3 - 234.0 * eta**4


def _compression_capacity(section, family, e, g, nu, fy, lengths_cm, euler):
    area = section["Ag_cm2"]
    lambda0 = sqrt(max(0.0, area * fy / euler))
    chi = _compression_reduction(lambda0)
    if family == "Tubular Circular":
        diameter, thickness = section["D_mm"], section["t_mm"]
        ratio = diameter / thickness
        limit = 0.45 * e / fy
        if ratio <= 0.11 * e / fy:
            effective_area = area
        else:
            effective_area = (
                0.038 * e / (ratio * fy) + 2.0 / 3.0
            ) * area
        gamma, clause = GAMMA_A1, "NBR 8800:2024, 5.3.2–5.3.4.3"
        local_data = {
            "D_t": ratio, "D_t_elastic_limit": 0.11 * e / fy,
            "D_t_limit": limit,
            "applicable": ratio <= limit,
        }
    else:
        flat_b, flat_h, thickness = (
            section["flat_b_mm"] / 10.0,
            section["flat_h_mm"] / 10.0,
            section["t_mm"] / 10.0,
        )
        smaller, larger = min(flat_b, flat_h), max(flat_b, flat_h)
        k_local = _rect_local_k(smaller / larger)
        n_local = (
            k_local * pi**2 * e * area
            / (12.0 * (1.0 - nu**2) * (larger / thickness) ** 2)
        )
        lambda_p = sqrt(max(0.0, chi * area * fy / n_local))
        if lambda_p <= 0.776:
            effective_area = area
        else:
            effective_area = area * (1.0 - 0.15 / lambda_p**0.8) / lambda_p**0.8
        gamma, clause = 1.20, "NBR 14762:2010, 9.7.2"
        local_data = {
            "k_local": k_local, "N_local_kn": n_local,
            "lambda_p_local": lambda_p,
            "b_t_max": max(flat_b, flat_h) / thickness,
            "b_t_limit": 500.0,
            "applicable": max(flat_b, flat_h) / thickness <= 500.0,
        }
    capacity = chi * effective_area * fy / gamma
    ney, nez, net, _ = _euler_values(section, e, g, lengths_cm)
    return capacity, {
        **local_data, "Ag_cm2": area, "Aef_cm2": effective_area,
        "E_kn_cm2": e, "G_kn_cm2": g, "nu": nu, "fy_kn_cm2": fy,
        "lambda0": lambda0, "chi": chi, "Ne_kn": euler,
        "Ney_kn": ney, "Nez_kn": nez, "Net_kn": net,
        "gamma_a1": gamma, "Nc_Rd_kn": capacity, "clause": clause,
    }


def _rect_bending_capacities(section, e, g, nu, fy, lengths_cm, cbs):
    flat_b = section["flat_b_mm"]
    flat_h = section["flat_h_mm"]
    thickness = section["t_mm"] / 10.0
    b_flat, h_flat = flat_b / 10.0, flat_h / 10.0
    largest_flat = max(b_flat, h_flat)
    smaller_flat = min(b_flat, h_flat)
    eta = smaller_flat / largest_flat
    major_axis = "y" if section["Iy_cm4"] >= section["Iz_cm4"] else "z"
    lb = lengths_cm[3]
    n_ltb_y = pi**2 * e * section["Iy_cm4"] / lb**2
    n_ltb_z = pi**2 * e * section["Iz_cm4"] / lb**2
    output = {}
    for axis, w, euler_lateral, cb in (
        ("y", section["Wy_cm3"], n_ltb_z, cbs[0]),
        ("z", section["Wz_cm3"], n_ltb_y, cbs[1]),
    ):
        # Table 12, case c applies to bending about the major axis. For
        # minor-axis bending use kℓ=4, the conservative simply-supported AA
        # plate value, without extending case c beyond its stated scope.
        k_local = _rect_bending_local_k(eta) if axis == major_axis else 4.0
        m_local = (
            k_local * pi**2 * e * w
            / (12.0 * (1.0 - nu**2) * (largest_flat / thickness) ** 2)
        )
        lambda_local = sqrt(max(0.0, w * fy / m_local))
        if lambda_local <= 0.673:
            w_effective = w
        else:
            w_effective = w * (1.0 - 0.22 / lambda_local) / lambda_local
        m_local_rd = w_effective * fy / GAMMA_A1

        me = cb * sqrt(max(0.0, euler_lateral * g * section["J_cm4"]))
        lambda0 = sqrt(max(0.0, w * fy / me)) if me > 0.0 else inf
        chi_flt = (
            1.0 if lambda0 <= 0.6 else
            1.11 * (1.0 - 0.278 * lambda0**2) if lambda0 < 1.336 else
            1.0 / lambda0**2
        )
        lambda_ltb_local = sqrt(max(0.0, chi_flt * w * fy / m_local))
        if lambda_ltb_local <= 0.673:
            wc_effective = w
        else:
            wc_effective = w * (1.0 - 0.22 / lambda_ltb_local) / lambda_ltb_local
        m_ltb_rd = chi_flt * wc_effective * fy / GAMMA_A1
        capacity = min(m_local_rd, m_ltb_rd)
        output[axis] = {
            f"M{axis.upper()}_Rd_kn_cm": capacity,
            f"M{axis.upper()}_Rd_local_kn_cm": m_local_rd,
            f"M{axis.upper()}_Rd_ltb_kn_cm": m_ltb_rd,
            f"W{axis.upper()}_cm3": w,
            "Wef_cm3": w_effective,
            "Wc_ef_cm3": wc_effective,
            "M_local_kn_cm": m_local,
            "lambda_local": lambda_local,
            "lambda_ltb": lambda0,
            "chi_flt": chi_flt,
            "Me_kn_cm": me,
            "k_local": k_local,
            "eta": eta,
            "bw_mm": largest_flat * 10.0,
            "Cb": cb, "Lb_cm": lb,
            "applicable": max(flat_b, flat_h) / thickness <= 500.0,
        }
    return output


def _circular_bending_capacity(section, e, fy):
    diameter, thickness = section["D_mm"], section["t_mm"]
    ratio = diameter / thickness
    w = section["Wy_cm3"]
    mpl = section["Zp_cm3"] * fy
    lambda_p = 0.07 * e / fy
    lambda_r = 0.31 * e / fy
    if ratio <= lambda_p:
        mn = mpl
        branch = "plástico"
    elif ratio <= lambda_r:
        mn = (0.021 * e / ratio + fy) * w
        branch = "intermediário"
    else:
        mn = 0.33 * e / ratio * w
        branch = "parede esbelta"
    return mn / GAMMA_A1, {
        "D_t": ratio, "lambda_p": lambda_p, "lambda_r": lambda_r,
        "E_kn_cm2": e, "fy_kn_cm2": fy,
        "Mpl_kn_cm": mpl, "Zp_cm3": section["Zp_cm3"],
        "W_cm3": w, "Mn_kn_cm": mn,
        "MRd_kn_cm": mn / GAMMA_A1, "gamma_a1": GAMMA_A1,
        "branch": branch, "clause": "NBR 8800:2024, Anexo D, D.2.6",
    }


def _rect_shear_capacity(h_flat_mm, thickness_mm, e, fy):
    h, thickness = h_flat_mm / 10.0, thickness_mm / 10.0
    kv = 5.0
    ratio = h / thickness
    if ratio <= 1.08 * sqrt(e * kv / fy):
        per_wall = 0.60 * fy * h * thickness / 1.10
        branch = "escoamento"
    elif ratio <= 1.4 * sqrt(e * kv / fy):
        per_wall = 0.65 * thickness**2 * sqrt(kv * fy * e) / 1.10
        branch = "transição"
    else:
        per_wall = 0.905 * e * kv * thickness**3 / (h * 1.10)
        branch = "flambagem local por cisalhamento"
    # NBR 14762:2010, 9.8.3: each of the two opposite walls resists its share.
    return 2.0 * per_wall, {
        "h_flat_cm": h, "t_cm": thickness, "kv": kv,
        "V_per_wall_kn": per_wall, "V_Rd_kn": 2.0 * per_wall,
        "branch": branch, "gamma_a1": 1.10,
    }


def _circular_shear_capacity(section, e, fy, length_cm):
    diameter, thickness = section["D_mm"] / 10.0, section["t_mm"] / 10.0
    ratio = diameter / thickness
    lv = max(length_cm, 1e-9)
    tau_1_elastic = 1.60 * e / sqrt((lv / diameter) * ratio**1.25)
    tau_2_elastic = 0.78 * e / ratio**1.5
    tau_1 = min(tau_1_elastic, 0.60 * fy)
    tau_2 = min(tau_2_elastic, 0.60 * fy)
    tau_cr = max(tau_1, tau_2)
    tau_e = max(tau_1_elastic, tau_2_elastic)
    lambda0_shear = sqrt(0.60 * fy / tau_e)
    chi_shear = _compression_reduction(lambda0_shear)
    tau_yield_rd = 0.60 * fy / GAMMA_A1
    tau_stability_rd = 0.60 * chi_shear * fy / GAMMA_A1
    capacity = 0.5 * tau_cr * section["Ag_cm2"] / GAMMA_A1
    return capacity, {
        "D_cm": diameter, "t_cm": thickness, "Lv_cm": lv,
        "E_kn_cm2": e, "fy_kn_cm2": fy, "D_t": ratio,
        "tau_1_elastic_kn_cm2": tau_1_elastic,
        "tau_2_elastic_kn_cm2": tau_2_elastic,
        "tau_e_kn_cm2": tau_e, "lambda0_shear": lambda0_shear,
        "chi_shear": chi_shear,
        "tau_yield_rd_kn_cm2": tau_yield_rd,
        "tau_stability_rd_kn_cm2": tau_stability_rd,
        "tau_cr_kn_cm2": tau_cr, "tau_1_kn_cm2": tau_1,
        "tau_2_kn_cm2": tau_2, "Ag_cm2": section["Ag_cm2"],
        "V_Rd_kn": capacity, "gamma_a1": GAMMA_A1,
    }


def _torsion_capacity(section, family, e, fy, length_cm):
    if family == "Tubular Circular":
        diameter, thickness = section["D_mm"] / 10.0, section["t_mm"] / 10.0
        ratio = diameter / thickness
        wt = pi * (diameter - thickness) ** 2 * thickness / 2.0
        torsion_1 = min(
            1.23 * wt * e / (ratio**1.25 * sqrt(max(length_cm / diameter, 1e-12))),
            0.60 * wt * fy,
        )
        torsion_2 = min(0.60 * wt * e / ratio**1.5, 0.60 * wt * fy)
        capacity = max(torsion_1, torsion_2) / GAMMA_A1
        return capacity, {
            "WT_cm3": wt, "T_Rd_kn_cm": capacity,
            "T_branch_1_kn_cm": torsion_1 / GAMMA_A1,
            "T_branch_2_kn_cm": torsion_2 / GAMMA_A1,
            "D_t": ratio, "L_cm": length_cm,
            "E_kn_cm2": e, "fy_kn_cm2": fy,
            "clause": "NBR 8800:2024, 5.5.2.1.2",
        }

    b, h, thickness = (
        section["b_mm"] / 10.0,
        section["h_mm"] / 10.0,
        section["t_mm"] / 10.0,
    )
    h_flat = max(section["flat_b_mm"], section["flat_h_mm"]) / 10.0
    ratio = h_flat / thickness
    wt = 2.0 * (b - thickness) * (h - thickness) * thickness - 4.5 * (4.0 - pi) * thickness**3
    if wt <= 0.0:
        raise ValueError("módulo de resistência à torção inválido")
    yield_limit = 2.45 * sqrt(e / fy)
    local_limit = 3.07 * sqrt(e / fy)
    if ratio <= yield_limit:
        nominal = 0.60 * wt * fy
        branch = "escoamento"
    elif ratio <= local_limit:
        nominal = 0.60 * wt * fy * yield_limit / ratio
        branch = "transição"
    elif ratio <= 260.0:
        nominal = 0.46 * pi**2 * wt * e / ratio**2
        branch = "instabilidade por torção"
    else:
        raise ValueError("h/t excede 260; resistência à torção fora dos limites da NBR 8800:2024")
    capacity = nominal / GAMMA_A1
    return capacity, {
        "WT_cm3": wt, "T_Rd_kn_cm": capacity,
        "h_flat_cm": h_flat, "t_cm": thickness, "h_t": ratio,
        "branch": branch, "clause": "NBR 8800:2024, 5.5.2.1.3",
    }


def _critical_result(candidates, label, parameters, demand_key, resistance_key, units="kn"):
    if not candidates:
        return {
            "status": "not_applicable", "detail": "nenhuma solicitação relevante nesta verificação",
            "utilization": None, "parameters": parameters, "combinations": [],
        }
    governing = max(candidates, key=lambda item: item["utilization"])
    return {
        "status": "checked", "detail": "", "utilization": governing["utilization"],
        "critical_check": label,
        "critical_combination": governing["combination"],
        "critical_member": governing["member"],
        "applied_" + units: governing["applied"],
        "parameters": parameters,
        "combinations": candidates,
    }


def _sample_rows(results, members):
    for result in results:
        for member in members:
            for sample in result.member_results[member.name].get("samples", ()):
                yield result.load_reference, member, sample


def _candidate(combination, member, applied, resistance):
    ratio = abs(applied) / resistance if resistance > 0.0 else inf
    return {
        "combination": combination, "member": member.name,
        "applied": applied, "applied_kn": applied, "resistance_kn": resistance,
        "utilization": ratio,
        "status": "APROVADO" if ratio <= 1.0 else "REPROVADO",
    }


def _not_checked(detail):
    return {key: {"status": "not_checked", "detail": detail, "utilization": None}
            for key in CHECK_KEYS}


def _no_simultaneous_shear():
    return {"status": "not_applicable", "utilization": None,
            "detail": "Não houve cortantes simultâneos nos dois eixos."}


def _calculator_summary(checks, family):
    """Use the calculator's order for ties and its labels for all model views."""
    rules = CIRCULAR_RULES if family == "Tubular Circular" else RULES
    visible = {key: checks[key] for key in MEMORIAL_KEYS}
    for key, item in visible.items():
        if item.get("status") in {"APROVADO", "REPROVADO"}:  # Stored interactions
            item["status"] = "checked"
        if item.get("status") == "checked":
            item["critical_check"] = rules[key][0]
    controlling = max(
        (item for item in visible.values()
         if item.get("status") == "checked" and item.get("utilization") is not None),
        key=lambda item: item["utilization"], default=None,
    )
    pending = [item for item in visible.values() if item.get("status") == "not_checked"]
    summary = dict(controlling or {})
    if pending and (not controlling or controlling["utilization"] <= 1.0):
        summary.update(status="not_checked", detail="; ".join(item.get("detail", "") for item in pending))
        summary.setdefault("utilization", None)
    elif not controlling:
        summary.update(status="checked", utilization=0.0,
                       detail="Nenhuma solicitação nas combinações analisadas; utilização considerada nula.")
    summary["checks"] = visible
    return summary


def restore_tube_summary(summary):
    """Rebuild legacy tube summaries from saved checks without rerunning analysis."""
    family = (summary.get("section_parameters") or {}).get("family")
    if family not in FAMILIES:
        return
    for individual in (summary.get("individual_results") or {}).values():
        restore_tube_summary(individual)
    checks = summary.get("checks") or {}
    if "width_thickness" not in checks or not all(key in checks for key in MEMORIAL_KEYS):
        return
    if family in RECTANGULAR_FAMILIES:
        if "simultaneous_shear" in summary:
            checks["moment_shear"] = summary.pop("simultaneous_shear") or _no_simultaneous_shear()
        else:
            checks["moment_shear"] = {
                "status": "not_checked", "utilization": None,
                "detail": "Verifique o perfil para atualizar os cortantes simultâneos.",
            }
    metadata = {key: summary[key] for key in (
        "first_combination", "standard", "notes", "scope_warnings", "torsion_summary",
        "lengths_m", "section_parameters", "material_parameters", "individual_results",
    ) if key in summary}
    summary.clear()
    summary.update(metadata, **_calculator_summary(checks, family))


def verify_tubular(element, model, results=None):
    """Run the selected standard's member checks for one tube/group."""
    results = tuple(results if results is not None else getattr(model, "analysis_results", ()))
    try:
        members, section, e, g, nu, fy, fu, _restraints, lengths_cm, cbs = _base(
            element, model, results,
        )
        family = section["family"]
        check_net_rupture = True
        net_area_override = (
            calculation_property(model, element, "An0", None)
            if check_net_rupture else None
        )
        tension_ct = (
            calculation_property(model, element, "Ct", 1.0)
            if family == "Tubular Circular" else 1.0
        )
        _, _, _, euler = _euler_values(section, e, g, lengths_cm)
        compression_error = None
        try:
            compression_rd, compression_parameters = _compression_capacity(
                section, family, e, g, nu, fy, lengths_cm, euler,
            )
        except ValueError as error:
            compression_error = str(error)
            compression_rd, compression_parameters = None, {"clause": compression_error}
        tension_area_net = (
            float(net_area_override) / 100.0
            if net_area_override is not None else section["Ag_cm2"]
        )
        tension_area_effective = tension_area_net * tension_ct
        tension_capacity = tension_resistance(
            section["Ag_cm2"] * 100.0, tension_area_effective * 100.0,
            fy * 10.0, fu * 10.0,
        )
        tension_gross_rd = tension_capacity.gross_yield_kn
        tension_net_rd = tension_capacity.net_fracture_kn
        tension_rd = min(tension_gross_rd, tension_net_rd)
        bending_error = None
        if family == "Tubular Circular":
            bending_rd, bending_parameters = _circular_bending_capacity(section, e, fy)
            bending_parameters["applicable"] = (
                section["D_mm"] / section["t_mm"] <= 0.45 * e / fy
            )
            my_rd = mz_rd = bending_rd
            my_parameters = mz_parameters = bending_parameters
        else:
            try:
                bending = _rect_bending_capacities(section, e, g, nu, fy, lengths_cm, cbs)
                my_rd, mz_rd = bending["y"]["MY_Rd_kn_cm"], bending["z"]["MZ_Rd_kn_cm"]
                my_parameters, mz_parameters = bending["y"], bending["z"]
                bending_parameters = {
                    "applicable": all(item.get("applicable", True) for item in bending.values()),
                }
            except ValueError as error:
                bending_error = str(error)
                my_rd = mz_rd = None
                my_parameters = mz_parameters = {"clause": bending_error}
                bending_parameters = {"applicable": False}

        group_length_cm = sum(
            sqrt(
                (model.nodes[member.end_node].x - model.nodes[member.start_node].x) ** 2
                + (model.nodes[member.end_node].y - model.nodes[member.start_node].y) ** 2
                + (model.nodes[member.end_node].z - model.nodes[member.start_node].z) ** 2
            ) * 100.0
            for member in members
        )
        if family == "Tubular Circular":
            shear_rd, shear_parameters = _circular_shear_capacity(section, e, fy, group_length_cm)
        else:
            shear_y_rd, shear_y_parameters = _rect_shear_capacity(
                section["flat_b_mm"], section["t_mm"], e, fy,
            )
            shear_z_rd, shear_z_parameters = _rect_shear_capacity(
                section["flat_h_mm"], section["t_mm"], e, fy,
            )
        try:
            torsion_rd, torsion_parameters = _torsion_capacity(
                section, family, e, fy, group_length_cm,
            )
        except ValueError as error:
            torsion_rd, torsion_parameters = None, {"clause": str(error)}
        # Circular compression uses NBR 8800; square/rectangular compression
        # uses NBR 14762. Keep one equation family per section type.
        standard = (
            "NBR 8800:2024" if family == "Tubular Circular"
            else "NBR 14762:2010 e NBR 8800:2024"
        )
        notes = [
            ("Tração: considerados escoamento da seção bruta e ruptura da seção líquida fora da ligação; "
             "An0 usa o parâmetro de cálculo ou, quando vazio, Ag. Ruptura efetiva na ligação não verificada."
             if family in RECTANGULAR_FAMILIES else
             f"Tração conforme NBR 8800:2024, 5.2, com Ae=Ct·An0, An0=Ag quando não informado e Ct={tension_ct:.3g}; ruptura efetiva na ligação não verificada."),
            "A resistência à torção e sua interação seguem ABNT NBR 8800:2024; ligações permanecem fora do escopo.",
        ]
        if family in RECTANGULAR_FAMILIES:
            notes.append(
                "Hipótese de fabricação: tubo quadrado ou retangular com solda de costura contínua (NBR 14762:2010, Tabelas 9 e 12, caso c/d)."
            )
            notes.append("Foi adotado Cb=1,0; valor conservador admitido pela NBR 14762:2010, 9.8.2.2.")
            notes.append("A constante de empenamento positiva foi omitida no cálculo de flambagem torsional, de forma conservadora.")
        else:
            notes.append(
                "Considerada a espessura nominal informada; o fornecimento deve atender à tolerância mínima de 95% prevista na NBR 8800:2024, 5.1.3."
            )

        checks = {}
        tension_candidates, compression_candidates = [], []
        my_candidates, mz_candidates, vy_candidates, vz_candidates = [], [], [], []
        biaxial, flexotension, flexocompression = [], [], []
        torsion_candidates, torsion_interactions = [], []
        peak_torque = None
        circular_biaxial_shear = []
        simultaneous_shear = None
        first_combination = None
        compression_demand_outside_domain = False
        bending_demand_outside_domain = False
        torsion_demand_outside_domain = False
        max_flat_ratio = max(
            section["flat_b_mm"] / section["t_mm"],
            section["flat_h_mm"] / section["t_mm"],
        ) if family in RECTANGULAR_FAMILIES else None
        compression_outside_domain = (
            compression_rd is None or not compression_parameters.get("applicable", True)
        )
        bending_outside_domain = (
            bending_error is not None
            or not bending_parameters.get("applicable", True)
            or (family in RECTANGULAR_FAMILIES and max_flat_ratio > 500.0)
        )

        for combination, member, sample in _sample_rows(results, members):
            if first_combination is None:
                first_combination = combination
            axial = float(sample.get("axial", 0.0))
            moment_y = abs(float(sample.get("moment_y", 0.0))) * 100.0
            moment_z = abs(float(sample.get("moment_z", 0.0))) * 100.0
            shear_y = abs(float(sample.get("shear_y", 0.0)))
            shear_z = abs(float(sample.get("shear_z", 0.0)))
            torque = abs(float(sample.get("torque", 0.0))) * 100.0
            if peak_torque is None or torque > peak_torque[0]:
                peak_torque = (torque, combination, member.name)

            if axial <= -MIN_FORCE_KN:
                tension_candidates.append(_candidate(combination, member, axial, tension_rd))
            elif axial >= MIN_FORCE_KN:
                if compression_outside_domain:
                    compression_demand_outside_domain = True
                else:
                    compression_candidates.append(_candidate(combination, member, axial, compression_rd))

            if moment_y >= MIN_MOMENT_KN_M * 100.0 and not bending_outside_domain:
                my_candidates.append(_candidate(combination, member, moment_y, my_rd))
            if moment_z >= MIN_MOMENT_KN_M * 100.0 and not bending_outside_domain:
                mz_candidates.append(_candidate(combination, member, moment_z, mz_rd))
            if bending_outside_domain and (moment_y or moment_z):
                bending_demand_outside_domain = True
            if family == "Tubular Circular":
                if shear_y >= MIN_SHEAR_KN:
                    vy_candidates.append(_candidate(combination, member, shear_y, shear_rd))
                if shear_z >= MIN_SHEAR_KN:
                    vz_candidates.append(_candidate(combination, member, shear_z, shear_rd))
                if shear_y >= MIN_SHEAR_KN and shear_z >= MIN_SHEAR_KN:
                    circular_biaxial_shear.append({
                        "combination": combination, "member": member.name,
                        "V_y_sd_kn": shear_y, "V_z_sd_kn": shear_z,
                        "tau_sd_kn_cm2": 2.0 * sqrt(shear_y**2 + shear_z**2) / section["Ag_cm2"],
                        "torsion_ratio": (
                            inf if torque >= MIN_TORQUE_KN_M * 100.0 and torsion_rd is None else
                            torque / torsion_rd if torsion_rd else 0.0
                        ),
                    })
            else:
                if shear_y >= MIN_SHEAR_KN:
                    vy_candidates.append(_candidate(combination, member, shear_y, shear_y_rd))
                if shear_z >= MIN_SHEAR_KN:
                    vz_candidates.append(_candidate(combination, member, shear_z, shear_z_rd))

            moment_y_ratio = moment_y / my_rd if my_rd else 0.0
            moment_z_ratio = moment_z / mz_rd if mz_rd else 0.0
            shear_y_rd_value = shear_rd if family == "Tubular Circular" else shear_y_rd
            shear_z_rd_value = shear_rd if family == "Tubular Circular" else shear_z_rd
            shear_y_ratio = shear_y / shear_y_rd_value if shear_y_rd_value else 0.0
            shear_z_ratio = shear_z / shear_z_rd_value if shear_z_rd_value else 0.0

            # Use both shear components from the same station and combination.
            if family in RECTANGULAR_FAMILIES and min(shear_y, shear_z) >= MIN_SHEAR_KN:
                peak = max(shear_y_ratio, shear_z_ratio)
                if simultaneous_shear is None or peak > simultaneous_shear["utilization"]:
                    simultaneous_shear = {
                        "status": "checked", "critical_combination": combination,
                        "critical_member": member.name, "utilization": peak,
                        "parameters": {"V_y_sd_kn": shear_y, "V_z_sd_kn": shear_z,
                                       "V_y_rd_kn": shear_y_rd, "V_z_rd_kn": shear_z_rd,
                                       "x": sample.get("x")},
                    }

            if (not bending_outside_domain and moment_y >= MIN_MOMENT_KN_M * 100.0
                    and moment_z >= MIN_MOMENT_KN_M * 100.0):
                biaxial.append({
                    "combination": combination, "member": member.name,
                    "applied_my_kn_cm": moment_y, "applied_mz_kn_cm": moment_z,
                    "my_rd_kn_cm": my_rd, "mz_rd_kn_cm": mz_rd,
                    "ratio_y": moment_y_ratio, "ratio_z": moment_z_ratio,
                    "utilization": moment_y_ratio + moment_z_ratio,
                    "status": "APROVADO" if moment_y_ratio + moment_z_ratio <= 1.0 else "REPROVADO",
                })
            if axial <= -MIN_FORCE_KN and (moment_y or moment_z):
                if bending_outside_domain:
                    bending_demand_outside_domain = True
                else:
                    axial_ratio = abs(axial) / tension_rd
                    ratio = (
                        axial_ratio + (8.0 / 9.0) * (moment_y_ratio + moment_z_ratio)
                        if family == "Tubular Circular" and axial_ratio >= 0.2 else
                        axial_ratio / 2.0 + moment_y_ratio + moment_z_ratio
                        if family == "Tubular Circular" else
                        axial_ratio + moment_y_ratio + moment_z_ratio
                    )
                    flexotension.append({
                        "combination": combination, "member": member.name,
                        "utilization": ratio, "axial_ratio": axial_ratio,
                        "axial_sd_kn": abs(axial), "axial_rd_kn": tension_rd,
                        "applied_my_kn_cm": moment_y, "applied_mz_kn_cm": moment_z,
                        "my_rd_kn_cm": my_rd, "mz_rd_kn_cm": mz_rd,
                        "moment_y_ratio": moment_y_ratio, "moment_z_ratio": moment_z_ratio,
                        "interaction_case": (
                            "N/NRd + 8/9(M_y/M_yRd + M_z/M_zRd)"
                            if family == "Tubular Circular" and axial_ratio >= 0.2 else
                            "N/(2NRd) + M_y/M_yRd + M_z/M_zRd"
                            if family == "Tubular Circular" else "N/NRd + My/MRd + Mz/MRd"
                        ),
                        "status": "APROVADO" if ratio <= 1.0 else "REPROVADO",
                    })
            if axial >= MIN_FORCE_KN and (moment_y or moment_z):
                if compression_outside_domain or bending_outside_domain:
                    compression_demand_outside_domain |= compression_outside_domain
                    bending_demand_outside_domain |= bending_outside_domain
                else:
                    axial_ratio = axial / compression_rd
                    ratio = (
                        axial_ratio + (8.0 / 9.0) * (moment_y_ratio + moment_z_ratio)
                        if family == "Tubular Circular" and axial_ratio >= 0.2 else
                        axial_ratio / 2.0 + moment_y_ratio + moment_z_ratio
                        if family == "Tubular Circular" else
                        axial_ratio + moment_y_ratio + moment_z_ratio
                    )
                    flexocompression.append({
                        "combination": combination, "member": member.name,
                        "utilization": ratio, "axial_ratio": axial_ratio,
                        "axial_sd_kn": abs(axial), "axial_rd_kn": compression_rd,
                        "applied_my_kn_cm": moment_y, "applied_mz_kn_cm": moment_z,
                        "my_rd_kn_cm": my_rd, "mz_rd_kn_cm": mz_rd,
                        "moment_y_ratio": moment_y_ratio, "moment_z_ratio": moment_z_ratio,
                        "interaction_case": (
                            "N/NRd + 8/9(M_y/M_yRd + M_z/M_zRd)"
                            if family == "Tubular Circular" and axial_ratio >= 0.2 else
                            "N/(2NRd) + M_y/M_yRd + M_z/M_zRd"
                            if family == "Tubular Circular" else "N/NRd + My/MRd + Mz/MRd"
                        ),
                        "status": "APROVADO" if ratio <= 1.0 else "REPROVADO",
                    })
            if torque >= MIN_TORQUE_KN_M * 100.0:
                if torsion_rd is None:
                    torsion_demand_outside_domain = True
                    continue
                torsion_candidates.append(_candidate(combination, member, torque, torsion_rd))
                torque_ratio = torque / torsion_rd
                if torque_ratio > 0.20:
                    has_my = moment_y >= MIN_MOMENT_KN_M * 100.0
                    has_mz = moment_z >= MIN_MOMENT_KN_M * 100.0
                    has_vy = shear_y >= MIN_SHEAR_KN
                    has_vz = shear_z >= MIN_SHEAR_KN
                    # Clause 5.5.2.2 gives a one-axis interaction. When both
                    # orthogonal resultants act together, defer to 5.5.2.3.
                    axes_crossed = (has_my and has_vy) or (has_mz and has_vz)
                    unavailable_resistance = (
                        (axial >= MIN_FORCE_KN and compression_outside_domain)
                        or ((moment_y or moment_z) and bending_outside_domain)
                    )
                    if unavailable_resistance:
                        torsion_interactions.append({
                            "combination": combination, "member": member.name,
                            "status": "NAO_VERIFICADO", "utilization": None,
                            "detail": "interação não verificada porque a resistência axial ou à flexão não está disponível no domínio normativo",
                        })
                    elif (has_my and has_mz) or (has_vy and has_vz) or axes_crossed:
                        torsion_interactions.append({
                            "combination": combination, "member": member.name,
                            "status": "NAO_VERIFICADO", "utilization": None,
                            "detail": "torção com esforços simultâneos nos dois eixos requer a verificação por tensões de 5.5.2.3",
                        })
                    else:
                        nrd = tension_rd if axial < 0.0 else compression_rd
                        n_ratio = abs(axial) / nrd if abs(axial) >= MIN_FORCE_KN else 0.0
                        m_ratio = moment_y_ratio + moment_z_ratio
                        v_ratio = shear_y_ratio + shear_z_ratio
                        ratio = n_ratio + m_ratio + (v_ratio + torque_ratio) ** 2
                        torsion_interactions.append({
                            "combination": combination, "member": member.name,
                            "utilization": ratio, "axial_ratio": n_ratio,
                            "moment_ratio": m_ratio, "shear_ratio": v_ratio,
                            "torque_sd_kn_cm": torque, "torque_rd_kn_cm": torsion_rd,
                            "torsion_ratio": torque_ratio,
                            "status": "APROVADO" if ratio <= 1.0 else "REPROVADO",
                        })

        tension_note = (
            "Verificados escoamento da seção bruta e ruptura da seção líquida fora da ligação; "
            + ("adotado An0=Ag por não haver furos configurados. "
               if net_area_override is None else "adotado An0 informado nos parâmetros de cálculo. ")
            + (f"adotado Ct={tension_ct:.3g}. " if family == "Tubular Circular" else "")
            + "Ruptura na região da ligação não verificada."
        )
        checks["axial_tension"] = _critical_result(
            tension_candidates, "Tração axial", {
                "Ag_cm2": section["Ag_cm2"], "fy_kn_cm2": fy,
                "gamma_a1": GAMMA_A1, "Nt_Rd_kn": tension_rd,
                "gross_yield_Nt_Rd_kn": tension_gross_rd,
                "net_rupture_Nt_Rd_kn": tension_net_rd if check_net_rupture else None,
                "An0_cm2": tension_area_net if check_net_rupture else None,
                "Ct": tension_ct if family == "Tubular Circular" else None,
                "Ae_cm2": tension_area_effective if family == "Tubular Circular" else None,
                "fu_kn_cm2": fu, "gamma_u": 1.35 if check_net_rupture else None,
                "gamma_a2": 1.35 if family == "Tubular Circular" else None,
                "governing_tension_limit_state": (
                    "gross_yield" if tension_gross_rd <= tension_net_rd else "net_rupture"
                ) if check_net_rupture else "gross_yield",
                "note": tension_note,
            }, "applied", "Nt_Rd_kn",
        )
        if checks["axial_tension"]["status"] == "checked":
            checks["axial_tension"]["detail"] = tension_note
        checks["axial_compression"] = _critical_result(
            compression_candidates, "Compressão axial", compression_parameters,
            "applied", "Nc_Rd_kn",
        )
        if family in RECTANGULAR_FAMILIES:
            checks["axial_compression"]["detail"] = (
                "NBR 14762:2010, seção efetiva MSE; considerada costura longitudinal contínua."
            )
        else:
            checks["axial_compression"]["detail"] = "NBR 8800:2024, área efetiva para tubo circular."
        if compression_rd is None:
            checks["axial_compression"].update(
                status="not_checked", utilization=None,
                detail=f"compressão não calculada: {compression_error}",
            )
        elif not compression_parameters.get("applicable", True):
            domain_detail = (
                "D/t excede 0,45 E/fy; compressão fora do domínio da NBR 8800:2024, 5.3.4.3."
                if family == "Tubular Circular" else
                "b/t excede 500; seção fora do domínio da NBR 14762:2010, 9.1.2."
            )
            checks["axial_compression"].update(
                status="not_checked", utilization=None, detail=domain_detail,
            )

        def moment_result(candidates, axis, capacity, parameters):
            return _critical_result(
                candidates, f"Flexão {axis.upper()}", {
                    **parameters, "MRd_kn_cm": capacity,
                }, "applied", "MRd_kn_cm", "kn_cm",
            )

        checks["flexion_y"] = moment_result(my_candidates, "y", my_rd, my_parameters)
        checks["flexion_z"] = moment_result(mz_candidates, "z", mz_rd, mz_parameters)
        bending_not_applicable = (
            bending_error is not None
            or (family == "Tubular Circular" and not bending_parameters.get("applicable", True))
            or (family in RECTANGULAR_FAMILIES and max_flat_ratio > 500.0)
        )
        if bending_error is not None:
            flexion_detail = f"flexão não calculada: {bending_error}"
        elif bending_not_applicable:
            flexion_detail = "flexão fora do domínio normativo aplicável à relação largura/espessura da seção."
        else:
            flexion_detail = None
        if flexion_detail:
            for key in ("flexion_y", "flexion_z"):
                checks[key].update(status="not_checked", utilization=None, detail=flexion_detail)
        checks["shear_y"] = _critical_result(
            vy_candidates, "Cortante em y",
            ({**shear_parameters, "Vrd_y_kn": shear_rd} if family == "Tubular Circular"
             else {**shear_y_parameters, "Vrd_y_kn": shear_y_rd}),
            "applied", "Vrd_y_kn",
        )
        checks["shear_z"] = _critical_result(
            vz_candidates, "Cortante em z",
            ({**shear_parameters, "Vrd_z_kn": shear_rd} if family == "Tubular Circular"
             else {**shear_z_parameters, "Vrd_z_kn": shear_z_rd}),
            "applied", "Vrd_z_kn",
        )
        if family in RECTANGULAR_FAMILIES:
            checks["moment_shear"] = simultaneous_shear or _no_simultaneous_shear()
        else:
            if circular_biaxial_shear:
                high_torsion_shear_cases = [
                    item for item in circular_biaxial_shear if item["torsion_ratio"] > 0.20
                ]
                if high_torsion_shear_cases:
                    critical_unverified = high_torsion_shear_cases[0]
                    checks["moment_shear"] = {
                        "status": "not_checked", "utilization": None,
                        "critical_combination": critical_unverified["combination"],
                        "parameters": {**shear_parameters,
                            "clause": "NBR 8800:2024, 5.5.1.3 e 5.5.2.3-b/d"},
                        "detail": "Cortantes nos dois eixos combinados com torção superior a 20% de TRd requerem a verificação conjunta por tensões de 5.5.2.3; essa combinação completa não foi calculada.",
                    }
                else:
                    for shear_case in circular_biaxial_shear:
                        tau_sd = shear_case["tau_sd_kn_cm2"]
                        yield_ratio = tau_sd / shear_parameters["tau_yield_rd_kn_cm2"]
                        stability_ratio = tau_sd / shear_parameters["tau_stability_rd_kn_cm2"]
                        shear_case.update(
                            tau_yield_rd_kn_cm2=shear_parameters["tau_yield_rd_kn_cm2"],
                            tau_stability_rd_kn_cm2=shear_parameters["tau_stability_rd_kn_cm2"],
                            lambda0_shear=shear_parameters["lambda0_shear"],
                            chi_shear=shear_parameters["chi_shear"],
                            yield_utilization=yield_ratio,
                            stability_utilization=stability_ratio,
                            utilization=max(yield_ratio, stability_ratio),
                            status="APROVADO" if max(yield_ratio, stability_ratio) <= 1.0 else "REPROVADO",
                        )
                    governing_vv = max(circular_biaxial_shear, key=lambda item: item["utilization"])
                    checks["moment_shear"] = {
                        "status": "checked", "utilization": governing_vv["utilization"],
                        "critical_check": "Cortantes simultâneos",
                        "critical_combination": governing_vv["combination"],
                        "critical_member": governing_vv["member"],
                        "parameters": {
                            **shear_parameters,
                            "V_y_sd_kn": governing_vv["V_y_sd_kn"],
                            "V_z_sd_kn": governing_vv["V_z_sd_kn"],
                            "tau_sd_kn_cm2": governing_vv["tau_sd_kn_cm2"],
                            "tau_yield_rd_kn_cm2": governing_vv["tau_yield_rd_kn_cm2"],
                            "tau_stability_rd_kn_cm2": governing_vv["tau_stability_rd_kn_cm2"],
                            "yield_utilization": governing_vv["yield_utilization"],
                            "stability_utilization": governing_vv["stability_utilization"],
                            "clause": "NBR 8800:2024, 5.5.1.3 e 5.5.2.3-b/d",
                        },
                        "detail": (
                            "Cortantes nos dois eixos combinados por sua resultante; verificadas as tensões de escoamento e instabilidade ao cisalhamento da ABNT NBR 8800:2024, 5.5.2.3-b/d."
                        ),
                    }
            else:
                checks["moment_shear"] = {
                    "status": "not_applicable", "utilization": None,
                    "detail": "sem cortantes simultâneos nos dois eixos; as verificações uniaxiais da NBR 8800:2024, 5.4.3.6, foram aplicadas",
                }

        def interaction_result(items, title):
            if not items:
                return {"status": "not_applicable", "utilization": None,
                        "detail": "nenhuma combinação apresentou solicitações simultâneas"}
            governing = max(items, key=lambda item: item.get("utilization", -1.0))
            return {
                **governing, "status": "checked", "critical_combination": governing["combination"],
                "critical_member": governing["member"], "critical_check": title,
                "parameters": governing,
            }

        checks["flexao_obliqua"] = interaction_result(biaxial, "Flexão oblíqua")
        checks["flexotracao"] = interaction_result(flexotension, "Flexotração")
        checks["flexocompressao"] = interaction_result(flexocompression, "Flexocompressão")
        if bending_not_applicable and bending_demand_outside_domain:
            for key in ("flexao_obliqua", "flexotracao", "flexocompressao"):
                checks[key].update(
                    status="not_checked", utilization=None,
                    detail="interação não calculada porque a resistência à flexão está fora do domínio normativo.",
                )
        if compression_demand_outside_domain:
            checks["flexocompressao"].update(
                status="not_checked", utilization=None,
                detail="interação não calculada porque a resistência à compressão não está disponível.",
            )
        if checks["flexao_obliqua"].get("status") != "not_checked":
            checks["flexao_obliqua"]["detail"] = (
            "Interação biaxial de momentos, conforme NBR 14762:2010, 9.9."
            if family in RECTANGULAR_FAMILIES else
            "Interação biaxial de momentos, conforme NBR 8800:2024, 5.5.1.2."
            )
        for key in ("flexotracao", "flexocompressao"):
            if checks[key].get("status") != "not_checked":
                checks[key]["detail"] = (
                    "Interação axial e biaxial de momentos, conforme NBR 14762:2010, 9.9."
                    if family in RECTANGULAR_FAMILIES else
                    "Interação axial e biaxial de momentos, conforme NBR 8800:2024, 5.5.1.2."
                )

        checks["torsion"] = _critical_result(
            torsion_candidates, "Torção", torsion_parameters,
            "applied", "T_Rd_kn_cm", "kn_cm",
        )
        if torsion_demand_outside_domain:
            checks["torsion"].update(
                status="not_checked", utilization=None,
                detail=f"torção não calculada: {torsion_parameters.get('clause', 'fora dos limites normativos')}.",
            )
        if torsion_candidates:
            checks["torsion"]["detail"] = "Resistência de tubo à torção conforme ABNT NBR 8800:2024, 5.5.2.1."
        if torsion_interactions:
            if any(item.get("status") == "NAO_VERIFICADO" for item in torsion_interactions):
                checks["torsion_interaction"] = {
                    "status": "not_checked", "utilization": None,
                    "critical_combination": next(
                        item["combination"] for item in torsion_interactions
                        if item.get("status") == "NAO_VERIFICADO"
                    ),
                    "detail": next(
                        item["detail"] for item in torsion_interactions
                        if item.get("status") == "NAO_VERIFICADO"
                    ), "parameters": {"clause": "NBR 8800:2024, 5.5.2.2–5.5.2.3"},
                }
            else:
                checks["torsion_interaction"] = interaction_result(
                    torsion_interactions, "Interação com torção",
                )
                checks["torsion_interaction"]["detail"] = (
                    "NBR 8800:2024, 5.5.2.2; interação avaliada no eixo solicitado."
                )
        elif peak_torque is not None and torsion_rd and peak_torque[0] / torsion_rd <= 0.20:
            demand, combination, member_name = peak_torque
            checks["torsion_interaction"] = {
                "status": "not_applicable", "utilization": None,
                "critical_combination": combination, "critical_member": member_name,
                "parameters": {"torque_sd_kn_cm": demand, "torque_rd_kn_cm": torsion_rd},
                "detail": "Interação com torção dispensada.",
            }
        else:
            checks["torsion_interaction"] = {
                "status": "not_applicable", "utilization": None,
                "detail": "Dados insuficientes para demonstrar a dispensa da interação com torção.",
            }
        if torsion_demand_outside_domain:
            checks["torsion_interaction"].update(
                status="not_checked", utilization=None,
                detail="interação com torção não calculada porque a resistência à torção está fora do domínio normativo.",
            )

        if family == "Tubular Circular":
            checks["axial_compression"]["parameters"]["local_clause"] = "NBR 8800:2024, 5.3.4.3"
            checks["flexion_y"]["parameters"]["clause"] = "NBR 8800:2024, Anexo D, D.2.6"
            checks["flexion_z"]["parameters"]["clause"] = "NBR 8800:2024, Anexo D, D.2.6"
            checks["shear_y"]["parameters"]["clause"] = "NBR 8800:2024, 5.4.3.6"
            checks["shear_z"]["parameters"]["clause"] = "NBR 8800:2024, 5.4.3.6"
        else:
            checks["flexion_y"]["parameters"]["clause"] = "NBR 14762:2010, 9.8.2.1–9.8.2.2"
            checks["flexion_z"]["parameters"]["clause"] = "NBR 14762:2010, 9.8.2.1–9.8.2.2"

        for key in ("shear_y", "shear_z"):
            if family == "Tubular Circular" and checks[key].get("status") == "checked":
                checks[key]["detail"] = (
                    "NBR 8800:2024, 5.4.3.6; Lv adotado igual ao comprimento total do elemento."
                )

        summary = _calculator_summary(checks, family)
        summary.update({
            "first_combination": first_combination,
            "standard": standard,
            "notes": tuple(notes),
            "scope_warnings": (
                "Verificação de barras sem dimensionamento de ligações.",
                "Em tração, a ruptura efetiva na região da ligação e a resistência da ligação não foram avaliadas.",
            ),
            "torsion_summary": {
                "available": bool(results),
                "has_torsion": bool(torsion_candidates),
                "resistance_kn_cm": torsion_rd,
            },
            "lengths_m": {
                "Ly": lengths_cm[0] / 100.0, "Lz": lengths_cm[1] / 100.0,
                "Lt": lengths_cm[2] / 100.0, "Lb": lengths_cm[3] / 100.0,
            },
            "section_parameters": section,
            "material_parameters": {
                "E_kn_cm2": e, "G_kn_cm2": g, "nu": nu,
                "fy_kn_cm2": fy, "fu_kn_cm2": fu,
            },
        })
        return summary
    except (KeyError, TypeError, ValueError, ZeroDivisionError, ArithmeticError) as error:
        detail = str(error) or "não foi possível verificar o tubo"
        checks = _not_checked(detail)
        return {
            "status": "not_checked", "detail": detail, "utilization": None,
            "checks": checks,
            "standard": "NBR 8800:2024" if any(
                model.bars[name].section == "Tubular Circular" for name in element.member_names
                if name in model.bars
            ) else "NBR 14762:2010",
            "scope_warnings": ("Verificação de barras sem dimensionamento de ligações.",),
        }


def memorial_checks(summary):
    """Adapt only the displayed tube results, preserving the governing checks."""
    checks = dict((summary or {}).get("checks") or {})
    if not checks:
        return checks
    for key in MEMORIAL_KEYS:
        item = checks.get(key) or {}
        if key == "torsion" and item.get("parameters") and not item["parameters"].get("T_Rd_kn_cm"):
            checks[key] = dict(item, status="not_checked", detail=item["parameters"].get("clause", "Resistência indisponível."))
        elif (key != "torsion_interaction" and item.get("status") == "not_applicable" and item.get("parameters")
              and summary.get("first_combination") is not None):
            field = "applied_kn_cm" if key.startswith("flexion") or key == "torsion" else "applied_kn"
            checks[key] = {**item, field: 0.0, "utilization": 0.0, "detail": "",
                           "critical_combination": summary["first_combination"]}
    return checks
