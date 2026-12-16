"""Derive display equations from the inputs stored with the governing check."""

import re
from math import isfinite, sqrt


def _num(value):
    return f"{float(value):.4f}".rstrip("0").rstrip(".").replace(".", "{,}")


def _latex(symbol, expression, substitution=None):
    return f"{symbol} = {expression}" + (f" = {substitution}" if substitution else "")


_EQUATION_ATOM = re.compile(
    r"\\[A-Za-z]+(?:_\{[^}]*\}|_(?:\\[A-Za-z]+|[A-Za-z0-9]+))?"
    r"|[A-Za-z](?:_\{[^}]*\}|_(?:\\[A-Za-z]+|[A-Za-z0-9]+))?"
)
_VALUE = re.compile(r"(?<!\^)\d+(?:(?:\{,\}|[.,])\d+)*")
_FORMATTING_COMMANDS = {
    r"\dfrac",
    r"\frac",
    r"\sqrt",
    r"\min",
    r"\max",
    r"\left",
    r"\right",
    r"\cdot",
    r"\times",
    r"\mathrm",
    r"\pi",
}


def _unit(symbol):
    normalized = symbol.lstrip("\\")
    if normalized.startswith("A_"):
        return r"mm^2"
    if normalized in {"b", "h", "t", "d", "r"} or normalized.startswith(("b_", "h_", "t_", "d_", "r_", "c_")):
        return "mm"
    if normalized in {"f_y", "f_u", "E", "G", "MSE", "N_y", "N_{Re}"}:
        return "MPa" if normalized in {"f_y", "f_u", "E", "G"} else "kN"
    if normalized.startswith(("N_", "V_")) or normalized in {"N", "N_e", "N_\\ell"}:
        return "kN"
    if normalized.startswith("M_") or normalized in {"M_e", "M_n"}:
        return r"kN\,m"
    if normalized.startswith(("W_", "I_")):
        return r"mm^3" if normalized.startswith("W_") else r"mm^4"
    return ""


def _quantity(value, unit):
    return rf"{_num(value)}\,\mathrm{{{unit}}}"


def _annotate_substitution(expression, substitution):
    if not substitution:
        return substitution
    expression = re.sub(r"\\(?:mathrm|text)\{[^{}]*\}", "", expression)
    atoms = [atom.group() for atom in _EQUATION_ATOM.finditer(expression) if atom.group() not in _FORMATTING_COMMANDS]
    values = list(_VALUE.finditer(substitution))
    if len(values) < len(atoms):
        return substitution
    replacements = []
    for atom, match in zip(atoms, values):
        unit = _unit(atom)
        if not unit:
            continue
        quantity = rf"{match.group()}\,\mathrm{{{unit}}}"
        if substitution[match.end() :].lstrip().startswith("^"):
            quantity = rf"\left({quantity}\right)"
        replacements.append((match.start(), match.end(), quantity))
    for start, end, quantity in reversed(replacements):
        substitution = substitution[:start] + quantity + substitution[end:]
    return substitution


def _step(label, symbol, expression, value, unit="", substitution=None, *, annotate_units=True, include_result=True):
    if unit == "%":
        expression = rf"\left({expression}\right)\cdot 100\,\%"
        if substitution:
            substitution = rf"\left({substitution}\right)\cdot 100\,\%"
    if substitution and annotate_units:
        substitution = _annotate_substitution(expression, substitution)
    text = _latex(symbol, expression, substitution)
    suffix = r"\,\%" if unit == "%" else rf"\,\mathrm{{{unit}}}" if unit else ""
    equation = rf"{text} = {_num(value)}{suffix}" if include_result else text
    return label, equation, f"{label}: {_num(value).replace('{,}', ',')} {unit}".strip()


def _fraction(a, b):
    return rf"\dfrac{{{a}}}{{{b}}}"


def _numeric_fraction(a, b):
    return _fraction(_num(a), _num(b))


def _minimum(label, symbol, candidates, resistance, unit):
    valid = [(term, value) for term, value in candidates if value is not None]
    if not valid or resistance is None:
        return
    symbols, numbers = zip(*valid)
    if len(valid) == 1:
        yield _step(label, symbol, symbols[0], resistance, unit)
    else:
        yield _step(
            label,
            symbol,
            r"\min(" + ",".join(symbols) + ")",
            resistance,
            unit,
            r"\min(" + ";".join(map(_num, numbers)) + ")",
        )


def _input(label, symbol, value, unit):
    if value is not None:
        yield label, rf"{symbol} = {_num(value)}\,\mathrm{{{unit}}}", f"{label}: {value:.4g} {unit}"


