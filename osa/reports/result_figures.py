"""Analysis force diagrams for the general report, using the model view conventions."""
from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from osa.rendering.analysis_diagrams import PLATE_FIELDS
from osa.rendering.result_color_map import RESULT_COLOR_STOPS, result_colors
from osa.rendering.result_renderer import ResultRenderer

from . import figures
from .action_figures import _add_nonoverlapping_labels

# Keep the same order, units, local axes and signs as the analysis palette.
BAR_RESULT_DIAGRAMS = tuple(ResultRenderer.DIAGRAMS)
PLATE_RESULT_DIAGRAMS = tuple(PLATE_FIELDS)


def _bar_diagram_data(model, result, diagram):
    key, axis_index, unit, display_sign, geometry_sign = ResultRenderer.DIAGRAMS[diagram]
    from osa.domain.member_axes import member_basis

    rows = []
    for name, values in result.member_results.items():
        bar = model.bars.get(name)
        samples = values.get('samples', ())
        if bar is None or len(samples) < 2:
            continue
        start, end = model.nodes.get(bar.start_node), model.nodes.get(bar.end_node)
        if start is None or end is None:
            continue
        basis = member_basis(start, end, bar.rotation)
        if basis is None:
            continue
        local_x, local_y, local_z = np.asarray(basis)
        origin = np.array((start.x, start.y, start.z))
        baseline = origin + np.array([sample['x'] for sample in samples])[:, None] * local_x
        display = np.array([ResultRenderer._display_value(sample.get(key, 0) * display_sign) for sample in samples])
        geometry = np.array([ResultRenderer._display_value(sample.get(key, 0) * geometry_sign) for sample in samples])
        rows.append((bar, baseline, (local_y, local_z)[axis_index - 1], display, geometry))
    return rows, unit


def render_bar_diagram(model, result, destination, diagram, *, view=None):
    """Signed force bands over the analytic model; sampled values remain in kN/kN·m."""
    import matplotlib
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.lines import Line2D

    rows, unit = _bar_diagram_data(model, result, diagram)
    if not rows:
        return None
    view = view or figures.VIEWS['iso']
    maximum = max(float(np.abs(values).max()) for _, _, _, values, _ in rows)
    scale = ResultRenderer.MAX_HEIGHT / maximum if maximum else 0
    curves = [base + axis * geometry[:, None] * scale for _, base, axis, _, geometry in rows]
    projected = view.project(np.vstack([figures._model_points(model), *curves]))
    span = np.ptp(projected, axis=0)
    aspect = float(span[1] / span[0]) if span[0] else 0.6
    positive, negative = ResultRenderer.POSITIVE_COLOR, ResultRenderer.NEGATIVE_COLOR
    with matplotlib.rc_context(figures._RC):
        figure = figures._figure(aspect, max_height_cm=9.0)
        axes = figures._setup_axes(figure, projected, colorbar=False, bottom=0.09)
        members, plates = figures._member_polylines(model), figures._plate_polygons(model)
        figures._draw_model_elements(
            axes, model, view, members, plates,
            color_override='#c9d1d9',
        )
        polygons, colors, outlines = [], [], []
        extremes = {}
        for (bar, baseline, axis, values, geometry), curve in zip(rows, curves, strict=True):
            for index in range(len(values) - 1):
                # Split zero crossings so both signs retain the analysis colors.
                fractions = [0., 1.]
                first, second = values[index:index + 2]
                if first * second < 0:
                    fractions.insert(1, float(first / (first - second)))
                for low, high in pairwise(fractions):
                    limits = np.array([low, high])[:, None]
                    base = baseline[index] + limits * (baseline[index + 1] - baseline[index])
                    top = curve[index] + limits * (curve[index + 1] - curve[index])
                    polygon = view.project(np.vstack((base, top[::-1])))
                    polygons.append(polygon)
                    colors.append(negative if first + (second - first) * (low + high) / 2 < 0 else positive)
                    outlines.append(view.project(top))
            # Label only the global positive and negative extremes of the diagram.
            # The full field remains visible without repeating values on every bar.
            for kind, index in (('máx.', int(np.argmax(values))), ('mín.', int(np.argmin(values)))):
                value = float(values[index])
                if (kind == 'máx.' and value <= 0) or (kind == 'mín.' and value >= 0):
                    continue
                current = extremes.get(kind)
                if current is None or abs(value) > abs(current[0]):
                    extremes[kind] = (value, curve[index])
        axes.add_collection(PolyCollection(polygons, facecolors=colors, edgecolors='none', alpha=0.22, zorder=2))
        axes.add_collection(LineCollection(outlines, colors=colors, linewidths=0.7, zorder=3))
        legend = axes.legend(
            handles=[Line2D([], [], color=positive, label='Positivo'), Line2D([], [], color=negative, label='Negativo')],
            loc='upper center', bbox_to_anchor=(0.5, 0), ncol=2, frameon=False, fontsize=7,
        )
        FigureCanvasAgg(figure)
        figure.canvas.draw()
        legend_box = legend.get_window_extent(figure.canvas.get_renderer()).padded(3)
        legend_corners = axes.transData.inverted().transform(np.array((
            (legend_box.x0, legend_box.y0), (legend_box.x1, legend_box.y0),
            (legend_box.x1, legend_box.y1), (legend_box.x0, legend_box.y1),
        )))
        labels = [(view.project(np.array([position]))[0],
                   f'{kind} {ResultRenderer._format_value(value, unit)}')
                  for kind, (value, position) in extremes.items()]
        model_lines = [view.project(points) for _name, points, _values in members]
        model_surfaces = [view.project(points[:-1]) for points, _values in plates]
        _add_nonoverlapping_labels(
            figure, axes, labels,
            [*model_lines, *outlines], [*model_surfaces, *polygons, legend_corners],
        )
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination, format=destination.suffix.lstrip('.') or 'pdf')
    values = np.concatenate([values for _, _, _, values, _ in rows])
    return {'min': float(values.min()), 'max': float(values.max()), 'unit': unit}


