"""Result selection and deformation figures in the general calculation report."""
import os
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from osa.domain import AnalysisResult, LoadCombination
from osa.model import StructuralModel
from osa.reports.figures import displacement_peak, render_deformed_shape
from osa.reports.structure_report import ReportOptions, StructureReportBuilder, default_deformed_combinations
from osa.services.result_service import ResultService


def test_results_follow_active_group_and_report_only_uses_els():
    model = StructuralModel()
    group = model.selected_action_group
    combinations = [
        LoadCombination('ELS ativa', action_group=group, limit_state='ELS'),
        LoadCombination('ELU ativa', action_group=group, limit_state='ELU'),
        LoadCombination('ELS outro grupo', action_group='Outro', limit_state='ELS'),
        LoadCombination('ELS compartilhada', limit_state='ELS'),
    ]
    model.load_combinations = {item.name: item for item in combinations}
    model.analysis_results = [AnalysisResult(model.revision, item.name) for item in combinations]
    assert [item.load_reference for item in ResultService(model).active_group()] == [
        'ELS ativa', 'ELU ativa', 'ELS compartilhada',
    ]
    assert default_deformed_combinations(model) == ('ELS ativa', 'ELS compartilhada')
    builder = StructureReportBuilder(model, ReportOptions(deformed_combinations=tuple(model.load_combinations)))
    assert builder.deformed_combinations() == ('ELS ativa', 'ELS compartilhada')
    model.selected_action_group = 'Outro'
    assert default_deformed_combinations(model) == ('ELS outro grupo', 'ELS compartilhada')
    model.analysis_results = [AnalysisResult(model.revision, 'ELU ativa')]
    assert default_deformed_combinations(model) == ()
    model.revision += 1
    assert ResultService(model).active_group() == []


def test_plate_figure_has_light_mesh_and_legible_peak_at_analysis_scale(tmp_path, monkeypatch):
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.figure import Figure

    import osa.reports.figures as report_figures

    monkeypatch.setattr(report_figures, '_draw_supports', lambda *_: pytest.fail('Report results must omit supports'))
    model = StructuralModel()
    model.plates = {'P1': SimpleNamespace(
        contour=((0, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)), color='#67a9cf',
    )}
    coordinates = ((0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0))
    displacements = (-0.002, -0.01, -0.004, -0.002, -0.01, -0.004)
    nodes = {str(i): {'coordinates': point, 'DZ': displacements[i]} for i, point in enumerate(coordinates)}
    result = AnalysisResult(model.revision, 'ELS', plate_results={'P1': {
        'nodes': nodes, 'elements': {'a': {'nodes': ('0', '1', '4', '3')},
                                     'b': {'nodes': ('1', '2', '5', '4')}},
    }})
    figures = []
    savefig = Figure.savefig

    def capture(figure, *args, **kwargs):
        figures.append(figure)
        return savefig(figure, *args, **kwargs)

    monkeypatch.setattr(Figure, 'savefig', capture)
    info = render_deformed_shape(model, result, tmp_path / 'plate.png', scale=30)
    assert info['scale'] == 30
    assert info['max_mm'] == pytest.approx(10)
    assert displacement_peak(model, result)[2] is not None
    axes = figures[0].axes[0]
    mesh, border = [item for item in axes.collections if isinstance(item, LineCollection)]
    assert len(mesh.get_segments()) == 1
    assert len(border.get_segments()) == 6
    assert mesh.get_colors()[0, :3].mean() > border.get_colors()[0, :3].mean()
    annotation = next(text for text in axes.texts if text.get_text().startswith('máx.'))
    assert annotation.get_bbox_patch().get_alpha() == 0.88
    assert np.allclose(annotation.get_bbox_patch().get_facecolor()[:3], 1)
    scale_axes = figures[0].axes[1]
    assert scale_axes.get_title() == 'mm'
    assert scale_axes.title.get_fontweight() == 'normal'
    assert all(label.get_fontweight() == 'normal' for label in scale_axes.get_yticklabels())
    from matplotlib.colors import to_rgb
    assert not axes.patches
    faces = next(item for item in axes.collections if isinstance(item, PolyCollection))
    assert np.allclose(faces.get_facecolors()[0, :3], to_rgb('#c9d1d9'))
    view = report_figures.default_view(model)
    for element in result.plate_results['P1']['elements'].values():
        vertices = np.array([nodes[name]['coordinates'] for name in element['nodes']], dtype=float)
        vertices[:, 2] += 30 * np.array([nodes[name]['DZ'] for name in element['nodes']])
        expected = view.project(vertices)
        assert any(np.allclose(path.vertices[:-1], expected) for path in faces.get_paths())
    assert len(axes.lines) == 1 and 2 <= len(axes.lines[0].get_xydata()) <= 3
    figures[0].canvas.draw()
    renderer = figures[0].canvas.get_renderer()
    label_box = annotation.get_bbox_patch().get_window_extent(renderer)
    assert not label_box.overlaps(scale_axes.get_tightbbox(renderer))
    assert [label.get_text() for label in scale_axes.get_yticklabels()][-1] == '10,000'
    assert scale_axes.get_position().height > scale_axes.get_position().width
    from osa.rendering.result_color_map import RESULT_COLOR_STOPS
    assert scale_axes.images[0].get_cmap().colors == RESULT_COLOR_STOPS
    assert render_deformed_shape(model, result, tmp_path / 'default.png')['scale'] == 50
    hidden = render_deformed_shape(
        model, result, tmp_path / 'hidden.png', show_undeformed=False, show_max_displacement=False,
    )
    assert hidden['max_mm'] == info['max_mm']
    hidden_axes = figures[-1].axes[0]
    assert not hidden_axes.patches
    assert not hidden_axes.texts
    assert all(isinstance(item, (LineCollection, PolyCollection)) for item in hidden_axes.collections)



