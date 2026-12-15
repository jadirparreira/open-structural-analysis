import json
import logging

import pytest

from osa.ui.calculation_memorial_dialog import CalculationMemorialDialog
from osa.ui.formed_equations import equations_for
from osa.ui.math_equations import equation_svg
from osa.verification.cold_formed import CHECKS, Capacities, sample_checks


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

    compression = list(equations_for("axial_compression", checks["axial_compression"], "Nc_Rd_kn"))
    expected = {"MLE": "Área efetiva", "MSE": "Esbeltez local da seção", "MRD": "Força nominal por flambagem global"}
    assert expected[method] in {label for label, _, _ in compression}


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
