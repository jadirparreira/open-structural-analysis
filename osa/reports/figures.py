"""Figuras vetoriais do laudo geradas diretamente dos dados do modelo.

As deformadas e vistas do modelo são desenhadas com matplotlib (backend
sem janela) a partir das coordenadas dos nós e dos deslocamentos amostrados
ao longo das barras, em vez de capturas de tela da interface. O resultado é
um PDF vetorial que o LaTeX inclui com qualidade de impressão.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import cos, radians, sin
from pathlib import Path

import numpy as np

from osa.rendering.result_color_map import RESULT_COLOR_STOPS

STATUS_COLORS = {"ok": "#1E8449", "fail": "#C0392B", "none": "#8c959f"}
_TEXT_WIDTH_CM = 16.6
_CM = 1.0 / 2.54

_RC = {
    "font.family": "serif",
    # O cmr10 do matplotlib não tem acentos; o STIX (incluído no matplotlib)
    # é a alternativa com Unicode completo quando não há Latin Modern/CMU.
    "font.serif": ["Latin Modern Roman", "CMU Serif", "STIXGeneral", "DejaVu Serif"],
    "mathtext.fontset": "cm",
    "axes.unicode_minus": False,
    "font.size": 8,
    "pdf.fonttype": 42,
    "svg.fonttype": "none",
}


@dataclass(frozen=True)
class View:
    """Projeção ortográfica definida por azimute e elevação da câmera (graus)."""

    azimuth: float = -55.0
    elevation: float = 28.0

    def axes(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        az, el = radians(self.azimuth), radians(self.elevation)
        towards_camera = np.array((cos(el) * cos(az), cos(el) * sin(az), sin(el)))
        forward = -towards_camera
        up_reference = np.array((0.0, 0.0, 1.0)) if abs(sin(el)) < 0.999 else np.array((0.0, 1.0, 0.0))
        right = np.cross(forward, up_reference)
        right /= np.linalg.norm(right)
        up = np.cross(right, forward)
        return right, up, forward

    def project(self, points: np.ndarray) -> np.ndarray:
        right, up, _ = self.axes()
        return np.column_stack((points @ right, points @ up))


VIEWS = {
    "iso": View(-55.0, 28.0),
    "iso_se": View(-45.0, 35.26438968),
    "top": View(-90.0, 90.0),
    "front": View(-90.0, 0.0),
    "side": View(0.0, 0.0),
    "bottom": View(90.0, -90.0),
    "east": View(0.0, 0.0),
    "west": View(180.0, 0.0),
    "north": View(90.0, 0.0),
    "south": View(-90.0, 0.0),
}


def cover_view(direction: str) -> View:
    """Camera matching one of the four detailing isometric directions."""
    return {
        "ISO-SE": View(-45.0, 35.26438968),
        "ISO-NE": View(45.0, 35.26438968),
        "ISO-NW": View(135.0, 35.26438968),
        "ISO-SW": View(-135.0, 35.26438968),
    }.get(str(direction), VIEWS["iso_se"])


def _model_points(model) -> np.ndarray:
    points = [(node.x, node.y, node.z) for node in model.nodes.values()]
    for plate in getattr(model, "plates", {}).values():
        points.extend(plate.contour)
    return np.array(points, dtype=float).reshape(-1, 3)


def default_view(model) -> View:
    """Escolhe a vista: isométrica, ou a elevação quando o modelo é plano."""
    coordinates = _model_points(model)
    if len(coordinates) == 0:
        return VIEWS["iso"]
    extent = np.ptp(coordinates, axis=0)
    size = float(extent.max()) or 1.0
    if extent[1] <= 1e-6 * size and extent[2] > 1e-6 * size:
        return VIEWS["front"]
    if extent[0] <= 1e-6 * size and extent[2] > 1e-6 * size:
        return VIEWS["side"]
    return VIEWS["iso"]


def _figure(aspect: float, max_height_cm: float = 11.5):
    from matplotlib.figure import Figure

    width = _TEXT_WIDTH_CM
    height = min(max(width * aspect, 5.0), max_height_cm)
    figure = Figure(figsize=(width * _CM, height * _CM))
    return figure


def _member_polylines(model, member_results: Mapping | None = None, scale: float = 0.0):
    """Retorna, por barra, os pontos (indeformados ou deformados) e |u| em cada ponto."""
    lines = []
    for name, bar in model.bars.items():
        start, end = model.nodes.get(bar.start_node), model.nodes.get(bar.end_node)
        if start is None or end is None:
            continue
        p0 = np.array((start.x, start.y, start.z), dtype=float)
        p1 = np.array((end.x, end.y, end.z), dtype=float)
        length = float(np.linalg.norm(p1 - p0)) or 1.0
        result = (member_results or {}).get(name)
        samples = (result or {}).get("samples") or ()
        if samples:
            fractions = np.array([float(item.get("x", 0.0)) / length for item in samples])
            displacement = np.array([
                (item.get("deflection_x", 0.0), item.get("deflection_y", 0.0), item.get("deflection_z", 0.0))
                for item in samples
            ], dtype=float)
        else:
            fractions = np.array((0.0, 1.0))
            displacement = np.zeros((2, 3))
        base = p0 + np.outer(np.clip(fractions, 0.0, 1.0), p1 - p0)
        lines.append((name, base + scale * displacement, np.linalg.norm(displacement, axis=1)))
    return lines


def _plate_polygons(model, result=None, scale: float = 0.0):
    """Contornos das placas (indeformados) ou elementos da malha deformados, com |u| por vértice."""
    polygons = []
    plate_results = getattr(result, "plate_results", None) or {} if result is not None else {}
    if result is None:
        for plate in getattr(model, "plates", {}).values():
            contour = np.array(plate.contour, dtype=float)
            if len(contour) >= 3:
                polygons.append((np.vstack((contour, contour[:1])), np.zeros(len(contour) + 1)))
        return polygons
    for plate_result in plate_results.values():
        nodes = plate_result.get("nodes", {})
        for element in plate_result.get("elements", {}).values():
            names = [name for name in element.get("nodes", ()) if name in nodes]
            if len(names) < 3:
                continue
            base = np.array([nodes[name]["coordinates"] for name in names], dtype=float)
            displacement = np.array(
                [(nodes[name].get("DX", 0.0), nodes[name].get("DY", 0.0), nodes[name].get("DZ", 0.0)) for name in names],
                dtype=float,
            )
            points = base + scale * displacement
            magnitudes = np.linalg.norm(displacement, axis=1)
            polygons.append((np.vstack((points, points[:1])), np.append(magnitudes, magnitudes[0])))
    return polygons


def _node_displacements(model, node_results: Mapping) -> dict[str, np.ndarray]:
    return {
        name: np.array((values.get("DX", 0.0), values.get("DY", 0.0), values.get("DZ", 0.0)), dtype=float)
        for name, values in node_results.items() if name in model.nodes
    }


def displacement_peak(model, result) -> tuple[float, str | None, np.ndarray | None, np.ndarray | None]:
    """Maior deslocamento total (m), onde ocorre (nó ou barra), ponto original e vetor deslocamento."""
    best, label, base, vector = 0.0, None, None, None
    for name, displacement in _node_displacements(model, result.node_results).items():
        magnitude = float(np.linalg.norm(displacement))
        if magnitude > best:
            node = model.nodes[name]
            best, label = magnitude, f"nó {name}"
            base, vector = np.array((node.x, node.y, node.z), dtype=float), displacement
    for name, points, magnitudes in _member_polylines(model, result.member_results, 1.0):
        if len(magnitudes) and float(magnitudes.max()) > best * (1.0 + 1e-9):
            index = int(magnitudes.argmax())
            start, end = model.nodes[model.bars[name].start_node], model.nodes[model.bars[name].end_node]
            fraction = index / max(len(magnitudes) - 1, 1)
            origin = np.array((start.x, start.y, start.z)) + fraction * (
                np.array((end.x, end.y, end.z)) - np.array((start.x, start.y, start.z))
            )
            best, label = float(magnitudes[index]), f"barra {name}"
            base, vector = origin, points[index] - origin
    for name, plate in (getattr(result, "plate_results", None) or {}).items():
        for node in plate.get("nodes", {}).values():
            displacement = np.array([node.get(axis, 0.0) for axis in ("DX", "DY", "DZ")])
            magnitude = float(np.linalg.norm(displacement))
            if magnitude > best * (1.0 + 1e-9):
                best, label = magnitude, f"placa {name}"
                base, vector = np.array(node["coordinates"], dtype=float), displacement
    return best, label, base, vector


def max_displacement(model, result) -> tuple[float, str | None]:
    """Maior deslocamento total (m) e onde ocorre."""
    value, label, *_ = displacement_peak(model, result)
    return value, label


def nice_scale_factor(model, max_displacement_m: float, target_ratio: float = 0.06) -> float:
    """Fator de escala "redondo" para o maior deslocamento ocupar ~6 % do modelo."""
    coordinates = _model_points(model)
    size = float(np.ptp(coordinates, axis=0).max()) if len(coordinates) else 1.0
    if max_displacement_m <= 0.0 or size <= 0.0:
        return 1.0
    raw = target_ratio * size / max_displacement_m
    magnitude = 10.0 ** np.floor(np.log10(raw))
    for step in (1.0, 2.0, 5.0, 10.0):
        if raw <= step * magnitude * 1.5:
            return float(step * magnitude)
    return float(10.0 * magnitude)


def _decimal(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


def _setup_axes(figure, projected: np.ndarray, colorbar: bool, bottom: float | None = None):
    bottom = bottom if bottom is not None else 0.17 if colorbar else 0.02
    axes = figure.add_axes((0.01, bottom, 0.98, 0.98 - bottom))
    axes.set_axis_off()
    axes.set_aspect("equal", adjustable="datalim")
    if len(projected):
        # Com aspecto igual, só os limites de dados são informados; o
        # matplotlib ajusta o outro eixo sem avisos de limites conflitantes.
        low, high = projected.min(axis=0), projected.max(axis=0)
        margin = 0.04 * float(np.maximum(high - low, 1e-6).max())
        axes.update_datalim(np.array((low - margin, high + margin)))
        axes.autoscale_view()
    return axes


def _draw_triad(figure, view: View) -> None:
    """Pequeno sistema de eixos globais no canto inferior esquerdo."""
    triad = figure.add_axes((0.005, 0.005, 0.07, 0.12))
    triad.set_axis_off()
    triad.set_aspect("equal")
    triad.set_xlim(-1.3, 1.3)
    triad.set_ylim(-1.3, 1.3)
    origin = np.zeros(2)
    for vector, label, color in (
        ((1.0, 0.0, 0.0), "X", "#C0392B"), ((0.0, 1.0, 0.0), "Y", "#1E8449"), ((0.0, 0.0, 1.0), "Z", "#2b3fc4"),
    ):
        tip = view.project(np.array([vector], dtype=float))[0]
        if np.linalg.norm(tip) < 0.15:
            triad.plot([0], [0], marker="o", markersize=2.5, color=color)
            triad.text(0.15, 0.15, label, color=color, fontsize=6)
            continue
        triad.annotate(
            "", xy=tip, xytext=origin,
            arrowprops={"arrowstyle": "-|>", "color": color, "lw": 0.8, "mutation_scale": 6},
        )
        triad.text(*(tip * 1.25), label, color=color, fontsize=6, ha="center", va="center")


def _analytical_symbols(model, polylines, support_mesh):
    """Use the interactive model's node restraints and local end indicators."""
    from osa.rendering.batched_renderer import BatchedMemberRenderer, BatchedNodeRenderer
    from osa.rendering.elastic_support_overlay import ElasticSupportOverlay
    from osa.rendering.local_axes_renderer import LocalAxesRenderer

    radius = 0.05
    if support_mesh is None:
        support_mesh = BatchedNodeRenderer(glyphs=True).build_supports(model, radius)
    releases, springs = [], []
    for name, line, _ in polylines:
        member = model.bars[name]
        if member.tension_only:
            continue
        if any(member.releases):
            basis = LocalAxesRenderer.basis(
                model.nodes[member.start_node], model.nodes[member.end_node], rotation=member.rotation,
            )
            if basis is not None:
                BatchedMemberRenderer._append_release_polylines(
                    releases, line[0], line[-1], member.releases, radius, basis,
                )
        springs.extend(ElasticSupportOverlay._member_end_positions(
            member, model.nodes, radius, follow_section=False,
        ))
    return support_mesh, releases, springs


