import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from osa.domain import AnalysisResult, StructuralModel
from osa.ui.calculator_verifications import CalculatorVerifications
from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES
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
    assert panel.accordions["slenderness"].isHidden() == (not tubular)
    assert panel.accordions["moment_shear"].isHidden() == (not (formed or tubular))
    assert panel.accordions["width_thickness"].isHidden() == (not tubular)
    assert panel.accordions["torsion"].isHidden() == (not tubular)
    assert panel.accordions["torsion_interaction"].isHidden() == (not tubular)
    if section == "Tubular Circular":
        assert panel.accordions["slenderness"].title_label.text() == "Índice de esbeltez recomendado"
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