def _tension(p, resistance):
    options = (
        ("Escoamento da seção bruta", r"N_{t,Rd,g}", "Ag_mm2", "fy_mpa", r"A_g f_y", 1.1, "Nt_escoamento_kn"),
        ("Ruptura da seção líquida da barra", r"N_{t,Rd,n}", "An0_mm2", "fu_mpa", r"A_{n0} f_u", 1.35, "Nt_ruptura_kn"),
    )
    for label, symbol, area, strength, formula, gamma, result in options:
        if p.get(area) is not None and p.get(strength) is not None and p.get(result) is not None:
            yield _step(
                label,
                symbol,
                _fraction(formula, r"\gamma"),
                p[result],
                "kN",
                _fraction(
                    rf"{_num(p[area] / 100.0)}\,\mathrm{{cm^2}}"
                    rf"\cdot {_num(p[strength] / 10.0)}\,\mathrm{{kN/cm^2}}",
                    _num(gamma),
                ),
                annotate_units=False,
            )
        else:
            yield from _input(label, symbol, p.get(result), "kN")
    yield from _minimum(
        "Resistência de cálculo à tração", r"N_{t,Rd}", [(row[1], p.get(row[-1])) for row in options], resistance, "kN"
    )


def _local(label, symbol, nominal_symbol, elastic_symbol, nominal, elastic, design, unit, gamma):
    if elastic:
        slenderness = sqrt(nominal / elastic)
        yield _step(
            "Esbeltez reduzida para flambagem local",
            r"\lambda_\ell",
            rf"\sqrt{{{_fraction(nominal_symbol, elastic_symbol)}}}",
            slenderness,
            substitution=rf"\sqrt{{{_numeric_fraction(nominal, elastic)}}}",
        )
    if not elastic or slenderness <= 0.776:
        formula = _fraction(nominal_symbol, r"\gamma")
        substituted = _numeric_fraction(nominal, gamma)
    else:
        denominator = r"\gamma\lambda_\ell^{0{,}8}"
        first = _fraction(nominal_symbol, denominator)
        correction = _fraction("0{,}15", r"\lambda_\ell^{0{,}8}")
        formula = rf"{first}\left(1-{correction}\right)"
        power = rf"{_num(slenderness)}^{{0{{,}}8}}"
        first = _fraction(_num(nominal), rf"{_num(gamma)}\cdot {power}")
        substituted = rf"{first}\left(1-{_fraction('0{,}15', power)}\right)"
    yield _step(label, symbol, formula, design, unit, substituted)


def _widths(trace):
    for i, plate in enumerate(trace["plates"], 1):
        total, kept = plate["b_mm"], plate["b_eff_mm"]
        if abs(kept - total) > 1e-6:
            yield _step(
                f"Largura efetiva da chapa {i}",
                rf"b_{{ef,{i}}}",
                rf"\rho_{{{i}}} b_{{{i}}}",
                kept,
                "mm",
                rf"{_num(kept / total)}\cdot {_num(total)}",
            )


def _mse_modulus(label, symbol, gross_symbol, gross, effective, moment, critical):
    slenderness = sqrt(moment / critical) if critical else 0.0
    if critical:
        yield _step(
            "Esbeltez local da seção",
            r"\lambda_p",
            r"\sqrt{\dfrac{M_{ref}}{M_\ell}}",
            slenderness,
            substitution=rf"\sqrt{{{_numeric_fraction(moment, critical)}}}",
        )
    if slenderness <= 0.673:
        yield _step(label, symbol, gross_symbol, effective, r"mm^3")
    else:
        factor = r"\dfrac{1-\dfrac{0{,}22}{\lambda_p}}{\lambda_p}"
        yield _step(
            label,
            symbol,
            rf"{gross_symbol}{factor}",
            effective,
            r"mm^3",
            rf"{_quantity(gross, r'mm^3')}\cdot {_num(effective / gross)}",
            annotate_units=False,
        )


def _mle_modulus(label, symbol, trace, effective):
    if not trace:
        yield from _input(label, symbol, effective, r"mm^3")
        return
    yield from _widths(trace)
    yield _step(
        label,
        symbol,
        r"\dfrac{I_{ef}}{c_{ef}}",
        effective,
        r"mm^3",
        _fraction(_quantity(trace["I_mm4"], r"mm^4"), _quantity(trace["fibre_mm"], "mm")),
        annotate_units=False,
    )


