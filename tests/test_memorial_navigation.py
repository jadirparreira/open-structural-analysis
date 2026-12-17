import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainter, QPdfWriter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from osa.ui.palettes import MemorialTopPalette
from osa.ui.structure_report_preview import StructureReportPreview


def test_memorial_navigation_and_zoom(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "memorial.pdf"
    writer = QPdfWriter(str(path))
    painter = QPainter(writer)
    for number in range(12):
        if number:
            writer.newPage()
        painter.drawText(120, 120, str(number + 1))
    painter.end()
    window = QWidget()
    window.resize(1100, 700)
    window.open_memorial_settings = lambda: None
    preview = window.structure_report_preview = StructureReportPreview(window)
    preview.resize(window.size())
    palette = MemorialTopPalette(window)
    monkeypatch.setattr(preview, "chapter_bookmarks", lambda: [
        ("Sumário", 1, QPointF()), ("Dados", 2, QPointF()),
        ("Resultados", 6, QPointF(0, 100)), ("Conclusão", 11, QPointF(0, 720)),
    ])
    window.show()
    assert preview.load_pdf(path) is None
    QTest.qWait(150)
    assert palette.page_indicator.text() == "1 / 12"
    assert palette.chapter_selector.currentText() == "Capa"
    palette.chapter_selector.setCurrentText("Resultados")
    assert preview.reading_position()[0] == 6
    assert palette.page_indicator.text() == "7 / 12"
    preview.go_to_location(7, QPointF(0, 240))
    for level in (10, 0, 4, 9):
        palette.zoom_slider.setValue(level)
        QTest.qWait(120)
        page, offset = preview.reading_position()
        assert page == 7
        assert offset == pytest.approx(240, abs=3)
        assert palette.page_indicator.text() == "8 / 12"
        assert palette.chapter_selector.currentText() == "Resultados"
    bar = preview.scroll_area.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert palette.page_indicator.text() == "12 / 12"
    assert palette.chapter_selector.currentText() == "Conclusão"
    palette.zoom_slider.setValue(0)
    QTest.qWait(120)
    assert palette.page_indicator.text() == "12 / 12"
    assert palette.chapter_selector.currentText() == "Conclusão"
    preview.go_to_page(6)
    assert palette.chapter_selector.currentText() == "Dados"
    bar.setValue(0)
    assert palette.chapter_selector.currentText() == "Capa"
    window.close()
    window.deleteLater()
    app.processEvents()
