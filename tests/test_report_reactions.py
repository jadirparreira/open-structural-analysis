"""Characteristic support reactions must retain their load case and sign."""
from dataclasses import replace

import pytest

from osa.domain import AnalysisResult, LoadCombination
from osa.model import StructuralModel
from osa.reports.structure_report import ReportOptions, StructureReportBuilder

KEYS = ('RXN_FX', 'RXN_FY', 'RXN_FZ', 'RXN_MX', 'RXN_MY', 'RXN_MZ')


@pytest.fixture
def model():
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 0, 0, 3)
    model.update_node_supports('N1', (True,) * 6)
    model.add_bar('B1', 'N1', 'N2')
    group = model.selected_action_group
    combinations = (
        LoadCombination('Característica', active_actions=('PP', 'AV'), action_group=group),
        LoadCombination('Último', action_group=group, limit_state='ELU'),
        LoadCombination('Serviço', action_group=group, limit_state='ELS'),
        LoadCombination('Outro grupo', action_group='Outro'),
    )
    model.load_combinations = {item.name: item for item in combinations}
    model.analysis_results = [
        AnalysisResult(model.revision, item.name, node_results={
            'N1': dict(zip(KEYS, (1, -2, 30, -4, 5, -6))),
            'N2': dict.fromkeys(KEYS, 0),
        }) for item in combinations
    ]
    return model


def test_characteristic_reactions_preserve_all_six_concomitant_components(model):
    text = StructureReportBuilder(model, ReportOptions(results_show_tables=True))._characteristic_reactions_section()
    assert r'\subsubsection{Característica}' in text
    assert r'N1 & 1,000 & $-$2,000 & 30,000 & $-$4,000 & 5,000 & $-$6,000\\' in text
    assert 'N2 &' not in text
    assert 'Último' not in text and 'Serviço' not in text and 'Outro grupo' not in text
    assert 'kN' in text and 'kN$\\cdot$m' in text
    assert 'sinais opostos' in text and 'eixos globais' in text
    assert 'sem formar uma envoltória' in text
    assert 'Combinação:' in text and r'\text{PP}' in text and r'\text{AV}' in text


def test_reactions_are_independent_of_diagrams_and_visibility_views(model, tmp_path):
    options = ReportOptions(
        results_bar_diagrams={'Normal': False}, results_plate_diagrams={'Fletor X (Mx)': False},
        results_show_deformation=False, results_scene_views={'Completo': {'enabled': False}},
    )
    text = StructureReportBuilder(model, options)._results_section(tmp_path)
    assert text.count(r'\section{Resultados}') == 1
    assert text.count(r'\subsection{Reações de apoio') == 1
    assert r'\begin{longtable}' not in text
    assert text.count(r'\caption{Reações de apoio') == 6
    assert len(list(tmp_path.glob('reacoes_car_*.pdf'))) == 6
    options.results_show_characteristic_reactions = False
    assert StructureReportBuilder(model, options)._results_section(tmp_path) == ''


@pytest.mark.parametrize('scene_views', [{}, {'Completo': {'enabled': True}}])
def test_support_reactions_are_the_last_results_subsection(model, tmp_path, monkeypatch, scene_views):
    reactions = r'\subsection{Reações de apoio — Característica}'
    deformation = r'\subsection{Deformada do modelo — ELS}'

    def results_for_view(self, folder, progress=None, *, include_deformation=True, family_filter=None):
        text = r'\section{Resultados}' + '\n' + r'\subsection{Diagramas}'
        return text + (deformation if include_deformation else '')

    monkeypatch.setattr(StructureReportBuilder, '_results_section_for_view', results_for_view)
    monkeypatch.setattr(StructureReportBuilder, '_deformed_section', lambda self, folder: deformation)
    monkeypatch.setattr(StructureReportBuilder, '_characteristic_reactions_section',
                        lambda self, folder, progress: reactions)
    text = StructureReportBuilder(model, ReportOptions(results_scene_views=scene_views))._results_section(tmp_path)
    assert text.index(deformation) < text.index(reactions)
    assert text.strip().endswith(reactions)


def test_stale_or_missing_characteristic_results_are_not_substituted_by_elu(model):
    model.analysis_results[0] = replace(model.analysis_results[0], model_revision=model.revision - 1)
    text = StructureReportBuilder(model, ReportOptions(results_show_tables=True))._characteristic_reactions_section()
    assert 'Não há resultados atualizados' in text
    assert 'N1 &' not in text
    assert 'Último' not in text


