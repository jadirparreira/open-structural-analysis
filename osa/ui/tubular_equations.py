"""Memorial steps for tube checks, using the governing sample and stored capacities."""

from osa.verification.tubular_profiles import GAMMA_A1

from .formed_equations import _num, _quantity, _step

STRESS = "kN/cm^2"
MOMENT = r"kN\,cm"


def _term(symbol, value, unit=""):
    return symbol, _quantity(value, unit) if unit else _num(value)


def _line(label, lhs, value, unit, expression, *terms):
    symbols, numbers = zip(*terms)
    return _step(label, lhs, expression % symbols, value, unit, expression % numbers,
                 annotate_units=False)


def _moment_line(label, lhs, value_kn_cm, expression, *terms):
    """Show the moment derivation in kN·cm and its equivalent in kN·m."""
    symbols, numbers = zip(*terms)
    formula = expression % symbols
    substitution = expression % numbers
    substitution += rf" = {_num(value_kn_cm)}\,\mathrm{{kN\,cm}}"
    return _step(label, lhs, formula, value_kn_cm / 100, r"kN\,m",
                 substitution=substitution, annotate_units=False)


def _reduction(symbol, value, name, slenderness):
    expression = r"0{,}658^{%s^2}" if slenderness <= 1.5 else r"\dfrac{0{,}877}{%s^2}"
    return _line("Fator de redução", symbol, value, "", expression, _term(name, slenderness))


def _tension(p, circular):
    yield _line("Escoamento da seção bruta", "N_{t,Rd,g}", p["gross_yield_Nt_Rd_kn"], "kN",
                r"\dfrac{%s\cdot %s}{%s}", _term("A_g", p["Ag_cm2"], "cm^2"),
                _term("f_y", p["fy_kn_cm2"], STRESS), _term(r"\gamma_{a1}", p["gamma_a1"]))
    area = _term("A_{n0}", p["An0_cm2"], "cm^2")
    if circular:
        yield _line("Área líquida efetiva", "A_e", p["Ae_cm2"], "cm^2",
                    r"%s\cdot %s", _term("C_t", p["Ct"]), area)
        area = _term("A_e", p["Ae_cm2"], "cm^2")
    yield _line("Ruptura da seção líquida fora da ligação", "N_{t,Rd,n}",
                p["net_rupture_Nt_Rd_kn"], "kN", r"\dfrac{%s\cdot %s}{%s}",
                area, _term("f_u", p["fu_kn_cm2"], STRESS),
                _term(r"\gamma_{a2}" if circular else r"\gamma_u", p["gamma_u"]))
    yield _line("Resistência de cálculo à tração", "N_{t,Rd}", p["Nt_Rd_kn"], "kN",
                r"\min(%s\,;\,%s)", _term("N_{t,Rd,g}", p["gross_yield_Nt_Rd_kn"], "kN"),
                _term("N_{t,Rd,n}", p["net_rupture_Nt_Rd_kn"], "kN"))


