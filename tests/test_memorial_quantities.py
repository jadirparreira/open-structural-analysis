from dataclasses import replace

import pytest

from osa.model import StructuralModel
from osa.reports.material_quantities import material_quantities
from osa.reports.structure_report import ReportOptions, StructureReportBuilder


@pytest.fixture
def material_model():
    model = StructuralModel()
    for name, kind, weight in (('Aço teste', 'Aço', 76.9822025),
                               ('Concreto teste', 'Concreto', 25), ('Madeira teste', 'Madeira', 6)):
        model.material_types[name] = kind
        model.materials[name] = (1, 1, 0.3, weight, 0, 0)
    for name, point in (('N1', (0, 0, 0)), ('N2', (2, 0, 0)), ('N3', (0, 1, 0)),
                        ('N4', (5, 1, 0)), ('N5', (0, 2, 0)), ('N6', (4, 2, 0))):
        model.add_node(name, *point)
    for name, start, end, material, section, b, h in (
        ('B1', 'N1', 'N2', 'Aço teste', 'Barra Retangular', 100, 200),
        ('B2', 'N3', 'N4', 'Concreto teste', 'Retangular', 200, 400),
        ('B3', 'N5', 'N6', 'Madeira teste', 'Retangular', 100, 200),
    ):
        bar = model.add_bar(name, start, end)
        model.bars[name] = replace(bar, material=material, section=section, profile=f'{b} x {h}',
                                  section_geometry=(('b', b), ('h', h)))
    model.add_plate(((0, 0, 6), (2, 0, 6), (2, 3, 6), (0, 3, 6)), material='Aço teste', thickness_mm=10)
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 4), (0, 3, 4)), material='Concreto teste', thickness_mm=100)
    model.add_plate(((0, 0, 8), (2, 0, 8), (2, 3, 8), (0, 3, 8)), material='Madeira teste', thickness_mm=50)
    return model


def test_material_quantities_use_kg_for_steel_and_m3_for_concrete_and_wood(material_model):
    items = material_quantities(material_model)
    totals = {kind: sum(item.quantity for item in items if item.kind == kind)
              for kind in ('Aço', 'Concreto', 'Madeira')}
    assert totals == pytest.approx({'Aço': 785, 'Concreto': 2.4, 'Madeira': 0.38})
    tex = StructureReportBuilder(material_model)._quantities_section()
    assert tex.index(r'\subsection{Aço}') < tex.index(r'\subsection{Concreto}') < tex.index(r'\subsection{Madeira}')
    assert 'Peso (kg)' in tex
    assert 'Comprimento e volume de concreto por perfil' in tex
    assert 'Comprimento e volume de madeira por perfil' in tex
    assert '314,00' in tex and '471,00' in tex and '2,000' in tex and '0,300' in tex
    assert [item.description for item in items[3:]] == ['R 10', 'R 100', 'R 50']
    assert 'Total geral' not in tex
    assert 'Placas' in tex and '100 x 200' in tex
    assert 'Material & Perfil & Comprimento (m) & Peso (kg)' in tex
    assert r'\cmidrule(l){2-4}' in tex
    assert tex.count(r'\textit{Subtotal}') == 6
    assert [item.area_m2 for item in items[3:]] == pytest.approx([6, 20, 6])
    assert all(item.element_type == 'bar' for item in items[:3])
    assert all(item.element_type == 'plate' for item in items[3:])
    assert [item.length_m for item in items[:3]] == [2, 5, 4]
    assert all(item.length_m is None for item in items[3:])


def test_quantities_only_show_materials_with_elements_and_preserve_missing_data(material_model):
    model = material_model
    model.bars = {'B1': replace(model.bars['B1'], section_geometry=())}
    model.plates = {'P1': model.plates['P1']}
    items = material_quantities(model)
    assert items[0].quantity is None
    assert items[1].quantity == pytest.approx(471)
    tex = StructureReportBuilder(model)._quantities_section()
    assert r'\subsection{Aço}' in tex
    assert r'\subsection{Concreto}' not in tex and r'\subsection{Madeira}' not in tex
    assert 'Total conhecido' in tex and '471,00' in tex
    assert '--' in tex
    model.bars.clear()
    model.plates.clear()
    assert 'não possui barras ou placas' in StructureReportBuilder(model)._quantities_section()


def test_verification_sections_are_unavailable_without_results_or_forward_references(material_model):
    model = material_model
    model.verification_results = {'B1': {'status': 'checked', 'utilization': 9, 'has_rejected_check': True}}
    builder = StructureReportBuilder(model)
    assert builder._ultimate_section() == ''
    assert builder._service_section() == ''
    builder = StructureReportBuilder(model, ReportOptions(show_elu_section=True, show_els_section=True))
    assert builder._ultimate_section() == '\\section{Estado-limite último — ELU}\nNão disponível nesta versão.\n'
    assert builder._service_section() == '\\section{Estado-limite de serviço — ELS}\nNão disponível nesta versão.\n'
    conclusions = builder._conclusions_section()
    assert 'tab:elu' not in conclusions and 'tab:els' not in conclusions
    assert 'sec:els-criterios' not in conclusions
    assert 'atendem ao ELU' not in conclusions


def test_bars_and_plates_have_separate_tables_with_length_and_area(material_model):
    tex = StructureReportBuilder(material_model)._quantities_section()
    tables = [block.split(r'\end{longtable}', 1)[0] for block in tex.split(r'\begin{longtable}')[1:]]
    assert len(tables) == 6
    for index, table in enumerate(tables):
        if index % 2:
            assert 'Área (m$^2$)' in table
            assert 'Comprimento (m)' not in table
            assert 'R ' in table
        else:
            assert 'Comprimento (m)' in table
            assert 'Área (m$^2$)' not in table
            assert 'Placas' not in table
    assert '314,00' in tables[0] and '471,00' not in tables[0]
    assert '471,00' in tables[1] and '6,00' in tables[1]
    assert '20,00' in tables[3] and '2,000' in tables[3]
    assert 'barras e placas' not in tex
    assert 'acréscimos para perdas' not in tex
    assert 'Placas — espessura' not in tex
    assert tex.count(r'\textbf{Total}') == 6
    material_model.bars.clear()
    tex = StructureReportBuilder(material_model)._quantities_section()
    assert tex.count(r'\begin{longtable}') == 3
    assert 'Comprimento (m)' not in tex
    assert r'\subsubsection{Barras}' not in tex
    assert tex.count('Área (m$^2$)') == 6
    assert 'barras e placas' not in tex
