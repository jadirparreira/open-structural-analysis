"""Vector analytical model illustrations with the application's action symbols."""
from pathlib import Path

import numpy as np

from . import figures


class _ActionMeshCollector:
    """Collect ActionRenderer meshes for vector drawing in a report figure."""

    def __init__(self):
        self.meshes = []

    def add_mesh(self, mesh, *, color, opacity=1.0, line_width=1.0, **_kwargs):
        self.meshes.append((mesh, color, float(opacity), float(line_width)))
        return object()


def _cell_points(mesh, cell_data):
    points = np.asarray(mesh.points, dtype=float)
    cells = np.asarray(cell_data, dtype=np.int64)
    offset = 0
    while offset < len(cells):
        count = int(cells[offset])
        indices = cells[offset + 1:offset + count + 1]
        offset += count + 1
        if count >= 2:
            yield points[indices]


def _group_label_positions(positions, labels, span):
    """Combine nearby labels with identical displayed values around their centroid."""
    radius = max(float(np.max(span)) * 0.18, 0.18)
    grouped = {}
    for index, (position, label) in enumerate(zip(positions, labels)):
        point = np.asarray(position, dtype=float)
        clusters = grouped.setdefault(label, [])
        cluster = next((candidate for candidate in clusters
                        if np.linalg.norm(point - candidate["center"]) <= radius
                        and np.max(np.linalg.norm(np.asarray(candidate["points"]) - point, axis=1)) <= radius * 1.7), None)
        if cluster is None:
            clusters.append({"points": [point], "indices": [index], "center": point.copy()})
            continue
        cluster["points"].append(point)
        cluster["indices"].append(index)
        cluster["center"] = np.mean(cluster["points"], axis=0)
    return [
        (cluster["center"], label, tuple(cluster["indices"]))
        for label, clusters in grouped.items()
        for cluster in clusters
    ]