def _compression(p, circular):
    area = _term("A_g", p["Ag_cm2"], "cm^2")
    fy = _term("f_y", p["fy_kn_cm2"], STRESS)
    chi = _term(r"\chi", p["chi"])
    yield _line("Força crítica de flambagem elástica", "N_e", p["Ne_kn"], "kN",
                r"\min(%s\,;\,%s\,;\,%s)",
                *(_term("N_{e"+i+"}", p["Ne"+i+"_kn"], "kN") for i in "yzt"))
    yield _line("Esbeltez reduzida", r"\lambda_0", p["lambda0"], "",
                r"\sqrt{\dfrac{%s\cdot %s}{%s}}", area, fy, _term("N_e", p["Ne_kn"], "kN"))
    yield _reduction(r"\chi", p["chi"], r"\lambda_0", p["lambda0"])
    expression, terms = "%s", (area,)
    if circular:
        if p["D_t"] > p["D_t_elastic_limit"]:
            expression = r"\left(\dfrac{0{,}038\cdot %s}{%s\cdot %s}+\dfrac{2}{3}\right)\cdot %s"
            terms = (_term("E", p["E_kn_cm2"], STRESS), _term("(D/t)", p["D_t"]), fy, area)
    else:
        yield _line("Flambagem local", r"N_\ell", p["N_local_kn"], "kN",
                    r"\dfrac{%s\cdot\pi^2\cdot %s\cdot %s}{12(1-%s^2)\cdot %s^2}",
                    _term(r"k_\ell", p["k_local"]), _term("E", p["E_kn_cm2"], STRESS),
                    area, _term(r"\nu", p["nu"]), _term("(b/t)", p["b_t_max"]))
        yield _line("Esbeltez local", r"\lambda_p", p["lambda_p_local"], "",
                    r"\sqrt{\dfrac{%s\cdot %s\cdot %s}{%s}}", chi, area, fy,
                    _term(r"N_\ell", p["N_local_kn"], "kN"))
        if p["lambda_p_local"] > 0.776:
            local = _term(r"\lambda_p", p["lambda_p_local"])
            expression = r"%s\cdot\dfrac{1-0{,}15/%s^{0{,}8}}{%s^{0{,}8}}"
            terms = (area, local, local)
    yield _line("Área efetiva da parede", "A_{ef}", p["Aef_cm2"], "cm^2", expression, *terms)
    yield _line("Resistência de cálculo à compressão", "N_{c,Rd}", p["Nc_Rd_kn"], "kN",
                r"\dfrac{%s\cdot %s\cdot %s}{%s}", chi, _term("A_{ef}", p["Aef_cm2"], "cm^2"),
                fy, _term(r"\gamma", p["gamma_a1"]))


def _flt_reduction(p):
    label = "Fator de redução para flambagem lateral com torção"
    slenderness = p["lambda_ltb"]
    chi = p["chi_flt"]
    if slenderness <= 0.6:
        latex = rf"\lambda_0 = {_num(slenderness)}\leq 0{{,}}6\quad\Rightarrow\quad\chi_{{FLT}} = {_num(chi)}"
        return label, latex, f"λ₀ = {slenderness:.4f} ≤ 0.6 → χFLT = {chi:g}".replace(".", ",")
    expression = (r"1{,}11(1-0{,}278\cdot %s^2)" if slenderness < 1.336
                  else r"\dfrac{1}{%s^2}")
    return _line(label, r"\chi_{FLT}", chi, "", expression, _term(r"\lambda_0", slenderness))


