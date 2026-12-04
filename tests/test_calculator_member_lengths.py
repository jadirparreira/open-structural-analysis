import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel

from osa.domain import StructuralModel
from osa.ui import calculator_member_lengths
from osa.ui.calculator_member_lengths import CalculatorMemberLengths


def _model():
    model = StructuralModel()
    for i in range(3):
        model.add_node(f'N{i}', i * 2.5, 0, 0)
    for i in range(1, 3):
        model.add_bar(f'B{i}', f'N{i - 1}', f'N{i}')
    model.group_verification_elements(('B1', 'B2'))
    return model


def test_lengths_follow_selected_group_and_manual_values():
    app = QApplication.instance() or QApplication([])
    model = _model()
    panel = CalculatorMemberLengths(model)
    panel.configure_for(('B1', 'B2'))
    assert all(field.text() == '5' for field in panel.fields.values())
    model.update_bar_calculation_property('B1', 'Ly', 3.25)
    model.update_bar_calculation_property('B2', 'Ly', 3.25)
    panel.configure_for(('B1', 'B2'))
    assert panel.fields['Ly'].text() == '3,25'
    model.update_bar_calculation_property('B2', 'Ly', 4)
    panel.configure_for(('B1', 'B2'))
    assert panel.fields['Ly'].text() == 'Variado'
    panel.configure_for(())
    assert all(field.text() == '—' for field in panel.fields.values())
    panel.deleteLater()
    app.processEvents()


def test_lengths_use_memorial_values_in_metres_with_label_only_tooltips(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(calculator_member_lengths, 'calculation_memory', lambda *_: {
        'geometric_parameters': {'Ly_cm': 125, 'Lz_cm': 250, 'Lt_cm': 150, 'Lb_cm': 350},
    })
    panel = CalculatorMemberLengths(_model())
    panel.configure_for(('B1', 'B2'))
    assert [field.text() for field in panel.fields.values()] == ['1,25', '2,5', '1,5', '3,5']
    assert panel.grid.rowCount() == 1 and panel.grid.columnCount() == 4
    for name, field in panel.fields.items():
        assert field.isReadOnly() and not field.toolTip()
        assert panel.labels[name].property('paletteTooltipPlacement') == 'above'
        assert not panel.boxes[name].toolTip()
        assert [label.text() for label in panel.boxes[name].findChildren(QLabel)] == ['m']
    panel.deleteLater()
    app.processEvents()