def _compression(p, resistance):
    global_rd, dist_rd = p.get("Nc_global_rd_kn"), p.get("Nc_dist_rd_kn")
    for label, symbol, key in (
        ("Força crítica global", r"N_e", "Ne_kn"),
        ("Força crítica local", r"N_\ell", "N_local_kn"),
        ("Força crítica distorcional", r"N_{dist}", "N_dist_kn"),
    ):
        yield from _input(label, symbol, p.get(key), "kN")
    if global_rd is None:
        return
    area, fy, nominal, ne = (p[key] for key in ("Ag_mm2", "fy_mpa", "N_Re_kn", "Ne_kn"))
    ny = area * fy / 1000
    area_cm2 = area / 100.0
    fy_kn_cm2 = fy / 10.0
    slenderness = sqrt(ny / ne)
    yield _step(
        "Esbeltez reduzida global",
        r"\lambda_0",
        rf"\sqrt{{{_fraction(r'A_g f_y', r'N_e')}}}",
        slenderness,
        substitution=rf"\sqrt{{\dfrac{{{_quantity(area_cm2, 'cm^2')}\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}}}{{{_quantity(ne, 'kN')}}}}}",
        annotate_units=False,
    )
    chi = nominal / ny
    if slenderness <= 1.5:
        chi_formula, substitution = r"0{,}658^{\lambda_0^2}", rf"0{{,}}658^{{({_num(slenderness)})^2}}"
    else:
        chi_formula, substitution = (
            _fraction(r"0{,}877", r"\lambda_0^2"),
            _fraction(r"0{,}877", rf"{_num(slenderness)}^2"),
        )
    yield _step("Fator de redução global", r"\chi", chi_formula, chi, substitution=substitution)
    if p.get("Aef_mm2") is None:
        yield _step(
            "Força nominal por flambagem global",
            r"N_{Re}",
            r"\chi A_g f_y",
            nominal,
            "kN",
            rf"{_num(chi)}\cdot {_quantity(area_cm2, 'cm^2')}\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}",
            annotate_units=False,
        )
        yield from _local(
            "Resistência por flambagem global e local",
            r"N_{c,Rd,g\ell}",
            r"N_{Re}",
            r"N_\ell",
            nominal,
            p.get("N_local_kn"),
            global_rd,
            "kN",
            1.2,
        )
    else:
        aef = p["Aef_mm2"]
        trace = p.get("width_trace")
        local = p.get("N_local_kn")
        if trace:
            yield from _widths(trace)
            removed = sum(plate["b_mm"] - plate["b_eff_mm"] for plate in trace["plates"])
            yield _step(
                "Área efetiva",
                r"A_{ef}",
                r"A_g-t\sum_i(b_i-b_{ef,i})",
                aef / 100.0,
                r"cm^2",
                rf"{_quantity(area_cm2, 'cm^2')}-{_quantity(trace['t_mm'] / 10.0, 'cm')}\cdot {_quantity(removed / 10.0, 'cm')}",
                annotate_units=False,
            )
        elif local:
            lp = sqrt(nominal / local)
            yield _step(
                "Esbeltez local da seção",
                r"\lambda_p",
                r"\sqrt{\dfrac{\chi N_y}{N_\ell}}",
                lp,
                substitution=rf"\sqrt{{\dfrac{{{_quantity(nominal, 'kN')}}}{{{_quantity(local, 'kN')}}}}}",
                annotate_units=False,
            )
            formula = r"A_g" if lp <= 0.776 else r"A_g\,\dfrac{1-\dfrac{0{,}15}{\lambda_p^{0{,}8}}}{\lambda_p^{0{,}8}}"
            yield _step(
                "Área efetiva",
                r"A_{ef}",
                formula,
                aef / 100.0,
                r"cm^2",
                rf"{_quantity(area_cm2, 'cm^2')}\cdot {_num(aef / area)}",
                annotate_units=False,
            )
        else:
            yield _step("Área efetiva", r"A_{ef}", "A_g", aef / 100.0, r"cm^2")
        yield _step(
            "Resistência por flambagem global e local",
            r"N_{c,Rd,g\ell}",
            _fraction(r"\chi A_{ef} f_y", r"\gamma"),
            global_rd,
            "kN",
            _fraction(
                rf"{_num(chi)}\cdot {_quantity(aef / 100.0, 'cm^2')}\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}",
                "1{,}2",
            ),
            annotate_units=False,
        )
    if dist_rd is not None:
        ld = sqrt(ny / p["N_dist_kn"])
        yield _step(
            "Esbeltez distorcional",
            r"\lambda_{dist}",
            r"\sqrt{\dfrac{N_y}{N_{dist}}}",
            ld,
            substitution=rf"\sqrt{{{_numeric_fraction(ny, p['N_dist_kn'])}}}",
        )
        chi_dist = dist_rd * 1.2 / ny
        if ld <= 0.561:
            yield (
                "Fator de redução distorcional",
                r"\chi_{dist} = 1",
                "Fator de redução distorcional: 1",
            )
        else:
            chi_formula = r"\dfrac{1-\dfrac{0{,}25}{\lambda_{dist}^{1{,}2}}}{\lambda_{dist}^{1{,}2}}"
            ld_power = rf"{_num(ld)}^{{1{{,}}2}}"
            chi_substitution = _fraction(
                rf"1-\dfrac{{0{{,}}25}}{{{ld_power}}}",
                ld_power,
            )
            yield _step(
                "Fator de redução distorcional",
                r"\chi_{dist}",
                chi_formula,
                chi_dist,
                substitution=chi_substitution,
            )
        yield _step(
            "Resistência por flambagem distorcional",
            r"N_{c,Rd,dist}",
            r"\dfrac{\chi_{dist} A_g f_y}{\gamma}",
            dist_rd,
            "kN",
            _fraction(
                rf"{_num(chi_dist)}\cdot {_quantity(area_cm2, 'cm^2')}\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}",
                "1{,}2",
            ),
            annotate_units=False,
        )
    yield from _minimum(
        "Resistência de cálculo à compressão",
        r"N_{c,Rd}",
        [(r"N_{c,Rd,g\ell}", global_rd), (r"N_{c,Rd,dist}", dist_rd)],
        resistance,
        "kN",
    )