def _bending(p, circular, axis, fy, elastic, section, material):
    gamma = _term(r"\gamma_{a1}", GAMMA_A1)
    symbol = "M_{"+axis+",Rd}"
    if circular:
        ratio = _term(r"\lambda", p["D_t"])
        w = _term("W", p["W_cm3"], "cm^3")
        yield _line("Esbeltez da parede", r"\lambda", p["D_t"], "", r"\dfrac{%s}{%s}",
                    _term("D", section["D_mm"], "mm"), _term("t", section["t_mm"], "mm"))
        for suffix, factor in (("p", "0{,}07"), ("r", "0{,}31")):
            yield _line("Limite de esbeltez local", r"\lambda_"+suffix, p["lambda_"+suffix], "",
                        factor + r"\dfrac{%s}{%s}", elastic, fy)
        if p["branch"] == "plástico":
            expr, terms = r"%s\cdot %s", (_term("Z_p", p["Zp_cm3"], "cm^3"), fy)
        elif p["branch"] == "intermediário":
            expr, terms = r"\left(\dfrac{0{,}021\cdot %s}{%s}+%s\right)\cdot %s", (elastic, ratio, fy, w)
        else:
            expr, terms = r"\dfrac{0{,}33\cdot %s\cdot %s}{%s}", (elastic, w, ratio)
        yield _moment_line("Momento nominal resistente", "M_n", p["Mn_kn_cm"], expr, *terms)
        yield _moment_line("Momento resistente de cálculo", symbol, p["MRd_kn_cm"],
                    r"\dfrac{%s}{%s}", _term("M_n", p["Mn_kn_cm"], MOMENT), gamma)
        return

    prefix = "M"+axis.upper()+"_Rd_"
    w = _term("W_"+axis, p["W"+axis.upper()+"_cm3"], "cm^3")
    yield _moment_line("Momento crítico de flambagem local", r"M_\ell", p["M_local_kn_cm"],
                r"\dfrac{%s\cdot\pi^2\cdot %s\cdot %s}{12(1-%s^2)\cdot %s^2}",
                _term(r"k_\ell", p["k_local"]), elastic, w, _term(r"\nu", material["nu"]),
                _term("(b_w/t)", p["bw_mm"]/section["t_mm"]))
    yield _line("Esbeltez local", r"\lambda_p", p["lambda_local"], "",
                r"\sqrt{\dfrac{%s\cdot %s}{%s}}", w, fy, _term(r"M_\ell", p["M_local_kn_cm"], MOMENT))
    if p["lambda_local"] > 0.673:
        local = _term(r"\lambda_p", p["lambda_local"])
        yield _line("Módulo resistente efetivo", "W_{ef}", p["Wef_cm3"], "cm^3",
                    r"%s\cdot\dfrac{1-0{,}22/%s}{%s}", w, local, local)
    else:
        yield _line("Módulo resistente efetivo", "W_{ef}", p["Wef_cm3"], "cm^3", "%s", w)
    perpendicular = "z" if axis == "y" else "y"
    yield _moment_line("Momento crítico de flambagem lateral", "M_e", p["Me_kn_cm"],
                r"%s\sqrt{\dfrac{\pi^2\cdot %s\cdot %s}{(%s)^2}\cdot %s\cdot %s}",
                _term("C_b", p["Cb"]), elastic,
                _term("I_"+perpendicular, section["I"+perpendicular+"_cm4"], "cm^4"),
                _term("L_b", p["Lb_cm"], "cm"), _term("G", material["G_kn_cm2"], STRESS),
                _term("J", section["J_cm4"], "cm^4"))
    yield _line("Esbeltez reduzida para flambagem lateral com torção", r"\lambda_0", p["lambda_ltb"], "",
                r"\sqrt{\dfrac{%s\cdot %s}{%s}}", w, fy, _term("M_e", p["Me_kn_cm"], MOMENT))
    yield _moment_line("Resistência à flexão local", "M_{Rd,loc}", p[prefix+"local_kn_cm"],
                r"\dfrac{%s\cdot %s}{%s}", _term("W_{ef}", p["Wef_cm3"], "cm^3"), fy, gamma)
    yield _flt_reduction(p)
    yield _moment_line("Flambagem lateral com torção", "M_{Rd,FLT}", p[prefix+"ltb_kn_cm"],
                r"\dfrac{%s\cdot %s\cdot %s}{%s}", _term(r"\chi_{FLT}", p["chi_flt"]),
                _term("W_{c,ef}", p["Wc_ef_cm3"], "cm^3"), fy, gamma)
    yield _line("Momento resistente de cálculo", symbol, p["MRd_kn_cm"] / 100, r"kN\,m",
                r"\min(%s\,;\,%s)", _term("M_{Rd,loc}", p[prefix+"local_kn_cm"] / 100, r"kN\,m"),
                _term("M_{Rd,FLT}", p[prefix+"ltb_kn_cm"] / 100, r"kN\,m"))