def test_zero_support_reactions_and_distributed_support_nodes_are_included(model):
    values = model.analysis_results[0].node_results
    values['N1'] = dict.fromkeys(KEYS, 0)
    values['FE::N9'] = dict(zip(KEYS, (0, 0, 7.5, 0, 0, 0)))
    values['incomplete'] = {'DX': 1.0}
    text = StructureReportBuilder(model, ReportOptions(results_show_tables=True))._characteristic_reactions_section()
    assert 'N1 & 0,000 & 0,000 & 0,000' in text
    assert 'FE::N9 & 0,000 & 0,000 & 7,500' in text
    assert 'incomplete &' not in text


def test_characteristic_label_does_not_allow_factored_loads(model):
    model.load_combinations['Característica'] = replace(
        model.load_combinations['Característica'], factors=(('PP', 1.4), ('AV', 1.5)),
    )
    text = StructureReportBuilder(model, ReportOptions(results_show_tables=True))._characteristic_reactions_section()
    assert 'coeficientes de ponderação diferentes de 1,00' in text
    assert 'N1 &' not in text


def test_all_characteristic_combinations_are_reported_separately(model):
    model.load_combinations['Outra CAR'] = LoadCombination('Outra CAR', action_group=model.selected_action_group)
    model.analysis_results.append(AnalysisResult(model.revision, 'Outra CAR', node_results={
        'N1': dict(zip(KEYS, (2, -4, 60, -8, 10, -12))),
    }))
    text = StructureReportBuilder(model, ReportOptions(results_show_tables=True))._characteristic_reactions_section()
    assert text.count(r'\begin{longtable}') == 2
    assert r'\subsubsection{Outra CAR}' in text
    assert '60,000' in text and '30,000' in text


def test_reaction_table_follows_results_tables_switch(model, tmp_path, monkeypatch):
    from osa.reports import reaction_figures

    calls = []
    def render(model, result, path, component):
        calls.append((result.load_reference, component))
        return {'unit': 'kN', 'supports': 1}
    monkeypatch.setattr(reaction_figures, 'render_support_reactions', render)
    options = ReportOptions()
    builder = StructureReportBuilder(model, options)
    diagrams_only = builder._characteristic_reactions_section(tmp_path)
    assert diagrams_only.count(r'\caption{Reações de apoio') == 6
    assert r'\begin{longtable}' not in diagrams_only
    assert calls == [('Característica', component) for component in range(6)]
    options.results_show_tables = True
    with_tables = builder._characteristic_reactions_section(tmp_path)
    assert with_tables.count(r'\caption{Reações de apoio') == 6
    assert with_tables.count(r'\begin{longtable}') == 1
    assert 'N1 &' in with_tables


@pytest.mark.parametrize('component', range(6))
def test_reaction_diagram_has_node_values_units_and_force_or_moment_symbols(model, tmp_path, monkeypatch, component):
    from matplotlib.figure import Figure

    from osa.reports.reaction_figures import COMPONENTS, render_support_reactions

    captured = []
    save = Figure.savefig
    def capture(figure, *args, **kwargs):
        captured.append(figure)
        return save(figure, *args, **kwargs)
    monkeypatch.setattr(Figure, 'savefig', capture)
    path = tmp_path / f'reaction-{component}.pdf'
    info = render_support_reactions(model, model.analysis_results[0], path, component)
    assert path.read_bytes().startswith(b'%PDF')
    assert info == {'unit': COMPONENTS[component][2], 'supports': 1}
    labels = [text.get_text() for text in captured[0].axes[0].texts]
    assert any(label.startswith('N1:') and COMPONENTS[component][2] in label for label in labels)
    assert len(captured[0].axes[0].collections) >= 3


def test_reactions_cover_selected_combinations_with_factored_loads(model, tmp_path, monkeypatch):
    from osa.reports import reaction_figures

    model.load_combinations['Último'] = replace(
        model.load_combinations['Último'], active_actions=('PP',), factors=(('PP', 1.4),),
    )
    calls = []

    def render(model, result, path, component):
        calls.append((result.load_reference, component))
        return {'unit': 'kN', 'supports': 1}

    monkeypatch.setattr(reaction_figures, 'render_support_reactions', render)
    options = ReportOptions(
        results_show_tables=True,
        results_combinations={'Característica': False, 'Último': True, 'Serviço': True},
    )
    builder = StructureReportBuilder(model, options)
    text = builder._characteristic_reactions_section(tmp_path)
    assert r'\subsubsection{Último}' in text
    assert r'\subsubsection{Serviço}' in text
    assert r'\subsubsection{Característica}' not in text
    assert 'Outro grupo' not in text
    assert text.count('N1 &') == 2
    assert calls == [(name, component) for name in ('Último', 'Serviço') for component in range(6)]
    assert 'coeficientes de ponderação diferentes' not in text
    assert r'\subsection{Reações de apoio}' in text
