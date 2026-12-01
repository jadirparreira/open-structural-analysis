"""PDF export keeps the sheet drawing, physical page and live editing state."""
import copy
import math
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PIL import Image, ImageFilter
from PySide6.QtCore import QPointF, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication, QWidget

from osa.ui.project_sheet import ProjectSheetWorkspace
from osa.ui.project_sheet_pdf import _export_workspace, export_sheet_pdf
from osa.ui.weld_symbols import DEFAULTS
from pdf_helpers import assert_pdf_contains_text, wait_for_pdf


@pytest.fixture
def sheet():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    workspace = ProjectSheetWorkspace(window)
    workspace.resize(1400, 950)
    corners = ((0., 0.), (2., 0.), (2., .5), (0., .5))
    view = dict(name="DET A - Superior", segments=tuple(zip(corners, (*corners[1:], corners[0]))),
                segment_owners=("bar:B",)*4, scale_denominator=20., position=(.35, .32),
                identifications=[dict(text="CH 6,3", projected_point=(2.3, .3))],
                dimensions=[dict(start=(0., 0.), end=(2., 0.), offset=(0., -.15),
                                 orthogonal_axis="x", unit="mm", decimal_places=0)],
                weld_marks=[dict(DEFAULTS, size=3., all_around=True, point=(1.8, .25), offset_mm=(22., -18.))])
    workspace.set_sheet_views([view])
    workspace._project_settings['client'] = 'Cliente de referência'
    workspace._sheet_texts = [dict(anchor=(.1, .65), width_mm=70., height_mm=15.,
                                  text_height_mm=3., html='<p>Observações da folha</p>')]
    workspace._sheet_lines = [dict(kind='line', points=((.1, .75), (.3, .8)))]
    workspace._settings['tables'] = [dict(kind='accessories', position=(.5, .55))]
    workspace.accessory_rows_provider = lambda: [dict(name='Arruela Lisa Ø 12,5', quantity=4)]
    yield app, window, workspace
    window.close()
    app.processEvents()


def open_pdf(path):
    document = QPdfDocument()
    assert document.load(str(path)) == QPdfDocument.Error.None_
    wait_for_pdf(document)
    assert document.pageCount() == 1
    return document


def test_crea_state_is_shared_between_memorial_and_project_settings(sheet, tmp_path):
    from osa.ui.dialogs import MemorialSettingsDialog, ProjectSheetSettingsDialog
    from osa.model import StructuralModel
    from osa.reports.structure_report import ReportOptions, StructureReportBuilder

    _app, _window, workspace = sheet
    memorial = MemorialSettingsDialog({}, {})
    assert memorial.crea_state_selector.currentText() == "SP"
    assert memorial.crea_state_selector.count() == 27
    memorial.crea_state_selector.setCurrentText("MG")
    memorial.crea_edit.setText("123456")
    memorial._save()
    project = ProjectSheetSettingsDialog(
        workspace._sheet_name, workspace._settings, memorial.result_project_settings, 1,
    )
    assert project.crea_state_selector.currentText() == "MG"
    assert project.crea_edit.text() == "123456"
    project.crea_state_selector.setCurrentText("RJ")
    project._save()
    reopened = MemorialSettingsDialog(project.result_project_settings, {})
    assert reopened.crea_state_selector.currentText() == "RJ"
    assert reopened.crea_edit.text() == "123456"
    cover = StructureReportBuilder(
        StructuralModel(), ReportOptions(crea="123456", crea_state="RJ"),
    )._title_page(tmp_path)
    assert "CREA-RJ: 123456" in cover
    memorial.close()
    project.close()
    reopened.close()


@pytest.mark.parametrize("state", [None, "MG"])
def test_title_block_pdf_uses_crea_state(sheet, tmp_path, state):
    _app, _window, workspace = sheet
    workspace._project_settings["crea"] = "123456"
    if state is None:
        workspace._project_settings.pop("crea_state", None)
    else:
        workspace._project_settings["crea_state"] = state
    path = tmp_path / "crea.pdf"
    export_sheet_pdf(workspace, path)
    document = open_pdf(path)
    assert_pdf_contains_text(document, path, f"CREA-{state or 'SP'}", "123456")


