"""The verification chapter replaces the former limit-state chapters."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QListWidget, QStackedWidget

from osa.model import StructuralModel
from osa.reports.structure_report import ReportExport, ReportOptions, StructureReportBuilder
from osa.persistence.project_repository import ProjectRepository
from osa.ui import structure_report_preview
from osa.ui.structure_report_dialog import StructureReportDialog
from osa.ui.dialogs import MemorialSettingsDialog


def test_verifications_settings_replace_legacy_sections(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    legacy = {'show_elu_section': True, 'show_els_section': True}
    dialog = MemorialSettingsDialog({}, legacy, model=StructuralModel())
    navigation = dialog.findChild(QListWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
    names = [navigation.item(i).text() for i in range(navigation.count())]
    assert 'ELU' not in names and 'ELS' not in names
    index = names.index('Verificações')
    assert names[index - 1:index + 2] == ['Resultados', 'Verificações', 'Quantitativo']
    navigation.setCurrentRow(index)
    page = dialog.findChild(QStackedWidget).currentWidget()
    assert page.findChild(QLabel, 'dialogTitle').text() == 'Verificações'
    assert not dialog.verification_grouped_check.isChecked()
    assert not dialog.verification_details_check.isChecked()
    dialog.verification_grouped_check.setChecked(True)
    dialog.verification_details_check.setChecked(True)
    dialog._save()
    model = StructuralModel()
    model.detailing_data = {'memorial_cover_settings': dialog.result_cover_settings}
    repository = ProjectRepository()
    path = tmp_path / 'project.osa'
    repository.save(model, path)
    restored = StructuralModel()
    repository.load(restored, path)
    settings = restored.detailing_data['memorial_cover_settings']
    reopened = MemorialSettingsDialog({}, settings, model=restored)
    assert reopened.verification_grouped_check.isChecked()
    assert reopened.verification_details_check.isChecked()
    captured = []

    def export(_model, destination, options, **kwargs):
        captured.append(options)
        return ReportExport(tex_path=tmp_path / 'report.tex', pdf_path=destination)

    monkeypatch.setattr(structure_report_preview, 'export_structure_report', export)
    worker = structure_report_preview.StructureReportPreviewWorker(restored, cover_settings=settings)
    worker.run()
    assert len(captured) == 1
    dialog._memorial_cover_settings = settings
    export_dialog = StructureReportDialog(restored, parent=dialog)
    for options in (captured[0], export_dialog.options()):
        assert options.verification_grouped and options.verification_details
    worker._temporary_directory.cleanup()
    export_dialog.close()
    reopened.close()
    dialog.close()
    app.processEvents()


def test_empty_verifications_chapter_in_report(tmp_path, monkeypatch):
    builder = StructureReportBuilder(StructuralModel())
    monkeypatch.setattr(builder, '_title_page', lambda _folder: '')
    tex = builder.build(tmp_path / 'report').read_text()
    assert r'\section{Estado-limite último — ELU}' not in tex
    assert r'\section{Estado-limite de serviço — ELS}' not in tex
    before, after = tex.split(r'\section{Verificações}')
    assert r'\section{Resultados}' in before
    assert 'não possui barras' in after and r'\section{Quantitativo de material}' in after


def test_model_table_and_details_use_the_same_elements(tmp_path, monkeypatch):
    from osa.reports import figures, memorial_latex
    from osa.verification.utilization_colors import utilization_band_color, UNAVAILABLE_UTILIZATION_COLOR

    model = StructuralModel()
    for i in range(3):
        model.add_node(f'N{i}', i, 0, 0)
    model.add_bar('B1', 'N0', 'N1')
    model.add_bar('B2', 'N1', 'N2')
    model.verification_element_groups = [{'name': 'Viga & 1', 'members': ['B1', 'B2']}]
    group = dict(status='checked', utilization=1.25, critical_check='Flexão', critical_combination='ELU 2',
                 checks={'axial_tension': {}})
    group['individual_results'] = {'B1': dict(group, utilization=0.6)}
    model.verification_results = {'group:B1|B2': group}
    colors = {}
    monkeypatch.setattr(figures, 'render_verification_model', lambda model, path, mapping: colors.update(mapping))
    builder = StructureReportBuilder(model)
    tex = builder._verifications_section(tmp_path)
    assert 'Resultados por elemento estrutural' in tex
    assert 'Combinação & Taxa & Situação' in tex
    assert r'60,0\,\%' in tex and 'Aprovado' in tex and 'Não verificado' in tex
    assert r'125,0\,\%' not in tex and 'Verificações detalhadas' not in builder._annexes_section()
    assert colors == {'B1': utilization_band_color(0.6), 'B2': UNAVAILABLE_UTILIZATION_COLOR}
    monkeypatch.setattr(memorial_latex, 'element_annex_body', lambda memory: ','.join(memory['members']))
    builder.options.verification_details = True
    assert '\nB1\n' in builder._annexes_section()
    builder = StructureReportBuilder(model, ReportOptions(verification_grouped=True, verification_details=True))
    tex = builder._verifications_section(tmp_path)
    assert r'Viga \& 1 (B1, B2)' in tex and r'125,0\,\%' in tex and 'Reprovado' in tex
    assert 'Flexão & ELU 2' in tex and r'60,0\,\%' not in tex
    assert colors == dict.fromkeys(('B1', 'B2'), utilization_band_color(1.25))
    annex = builder._annexes_section()
    assert 'Verificações detalhadas' in annex and '\nB1,B2' in annex
