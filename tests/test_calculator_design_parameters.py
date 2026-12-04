import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from osa.domain import StructuralModel
from osa.ui.calculator_design_parameters import CalculatorComplementaryParameters, CalculatorMaterial
from osa.ui.verification_calculator import VerificationCalculator


def _model():
    model = StructuralModel()
    model.materials.update({
        'Aço A': (200e6, 77e6, .3, 78.5, 250000, 400000),
        'Aço B': (200e6, 77e6, .3, 78.5, 345000, 450000),
        'Concreto': (30e6, 12e6, .2, 25),
        'Madeira': (10e6, 4e6, .3, 7),
    })
    model.material_types.update({'Aço A': 'Aço', 'Aço B': 'Aço', 'Concreto': 'Concreto', 'Madeira': 'Madeira'})
    for i in range(6):
        model.add_node(f'N{i}', i, 0, 0)
    for i, (name, material, family) in enumerate((
        ('S1', 'Aço A', 'W Laminado'), ('S2', 'Aço A', 'W Laminado'),
        ('C1', 'Concreto', 'Retangular'), ('M1', 'Madeira', 'Barra Retangular'),
        ('T1', 'Aço A', 'Tubular Retangular'),
    )):
        model.add_bar(name, f'N{i}', f'N{i+1}')
        model.update_bar_section(name, family)
        model.update_bar_material(name, material, model.materials[material])
    model.group_verification_elements(('S1', 'S2'))
    return model


def test_calculator_includes_all_steel_families_and_excludes_wood_and_concrete():
    app = QApplication.instance() or QApplication([])
    calculator = VerificationCalculator(_model())
    calculator.refresh()
    assert [calculator.member_list.item(i).text() for i in range(calculator.member_list.count())] == [
        'S1, S2', 'T1',
    ]
    assert calculator.material_properties.fields['material'].text() == 'Aço A'
    assert calculator.material_properties.fields['fy'].text() == '250'
    assert calculator.material_properties.fields['fu'].text() == '400'
    assert calculator.content_scroll.widgetResizable()
    calculator.deleteLater()
    app.processEvents()


def test_complementary_and_material_values_follow_results_overrides_and_groups():
    app = QApplication.instance() or QApplication([])
    model = _model()
    cb = CalculatorComplementaryParameters(model)
    material = CalculatorMaterial(model)
    names = ('S1', 'S2')
    cb.configure_for(names)
    assert cb.fields['Cb'].text() == '1'
    model.verification_results['group:S1|S2'] = {'checks': {'flexion_y': {'parameters': {'Cb': 2.25}}}}
    cb.configure_for(names)
    assert cb.fields['Cb'].text() == '2,25'
    for name in names:
        model.update_bar_calculation_property(name, 'Cb', 1.5)
    cb.configure_for(names)
    assert cb.fields['Cb'].text() == '1,5'
    model.update_bar_material('S2', 'Aço B', model.materials['Aço B'])
    material.configure_for(names)
    assert all(field.text() == 'Variado' for field in material.fields.values())
    for panel in (cb, material):
        for name, field in panel.fields.items():
            assert field.isReadOnly() and not field.toolTip()
            assert panel.labels[name].property('paletteTooltipPlacement') == 'above'
        panel.configure_for(())
        assert all(field.text() == '—' for field in panel.fields.values())
        panel.deleteLater()
    app.processEvents()
