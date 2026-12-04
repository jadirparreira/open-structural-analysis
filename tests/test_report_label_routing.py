"""Callouts prioritize readable text and route leaders when space allows."""
from itertools import pairwise

import numpy as np
import pytest
from matplotlib.figure import Figure
from matplotlib.transforms import Bbox

from osa.reports.action_figures import _add_nonoverlapping_labels
from osa.reports.label_routing import place_callouts, segment_intersects_box, segments_conflict


@pytest.mark.parametrize('second', [((0, 1), (10, 1)), ((5, -5), (5, 5)), ((2, 0), (8, 0))])
def test_crossing_parallel_and_overlapping_leaders_are_obstacles(second):
    assert segments_conflict(np.array((0., 0.)), np.array((10., 0.)), *np.array(second, dtype=float))


@pytest.mark.parametrize('rotation', [0, 0.6, 1.5])
def test_crowded_labels_and_leaders_do_not_overlap_and_point_outward(rotation):
    figure = Figure(figsize=(7, 4), dpi=100)
    axes = figure.add_axes((0.04, 0.04, 0.92, 0.92))
    axes.set_xlim(-4, 4)
    axes.set_ylim(-2.5, 2.5)
    matrix = np.array(((np.cos(rotation), -np.sin(rotation)), (np.sin(rotation), np.cos(rotation))))
    contour = np.array(((-1.4, -.5), (1.4, -.5), (1.4, .5), (-1.4, .5), (-1.4, -.5))) @ matrix.T
    anchors = np.array(((-1.4, -.5), (-.5, -.5), (.5, -.5), (1.4, -.5),
                        (1.4, .5), (.5, .5), (-.5, .5), (-1.4, .5))) @ matrix.T
    labels = [(point, f'N{index}: {125.75 + index:.2f} kN') for index, point in enumerate(anchors)]
    layout = _add_nonoverlapping_labels(figure, axes, labels, [contour], [])
    renderer = figure.canvas.get_renderer()
    boxes = [artist.get_bbox_patch().get_window_extent(renderer) for artist, _ in layout]
    assert all(2 <= len(line.get_xydata()) <= 3 for _, line in layout)
    paths = [axes.transData.transform(line.get_xydata()) for _, line in layout]
    model_center = axes.transData.transform(contour.mean(axis=0))
    for index, ((artist, _), box, path) in enumerate(zip(layout, boxes, paths)):
        source = axes.transData.transform(anchors[index])
        position = axes.transData.transform(artist.get_position())
        assert np.allclose(path[0], source)
        if len(path) == 2:
            label_direction, leader_direction = position - source, path[1] - source
            assert abs(label_direction[0] * leader_direction[1] - label_direction[1] * leader_direction[0]) < 1e-5
        else:
            assert abs(path[-1, 1] - path[-2, 1]) < 1e-6
        assert float((position - source) @ (source - model_center)) >= 0
        assert float((path[1] - source) @ (source - model_center)) >= -1e-6
        for other in boxes[index + 1:]:
            assert not box.overlaps(other)
        for other_index, other in enumerate(boxes):
            for a, b in pairwise(path):
                assert not segment_intersects_box(a, b, other), (index, other_index)
        for other in paths[index + 1:]:
            for a, b in pairwise(path):
                for c, d in pairwise(other):
                    assert not segments_conflict(a, b, c, d)


