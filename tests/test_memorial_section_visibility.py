"""Optional ELU/ELS chapters persist and reach both report export paths."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from osa.model import StructuralModel
from osa.persistence.project_repository import ProjectRepository
from osa.reports.structure_report import ReportExport, ReportOptions, StructureReportBuilder
from osa.ui import structure_report_preview
from osa.ui.dialogs import MemorialSettingsDialog
from osa.ui.structure_report_dialog import StructureReportDialog


@pytest.mark.parametrize('show_elu, show_els', [(False, False), (True, False), (False, True), (True, True)])
def test_limit_state_chapters_persist_and_export_independently(tmp_path, monkeypatch, show_elu, show_els):
    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    dialog = MemorialSettingsDialog({}, {}, model=model)
    assert not any(check.isChecked() for check in dialog.limit_state_section_checks.values())
    dialog.limit_state_section_checks['ELU'].setChecked(show_elu)
    dialog.limit_state_section_checks['ELS'].setChecked(show_els)
    dialog._save()
    model.detailing_data = {'memorial_cover_settings': dialog.result_cover_settings}
    path = tmp_path / 'secoes.osa'
    repository = ProjectRepository()
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data['memorial_cover_settings']
    reopened = MemorialSettingsDialog({}, settings, model=restored)
    assert reopened.limit_state_section_checks['ELU'].isChecked() is show_elu
    assert reopened.limit_state_section_checks['ELS'].isChecked() is show_els

    captured = []

    def export(_model, destination, options, **_kwargs):
        captured.append(options)
        return ReportExport(tex_path=tmp_path / 'secoes.tex', pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, 'export_structure_report', export)
    worker = structure_report_preview.StructureReportPreviewWorker(restored, cover_settings=settings)
    worker.run()
    assert len(captured) == 1
    options = captured[0]
    assert options.show_elu_section is show_elu
    assert options.show_els_section is show_els
    parent = QWidget()
    parent._memorial_cover_settings = settings
    export_dialog = StructureReportDialog(restored, parent=parent)
    assert export_dialog.options().show_elu_section is show_elu
    assert export_dialog.options().show_els_section is show_els

    builder = StructureReportBuilder(restored, options)
    monkeypatch.setattr(builder, '_title_page', lambda _folder: '')
    tex = builder.build(tmp_path / 'report').read_text()
    assert ('\\section{Estado-limite último — ELU}' in tex) is show_elu
    assert ('\\section{Estado-limite de serviço — ELS}' in tex) is show_els
    assert '\\section{Resultados}' in tex
    assert '\\section{Quantitativo de material}' in tex
    worker._temporary_directory.cleanup()
    for window in (dialog, reopened, export_dialog, parent):
        window.close()
    app.processEvents()


def test_limit_state_chapters_are_hidden_by_default():
    options = ReportOptions()
    builder = StructureReportBuilder(StructuralModel(), options)
    assert not options.show_elu_section and not options.show_els_section
    assert builder._ultimate_section() == ''
    assert builder._service_section() == ''
