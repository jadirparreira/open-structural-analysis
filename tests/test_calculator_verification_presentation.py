import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from osa.domain import AnalysisResult
from osa.memorial_data import calculation_memory
from osa.model import StructuralModel
from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.calculator_verifications import CalculatorVerifications
from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES
from osa.verification.runner import verify_model
from osa.verification.tubular_profiles import FAMILIES as TUBULAR_FAMILIES


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _model(section):
    model = StructuralModel()
    model.add_node("A", 0.0, 0.0, 0.0)
    model.add_node("B", 1.0, 0.0, 0.0)
    model.add_bar("B1", "A", "B")
    model.update_bar_section("B1", section)
    return model


@pytest.mark.parametrize("section", sorted(CalculatorVerifications._FAMILIES))
def test_steel_families_share_the_rolled_verification_card_presentation(app, section):
    model = _model(section)
    panel = CalculatorVerifications(model)
    panel.configure_for(("B1",))

    common_checks = (
        "axial_tension", "axial_compression", "flexion_y", "flexion_z",
        "shear_y", "shear_z", "flexao_obliqua", "flexotracao", "flexocompressao",
    )
    assert all(not panel.accordions[key].isHidden() for key in common_checks)
    assert all(panel.accordions[key].ratio.text() == "Pendente" for key in common_checks)
    assert all(panel.accordions[key].header.height() == 58 for key in common_checks)

    formed = section in FORMED_FAMILIES
    tubular = section in TUBULAR_FAMILIES
    assert panel.method_selector.isHidden() == (not formed)
    assert panel.accordions["slenderness"].isHidden()
    assert panel.accordions["moment_shear"].isHidden() == (not (formed or tubular))
    assert panel.accordions["width_thickness"].isHidden()
    assert panel.accordions["torsion"].isHidden() == (not tubular)
    assert panel.accordions["torsion_interaction"].isHidden() == (not tubular)
    assert panel.accordions["tension_slenderness"].isHidden()
    for key, card in panel.accordions.items():
        if card.isHidden():
            continue
        formed_basis = formed or (tubular and section != "Tubular Circular" and not key.startswith("torsion"))
        standard = "NBR 14762:2010" if formed_basis else "NBR 8800:2024"
        assert card.clause.text().startswith(f"{standard} - ")
        assert card.clause.text().count("NBR") == 1
    if section == "Tubular Circular":
        assert panel.accordions["axial_compression"].clause.text() == "NBR 8800:2024 - 5.3.2-5.3.4.3"
    if tubular:
        visible = sorted((card for card in panel.accordions.values() if not card.isHidden()),
                         key=panel.layout().indexOf)
        assert [card.title_label.text() for card in visible] == [
            "Tração axial", "Compressão axial", "Flexão em y", "Flexão em z", "Torção",
            "Cortante em y", "Cortante em z", "Flexão oblíqua", "Flexotração",
            "Flexocompressão", "Cortantes simultâneos", "Interação com torção",
        ]
    panel.close()


@pytest.mark.parametrize("section", sorted(CalculatorVerifications._FAMILIES))
@pytest.mark.parametrize("analysis_outdated", [False, True])
def test_analysis_freshness_enables_verification_consistently(app, section, analysis_outdated):
    model = _model(section)
    model.analysis_results = [AnalysisResult(model.revision - 1, "ELU")]
    model._analysis_results_outdated = analysis_outdated
    model.verification_results["bar:B1"] = {
        "checks": {"axial_tension": {"status": "checked", "utilization": 0.4}},
    }
    panel = CalculatorVerifications(model)
    panel.configure_for(("B1",))

    assert panel.verify_button.isEnabled() is analysis_outdated
    assert panel.accordions["axial_tension"].ratio.text() == (
        "40,0%" if analysis_outdated else "Pendente"
    )
    panel.close()


@pytest.mark.parametrize("section", sorted(CalculatorVerifications._FAMILIES))
def test_common_check_results_use_the_same_percent_bar_and_demand_display(app, section):
    model = _model(section)
    model.analysis_results = [AnalysisResult(model.revision, "ELU")]
    model.verification_results["bar:B1"] = {
        "checks": {
            "axial_compression": {
                "status": "checked", "utilization": 0.4, "applied_kn": 20.0,
                "parameters": {"Nc_Rd_kn": 50.0},
            },
        },
    }
    panel = CalculatorVerifications(model)
    panel.configure_for(("B1",))
    accordion = panel.accordions["axial_compression"]

    assert accordion.ratio.text() == "40,0%"
    assert accordion.progress.value() == 400
    assert accordion.values.text() == "20,00 / 50,00 kN"
    panel.close()


@pytest.mark.parametrize(("section", "geometry"), [
    ("W Laminado", {"d": 203.0, "bf": 102.0, "tw": 5.8, "tf": 6.5}),
    ("HP Laminado", {"d": 200.0, "bf": 200.0, "tw": 10.0, "tf": 10.0}),
    ("I Laminado", {"d": 76.2, "bf": 59.18, "tw": 4.32, "tf": 6.6}),
    ("U Laminado", {"d": 76.2, "bf": 35.81, "tw": 4.32, "tf": 6.93}),
    ("L Laminado", {"b": 100.0, "t": 10.0}),
    ("T Laminado", {"d": 50.8, "bf": 50.8, "tw": 6.35, "tf": 6.35}),
])
def test_unloaded_rolled_checks_show_zero_and_equations_only_in_calculator(app, section, geometry):
    model = _model(section)
    model.update_bar_material("B1", "ASTM A36", model.materials["ASTM A36"])
    model.update_member_profile("B1", "Perfil de teste", geometry)
    sample = {"x": 0.0, "axial": 0.0}
    model.analysis_results = [AnalysisResult(
        model.revision, "ELU", member_results={"B1": {"samples": [sample]}},
    )]
    model.verification_results = verify_model(model)["results"]
    panel = CalculatorVerifications(model)
    display_memory = panel.configure_for(("B1",))
    official_memory = calculation_memory(model, ("B1",))

    for key, _, _ in panel._CHECKS:
        if key == "slenderness":
            continue
        accordion = panel.accordions[key]
        assert accordion.ratio.text() == "0,0%", key
        assert accordion.progress.value() == 0
        if key.startswith(("axial_", "flexion_", "shear_")):
            assert accordion.values.text().startswith("0,00 / ")
            assert "—" not in accordion.values.text()
        assert official_memory[key]["verification"]["status"] == "not_applicable"
        html, equations = CalculationMemorialDialog.render_verification_section(display_memory, key, 1000)
        assert equations, key
        assert "Sem solicitação para esta verificação" in html
        assert "Combinação" not in html
        assert "APROVADO" not in html
    assert sample == {"x": 0.0, "axial": 0.0}
    panel.close()