def test_vector_pdf_contains_drawing_text_tables_and_preserves_live_state(sheet, tmp_path):
    app, _window, workspace = sheet
    views = copy.deepcopy(workspace._sheet_views)
    workspace._zoom_factor = 3.7
    workspace._pan_offset = QPointF(250, -160)
    workspace._selected_view_index = 0
    workspace._selected_identification_indices = {0}
    workspace._annotation_mode = 'line'
    caches = workspace._view_hit_rects
    path = tmp_path/'folha.pdf'
    export_sheet_pdf(workspace, path)
    assert workspace._sheet_views == views
    assert workspace._selected_view_index == 0
    assert workspace._selected_identification_indices == {0}
    assert workspace._zoom_factor == 3.7 and workspace._pan_offset == QPointF(250, -160)
    assert workspace._annotation_mode == 'line' and workspace._view_hit_rects is caches
    document = open_pdf(path)
    assert_pdf_contains_text(document, path, 'DET A', 'CH 6,3', '2000',
                             'Cliente de referência', 'Observações', 'Arruela Lisa')
    text = document.getAllText(0).text()
    assert 'Exportar projeto' not in text
    assert 'Novo modelo' not in text
    raw = path.read_bytes()
    assert b'/Font' in raw and b'/Subtype /Image' not in raw
    assert document.pagePointSize(0).width() == pytest.approx(420*72/25.4, abs=1)
    assert document.pagePointSize(0).height() == pytest.approx(297*72/25.4, abs=1)


def test_pdf_raster_matches_the_shared_screen_renderer(sheet, tmp_path):
    app, _window, workspace = sheet
    scale = 96/25.4
    width, height = workspace.paper_size_mm()
    size = QSize(round(width*scale), round(height*scale))
    reference = QImage(size, QImage.Format.Format_RGB32)
    reference.fill(Qt.GlobalColor.white)
    clone = _export_workspace(workspace)
    painter = QPainter(reference)
    painter.setFont(workspace.font())
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    clone.paint_sheet(painter, QRectF(0, 0, width*scale, height*scale), scale)
    painter.end()
    path = tmp_path/'same-drawing.pdf'
    export_sheet_pdf(workspace, path)
    document = open_pdf(path)
    actual = document.render(0, size)
    def ink(image):
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return (pixels[:, :, :3].min(axis=2) < 180).copy()
    expected_mask, actual_mask = ink(reference), ink(actual)
    def near(mask):
        return np.asarray(Image.fromarray(mask.astype('uint8')*255).filter(ImageFilter.MaxFilter(5))) > 0
    # Font antialiasing differs between Qt and PDFium; every visible stroke/text
    # should still coincide within two pixels in both directions.
    threshold = .92 if sys.platform == 'win32' else .98
    assert near(actual_mask)[expected_mask].mean() > threshold
    assert near(expected_mask)[actual_mask].mean() > threshold
    clone.deleteLater()


@pytest.mark.parametrize('orientation,width,height', [('Retrato', 123., 211.), ('Paisagem', 211., 123.)])
def test_custom_paper_orientation_and_margins(sheet, tmp_path, orientation, width, height):
    _app, _window, workspace = sheet
    workspace._settings.update(paper_size='Personalizado', custom_width_mm=123., custom_height_mm=211.,
                               orientation=orientation, margin_left_mm=12., margin_top_mm=17.,
                               margin_right_mm=8., margin_bottom_mm=9., title_block_visible=False)
    path = tmp_path/'custom.pdf'
    export_sheet_pdf(workspace, path)
    document = open_pdf(path)
    assert document.pagePointSize(0).width() == pytest.approx(width*72/25.4, abs=1)
    assert document.pagePointSize(0).height() == pytest.approx(height*72/25.4, abs=1)
    if sys.platform != 'win32':
        assert 'Cliente' not in document.getAllText(0).text()


def test_failed_export_leaves_existing_file_intact(sheet, tmp_path, monkeypatch):
    _app, _window, workspace = sheet
    path = tmp_path/'keep.pdf'; path.write_bytes(b'previous contents')
    def fail(*args):
        raise RuntimeError('render failed')
    monkeypatch.setattr(ProjectSheetWorkspace, 'paint_sheet', fail)
    with pytest.raises(RuntimeError, match='render failed'):
        export_sheet_pdf(workspace, path)
    assert path.read_bytes() == b'previous contents'
    with pytest.raises(OSError):
        export_sheet_pdf(workspace, tmp_path/'missing'/'file.pdf')