def _critical_moment_substitution(p, formula_kind, cb_value, axis):
    inputs = p.get("Me_substitution") or {}
    radius = inputs.get("rt_mm", inputs.get("r0_mm"))
    nt = inputs.get("nt_n")
    if radius is None or nt is None:
        return None
    radius_value, radius_unit = radius / 10.0, "cm"
    nt_value, force_unit = nt / 1000.0, "kN"
    if formula_kind == "half_minor":
        n_perp = inputs.get("n_minor_n")
        if n_perp is None:
            return None
        n_perp_value = n_perp / 1000.0
        substitution = (
            rf"\dfrac{{1}}{{2}}\cdot {_num(cb_value)}\cdot {_quantity(radius_value, radius_unit)}"
            rf"\cdot\sqrt{{{_quantity(n_perp_value, force_unit)}\cdot {_quantity(nt_value, force_unit)}}}"
        )
    elif formula_kind == "direct":
        n_perp = inputs.get("n_perp_n")
        if n_perp is None:
            return None
        n_perp_value = n_perp / 1000.0
        substitution = (
            rf"{_num(cb_value)}\cdot {_quantity(radius_value, radius_unit)}"
            rf"\cdot\sqrt{{{_quantity(n_perp_value, force_unit)}\cdot {_quantity(nt_value, force_unit)}}}"
        )
    else:
        return None
    moment_kn_m = p.get("Me_kn_m")
    if moment_kn_m is not None:
        moment_kn_cm = moment_kn_m * 100.0
        substitution += (
            rf" = {_num(moment_kn_cm)}\,\mathrm{{kN\cdot cm}}"
            rf" = {_num(moment_kn_m)}\,\mathrm{{kN\cdot m}}"
        )
    return substitution


