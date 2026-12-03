import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMainWindow

from osa.ui.loading_indicator import LoadingIndicator
from osa.ui.main_window import MainWindow


class LoadingWindow(QMainWindow):
    _create_memorial_loading_overlay = MainWindow._create_memorial_loading_overlay
    _resize_memorial_loading_overlay = MainWindow._resize_memorial_loading_overlay
    _structure_report_preview_stage = MainWindow._structure_report_preview_stage


def test_loading_messages_fit_after_each_progress_update(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = LoadingWindow()
    window.setGeometry(100, 100, 1000, 700)
    window._create_memorial_loading_overlay()
    overlay = window._memorial_loading_overlay
    overlay.show()
    app.processEvents()
    description = window._memorial_loading_description
    title = window._memorial_loading_title
    indicator = overlay.findChild(LoadingIndicator)
    heights = []
    for index, message in enumerate((
        'Gerando geometria',
        'Gerando Wood-Armer X superior (Mwx,sup) de placas: Último',
        'Gerando Wood-Armer X superior (Mwx,sup) de placas: combinação última com vento e ações variáveis no pavimento superior',
        'Gerando resultados\nCombinação última\nVista do pavimento superior\nPlacas e barras do modelo',
        'Finalizando',
    )):
        window._structure_report_preview_stage(message)
        app.processEvents()
        assert description.height() >= description.heightForWidth(description.width())
        assert title.height() >= title.heightForWidth(title.width())
        assert title.geometry().bottom() < description.geometry().top()
        assert description.geometry().bottom() < indicator.geometry().top()
        assert overlay.rect().contains(indicator.geometry())
        assert description.textFormat() == Qt.TextFormat.PlainText
        assert (overlay.geometry().center() - window.geometry().center()).manhattanLength() <= 2
        assert overlay.width() == 400
        heights.append(overlay.height())
        overlay.grab().save(str(tmp_path / f'message-{index}.png'))
    assert heights[2] > heights[0]
    assert heights[-1] == heights[0]
    overlay.hide()
    window.close()
