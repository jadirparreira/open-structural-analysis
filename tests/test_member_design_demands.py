import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel

from osa.domain import AnalysisResult, StructuralModel
from osa.services.member_design_demands import member_design_demands
from osa.ui.calculator_design_demands import CalculatorDesignDemands


def _model():
    model = StructuralModel()
    for i in range(4):
        model.add_node(f'N{i}', i, 0, 0)
    for i in range(1, 4):
        model.add_bar(f'B{i}', f'N{i-1}', f'N{i}')
    model.group_verification_elements(('B1', 'B2'))
    return model


def test_demands_envelope_stations_combinations_and_selected_members_only():
    model = _model()
    model.analysis_results = [
        AnalysisResult(model.revision, 'Combinação 1', member_results={
            'B1': {'samples': [
                {'x': 0, 'axial': 12, 'shear_y': -4, 'shear_z': 5, 'torque': -2, 'moment_y': 3, 'moment_z': -9},
                {'x': .5, 'axial': -20, 'shear_y': 18, 'shear_z': -30, 'torque': 4, 'moment_y': -25, 'moment_z': 8},
            ]},
            'B2': {'samples': [{'axial': 40, 'shear_y': -10, 'torque': -12, 'moment_y': 4, 'moment_z': 20}]},
            'B3': {'samples': [{'axial': 9999, 'shear_y': 9999, 'moment_z': 9999}]},
        }),
        AnalysisResult(model.revision, 'Combinação 2', member_results={
            'B2': {'samples': [{'axial': -60, 'shear_y': -55, 'shear_z': 12, 'torque': 5, 'moment_y': 42, 'moment_z': -70}]},
        }),
        AnalysisResult(model.revision - 1, 'Análise antiga', member_results={
            'B1': {'samples': [{'axial': 999, 'shear_y': 999, 'moment_z': 999}]},
        }),
    ]
    assert member_design_demands(model, ('B1', 'B2')) == {
        'Nc': 40, 'Nt': 60, 'Vy': 55, 'Vz': 30, 'Mx': 12, 'My': 42, 'Mz': 70,
    }
    assert member_design_demands(model, ('B1',)) == {
        'Nc': 12, 'Nt': 20, 'Vy': 18, 'Vz': 30, 'Mx': 4, 'My': 25, 'Mz': 9,
    }
    model.revision += 1
    assert all(value is None for value in member_design_demands(model, ('B1', 'B2')).values())


def test_demands_distinguish_missing_data_from_zero_and_support_endpoints():
    model = _model()
    model.analysis_results = [AnalysisResult(model.revision, 'Caso', member_results={
        'B1': {'samples': [{'axial': 0, 'shear_y': 0, 'shear_z': float('nan'), 'moment_y': float('inf')}]},
        'B2': {'start': {'torque': -3}, 'end': {'torque': 7}},
    })]
    assert member_design_demands(model, ('B1', 'B2')) == {
        'Nc': 0, 'Nt': 0, 'Vy': 0, 'Vz': None, 'Mx': 7, 'My': None, 'Mz': None,
    }
    assert all(value is None for value in member_design_demands(model, ()).values())


def test_design_demands_panel_has_four_columns_and_read_only_units():
    app = QApplication.instance() or QApplication([])
    model = _model()
    model.analysis_results = [AnalysisResult(model.revision, 'Caso', member_results={
        'B1': {'samples': [{'axial': -12.5, 'torque': -7}]},
    })]
    panel = CalculatorDesignDemands(model)
    panel.configure_for(('B1',))
    assert panel.fields['Nt'].text() == '12,5'
    assert panel.fields['Nc'].text() == '0'
    assert panel.fields['Mx'].text() == '7'
    assert panel.fields['My'].text() == '—'
    assert panel.grid.columnCount() == 4 and panel.grid.rowCount() == 2
    assert panel.grid.itemAtPosition(1, 3) is None
    for name, field in panel.fields.items():
        assert field.isReadOnly() and not field.toolTip()
        assert panel.labels[name].property('paletteTooltipPlacement') == 'above'
        unit = 'kN·m' if name.startswith('M') else 'kN'
        assert [label.text() for label in panel.boxes[name].findChildren(QLabel)] == [unit]
    panel.deleteLater()
    app.processEvents()
