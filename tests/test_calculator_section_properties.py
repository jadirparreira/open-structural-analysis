import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from osa.domain import StructuralModel
from osa.memorial_data import calculation_memory
from osa.ui.calculator_section_properties import CalculatorSectionProperties


def test_section_properties_match_memorial_and_use_read_only_unit_boxes():
    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'W Laminado')
    member = model.update_member_profile('B1', 'W 150 × 13,0', {
        'd': 148, 'bf': 100, 'tw': 4.3, 'tf': 4.9, 'r': 10.1,
    })
    panel = CalculatorSectionProperties()
    panel.configure_for(member)
    panel.resize(800, 450)
    panel.show()
    app.processEvents()
    memory = calculation_memory(model, ('B1',))['geometric_parameters']
    for field, key in {'d': 'd_mm', 'area': 'Ag_cm2', 'Iy': 'Iy_cm4', 'Wy': 'Wy_cm3', 'It': 'It_cm4'}.items():
        displayed = float(panel.fields[field].text().replace(',', '.'))
        assert displayed == pytest.approx(memory[key], abs=0.0005)
    assert panel.fields['d_prime'].text() == '118'
    assert float(panel.fields['mass'].text().replace(',', '.')) > 0
    assert not {'Ly', 'Lz', 'Lt', 'Lb'}.intersection(panel.fields)
    assert panel.grid.count() == 19
    assert panel.grid.itemAtPosition(4, 2) is not None
    assert panel.grid.itemAtPosition(4, 3) is None
    for key, field in panel.fields.items():
        assert field.isReadOnly()
        assert not field.toolTip()
        assert not panel.boxes[key].toolTip()
        assert panel.labels[key].toolTip()
        assert panel.labels[key].property("paletteTooltipPlacement") == "above"
        assert panel.boxes[key].x() > panel.labels[key].x() + panel.labels[key].width()
        assert all(not label.toolTip() for label in panel.boxes[key].findChildren(QLabel))
    panel.configure_for(None)
    assert all(field.text() == '—' for field in panel.fields.values())
    panel.deleteLater()
    app.processEvents()


def test_calculator_section_and_profile_selectors_update_the_whole_group():
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.sections['Aço'] = ['W Laminado', 'L Laminado']
    model.material_types['Aço de teste'] = 'Aço'
    for index in range(3):
        model.add_node(f'N{index}', index * 3, 0, 0)
    for index in range(1, 3):
        name = f'B{index}'
        model.add_bar(name, f'N{index - 1}', f'N{index}')
        model.update_bar_material(name, 'Aço de teste', model.bars[name].material_values)
        model.update_bar_section(name, 'W Laminado')
    model.group_verification_elements(('B1', 'B2'))
    calculator = VerificationCalculator(model)
    calculator.refresh()
    panel = calculator.section_properties
    assert [panel.section_selector.itemText(i) for i in range(panel.section_selector.count())] == [
        'W Laminado', 'L Laminado',
    ]
    profile = SECTION_PROFILE_OPTIONS['W Laminado'][0]
    panel.profile_selector.setCurrentText(profile)
    assert all(member.profile == profile for member in model.bars.values())
    assert calculator.profile_preview.shape is not None
    assert panel.fields['area'].text() != '—'
    panel.section_selector.setCurrentText('L Laminado')
    assert all(member.section == 'L Laminado' and not member.profile for member in model.bars.values())
    assert panel.profile_selector.count() == len(SECTION_PROFILE_OPTIONS['L Laminado'])
    assert panel.profile_selector.currentIndex() == -1
    profile = SECTION_PROFILE_OPTIONS['L Laminado'][0]
    panel.profile_selector.setCurrentText(profile)
    assert all(member.profile == profile for member in model.bars.values())
    assert all(set(member.geometry_dict()) == {'b', 't'} for member in model.bars.values())
    assert 'b' in panel.fields and 't' in panel.fields
    assert calculator.member_list.count() == 1
    calculator.deleteLater()
    app.processEvents()
