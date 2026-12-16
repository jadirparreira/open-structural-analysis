import json
import logging

import pytest

from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.formed_equations import _compression, _shear, _tension, equations_for
from osa.ui.math_equations import equation_svg
from osa.verification.cold_formed import CHECKS, Capacities, sample_checks
from osa.verification.cold_formed_buckling import FAMILIES


def test_matplotlib_mathtext_font_fallback_does_not_emit_info_logs(caplog):
    logger = logging.getLogger("matplotlib.mathtext")
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        with caplog.at_level(logging.INFO):
            svg = equation_svg(r"T_{\perp,\mathrm{fallback}}")
        assert svg
        assert not any(
            record.name == "matplotlib.mathtext"
            and record.levelno == logging.INFO
            and record.getMessage().startswith("Substituting symbol")
            for record in caplog.records
        )
    finally:
        logger.setLevel(previous_level)


@pytest.mark.parametrize("method", ["MLE", "MSE", "MRD"])
def test_formed_equations_render_for_each_method_and_check(method):
    geometry = {"d": 220.0, "bf": 75.0, "c": 20.0, "t": 1.8}
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    capacity = Capacities("C Formado", tuple(geometry.items()), False, material, lengths, method=method)
    checks = sample_checks(capacity, {"axial": 20.0, "moment_y": 2.0, "moment_z": 0.5, "shear_y": 3.0, "shear_z": 5.0})
    checks["flexotracao"] = sample_checks(capacity, {"axial": -20.0, "moment_y": 2.0, "moment_z": 0.5})["flexotracao"]
    json.dumps(checks, allow_nan=False)
    memory = {"profile_type": "C Formado", "verification_summary": {"method": method}, **checks}

    for key, _, _, resistance_key in CHECKS:
        steps = list(equations_for(key, checks[key], resistance_key))
        assert steps, key
        assert all(equation_svg(expression) for _, expression, _ in steps), key
        html, equations = CalculationMemorialDialog.render_verification_section(memory, key, 340)
        assert equations
        assert all(marker in html and data.startswith(b"<?xml") for marker, data in equations.items())

    flexion_y = list(equations_for("flexion_y", checks["flexion_y"], "Mrd_kn_cm", "C Formado"))
    flexion_y_labels = [label for label, _, _ in flexion_y]
    assert "Fator de modificação da FLT no eixo Y" not in flexion_y_labels
    critical_moment = next(expression for label, expression, _ in flexion_y if label == "Momento crítico com Cb")
    critical_moment_parts = critical_moment.split(" = ")
    assert len(critical_moment_parts) == 4
    assert r"C_{b,y}" in critical_moment_parts[1]
    assert r"C_{b,y}" not in critical_moment_parts[2]
    assert r"\mathrm{mm}" in critical_moment_parts[2]
    assert r"\mathrm{N}" in critical_moment_parts[2]
    gross_yield = next(
        expression for label, expression, _ in flexion_y if label == "Momento de início de escoamento da seção bruta"
    )
    assert r"W_y" in gross_yield
    assert r"W_g" not in gross_yield
    assert r"\mathrm{cm^3}" in gross_yield
    assert r"\mathrm{kN/cm^2}" in gross_yield
    assert "10^6" not in gross_yield
    flt_reduction = next(
        expression
        for label, expression, _ in flexion_y
        if label == "Fator de redução para flambagem lateral com torção"
    )
    if len(flt_reduction.split(" = ")) == 4:
        assert r"\lambda_0" in flt_reduction.split(" = ")[1]
        assert r"\lambda_0" not in flt_reduction.split(" = ")[2]

    flexion_z = list(equations_for("flexion_z", checks["flexion_z"], "Mrd_z_kn_cm", "C Formado"))
    assert "Fator de modificação da FLT no eixo Z" in {label for label, _, _ in flexion_z}

    compression = list(equations_for("axial_compression", checks["axial_compression"], "Nc_Rd_kn"))
    expected = {"MLE": "Área efetiva", "MSE": "Esbeltez local da seção", "MRD": "Força nominal por flambagem global"}
    assert expected[method] in {label for label, _, _ in compression}
    global_slenderness = next(expression for label, expression, _ in compression if label == "Esbeltez reduzida global")
    assert r"\mathrm{cm^2}" in global_slenderness
    assert r"\mathrm{kN/cm^2}" in global_slenderness
    assert "10^3" not in global_slenderness
    distortional_factor = next(
        expression for label, expression, _ in compression if label == "Fator de redução distorcional"
    )
    factor_parts = distortional_factor.split(" = ")
    assert len(factor_parts) == 4
    assert r"\lambda_{dist}" in factor_parts[1]
    assert r"\lambda_{dist}" not in factor_parts[2]
    assert "0{,}25" in factor_parts[2]
    assert "1{,}2" in factor_parts[2]
    distortional_resistance = next(
        expression for label, expression, _ in compression if label == "Resistência por flambagem distorcional"
    )
    assert r"\mathrm{cm^2}" in distortional_resistance
    assert r"\mathrm{kN/cm^2}" in distortional_resistance
    assert "10^3" not in distortional_resistance
    if method == "MRD":
        nominal_force = next(
            expression for label, expression, _ in compression if label == "Força nominal por flambagem global"
        )
        assert r"\mathrm{cm^2}" in nominal_force
        assert r"\mathrm{kN/cm^2}" in nominal_force
        assert "10^3" not in nominal_force
    else:
        effective_area = next(expression for label, expression, _ in compression if label == "Área efetiva")
        assert r"\mathrm{cm^2}" in effective_area
        assert r"\mathrm{mm^2}" not in effective_area
        global_resistance = next(
            expression for label, expression, _ in compression if label == "Resistência por flambagem global e local"
        )
        assert r"\mathrm{cm^2}" in global_resistance
        assert r"\mathrm{kN/cm^2}" in global_resistance
        assert "10^3" not in global_resistance


