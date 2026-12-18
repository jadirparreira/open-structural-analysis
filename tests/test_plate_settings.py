import os
from tempfile import TemporaryDirectory

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtWidgets import QApplication, QListWidget, QPushButton

import osa.ui.main_window as main_window
from osa.ui.dialogs import ProgramSettingsDialog


@pytest.fixture
def isolated_window(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    path = str(tmp_path / 'settings.ini')
    monkeypatch.setattr(main_window, 'QSettings', lambda *args: QSettings(path, QSettings.Format.IniFormat))
    window = main_window.MainWindow()
    window.show()
    window.show_editor()
    for name, x, y in [('N1', 0, 0), ('N2', 4, 0), ('N3', 4, 3), ('N4', 0, 3)]:
        window.model.add_node(name, x, y, 0)
    for name, a, b in [('B1', 'N1', 'N2'), ('B2', 'N2', 'N3'), ('B3', 'N3', 'N4')]:
        window.model.add_bar(name, a, b)
    window.scene.render_model(window.model)
    yield window
    window.scene.plotter.close()
    window.hide()
    window.deleteLater()
    app.processEvents()


def test_plate_closure_setting_persists_without_transparency_control(isolated_window, monkeypatch):
    window = isolated_window
    dialog = ProgramSettingsDialog(window)
    categories = dialog.findChild(QListWidget)
    assert [categories.item(i).text() for i in range(categories.count())] == ['Snaps', 'Barras', 'Placas', 'Vídeo', 'MCP', 'Comandos']
    assert not hasattr(dialog, '_plate_transparency_slider')
    dialog._plate_closure_switch._buttons['automatico'].click()
    assert window.plate_closure_mode == 'automatico'
    dialog.show()
    dialog.accept()
    monkeypatch.setattr(main_window, 'PlateClosureDialog', lambda *_: pytest.fail('Não deve abrir o diálogo'))
    window.start_plate_placement()
    for name in ('B1', 'B2', 'B3'):
        window._plate_add_selection('bar', name)
    window._finish_plate_selection()
    assert 'P1' in window.model.plates
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == pytest.approx(.7)
    window.scene.set_solid_members_visible(True)
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == 1
    assert window.scene._plate_edge_actors['P1'].GetProperty().GetOpacity() == 1
    window.scene.set_solid_members_visible(False)
    assert window.scene._plate_actors['P1'].GetProperty().GetOpacity() == pytest.approx(.7)
    reopened = main_window.MainWindow()
    try:
        assert reopened.plate_closure_mode == 'automatico'
    finally:
        reopened.scene.plotter.close()
        reopened.hide()
        reopened.deleteLater()


def test_plate_result_display_modes_are_staged_until_settings_close(isolated_window, monkeypatch):
    window = isolated_window
    original_mode = window.plate_result_display_mode
    dialog = ProgramSettingsDialog(window)
    combo = dialog._plate_result_display_combo
    assert [combo.itemData(index) for index in range(combo.count())] == [
        'centros', 'nos_sem_media', 'nos_media', 'nos_media_macro',
    ]
    combo.setCurrentIndex(combo.findData('centros'))
    assert dialog.selected_plate_result_display_mode == 'centros'
    assert window.plate_result_display_mode == original_mode

    class ClosingSettingsDialog:
        def __init__(self, parent):
            self.parent = parent
            self.selected_plate_result_display_mode = 'nos_sem_media'

        def move(self, _position):
            pass

        def rect(self):
            return self.parent.rect()

        def exec(self):
            assert self.parent.plate_result_display_mode == original_mode
            return 0

    monkeypatch.setattr(main_window, 'ProgramSettingsDialog', ClosingSettingsDialog)
    window.open_program_settings()
    assert window.plate_result_display_mode == 'nos_sem_media'
    assert window.scene.analysis_view_state()['plate_result_display_mode'] == 'nos_sem_media'

    reopened = main_window.MainWindow()
    try:
        assert reopened.plate_result_display_mode == 'nos_sem_media'
    finally:
        reopened.scene.plotter.close()
        reopened.hide()
        reopened.deleteLater()


@pytest.mark.parametrize('settings_button', [None, 'saveMemorialSettings', 'cancelMemorialSettings'])
def test_memorial_switch_generates_after_choice(isolated_window, monkeypatch, settings_button):
    window = isolated_window
    window.palette.toggle_group('Memorial', animate=False)
    window._memorial_cover_settings['revision'] = '01'
    events = []

    def answer(dialog):
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        events.append(buttons['Configurar'].objectName())
        buttons['Configurar' if settings_button else 'Não'].click()
        return dialog.result()

    def edit(dialog):
        events.append('settings')
        dialog.cover_revision_edit.setText('02')
        dialog.findChild(QPushButton, settings_button).click()
        return dialog.result()

    def generate():
        events.append(('generate', window._memorial_cover_settings['revision']))

    monkeypatch.setattr(main_window.MemorialGenerationDialog, 'exec', answer)
    monkeypatch.setattr(main_window.MemorialSettingsDialog, 'exec', edit)
    monkeypatch.setattr(window, '_ensure_structure_report_preview', generate)
    window.verification_mode_palette._buttons[2].click()
    expected = ['primaryButton', 'settings'] if settings_button else ['primaryButton']
    assert events == expected + [('generate', '02' if settings_button == 'saveMemorialSettings' else '01')]
    assert window.view_stack.currentWidget() is window.structure_report_preview


def test_cancel_memorial_restores_previous_workspace(isolated_window, monkeypatch):
    window = isolated_window
    window.palette.toggle_group('Memorial', animate=False)
    model, calculator, memorial = window.verification_mode_palette._buttons
    events = []

    def cancel(dialog):
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        buttons['Cancelar'].click()
        events.append('cancel')
        return dialog.result()

    monkeypatch.setattr(main_window.MemorialGenerationDialog, 'exec', cancel)
    monkeypatch.setattr(window, 'open_memorial_settings', lambda: events.append('settings'))
    monkeypatch.setattr(window, '_ensure_structure_report_preview', lambda: events.append('generate'))
    for previous in (model, calculator):
        previous.click()
        workspace = window.view_stack.currentWidget()
        if previous is calculator:
            window.model._analysis_results_outdated = True
        memorial.click()
        assert previous.isChecked() and not memorial.isChecked()
        assert window.view_stack.currentWidget() is workspace
        assert not window._verification_memorial_mode
    assert window.model._analysis_results_outdated
    assert events == ['cancel', 'cancel']


def test_memorial_switch_skips_question_for_cached_or_pending_preview(isolated_window, monkeypatch, tmp_path):
    window = isolated_window
    window.palette.toggle_group('Memorial', animate=False)
    model, _, memorial = window.verification_mode_palette._buttons
    events = []
    monkeypatch.setattr(main_window.MemorialGenerationDialog, 'exec', lambda self: events.append('ask') or self.GENERATE_DIRECTLY)
    monkeypatch.setattr(window.structure_report_preview, 'load_pdf', lambda path: events.append(path))
    directory = TemporaryDirectory(dir=tmp_path)
    with directory as folder:
        pdf = tmp_path / folder / 'Memorial-geral.pdf'
        pdf.touch()
        window._report_preview_temporary_directory = directory
        window._report_preview_key = window._structure_report_preview_key()
        memorial.click()
        assert events == [str(pdf)]
        model.click()
        pdf.unlink()
        window._report_preview_pending_key = window._structure_report_preview_key()
        window._report_preview_thread = object()
        try:
            memorial.click()
            assert events == [str(pdf)]
        finally:
            window._report_preview_thread = None
        model.click()
        monkeypatch.setattr(window, '_ensure_structure_report_preview', lambda: events.append('generate'))
        memorial.click()
        assert events == [str(pdf), 'ask', 'generate']


def test_verification_workspaces_keep_the_shared_controls(isolated_window, monkeypatch):
    window = isolated_window
    monkeypatch.setattr(main_window.MemorialGenerationDialog, 'exec', lambda self: self.GENERATE_DIRECTLY)
    monkeypatch.setattr(window, '_ensure_structure_report_preview', lambda: None)
    window._set_model_display_name('Edifício de teste')
    window.palette.toggle_group('Memorial', animate=False)
    switch = window.verification_mode_palette
    assert [button.text() for button in switch._buttons] == ['Modelo', 'Calculadora', 'Memorial']

    switch._buttons[1].click()
    QApplication.processEvents()
    assert window.view_stack.currentWidget() is window.verification_calculator
    assert window.verification_calculator.section_properties.isVisible()
    assert window.palette.isVisible()
    assert window.command_bar.isVisible()
    assert not window.verification_top_palette.isVisible()
    assert window.calculator_top_palette.isVisible()
    assert window.calculator_top_palette.selector.count() == 0
    assert window.verification_model_info.isVisible()
    assert window.verification_model_name.text() == 'Edifício de teste'
    assert not window.navigation_button.isVisible()
    assert not window.properties.isVisible()
    for width, height in ((1440, 900), (1280, 760)):
        window.resize(width, height)
        QApplication.processEvents()
        calculator = window.verification_calculator
        calculator.layout().activate()
        origin = calculator.mapTo(window, QPoint(0, 0))
        gap = window.palette.x() - origin.x()
        sidebar = calculator.sidebar.geometry()
        content = calculator.content_frame.geometry()
        assert sidebar.width() == 320
        assert calculator.profile_frame.width() == calculator.profile_frame.height() == 292
        assert origin.x() + sidebar.x() - (window.palette.x() + window.palette.width()) == gap
        assert calculator.width() - (content.x() + content.width()) == gap
        assert origin.y() + sidebar.y() - (
            window.calculator_top_palette.y() + window.calculator_top_palette.height()
        ) == gap
        assert window.command_bar.y() - (origin.y() + content.y() + content.height()) == gap

    window.show_home()
    assert not window.verification_model_info.isVisible()
    window.show_editor()
    assert window.view_stack.currentWidget() is window.verification_calculator
    assert not window.navigation_button.isVisible()

    switch._buttons[2].click()
    assert window.view_stack.currentWidget() is window.structure_report_preview
    assert window.verification_model_info.isVisible()
    assert window.memorial_top_palette.isVisible()
    assert not window.verification_top_palette.isVisible()
    window._set_model_display_name('Modelo renomeado')
    assert window.verification_model_name.text() == 'Modelo renomeado'

    switch._buttons[0].click()
    assert window.view_stack.currentWidget() is window.scene
    assert not window.verification_model_info.isVisible()
    assert window.navigation_button.isVisible()
    switch._buttons[1].click()
    window.palette.toggle_group('Geometria', animate=False)
    assert window.view_stack.currentWidget() is window.scene
    assert not window._verification_calculator_mode
    assert not window.verification_model_info.isVisible()


def test_command_history_setting_applies_immediately_and_persists(isolated_window):
    window = isolated_window
    assert window.command_history_enabled
    window.history.append('Primeiro comando')
    assert window.history.isVisible()
    dialog = ProgramSettingsDialog(window)
    checkbox = dialog._command_history_checkbox
    assert checkbox.isChecked()
    checkbox.click()
    assert not window.command_history_enabled
    assert not window.history.isVisible()
    window.history.append('Comando com histórico desativado')
    window.history.show_history()
    assert not window.history.isVisible()
    assert window.history._lines == ['Primeiro comando']
    assert window.command_bar.isVisible()
    reopened = main_window.MainWindow()
    try:
        assert not reopened.command_history_enabled
        assert not ProgramSettingsDialog(reopened)._command_history_checkbox.isChecked()
    finally:
        reopened.scene.plotter.close()
        reopened.hide()
        reopened.deleteLater()
    checkbox.click()
    window.history.append('Histórico reativado')
    assert window.history.isVisible()
    assert window.history._lines[-1] == 'Histórico reativado'


def test_calculator_lists_groups_once_and_updates_the_selected_profile():
    from PySide6.QtWidgets import QStyleOptionViewItem

    from osa.domain import StructuralModel
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    for index in range(4):
        model.add_node(f'N{index}', index * 3, 0, 0)
    for index in range(1, 4):
        name = f'B{index}'
        model.add_bar(name, f'N{index - 1}', f'N{index}')
        model.update_bar_section(name, 'Barra Retangular')
        model.update_member_profile(name, '100 × 200', {'b': 100, 'h': 200})
    model.group_verification_elements(('B1', 'B2'))
    model.set_verification_element_name(('B1', 'B2'), 'Viga principal')
    calculator = VerificationCalculator(model)
    calculator.refresh()
    assert [calculator.member_list.item(i).text() for i in range(calculator.member_list.count())] == [
        'Viga principal (B1, B2)', 'B3',
    ]
    option = QStyleOptionViewItem()
    calculator.member_list.itemDelegate().initStyleOption(option, calculator.member_list.model().index(0, 0))
    assert option.text == ''
    assert calculator.profile_preview.shape is not None
    calculator.member_list.setCurrentRow(1)
    model.update_member_profile('B3', '80 × 160', {'b': 80, 'h': 160})
    calculator.refresh()
    assert calculator.member_list.currentItem().text() == 'B3'
    assert calculator.profile_preview.shape.bounds[1] - calculator.profile_preview.shape.bounds[0] == 80
    model.bars.clear()
    calculator.refresh()
    assert calculator.member_list.count() == 0
    assert calculator.profile_preview.shape is None
    calculator.deleteLater()
    app.processEvents()


def test_calculator_sorts_named_elements_first_in_natural_order():
    from osa.domain import StructuralModel
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    names = ('B20', 'B10', 'B3', 'B2', 'B1', 'B5', 'B6', 'B7', 'B8')
    for index in range(len(names) + 1):
        model.add_node(f'N{index}', index, 0, 0)
    for index, name in enumerate(names):
        model.add_bar(name, f'N{index}', f'N{index + 1}')
        model.update_bar_section(name, 'Barra Retangular')
    model.group_verification_elements(('B20', 'B10'))
    model.set_verification_element_name(('B20', 'B10'), 'V10')
    model.group_verification_elements(('B5', 'B6'))
    model.set_verification_element_name(('B5', 'B6'), 'V2')
    model.set_verification_element_name(('B3',), 'V1')
    model.group_verification_elements(('B7', 'B8'))
    calculator = VerificationCalculator(model)
    calculator.refresh()
    assert [calculator.member_list.item(i).text() for i in range(calculator.member_list.count())] == [
        'V1 (B3)', 'V2 (B5, B6)', 'V10 (B20, B10)', 'B1', 'B2', 'B7, B8',
    ]
    model.set_verification_element_name(('B6',), 'Travessa secundária')
    calculator.refresh()
    calculator.search_button.click()
    calculator.search_input.setText('B6')
    visible = lambda: [
        calculator.member_list.item(i).text() for i in range(calculator.member_list.count())
        if not calculator.member_list.item(i).isHidden()
    ]
    assert visible() == ['V2 (B5, B6)']
    calculator.search_input.setText('SECUNDARIA')
    assert visible() == ['V2 (B5, B6)']
    calculator.search_input.setText('v10')
    assert visible() == ['V10 (B20, B10)']
    calculator.search_input.setText('inexistente')
    assert visible() == []
    assert calculator.profile_preview.shape is None
    calculator.search_button.click()
    assert len(visible()) == 6
    assert not calculator.member_list.wordWrap()
    calculator.deleteLater()
    app.processEvents()


def test_export_memorial_preview_saves_separate_annexes(isolated_window, tmp_path, monkeypatch):
    window = isolated_window
    destination = tmp_path / 'Obra.pdf'
    previous = tmp_path / 'Obra - Anexos.pdf'
    previous.write_bytes(b'previous')
    monkeypatch.setattr(main_window.QFileDialog, 'getSaveFileName', lambda *args: (str(destination), ''))
    monkeypatch.setattr(main_window.DetailingExportSuccessDialog, 'exec', lambda self: None)
    directory = TemporaryDirectory(dir=tmp_path)
    with directory as folder:
        source = tmp_path / folder
        (source / 'Memorial-geral.pdf').write_bytes(b'main')
        (source / 'Memorial-geral - Anexos.pdf').write_bytes(b'details')
        window._report_preview_temporary_directory = directory
        window._report_preview_key = window._structure_report_preview_key()
        window.export_structure_report_preview_pdf()
        assert destination.read_bytes() == b'main'
        assert previous.read_bytes() == b'previous'
        assert (tmp_path / 'Obra - Anexos (2).pdf').read_bytes() == b'details'


def test_memorial_round_trip_and_invalidation(isolated_window, tmp_path, monkeypatch):
    from pathlib import Path
    from PySide6.QtGui import QPainter, QPdfWriter
    from osa.persistence.project_repository import ProjectRepository
    from osa.domain import StructuralModel

    window = isolated_window
    window.palette.toggle_group('Memorial', animate=False)
    switch = window.verification_mode_palette
    assert window._cached_memorial_pdf(window._structure_report_preview_key()) is None
    window._store_detailing_state()
    directory = TemporaryDirectory(dir=tmp_path)
    main, annex = (Path(directory.name) / name for name in window._memorial_files)
    for path in (main, annex):
        writer = QPdfWriter(str(path))
        painter = QPainter(writer)
        painter.drawText(100, 100, path.name)
        painter.end()
        del writer
    original = (main.read_bytes(), annex.read_bytes())
    window._report_preview_pending_key = window._structure_report_preview_key()
    window._structure_report_preview_ready(directory, str(main))
    assert window._cached_memorial_pdf(window._structure_report_preview_key()) == main
    project = tmp_path / 'teste.osa'
    repository = ProjectRepository()
    repository.save(window.model, project)
    loaded = StructuralModel()
    repository.load(loaded, project)
    assert loaded.memorial_pdfs == original
    window.model.__dict__.update(loaded.__dict__)
    window._restore_detailing_state()
    window._restore_memorial_preview()
    window.current_path = tmp_path / 'renomeado.osa'
    window.model.view_revision += 1
    window._store_detailing_state()
    cached = window._cached_memorial_pdf(window._structure_report_preview_key())
    assert cached.read_bytes() == original[0]
    assert cached.with_name(annex.name).read_bytes() == original[1]
    monkeypatch.setattr(main_window.MemorialGenerationDialog, 'exec', lambda self: pytest.fail('regenerated'))
    switch._buttons[2].click()
    switch._buttons[0].click()
    window.project_sheets_palette._sheet_names.append('Detalhe')
    window._store_detailing_state()
    assert window._cached_memorial_pdf(window._structure_report_preview_key()) is None
    assert 'memorial_pdfs' not in repository.serializer.dump(window.model)
    data = repository.serializer.dump(loaded)
    data['memorial_pdfs'][1]['sha256'] = 'corrompido'
    damaged = StructuralModel()
    repository.serializer.load_into(damaged, data)
    assert not damaged.memorial_pdfs
    assert damaged.bars
    loaded.update_bar_calculation_property('B1', 'Ly', 3.0)
    assert 'memorial_pdfs' not in repository.serializer.dump(loaded)