def _draw_end_symbols(axes, view, releases, springs, visibility):
    from matplotlib.collections import LineCollection

    clear = []
    for line in releases:
        projected = view.project(line)
        depths = line @ visibility.direction
        # An edge-on loop can have two depths at the same projected point.
        edge_on = len(line) > 2 and np.linalg.matrix_rank(projected - projected[0], tol=1e-9) < 2
        step = 1 if edge_on else len(line) - 1
        for i in range(0, len(line) - 1, step):
            stroke = projected[i:i + step + 1]
            mask = visibility.clip(stroke, depths[i:i + step + 1], 0.5)
            if mask is False:
                continue
            if mask is None:
                clear.append(stroke)
                continue
            artist = LineCollection([stroke], colors="black", linewidths=0.85, capstyle="round", zorder=5)
            axes.add_collection(artist, autolim=False)
            artist.set_clip_path(mask, axes.transData)
    if clear:
        axes.add_collection(LineCollection(
            clear, colors="black", linewidths=0.85, capstyle="round", zorder=5,
        ), autolim=False)
    if not springs:
        return
    from matplotlib.offsetbox import AnnotationBbox, OffsetImage
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    icon = Path(__file__).parents[1] / "resources" / "icons" / "elastic-support.svg"
    image = QImage(96, 96, QImage.Format.Format_RGBA8888)
    image.fill(0)
    with QPainter(image) as painter:
        QSvgRenderer(str(icon)).render(painter)
    rgba = np.frombuffer(image.bits(), dtype=np.uint8).reshape(96, 96, 4).copy()
    for point, spring in zip(view.project(np.asarray(springs)), springs):
        clip = visibility.clip(point[None, :], np.array([spring @ visibility.direction]), 5.0)
        if clip is False:
            continue
        icon = OffsetImage(rgba, zoom=0.1)
        axes.add_artist(AnnotationBbox(icon, point, frameon=False, pad=0, zorder=6))
        if clip is not None:
            icon.image.set_clip_path(clip, axes.transData)