@pytest.mark.parametrize("family", sorted(FAMILIES))
@pytest.mark.parametrize("method", ["MLE", "MSE", "MRD"])
def test_formed_equations_render_for_each_profile_family(family, method):
    geometry = {"d": 220.0, "bf": 75.0, "c": 20.0, "t": 1.8}
    if family == "L Formado":
        geometry.pop("c")
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    capacity = Capacities(family, tuple(geometry.items()), False, material, lengths, method=method)
    checks = sample_checks(
        capacity,
        {"axial": 20.0, "moment_y": 2.0, "moment_z": 0.5, "shear_y": 3.0, "shear_z": 5.0},
    )
    checks["flexotracao"] = sample_checks(
        capacity,
        {"axial": -20.0, "moment_y": 2.0, "moment_z": 0.5},
    )["flexotracao"]
    memory = {"profile_type": family, "verification_summary": {"method": method}, **checks}

    for key, _, _, resistance_key in CHECKS:
        steps = list(equations_for(key, checks[key], resistance_key, family))
        unavailable = (checks[key].get("parameters") or {}).get("unavailable")
        if unavailable:
            assert not steps, (family, method, key)
            html, equations = CalculationMemorialDialog.render_verification_section(memory, key, 500)
            assert unavailable in html, (family, method, key)
            assert not equations, (family, method, key)
            continue
        for _, expression, _ in steps:
            assert equation_svg(expression), (family, key, expression)
        if steps:
            html, equations = CalculationMemorialDialog.render_verification_section(memory, key, 500)
            assert equations, (family, key)
            assert all(marker in html for marker in equations), (family, key)


def test_saved_formed_checks_without_step_inputs_still_render_resistance_and_utilization():
    memory = {
        "profile_type": "Z90 Formado",
        "axial_tension": {
            "parameters": {"Nt_Rd_kn": 100.0, "Nt_escoamento_kn": 100.0, "Nt_ruptura_kn": 110.0},
            "applied_kn": 25.0,
            "utilization": 0.25,
        },
    }
    content, equations = CalculationMemorialDialog.render_verification_section(memory, "axial_tension", 340)
    assert "Taxa de utilização" in content
    assert len(equations) >= 4