def test_mesh_lines_are_clipped_only_by_elements_in_front():
    from osa.reports.figures import VIEWS, _visible_plate_edges

    view = VIEWS['front']
    edge = (np.array([[0., 0, 0], [2., 0, 0]]), 0.01, False)
    foreground = [('', np.array([[1., -1, -1], [1., -1, 1]]), None)]
    visible = _visible_plate_edges([edge], foreground, [], view, 0.05)
    assert len(visible) == 2
    assert visible[0][0][-1, 0] == pytest.approx(0.95)
    assert visible[1][0][0, 0] == pytest.approx(1.05)
    background = [('', np.array([[1., 1, -1], [1., 1, 1]]), None)]
    visible = _visible_plate_edges([edge], background, [], view, 0.05)
    assert len(visible) == 1
    assert np.allclose(visible[0][0], edge[0])
    face = np.array([[-1., -1, -1], [3., -1, -1], [3., -1, 1], [-1., -1, 1], [-1., -1, -1]])
    assert _visible_plate_edges([edge], [], [(face, None)], view, 0.05) == []


@pytest.fixture
def mixed_results_model():
    """A mixed model with signed sampled forces, nodal plate fields and both limit states."""
    model = StructuralModel()
    model.add_node('N1', 0, 0, 0)
    model.add_node('N2', 4, 0, 0)
    model.add_bar('B1', 'N1', 'N2')
    model.add_plate(((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)))
    group = model.selected_action_group
    combinations = [
        LoadCombination('ELU ativa', action_group=group, limit_state='ELU'),
        LoadCombination('ELU outro grupo', action_group='Outro', limit_state='ELU'),
        LoadCombination('ELS ativa', action_group=group, limit_state='ELS'),
    ]
    model.load_combinations = {item.name: item for item in combinations}
    samples = [{'x': x, 'axial': n, 'shear_y': n/2, 'shear_z': -n/3, 'torque': n/4,
                'moment_y': n/5, 'moment_z': -n/6, 'deflection_z': -0.01}
               for x, n in ((0, -10), (2, 20), (4, 10))]
    coordinates = ((0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0))
    nodes = {str(index): {'coordinates': point, 'DZ': -0.01} for index, point in enumerate(coordinates)}
    plate = {'nodes': nodes, 'elements': {'Q1': {
        'nodes': tuple(nodes), 'moment': [10, -20, 5], 'shear': [-4, 8], 'membrane': [100, -200, 30],
        'moment_nodal': [[value, -20, 5] for value in (0, 10, 30, 20)],
        'shear_nodal': [[value, 8] for value in (-4, -2, 2, 4)],
    }}}
    model.analysis_results = [AnalysisResult(
        model.revision, item.name, member_results={'B1': {'samples': samples}}, plate_results={'P1': plate},
    ) for item in combinations]
    return model