def _draw_supports(axes, model, view: View) -> None:
    supported = [
        (node.x, node.y, node.z) for node in model.nodes.values()
        if any(node.supports) or any(value > 0.0 for value in getattr(node, "support_stiffness", ()))
    ]
    if supported:
        projected = view.project(np.array(supported, dtype=float))
        axes.scatter(
            projected[:, 0], projected[:, 1], marker="^", s=9, facecolors="none",
            edgecolors="#57606a", linewidths=0.5, zorder=4,
        )


def _deformed_plate_edges(result, scale):
    """Unique FE edges, identifying plate boundaries by their element incidence."""
    edges = []
    for plate in (getattr(result, "plate_results", None) or {}).values():
        nodes = plate.get("nodes", {})
        incidence = {}
        for element in plate.get("elements", {}).values():
            names = element.get("nodes", ())
            if len(names) < 3 or any(name not in nodes for name in names):
                continue
            for first, second in zip(names, (*names[1:], names[0])):
                key = tuple(sorted((first, second)))
                incidence[key] = incidence.get(key, 0) + 1
        for names, count in incidence.items():
            base = np.array([nodes[name]["coordinates"] for name in names], dtype=float)
            displacement = np.array([
                [nodes[name].get(axis, 0.0) for axis in ("DX", "DY", "DZ")] for name in names
            ])
            edges.append((base + scale * displacement, float(np.linalg.norm(displacement, axis=1).mean()), count == 1))
    return edges