def _flexion(p, axis, resistance, profile_type=None):
    unit = r"kN\,m"
    cb_key = f"Cb,{axis}"
    cb_value = p.get(cb_key, p.get("Cb"))
    formula_kind = p.get("Cb_formula_kind")
    radius_symbol = r"r_t"
    if "Cb_formula_kind" not in p:
        if profile_type and profile_type.startswith("Z") and axis == "y":
            formula_kind = "half_minor"
        elif profile_type == "Cartola Formado" and axis == "z":
            formula_kind = "direct"
        elif profile_type in {"U Formado", "C Formado", "L Formado"} and axis == "y":
            formula_kind = "direct"
    if cb_value is not None:
        cb_symbol = rf"C_{{b,{axis}}}"
        if formula_kind == "half_minor" and p.get("Me_kn_m") is not None:
            substitution = _critical_moment_substitution(p, formula_kind, cb_value, axis)
            yield _step(
                "Momento crítico com Cb",
                r"M_e",
                rf"\dfrac{{1}}{{2}}C_{{b,y}}{radius_symbol}\sqrt{{N_{{e,minor}}N_t}}",
                p["Me_kn_m"],
                unit,
                substitution=substitution,
                annotate_units=False,
                include_result=not substitution,
            )
        elif formula_kind == "direct" and p.get("Me_kn_m") is not None:
            substitution = _critical_moment_substitution(p, formula_kind, cb_value, axis)
            yield _step(
                "Momento crítico com Cb",
                r"M_e",
                rf"{cb_symbol}{radius_symbol}\sqrt{{N_\perp N_t}}",
                p["Me_kn_m"],
                unit,
                substitution=substitution,
                annotate_units=False,
                include_result=not substitution,
            )
        elif formula_kind is None:
            yield from _input(
                "Momento crítico de flambagem lateral com torção",
                r"M_e",
                p.get("Me_kn_m"),
                unit,
            )
        else:
            yield from _input("Momento crítico de flambagem lateral com torção", r"M_e", p.get("Me_kn_m"), unit)
    else:
        yield from _input("Momento crítico de flambagem lateral com torção", r"M_e", p.get("Me_kn_m"), unit)
    for label, symbol, key in (
        ("Momento crítico local", r"M_\ell", "M_local_kn_m"),
        ("Momento crítico distorcional", r"M_{dist}", "M_dist_kn_m"),
    ):
        yield from _input(label, symbol, p.get(key), unit)
    if p.get("M_yield_kn_m") is None:
        yield from _input("Módulo resistente efetivo", r"W_{ef}", p.get("Wef_mm3"), r"mm^3")
        return
    my, fy, chi, local_rd = (p[key] for key in ("M_yield_kn_m", "fy_mpa", "chi_flt", "M_local_rd_kn_m"))
    m_flt = p["M_stability_rd_kn_m"]
    moment_symbol = rf"M_{axis}"
    width_symbol = rf"W_{axis}"
    substitution = (
        rf"{_quantity(p['Wg_mm3'] / 1000.0, 'cm^3')}\cdot {_quantity(fy / 10.0, 'kN/cm^2')}"
        rf" = {_num(my * 100.0)}\,\mathrm{{kN\cdot cm}}"
        rf" = {_num(my)}\,\mathrm{{kN\cdot m}}"
    )
    yield _step(
        "Momento de início de escoamento da seção bruta",
        moment_symbol,
        rf"{width_symbol} f_y",
        my,
        unit,
        substitution,
        annotate_units=False,
        include_result=False,
    )
    if p.get("Me_kn_m"):
        numerator = my if p["method"] == "MRD" else p["M_comp_kn_m"]
        yield _step(
            "Esbeltez reduzida para flambagem lateral com torção",
            r"\lambda_0",
            r"\sqrt{\dfrac{M_{ref}}{M_e}}",
            sqrt(numerator / p["Me_kn_m"]),
            substitution=rf"\sqrt{{{_numeric_fraction(numerator, p['Me_kn_m'])}}}",
        )
        slenderness = sqrt(numerator / p["Me_kn_m"])
        if slenderness <= 0.6:
            yield (
                "Fator de redução para flambagem lateral com torção",
                r"\chi_{FLT} = 1",
                "Fator de redução para flambagem lateral com torção: 1",
            )
        elif slenderness < 1.336:
            yield _step(
                "Fator de redução para flambagem lateral com torção",
                r"\chi_{FLT}",
                r"1{,}11(1-0{,}278\lambda_0^2)",
                chi,
                substitution=rf"1{{,}}11\left(1-0{{,}}278\cdot({_num(slenderness)})^2\right)",
            )
        else:
            yield _step(
                "Fator de redução para flambagem lateral com torção",
                r"\chi_{FLT}",
                r"\dfrac{1}{\lambda_0^2}",
                chi,
                substitution=_fraction("1", rf"({_num(slenderness)})^2"),
            )
    if p["method"] == "MRD":
        nominal = my * chi
        yield _step(
            "Momento nominal por flambagem lateral com torção",
            r"M_{Re}",
            rf"\chi_{{FLT}} {moment_symbol}",
            nominal,
            unit,
            rf"{_num(chi)}\cdot {_num(my)}",
        )
        yield from _local(
            "Resistência por flambagem lateral com torção e local",
            r"M_{Rd,g\ell}",
            r"M_{Re}",
            r"M_\ell",
            nominal,
            p.get("M_local_kn_m"),
            m_flt,
            unit,
            1.1,
        )
    else:
        wef = p["Wef_mm3"]
        yield_label = "Módulo resistente efetivo no escoamento"
        if p["method"] == "MLE":
            yield from _mle_modulus(yield_label, r"W_{ef}", p.get("width_yield"), wef)
        else:
            yield from _mse_modulus(yield_label, r"W_{ef}", "W_g", p["Wg_mm3"], wef, my, p.get("M_local_kn_m"))
        yield _step(
            "Início de escoamento da seção efetiva",
            r"M_{Rd,\ell}",
            r"\dfrac{W_{ef}f_y}{\gamma\,10^6}",
            local_rd,
            unit,
            _fraction(rf"{_num(wef)}\cdot {_num(fy)}", r"1{,}1\cdot10^6"),
        )
        wcef = p["Wcef_mm3"] if p["method"] == "MLE" else m_flt * 1.1e6 / (chi * fy)
        ltb_label = "Módulo resistente efetivo na fibra comprimida"
        if p["method"] == "MLE":
            yield from _mle_modulus(ltb_label, r"W_{c,ef}", p.get("width_ltb"), wcef)
        else:
            mc = p["M_comp_kn_m"]
            yield from _mse_modulus(ltb_label, r"W_{c,ef}", "W_c", mc * 1e6 / fy, wcef, chi * mc, p.get("M_local_kn_m"))
        yield _step(
            "Resistência por flambagem lateral com torção",
            r"M_{Rd,FLT}",
            r"\dfrac{\chi_{FLT}W_{c,ef}f_y}{\gamma\,10^6}",
            m_flt,
            unit,
            _fraction(rf"{_num(chi)}\cdot {_num(wcef)}\cdot {_num(fy)}", r"1{,}1\cdot10^6"),
        )
    panel, dist = p["M_panel_rd_kn_m"], p["M_dist_rd_kn_m"]
    if panel is not None:
        if p["method"] == "MRD":
            yield from _local(
                "Resistência local da seção",
                r"M_{Rd,\ell}",
                moment_symbol,
                r"M_\ell",
                my,
                p.get("M_local_kn_m"),
                local_rd,
                unit,
                1.1,
            )
        yield _step(
            "Resistência com painel conectado à mesa tracionada",
            r"M_{Rd,F}",
            r"R\,M_{Rd,\ell}",
            panel,
            unit,
            rf"{_num(p['fator_R'])}\cdot {_num(local_rd)}",
        )
    if dist is not None:
        ld = sqrt(my / p["M_dist_kn_m"])
        yield _step(
            "Esbeltez distorcional",
            r"\lambda_{dist}",
            rf"\sqrt{{\dfrac{{{moment_symbol}}}{{M_{{dist}}}}}}",
            ld,
            substitution=rf"\sqrt{{{_numeric_fraction(my, p['M_dist_kn_m'])}}}",
        )
        cd = dist * 1.1 / my
        formula = r"1" if ld <= 0.673 else r"\dfrac{1-\dfrac{0{,}22}{\lambda_{dist}}}{\lambda_{dist}}"
        if formula == "1":
            yield _step(
                "Fator de redução distorcional",
                r"\chi_{dist}",
                formula,
                cd,
                include_result=False,
            )
        else:
            yield _step("Fator de redução distorcional", r"\chi_{dist}", formula, cd)
        yield _step(
            "Resistência por flambagem distorcional",
            r"M_{Rd,dist}",
            rf"\dfrac{{\chi_{{dist}} {moment_symbol}}}{{\gamma}}",
            dist,
            unit,
            _fraction(rf"{_num(cd)}\cdot {_num(my)}", r"1{,}1"),
        )
    if panel is not None:
        candidates = [(r"M_{Rd,F}", panel)]
    elif p["method"] == "MRD":
        candidates = [(r"M_{Rd,g\ell}", m_flt)]
    else:
        candidates = [(r"M_{Rd,\ell}", local_rd), (r"M_{Rd,FLT}", m_flt)]
    yield from _minimum(
        "Resistência de cálculo à flexão", rf"M_{{{axis},Rd}}", [*candidates, (r"M_{Rd,dist}", dist)], resistance, unit
    )


