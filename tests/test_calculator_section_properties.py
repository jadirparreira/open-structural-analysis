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


@pytest.mark.parametrize(
    "mirrored, expected_y",
    ((False, -13.68536), (True, 13.97831)),
)
def test_formed_angle_shear_center_matches_the_drawn_section_coordinates(mirrored, expected_y):
    from osa.ui.verification_calculator import ProfileSectionPreview

    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B167", "N1", "N2")
    model.update_bar_section("B167", "L Formado")
    model.update_member_profile("B167", "L Formado 50 x 50 x 3.00", {
        "d": 50.0, "bf": 50.0, "t": 3.0,
    })
    model.update_member_section_mirrored("B167", mirrored)

    shear_center = ProfileSectionPreview._shear_center_position(model.bars["B167"])

    assert shear_center == pytest.approx((expected_y, 13.68536), abs=1e-4)


@pytest.mark.parametrize(
    "family, geometry",
    (
        ("Z Formado", {"d": 100.0, "bf": 50.0, "t": 2.0}),
        ("Z90 Formado", {"d": 100.0, "bf": 50.0, "c": 15.0, "t": 2.0}),
    ),
)
def test_point_symmetric_formed_z_profiles_hide_the_coincident_ct_marker(family, geometry):
    from osa.ui.verification_calculator import ProfileSectionPreview

    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_bar_section("B1", family)
    model.update_member_profile("B1", family, geometry)

    assert ProfileSectionPreview._shear_center_position(model.bars["B1"]) is None


@pytest.mark.parametrize("mirrored", (False, True))
def test_formed_hat_shear_center_matches_the_drawn_section_coordinates(mirrored):
    from osa.sections import section_shape
    from osa.ui.verification_calculator import ProfileSectionPreview

    model = StructuralModel()
    model.add_node("N1", 0, 0, 0)
    model.add_node("N2", 1, 0, 0)
    model.add_bar("B1", "N1", "N2")
    model.update_bar_section("B1", "Cartola Formado")
    model.update_member_profile("B1", "Cartola Formado", {
        "d": 100.0, "bf": 80.0, "c": 15.0, "t": 2.0,
    })
    model.update_member_section_mirrored("B1", mirrored)

    shear_center = ProfileSectionPreview._shear_center_position(model.bars["B1"])
    shape = section_shape("Cartola Formado", {
        "d": 100.0, "bf": 80.0, "c": 15.0, "t": 2.0,
    }, mirror_z=mirrored)

    assert shear_center == pytest.approx((0.0, 87.42545), abs=1e-4)
    assert shape.centroid[1] > 0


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


def test_profile_changes_reuse_fields_and_catalog_models():
    from PySide6.QtTest import QSignalSpy

    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'W Laminado')
    calculator = VerificationCalculator(model)
    calculator.refresh()
    panel = calculator.section_properties
    profiles = SECTION_PROFILE_OPTIONS['W Laminado']
    panel.profile_selector.setCurrentText(profiles[0])
    fields = dict(panel.fields)
    first_depth = panel.fields['d'].text()
    resets = QSignalSpy(panel.profile_selector.model().modelReset)
    removals = QSignalSpy(panel.profile_selector.model().rowsRemoved)
    for profile in profiles[1:10]:
        panel.profile_selector.setCurrentText(profile)
        assert model.bars['B1'].profile == profile
        assert all(panel.fields[key] is field for key, field in fields.items())
    assert panel.fields['d'].text() != first_depth
    assert resets.count() == removals.count() == 0
    calculator.deleteLater()
    app.processEvents()


def test_clicking_element_row_updates_section_preview():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    for i in range(3):
        model.add_node(f'N{i}', i * 3, 0, 0)
    for i, depth in ((1, 150), (2, 300)):
        model.add_bar(f'B{i}', f'N{i-1}', f'N{i}')
        model.update_bar_section(f'B{i}', 'W Laminado')
        model.update_member_profile(f'B{i}', f'P{i}', {'d': depth, 'bf': 100, 'tw': 5, 'tf': 8})
    calculator = VerificationCalculator(model)
    calculator.resize(1000, 800)
    calculator.show()
    app.processEvents()
    first_bounds = calculator.profile_preview.shape.bounds
    item = calculator.member_list.item(1)
    row = calculator.member_list.itemWidget(item)
    QTest.mouseClick(calculator.member_list.viewport(), Qt.MouseButton.LeftButton,
                     pos=calculator.member_list.visualItemRect(item).center())
    app.processEvents()
    assert row.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert calculator.member_list.currentItem() is item
    assert calculator.profile_preview.shape.bounds != first_bounds
    assert calculator.section_properties.fields['d'].text() == '300'
    calculator.deleteLater()
    app.processEvents()


def test_unselected_profile_shows_example_without_assigning_properties():
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'W Laminado')
    original = model.bars['B1']
    revision = model.revision
    calculator = VerificationCalculator(model)
    calculator.refresh()
    assert calculator.profile_preview.shape is not None
    assert calculator.section_properties.profile_selector.currentIndex() == -1
    assert calculator.section_properties.fields['d'].text() == '—'
    assert model.bars['B1'] == original and model.revision == revision
    calculator.section_properties.profile_selector.setCurrentText(SECTION_PROFILE_OPTIONS['W Laminado'][1])
    assert model.bars['B1'].profile == SECTION_PROFILE_OPTIONS['W Laminado'][1]
    assert calculator.section_properties.fields['d'].text() != '—'
    calculator.deleteLater()
    app.processEvents()