@pytest.mark.parametrize("tall", [False, True])
def test_elu_force_figures_precede_one_combined_els_deformation(mixed_results_model, tmp_path, monkeypatch, tall):
    from osa.reports import latex, result_figures

    model = mixed_results_model
    if tall:
        from dataclasses import replace
        model.nodes['N3'] = replace(model.nodes['N1'], name='N3', z=20)
        model.bars['B2'] = replace(model.bars['B1'], name='B2', end_node='N3')
        for result in model.analysis_results:
            result.member_results['B2'] = {'samples': [
                {**sample, 'x': sample['x'] * 5} for sample in result.member_results['B1']['samples']
            ]}
    builder = StructureReportBuilder(model, ReportOptions(results_show_characteristic_reactions=False))
    stages = []
    tex = builder._results_section(tmp_path / 'fig', stages.append)
    assert tex.count(r'\section{Resultados}') == 1
    assert r'\begin{minipage}' not in tex
    headings = ('Diagramas de barras — ELU', 'Diagramas de placas — ELU', 'Deformada do modelo — ELS')
    assert [tex.index(heading) for heading in headings] == sorted(tex.index(heading) for heading in headings)
    assert 'ELU outro grupo' not in tex
    assert tex.count('\\caption{Deformada') == 1
    assert len(list((tmp_path / 'fig').glob('elu_barras_*.pdf'))) == 6
    assert len(list((tmp_path / 'fig').glob('elu_placas_*.pdf'))) == len(result_figures.PLATE_RESULT_DIAGRAMS) == 15
    for index, diagram in enumerate(result_figures.BAR_RESULT_DIAGRAMS, start=1):
        assert f'elu_barras_01_{index:02d}.pdf' in tex
        assert latex.tex_escape(diagram) in tex
    for path in (tmp_path / 'fig').glob('*.pdf'):
        assert path.read_bytes().startswith(b'%PDF')
    assert len(stages) == 21
    # The ELU figures still appear when no service results exist.
    model.analysis_results = model.analysis_results[:1]
    builder = StructureReportBuilder(model, ReportOptions(results_show_characteristic_reactions=False))
    assert builder.deformed_combinations() == ()
    assert builder.results['ELU ativa'].plate_results
    def rendered(*_args, **_kwargs):
        return {'min': 0, 'max': 0, 'unit': 'kN'}
    monkeypatch.setattr(result_figures, 'render_bar_diagram', rendered)
    monkeypatch.setattr(result_figures, 'render_plate_diagram', rendered)
    without_els = builder._results_section(tmp_path / 'sem_els')
    assert 'Diagramas de barras — ELU' in without_els
    assert 'Diagramas de placas — ELU' in without_els
    assert 'Não há resultados de combinações ELS' in without_els
    assert '\\caption{Deformada' not in without_els

    # Compile all captions and fields together, including Greek symbols and units.
    if latex.find_latex_engine():
        source = tmp_path / 'resultados.tex'
        source.write_text(builder._preamble() + '\\begin{document}\n' + tex + '\\end{document}', encoding='utf-8')
        pdf = latex.compile_latex(source)
        assert pdf.read_bytes().startswith(b'%PDF')
        from PySide6.QtPdf import QPdfDocument
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        document = QPdfDocument()
        assert document.load(str(pdf)) == QPdfDocument.Error.None_
        page_texts = [document.getAllText(page).text() for page in range(document.pageCount())]
        counts = [text.count('Figura ') for text in page_texts if 'Figura ' in text]
        assert document.pageCount() == 11
        assert sum(counts) == 22
        assert all(count >= 2 for count in counts[:-1]), counts
        document.close()
        app.processEvents()