def _draw_model_elements(
    axes, model, view, polylines, plates, *, member_status=None, cover_rendering=True, color_override=None, member_colors=None,
):
    """Shared analytic geometry and element colors for report figures."""
    from matplotlib.collections import LineCollection
    from matplotlib.colors import to_rgb, to_rgba
    from matplotlib.patches import Polygon

    for index, (line, _values) in enumerate(plates):
        plate_color = (
            list(getattr(model, "plates", {}).values())[index].color
            if cover_rendering else "#d0d7de"
        )
        face_color = color_override or plate_color
        edge_color = tuple(channel * 0.65 for channel in to_rgb(face_color))
        axes.add_patch(Polygon(
            view.project(line[:-1]), closed=True,
            facecolor=to_rgba(face_color, 0.6), edgecolor=edge_color,
            linewidth=0.5, zorder=0,
        ))
    segments, colors = [], []
    for name, line, _ in polylines:
        segments.append(view.project(line[[0, -1]]))
        if member_colors is not None:
            colors.append(member_colors[name])
        elif member_status:
            colors.append(STATUS_COLORS.get(member_status.get(name, "none"), "#24292f"))
        else:
            colors.append(
                getattr(model.bars.get(name), "color", "#24292f")
                if cover_rendering else "#24292f"
            )
    if segments:
        axes.add_collection(LineCollection(segments, colors=color_override or colors, linewidths=1.0, capstyle="round"))


def _visible_plate_edges(edges, member_lines, plate_polygons, view, line_radius):
    """Clip mesh lines against surfaces and member strokes closer to the camera."""
    from osa.rendering.detailing_2d import projected_visible_intervals

    towards_camera = -view.axes()[2]
    triangles = []
    for polygon, _ in plate_polygons:
        points = polygon[:-1]
        projected, depths = view.project(points), points @ towards_camera
        for index in range(1, len(points) - 1):
            ids = [0, index, index + 1]
            triangles.append((projected[ids], depths[ids]))
    for _, points, _ in member_lines:
        projected, depths = view.project(points), points @ towards_camera
        for index, (first, second) in enumerate(zip(projected[:-1], projected[1:])):
            direction = second - first
            length = np.linalg.norm(direction)
            if length < 1e-12:
                continue
            offset = np.array([-direction[1], direction[0]]) / length * line_radius
            corners = np.array([first + offset, second + offset, second - offset, first - offset])
            values = depths[[index, index + 1, index + 1, index]]
            for ids in ([0, 1, 2], [0, 2, 3]):
                triangles.append((corners[ids], values[ids]))
    if not triangles:
        return edges
    triangle_points = np.array([points for points, _ in triangles])
    low, high = triangle_points.min(axis=1), triangle_points.max(axis=1)
    visible = []
    for points, magnitude, boundary in edges:
        projected, depths = view.project(points), points @ towards_camera
        candidates = np.flatnonzero(np.all(high >= projected.min(axis=0), axis=1)
                                    & np.all(low <= projected.max(axis=0), axis=1))
        intervals = projected_visible_intervals(
            projected[0], projected[1], depths[0], depths[1],
            [triangles[index] for index in candidates],
        )
        for start, end in intervals:
            clipped = points[0] + np.array([start, end])[:, None] * (points[1] - points[0])
            visible.append((clipped, magnitude, boundary))
    return visible


def _draw_result_scale(figure, colormap, value_range, unit, *, band_labels=None):
    """The analysis view's discrete vertical spectrum and rounded ends."""
    from matplotlib.patches import FancyBboxPatch

    axes = figure.add_axes((0.935, 0.13, 0.025, 0.72))
    axes.set_xlim(0, 1)
    axes.set_ylim(0, 1)
    count = len(band_labels) if band_labels else len(RESULT_COLOR_STOPS)
    bands = axes.imshow(
        np.arange(count).reshape(-1, 1), cmap=colormap,
        interpolation="nearest", origin="lower", aspect="auto",
        extent=(0, 1, 0, 1), vmin=0, vmax=count - 1,
    )
    # Compensate the axes aspect to keep the rounding equal in both directions.
    box = axes.get_window_extent()
    clip = FancyBboxPatch(
        (0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.45",
        mutation_aspect=box.width / box.height, transform=axes.transAxes,
    )
    bands.set_clip_path(clip)
    axes.set_xticks([])
    if band_labels:
        ticks = (np.arange(count) + 0.5) / count
        labels = band_labels
    else:
        ticks = np.linspace(0, 1, 9)
        labels = [_decimal(value, 3) for value in np.linspace(*value_range, 9)]
    axes.set_yticks(ticks, labels=labels, fontsize=6.5, fontweight="normal")
    axes.tick_params(axis="y", length=0, pad=5)
    for spine in axes.spines.values():
        spine.set_visible(False)
    axes.set_title(unit, fontsize=7, fontweight="normal", pad=5)
    return axes


def render_verification_model(model, destination: Path, member_colors: Mapping[str, str]) -> None:
    import matplotlib
    from matplotlib.colors import ListedColormap
    from osa.verification.utilization_colors import (
        UNAVAILABLE_UTILIZATION_COLOR, UTILIZATION_COLOR_BANDS, UTILIZATION_LIMIT_COLOR,
    )

    view = default_view(model)
    members = _member_polylines(model)
    plates = _plate_polygons(model)
    lines = [line for _, line, _ in members] + [line for line, _ in plates]
    projected = np.vstack([view.project(line) for line in lines] or [np.zeros((1, 2))])
    width, height = np.ptp(projected, axis=0)
    with matplotlib.rc_context(_RC):
        figure = _figure(max(0.45, height / width / 0.85 if width else 0.6), max_height_cm=9.0)
        axes = _setup_axes(figure, projected, colorbar=False)
        axes.set_position((0.01, 0.04, 0.81, 0.94))
        _draw_model_elements(axes, model, view, members, plates, member_colors=member_colors, cover_rendering=False)
        colors = [UNAVAILABLE_UTILIZATION_COLOR, *UTILIZATION_COLOR_BANDS, UTILIZATION_LIMIT_COLOR]
        labels = ["N/D", *(f"{i}–<{i + 10}" for i in range(0, 100, 10)), "≥100"]
        _draw_result_scale(figure, ListedColormap(colors), None, "%", band_labels=labels)
        if view.elevation < 89.0:
            _draw_triad(figure, view)
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination)