def test_button_stays_bottom_right_and_waits_for_linework(sheet):
    app, window, workspace = sheet
    window.resize(1600, 1100); window.show(); app.processEvents()
    for width, height in ((1200, 850), (1450, 1000)):
        workspace.resize(width, height); app.processEvents()
        button = workspace.export_button
        assert width-button.geometry().right()-1 == 24
        assert height-button.geometry().bottom()-1 == 24
    workspace.set_linework_updating(True)
    assert not button.isEnabled()
    assert not workspace.preliminary_button.isEnabled()
    workspace.set_linework_updating(False)
    assert button.isEnabled()
    assert workspace.preliminary_button.isEnabled()


@pytest.mark.parametrize(('text', 'expected'), [
    ('300', '?'), ('50,5', '?'), ('50.5', '?'),
    ('-12,50', '?'), ('+7,654 m', '? m'), ('76,543°', '?°'),
    ('W 360 x 32,9', 'W ? x ?'), ('CH 6,3', 'CH ?'),
    ('L 2 x 2 x 3/8', 'L ? x ? x ?'),
])
def test_dimension_mask_preserves_punctuation_and_units(text, expected):
    from osa.ui.preliminary import mask_numeric_values
    assert mask_numeric_values(text) == expected


@pytest.mark.parametrize('kind', ['linear', 'angular', 'level'])
def test_preliminary_masks_dimension_values_but_keeps_linework(sheet, tmp_path, kind):
    _app, _window, workspace = sheet
    dimension = dict(start=(0., 0.), end=(2., 0.), offset=(0., -.15),
                     unit='mm', decimal_places=0, value_override=7.654321)
    expected = '7654'
    if kind == 'angular':
        dimension.update(kind=kind, vertex=(0., 0.), start=(2., 0.), end=(0., 2.),
                         offset=(.4, .4), value_override=76.54321, decimal_places=3)
        expected = '76,543'
    elif kind == 'level':
        dimension.update(kind=kind, offset=(.4, .2), unit='m', decimal_places=3)
        expected = '7,654'
    workspace._sheet_views[0]['dimensions'] = [dimension]
    workspace._sheet_views[0]['projection'] = dict(plane='XZ', coordinate=0.)
    original = copy.deepcopy(workspace._sheet_views)
    workspace._project_settings['preliminary_dimensions'] = True
    workspace._project_settings['preliminary_weld_marks'] = False
    paths = {mode: tmp_path/f'{mode}.pdf' for mode in ('normal', 'hidden', 'shown')}
    export_sheet_pdf(workspace, paths['normal'])
    export_sheet_pdf(workspace, paths['hidden'], preliminary=True)
    workspace._project_settings['preliminary_dimensions'] = False
    export_sheet_pdf(workspace, paths['shown'], preliminary=True)
    documents = {mode: open_pdf(path) for mode, path in paths.items()}
    assert_pdf_contains_text(documents['normal'], paths['normal'], expected)
    assert_pdf_contains_text(documents['shown'], paths['shown'], expected)
    assert expected not in documents['hidden'].getAllText(0).text()
    masked = '?'
    assert_pdf_contains_text(documents['hidden'], paths['hidden'], masked)
    assert workspace._sheet_views == original
    assert not hasattr(workspace, '_show_dimension_values')

    def red_pixels(document):
        image = document.render(0, QSize(1587, 1123)).convertToFormat(QImage.Format.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.width(), 4)
        return ((pixels[:, :, 0] > 180) & (pixels[:, :, 1] < 100) & (pixels[:, :, 2] < 100)).copy()

    normal, hidden = red_pixels(documents['normal']), red_pixels(documents['hidden'])
    assert normal.any()
    # The fixed notice intentionally overlays the drawing. Compare the original
    # dimension strokes outside its frame, where they must remain unchanged.
    from osa.ui.sheet_tables import PreliminaryNoticeLayout
    from osa.ui.project_sheet import default_project_settings
    notice = PreliminaryNoticeLayout(default_project_settings(), 175., workspace.font())
    factor = 96 / 25.4
    left = int((workspace._settings.get('margin_left_mm', 25.) + 10) * factor) - 2
    top = int((workspace._settings.get('margin_top_mm', 10.) + 10) * factor) - 2
    normal[top:top + math.ceil(notice.height_mm * factor) + 4,
           left:left + math.ceil(notice.width_mm * factor) + 4] = False
    assert normal.any()
    assert hidden[normal].all(), 'Dimension lines and symbols must remain unchanged'


