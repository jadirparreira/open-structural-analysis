import pytest

from osa.domain import AnalysisResult
from osa.memorial_data import _w_properties, calculation_memory
from osa.model import StructuralModel
from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.verification_worker import verify_model
from osa.verification.w_rolled import _compression_effective_area


def make_w_model(geometry=None, sample=None, length=3.0):
    model = StructuralModel()
    model.add_node("A", 0.0, 0.0, 0.0)
    model.add_node("B", 0.0, 0.0, length)
    model.update_node_supports("A", (True,) * 6)
    model.update_node_supports("B", (True,) * 6)
    model.add_bar("W1", "A", "B")
    model.update_bar_material("W1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("W1", "W Laminado")
    model.update_member_profile(
        "W1", "W perfil de teste",
        geometry or {"d": 203.0, "bf": 102.0, "tw": 5.8, "tf": 6.5},
    )
    model.analysis_results = [AnalysisResult(
        model.revision, "ELU", member_results={
            "W1": {"samples": [sample or {
                "x": 0.0, "axial": 0.0, "moment_y": 1.0,
                "moment_z": 0.0, "shear_y": 0.0, "shear_z": 0.0,
                "torque": 0.0,
            }]}
        },
    )]
    return model


def test_fla_has_its_own_mr_and_memorial_displays_it():
    model = make_w_model(
        {"d": 455.0, "bf": 150.0, "tw": 3.0, "tf": 10.0, "r": 10.0},
    )
    result = verify_model(model)["results"]["bar:W1"]
    flexion_y = result["checks"]["flexion_y"]
    p = flexion_y["parameters"]

    assert p["lambda_p_fla"] < p["lambda_fla"] < p["lambda_r_fla"]
    assert p["Mr_fla_kn_cm"] == pytest.approx(p["Wy_cm3"] * p["fy_kn_cm2"])
    assert p["Mr_fla_kn_cm"] != pytest.approx(p["Mr_kn_cm"])

    model.verification_results = result and {"bar:W1": result}
    memory = calculation_memory(model, ("W1",))
    equations = {}
    latex = {}
    html = CalculationMemorialDialog._render(memory, equations, equation_latex=latex)
    assert "M_{r,FLA}" in str(latex.values())
    assert "Mr_fla_kn_cm" not in html


def test_detailed_report_annex_reuses_calculator_equations():
    from osa.reports.structure_report import ReportOptions, StructureReportBuilder

    model = make_w_model({"d": 455.0, "bf": 150.0, "tw": 3.0, "tf": 10.0, "r": 10.0})
    model.verification_results = verify_model(model)["results"]
    builder = StructureReportBuilder(model, ReportOptions(verification_details=True))
    annex = builder._annexes_section()
    assert r"\subsection{Verificações detalhadas}" in annex
    assert r"\subsubsection{W1 --- W perfil de teste}" in annex
    assert "Dados do elemento" not in annex
    assert "Parâmetros geométricos" not in annex and "Parâmetros materiais" not in annex
    assert "Torção" in annex
    assert "M_{r,FLA}" in annex
    assert "OSA_EQUATION_OBJECT" not in annex and r"\begin{document}" not in annex


def test_fla_above_lambda_r_is_not_reported_as_checked():
    model = make_w_model(
        {"d": 1000.0, "bf": 100.0, "tw": 2.0, "tf": 10.0, "r": 10.0},
    )
    flexion_y = verify_model(model)["results"]["bar:W1"]["checks"]["flexion_y"]

    assert flexion_y["status"] == "not_checked"
    assert flexion_y["parameters"]["lambda_fla"] > flexion_y["parameters"]["lambda_r_fla"]
    assert "não se aplica" in flexion_y["detail"]


def test_compression_effective_web_width_excludes_both_fillets():
    props = _compression_effective_area(
        {"d": 203.0, "bf": 102.0, "tw": 5.8, "tf": 6.5,
         "r": 10.0, "Ag_cm2": 28.0},
        elastic_kn_cm2=2000.0, fy_kn_cm2=25.0, chi=0.8,
    )
    assert props["web_width_mm"] == pytest.approx(170.0)


def test_flexion_z_resistance_is_available_when_z_moment_is_zero():
    model = make_w_model()
    result = verify_model(model)["results"]["bar:W1"]
    flexion_z = result["checks"]["flexion_z"]

    assert flexion_z["status"] == "not_applicable"
    assert flexion_z["parameters"]["Mrd_z_kn_cm"] > 0.0
    assert result["checks"]["flexocompressao"]["parameters"]["Mz_Rd_kn_cm"] > 0.0


def test_simultaneous_w_shears_do_not_add_an_unverified_status():
    model = make_w_model(sample={
        "x": 0.0, "axial": 0.0, "moment_y": 1.0, "moment_z": 0.0,
        "shear_y": 10.0, "shear_z": 10.0, "torque": 0.0,
    })
    result = verify_model(model)
    element = result["results"]["bar:W1"]
    assert element["status"] == "checked"
    assert result["summary"]["unverified"] == 0
    assert "scope_warnings" not in element


def test_small_shear_solver_residuals_do_not_mark_w_member_as_unverified():
    model = make_w_model(sample={
        "x": 0.0, "axial": 0.0, "moment_y": 0.0, "moment_z": 0.0,
        "shear_y": 0.12, "shear_z": 0.28, "torque": 0.0,
    })
    element = verify_model(model)["results"]["bar:W1"]

    assert element["status"] == "checked"
    assert "scope_warnings" not in element


def test_recommended_slenderness_limit_does_not_change_the_check_status():
    model = make_w_model(length=10.0, sample={
        "x": 0.0, "axial": 1.0, "moment_y": 1.0, "moment_z": 0.0,
        "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0,
    })
    result = verify_model(model)
    element = result["results"]["bar:W1"]

    assert element["checks"]["axial_compression"]["parameters"]["slenderness_z"] > 200.0
    assert element["status"] == "checked"
    assert result["summary"]["unverified"] == 0
    assert "advisory_warnings" not in element


def test_memorial_shows_the_w_rolled_radius():
    model = make_w_model()
    model.verification_results = verify_model(model)["results"]
    html = CalculationMemorialDialog._render(calculation_memory(model, ("W1",)), {})

    assert "Raio de concordância adotado (r)" in html
    assert _w_properties(model.bars["W1"])["r"] == 10.0


@pytest.mark.parametrize('torque, expected', [(0.0, 'checked'), (0.001, 'checked'), (0.25, 'not_checked')])
def test_unverified_torsion_prevents_a_global_approval(torque, expected):
    model = make_w_model(sample={
        'x': 0.0, 'axial': 0.0, 'moment_y': 1.0, 'moment_z': 0.0,
        'shear_y': 0.0, 'shear_z': 0.0, 'torque': torque,
    })
    result = verify_model(model)
    assert result['results']['bar:W1']['status'] == expected
    assert result['summary']['approved'] == (expected == 'checked')
    assert result['summary']['unverified'] == (expected == 'not_checked')