def render_deformed_shape(
    model,
    result,
    destination: str | Path,
    *,
    scale: float | None = None,
    view: View | None = None,
    show_undeformed: bool = False,
    show_max_displacement: bool = True,
) -> dict[str, float | str | None]:
    """Desenha a deformada de uma combinação colorida pelo deslocamento total (mm)."""
    import matplotlib
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.colors import ListedColormap, Normalize

    from .action_figures import _add_nonoverlapping_labels

    view = view or default_view(model)
    maximum_m, maximum_label, peak_base, peak_vector = displacement_peak(model, result)
    scale = float(scale) if scale else 50.0
    original_members = _member_polylines(model) if show_undeformed else []
    original_plates = _plate_polygons(model) if show_undeformed else []
    undeformed = original_members + [("", points, values) for points, values in original_plates]
    deformed_plates = _plate_polygons(model, result, scale)
    plate_edges = _deformed_plate_edges(result, scale)
    deformed = _member_polylines(model, result.member_results, scale)
    point_groups = [points for _, points, _ in undeformed + deformed]
    point_groups.extend(points for points, _, _ in plate_edges)
    point_groups.extend(points for points, _values in deformed_plates)
    all_points = np.vstack(point_groups or [np.zeros((1, 3))])
    projected_all = view.project(all_points)
    span = np.ptp(projected_all, axis=0)
    aspect = float(span[1] / span[0]) if span[0] > 0 else 0.6

    maximum_mm = maximum_m * 1000.0
    colormap = ListedColormap(RESULT_COLOR_STOPS, name="osa_deslocamentos")
    norm = Normalize(vmin=0.0, vmax=maximum_mm if maximum_mm > 0 else 1.0)

    with matplotlib.rc_context(_RC):
        figure = _figure(aspect / 0.85, max_height_cm=9.0)
        axes = _setup_axes(figure, projected_all, colorbar=False)
        axes.set_position((0.01, 0.04, 0.83, 0.94))
        # Stroke width in drawing coordinates, including clearance for the mesh stroke.
        line_radius = max(float(span.max()), 1e-6) / (figure.get_figwidth() * 72 * 0.83) * 0.85
        plate_edges = _visible_plate_edges(
            plate_edges, original_members + deformed,
            deformed_plates, view, line_radius,
        )
        if show_undeformed:
            _draw_model_elements(
                axes, model, view, original_members, original_plates, color_override="#c9d1d9",
            )
        if deformed_plates:
            camera = -view.axes()[2]
            order = np.argsort([np.mean(points[:-1] @ camera) for points, _values in deformed_plates])
            faces = [view.project(deformed_plates[index][0][:-1]) for index in order]
            axes.add_collection(PolyCollection(faces, facecolors="#c9d1d9", edgecolors="none", alpha=0.6, zorder=0))
        segments, values = [], []
        for _, points, magnitudes in deformed:
            projected = view.project(points)
            segments.append(np.stack((projected[:-1], projected[1:]), axis=1))
            values.append(0.5 * (magnitudes[:-1] + magnitudes[1:]) * 1000.0)
        if segments:
            collection = LineCollection(
                np.concatenate(segments), cmap=colormap, norm=norm, linewidths=0.8, zorder=2,
                capstyle="round",
            )
            collection.set_array(np.concatenate(values))
            axes.add_collection(collection)
        for boundary in (False, True):
            edges = [(points, magnitude) for points, magnitude, is_boundary in plate_edges if is_boundary == boundary]
            if edges:
                colors = colormap(norm(np.array([magnitude for _, magnitude in edges]) * 1000.0))
                if not boundary:
                    colors[:, :3] = 0.35 * colors[:, :3] + 0.65
                axes.add_collection(LineCollection(
                    [view.project(points) for points, _ in edges], colors=colors,
                    linewidths=0.8 if boundary else 0.35, zorder=2,
                ))
        if show_max_displacement and peak_base is not None and maximum_mm > 0:
            position = view.project(np.array([peak_base + scale * peak_vector]))[0]
            axes.scatter([position[0]], [position[1]], s=10, color="#24292f", zorder=5)
        FigureCanvasAgg(figure)
        scale_axes = _draw_result_scale(figure, colormap, (0, norm.vmax), "mm")
        if show_max_displacement and peak_base is not None and maximum_mm > 0:
            figure.canvas.draw()
            scale_box = scale_axes.get_tightbbox(figure.canvas.get_renderer()).padded(4)
            scale_corners = axes.transData.inverted().transform(np.array((
                (scale_box.x0, scale_box.y0), (scale_box.x1, scale_box.y0),
                (scale_box.x1, scale_box.y1), (scale_box.x0, scale_box.y1),
            )))
            model_lines = [view.project(points) for _name, points, _values in original_members + deformed]
            model_lines.extend(view.project(points) for points, _magnitude, _boundary in plate_edges)
            model_surfaces = [view.project(points[:-1]) for points, _values in original_plates]
            model_surfaces.extend(view.project(points[:-1]) for points, _values in deformed_plates)
            _add_nonoverlapping_labels(
                figure, axes, [(position, f"máx. {_decimal(maximum_mm, 2)} mm")],
                model_lines, [*model_surfaces, scale_corners],
            )
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination, format=destination.suffix.lstrip(".") or "pdf")
    return {"max_mm": maximum_mm, "location": maximum_label, "scale": scale}