def _shear(p, circular, axis, fy, elastic):
    gamma = _term(r"\gamma", p["gamma_a1"])
    symbol = "V_{"+axis+",Rd}"
    if circular:
        ratio = _term("(D/t)", p["D_t"])
        yield _line("Tensão de cisalhamento em função do comprimento", r"\tau_1", p["tau_1_kn_cm2"], STRESS,
                    r"\min\left(\dfrac{1{,}6\cdot %s}{\sqrt{(%s/%s)\cdot %s^{1{,}25}}}\,;\,0{,}6\cdot %s\right)",
                    elastic, _term("L_v", p["Lv_cm"], "cm"), _term("D", p["D_cm"], "cm"), ratio, fy)
        yield _line("Tensão de cisalhamento em função da parede", r"\tau_2", p["tau_2_kn_cm2"], STRESS,
                    r"\min\left(\dfrac{0{,}78\cdot %s}{%s^{1{,}5}}\,;\,0{,}6\cdot %s\right)", elastic, ratio, fy)
        yield _line("Tensão crítica de cisalhamento", r"\tau_{cr}", p["tau_cr_kn_cm2"], STRESS,
                    r"\max(%s\,;\,%s)", *(_term(r"\tau_"+i, p["tau_"+i+"_kn_cm2"], STRESS) for i in "12"))
        yield _line("Resistência ao cisalhamento", symbol, p["V_Rd_kn"], "kN",
                    r"\dfrac{0{,}5\cdot %s\cdot %s}{%s}", _term(r"\tau_{cr}", p["tau_cr_kn_cm2"], STRESS),
                    _term("A_g", p["Ag_cm2"], "cm^2"), gamma)
        return
    h, t = _term("h", p["h_flat_cm"], "cm"), _term("t", p["t_cm"], "cm")
    kv = _term("k_v", p["kv"])
    if p["branch"] == "escoamento":
        expr, terms = r"\dfrac{0{,}6\cdot %s\cdot %s\cdot %s}{%s}", (fy, h, t, gamma)
    elif p["branch"] == "transição":
        expr, terms = r"\dfrac{0{,}65(%s)^2\sqrt{%s\cdot %s\cdot %s}}{%s}", (t, kv, fy, elastic, gamma)
    else:
        expr, terms = r"\dfrac{0{,}905\cdot %s\cdot %s\cdot (%s)^3}{%s\cdot %s}", (elastic, kv, t, h, gamma)
    yield _line("Resistência por parede", "V_{Rd,1}", p["V_per_wall_kn"], "kN", expr, *terms)
    yield _line("Resistência ao cisalhamento", symbol, p["V_Rd_kn"], "kN",
                r"2\cdot %s", _term("V_{Rd,1}", p["V_per_wall_kn"], "kN"))


def _torsion(p, circular, section, fy, elastic):
    wt = _term("W_T", p["WT_cm3"], "cm^3")
    gamma = _term(r"\gamma_{a1}", GAMMA_A1)
    t = _term("t", section["t_mm"]/10, "cm")
    if circular:
        yield _line("Módulo resistente à torção", "W_T", p["WT_cm3"], "cm^3",
                    r"\dfrac{\pi(%s-%s)^2\cdot %s}{2}", _term("D", section["D_mm"]/10, "cm"), t, t)
        ratio = _term("(D/t)", p["D_t"])
        yield _moment_line("Torção em função do comprimento", "T_{Rd,1}", p["T_branch_1_kn_cm"],
                    r"\dfrac{%s}{%s}\min\left(\dfrac{1{,}23\cdot %s}{%s^{1{,}25}\sqrt{%s/%s}}\,;\,0{,}6\cdot %s\right)",
                    wt, gamma, elastic, ratio, _term("L", p["L_cm"], "cm"),
                    _term("D", section["D_mm"]/10, "cm"), fy)
        yield _moment_line("Torção em função da parede", "T_{Rd,2}", p["T_branch_2_kn_cm"],
                    r"\dfrac{%s}{%s}\min\left(\dfrac{0{,}6\cdot %s}{%s^{1{,}5}}\,;\,0{,}6\cdot %s\right)",
                    wt, gamma, elastic, ratio, fy)
        yield _line("Resistência à torção", "T_{Rd}", p["T_Rd_kn_cm"] / 100, r"kN\,m",
                    r"\max(%s\,;\,%s)", *(_term("T_{Rd,"+i+"}", p["T_branch_"+i+"_kn_cm"] / 100, r"kN\,m")
                                           for i in "12"))
        return
    yield _line("Módulo resistente à torção", "W_T", p["WT_cm3"], "cm^3",
                r"2(%s-%s)(%s-%s)\cdot %s-4{,}5(4-\pi)(%s)^3",
                _term("b", section["b_mm"]/10, "cm"), t, _term("h", section["h_mm"]/10, "cm"), t, t, t)
    ratio = _term("(h/t)", p["h_t"])
    if p["branch"] == "escoamento":
        expr, terms = r"\dfrac{0{,}6\cdot %s\cdot %s}{%s}", (wt, fy, gamma)
    elif p["branch"] == "transição":
        expr = r"\dfrac{0{,}6\cdot %s\cdot %s\cdot 2{,}45\sqrt{%s/%s}}{%s\cdot %s}"
        terms = (wt, fy, elastic, fy, ratio, gamma)
    else:
        expr, terms = r"\dfrac{0{,}46\pi^2\cdot %s\cdot %s}{%s^2\cdot %s}", (wt, elastic, ratio, gamma)
    yield _moment_line("Resistência à torção", "T_{Rd}", p["T_Rd_kn_cm"], expr, *terms)