def test_force_figures_use_analysis_local_axes_signs_and_plate_interpolation(mixed_results_model, tmp_path, monkeypatch):
    from osa.reports.result_figures import _bar_diagram_data, _plate_surfaces, render_bar_diagram, render_plate_diagram

    model = mixed_results_model
    result = model.analysis_results[0]
    rows, unit = _bar_diagram_data(model, result, 'Fletor Y')
    _, baseline, axis, display, geometry = rows[0]
    assert unit == 'kN·m'
    assert np.allclose(baseline[:, 0], [0, 2, 4])
    assert np.allclose(axis, [0, 0, 1])
    assert np.allclose(display, [2, -4, -2])
    assert np.allclose(geometry, [-2, 4, 2])
    surfaces, _ = _plate_surfaces(model, result, 'Fletor X (Mx)')
    assert surfaces[0].point_data['result_value'].min() == -30
    assert surfaces[0].point_data['result_value'].max() == 0
    info = render_bar_diagram(model, result, tmp_path / 'normal.png', 'Normal')
    assert info == {'min': -10, 'max': 20, 'unit': 'kN'}
    info = render_plate_diagram(model, result, tmp_path / 'mx.png', 'Fletor X (Mx)')
    assert info == {'min': -30, 'max': 0, 'unit': 'kN·m/m'}
    # Constant zero fields remain valid figures with an explicit zero range.
    empty = AnalysisResult(model.revision, 'zero')
    assert render_bar_diagram(model, empty, tmp_path / 'absent.pdf', 'Normal') is None
    assert render_plate_diagram(model, empty, tmp_path / 'absent.pdf', 'Fletor X (Mx)') is None
    from dataclasses import replace

    from matplotlib.figure import Figure

    captured = []
    savefig = Figure.savefig
    def capture(figure, *args, **kwargs):
        captured.append(figure)
        return savefig(figure, *args, **kwargs)
    monkeypatch.setattr(Figure, 'savefig', capture)
    for index in range(2, 22):
        name = f'B{index}'
        model.bars[name] = replace(model.bars['B1'], name=name)
        result.member_results[name] = result.member_results['B1']
    render_bar_diagram(model, result, tmp_path / 'few_labels.png', 'Fletor Y')
    labels = [text.get_text() for text in captured[-1].axes[0].texts]
    assert len(labels) == 2
    assert any('máx. 2 kN·m' in label for label in labels)
    assert any('mín. -4 kN·m' in label for label in labels)
    from itertools import pairwise

    from osa.reports.label_routing import segment_intersects_box, segments_conflict

    figure = captured[-1]
    figure.canvas.draw()
    axes = figure.axes[0]
    renderer = figure.canvas.get_renderer()
    boxes = [text.get_bbox_patch().get_window_extent(renderer) for text in axes.texts]
    legend_box = axes.get_legend().get_window_extent(renderer)
    paths = [axes.transData.transform(line.get_xydata()) for line in axes.lines]
    assert len(paths) == 2 and all(2 <= len(path) <= 3 for path in paths)
    assert not boxes[0].overlaps(boxes[1])
    for box in boxes:
        assert not box.overlaps(legend_box)
        assert not any(segment_intersects_box(a, b, box) for path in paths for a, b in pairwise(path))
    assert not any(segments_conflict(a, b, c, d) for a, b in pairwise(paths[0]) for c, d in pairwise(paths[1]))
    for member in result.member_results.values():
        member['samples'] = [{'x': 0, 'axial': 0}, {'x': 4, 'axial': 0}]
    assert render_bar_diagram(model, result, tmp_path / 'zero.png', 'Normal')['max'] == 0

    assert not captured[-1].axes[0].texts


def test_results_render_only_selected_diagrams(mixed_results_model, tmp_path, monkeypatch):
    from osa.reports import figures, result_figures

    calls = []
    def bar(model, result, destination, diagram):
        calls.append(('bar', diagram, result.load_reference))
        return {'min': 0, 'max': 1, 'unit': 'kN'}
    def plate(model, result, destination, diagram):
        calls.append(('plate', diagram, result.load_reference))
        return {'min': 0, 'max': 1, 'unit': 'kN/m'}
    monkeypatch.setattr(result_figures, 'render_bar_diagram', bar)
    monkeypatch.setattr(result_figures, 'render_plate_diagram', plate)
    monkeypatch.setattr(figures, 'render_deformed_shape', lambda *_args, **_kwargs: pytest.fail('Deformation disabled'))
    options = ReportOptions(
        results_bar_diagrams={name: name == 'Torsor' for name in result_figures.BAR_RESULT_DIAGRAMS},
        results_plate_diagrams={name: name == 'Cortante X (Qx)' for name in result_figures.PLATE_RESULT_DIAGRAMS},
        results_show_deformation=False,
        results_show_characteristic_reactions=False,
    )
    builder = StructureReportBuilder(mixed_results_model, options)
    tex = builder._results_section(tmp_path)
    assert calls == [('bar', 'Torsor', 'ELU ativa'), ('plate', 'Cortante X (Qx)', 'ELU ativa')]
    assert 'Deformada do modelo' not in tex
    assert tex.count('\\caption{') == 2
    calls.clear()
    options.results_bar_diagrams['Torsor'] = False
    options.results_plate_diagrams['Cortante X (Qx)'] = False
    assert builder._results_section(tmp_path) == ''
    assert calls == []
    # Missing settings keep diagrams enabled, including older saved projects.
    builder.options = ReportOptions(results_bar_diagrams={'Normal': False}, results_show_deformation=False)
    builder._results_section(tmp_path)
    assert len(calls) == 20
    assert not any(family == 'bar' and diagram == 'Normal' for family, diagram, _ in calls)