def render_model_view(
    model,
    destination: str | Path,
    *,
    view: View | None = None,
    member_status: Mapping[str, str] | None = None,
    max_height_cm: float = 11.5,
    model_mode: str = "analytic",
    show_global_axes: bool = True,
    cover_rendering: bool = False,
    support_mesh=None,
    cover_model_image: str | Path | None = None,
) -> Path:
    """Desenha o modelo da capa com cores dos elementos, sem indicação de verificação."""
    destination = Path(destination)
    if (
        cover_rendering and model_mode == "executive"
        and cover_model_image is not None and Path(cover_model_image).is_file()
    ):
        from matplotlib.figure import Figure
        from matplotlib.image import imread

        figure = Figure(figsize=(15.0 * _CM, 10.0 * _CM), dpi=300)
        axes = figure.add_axes((0.0, 0.0, 1.0, 1.0))
        axes.imshow(imread(cover_model_image))
        axes.set_axis_off()
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination, format=destination.suffix.lstrip(".") or "pdf")
        return destination
    import matplotlib
    from matplotlib.collections import PolyCollection

    view = view or default_view(model)
    polylines = _member_polylines(model)
    plates = _plate_polygons(model)
    components = (
        _cover_component_meshes(
            model,
            include_stair_components=True,
            support_mesh=support_mesh,
        )
        if cover_rendering and model_mode == "executive" else []
    )
    analytical = model_mode == "analytic"
    releases, springs = [], []
    if analytical:
        supports, releases, springs = _analytical_symbols(model, polylines, support_mesh)
        if supports.n_cells:
            components.append((supports, "#a8b0b9"))
    groups = [line for _, line, _ in polylines] + [line for line, _ in plates]
    groups.extend(mesh.points for mesh, _ in components if mesh.n_points)
    groups.extend(releases)
    projected_groups = [view.project(points) for points in groups if len(points)]
    projected_all = np.vstack(projected_groups or [np.zeros((1, 2))])
    span = np.ptp(projected_all, axis=0)
    aspect = float(span[1] / span[0]) if span[0] > 0 else 0.6
    with matplotlib.rc_context(_RC):
        figure = _figure(aspect, max_height_cm)
        axes = _setup_axes(figure, projected_all, colorbar=False, bottom=0.08 if member_status else None)
        _draw_model_elements(
            axes, model, view, polylines, plates,
            member_status=member_status, cover_rendering=cover_rendering,
        )
        if analytical:
            from .symbol_visibility import SymbolVisibility

            visibility = SymbolVisibility(axes, view, polylines, plates)
            _draw_projected_meshes(axes, components, view, PolyCollection, zorder=3,
                                   edge_color="#6e7781", line_width=0.4, visibility=visibility)
            _draw_end_symbols(axes, view, releases, springs, visibility)
        elif cover_rendering:
            _draw_projected_meshes(axes, components, view, PolyCollection, zorder=3)
        else:
            _draw_supports(axes, model, view)
        if member_status:
            from matplotlib.lines import Line2D

            present = [key for key in ("ok", "fail", "none") if key in set(member_status.values()) or (
                key == "none" and len(member_status) < len(model.bars)
            )]
            labels = {"ok": "Atende ao ELU", "fail": "Não atende ao ELU", "none": "Sem verificação"}
            axes.legend(
                handles=[Line2D([0], [0], color=STATUS_COLORS[key], lw=1.5) for key in present],
                labels=[labels[key] for key in present], loc="upper center", bbox_to_anchor=(0.5, 0.0),
                ncol=len(present), fontsize=7, frameon=False,
            )
        if show_global_axes and view.elevation < 89.0:
            _draw_triad(figure, view)
        destination.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(destination, format=destination.suffix.lstrip(".") or "pdf")
    return destination