@pytest.mark.parametrize('kind', ['loads', 'reactions'])
@pytest.mark.parametrize('force_congestion', [False, True])
def test_model_callouts_stay_clear_at_report_size(tmp_path, monkeypatch, kind, force_congestion):
    from osa.commands import CommandSession
    from osa.domain import AnalysisResult
    from osa.model import StructuralModel
    from osa.reports import action_figures, reaction_figures
    from osa.services import ModelService

    model = StructuralModel()
    CommandSession(ModelService(model)).submit('barrabieng' if force_congestion else 'mezanino')
    layouts = []
    place = action_figures._add_nonoverlapping_labels
    if force_congestion:
        solve = action_figures.place_callouts

        def unresolved(*args, **kwargs):
            layout, quality = solve(*args, **kwargs)
            return layout, (max(1, quality[0]), *quality[1:])

        monkeypatch.setattr(action_figures, 'place_callouts', unresolved)

    def capture(figure, axes, *args, **kwargs):
        layout = place(figure, axes, *args, **kwargs)
        layouts.append((figure, axes, layout, [label for _point, label in args[0]]))
        return layout

    output = tmp_path / f'{kind}.pdf'
    if kind == 'loads':
        monkeypatch.setattr(action_figures, '_add_nonoverlapping_labels', capture)
        action_figures.render_action_model(model, output)
    else:
        monkeypatch.setattr(reaction_figures, '_add_nonoverlapping_labels', capture)
        result = AnalysisResult(model.revision, 'Característica', node_results={
            node.name: dict(zip((item[0] for item in reaction_figures.COMPONENTS),
                               (0., 0., 125.75 + index, 0., 0., 0.)))
            for index, node in enumerate(model.nodes.values()) if any(node.supports)
        })
        reaction_figures.render_support_reactions(model, result, output, 2)
    assert output.read_bytes().startswith(b'%PDF')
    figure, axes, layout, label_values = layouts[-1]
    assert figure.get_size_inches()[0] < 7
    figure.canvas.draw()
    boxes = [artist.get_bbox_patch().get_window_extent(figure.canvas.get_renderer()) for artist, _ in layout]
    assert not figure.texts
    assert [artist.get_text() for artist, _line in layout] == label_values
    assert all(connector is not None for _artist, connector in layout)
    assert len(layout) > (0 if force_congestion else 20 if kind == 'loads' else 5)
    assert all(2 <= len(line.get_xydata()) <= 3 for _, line in layout)
    paths = [axes.transData.transform(line.get_xydata()) for _, line in layout]
    for index, (box, path) in enumerate(zip(boxes, paths)):
        for other in boxes[index + 1:]:
            assert not box.overlaps(other)
        if force_congestion:
            continue
        for other in boxes:
            assert not any(segment_intersects_box(a, b, other) for a, b in pairwise(path))
        for other in paths[index + 1:]:
            assert not any(segments_conflict(a, b, c, d) for a, b in pairwise(path) for c, d in pairwise(other))


def test_callouts_accept_model_edge_crossings_when_drawing_is_full():
    bounds = Bbox.from_extents(0, 0, 160, 80)
    segments = np.array([((x, 0.), (x, 80.)) for x in range(0, 161, 2)])
    anchors = np.array(((80., 40.),))
    layout, quality = place_callouts(anchors, np.array(((40., 12.),)), bounds, segments, [])
    assert len(layout) == 1 and 2 <= len(layout[0][1]) <= 3
    assert quality[3] > 0
    assert np.array_equal(layout[0][1][0], anchors[0])


def test_callouts_return_best_layout_even_when_text_cannot_fit():
    anchors = np.array(((40., 15.), (60., 15.)))
    layout, quality = place_callouts(
        anchors, np.array(((90., 20.), (90., 20.))), Bbox.from_extents(0, 0, 100, 30), [], [],
    )
    assert len(layout) == 2 and quality[0] > 0
    assert all(2 <= len(route) <= 3 for _position, route in layout)


def test_nearby_origins_can_diverge_but_cannot_cross_further_along_the_lines():
    assert not segments_conflict(np.array((0., 0.)), np.array((50., 50.)),
                                 np.array((1., 0.)), np.array((50., -50.)))
    assert segments_conflict(np.array((0., 0.)), np.array((100., 0.)),
                             np.array((0., 1.)), np.array((100., -9.)))


def test_one_bend_improves_a_crowded_layout_without_introducing_collisions():
    anchors = np.array(((164.88, 95.68), (167.86, 69.85), (134.66, 87.59), (152.17, 75.47),
                        (158.45, 97.64), (161.2, 93.63), (118.74, 112.34)))
    sizes = np.tile((55., 13.), (len(anchors), 1))
    segments = np.array((((60., 55.), (190., 55.)), ((190., 55.), (190., 135.)),
                         ((190., 135.), (60., 135.)), ((60., 135.), (60., 55.))))
    bounds = Bbox.from_extents(0, 0, 300, 200)
    _straight, straight_quality = place_callouts(anchors, sizes, bounds, segments, [], allow_bend=False)
    layout, quality = place_callouts(anchors, sizes, bounds, segments, [])
    assert quality[:4] == (0, 0, 0, 0)
    assert quality < straight_quality
    assert any(len(route) == 3 for _position, route in layout)
    assert all(2 <= len(route) <= 3 for _position, route in layout)
    boxes = [Bbox.from_extents(*(position - size / 2), *(position + size / 2))
             for (position, _route), size in zip(layout, sizes)]
    for index, (_position, route) in enumerate(layout):
        assert np.array_equal(route[0], anchors[index])
        if len(route) == 3:
            assert route[-1, 1] == route[-2, 1]
        assert all(not boxes[index].overlaps(other) for other in boxes[index + 1:])
        assert not any(segment_intersects_box(a, b, box) for a, b in pairwise(route) for box in boxes)
        for _point, other in layout[index + 1:]:
            assert not any(segments_conflict(a, b, c, d) for a, b in pairwise(route) for c, d in pairwise(other))