def test_result_visibility_views_filter_samples_and_keep_deformations_last(mixed_results_model, tmp_path, monkeypatch):
    from dataclasses import replace

    from osa.reports import figures, result_figures
    from osa.reports.result_options import result_scene_settings

    model = mixed_results_model
    model.bars['B2'] = replace(model.bars['B1'], name='B2')
    for result in model.analysis_results:
        result.member_results['B2'] = result.member_results['B1']
    model.add_scene_view('Parcial')
    model.scene_views['Parcial'] = {'B1'}
    model.scene_view_hidden_plates['Parcial'] = {'P1'}
    settings = result_scene_settings(model, {})
    assert settings['Completo']['enabled']
    assert not settings['Parcial']['enabled']
    for name, values in settings.items():
        values['enabled'] = True
        values['results_bar_diagrams'] = {key: key == 'Normal' for key in result_figures.BAR_RESULT_DIAGRAMS}
        values['results_plate_diagrams'] = {key: key == 'Fletor X (Mx)' for key in result_figures.PLATE_RESULT_DIAGRAMS}
        values['deformation_scale'] = 80 if name == 'Parcial' else 50
    calls, files = [], []
    def bar(view, result, path, diagram):
        calls.append(('bar', set(view.bars), set(result.member_results)))
        files.append(path.name)
        return {'min': -1, 'max': 1, 'unit': 'kN'}
    def plate(view, result, path, diagram):
        calls.append(('plate', set(view.plates), set(result.plate_results)))
        files.append(path.name)
        return {'min': -1, 'max': 1, 'unit': 'kN·m/m'}
    def deformation(view, result, path, **kwargs):
        calls.append(('deformation', set(view.bars), set(result.member_results)))
        files.append(path.name)
        assert kwargs['show_undeformed'] is False
        assert kwargs['show_max_displacement'] is True
        assert kwargs['scale'] == (50 if 'B1' in view.bars else 80)
        assert set(view.plates) == set(result.plate_results)
        return {'max_mm': 10, 'scale': kwargs['scale']}
    monkeypatch.setattr(result_figures, 'render_bar_diagram', bar)
    monkeypatch.setattr(result_figures, 'render_plate_diagram', plate)
    monkeypatch.setattr(figures, 'render_deformed_shape', deformation)
    options = ReportOptions(
        results_scene_views=settings, results_show_undeformed=False, results_show_max_displacement=False,
        results_show_characteristic_reactions=False,
    )
    tex = StructureReportBuilder(model, options)._results_section(tmp_path)
    assert calls == [
        ('bar', {'B1', 'B2'}, {'B1', 'B2'}), ('bar', {'B2'}, {'B2'}),
        ('plate', {'P1'}, {'P1'}),
        ('deformation', {'B1', 'B2'}, {'B1', 'B2'}), ('deformation', {'B2'}, {'B2'}),
    ]
    assert len(files) == len(set(files))
    assert 'Vista Completo' in tex and 'Vista Parcial' in tex
    assert tex.rindex('elu_') < tex.index('\\caption{Deformada')
    assert set(model.bars) == {'B1', 'B2'} and set(model.plates) == {'P1'}
    for values in settings.values():
        values['enabled'] = False
    assert StructureReportBuilder(model, options)._results_section(tmp_path) == ''