def test_formed_tension_substitution_shows_units_for_each_value():
    steps = list(
        _tension(
            {
                "Ag_mm2": 711.279,
                "An0_mm2": 650.0,
                "fy_mpa": 250.0,
                "fu_mpa": 400.0,
                "Nt_escoamento_kn": 161.6543,
                "Nt_ruptura_kn": 192.5926,
            },
            161.6543,
        )
    )

    gross_yield_equation = steps[0][1]
    assert r"7{,}1128\,\mathrm{cm^2}" in gross_yield_equation
    assert r"25\,\mathrm{kN/cm^2}" in gross_yield_equation
    assert r"1{,}1" in gross_yield_equation
    assert r"10^3" not in gross_yield_equation

    net_section_equation = steps[1][1]
    assert r"6{,}5\,\mathrm{cm^2}" in net_section_equation
    assert r"40\,\mathrm{kN/cm^2}" in net_section_equation
    assert r"1{,}35" in net_section_equation

    minimum_equation = steps[2][1]
    assert r"161{,}6543\,\mathrm{kN}" in minimum_equation
    assert r"192{,}5926\,\mathrm{kN}" in minimum_equation

    memory = {
        "axial_tension": {
            "parameters": {
                "Nt_Rd_kn": 161.6543,
                "Nt_escoamento_kn": 161.6543,
                "Nt_ruptura_kn": 192.5926,
            },
            "applied_kn": 0.0,
            "utilization": 0.0,
        },
    }
    rate = list(equations_for("axial_tension", memory["axial_tension"], "Nt_Rd_kn"))[-1][1]
    assert r"161{,}6543\,\mathrm{kN}" in rate
    assert r"= 0\,\%" in rate
    assert r"\cdot 100\,\%" in rate


def test_formed_shear_substitution_shows_units_for_each_dimensional_input():
    steps = list(
        _shear(
            {
                "plates": [
                    {
                        "h_mm": 75.0,
                        "t_mm": 1.0,
                        "kv": 5.0,
                        "fy_mpa": 250.0,
                        "E_mpa": 200000.0,
                        "V_Rd_kn": 100.0,
                    }
                ],
            },
            "y",
            100.0,
        )
    )
    shear_formula = next(expression for label, expression, _ in steps if label == "Resistência ao cortante da chapa 1")

    assert r"\left(0{,}1\,\mathrm{cm}\right)^2" in shear_formula
    assert r"5\cdot 2{,}5\,\mathrm{kN/cm^2}\cdot 2000\,\mathrm{kN/cm^2}" in shear_formula
    assert equation_svg(shear_formula)
    condition = next(expression for label, expression, _ in steps if label == "Condição para resistência da chapa 1")
    assert r"\dfrac{h}{t}" in condition
    assert r"\Longrightarrow" in condition
    assert r"0{,}65t^2\sqrt{k_{v,1} f_y E}" in condition
    assert equation_svg(condition)


def test_inapplicable_flexural_tension_memorial_shows_demands_and_reason():
    steps = list(equations_for("flexotracao", {
        "parameters": {"N_sd": 0.0, "My_sd": 2.0, "Mz_sd": 0.5},
        "utilization": None,
    }, None))

    labels = [label for label, _, _ in steps]
    assert "Força axial de tração solicitante" in labels
    assert "Momento solicitante em y" in labels
    assert "Momento solicitante em z" in labels
    reason = next(expression for label, expression, _ in steps if label == "Aplicabilidade da flexotração")
    assert equation_svg(reason)


def test_distortional_reduction_of_one_renders_without_repeated_equalities():
    equations = list(
        _compression(
            {
                "Nc_global_rd_kn": 2500.0,
                "Nc_dist_rd_kn": 2500.0 / 1.2,
                "Ag_mm2": 10000.0,
                "fy_mpa": 250.0,
                "N_Re_kn": 2500.0,
                "Ne_kn": 2500.0,
                "N_dist_kn": 10000.0,
            },
            2500.0 / 1.2,
        )
    )
    factor = next(expression for label, expression, _ in equations if label == "Fator de redução distorcional")

    assert factor == r"\chi_{dist} = 1"
    assert equation_svg(factor)
