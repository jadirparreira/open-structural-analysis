from copy import deepcopy

import pytest

from osa.domain import AnalysisResult, LoadCombination
from osa.model import StructuralModel
from osa.reports.geometry_options import GEOMETRY_ANNEXES
from osa.reports.result_annexes import result_annexes
from osa.reports.structure_report import ReportOptions, StructureReportBuilder


@pytest.fixture
def analyzed_model():
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 2, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.add_plate(((0, 0, 0), (2, 0, 0), (2, 3, 0), (0, 3, 0)))
    group = model.selected_action_group
    model.load_combinations = {name: LoadCombination(name, action_group=owner, limit_state=state)
                               for name, state, owner in (('Característica', 'CAR', group), ('Última', 'ELU', group),
                                                          ('Serviço', 'ELS', group), ('Inativa', 'ELU', 'Outro'))}
    sample = {'axial': 10, 'shear_y': 20, 'shear_z': -30, 'torque': 40, 'moment_y': 50, 'moment_z': -60,
              'deflection_x': .001, 'deflection_y': -.002, 'deflection_z': .002}
    nodes = {name: {'coordinates': point, 'DX': 0, 'DY': 0, 'DZ': -.004}
             for name, point in zip(('a', 'b', 'c', 'd'), model.plates['P1'].contour)}
    plate = {'nodes': nodes, 'elements': {'Q1': {
        'nodes': tuple(nodes), 'moment': [1, 2, 3], 'shear': [4, 5], 'membrane': [6, 7, 8],
        'moment_nodal': [[index, 2, 3] for index in range(4)],
    }}}
    model.analysis_results = [AnalysisResult(
        model.revision, name,
        member_results={'B1': {'samples': [{'x': 0, **sample}, {'x': 2, **sample}], 'start': sample, 'end': sample}},
        plate_results={'P1': deepcopy(plate)},
    ) for name in (*model.load_combinations, 'Caso avulso')]
    return model


def test_extremes_preserve_signs_positions_combinations_and_mm(analyzed_model):
    from osa.reports.result_annexes import _collect

    model = analyzed_model
    results = {result.load_reference: result for result in model.analysis_results}
    last = results['Última']
    service = results['Serviço']
    last.member_results['B1']['samples'][1]['axial'] = -30
    service.member_results['B1']['samples'][0]['axial'] = 50
    service.member_results['B1']['samples'][1].update(deflection_x=.004, deflection_y=0, deflection_z=.003)
    last.plate_results['P1']['elements']['Q1']['moment_nodal'][1][0] = 10
    combinations = [model.load_combinations[name] for name in ('Característica', 'Última', 'Serviço')]
    codes = {item.name: f'C{index}' for index, item in enumerate(combinations, 1)}
    bars, plates, bar_displacements, plate_displacements = _collect(model, combinations, results, codes)
    assert (bars['N']['B1'].minimum.value, bars['N']['B1'].minimum.combination, bars['N']['B1'].minimum.position) == (-30, 'C2', 2)
    assert (bars['N']['B1'].maximum.value, bars['N']['B1'].maximum.combination, bars['N']['B1'].maximum.position) == (50, 'C3', 0)
    assert bars['My']['B1'].minimum.value == -50
    assert bars['Mz']['B1'].maximum.value == 60
    assert bar_displacements['B1'].maximum.value == pytest.approx(5)
    assert bar_displacements['B1'].maximum.position == 2
    assert plates['Fletor X (Mx)']['P1'].minimum.value == -10
    assert plates['Fletor X (Mx)']['P1'].minimum.combination == 'C2'
    assert plates['Fletor X (Mx)']['P1'].minimum.position == (2, 0, 0)
    assert plate_displacements['P1'].maximum.value == pytest.approx(4)
    text = result_annexes(model)
    assert 'Inativa' not in text and 'Caso avulso' not in text
    assert 'Combinação Última (ELU)' in text
    assert 'B1 & -30,000 & 2,000 & 10,000 & 0,000' in text
    assert 'P1 & Mx & Mínimo & -10,000 & 2,000; 0,000; 0,000' in text
    assert text.count(r'\begin{longtable}') == 39
    assert 'Coordenadas da malha' not in text
    assert 'Wood-Armer' in text and 'Von Mises' in text and 'MPa' in text


