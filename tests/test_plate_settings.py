import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QPoint, QSettings
from PySide6.QtWidgets import QApplication, QListWidget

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


def test_verification_workspaces_keep_the_shared_controls(isolated_window, monkeypatch):
    window = isolated_window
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
