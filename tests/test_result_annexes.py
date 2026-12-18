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
    assert r'\pagegoal' not in text and r'\newpage' not in text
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


def test_separate_annexes_share_one_pdf_and_only_selected_items_are_exported(analyzed_model, tmp_path, monkeypatch):
    from osa.reports import structure_report as reports

    def compile_pdf(path, engine):
        pdf = path.with_suffix('.pdf')
        pdf.write_bytes(b'%PDF')
        return pdf

    monkeypatch.setattr(reports, 'compile_latex', compile_pdf)
    monkeypatch.setattr(reports, 'find_latex_engine', lambda: 'test')
    monkeypatch.setattr(StructureReportBuilder, '_title_page', lambda *args: '')
    monkeypatch.setattr(StructureReportBuilder, '_geometry_section', lambda *args: '')
    monkeypatch.setattr(StructureReportBuilder, '_results_section', lambda *args: '')
    monkeypatch.setattr(StructureReportBuilder, '_action_model_sections', lambda *args: [r'\subsection{Diagramas}'])
    options = ReportOptions(
        separate_annexes=True, geometry_annexes={'nodes_coordinates': True, 'members_connections': True},
        actions_show_tables=True, results_show_tables=True, verification_details=True,
    )
    export = reports.export_structure_report(analyzed_model, tmp_path / 'Obra.pdf', options)
    assert export.pdf_path.is_file()
    assert export.annex_pdf_paths == {'Anexos': tmp_path / 'Obra - Anexos.pdf'}
    assert set(export.annex_tex_paths) == {'Anexos'}
    assert len(list(tmp_path.glob('*.pdf'))) == 2
    main = export.tex_path.read_text()
    assert 'Diagramas' in main and 'Ações consideradas' not in main and r'\appendix' not in main
    assert 'Resultados por elemento estrutural' in main
    text = export.annex_tex_paths['Anexos'].read_text()
    assert text.count(r'\begin{document}') == text.count(r'\end{document}') == 1
    assert 'Diagramas' not in text and 'Resultados resumidos de barras' in text
    titles = ['Lista de nós e coordenadas', 'Lista de barras e vinculações', 'Ações',
              'Resultados por combinação', 'Verificações detalhadas']
    sections = text.split(r'\clearpage')
    assert len(sections) == len(titles)
    for section, title in zip(sections, titles):
        assert title in section
    assert export.annex_pdf_paths['Anexos'].read_bytes() == b'%PDF'
    empty = reports.export_structure_report(analyzed_model, tmp_path / 'Sem.pdf', ReportOptions(separate_annexes=True))
    assert not empty.annex_pdf_paths and not empty.annex_tex_paths
    options.separate_annexes = False
    combined = reports.export_structure_report(analyzed_model, tmp_path / 'Junto.pdf', options)
    text = combined.tex_path.read_text()
    assert 'Ações consideradas' in text and 'Verificações detalhadas' in text and 'Lista de nós e coordenadas' in text
    assert not combined.annex_pdf_paths and not combined.annex_tex_paths



def test_selected_combinations_control_diagrams_but_not_list_or_annexes(analyzed_model):
    options = ReportOptions(
        results_combinations={'Última': False, 'Serviço': True, 'Característica': False},
        results_show_tables=True,
    )
    builder = StructureReportBuilder(analyzed_model, options)
    assert builder._selected_result_combinations('ELU') == ()
    assert builder.deformed_combinations() == ('Serviço',)
    assert builder._selected_result_combinations('CAR') == ()
    description = builder._results_combinations_section()
    assert 'Serviço' in description
    assert 'Última' in description and 'Característica' in description
    assert 'Inativa' not in description
    model_group = analyzed_model.selected_action_group
    analyzed_model.load_combinations['Sem análise'] = LoadCombination('Sem análise', action_group=model_group)
    assert 'Sem análise' in builder._results_combinations_section()
    annex = dict(builder._annex_items())['Resultados por combinação']
    assert 'Serviço' in annex and 'Última' in annex and 'Característica' in annex



def test_result_diagrams_and_deformations_cover_selected_limit_states(analyzed_model, tmp_path, monkeypatch):
    from osa.reports import figures, structure_report

    options = ReportOptions(
        results_combinations={'Característica': True, 'Última': False, 'Serviço': True},
        results_bar_diagrams={name: name == 'Normal' for name in structure_report.result_figures.BAR_RESULT_DIAGRAMS},
        results_plate_diagrams={name: False for name in structure_report.result_figures.PLATE_RESULT_DIAGRAMS},
    )
    rendered_diagrams = []
    rendered_deformations = []
    def render_diagram(model, result, path, diagram):
        rendered_diagrams.append(result.load_reference)
        return {'min': 0, 'max': 1, 'unit': 'kN'}
    def render_deformation(model, result, path, **kwargs):
        rendered_deformations.append(result.load_reference)
        return {'scale': 50, 'max_mm': 1}
    monkeypatch.setattr(structure_report.result_figures, 'render_bar_diagram', render_diagram)
    monkeypatch.setattr(figures, 'render_deformed_shape', render_deformation)
    builder = StructureReportBuilder(analyzed_model, options)
    text = builder._results_section_for_view(tmp_path)
    assert rendered_diagrams == ['Característica', 'Serviço']
    assert rendered_deformations == ['Característica', 'Serviço']
    assert 'Última' not in text
    assert '— ELU' not in text and '— ELS' not in text