@pytest.mark.parametrize('preliminary', [False, True])
def test_export_dialog_saves_pdf_and_remembers_selected_folder(sheet, tmp_path, monkeypatch, preliminary):
    from types import SimpleNamespace
    import osa.ui.main_window as module
    _app, _window, workspace = sheet
    settings = QSettings(str(tmp_path/'settings.ini'), QSettings.Format.IniFormat)
    selected = tmp_path/'projeto'
    errors, messages = [], []
    fake = SimpleNamespace(project_sheet_workspace=workspace, current_path=tmp_path/'model.osa',
                           _program_settings=settings, show_error=errors.append)
    monkeypatch.setattr(module.QFileDialog, 'getSaveFileName', lambda *args: (str(selected), ''))
    monkeypatch.setattr(module, 'DetailingExportSuccessDialog',
                        lambda _parent, message: SimpleNamespace(exec=lambda: messages.append(message)))
    module.MainWindow.export_project_pdf(fake, preliminary=preliminary)
    assert not errors and messages == ['Arquivo PDF exportado com sucesso']
    assert selected.with_suffix('.pdf').exists()
    document = open_pdf(selected.with_suffix('.pdf'))
    if preliminary:
        assert '2000' not in document.getAllText(0).text()
    else:
        assert_pdf_contains_text(document, selected.with_suffix('.pdf'), '2000')
    assert settings.value('detailing/pdfDirectory') == str(tmp_path)
    monkeypatch.setattr(module.QFileDialog, 'getSaveFileName', lambda *args: ('', ''))
    module.MainWindow.export_project_pdf(fake, preliminary=preliminary)
    assert len(messages) == 1


def test_preliminary_settings_save_and_reopen(sheet):
    from osa.ui.dialogs import ProjectSheetSettingsDialog
    from PySide6.QtWidgets import QListWidget
    _app, _window, workspace = sheet
    dialog = ProjectSheetSettingsDialog(workspace._sheet_name, workspace._settings,
                                        workspace._project_settings, 1)
    navigation = dialog.findChild(QListWidget)
    assert 'Preliminar' in [navigation.item(i).text() for i in range(navigation.count())]
    assert dialog.preliminary_dimensions_check.isChecked()
    assert dialog.preliminary_element_identifiers_check.isChecked()
    assert dialog.preliminary_weld_marks_check.isChecked()
    assert all(checkbox.isChecked() for checkbox in dialog.preliminary_table_checks.values())
    dialog.preliminary_table_checks['accessories'].setChecked(False)
    dialog.preliminary_weld_marks_check.setChecked(False)
    dialog.preliminary_element_identifiers_check.setChecked(False)
    dialog.preliminary_dimensions_check.setChecked(True)
    dialog._save()
    reopened = ProjectSheetSettingsDialog(workspace._sheet_name, workspace._settings,
                                          dialog.result_project_settings, 1)
    assert reopened.preliminary_dimensions_check.isChecked()
    assert not reopened.preliminary_element_identifiers_check.isChecked()
    assert not reopened.preliminary_weld_marks_check.isChecked()
    assert not reopened.preliminary_table_checks['accessories'].isChecked()
    assert reopened.preliminary_table_checks['steel_profiles'].isChecked()
    reopened.preliminary_dimensions_check.setChecked(False)
    reopened._save()
    assert not reopened.result_project_settings['preliminary_dimensions']


