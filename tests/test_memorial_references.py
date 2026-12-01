import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from osa.domain import ActionDefinition, ActionGroup
from osa.model import StructuralModel
from osa.reports.memorial_references import REFERENCES, automatic_references, references_text, selected_references
from osa.reports.structure_report import ReportOptions, StructureReportBuilder


def model_with_member(material, family):
    model = StructuralModel()
    model.material_types["Material"] = material
    model.materials["Material"] = next(iter(model.materials.values()))
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.bars["B1"] = replace(model.bars["B1"], material="Material", section=family)
    return model


@pytest.mark.parametrize("material,family,expected", [
    ("Aço", "W Laminado", {"8800"}),
    ("Aço", "C Formado", {"8800", "14762"}),
    ("Aço", "Tubular Retangular", {"8800", "16239"}),
    ("Aço", "Barra Circular", {"8800"}),
    ("Concreto", "Retangular", {"6118"}),
    ("Madeira", "Retangular", {"7190-1"}),
    ("Madeira", "Barra Retangular", {"7190-1"}),
    ("", "Z Formado", {"8800", "14762"}),
])
def test_automatic_selection_uses_assigned_material_and_section(material, family, expected):
    model = model_with_member(material, family)
    assert {key for key, enabled in automatic_references(model).items() if enabled} == expected | {"8681", "6120"}
    # Unused catalog entries must not activate references.
    model.material_types["Madeira não utilizada"] = "Madeira"
    assert automatic_references(model)["7190-1"] == ("7190-1" in expected)


def test_plates_wind_and_manual_choices_follow_model_changes():
    model = StructuralModel()
    plate = model.add_plate(((0., 0., 0.), (2., 0., 0.), (2., 2., 0.), (0., 2., 0.)))
    assert automatic_references(model)["6118"]
    assert not automatic_references(model)["6123"]
    model.action_groups["Ventos"] = ActionGroup("Ventos", (ActionDefinition("Vento 45°", "V45"),))
    assert automatic_references(model)["6123"]
    overrides = {"6118": False, "7190-1": True}
    assert not selected_references(model, overrides)["6118"]
    model.plates.clear()
    model.bars.update(model_with_member("Aço", "Tubular Circular").bars)
    selected = selected_references(model, overrides)
    assert selected["8800"] and selected["16239"] and selected["7190-1"]
    assert not selected["6118"]
    model.material_types.pop(plate.material, None)
    model.plates[plate.name] = plate
    assert automatic_references(model)["6118"]  # Legacy material-name inference.


@pytest.mark.parametrize("custom", [None, "Referências próprias: A&B.\n\nDocumento complementar.", ""])
def test_settings_persist_preview_reset_and_export(custom, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QGroupBox, QListWidget
    from osa.persistence.project_repository import ProjectRepository
    from osa.reports.structure_report import ReportExport
    from osa.ui import structure_report_preview
    from osa.ui.dialogs import MemorialSettingsDialog

    app = QApplication.instance() or QApplication([])
    model = model_with_member("Aço", "Tubular Quadrado")
    dialog = MemorialSettingsDialog({}, {}, model=model)
    assert dialog.findChild(QListWidget).item(5).text() == "Referências"
    assert all("border: 0" in group.styleSheet() for group in dialog.findChildren(QGroupBox)
               if group.objectName() == "memorialGeometryGroup")
    assert not dialog.references_restore_button.isEnabled()
    assert dialog.references_preview.toPlainText() == references_text(model)
    dialog.references_checks["8800"].setChecked(False)
    dialog.references_checks["6118"].setChecked(True)
    assert "NBR 8800:" not in dialog.references_preview.toPlainText()
    assert "NBR 6118:2026" in dialog.references_preview.toPlainText()
    assert not dialog.references_restore_button.isEnabled()
    if custom is not None:
        dialog.references_preview.setPlainText(custom)
        assert dialog.references_restore_button.isEnabled()
        dialog.references_checks["6123"].setChecked(True)
        assert dialog.references_preview.toPlainText() == custom
    dialog._save()
    repository = ProjectRepository()
    model.detailing_data["memorial_cover_settings"] = dialog.result_cover_settings
    path = tmp_path / "referencias.osa"
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data["memorial_cover_settings"]
    reopened = MemorialSettingsDialog({}, settings, model=restored)
    assert not reopened.references_checks["8800"].isChecked()
    assert reopened.references_checks["6118"].isChecked()
    assert reopened.references_preview.toPlainText() == dialog.references_preview.toPlainText()
    captured = []

    def export(model, destination, options, **kwargs):
        captured.append(StructureReportBuilder(model, options)._standards_section())
        return ReportExport(tex_path=tmp_path / "referencias.tex", pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, "export_structure_report", export)
    structure_report_preview.StructureReportPreviewWorker(restored, cover_settings=settings).run()
    tex = captured[0]
    assert tex.startswith(r"\section{Referências}")
    assert r"\textbf" not in tex
    if custom is None:
        assert "6118:2026" in tex and "8800:2024" not in tex
    else:
        assert (r"A\&B" in tex) if custom else tex.strip() == r"\section{Referências}"
        reopened.references_restore_button.click()
        assert reopened.references_preview.toPlainText() == references_text(restored, settings["references_overrides"])
        assert reopened.references_restore_button.text() == "Texto original"
        assert not reopened.references_restore_button.isEnabled()
    reopened.references_automatic_button.click()
    assert reopened.references_checks["8800"].isChecked()
    assert not reopened.references_checks["6118"].isChecked()
    reopened._save()
    assert reopened.result_cover_settings["references_overrides"] == {}
    assert reopened.result_cover_settings["references_custom_text"] is None


def test_all_references_can_be_omitted_and_explicit_api_standards_still_work():
    model = StructuralModel()
    options = ReportOptions(references_overrides={reference.key: False for reference in REFERENCES})
    assert StructureReportBuilder(model, options)._standards_section().strip() == r"\section{Referências}"
    options = ReportOptions(standards=("Referência específica & complementar",))
    assert r"\item Referência específica \& complementar" in StructureReportBuilder(model, options)._standards_section()