def _segment_intersects_box(first, second, box):
    """Liang–Barsky segment/rectangle intersection in display coordinates."""
    dx, dy = second - first
    low, high = 0.0, 1.0
    for p, q in ((-dx, first[0] - box.x0), (dx, box.x1 - first[0]),
                 (-dy, first[1] - box.y0), (dy, box.y1 - first[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            low = max(low, ratio)
        else:
            high = min(high, ratio)
        if low > high:
            return False
    return True


def _point_in_polygon(point, polygon):
    x, y = point
    inside = False
    previous = polygon[-1]
    for current in polygon:
        x0, y0 = previous
        x1, y1 = current
        if (y0 > y) != (y1 > y):
            crossing = (x1 - x0) * (y - y0) / (y1 - y0) + x0
            if x < crossing:
                inside = not inside
        previous = current
    return inside


def _nearest_point_on_load(point, action_lines, action_surfaces):
    """Snap a label anchor onto the nearest stroke or interior of its load symbol."""
    best_point = np.asarray(point, dtype=float)
    best_distance = float("inf")
    for polygon in action_surfaces:
        if _point_in_polygon(point, polygon):
            return np.asarray(point, dtype=float)
        center = np.mean(polygon, axis=0)
        for first, second in zip(polygon, np.roll(polygon, -1, axis=0)):
            vector = second - first
            length_squared = float(np.dot(vector, vector))
            ratio = 0.0 if length_squared <= 1e-12 else float(np.dot(point - first, vector) / length_squared)
            boundary = first + np.clip(ratio, 0.0, 1.0) * vector
            candidate = boundary * 0.85 + center * 0.15
            distance = float(np.linalg.norm(candidate - point))
            if distance < best_distance:
                best_point, best_distance = candidate, distance
    for line in action_lines:
        for first, second in zip(line[:-1], line[1:]):
            vector = second - first
            length_squared = float(np.dot(vector, vector))
            ratio = 0.0 if length_squared <= 1e-12 else float(np.dot(point - first, vector) / length_squared)
            candidate = first + np.clip(ratio, 0.0, 1.0) * vector
            distance = float(np.linalg.norm(candidate - point))
            if distance < best_distance:
                best_point, best_distance = candidate, distance
    return best_point


def _add_nonoverlapping_labels(figure, axes, labels, line_obstacles, polygon_obstacles):
    """Place labels in clear space and connect each one to its load location."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.transforms import Bbox

    FigureCanvasAgg(figure)
    artists = []
    anchors = []
    for (x, y), label in labels:
        anchor = np.array((x, y), dtype=float)
        anchors.append(anchor)
        artists.append(axes.annotate(
            label, anchor, xytext=anchor, textcoords="data",
            ha="center", va="center", fontsize=6.4, zorder=8,
            arrowprops={"arrowstyle": "-", "color": "#6e7781", "lw": 0.35,
                        "shrinkA": 4, "shrinkB": 4},
            bbox={"boxstyle": "round,pad=0.18", "facecolor": "white", "edgecolor": "#d0d7de",
                  "linewidth": 0.35, "alpha": 0.88},
            annotation_clip=False, clip_on=False,
        ))
    if not artists:
        return

    figure.canvas.draw()
    renderer = figure.canvas.get_renderer()
    transform = axes.transData
    inverse = transform.inverted()
    bounds = figure.bbox
    placed = []
    screen_segments = []
    for line in line_obstacles:
        points = transform.transform(np.asarray(line, dtype=float))
        screen_segments.extend(zip(points[:-1], points[1:]))
    segments = np.asarray(screen_segments, dtype=float).reshape((-1, 2, 2))
    if len(segments):
        segment_lows = segments.min(axis=1) - 2
        segment_highs = segments.max(axis=1) + 2
    else:
        segment_lows = segment_highs = np.empty((0, 2), dtype=float)
    screen_polygons = []
    for polygon in polygon_obstacles:
        points = transform.transform(np.asarray(polygon, dtype=float))
        screen_polygons.append((points, np.min(points, axis=0), np.max(points, axis=0)))
    directions = np.array((
        (0, 1), (0, -1), (1, 0), (-1, 0),
        (1, 1), (-1, 1), (1, -1), (-1, -1),
        (2, 1), (-2, 1), (2, -1), (-2, -1),
        (1, 2), (-1, 2), (1, -2), (-1, -2),
    ), dtype=float)
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    for artist, anchor in zip(artists, anchors):
        patch = artist.get_bbox_patch()
        box = patch.get_window_extent(renderer)
        width, height = box.width, box.height
        center = transform.transform(anchor)
        offsets = [
            direction * distance
            for distance in range(20, 361, 10)
            for direction in directions
        ]
        chosen = None
        for offset in offsets:
            candidate = Bbox.from_bounds(
                center[0] + offset[0] - width / 2 - 2,
                center[1] + offset[1] - height / 2 - 2,
                width + 4, height + 4,
            )
            if (candidate.x0 < bounds.x0 or candidate.x1 > bounds.x1
                    or candidate.y0 < bounds.y0 or candidate.y1 > bounds.y1):
                continue
            if any(candidate.overlaps(previous) for previous in placed):
                continue
            padded = Bbox.from_extents(candidate.x0 - 3, candidate.y0 - 3,
                                       candidate.x1 + 3, candidate.y1 + 3)
            segment_indices = np.flatnonzero(
                (segment_highs[:, 0] >= padded.x0) & (segment_lows[:, 0] <= padded.x1)
                & (segment_highs[:, 1] >= padded.y0) & (segment_lows[:, 1] <= padded.y1)
            )
            if any(_segment_intersects_box(segments[index, 0], segments[index, 1], padded)
                   for index in segment_indices):
                continue
            blocked_by_surface = False
            corners = ((padded.x0, padded.y0), (padded.x0, padded.y1),
                       (padded.x1, padded.y0), (padded.x1, padded.y1))
            for polygon, polygon_low, polygon_high in screen_polygons:
                if (polygon_high[0] < padded.x0 or polygon_low[0] > padded.x1
                        or polygon_high[1] < padded.y0 or polygon_low[1] > padded.y1):
                    continue
                if (np.any((polygon[:, 0] >= padded.x0) & (polygon[:, 0] <= padded.x1)
                           & (polygon[:, 1] >= padded.y0) & (polygon[:, 1] <= padded.y1))
                        or any(_point_in_polygon(corner, polygon) for corner in corners)
                        or any(_segment_intersects_box(first, second, padded)
                               for first, second in zip(polygon, np.roll(polygon, -1, axis=0)))):
                    blocked_by_surface = True
                    break
            if blocked_by_surface:
                continue
            chosen = offset
            placed.append(candidate)
            break
        if chosen is None:
            # Prefer a visible callout over drawing text across a model element
            # if the available page area is exceptionally dense.
            chosen = directions[0] * 360
        artist.set_position(inverse.transform(center + chosen))
    figure.canvas.draw()


def render_action_model(model, destination, *, view=None, show_labels=True):
    """Render one analytical model and one action case as a vector PDF."""
    import matplotlib
    from matplotlib.collections import LineCollection, PolyCollection

    from osa.rendering.action_renderer import ActionRenderer

    if not any(any(float(value) != 0.0 for value in action.components)
               for action in model.actions.values()):
        return None
    view = view or figures.VIEWS["iso"]
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)

    collector = _ActionMeshCollector()
    _actors, label_positions, labels = ActionRenderer().render(collector, model)
    polylines = figures._member_polylines(model)
    plates = figures._plate_polygons(model)
    geometry_groups = [line for _, line, _ in polylines] + [line for line, _ in plates]
    projected_points = [view.project(group) for group in geometry_groups if len(group)]
    action_faces = []
    action_lines = []
    for mesh, color, opacity, line_width in collector.meshes:
        for cell in _cell_points(mesh, getattr(mesh, "faces", ())):
            action_faces.append((view.project(cell), color, opacity))
        for cell in _cell_points(mesh, getattr(mesh, "lines", ())):
            action_lines.append((view.project(cell), color, line_width))
        if mesh.n_points:
            projected_points.append(view.project(np.asarray(mesh.points, dtype=float)))
    all_points = np.vstack(projected_points or [np.zeros((1, 2))])
    span = np.ptp(all_points, axis=0)
    aspect = float(span[1] / span[0]) if span[0] else 0.6

    with matplotlib.rc_context(figures._RC):
        figure = figures._figure(aspect, max_height_cm=9.0)
        axes = figures._setup_axes(figure, all_points, colorbar=False)
        figures._draw_model_elements(
            axes, model, view, polylines, plates, cover_rendering=False,
            color_override="#c9d1d9",
        )
        if action_faces:
            axes.add_collection(PolyCollection(
                [points for points, _color, _opacity in action_faces],
                facecolors=[color for _points, color, _opacity in action_faces],
                edgecolors="none",
                alpha=0.5 if all(opacity >= 0.5 for _points, _color, opacity in action_faces) else 0.35,
                zorder=2,
            ))
        bar_segments = [view.project(points[[0, -1]]) for _name, points, _values in polylines]
        if bar_segments:
            axes.add_collection(LineCollection(
                bar_segments, colors="#24292f", linewidths=0.9, zorder=4,
            ))
        if action_lines:
            axes.add_collection(LineCollection(
                [points for points, _color, _width in action_lines],
                colors=[color for _points, color, _width in action_lines],
                linewidths=[max(0.65, width * 0.45) for _points, _color, width in action_lines],
                zorder=3,
            ))
        action_surface_points = [points for points, _color, _opacity in action_faces]
        action_line_points = [points for points, _color, _width in action_lines]
        visible_labels = []
        if show_labels:
            projected_labels = view.project(label_positions)
            load_anchors = [
                _nearest_point_on_load(point, action_line_points, action_surface_points)
                for point in projected_labels
            ]
            for center, label, indices in _group_label_positions(projected_labels, labels, span):
                anchor = min(indices, key=lambda index: np.linalg.norm(load_anchors[index] - center))
                visible_labels.append((load_anchors[anchor], label))
        model_lines = [view.project(line[[0, -1]]) for _name, line, _values in polylines]
        model_surfaces = [view.project(line[:-1]) for line, _values in plates]
        _add_nonoverlapping_labels(
            figure, axes, visible_labels,
            [*model_lines, *action_line_points], [*model_surfaces, *action_surface_points],
        )
        figure.savefig(target, format="pdf")
    return target
