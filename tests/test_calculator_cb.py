import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from osa.domain import AnalysisResult, StructuralModel
from osa.ui.calculator_cb_dialog import CalculatorCbDialog, _Equation, _MomentDiagram
from osa.ui.calculator_design_parameters import CalculatorComplementaryParameters
from osa.verification.cb_display import calculator_cb


def _model():
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 4, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'W Laminado')
    model.update_member_profile('B1', 'W', {'d': 200, 'bf': 100, 'tw': 5, 'tf': 8})
    model.analysis_results = [AnalysisResult(model.revision, 'ELU 1', member_results={'B1': {
        'samples': [{'x': x, 'moment_y': m} for x, m in ((0, 0), (1, 5), (2, 10), (3, 5), (4, 0))],
    }})]
    model.verification_results['bar:B1'] = {'checks': {'flexion_y': {
        'status': 'checked', 'utilization': 0.8, 'critical_combination': 'ELU 1',
    }}}
    return model


def test_cb_calculates_governing_combination_and_displays_diagram():
    app = QApplication.instance() or QApplication([])
    model = _model()
    data = calculator_cb(model, ('B1',))
    assert data['value'] == pytest.approx(12.5 / 9.5)
    assert data['combination'] == 'ELU 1'
    assert data['nodes'] == [(0.0, 'N1'), (4.0, 'N2')]
    assert (data['ma'], data['mb'], data['mc']) == (5, 10, 5)
    # Results use the solver convention; the diagram uses the application's
    # sign convention, opposite to the raw moment values.
    assert data['diagram'] == [(0, 0), (1, -5), (2, -10), (3, -5), (4, 0)]
    panel = CalculatorComplementaryParameters(model)
    panel.configure_for(('B1',))
    assert panel.fields['Cb'].text() == '1,316'
    dialog = CalculatorCbDialog(panel._cb_data)
    dialog.show()
    app.processEvents()
    assert dialog.windowTitle() == 'Cálculo de Cb'
    equations = [dialog.findChild(_Equation, f'cbEquation{index}') for index in range(1, 4)]
    assert all(equation is not None and equation._renderer.isValid() for equation in equations)
    assert r'\dfrac' in equations[0].latex and r'\dfrac' in equations[1].latex
    assert equations[2].latex == r'C_b = 1{,}316'
    dialog.close()
    panel.deleteLater()
    app.processEvents()


def test_cb_unavailable_for_missing_verification_and_manual_unlocated_length():
    model = _model()
    model.verification_results.clear()
    assert 'Verifique o perfil' in calculator_cb(model, ('B1',))['reason']
    model = _model()
    model.update_bar_calculation_property('B1', 'Lb', 2)
    assert 'definido manualmente' in calculator_cb(model, ('B1',))['reason']


def test_cb_unavailable_for_t_section():
    model = _model()
    model.update_bar_section('B1', 'T Laminado')
    assert 'não está implementada' in calculator_cb(model, ('B1',))['reason']


def test_unavailable_cb_dialog_uses_standard_style_and_shows_wrapped_message():
    app = QApplication.instance() or QApplication([])
    message = 'A expressão informativa ainda não está implementada para a flexão governante em Z. ' * 3
    dialog = CalculatorCbDialog({'reason': message})
    dialog.show()
    app.processEvents()
    label = dialog.findChild(QLabel, 'dialogMessage')
    button = dialog.findChild(QPushButton, 'secondaryButton')
    assert label.text() == message
    assert label.height() >= label.heightForWidth(label.width())
    assert label.mapTo(dialog, label.rect().bottomLeft()).y() < button.mapTo(dialog, button.rect().topLeft()).y()
    assert not button.autoDefault()
    dialog.close()
    app.processEvents()


def test_diagram_marks_quarters_and_only_nonzero_endpoints():
    app = QApplication.instance() or QApplication([])
    diagram = _MomentDiagram([(0, 0), (1, -4), (2, 2), (3, 4), (4, 3)])
    assert diagram._marked_ordinates() == [(1, -4), (2, 2), (3, 4), (4, 3)]
    diagram = _MomentDiagram([(0, 2), (2, -2), (4, 0)])
    assert diagram._marked_ordinates() == [(0, 2), (1, 0), (2, -2), (3, -1)]
    assert diagram._quarter_points() == [(1, 0), (2, -2), (3, -1)]
    diagram.deleteLater()
    app.processEvents()
