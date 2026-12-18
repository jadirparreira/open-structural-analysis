import json

import pytest

from osa.domain import AnalysisResult
from osa.model import StructuralModel
from osa.verification.cold_formed import Capacities, sample_checks
from osa.verification.cold_formed_resistance import distortional_critical_stress
from osa.verification.runner import verify_model


# Independent numerical benchmarks, NBR 14762 Annex C. Units are kN and kN·m.
@pytest.mark.parametrize(
    ("family", "critical_n", "resistances"),
    [
        ("U Formado", 65.04581, (53.31948, 4.35635, 0.957611, 42.15273, 43.90260)),
        ("C Formado", 110.13097, (79.78569, 7.67726, 2.24446, 39.14182, 43.90260)),
        ("Z Formado", 65.04673, (44.72163, 2.89740, 1.11267, 42.15273, 43.90260)),
        ("Z90 Formado", 110.07318, (72.16013, 7.02264, 2.61851, 39.14182, 43.90260)),
        ("Cartola Formado", 124.72123, (22.79464, 8.20461, 2.44697, 19.57091, 87.80519)),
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


def test_lipped_angle_methods_do_not_pass_when_local_buckling_is_unavailable():
    geometry = {"d": 150.0, "bf": 60.0, "t": 2.0}
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    for method in ("MSE", "MRD"):
        cap = Capacities("L Formado", tuple(geometry.items()), False, material, lengths, method=method)
        checks = sample_checks(cap, {"axial": 1.0, "moment_y": 0.1})
        assert cap.nc is None
        assert checks["axial_compression"]["status"] == "not_checked"
        assert checks["flexion_y"]["status"] == "not_checked"
        assert "crítico local" in checks["axial_compression"]["detail"]


def test_equal_leg_angle_uses_principal_axes_and_annex_e_ltb():
    geometry = {"d": 60.0, "bf": 60.0, "t": 2.0}
    material = (200e6, 77e6, 0.3, 77.0, 345e3, 450e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    cap = Capacities("L Formado", tuple(geometry.items()), False, material, lengths, method="MLE")
    assert cap.axis_transform.tolist() != [[1.0, 0.0], [0.0, 1.0]]
    assert cap.moment(0, 1)[2] == pytest.approx(0.6932, rel=0.01)
    assert cap.moment(1, 1)[2] == pytest.approx(0.2726, rel=0.02)
    assert cap.moment(0, 1)[0] == pytest.approx(0.4224, rel=0.02)
    assert cap.moment(1, 1)[0] == pytest.approx(0.1906, rel=0.04)


def test_monossymmetric_profiles_apply_axis_specific_cb_and_cm_factors():
    geometry = {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}
    args = (
        "C Formado", tuple(geometry.items()), False,
        (200e6, 77e6, 0.3, 77.0, 345e3, 450e3),
        dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8),
    )
    baseline = Capacities(*args, method="MLE")
    with_cb = Capacities(*args, method="MLE", cb_y=2.0)
    with_cm = Capacities(*args, method="MLE", cm_z=2.0)
    assert with_cb.moment(0, 1)[2] == pytest.approx(2 * baseline.moment(0, 1)[2])
    assert with_cm.moment(1, 1)[2] == pytest.approx(baseline.moment(1, 1)[2] / 2)


@pytest.mark.parametrize(
    ("family", "geometry", "compression_fcr", "bending_fcr"),
    [
        ("C Formado", {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}, 343.3191, 563.6213),
        ("Z90 Formado", {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}, 343.3191, 563.6213),
        ("Cartola Formado", {"d": 150.0, "bf": 100.0, "c": 20.0, "t": 2.0}, 150.7468, 185.2917),
    ],
)
def test_analytical_distortional_stress_matches_reference(family, geometry, compression_fcr, bending_fcr):
    args = (family, geometry, geometry["t"], 200_000.0, 77_000.0, 0.3)
    assert distortional_critical_stress(*args) == pytest.approx(compression_fcr, rel=1e-5)
    assert distortional_critical_stress(*args, bending=True) == pytest.approx(bending_fcr, rel=1e-5)


def test_distortional_restraint_length_and_rotational_spring_are_applied():
    geometry = {"d": 150.0, "bf": 60.0, "c": 20.0, "t": 2.0}
    args = ("Z90 Formado", geometry, 2.0, 200_000.0, 77_000.0, 0.3)
    options = {"restraint_length_mm": 100.0, "rotational_spring_n": 12_000.0}
    assert distortional_critical_stress(*args, **options) == pytest.approx(4605.6498, rel=1e-5)
    assert distortional_critical_stress(*args, bending=True, **options) == pytest.approx(6132.0784, rel=1e-5)


def test_cartola_distortional_bending_applies_only_when_its_flange_is_compressed():
    geometry = {"d": 150.0, "bf": 100.0, "c": 20.0, "t": 2.0}
    cap = Capacities(
        "Cartola Formado", tuple(geometry.items()), False,
        (200e6, 77e6, 0.3, 77.0, 345e3, 450e3),
        dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8), method="MLE",
    )
    compressed = cap.flexion_parameters(0, -1)
    tensioned = cap.flexion_parameters(0, 1)
    assert compressed["M_dist_source"] == "faixas finitas"
    assert compressed["Fcr_dist_mpa"] is None
    assert compressed["M_dist_kn_m"] is not None
    assert tensioned["M_dist_source"] == "dispensada: mesas tracionadas"
    assert tensioned["M_dist_kn_m"] is None
    assert tensioned["Fcr_dist_mpa"] is None


def test_mrd_uses_tabulated_local_moment_when_finite_strip_has_no_local_minimum():
    geometry = {"d": 127.0, "bf": 50.0, "c": 15.0, "t": 3.0}
    material = (200e6, 76.9e6, 0.3, 77.0, 250e3, 400e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    cap = Capacities("C Formado", tuple(geometry.items()), False, material, lengths, method="MRD")

    assert cap.mc[1][0] is None
    parameters = cap.flexion_parameters(0, -1)
    assert parameters["M_local_source"] == "coeficiente tabulado"
    assert parameters["M_local_kn_m"] == pytest.approx(68.35, rel=0.005)
    assert parameters["unavailable"] == ""

    checks = sample_checks(cap, {
        "axial": 0.406,
        "moment_y": -2.005,
        "moment_z": 0.039,
        "shear_y": 0.108,
        "shear_z": 2.004,
    })
    assert checks["flexion_y"]["status"] == "checked"


def test_mse_prefers_finite_strip_modes_and_keeps_fallbacks_for_missing_modes():
    material = (200e6, 76.9e6, 0.3, 77.0, 250e3, 400e3)
    lengths = dict.fromkeys(("Ly", "Lz", "Lt", "Lb"), 1.8)
    c_geometry = {"d": 127.0, "bf": 50.0, "c": 15.0, "t": 3.0}
    c_section = Capacities(
        "C Formado", tuple(c_geometry.items()), False, material, lengths, method="MSE",
    )
    assert c_section.compression["N_local_source"] == "faixas finitas"
    assert c_section.compression["N_dist_source"] == "faixas finitas"
    assert c_section.flexion_parameters(0, 1)["M_local_source"] == "coeficiente tabulado"
    assert c_section.flexion_parameters(0, 1)["M_dist_source"] == "faixas finitas"

    u_geometry = {"d": 50.0, "bf": 25.0, "t": 3.0}
    u_section = Capacities(
        "U Formado", tuple(u_geometry.items()), False, material, lengths, method="MSE",
    )
    assert u_section.compression["N_local_source"] == "faixas finitas"
    assert u_section.flexion_parameters(0, 1)["M_local_source"] == "faixas finitas"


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
    model.update_bar_calculation_property("B1", "Lm", 0.1)
    model.update_bar_calculation_property("B1", "kphi", 12.0)
    model.update_bar_calculation_property("B1", "Cby", 1.4)
    model.update_bar_calculation_property("B1", "Cmz", 1.2)
    result = verify_model(model, formed_method="MSE")["results"]["bar:B1"]
    assert result["status"] == "checked"
    assert result["checks"]["axial_compression"]["parameters"]["method"] == "MSE"
    axial = result["checks"]["axial_tension"]
    assert axial["critical_combination"] == "ELU"
    assert axial["utilization"] == pytest.approx(12 / (400 * 400 / 1350))
    assert "Nt_ligacao_kn" not in axial["parameters"]
    assert result["checks"]["flexion_y"]["parameters"]["Fcr_dist_mpa"] > 563.0
    assert result["checks"]["flexion_y"]["parameters"]["Cb"] == pytest.approx(1.4)
    assert any("kφ informada" in note for note in result["notes"])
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
    assert panel.accordions["flexion_y"].clause.text() == "NBR 14762:2010 - C.4"
    assert not panel.accordions["moment_shear"].isHidden()
    requested = []
    panel.verify_requested.connect(lambda names, method: requested.append((names, method)))
    assert not panel.method_selector.isHidden()
    assert "QComboBox::down-arrow { image: none; }" in panel.method_selector.styleSheet()
    assert [panel.method_selector.itemData(i) for i in range(panel.method_selector.count())] == ["MLE", "MSE", "MRD"]
    panel.method_selector.setCurrentIndex(panel.method_selector.findData("MLE"))
    panel.verify_button.click()
    assert requested == [(("B1",), "MLE")]
    model.verification_results["bar:B1"] = {"method": "MLE"}
    panel.configure_for(("B1",))
    panel.method_selector.setCurrentIndex(panel.method_selector.findData("MRD"))
    assert requested[-1] == (("B1",), "MRD")
    model.update_bar_section("B1", "W Laminado")
    panel.configure_for(("B1",))
    assert panel.method_selector.isHidden()
    panel.close()
    app.processEvents()


@pytest.mark.parametrize(
    ("thickness", "reference"),
    [
        (1.25, (37.2243702, 5.1496871, 1.4533820)),
        (2.65, (128.5692741, 13.4194903, 3.5096456)),
    ],
)
def test_z90_mrd_with_different_flexural_and_torsional_lengths(thickness, reference):
    dimensions = {"d": 200.0, "bf": 70.0, "c": 20.0, "t": thickness}
    material = (200e6, 77e6, 0.3, 77.0, 280e3, 400e3)
    lengths = {"Ly": 2.2, "Lz": 1.6, "Lt": 1.8, "Lb": 1.8}
    cap = Capacities("Z90 Formado", tuple(dimensions.items()), False, material, lengths)
    assert (cap.nc, cap.moment(0, -1)[0], cap.moment(1, -1)[0]) == pytest.approx(reference, rel=0.03)


@pytest.mark.parametrize(
    ("family", "method", "resistances"),
    [
        ("U Formado", "MLE", (49.02759048, 4.24171643, 0.43893177)),
        ("U Formado", "MSE", (53.29572091, 3.94667362, 0.87266626)),
        ("C Formado", "MLE", (81.28268413, 7.67726319, 2.24446374)),
        ("C Formado", "MSE", (79.71197417, 7.67145331, 2.24218385)),
        ("Z Formado", "MLE", (41.2968692, 2.56342134, 0.8548972)),
        ("Z Formado", "MSE", (44.70105003, 2.67301169, 1.00802584)),
        ("Z90 Formado", "MLE", (71.53435936, 6.97189389, 2.02301564)),
        ("Z90 Formado", "MSE", (72.07962670, 6.97189389, 2.61804653)),
        ("L Formado", "MLE", (4.25070769, 0.29087615, 0.21431625)),
        ("Cartola Formado", "MLE", (22.79464337, 8.20460864, 2.44696658)),
        ("Cartola Formado", "MSE", (22.79464337, 8.20460864, 2.44696658)),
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
        assert alternate["method"] == "MLE"
        assert "tensão não uniforme" in " ".join(cap.notes)
