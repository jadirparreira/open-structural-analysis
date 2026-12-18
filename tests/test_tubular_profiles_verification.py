from types import SimpleNamespace

import pytest

from osa.domain import AnalysisResult
from osa.memorial_data import calculation_memory
from osa.model import StructuralModel
from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.property_panel import PropertyPanel
from osa.ui.verification_worker import verify_model
from osa.verification.tubular_profiles import MEMORIAL_KEYS, _rect_bending_local_k


def _model(family, geometry, loads=None, length=0.5):
    model = StructuralModel()
    model.add_node("A", 0.0, 0.0, 0.0)
    model.add_node("B", 0.0, 0.0, length)
    model.update_node_supports("A", (True,) * 6)
    model.update_node_supports("B", (True,) * 6)
    model.add_bar("T1", "A", "B")
    model.update_bar_material("T1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("T1", family)
    model.update_member_profile("T1", family, geometry)
    model.analysis_results = [AnalysisResult(
        model.revision,
        "ELU",
        member_results={"T1": {"samples": [loads or {
            "x": 0.0, "axial": 10.0, "moment_y": 0.1, "moment_z": 0.08,
            "shear_y": 1.0, "shear_z": 1.5, "torque": 0.005,
        }]}}
    )]
    return model


def test_detailed_annex_contains_only_tubular_checks():
    from osa.reports.memorial_latex import element_annex_body

    model = _model("Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0})
    model.verification_results = verify_model(model)["results"]
    body = element_annex_body(calculation_memory(model, ("T1",)))
    assert "Dados da seção e comprimentos" not in body
    assert "Propriedades do aço" not in body
    assert "Hipóteses e escopo" not in body
    assert "Cortantes simultâneos" in body and r"\displaystyle" in body


@pytest.mark.parametrize(("family", "geometry", "standard"), [
    ("Tubular Quadrado", {"b": 100.0, "t": 4.0}, "NBR 14762:2010 e NBR 8800:2024"),
    ("Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0}, "NBR 14762:2010 e NBR 8800:2024"),
    ("Tubular Circular", {"D": 100.0, "t": 4.0}, "NBR 8800:2024"),
])
def test_tubular_sections_run_through_their_normative_route_and_render_memorial(
    family, geometry, standard,
):
    model = _model(family, geometry)

    result = verify_model(model)
    summary = result["results"]["bar:T1"]
    checks = summary["checks"]

    assert result["summary"]["with_routine"] == 1
    assert result["summary"]["without_routine"] == 0
    assert summary["standard"] == standard
    assert checks["axial_tension"]["status"] == "not_applicable"
    assert checks["axial_compression"]["status"] == "checked"
    assert checks["flexion_y"]["status"] == "checked"
    assert checks["flexion_z"]["status"] == "checked"
    assert checks["shear_y"]["status"] == "checked"
    assert checks["shear_z"]["status"] == "checked"

    model.verification_results = result["results"]
    panel_context = SimpleNamespace(window=SimpleNamespace(model=model))
    assert PropertyPanel._has_verification_routine(panel_context, ("T1",))
    element_result = PropertyPanel._verification_result_for(panel_context, ("T1",))
    assert element_result["utilization"] is not None
    assert element_result["critical_check"]
    assert element_result["critical_combination"]

    memory = calculation_memory(model, ("T1",))
    latex = {}
    html = CalculationMemorialDialog._render(memory, {}, equation_latex=latex)
    assert html.count("<p><b>") == 12
    assert "Momento e cortante" not in html
    assert "Cortantes simultâneos" in html
    assert memory["axial_tension"]["applied_kn"] == 0
    assert memory["axial_tension"]["critical_combination"] == "ELU"
    assert "applied_kn" not in checks["axial_tension"]
    assert memory["flexocompressao"]["status"] == "checked"
    assert any("N_{t,Rd,g} =" in eq and "cm^2" in eq for eq in latex.values())
    assert any("0\\,\\%" in eq for eq in latex.values())
    assert family in html
    assert standard in html
    basis = "NBR 8800:2024 - 5.3.2-5.3.4.3" if family == "Tubular Circular" else "NBR 14762:2010 - 9.7"
    assert f"Compressão axial · {basis}" in html
    assert f"({basis})" in html
    assert "Torção · NBR 8800:2024 - 5.5.2.1" in html
    assert "NBR 14762:2010 - NBR" not in html
    assert "NBR 8800:2024" in html
    assert "Verificações" in html


def test_rectangular_tube_only_uses_visible_checks_for_moment_and_shear():
    model = _model("Tubular Retangular", {"b": 80, "h": 120, "t": 4})
    checks = verify_model(model)["results"]["bar:T1"]["checks"]
    my = checks["flexion_y"]["parameters"]["MRd_kn_cm"] / 100
    vz = checks["shear_z"]["parameters"]["V_Rd_kn"]
    model.analysis_results[0].member_results["T1"]["samples"] = [
        {"x": 0, "moment_y": 0.8 * my, "shear_z": 0.9 * vz},
    ]
    result = verify_model(model)
    summary = result["results"]["bar:T1"]
    assert summary["checks"]["moment_shear"]["status"] == "not_applicable"
    assert summary["critical_check"] == "Cortante em z"
    assert summary["utilization"] == pytest.approx(0.9)
    assert result["summary"]["rejected"] == 0


def test_square_tube_tension_checks_gross_yield_and_net_rupture_outside_connection():
    model = _model(
        "Tubular Quadrado", {"b": 100.0, "t": 4.0},
        {"x": 0.0, "axial": 10.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    result = verify_model(model)["results"]["bar:T1"]
    tension = result["checks"]["axial_tension"]
    parameters = tension["parameters"]

    assert parameters["An0_cm2"] == parameters["Ag_cm2"]
    assert parameters["net_rupture_Nt_Rd_kn"] == pytest.approx(
        parameters["An0_cm2"] * parameters["fu_kn_cm2"] / 1.35
    )
    assert parameters["gross_yield_Nt_Rd_kn"] == pytest.approx(
        parameters["Ag_cm2"] * parameters["fy_kn_cm2"] / 1.10
    )
    assert parameters["Nt_Rd_kn"] == pytest.approx(min(
        parameters["gross_yield_Nt_Rd_kn"], parameters["net_rupture_Nt_Rd_kn"]
    ))
    memory = calculation_memory(model, ("T1",))
    memory["axial_tension"] = tension
    html, _ = CalculationMemorialDialog.render_verification_section(memory, "axial_tension", 600)
    assert "Ruptura da seção líquida fora da ligação" in html
    assert "Resistência de cálculo à tração" in html


def test_square_tube_only_reports_visible_tension_checks():
    model = _model(
        "Tubular Quadrado", {"b": 100.0, "t": 4.0}, length=13.0,
        loads={"x": 0.0, "axial": -1.0, "moment_y": 0.0, "moment_z": 0.0,
               "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    verification = verify_model(model)
    summary = verification["results"]["bar:T1"]

    assert tuple(summary["checks"]) == MEMORIAL_KEYS
    assert summary["critical_check"] == "Tração axial"
    assert verification["summary"]["rejected"] == 0
    model.verification_results = verification["results"]
    html = CalculationMemorialDialog._render(calculation_memory(model, ("T1",)), {})
    assert "Esbeltez recomendada à tração" not in html


def test_square_tube_uses_configured_net_area_outside_connection():
    model = _model(
        "Tubular Quadrado", {"b": 100.0, "t": 4.0},
        {"x": 0.0, "axial": 10.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    model.update_bar_calculation_property("T1", "An0", 800.0)
    result = verify_model(model)["results"]["bar:T1"]
    parameters = result["checks"]["axial_tension"]["parameters"]

    assert parameters["An0_cm2"] == pytest.approx(8.0)
    assert parameters["net_rupture_Nt_Rd_kn"] == pytest.approx(
        8.0 * parameters["fu_kn_cm2"] / 1.35
    )


def test_circular_tube_tension_uses_nbr8800_effective_net_area_and_renders_it():
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0},
        {"x": 0.0, "axial": -10.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    model.update_bar_calculation_property("T1", "An0", 800.0)
    model.update_bar_calculation_property("T1", "Ct", 0.8)

    tension = verify_model(model)["results"]["bar:T1"]["checks"]["axial_tension"]
    parameters = tension["parameters"]

    assert parameters["An0_cm2"] == pytest.approx(8.0)
    assert parameters["Ct"] == pytest.approx(0.8)
    assert parameters["Ae_cm2"] == pytest.approx(6.4)
    assert parameters["net_rupture_Nt_Rd_kn"] == pytest.approx(
        6.4 * parameters["fu_kn_cm2"] / 1.35
    )
    assert parameters["Nt_Rd_kn"] == pytest.approx(min(
        parameters["gross_yield_Nt_Rd_kn"], parameters["net_rupture_Nt_Rd_kn"]
    ))

    memory = calculation_memory(model, ("T1",))
    memory["axial_tension"] = tension
    html, equations = CalculationMemorialDialog.render_verification_section(memory, "axial_tension", 600)
    assert "Área líquida efetiva" in html
    assert "Ruptura da seção líquida fora da ligação" in html
    assert len(equations) >= 4


def test_circular_tube_resistances_match_nbr8800_local_area_bending_shear_and_torsion():
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 1.0},
        {"x": 0.0, "axial": 1.0, "moment_y": 0.1, "moment_z": 0.0,
         "shear_y": 1.0, "shear_z": 0.0, "torque": 0.1},
    )
    summary = verify_model(model)["results"]["bar:T1"]
    checks = summary["checks"]
    section = summary["section_parameters"]
    material = summary["material_parameters"]
    compression = checks["axial_compression"]["parameters"]
    bending = checks["flexion_y"]["parameters"]
    shear = checks["shear_y"]["parameters"]
    torsion = checks["torsion"]["parameters"]
    ratio = section["D_mm"] / section["t_mm"]

    expected_aef = (
        section["Ag_cm2"] if ratio <= 0.11 * material["E_kn_cm2"] / material["fy_kn_cm2"] else
        (0.038 * material["E_kn_cm2"] / (ratio * material["fy_kn_cm2"]) + 2.0 / 3.0)
        * section["Ag_cm2"]
    )
    assert compression["Aef_cm2"] == pytest.approx(expected_aef)
    assert compression["Nc_Rd_kn"] == pytest.approx(
        compression["chi"] * expected_aef * material["fy_kn_cm2"] / 1.10
    )

    expected_lambda_p = 0.07 * material["E_kn_cm2"] / material["fy_kn_cm2"]
    expected_lambda_r = 0.31 * material["E_kn_cm2"] / material["fy_kn_cm2"]
    expected_mn = (0.021 * material["E_kn_cm2"] / ratio + material["fy_kn_cm2"]) * section["Wy_cm3"]
    assert bending["lambda_p"] == pytest.approx(expected_lambda_p)
    assert bending["lambda_r"] == pytest.approx(expected_lambda_r)
    assert bending["Mn_kn_cm"] == pytest.approx(expected_mn)

    d_cm = section["D_mm"] / 10.0
    t_cm = section["t_mm"] / 10.0
    lv_cm = shear["Lv_cm"]
    tau_1 = min(
        1.60 * material["E_kn_cm2"] /
        (((lv_cm / d_cm) * ratio**1.25) ** 0.5),
        0.60 * material["fy_kn_cm2"],
    )
    tau_2 = min(0.78 * material["E_kn_cm2"] / ratio**1.5, 0.60 * material["fy_kn_cm2"])
    assert shear["tau_1_kn_cm2"] == pytest.approx(tau_1)
    assert shear["tau_2_kn_cm2"] == pytest.approx(tau_2)
    assert shear["V_Rd_kn"] == pytest.approx(
        0.5 * max(tau_1, tau_2) * section["Ag_cm2"] / 1.10
    )

    expected_wt = 3.141592653589793 * (d_cm - t_cm) ** 2 * t_cm / 2.0
    assert torsion["WT_cm3"] == pytest.approx(expected_wt)
    assert torsion["T_Rd_kn_cm"] == pytest.approx(max(
        torsion["T_branch_1_kn_cm"], torsion["T_branch_2_kn_cm"]
    ))


def test_rectangular_tube_only_reports_visible_tension_checks():
    model = _model(
        "Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0}, length=11.0,
        loads={"x": 0.0, "axial": -1.0, "moment_y": 0.0, "moment_z": 0.0,
               "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    verification = verify_model(model)
    summary = verification["results"]["bar:T1"]

    assert tuple(summary["checks"]) == MEMORIAL_KEYS
    assert summary["critical_check"] == "Tração axial"
    assert verification["summary"]["rejected"] == 0
    model.verification_results = verification["results"]
    html = CalculationMemorialDialog._render(calculation_memory(model, ("T1",)), {})
    assert "Esbeltez recomendada à tração" not in html


def test_rectangular_tube_uses_configured_net_area_in_axial_tension():
    model = _model(
        "Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0},
        {"x": 0.0, "axial": 10.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )
    model.update_bar_calculation_property("T1", "An0", 600.0)
    tension = verify_model(model)["results"]["bar:T1"]["checks"]["axial_tension"]
    parameters = tension["parameters"]

    assert parameters["An0_cm2"] == pytest.approx(6.0)
    assert parameters["net_rupture_Nt_Rd_kn"] == pytest.approx(
        6.0 * parameters["fu_kn_cm2"] / 1.35
    )
    assert parameters["Nt_Rd_kn"] == pytest.approx(min(
        parameters["gross_yield_Nt_Rd_kn"], parameters["net_rupture_Nt_Rd_kn"]
    ))


@pytest.mark.parametrize(("eta", "expected"), [
    (1.0, 5.5),
    (0.6, 14.5 + 178 * .6 - 602 * .6**2 + 649 * .6**3 - 234 * .6**4),
])
def test_closed_tube_major_axis_bending_uses_nbr14762_table12_coefficient(eta, expected):
    assert _rect_bending_local_k(eta) == pytest.approx(expected)


def test_rectangular_tube_bending_route_uses_table12_on_major_axis():
    model = _model(
        "Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0},
    )
    summary = verify_model(model)["results"]["bar:T1"]
    section = summary["section_parameters"]
    eta = min(section["flat_b_mm"], section["flat_h_mm"]) / max(
        section["flat_b_mm"], section["flat_h_mm"]
    )
    major_key = "flexion_y" if section["Iy_cm4"] >= section["Iz_cm4"] else "flexion_z"

    assert summary["checks"][major_key]["parameters"]["k_local"] == pytest.approx(
        _rect_bending_local_k(eta)
    )


def test_circular_tube_with_two_simultaneous_shear_axes_uses_nbr8800_stress_checks():
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0},
        {"x": 0.0, "axial": 0.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 1.0, "shear_z": 1.5, "torque": 0.0},
    )

    summary = verify_model(model)["results"]["bar:T1"]

    assert summary["checks"]["shear_y"]["status"] == "checked"
    assert summary["checks"]["shear_z"]["status"] == "checked"
    interaction = summary["checks"]["moment_shear"]
    parameters = interaction["parameters"]
    assert interaction["status"] == "checked"
    assert "5.5.2.3-b/d" in interaction["detail"]
    assert parameters["tau_sd_kn_cm2"] == pytest.approx(
        2.0 * (1.0**2 + 1.5**2) ** 0.5 / summary["section_parameters"]["Ag_cm2"]
    )
    assert parameters["lambda0_shear"] == pytest.approx(
        (0.60 * summary["material_parameters"]["fy_kn_cm2"] / parameters["tau_e_kn_cm2"]) ** 0.5
    )
    assert interaction["utilization"] == pytest.approx(max(
        parameters["yield_utilization"], parameters["stability_utilization"]
    ))

    memory = calculation_memory(model, ("T1",))
    memory["moment_shear"] = interaction
    html, equations = CalculationMemorialDialog.render_verification_section(memory, "moment_shear", 600)
    assert "Tensão solicitante resultante" in html
    assert "Condição de resistência" in html
    assert len(equations) >= 3


def test_circular_tube_does_not_claim_biaxial_shear_with_significant_torsion_is_checked():
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0},
        {"x": 0.0, "axial": 0.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 1.0, "shear_z": 1.5, "torque": 10.0},
    )

    checks = verify_model(model)["results"]["bar:T1"]["checks"]

    assert checks["moment_shear"]["status"] == "not_checked"
    assert "5.5.2.3" in checks["moment_shear"]["detail"]
    assert checks["torsion_interaction"]["status"] == "not_checked"


def test_rectangular_tube_outside_local_buckling_table_is_not_checked_without_crashing():
    model = _model("Tubular Retangular", {"b": 250.0, "h": 10.0, "t": 1.5})

    summary = verify_model(model)["results"]["bar:T1"]

    assert summary["checks"]["axial_compression"]["status"] == "not_checked"
    assert summary["checks"]["flexion_y"]["status"] == "not_checked"
    assert summary["checks"]["flexion_z"]["status"] == "not_checked"


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100.0, "t": 4.0}),
    ("Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0}),
    ("Tubular Circular", {"D": 100, "t": 4}),
])
def test_long_tube_uses_visible_compression_only(family, geometry):
    model = _model(family, geometry, length=11, loads={"x": 0, "axial": 0.01})
    verification = verify_model(model)
    element = verification["results"]["bar:T1"]
    assert tuple(element["checks"]) == MEMORIAL_KEYS
    assert element["critical_check"] == "Compressão axial"
    assert element["utilization"] == element["checks"]["axial_compression"]["utilization"]
    assert verification["summary"]["rejected"] == 0


def test_circular_tube_only_reports_visible_tension_checks():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from osa.ui.calculator_verifications import CalculatorVerifications

    _app = QApplication.instance() or QApplication([])
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0}, length=11.0,
        loads={"x": 0.0, "axial": -0.01, "moment_y": 0.0, "moment_z": 0.0,
               "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )

    verification = verify_model(model)
    element = verification["results"]["bar:T1"]
    model.verification_results = verification["results"]
    panel = CalculatorVerifications(model)
    panel.configure_for(("T1",))

    assert tuple(element["checks"]) == MEMORIAL_KEYS
    assert element["critical_check"] == "Tração axial"
    assert verification["summary"]["rejected"] == 0
    assert element["critical_check"] != "Esbeltez recomendada à tração"
    assert panel.accordions["tension_slenderness"].isHidden()

    memory = calculation_memory(model, ("T1",))
    html = CalculationMemorialDialog._render(memory, {})
    assert "Esbeltez recomendada à tração" not in html
    assert "NBR 8800:2024" in html
    panel.close()


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100.0, "t": 4.0}),
    ("Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0}),
    ("Tubular Circular", {"D": 100.0, "t": 4.0}),
])
def test_tube_memorial_renders_twelve_numerical_checks_from_coincident_samples(family, geometry):
    from osa.ui.math_equations import equation_svg
    from osa.ui.tubular_equations import equations_for

    model = _model(family, geometry)
    model.analysis_results.append(AnalysisResult(
        model.revision, "ELU 2", member_results={"T1": {"samples": [
            {"x": 0.1, "axial": -5, "moment_y": 1, "shear_z": 10, "torque": 5},
            {"x": 0.2, "shear_y": 15},
        ]}},
    ))
    model.verification_results = verify_model(model)["results"]
    memory = calculation_memory(model, ("T1",))
    summary = memory["verification_summary"]
    assert memory["moment_shear"]["critical_combination"] == "ELU"
    assert memory["moment_shear"]["parameters"]["V_y_sd_kn"] == 1
    assert memory["moment_shear"]["parameters"]["V_z_sd_kn"] == 1.5
    assert memory["torsion_interaction"]["critical_combination"] == "ELU 2"
    assert memory["flexotracao"]["critical_combination"] == "ELU 2"
    for key in MEMORIAL_KEYS:
        check = memory[key]
        assert check["status"] == "checked", key
        steps = list(equations_for(key, check, summary, family == "Tubular Circular"))
        assert steps[-1][0] == "Taxa de utilização", key
        if key in {"flexao_obliqua", "flexotracao", "flexocompressao"}:
            equation = steps[-1][1]
            unit = r"\mathrm{kN\,m}"
            assert equation.count(unit) == 4
            assert equation.count(r"\mathrm{kN}") == (0 if key == "flexao_obliqua" else 2)
            expected = "1" if key == "flexotracao" else "0{,}1"
            assert r"\dfrac{" + expected + r"\," + unit in equation
            assert "cm" not in equation
        if key == "torsion":
            if family == "Tubular Circular":
                maximum = steps[-2][1]
                assert r"\max(" in maximum and "cm" not in maximum
                assert maximum.count(r"\mathrm{kN\,m}") == 3
                for _, branch, _ in steps[1:3]:
                    cm, m = branch.split(" = ")[-2:]
                    assert cm.endswith(r"\mathrm{kN\,cm}")
                    assert m.endswith(r"\mathrm{kN\,m}") and m in maximum
                    assert float(m.split("\\")[0].replace("{,}", ".")) == pytest.approx(
                        float(cm.split("\\")[0].replace("{,}", ".")) / 100, abs=0.000051
                    )
            utilization = steps[-1][1]
            assert utilization.count(r"\mathrm{kN\,m}") == 2
            assert "cm" not in utilization
            assert r"5\,\mathrm{kN\,m}" in utilization
            assert steps[-2][1].split(" = ")[-1] in utilization
        for label, eq, _ in steps:
            if label == "Fator de redução para flambagem lateral com torção":
                assert r"\chi_{FLT}" in eq
            elif label.startswith("Torção em função"):
                assert eq.count(" = ") == 4
            elif family != "Tubular Circular" and label == "Resistência à torção":
                assert eq.count(" = ") == 4
                cm, m = eq.split(" = ")[-2:]
                assert cm.endswith(r"\mathrm{kN\,cm}")
                assert m.endswith(r"\mathrm{kN\,m}")
                value = float(m.split("\\")[0].replace("{,}", "."))
                assert value == pytest.approx(check["parameters"]["T_Rd_kn_cm"] / 100, abs=0.00005)
            else:
                assert eq.count(" = ") in ({3, 4} if key.startswith("flexion_") else {3})
            assert equation_svg(eq), key


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100, "t": 3}),
    ("Tubular Retangular", {"b": 80, "h": 120, "t": 3}),
])
@pytest.mark.parametrize(("axis", "perpendicular"), [("y", "z"), ("z", "y")])
def test_tube_bending_displays_moments_and_flt_factor_in_order(family, geometry, axis, perpendicular):
    from osa.ui.tubular_equations import equations_for

    model = _model(family, geometry, length=3.5)
    summary = verify_model(model)["results"]["bar:T1"]
    checks = summary["checks"]
    key = f"flexion_{axis}"
    steps = list(equations_for(key, checks[key], summary, False))
    moments = [eq for _, eq, _ in steps if eq.startswith("M_")]
    assert len(moments) == 5
    for eq in moments[:4]:
        cm, m = eq.split(" = ")[-2:]
        assert cm.endswith(r"\mathrm{kN\,cm}")
        assert m.endswith(r"\mathrm{kN\,m}")
    assert f"W_{axis}" in moments[0]
    assert f"I_{perpendicular}" in moments[1]
    assert moments[-1].startswith(f"M_{{{axis},Rd}}")
    if family == "Tubular Quadrado" and axis == "y":
        assert r"37{,}4643" in moments[0]
    assert r"\min(" in moments[-1] and "cm" not in moments[-1]
    if family == "Tubular Quadrado":
        assert moments[-1].count(r"8{,}098\,\mathrm{kN\,m}") == 3
    else:
        rd = checks[key]["parameters"]["MRd_kn_cm"]
        assert rd != checks[f"flexion_{perpendicular}"]["parameters"]["MRd_kn_cm"]
        value = float(moments[-1].split(" = ")[-1].split("\\")[0].replace("{,}", "."))
        assert value == pytest.approx(rd / 100, abs=0.00005)
    assert moments[2].split(" = ")[-1] in moments[-1]
    assert moments[3].split(" = ")[-1] in moments[-1]
    assert r"\leq 0{,}6" in steps[-4][1]
    assert steps[-4][1].endswith(r"\chi_{FLT} = 1")
    assert steps[-3][1].startswith("M_{Rd,FLT}")
    assert f"M_{{{axis},Sd}}" in steps[-1][1]
    assert steps[-1][1].count(r"\mathrm{kN\,m}") == 2


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100, "t": 3}),
    ("Tubular Retangular", {"b": 80, "h": 120, "t": 3}),
    ("Tubular Circular", {"D": 100, "t": 3}),
])
@pytest.mark.parametrize("ratio", [0, 0.1, 0.2, 0.21])
def test_torsion_interaction_exemption_uses_peak_torque(family, geometry, ratio):
    from osa.ui.tubular_equations import equations_for

    model = _model(family, geometry, {"x": 0, "torque": 0})
    rd = verify_model(model)["results"]["bar:T1"]["torsion_summary"]["resistance_kn_cm"]
    model.analysis_results.append(AnalysisResult(
        model.revision, "ELU 2", member_results={"T1": {"samples": [
            {"x": 0, "torque": -ratio * rd / 100, "moment_y": 0.1},
        ]}},
    ))
    model.verification_results = verify_model(model)["results"]
    memory = calculation_memory(model, ("T1",))
    key = "torsion_interaction"
    item = memory[key]
    html, images = CalculationMemorialDialog.render_verification_section(memory, key, 600)
    assert images
    if ratio > 0.2:
        assert "dispensada" not in html
        assert "Taxa de utilização" in html
        return
    assert item["critical_combination"] == ("ELU 2" if ratio else "ELU")
    assert item["utilization"] is None
    assert html.index("Verificação da necessidade") < html.index("Interação com torção dispensada.")
    assert "Não se aplica" not in html
    equation = next(equations_for(key, item, memory["verification_summary"], False))[1]
    assert equation.count(r"\mathrm{kN\,m}") == 2
    assert equation.endswith(r"\leq 0{,}20")
    assert item["parameters"]["torque_sd_kn_cm"] == pytest.approx(ratio * rd)