def _shear(p, axis, resistance):
    plates = p.get("plates", ())
    symbols, capacities = [], []
    for i, plate in enumerate(plates, 1):
        h, t, k, fy, e, rd = (plate[key] for key in ("h_mm", "t_mm", "kv", "fy_mpa", "E_mpa", "V_Rd_kn"))
        # Display shear equations in kN and cm, consistent with NBR 14762.
        h_cm, t_cm, fy_kn_cm2, e_kn_cm2 = h / 10, t / 10, fy / 100, e / 100
        factor = sqrt(e * k / fy)
        yield _step(
            "Relação altura/espessura da chapa",
            rf"\left(\dfrac{{h}}{{t}}\right)_{{{i}}}",
            r"\dfrac{h}{t}",
            h / t,
            substitution=_numeric_fraction(h, t),
        )
        yield (
            "Coeficiente de flambagem por cisalhamento",
            rf"k_{{v,{i}}} = {_num(k)}",
            f"kv,{i} = {_num(k)}",
        )
        limit_1 = 1.08 * factor
        limit_2 = 1.4 * factor
        ratio_value = h / t
        ratio_expr = rf"\dfrac{{{_num(h_cm)}\,\mathrm{{cm}}}}{{{_num(t_cm)}\,\mathrm{{cm}}}}"
        indexed_kv = rf"k_{{v,{i}}}"
        bound_1_expr = rf"1{{,}}08\sqrt{{\dfrac{{{_quantity(e_kn_cm2, 'kN/cm^2')}\cdot {_num(k)}}}{{{_quantity(fy_kn_cm2, 'kN/cm^2')}}}}}"
        bound_2_expr = rf"1{{,}}4\sqrt{{\dfrac{{{_quantity(e_kn_cm2, 'kN/cm^2')}\cdot {_num(k)}}}{{{_quantity(fy_kn_cm2, 'kN/cm^2')}}}}}"
        if h / t <= 1.08 * factor:
            formula = r"0{,}6 f_y h t"
            subst = rf"0{{,}}6\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}\cdot {_quantity(h_cm, 'cm')}\cdot {_quantity(t_cm, 'cm')}"
            condition = rf"\dfrac{{h}}{{t}}\leq1{{,}}08\sqrt{{\dfrac{{E {indexed_kv}}}{{f_y}}}}\;\Longrightarrow\;{ratio_expr}\leq{bound_1_expr}\;\Longrightarrow\;{_num(ratio_value)}\leq{_num(limit_1)}"
        elif h / t <= 1.4 * factor:
            formula = r"0{,}65t^2\sqrt{k_v f_y E}"
            subst = rf"0{{,}}65\cdot \left({_quantity(t_cm, 'cm')}\right)^2\sqrt{{{_num(k)}\cdot {_quantity(fy_kn_cm2, 'kN/cm^2')}\cdot {_quantity(e_kn_cm2, 'kN/cm^2')}}}"
            condition = rf"1{{,}}08\sqrt{{\dfrac{{E {indexed_kv}}}{{f_y}}}}<\dfrac{{h}}{{t}}\leq1{{,}}4\sqrt{{\dfrac{{E {indexed_kv}}}{{f_y}}}}\;\Longrightarrow\;{bound_1_expr}< {ratio_expr}\leq {bound_2_expr}\;\Longrightarrow\;{_num(limit_1)}<{_num(ratio_value)}\leq{_num(limit_2)}"
        else:
            formula = _fraction(r"0{,}905E k_v t^3", "h")
            subst = _fraction(
                rf"0{{,}}905\cdot {_quantity(e_kn_cm2, 'kN/cm^2')}\cdot {_num(k)}\cdot \left({_quantity(t_cm, 'cm')}\right)^3",
                _quantity(h_cm, "cm"),
            )
            condition = rf"\dfrac{{h}}{{t}}>1{{,}}4\sqrt{{\dfrac{{E {indexed_kv}}}{{f_y}}}}\;\Longrightarrow\;{ratio_expr}>{bound_2_expr}\;\Longrightarrow\;{_num(ratio_value)}>{_num(limit_2)}"
        selected_formula = formula.replace("k_v", indexed_kv)
        yield (
            f"Condição para resistência da chapa {i}",
            rf"{condition}\;\Longrightarrow\;V_{{Rd,{i}}}=\dfrac{{{selected_formula}}}{{\gamma}}",
            f"h/t = {h / t:.4g}; selecionada a expressão {formula}",
        )
        symbol = rf"V_{{Rd,{i}}}"
        yield _step(
            f"Resistência ao cortante da chapa {i}",
            symbol,
            _fraction(formula, r"\gamma"),
            rd,
            "kN",
            _fraction(subst, r"1{,}1"),
            annotate_units=False,
        )
        symbols.append(symbol)
        capacities.append(_num(rd))
    if symbols and resistance is not None:
        yield _step(
            "Resistência de cálculo ao cortante",
            rf"V_{{{axis},Rd}}",
            "+".join(symbols),
            resistance,
            "kN",
            "+".join(capacities) if len(plates) > 1 else None,
        )


