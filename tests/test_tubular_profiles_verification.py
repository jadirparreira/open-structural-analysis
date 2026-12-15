from types import SimpleNamespace

import pytest

from osa.domain import AnalysisResult
from osa.memorial_data import calculation_memory
from osa.model import StructuralModel
from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.property_panel import PropertyPanel
from osa.ui.verification_worker import verify_model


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

    html = CalculationMemorialDialog._render(calculation_memory(model, ("T1",)), {})
    assert family in html
    assert standard in html
    assert "NBR 8800:2024" in html
    assert "Verificações" in html


def test_rectangular_tube_pairs_moment_with_its_equilibrium_shear_axis():
    model = _model(
        "Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0},
        {"x": 0.0, "axial": 0.0, "moment_y": 0.1, "moment_z": 0.0,
         "shear_y": 0.0, "shear_z": 1.5, "torque": 0.0},
    )

    summary = verify_model(model)["results"]["bar:T1"]
    pairs = summary["checks"]["moment_shear"]["parameters"]["pairs"]

    assert len(pairs) == 1
    assert pairs[0]["axis"] == "y"
    assert pairs[0]["shear_axis"] == "z"


def test_circular_tube_with_two_simultaneous_shear_axes_is_not_reported_as_verified():
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0},
        {"x": 0.0, "axial": 0.0, "moment_y": 0.0, "moment_z": 0.0,
         "shear_y": 1.0, "shear_z": 1.5, "torque": 0.0},
    )

    summary = verify_model(model)["results"]["bar:T1"]

    assert summary["checks"]["shear_y"]["status"] == "checked"
    assert summary["checks"]["shear_z"]["status"] == "checked"
    assert summary["checks"]["moment_shear"]["status"] == "not_checked"
    assert "5.5.2.3" in summary["checks"]["moment_shear"]["detail"]


def test_rectangular_tube_outside_local_buckling_table_is_not_checked_without_crashing():
    model = _model("Tubular Retangular", {"b": 250.0, "h": 10.0, "t": 1.5})

    summary = verify_model(model)["results"]["bar:T1"]

    assert summary["checks"]["axial_compression"]["status"] == "not_checked"
    assert summary["checks"]["flexion_y"]["status"] == "not_checked"
    assert summary["checks"]["flexion_z"]["status"] == "not_checked"


@pytest.mark.parametrize(("family", "geometry"), [
    ("Tubular Quadrado", {"b": 100.0, "t": 4.0}),
    ("Tubular Retangular", {"b": 80.0, "h": 120.0, "t": 4.0}),
])
def test_rectangular_family_tube_slenderness_remains_visible_and_governing(family, geometry):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from osa.ui.calculator_verifications import CalculatorVerifications

    app = QApplication.instance() or QApplication([])
    model = _model(
        family, geometry, length=11.0,
        loads={"x": 0.0, "axial": 0.01, "moment_y": 0.0, "moment_z": 0.0,
               "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )

    verification = verify_model(model)
    element = verification["results"]["bar:T1"]
    model.verification_results = verification["results"]
    panel = CalculatorVerifications(model)
    panel.configure_for(("T1",))

    assert element["checks"]["slenderness"]["utilization"] > 1.0
    assert element["critical_check"] == "Limitação do índice de esbeltez"
    assert verification["summary"]["rejected"] == 1
    assert not panel.accordions["slenderness"].isHidden()
    panel.close()


def test_circular_tube_slenderness_is_shown_as_a_non_governing_recommendation():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from osa.ui.calculator_verifications import CalculatorVerifications

    app = QApplication.instance() or QApplication([])
    model = _model(
        "Tubular Circular", {"D": 100.0, "t": 4.0}, length=11.0,
        loads={"x": 0.0, "axial": 0.01, "moment_y": 0.0, "moment_z": 0.0,
               "shear_y": 0.0, "shear_z": 0.0, "torque": 0.0},
    )

    verification = verify_model(model)
    element = verification["results"]["bar:T1"]
    model.verification_results = verification["results"]
    panel = CalculatorVerifications(model)
    panel.configure_for(("T1",))

    assert element["checks"]["slenderness"]["utilization"] > 1.0
    assert element["checks"]["slenderness"]["parameters"]["recommended"] is True
    assert "5.3.7.2" in element["checks"]["slenderness"]["detail"]
    assert element["critical_check"] != "Índice de esbeltez recomendado"
    assert verification["summary"]["rejected"] == 0
    assert not panel.accordions["slenderness"].isHidden()
    assert panel.accordions["slenderness"].title_label.text() == "Índice de esbeltez recomendado"
    panel.close()