def test_tube_group_and_individual_rates_match_calculator_after_loading_old_results():
    import json

    from osa.persistence.project_serializer import ProjectSerializer
    from osa.rendering.scene_batched import StructureScene

    family = "Tubular Quadrado"
    geometry = {"b": 100, "t": 3}
    model = _model(family, geometry)
    model.add_node("C", 0, 0, 1)
    model.add_bar("T2", "B", "C")
    model.update_bar_material("T2", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("T2", family)
    model.update_member_profile("T2", family, geometry)
    model.group_verification_elements(("T1", "T2"))
    model.analysis_results = [AnalysisResult(model.revision, "ELU 02", member_results={
        "T1": {"samples": [{"x": 0, "axial": -1}]},
        "T2": {"samples": [{"x": 0, "axial": 30, "moment_y": 5, "moment_z": 4}]},
    })]
    verification = verify_model(model)
    assert verification["summary"]["rejected"] == 1
    model.verification_results = verification["results"]
    serializer = ProjectSerializer()
    data = serializer.dump(model)
    group = data["verification_results"]["group:T1|T2"]
    for result in (group, *group["individual_results"].values()):
        result.update(critical_check="Limitação do índice de esbeltez", utilization=0.9326)
        checks = result["checks"]
        checks["width_thickness"] = {"status": "checked", "utilization": 1.5}
        checks["slenderness"] = {"status": "checked", "utilization": 0.9326}
        result["simultaneous_shear"] = None
        checks["moment_shear"] = {"status": "checked", "utilization": 2.0}
        if checks["flexocompressao"]["status"] == "checked":
            checks["flexocompressao"]["status"] = "REPROVADO"
    restored = StructuralModel()
    serializer.load_into(restored, json.loads(json.dumps(data)))
    for source in (model, restored):
        context = SimpleNamespace(window=SimpleNamespace(model=source))
        for names in (("T1", "T2"), ("T1",), ("T2",)):
            result = PropertyPanel._verification_result_for(context, names)
            assert tuple(result["checks"]) == MEMORIAL_KEYS
            key = "axial_tension" if names == ("T1",) else "flexocompressao"
            assert result["critical_check"] == ("Tração axial" if key == "axial_tension" else "Flexocompressão")
            assert result["critical_combination"] == "ELU 02"
            rate = result["checks"][key]["utilization"]
            assert (rate > 1) == ("T2" in names)
            assert result["utilization"] == rate
            assert StructureScene._verification_rate_label(result) == f"{rate:.0%}"


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100, "t": 3}),
    ("Tubular Retangular", {"b": 80, "h": 120, "t": 3}),
    ("Tubular Circular", {"D": 100, "t": 3}),
])
def test_unloaded_tube_has_zero_rate_and_no_critical_check(family, geometry):
    model = _model(family, geometry, {"x": 0, "axial": 0})
    result = verify_model(model)["results"]["bar:T1"]
    assert result["utilization"] == 0
    assert not result.get("critical_check")
    assert tuple(result["checks"]) == MEMORIAL_KEYS


@pytest.mark.parametrize(("key", "loads"), [
    ("flexao_obliqua", {"moment_y": 5, "moment_z": 5}),
    ("flexotracao", {"axial": -100, "moment_y": 6}),
    ("flexocompressao", {"axial": 100, "moment_y": 6}),
    ("torsion_interaction", {"torque": 6, "moment_y": 6}),
])
def test_combined_tube_check_can_govern_and_reject(key, loads):
    model = _model("Tubular Quadrado", {"b": 100, "t": 3}, {"x": 0, **loads})
    verification = verify_model(model)
    result = verification["results"]["bar:T1"]
    critical = result["checks"][key]
    assert result["utilization"] == critical["utilization"] > 1
    assert result["critical_check"] == critical["critical_check"]
    assert result["critical_combination"] == "ELU"
    assert verification["summary"]["rejected"] == 1