def _interaction(p, utilization, axial):
    terms, numeric = [], []
    if axial and p.get("N_rd"):
        terms.append(_fraction(r"N_{Sd}", r"N_{Rd}"))
        numeric.append(_numeric_fraction(p["N_sd"], p["N_rd"]))
    for axis in "yz":
        if not p.get(f"M{axis}_rd"):
            return
        terms.append(_fraction(rf"\left|M_{{{axis},Sd}}\right|", rf"M_{{{axis},Rd}}"))
        numeric.append(_numeric_fraction(p[f"M{axis}_sd"], p[f"M{axis}_rd"]))
    yield _step(
        "Interação entre os esforços da mesma seção",
        r"\eta",
        " + ".join(terms),
        utilization * 100.0,
        "%",
        substitution=" + ".join(numeric),
    )


def _moment_shear(p, utilization):
    candidates = []
    for pair in p.get("pairs", ()):
        axis = pair["axis"]
        mr = r"\dfrac{|M_{Sd}|}{M_{Rd,\ell}}"
        vr = r"\dfrac{|V_{Sd}|}{V_{Rd}}"
        m = _numeric_fraction(pair["M_sd"], pair["M_rd"])
        v = _numeric_fraction(pair["V_sd"], pair["V_rd"])
        symbol = rf"\eta_{{MV,{axis}}}"
        candidates.append((symbol, pair["ratio"]))
        if pair["applies"] and pair["stiffened"]:
            formula, substitution = _fraction(rf"0{{,}}6{mr}+{vr}", r"1{,}3"), _fraction(rf"0{{,}}6{m}+{v}", r"1{,}3")
        elif pair["applies"]:
            formula, substitution = rf"\left({mr}\right)^2+\left({vr}\right)^2", rf"\left({m}\right)^2+\left({v}\right)^2"
        else:
            yield from _input(f"Interação dispensada no eixo {axis.upper()}", symbol, 0.0, "")
            continue
        yield _step(
            f"Interação de momento e cortante no eixo {axis.upper()}",
            symbol,
            formula,
            pair["ratio"] * 100.0,
            "%",
            substitution=substitution,
        )
    yield from _max_interactions(candidates, utilization)