def _ratio(symbol, value, demand, resistance, unit, *, scale=1):
    expression = r"\dfrac{" + symbol % "Sd" + "}{" + symbol % "Rd" + "}"
    if demand is None or not resistance:
        return _term(expression, value)
    return expression, r"\dfrac{" + _quantity(demand / scale, unit) + "}{" + _quantity(resistance / scale, unit) + "}"


def _interaction(key, p, circular, utilization):
    if key == "moment_shear":
        vy, vz = (_term("V_{"+i+",Sd}", p["V_"+i+"_sd_kn"], "kN") for i in "yz")
        if not circular:
            yield _line("Taxa de utilização", r"\eta", utilization*100, "%",
                        r"\max\left(\dfrac{%s}{%s}\,;\,\dfrac{%s}{%s}\right)",
                        vy, _term("V_{y,Rd}", p["V_y_rd_kn"], "kN"),
                        vz, _term("V_{z,Rd}", p["V_z_rd_kn"], "kN"))
            return
        yield _line("Tensão solicitante resultante", r"\tau_{Sd}", p["tau_sd_kn_cm2"], STRESS,
                    r"\dfrac{2\sqrt{(%s)^2+(%s)^2}}{%s}", vy, vz, _term("A_g", p["Ag_cm2"], "cm^2"))
        yield _line("Tensão elástica crítica", r"\tau_e", p["tau_e_kn_cm2"], STRESS,
                    r"\max(%s\,;\,%s)", *(_term(r"\tau_{e"+i+"}", p["tau_"+i+"_elastic_kn_cm2"], STRESS)
                                          for i in "12"))
        yield _line("Esbeltez reduzida ao cisalhamento", r"\lambda_{0,cis}", p["lambda0_shear"], "",
                    r"\sqrt{\dfrac{0{,}6\cdot %s}{%s}}", _term("f_y", p["fy_kn_cm2"], STRESS),
                    _term(r"\tau_e", p["tau_e_kn_cm2"], STRESS))
        yield _reduction(r"\chi_{cis}", p["chi_shear"], r"\lambda_{0,cis}", p["lambda0_shear"])
        resistance = min(p["tau_yield_rd_kn_cm2"], p["tau_stability_rd_kn_cm2"])
        yield _line("Condição de resistência", r"\tau_{Rd}", resistance, STRESS,
                    r"\min(%s\,;\,%s)", _term(r"\tau_{Rd,y}", p["tau_yield_rd_kn_cm2"], STRESS),
                    _term(r"\tau_{Rd,inst}", p["tau_stability_rd_kn_cm2"], STRESS))
        expr = r"\dfrac{%s}{%s}"
        terms = (_term(r"\tau_{Sd}", p["tau_sd_kn_cm2"], STRESS), _term(r"\tau_{Rd}", resistance, STRESS))
    elif key == "torsion_interaction":
        expr = "%s+%s+(%s+%s)^2"
        terms = (
            _term(r"\dfrac{N_{Sd}}{N_{Rd}}", p["axial_ratio"]),
            _term(r"\dfrac{M_{Sd}}{M_{Rd}}", p["moment_ratio"]),
            _term(r"\dfrac{V_{Sd}}{V_{Rd}}", p["shear_ratio"]),
            _ratio("T_{%s}", p["torsion_ratio"], p.get("torque_sd_kn_cm"), p.get("torque_rd_kn_cm"), MOMENT),
        )
    else:
        expr = "%s+%s"
        terms = tuple(
            _ratio("M_{"+i+",%s}", p["ratio_"+i if key == "flexao_obliqua" else "moment_"+i+"_ratio"],
                   p.get("applied_m"+i+"_kn_cm"), p.get("m"+i+"_rd_kn_cm"), r"kN\,m", scale=100)
            for i in "yz"
        )
        if key != "flexao_obliqua":
            axial = _ratio("N_{%s}", p["axial_ratio"], p.get("axial_sd_kn"), p.get("axial_rd_kn"), "kN")
            terms = (axial, *terms)
            if circular:
                expr = r"%s+\dfrac{8}{9}(%s+%s)" if p["axial_ratio"] >= 0.2 else r"\dfrac{1}{2}\cdot %s+%s+%s"
            else:
                expr = "%s+%s+%s"
    yield _line("Taxa de utilização", r"\eta", utilization*100, "%", expr, *terms)