def _plate_surfaces(model, result, diagram):
    """Bilinear FE interpolation with nodal averaging within each plate, as in analysis."""
    from osa.analysis.plate_postprocessing import enrich_plate_result

    surfaces, plate_results = [], {}
    for name, original in result.plate_results.items():
        plate = model.plates.get(name)
        if plate is None:
            continue
        plate_result = enrich_plate_result(original, plate=plate)
        samples = ResultRenderer._plate_element_values(plate_result, diagram)
        nodes = plate_result.get('nodes', {})
        node_names = tuple(nodes)
        node_index = {name: index for index, name in enumerate(node_names)}
        sums, counts, rows = {}, {}, []
        for element_name, (center, nodal) in samples.items():
            names = plate_result['elements'][element_name].get('nodes', ())
            if len(names) != 4 or any(name not in nodes for name in names):
                continue
            for node, value in zip(names, nodal, strict=True):
                sums[node] = sums.get(node, 0.) + value
                counts[node] = counts.get(node, 0) + 1
            rows.append((tuple(node_index[node] for node in names), names, center, nodal))
        if not rows:
            continue
        coordinates = np.array([nodes[name]['coordinates'] for name in node_names])
        rows = [(quad, names, center, tuple(sums[name] / counts[name] for name in names))
                for quad, names, center, _ in rows]
        surfaces.append(ResultRenderer._refine_plate_result_surface(coordinates, rows))
        plate_results[name] = plate_result
    return surfaces, SimpleNamespace(plate_results=plate_results)


def _clip_scalar_polygon(points, values, threshold, *, above):
    """Clip one 3D polygon at a linearly interpolated scalar contour."""
    kept_points, kept_values = [], []
    for index in range(len(points)):
        first, second = points[index - 1], points[index]
        low, high = values[index - 1], values[index]
        first_inside = low >= threshold if above else low <= threshold
        second_inside = high >= threshold if above else high <= threshold
        if first_inside != second_inside:
            fraction = (threshold - low) / (high - low)
            kept_points.append(first + fraction * (second - first))
            kept_values.append(threshold)
        if second_inside:
            kept_points.append(second)
            kept_values.append(high)
    return np.asarray(kept_points), np.asarray(kept_values)