def _max_interactions(candidates, utilization):
    if not candidates:
        return
    symbols, ratios = zip(*candidates)
    if len(symbols) == 1:
        yield _step("Taxa de utilização", r"\eta_{MV}", symbols[0], utilization * 100.0, "%")
    else:
        yield _step(
            "Taxa de utilização",
            r"\eta_{MV}",
            r"\max(" + ",".join(symbols) + ")",
            utilization * 100.0,
            "%",
            substitution=r"\max(" + ";".join(map(_num, ratios)) + ")",
        )


def equations_for(key, item, resistance_key, profile_type=None):
    """Yield caption, MathText expression, and a text fallback for each row."""
    p = item.get("parameters") or {}
    if p.get("unavailable"):
        return
    moment = key.startswith("flexion_")
    scale = 100 if moment else 1
    demand = item.get("applied_kn_cm" if moment else "applied_kn")
    resistance = p.get(resistance_key)
    if resistance is not None:
        resistance /= scale
    utilization = item.get("utilization")
    if key == "axial_tension":
        yield from _tension(p, resistance)
    elif key == "axial_compression":
        yield from _compression(p, resistance)
    elif moment:
        yield from _flexion(p, key[-1], resistance, profile_type)
    elif key.startswith("shear_"):
        yield from _shear(p, key[-1], resistance)
    if key == "flexotracao" and utilization is None:
        # Keep the memorial informative when no tensile axial force makes
        # the interaction applicable to this load combination.
        if p.get("N_sd") is not None:
            yield from _input("Força axial de tração solicitante", r"N_{Sd}", p["N_sd"], "kN")
        for axis in "yz":
            moment_demand = p.get(f"M{axis}_sd")
            if moment_demand is not None:
                yield from _input(f"Momento solicitante em {axis}", rf"M_{{{axis},Sd}}", moment_demand, r"kN\,cm")
        if p.get("N_sd") is not None and p["N_sd"] <= 0.001:
            yield (
                "Aplicabilidade da flexotração",
                r"N_{Sd}=0\quad\Longrightarrow\quad\eta_{N+M}=\mathrm{N/A}",
                "Sem força axial de tração nesta combinação, a verificação de flexotração não se aplica.",
            )
        return
    if utilization is None or not isfinite(utilization):
        return
    if demand is not None and resistance is not None:
        sub = {"axial_tension": "t", "axial_compression": "c"}.get(key, key[-1])
        symbol = "M" if moment else "V" if key.startswith("shear_") else "N"
        formula = _fraction(rf"|{symbol}_{{{sub},Sd}}|", rf"{symbol}_{{{sub},Rd}}")
        yield _step(
            "Taxa de utilização",
            r"\eta",
            formula,
            utilization * 100.0,
            "%",
            substitution=_numeric_fraction(demand / scale, resistance),
        )
    elif key == "width_thickness" and p.get("bt_limit"):
        bt = p["b_mm"] / p["t_mm"]
        yield _step(
            "Relação largura/espessura",
            r"\dfrac{b}{t}",
            r"\dfrac{b}{t}",
            bt,
            substitution=_numeric_fraction(p["b_mm"], p["t_mm"]),
        )
        yield _step(
            "Taxa em relação ao limite",
            r"\eta_{\dfrac{b}{t}}",
            r"\dfrac{\dfrac{b}{t}}{(\dfrac{b}{t})_{lim}}",
            utilization * 100.0,
            "%",
            substitution=_numeric_fraction(bt, p["bt_limit"]),
        )
    elif key == "slenderness" and p.get("KL1_mm") is not None and utilization > 0:
        first, second = p["KL1_mm"] / p["r1_mm"], p["KL2_mm"] / p["r2_mm"]
        yield _step(
            "Esbeltez nos eixos principais",
            r"\lambda",
            r"\max(\dfrac{K_1L_1}{r_1},\dfrac{K_2L_2}{r_2})",
            max(first, second),
            substitution=rf"\max({_num(first)},{_num(second)})",
        )
        yield _step(
            "Taxa em relação ao limite de compressão",
            r"\eta_\lambda",
            r"\dfrac{\lambda}{\lambda_{lim}}",
            utilization * 100.0,
            "%",
            substitution=_numeric_fraction(max(first, second), p["compression_limit"]),
        )
    elif key == "moment_shear":
        yield from _moment_shear(p, utilization)
    elif key in {"flexao_obliqua", "flexotracao", "flexocompressao"} and utilization > 0:
        yield from _interaction(p, utilization, key != "flexao_obliqua")