def render_executive_model_image(
    model, direction: str, destination: str | Path, *, support_mesh=None,
) -> Path:
    """Render one cover direction with the same solid colors and depth buffer as the model view."""
    from types import SimpleNamespace

    import pyvista as pv

    from osa.rendering.batched_renderer import BatchedRigidBarRenderer
    from osa.rendering.node_component_renderer import (
        STAIR_WOOD_COLOR, STAIR_WOOD_EDGE_COLOR, stair_wood_edge_mesh,
    )
    from osa.rendering.solid_member_renderer import SolidMemberRenderer
    from osa.ui.detailing_viewport import _DetachedDetailingScene

    directions = {
        "ISO-SE": (1.0, -1.0, 1.0),
        "ISO-NE": (1.0, 1.0, 1.0),
        "ISO-NW": (-1.0, 1.0, 1.0),
        "ISO-SW": (-1.0, -1.0, 1.0),
        "TOP": (0.0, 0.0, 1.0),
        "BOTTOM": (0.0, 0.0, -1.0),
        "EAST": (1.0, 0.0, 0.0),
        "WEST": (-1.0, 0.0, 0.0),
        "NORTH": (0.0, 1.0, 0.0),
        "SOUTH": (0.0, -1.0, 0.0),
    }
    direction = str(direction) if str(direction) in directions else "ISO-SE"
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)

    detail_scene = _DetachedDetailingScene(
        SimpleNamespace(_marker_radius_current=0.05)
    )
    solids, member_batch = detail_scene.detailing_view_solid_meshes(
        model, include_member_batch=True,
    )
    # The executive cover shows physical components. Analytical restraint
    # glyphs overlap the anchors below base plates and look like protrusions
    # on their bends. Never overlay them on the physical detailing solids.

    window_size = (1500, 1000)
    plotter = pv.Plotter(off_screen=True, window_size=window_size)
    plotter.set_background("white")
    points_for_bounds = []
    face_groups: dict[str, list] = {}
    edge_groups: dict[str, list] = {}
    silhouettes = []

    def add_face(mesh, color):
        if mesh is not None and mesh.n_points and mesh.n_cells:
            face_groups.setdefault(str(color), []).append(mesh)
            points_for_bounds.append(np.asarray(mesh.points, dtype=float))

    def add_edges(mesh, color, *, silhouette=False):
        if mesh is None or not mesh.n_points or not mesh.n_cells:
            return
        if not isinstance(color, str):
            channels = np.clip(np.asarray(color, dtype=float), 0.0, 1.0)
            color = "#" + "".join(f"{round(channel * 255):02x}" for channel in channels[:3])
        edges = mesh.extract_feature_edges(
            boundary_edges=True, feature_edges=True,
            manifold_edges=False, non_manifold_edges=False, feature_angle=25.0,
        )
        if edges.n_lines:
            edge_groups.setdefault(str(color), []).append(edges)
        if silhouette:
            silhouettes.append((mesh, str(color)))

    edge_color = SolidMemberRenderer.edge_color
    for name, mesh in solids:
        if not mesh.n_points or not mesh.n_cells:
            continue
        if name.startswith("plate:"):
            owner = getattr(model, "plates", {}).get(name.partition(":")[2])
            color = getattr(owner, "color", "#8c959f")
            add_face(mesh, color)
            add_edges(mesh, edge_color(color))
        elif name.startswith("component:"):
            color = STAIR_WOOD_COLOR if name.endswith(":wood") else "#8c959f"
            add_face(mesh, color)
            if name.endswith(":wood"):
                node_name = name.split(":", 2)[1]
                node = model.nodes.get(node_name)
                if node is not None and getattr(node, "component", None) is not None:
                    wood_edges = stair_wood_edge_mesh(
                        dict(node.component.parameters), (node.x, node.y, node.z),
                    )
                    if wood_edges.n_lines:
                        edge_groups.setdefault(STAIR_WOOD_EDGE_COLOR, []).append(wood_edges)
            elif ":rod:" in name:
                add_edges(mesh, "#57606a", silhouette=True)
            else:
                add_edges(mesh, "#57606a")
        else:
            owner = getattr(model, "bars", {}).get(name)
            color = getattr(owner, "color", "#24292f")
            add_face(mesh, color)
    if getattr(model, "rigid_bars", None):
        _names, rigid_lines = BatchedRigidBarRenderer().build(model)
        if rigid_lines.n_cells:
            points_for_bounds.append(np.asarray(rigid_lines.points, dtype=float))
            plotter.add_mesh(
                rigid_lines, color=BatchedRigidBarRenderer.COLOR, line_width=1.2,
                lighting=False, pickable=False, reset_camera=False, render=False,
            )
    if points_for_bounds:
        bounds_points = np.vstack(points_for_bounds)
        low, high = bounds_points.min(axis=0), bounds_points.max(axis=0)
        center = (low + high) / 2.0
        span = max(float(np.ptp(bounds_points, axis=0).max()), 1e-3)
    else:
        center, span = np.zeros(3), 1.0
    camera_direction = np.asarray(directions[direction], dtype=float)
    camera_direction /= np.linalg.norm(camera_direction)
    up = (0.0, 1.0, 0.0) if abs(camera_direction[2]) > 0.99 else (0.0, 0.0, 1.0)
    half_height = span / 2
    if points_for_bounds:
        # Fit the projected solids, including the extra height of isometric views.
        right = np.cross(up, camera_direction)
        right /= np.linalg.norm(right)
        basis = np.column_stack((right, np.cross(camera_direction, right)))
        projected = (bounds_points - center) @ basis
        lo, hi = projected.min(axis=0), projected.max(axis=0)
        center += basis @ ((lo + hi) / 2)
        width, height = hi - lo
        aspect = window_size[0] / window_size[1]
        half_height = 0.54 * max(height, width / aspect, 1e-3)
    plotter.camera_position = (center + camera_direction * span * 4.0, center, up)
    plotter.camera.parallel_projection = True
    plotter.camera.parallel_scale = half_height
    camera = plotter.renderer.GetActiveCamera()
    for mesh, color in silhouettes:
        silhouette = SolidMemberRenderer.silhouette_for(mesh, camera)
        if silhouette.n_lines:
            edge_groups.setdefault(color, []).append(silhouette)
    for color, meshes in face_groups.items():
        combined = pv.merge(meshes, merge_points=False) if len(meshes) > 1 else meshes[0]
        plotter.add_mesh(
            combined, color=color, lighting=False, smooth_shading=False,
            ambient=0.25, diffuse=0.75, specular=0.12,
            pickable=False, reset_camera=False, render=False,
        )

    def draw_lines(mesh, width, **style):
        if not mesh.n_lines:
            return
        actor = plotter.add_mesh(
            mesh, line_width=width, lighting=False, **style,
            pickable=False, reset_camera=False, render=False,
        )
        mapper = actor.GetMapper()
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-1.0, -1.0)

    # Use the same profile lines as the interactive model. Feature angles alone
    # miss the tangent transitions between straight walls and rounded corners.
    draw_lines(member_batch.edges, 1.5, scalars="rgb", rgb=True)
    contour = detail_scene._member_renderer.silhouette_mesh(member_batch, camera)
    draw_lines(contour, 3.0, scalars="rgb", rgb=True)
    for color, meshes in edge_groups.items():
        combined = pv.merge(meshes, merge_points=False) if len(meshes) > 1 else meshes[0]
        draw_lines(combined, 1.0, color=color)
    # Faces are added after the camera is placed. Recompute depth clipping
    # from the complete scene, including when no support glyph actors exist.
    plotter.reset_camera_clipping_range()
    try:
        plotter.show(
            auto_close=False, interactive=False, screenshot=str(target),
            window_size=window_size,
        )
    finally:
        plotter.close()
    return target