@pytest.mark.parametrize('layout', ['plain', 'legacy', 'runs', 'wrapped', 'unwrapped'])
def test_preliminary_masks_element_identifiers_in_all_text_layouts(sheet, tmp_path, layout):
    _app, _window, workspace = sheet
    identifier = dict(text='W 360 x 32,9', projected_point=(2.3, .3))
    if layout == 'legacy':
        identifier['text_lines'] = ['W 360 x 32,9']
    if layout in {'runs', 'wrapped', 'unwrapped'}:
        identifier['text_runs'] = [[dict(text='W 360 x 32,9', role='section')]]
    if layout in {'wrapped', 'unwrapped'}:
        identifier['width_mm'] = 80.
    if layout == 'unwrapped':
        identifier['unwrapped_text'] = 'W 360 x 32,9'
    workspace._sheet_views[0]['identifications'] = [identifier]
    original = copy.deepcopy(workspace._sheet_views)
    for preliminary, hide in ((False, True), (True, False), (True, True)):
        workspace._project_settings['preliminary_element_identifiers'] = hide
        # Dimension visibility is independent of identifier visibility.
        workspace._project_settings['preliminary_dimensions'] = False
        path = tmp_path/f'{preliminary}-{hide}.pdf'
        export_sheet_pdf(workspace, path, preliminary=preliminary)
        document = open_pdf(path)
        if preliminary and hide:
            assert_pdf_contains_text(document, path, 'W ? x ?', '2000')
            text = document.getAllText(0).text()
            assert '360' not in text and '32,9' not in text
        else:
            assert_pdf_contains_text(document, path, 'W 360 x 32,9', '2000')
        assert workspace._sheet_views == original


@pytest.mark.parametrize('kind', ['fillet', 'square', 'bevel', 'v'])
def test_preliminary_weld_values_are_masked_in_pdf(sheet, tmp_path, kind):
    _app, _window, workspace = sheet
    mark = dict(DEFAULTS, kind=kind, side='both', size=8.75, length=123.5,
                pitch=234.5, root=2.75, angle=67.5, tail='SMAW E7018',
                all_around=True, field=True, point=(1.8, .25), offset_mm=(22., -18.))
    workspace._sheet_views[0]['weld_marks'] = [mark]
    original = copy.deepcopy(workspace._sheet_views)
    for preliminary, hide in ((False, True), (True, False), (True, True)):
        workspace._project_settings['preliminary_weld_marks'] = hide
        path = tmp_path/f'weld-{preliminary}-{hide}.pdf'
        export_sheet_pdf(workspace, path, preliminary=preliminary)
        document = open_pdf(path)
        if preliminary and hide:
            assert_pdf_contains_text(document, path, '?', 'SMAW E?')
            text = document.getAllText(0).text()
            for numeric in ('8,75', '123,5', '234,5', '2,75', '67,5', '7018'):
                assert numeric not in text
            if kind == 'fillet':
                assert_pdf_contains_text(document, path, '?-?')
            elif kind in {'bevel', 'v'}:
                assert_pdf_contains_text(document, path, '?°')
        else:
            assert_pdf_contains_text(document, path, '8,75', '123,5', 'SMAW E7018')
        assert workspace._sheet_views == original


def test_pdf_is_independent_of_zoom_pan_selection_and_preview(sheet, tmp_path):
    _app, _window, workspace = sheet
    first = tmp_path/'first.pdf'
    export_sheet_pdf(workspace, first)
    workspace._zoom_factor = .45
    workspace._pan_offset = QPointF(-350, 270)
    workspace._selected_view_index = 0
    workspace._selected_sheet_text = (-1, 0)
    workspace._selected_identification_indices = {0}
    workspace._annotation_mode = 'line'
    workspace._line_start_context = (None, (.3, .3))
    workspace._line_preview_endpoint = (.7, .7)
    second = tmp_path/'second.pdf'
    export_sheet_pdf(workspace, second)
    first_doc, second_doc = open_pdf(first), open_pdf(second)
    assert first_doc.render(0, QSize(1200, 850)) == second_doc.render(0, QSize(1200, 850))