def _plate_contour_polygons(surface, value_range):
    """Interpolate the band boundaries rather than coloring entire refined cells."""
    quads = np.asarray(surface.faces).reshape(-1, 5)[:, 1:]
    triangles = np.concatenate((quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]))
    points = surface.points[triangles]
    values = np.asarray(surface.point_data['result_value'])[triangles]
    low, high = value_range
    if high - low <= 1e-12:
        return list(points), list(result_colors(values.mean(axis=1), value_range) / 255.)
    thresholds = np.linspace(low, high, len(RESULT_COLOR_STOPS) + 1)
    bands = np.clip(((values - low) / (high - low) * len(RESULT_COLOR_STOPS)).astype(int), 0, len(RESULT_COLOR_STOPS) - 1)
    uniform = bands.min(axis=1) == bands.max(axis=1)
    polygons = list(points[uniform])
    colors = list(result_colors(values[uniform].mean(axis=1), value_range) / 255.)
    palette = result_colors((thresholds[:-1] + thresholds[1:]) / 2, value_range) / 255.
    for triangle_points, triangle_values, triangle_bands in zip(points[~uniform], values[~uniform], bands[~uniform], strict=True):
        for band in range(int(triangle_bands.min()), int(triangle_bands.max()) + 1):
            clipped_points, clipped_values = _clip_scalar_polygon(
                triangle_points, triangle_values, thresholds[band], above=True,
            )
            if len(clipped_points) < 3:
                continue
            clipped_points, _ = _clip_scalar_polygon(
                clipped_points, clipped_values, thresholds[band + 1], above=False,
            )
            if len(clipped_points) >= 3:
                polygons.append(clipped_points)
                colors.append(palette[band])
    return polygons, colors


def render_plate_diagram(model, result, destination, diagram, *, view=None):
    """Plate force/stress contours with the analysis spectrum and local sign conventions."""
    import matplotlib
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.colors import ListedColormap

    surfaces, available_result = _plate_surfaces(model, result, diagram)
    if not surfaces:
        return None
    view = view or figures.default_view(model)
    unit = PLATE_FIELDS[diagram][2]
    values = np.concatenate([surface.point_data['result_value'] for surface in surfaces])
    value_range = float(values.min()), float(values.max())
    points = np.vstack([figures._model_points(model), *[surface.points for surface in surfaces]])
    projected = view.project(points)
    span = np.ptp(projected, axis=0)
    aspect = float(span[1] / span[0]) if span[0] else 0.6
    towards_camera = -view.axes()[2]
    polygons, colors, depths = [], [], []
    for surface in surfaces:
        bands, band_colors = _plate_contour_polygons(surface, value_range)
        polygons.extend(view.project(points) for points in bands)
        colors.extend(band_colors)
        depths.extend(float((points @ towards_camera).mean()) for points in bands)
    order = np.argsort(depths, kind='stable')
    with matplotlib.rc_context(figures._RC):
        figure = figures._figure(aspect / 0.85, max_height_cm=9.0)
        axes = figures._setup_axes(figure, projected, colorbar=False)
        axes.set_position((0.01, 0.04, 0.83, 0.94))
        # Fine contour faces are rasterized at print resolution; outlines and labels stay vector.
        axes.add_collection(PolyCollection(
            [polygons[index] for index in order], facecolors=np.asarray(colors)[order],
            edgecolors='none', antialiased=False, zorder=1, rasterized=True,
        ))
        plate_polygons = figures._plate_polygons(model, available_result, 0)
        members = figures._member_polylines(model)
        radius = max(float(span.max()), 1e-6) / (figure.get_figwidth() * 72 * 0.83) * 0.85
        edges = figures._visible_plate_edges(
            figures._deformed_plate_edges(available_result, 0), members, plate_polygons, view, radius,
        )
        for boundary in (False, True):
            segments = [view.project(points) for points, _, is_boundary in edges if is_boundary == boundary]
            if segments:
                axes.add_collection(LineCollection(
                    segments, colors='#57606a' if boundary else '#c9d1d9',
                    linewidths=0.55 if boundary else 0.15, zorder=2,
                ))
        member_edges = [(points[[0, -1]], 0., True) for _, points, _ in members]
        visible = figures._visible_plate_edges(member_edges, [], plate_polygons, view, radius)
        if visible:
            axes.add_collection(LineCollection(
                [view.project(points) for points, _, _ in visible], colors='#57606a', linewidths=0.8, zorder=3,
            ))
        figures._draw_result_scale(figure, ListedColormap(RESULT_COLOR_STOPS), value_range, unit)
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination, format=destination.suffix.lstrip('.') or 'pdf', dpi=300)
    return {'min': value_range[0], 'max': value_range[1], 'unit': unit}
