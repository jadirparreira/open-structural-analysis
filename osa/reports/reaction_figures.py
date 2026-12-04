"""Vector reaction diagrams using the same force and moment symbols as the app."""
from copy import copy
from pathlib import Path

import numpy as np

from osa.domain import Action, Node

from . import figures
from .action_figures import _ActionMeshCollector, _add_nonoverlapping_labels, _cell_points

COMPONENTS = (
    ('RXN_FX', 'Força Rx', 'kN'), ('RXN_FY', 'Força Ry', 'kN'), ('RXN_FZ', 'Força Rz', 'kN'),
    ('RXN_MX', 'Momento Mx', 'kN·m'), ('RXN_MY', 'Momento My', 'kN·m'), ('RXN_MZ', 'Momento Mz', 'kN·m'),
)


def support_reactions(model, result):
    """Keep all six concomitant components, including zero and distributed supports."""
    keys = [item[0] for item in COMPONENTS]
    coordinates = {
        name: node['coordinates']
        for plate in result.plate_results.values() for name, node in plate.get('nodes', {}).items()
        if 'coordinates' in node
    }
    rows = []
    for name, values in result.node_results.items():
        if not all(key in values for key in keys):
            continue
        reactions = tuple(float(values[key]) for key in keys)
        node = model.nodes.get(name)
        if not (node is not None and any(node.supports)) and not any(abs(value) > 1e-8 for value in reactions):
            continue
        point = (node.x, node.y, node.z) if node is not None else coordinates.get(name)
        rows.append((name, point, reactions))
    return sorted(rows, key=lambda row: (0, int(row[0][1:])) if row[0].startswith('N') and row[0][1:].isdigit()
                  else (1, row[0]))


def render_support_reactions(model, result, destination, component):
    """Draw one signed global component with node IDs and readable value callouts."""
    import matplotlib
    from matplotlib.collections import LineCollection, PolyCollection

    from osa.rendering.action_renderer import ActionRenderer

    rows = [(name, point, values[component]) for name, point, values in support_reactions(model, result)
            if point is not None]
    if not rows:
        return None
    axis = 'XYZ'[component % 3]
    color = ('#c0392b', '#1e8449', '#2b3fc4')[component % 3]
    kind = 'node_force_' if component < 3 else 'node_moment_'
    view_model = copy(model)
    view_model.nodes = dict(model.nodes)
    view_model.actions = {}
    for name, point, value in rows:
        view_model.nodes.setdefault(name, Node(name, *point))
        # Do not draw an arrow for a value that rounds to zero in the diagram.
        if abs(value) >= 0.0005:
            view_model.actions[name] = Action(name, kind + axis, name, (value,), result.load_reference)
    collector = _ActionMeshCollector()
    renderer = ActionRenderer()
    renderer.COLOR = color
    renderer.render(collector, view_model)
    view = figures.VIEWS['iso_se']
    polylines, plates = figures._member_polylines(model), figures._plate_polygons(model)
    model_lines = [view.project(line) for _name, line, _values in polylines]
    surfaces = [view.project(line[:-1]) for line, _values in plates]
    strokes, faces, groups = [], [], [*model_lines, *surfaces, view.project(np.asarray([row[1] for row in rows]))]
    for mesh, mesh_color, opacity, width in collector.meshes:
        for cell in _cell_points(mesh, getattr(mesh, 'faces', ())):
            faces.append((view.project(cell), mesh_color, opacity))
        for cell in _cell_points(mesh, getattr(mesh, 'lines', ())):
            strokes.append((view.project(cell), mesh_color, width))
        if mesh.n_points:
            groups.append(view.project(np.asarray(mesh.points)))
    all_points = np.vstack(groups)
    span = np.ptp(all_points, axis=0)
    with matplotlib.rc_context(figures._RC):
        figure = figures._figure(float(span[1] / span[0]) if span[0] else 0.8, max_height_cm=9)
        axes = figures._setup_axes(figure, all_points, colorbar=False)
        figures._draw_model_elements(axes, model, view, polylines, plates, color_override='#c9d1d9')
        figures._draw_supports(axes, model, view)
        if faces:
            axes.add_collection(PolyCollection(
                [face for face, _color, _opacity in faces], facecolors=[c for _face, c, _opacity in faces],
                edgecolors='none', zorder=3,
            ))
        if strokes:
            axes.add_collection(LineCollection(
                [line for line, _color, _width in strokes], colors=[c for _line, c, _width in strokes],
                linewidths=0.9, zorder=4,
            ))
        labels = [
            (view.project(np.asarray([point]))[0],
             f'{name}: {figures._decimal(round(value, 3) or 0.0, 3)} {COMPONENTS[component][2]}')
            for name, point, value in rows
        ]
        _add_nonoverlapping_labels(
            figure, axes, labels, model_lines + [line for line, _c, _w in strokes], surfaces,
        )
        figures._draw_triad(figure, view)
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(target, format=target.suffix.lstrip('.') or 'pdf')
    return {'unit': COMPONENTS[component][2], 'supports': len(rows)}