@pytest.mark.parametrize("denominator", [10., 100.])
def test_pdf_model_strokes_are_half_point_and_annotations_three_quarter_point(sheet, tmp_path, denominator):
    import re
    import zlib

    _app, _window, workspace = sheet
    workspace._sheet_views[0]["scale_denominator"] = denominator
    path = tmp_path / "stroke-widths.pdf"
    export_sheet_pdf(workspace, path)
    contents = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", path.read_bytes(), re.DOTALL):
        try:
            data = zlib.decompress(match[1])
        except zlib.error:
            continue
        if b" SCN" in data and b" w" in data:
            contents.append(data)
    assert contents
    # The PDF maps 96 dpi drawing coordinates to 72 pt/inch (factor 0.75).
    assert any(re.search(rb"0\.750+ 0 0 -0\.750+ .*? cm", data) for data in contents)
    widths_pt = {round(float(value) * .75, 6) for data in contents
                 for value in re.findall(rb"([0-9]+(?:\.[0-9]+)?)\s+w\b", data)}
    assert widths_pt == {.5, .75}
    assert not hasattr(workspace, "_pdf_model_line_width")


@pytest.mark.parametrize('wrapped', [False, True])
@pytest.mark.parametrize('identity', ['V12', 'Viga do galpão 25'])
def test_preliminary_preserves_element_names_and_identities(sheet, tmp_path, wrapped, identity):
    _app, _window, workspace = sheet
    identifier = dict(kind='bar', element='V12', text=f'{identity} W 360 x 32,9',
                      projected_point=(2.3, .3), text_runs=[[
                          dict(text=identity, role='element'),
                          dict(text=' W 360 x 32,9', role='section'),
                      ]])
    if wrapped:
        identifier['width_mm'] = 100.
    workspace._sheet_views[0]['identifications'] = [identifier]
    path = tmp_path/'identity.pdf'
    export_sheet_pdf(workspace, path, preliminary=True)
    document = open_pdf(path)
    assert_pdf_contains_text(document, path, identity, 'W ? x ?')
    text = document.getAllText(0).text()
    assert '360' not in text and '32,9' not in text


@pytest.mark.parametrize('kind', ['steel_profiles', 'steel_plates', 'accessories'])
def test_preliminary_tables_mask_cells_and_preserve_global_weight(sheet, tmp_path, kind):
    _app, _window, workspace = sheet
    workspace._sheet_views = ()
    workspace._settings['tables'] = [dict(kind=kind, position=(.05, .05))]
    workspace._sheet_texts = []
    rows = [dict(profile='W 360 x 32,9', plate='CH 237 x 6,35', material='ASTM A572 Gr 50',
                 family='Barra Retangular', geometry=(('b', 100.), ('h', 200.)),
                 linear_mass=32.91, length=8.73, total_mass=287.32),
            dict(profile='HP 310 x 79', plate='CH 219 x 8,75', material='ASTM A36',
                 family='Barra Retangular', geometry=(('b', 80.), ('h', 160.)),
                 linear_mass=79.13, length=7.62, total_mass=602.97)]
    if kind == 'accessories':
        rows = [dict(name='Barra Redonda Ø 17,25 x 345,67 Aço Especial X', quantity=123,
                     materials=('Aço Especial X',)),
                dict(name='Porca Sextavada Ø 17,25', quantity=321),
                dict(name='Arruela Lisa Ø 17,25 SAE1020', quantity=432),
                dict(name='F-01', quantity=567, preserve_name=True)]
        workspace.accessory_rows_provider = lambda: rows
        expected_masked = ['Barra Redonda Ø ? x ? ?', 'Porca Sextavada Ø ?', 'Arruela Lisa Ø ? ?', 'F-01']
        forbidden = ['17,25', '345,67', 'Aço Especial X', 'SAE1020', '123', '321', '432', '567']
        expected_normal = ['Barra Redonda Ø 17,25', 'Aço Especial X', '123']
    else:
        if kind == 'steel_profiles':
            workspace.steel_profile_rows_provider = lambda: rows
            expected_masked = ['W ? x ?', 'HP ? x ?']
            forbidden = ['360', '32,9', '310', '79']
            expected_normal = ['W 360 x 32,9']
        else:
            workspace.steel_plate_rows_provider = lambda: rows
            expected_masked = ['CH ? x ?']
            forbidden = ['237', '6,35', '219', '8,75']
            expected_normal = ['CH 237 x 6,35']
        expected_masked += ['PESO GLOBAL', '890,29']
        forbidden += ['ASTM', '32,91', '8,73', '287,32', '79,13', '7,62', '602,97']
        expected_normal += ['ASTM A572 Gr 50', '32,91', '8,73', '287,32', '890,29']
    original = copy.deepcopy(rows)
    for preliminary, hide in ((False, True), (True, False), (True, True)):
        workspace._project_settings[f'preliminary_{kind}'] = hide
        path = tmp_path/f'table-{preliminary}-{hide}.pdf'
        export_sheet_pdf(workspace, path, preliminary=preliminary)
        document = open_pdf(path)
        if preliminary and hide:
            assert_pdf_contains_text(document, path, *expected_masked)
            text = document.getAllText(0).text()
            for value in forbidden:
                assert value not in text
        else:
            assert_pdf_contains_text(document, path, *expected_normal)
        assert rows == original