def test_by_combination_has_extremes_instead_of_station_tables(analyzed_model):
    text = result_annexes(analyzed_model)
    for heading in ('Característica (CAR)', 'Última (ELU)', 'Serviço (ELS)'):
        assert f'\\subsection{{Combinação {heading}}}' in text
    assert 'B1 & 10,000 & 0,000 & 10,000 & 0,000' in text
    assert text.count(r'\begin{longtable}') == 39
    assert 'Coordenadas da malha' not in text
    assert 'C1 =' not in text
    assert 'Inativa' not in text and 'Caso avulso' not in text


def test_summary_size_does_not_grow_with_stations_or_fe_elements(analyzed_model):
    model = analyzed_model
    original = result_annexes(model)
    for result in model.analysis_results:
        result.member_results['B1']['samples'] *= 50
        element = result.plate_results['P1']['elements']['Q1']
        result.plate_results['P1']['elements'] = {f'Q{index}': deepcopy(element) for index in range(100)}
    assert result_annexes(model) == original


def test_result_annexes_follow_geometry_and_do_not_depend_on_diagrams_or_visibility(analyzed_model):
    model = analyzed_model
    model.add_scene_view('Oculta')
    model.set_scene_members_hidden({'B1'}, True)
    model.set_scene_plates_hidden({'P1'}, True)
    options = ReportOptions(results_show_deformation=False)
    text = StructureReportBuilder(model, options)._annexes_section()
    assert text.index('Lista de nós e coordenadas') < text.index('Resultados resumidos de barras')
    assert 'B1 &' in text and 'P1 &' in text
    options.geometry_annexes = {key: False for key, _ in GEOMETRY_ANNEXES}
    text = StructureReportBuilder(model, options)._annexes_section()
    assert text.startswith('\\clearpage\n\\appendix\n\\section{Anexos}')
    assert 'Lista de nós e coordenadas' not in text
    assert 'Combinação Última (ELU)' in text
    model.analysis_results.clear()
    assert StructureReportBuilder(model, options)._annexes_section() == ''


def test_older_results_use_endpoints_and_missing_fields_stay_unavailable(analyzed_model):
    model = analyzed_model
    for result in model.analysis_results:
        result.plate_results.clear()
        result.member_results['B1'] = {'start': {'axial': -1}, 'end': {'axial': 3}}
    text = result_annexes(model)
    assert 'B1 & -1,000 & 0,000 & 3,000 & 2,000' in text
    assert 'Resultados resumidos de placas' not in text
    assert 'Deslocamento total máximo' not in text
    for result in model.analysis_results:
        result.member_results['B1'] = {'samples': [{'x': 0, 'axial': 0}]}
    text = result_annexes(model)
    assert 'B1 & 0,000 & 0,000 & 0,000 & 0,000' in text
    assert text.count(r'\begin{longtable}') == 3


def test_extremes_ignore_nonfinite_values_and_compare_before_rounding():
    from osa.reports.result_annexes import Envelope

    result = Envelope()
    for value in (None, float('nan'), float('inf')):
        result.include(value, 'C1', 0)
    assert result.minimum is None and result.maximum is None
    result.include(.00011, 'C1', 0)
    result.include(.00012, 'C2', 1)
    assert result.maximum.combination == 'C2'


def test_by_combination_compiles_with_member_and_plate_results(analyzed_model, tmp_path):
    from osa.reports.latex import compile_latex, find_latex_engine
    from osa.reports.table_pagination import paginate_longtables

    if not find_latex_engine():
        pytest.skip('nenhum compilador LaTeX disponível')
    builder = StructureReportBuilder(analyzed_model, ReportOptions(
        geometry_annexes={key: False for key, _ in GEOMETRY_ANNEXES},
    ))
    source = tmp_path / 'by_combination.tex'
    source.write_text(paginate_longtables(
        builder._preamble() + '\\begin{document}\n' + builder._annexes_section() + '\\end{document}',
    ), encoding='utf-8')
    assert compile_latex(source).read_bytes().startswith(b'%PDF')