def _cover_component_meshes(model, *, include_stair_components: bool, support_mesh=None):
    """Build assigned 3D node components for the memorial cover."""
    from osa.rendering.batched_renderer import BatchedNodeRenderer
    from osa.rendering.node_component_renderer import (
        STAIR_WOOD_COLOR, _orient_base_plate_mesh, stair_plate_mesh, stair_wood_mesh,
    )
    import pyvista as pv

    meshes = []
    if support_mesh is None:
        support_mesh = BatchedNodeRenderer(glyphs=True).build_supports(model, 0.05)
    if support_mesh.n_cells:
        # The live support glyphs are intentionally detailed for close-up
        # interaction. At cover scale, most of those facets are sub-pixel and
        # make vector PDF export needlessly expensive; retain their 3D shape
        # while reducing the mesh before projecting it.
        support_mesh = support_mesh.triangulate().decimate_pro(0.9)
        meshes.append((support_mesh, "#a8b0b9"))
    for node in model.nodes.values():
        assignment = getattr(node, "component", None)
        if assignment is None:
            continue
        parameters = dict(assignment.parameters)
        origin = (node.x, node.y, node.z)
        try:
            if assignment.component_id == "base_plate":
                width = float(parameters.get("largura_mm", 300.0)) / 1000.0
                length = float(parameters.get("comprimento_mm", 300.0)) / 1000.0
                thickness = float(parameters.get("espessura_mm", 20.0)) / 1000.0
                rotation = float(parameters.get("rotacao_deg", 0.0))
                displacement_a = float(parameters.get("deslocamento_a_mm", 0.0)) / 1000.0
                displacement_b = float(parameters.get("deslocamento_b_mm", 0.0)) / 1000.0
                cosine, sine = np.cos(np.radians(rotation)), np.sin(np.radians(rotation))
                center_x = node.x + displacement_a * cosine - displacement_b * sine
                center_y = node.y + displacement_a * sine + displacement_b * cosine
                plate = pv.Cube(
                    center=(center_x, center_y, node.z + thickness / 2.0),
                    x_length=width, y_length=length, z_length=thickness,
                )
                if rotation:
                    plate.rotate_z(rotation, point=(center_x, center_y, node.z), inplace=True)
                _orient_base_plate_mesh(plate, origin, str(parameters.get("plano", "XY+")))
                meshes.append((plate, "#8c959f"))
            elif include_stair_components and assignment.component_id == "stair_plate":
                meshes.append((stair_plate_mesh(parameters, origin), "#8c959f"))
                wood = stair_wood_mesh(parameters, origin)
                if wood.n_points:
                    meshes.append((wood, STAIR_WOOD_COLOR))
        except (TypeError, ValueError, OverflowError):
            continue
    return meshes


def _draw_projected_meshes(
    axes, meshes, view, collection_type, *, zorder=2, edge_color="#57606a", line_width=0.12,
    visibility=None,
):
    polygons, colors, depths, masks = [], [], [], []
    towards_camera = -view.axes()[2]
    for mesh, color in meshes:
        cells = np.asarray(mesh.faces, dtype=np.int64)
        if not len(cells):
            continue
        points = np.asarray(mesh.points, dtype=float)
        projected_points = view.project(points)
        cursor = 0
        while cursor < len(cells):
            count = int(cells[cursor])
            ids = cells[cursor + 1:cursor + count + 1]
            cursor += count + 1
            polygon = projected_points[ids]
            depth = points[ids] @ towards_camera
            mask = visibility.clip(polygon, depth, line_width) if visibility else None
            if mask is False:
                continue
            masks.append(mask)
            polygons.append(polygon)
            colors.append(color)
            depths.append(float(depth.mean()))
    if not polygons:
        return
    from itertools import groupby

    for mask, indices in groupby(np.argsort(depths), key=masks.__getitem__):
        group = list(indices)
        artist = collection_type(
            [polygons[index] for index in group],
            facecolors=[colors[index] for index in group],
            edgecolors=edge_color, linewidths=line_width, zorder=zorder,
        )
        axes.add_collection(artist, autolim=False)
        if mask is not None:
            artist.set_clip_path(mask, axes.transData)