def test_preliminary_notice_is_automatic_and_lists_only_enabled_options(sheet, tmp_path):
    _app, _window, workspace = sheet
    original = copy.deepcopy(workspace._settings)
    workspace._project_settings.update(preliminary_dimensions=True,
        preliminary_element_identifiers=False, preliminary_weld_marks=False,
        preliminary_steel_profiles=False, preliminary_steel_plates=False, preliminary_accessories=False)
    normal, preliminary = tmp_path/'regular.pdf', tmp_path/'preliminary.pdf'
    export_sheet_pdf(workspace, normal)
    export_sheet_pdf(workspace, preliminary, preliminary=True)
    assert 'Projeto preliminar' not in open_pdf(normal).getAllText(0).text()
    document = open_pdf(preliminary)
    assert_pdf_contains_text(document, preliminary, 'Projeto preliminar', 'versão final do projeto',
                             'Nesta emissão, estão ocultados: valores das cotas.')
    text = document.getAllText(0).text()
    assert 'dimensões das seções dos elementos' not in text
    assert 'valores das marcas de solda' not in text
    assert 'dimensões, materiais e quantidades da lista de acessórios' not in text
    assert workspace._settings == original


def test_preliminary_notice_uses_four_mm_type_and_enabled_defaults(sheet):
    from osa.ui.preliminary import PRELIMINARY_HIDDEN_INFORMATION
    from osa.ui.project_sheet import default_project_settings
    from osa.ui.sheet_tables import PreliminaryNoticeLayout
    _app, _window, workspace = sheet
    settings = default_project_settings()
    notice = PreliminaryNoticeLayout(settings, 175., workspace.font())
    for document in (notice._title, notice._body):
        assert document.defaultFont().pointSizeF() * 25.4 / 72 == pytest.approx(4.)
        assert document.size().width() <= (175. - 8.) * notice._units + .01
    for key, description in PRELIMINARY_HIDDEN_INFORMATION:
        assert settings[f'preliminary_{key}'] is True
        assert description in notice._body.toPlainText()


@pytest.mark.parametrize('scale', [96 / 25.4, 300 / 25.4])
def test_preliminary_notice_has_fixed_offset_even_on_occupied_sheet(sheet, monkeypatch, scale):
    import osa.ui.project_sheet_pdf as module
    _app, _window, workspace = sheet
    area = QRectF(25 * scale, 10 * scale, 385 * scale, 277 * scale)
    workspace._drawing_area = area
    workspace._view_hit_rects = {0: QRectF(area)}
    workspace._sheet_table_hit_rects = {0: QRectF(area)}
    captured = []
    monkeypatch.setattr(module.PreliminaryNoticeLayout, 'draw',
                        lambda self, painter, origin, factor: captured.append((origin, factor, self.width_mm)))
    module._draw_preliminary_notice(workspace, None, scale)
    origin, factor, width = captured[0]
    assert origin.x() == pytest.approx(35 * scale)
    assert origin.y() == pytest.approx(20 * scale)
    assert factor == scale and width == 175.


def test_preliminary_notice_background_is_translucent_white(sheet):
    from osa.ui.sheet_tables import PreliminaryNoticeLayout
    _app, _window, workspace = sheet
    image = QImage(800, 400, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    notice = PreliminaryNoticeLayout(workspace._project_settings, 175., workspace.font())
    notice.draw(painter, QPointF(10, 10), 3.)
    painter.end()
    # Inside the frame padding, away from text and border: the black drawing
    # remains visible beneath the white fill, while the outside is untouched.
    color = image.pixelColor(16, 40)
    assert color.red() == color.green() == color.blue()
    assert 180 < color.red() < 255
    assert image.pixelColor(0, 0).red() == 0