def equations_for(key, item, summary, circular):
    p = item.get("parameters") or {}
    if not p or item.get("status") == "not_checked" or (key == "torsion" and not p.get("T_Rd_kn_cm")):
        return
    if key == "torsion_interaction" and item.get("status") == "not_applicable":
        demand, resistance = p["torque_sd_kn_cm"] / 100, p["torque_rd_kn_cm"] / 100
        ratio = _num(demand / resistance)
        formula, values = _ratio("T_{%s}", None, demand, resistance, r"kN\,m")
        latex = rf"{formula} = {values} = {ratio}\leq 0{{,}}20"
        fallback = f"{demand:.4f} kN·m / {resistance:.4f} kN·m = {demand/resistance:.4f} ≤ 0.20"
        yield "Verificação da necessidade de interação com torção", latex, fallback.replace(".", ",")
        return
    material = summary.get("material_parameters") or p
    section = summary.get("section_parameters") or {}
    if key == "axial_tension":
        yield from _tension(p, circular)
        symbol, resistance = "N_{t,%s}", p["Nt_Rd_kn"]
    elif key == "axial_compression":
        yield from _compression(p, circular)
        symbol, resistance = "N_{c,%s}", p["Nc_Rd_kn"]
    elif key.startswith(("flexion_", "shear_")) or key == "torsion":
        fy = _term("f_y", material["fy_kn_cm2"], STRESS)
        elastic = _term("E", material["E_kn_cm2"], STRESS)
        axis = key[-1]
        if key.startswith("flexion_"):
            yield from _bending(p, circular, axis, fy, elastic, section, material)
            yield _line("Taxa de utilização", r"\eta", item["utilization"]*100, "%",
                        r"\dfrac{|%s|}{%s}",
                        _term(r"M_{"+axis+",Sd}", abs(item["applied_kn_cm"])/100, r"kN\,m"),
                        _term(r"M_{"+axis+",Rd}", p["MRd_kn_cm"]/100, r"kN\,m"))
            return
        elif key.startswith("shear_"):
            yield from _shear(p, circular, axis, fy, elastic)
            symbol, resistance = "V_{"+axis+",%s}", p["V_Rd_kn"]
        else:
            yield from _torsion(p, circular, section, fy, elastic)
            symbol, resistance = "T_{%s}", p["T_Rd_kn_cm"]
    else:
        if item.get("utilization") is not None:
            yield from _interaction(key, p, circular, item["utilization"])
        return
    moment = symbol.startswith(("M", "T"))
    unit = MOMENT if moment else "kN"
    demand = item.get("applied_kn_cm" if moment else "applied_kn")
    if demand is not None and item.get("utilization") is not None:
        if key == "torsion":
            demand, resistance, unit = demand / 100, resistance / 100, r"kN\,m"
        yield _line("Taxa de utilização", r"\eta", item["utilization"]*100, "%",
                    r"\dfrac{|%s|}{%s}", _term(symbol % "Sd", abs(demand), unit),
                    _term(symbol % "Rd", resistance, unit))
