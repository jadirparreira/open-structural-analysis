import json

import pytest

from osa.domain import AnalysisResult
from osa.model import StructuralModel
from osa.verification.cold_formed import Capacities, sample_checks
from osa.verification.runner import verify_model


# Independent numerical benchmarks, NBR 14762 Annex C. Units are kN and kN·m.
@pytest.mark.parametrize(
    ("family", "critical_n", "resistances"),
    [
        ("U Formado", 65.04581, (53.31948, 4.35635, 0.957611, 0, 43.90260)),
        ("C Formado", 110.13097, (79.78569, 7.67726, 2.24446, 39.14182, 43.90260)),
        ("Z Formado", 65.04673, (44.72163, 2.89740, 1.11267, 0, 43.90260)),
        ("Z90 Formado", 110.07318, (72.16013, 5.35486, 2.61851, 39.14182, 43.90260)),
        ("L Formado", None, (5.03728, 3.33383, 0.521350, 0, 0)),
        ("Cartola Formado", 126.86584, (23.52583, 8.48698, 2.45444, 19.57091, 87.80519)),
    ],
)
def test_mrd_benchmarks_for_all_formed_families(family, critical_n, resistances):
    geometry = tuple({"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}.items())
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    capacity = Capacities(family, geometry, False, material, lengths)
    if critical_n is None:
        assert capacity.nc_local[0] is None
    else:
        assert capacity.nc_local[0] == pytest.approx(critical_n, rel=0.008)
    actual = capacity.nc, capacity.moment(0, 1)[0], capacity.moment(1, 1)[0], *capacity.v
    assert actual == pytest.approx(resistances, rel=0.008)
    checks = sample_checks(capacity, {"axial": 15.0, "moment_y": 0.9, "moment_z": 0.4})
    assert checks["flexocompressao"]["utilization"] == pytest.approx(
        15 / resistances[0] + 0.9 / resistances[1] + 0.4 / resistances[2],
        rel=0.008,
    )


def test_runner_uses_net_section_outside_connection_and_ignores_legacy_override():
    model = StructuralModel()
    model.add_node("A", 0, 0, 0)
    model.add_node("B", 1.8, 0, 0)
    model.add_bar("B1", "A", "B")
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_bar_section("B1", "Z90 Formado")
    model.update_member_profile("B1", "Z90 150", {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0})
    model.analysis_results = [
        AnalysisResult(
            model.revision,
            "ELU",
            member_results={"B1": {"samples": [{"x": 0.8, "axial": -12.0}]}},
        )
    ]
    model.update_bar_calculation_property("B1", "An0", 400.0)
    model.update_bar_calculation_property("B1", "CtAn", 10.0)
    result = verify_model(model, formed_method="MSE")["results"]["bar:B1"]
    assert result["status"] == "checked"
    assert result["checks"]["axial_compression"]["parameters"]["method"] == "MSE"
    axial = result["checks"]["axial_tension"]
    assert axial["critical_combination"] == "ELU"
    assert axial["utilization"] == pytest.approx(12 / (400 * 400 / 1350))
    assert "Nt_ligacao_kn" not in axial["parameters"]
    json.dumps(result, allow_nan=False)


def test_panel_restraint_contributes_only_on_tension_flange_and_within_annex_f():
    from osa.verification.cold_formed_panel import PanelRestraint

    geometry = {"d": 185.0, "bf": 60.0, "c": 20.0, "t": 2.0}
    args = (
        "Z90 Formado",
        tuple(geometry.items()),
        False,
        (200e6, 77e6, 0.3, 77.0, 345e3, 450e3),
        dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 4.0),
    )
    baseline = Capacities(*args)
    with_panel = Capacities(*args, panel=PanelRestraint(-1, 4.0))
    assert with_panel.panel_factor == 0.65
    assert with_panel.moment(0, 1)[0] == pytest.approx(0.65 * with_panel.moment(0, 1)[1])
    assert with_panel.moment(0, -1)[0] == pytest.approx(baseline.moment(0, -1)[0])
    assert Capacities(*args, panel=PanelRestraint(-1, 11.0)).panel_factor is None


def test_formed_checks_visible_with_current_model_demands():
    from PySide6.QtWidgets import QApplication

    from osa.ui.calculator_verifications import CalculatorVerifications

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node("A", 0, 0, 0)
    model.add_node("B", 1.8, 0, 0)
    model.add_bar("B1", "A", "B")
    model.update_bar_section("B1", "Z90 Formado")
    model.analysis_results = [AnalysisResult(model.revision, "ELU")]
    panel = CalculatorVerifications(model)
    panel.configure_for(("B1",))
    assert panel.layout().itemAt(1).widget() is panel.accordions["axial_tension"]
    assert panel.verify_button.isEnabled()
    assert panel.accordions["flexion_y"].clause.text() == "C.4"
    assert not panel.accordions["moment_shear"].isHidden()
    requested = []
    panel.verify_requested.connect(lambda names, method: requested.append((names, method)))
    assert not panel.method_selector.isHidden()
    assert "QComboBox::down-arrow { image: none; }" in panel.method_selector.styleSheet()
    assert [panel.method_selector.itemData(i) for i in range(panel.method_selector.count())] == ["MLE", "MSE", "MRD"]
    panel.method_selector.setCurrentIndex(panel.method_selector.findData("MLE"))
    panel.verify_button.click()
    assert requested == [(("B1",), "MLE")]
    model.update_bar_section("B1", "W Laminado")
    panel.configure_for(("B1",))
    assert panel.method_selector.isHidden()
    panel.close()
    app.processEvents()


@pytest.mark.parametrize(
    ("thickness", "reference"),
    [
        (1.25, (37.4484277, 5.0089541, 1.4533820)),
        (2.65, (129.8283996, 12.2222861, 3.5096456)),
    ],
)
def test_z90_mrd_with_different_flexural_and_torsional_lengths(thickness, reference):
    dimensions = {"d": 200.0, "bf": 70.0, "c": 20.0, "t": thickness}
    material = (200e6, 77e6, 0.3, 77.0, 280e3, 400e3)
    lengths = {"Ly": 2.2, "Lz": 1.6, "Lt": 1.8, "Lb": 1.8}
    cap = Capacities("Z90 Formado", tuple(dimensions.items()), False, material, lengths)
    assert (cap.nc, cap.moment(0, -1)[0], cap.moment(1, -1)[0]) == pytest.approx(reference, rel=0.005)


@pytest.mark.parametrize(
    ("family", "method", "resistances"),
    [
        ("U Formado", "MLE", (49.02759048, 4.24171643, 0.43893177)),
        ("U Formado", "MSE", (52.69573397, 3.87560366, 0.87348393)),
        ("C Formado", "MLE", (81.28268413, 7.67726319, 2.24446374)),
        ("C Formado", "MSE", (78.75419369, 7.67726319, 2.24446374)),
        ("Z Formado", "MLE", (41.2968692, 2.56342134, 0.8548972)),
        ("Z Formado", "MSE", (44.21104303, 2.63176021, 1.00884285)),
        ("Z90 Formado", "MLE", (71.59802702, 5.35486387, 2.61850672)),
        ("Z90 Formado", "MSE", (71.25342909, 5.35486387, 2.61850672)),
        ("L Formado", "MLE", (4.25070769, 0.29087615, 0.21431625)),
        ("L Formado", "MSE", (5.03728027, 3.33382706, 0.47405976)),
        ("Cartola Formado", "MLE", (23.52583189, 8.4869759, 2.45444105)),
        ("Cartola Formado", "MSE", (23.52583189, 8.4869759, 2.45444105)),
    ],
)
def test_effective_methods_match_compression_and_bending_benchmarks(family, method, resistances):
    dimensions = {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    cap = Capacities(family, tuple(dimensions.items()), False, material, lengths, method=method)
    assert (cap.nc, cap.moment(0, 1)[0], cap.moment(1, 1)[0]) == pytest.approx(resistances, rel=0.003)
    assert cap.compression["method"] == method
    if family == "Z90 Formado" and method == "MLE":
        assert cap.flexion_parameters(0, 1)["method"] == "MLE"
        alternate = cap.flexion_parameters(1, 1)
        assert alternate["method"] == "MRD"
        assert "tensão não uniforme" in alternate["fallback"]