def test_i_section_keeps_dimensions_visible_before_profile_selection():
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'I Laminado')
    calculator = VerificationCalculator(model)
    calculator.refresh()
    panel = calculator.section_properties
    assert panel.profile_selector.currentIndex() == -1
    assert all(panel.fields[key].text() == '—' for key in ('d', 'bf', 'tw', 'tf', 'd_prime', 'r'))
    assert not model.bars['B1'].profile and not model.bars['B1'].geometry_dict()
    panel.profile_selector.setCurrentText(SECTION_PROFILE_OPTIONS['I Laminado'][0])
    assert all(panel.fields[key].text() != '—' for key in ('d', 'bf', 'tw', 'tf'))
    assert panel.fields['r'].text() == '6,6'
    assert panel.fields['d_prime'].text() == '49,8'
    assert 'estimada' in panel.labels['d_prime'].toolTip()
    assert 'sem valor informado' in panel.labels['r'].toolTip()
    calculator.deleteLater()
    app.processEvents()


def test_l_section_selection_does_not_warn_before_profile_is_selected(caplog):
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.sections['Aço'] = ['W Laminado', 'L Laminado']
    model.material_types['Aço de teste'] = 'Aço'
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_material('B1', 'Aço de teste', model.bars['B1'].material_values)
    model.update_bar_section('B1', 'W Laminado')
    calculator = VerificationCalculator(model)
    calculator.refresh()
    caplog.clear()
    calculator.section_properties.section_selector.setCurrentText('L Laminado')
    assert not model.bars['B1'].geometry_dict()
    assert 'Geometria L inválida' not in caplog.text
    calculator.section_properties.profile_selector.setCurrentText(SECTION_PROFILE_OPTIONS['L Laminado'][0])
    assert calculator.section_properties.fields['area'].text() != '—'
    assert 'Geometria L inválida' not in caplog.text
    calculator.deleteLater()
    app.processEvents()


def test_invalid_l_geometry_still_emits_warning(caplog):
    from osa.memorial_data import member_section_properties

    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'L Laminado')
    member = model.update_member_profile('B1', 'inválido', {'b': 5, 't': 10})
    assert member_section_properties(member) == {}
    assert 'Geometria L inválida' in caplog.text


def test_u_section_keeps_dimensions_visible_before_profile_selection():
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', 'U Laminado')
    calculator = VerificationCalculator(model)
    calculator.refresh()
    panel = calculator.section_properties
    dimensions = ('d', 'bf', 'tw', 'tf', 'r', 'h')
    assert panel.profile_selector.currentIndex() == -1
    assert all(panel.fields[key].text() == '—' for key in dimensions)
    assert not model.bars['B1'].profile and not model.bars['B1'].geometry_dict()
    fields = dict(panel.fields)
    panel.profile_selector.setCurrentText(SECTION_PROFILE_OPTIONS['U Laminado'][0])
    assert all(panel.fields[key].text() != '—' for key in dimensions)
    assert all(panel.fields[key] is field for key, field in fields.items())
    calculator.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(('family', 'dimensions'), [
    ('L Laminado', ('b', 't')),
    ('T Laminado', ('d', 'bf', 'tw', 'tf')),
])
def test_l_and_t_dimensions_remain_visible_without_profile(family, dimensions):
    from osa.ui.common import SECTION_PROFILE_OPTIONS
    from osa.ui.verification_calculator import VerificationCalculator

    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 3, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', family)
    calculator = VerificationCalculator(model)
    calculator.refresh()
    panel = calculator.section_properties
    assert panel.profile_selector.currentIndex() == -1
    assert all(panel.fields[key].text() == '—' for key in dimensions)
    assert 'Cw' not in panel.fields
    assert not model.bars['B1'].profile and not model.bars['B1'].geometry_dict()
    fields = dict(panel.fields)
    panel.profile_selector.setCurrentText(SECTION_PROFILE_OPTIONS[family][0])
    assert all(panel.fields[key].text() != '—' for key in dimensions)
    assert 'Cw' not in panel.fields
    assert all(panel.fields[key] is field for key, field in fields.items())
    calculator.deleteLater()
    app.processEvents()


@pytest.mark.parametrize(('family', 'geometry'), [
    ('Tubular Circular', {'D': 100, 't': 4}),
    ('Tubular Quadrado', {'b': 100, 't': 4}),
    ('Tubular Retangular', {'b': 80, 'h': 120, 't': 4}),
    ('Barra Circular', {'d': 30}),
    ('Barra Quadrada', {'b': 30}),
    ('Barra Retangular', {'b': 20, 'h': 40}),
    ('U Formado', {'d': 100, 'bf': 50, 't': 2}),
    ('C Formado', {'d': 100, 'bf': 50, 'c': 10, 't': 2}),
    ('Z Formado', {'d': 100, 'bf': 50, 't': 2}),
    ('Z90 Formado', {'d': 100, 'bf': 50, 'c': 10, 't': 2}),
    ('L Formado', {'d': 50, 'bf': 50, 't': 2}),
    ('Cartola Formado', {'d': 100, 'bf': 60, 'c': 10, 't': 2}),
])
def test_nonrolled_section_fields_are_filled_for_valid_geometry(family, geometry):
    app = QApplication.instance() or QApplication([])
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 2, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.update_bar_section('B1', family)
    member = model.update_member_profile('B1', family, geometry)
    panel = CalculatorSectionProperties(model=model)
    panel.configure_for(member)
    assert {name for name, field in panel.fields.items() if field.text() == '—'} == set()
    assert panel.labels['rt'].text() == 'r<sub>0</sub>'
    panel.deleteLater()
    app.processEvents()
