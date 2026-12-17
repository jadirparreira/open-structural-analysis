"""Vector clipping of analytical symbols against nearer plates and bar strokes."""

from __future__ import annotations

import numpy as np
from manifold3d import CrossSection, FillRule
from matplotlib.path import Path


def _gradient(points, depth):
    # A line only varies in depth along its own projected direction.
    return np.linalg.lstsq(points - points[0], depth - depth[0], rcond=1e-9)[0]


def _front_part(points, difference):
    """Clip a projected contour where its depth exceeds the symbol's."""
    output = []
    for i, value in enumerate(difference):
        previous = difference[i - 1]
        if (previous > 0) != (value > 0):
            fraction = previous / (previous - value)
            output.append(points[i - 1] + fraction * (points[i] - points[i - 1]))
        if value > 0:
            output.append(points[i])
    return output


class SymbolVisibility:
    def __init__(self, axes, view, polylines, plates):
        axes.apply_aspect()
        self.unit = axes.figure.dpi / (72 * axes.transData.get_matrix()[0, 0])
        self.direction = -view.axes()[2]
        self.surfaces = []

        def add_stroke(ends, width):
            a, b = view.project(ends)
            delta = b - a
            length = np.linalg.norm(delta)
            if length < 1e-10:
                return
            normal = np.array([-delta[1], delta[0]]) * (0.5 * width * self.unit / length)
            corners = np.array([a + normal, b + normal, b - normal, a - normal])
            self.surfaces.append((corners, (ends @ self.direction)[[0, 1, 1, 0]]))

        for polygon, _ in plates:
            points = polygon[:-1]
            self.surfaces.append((view.project(points), points @ self.direction))
            # A plate seen edge-on still has a visible outline.
            for i in range(len(points)):
                add_stroke(polygon[i:i + 2], 0.5)
        for _, line, _ in polylines:
            add_stroke(line[[0, -1]], 1.0)
        self.low = np.array([p.min(axis=0) for p, _ in self.surfaces]).reshape(-1, 2)
        self.high = np.array([p.max(axis=0) for p, _ in self.surfaces]).reshape(-1, 2)
        self.nearest = np.array([d.max() for _, d in self.surfaces])

    def clip(self, points, depths, padding):
        """Return None for unobstructed geometry, False if hidden, else a PDF clip path."""
        margin = self.unit * padding
        low, high = points.min(axis=0) - margin, points.max(axis=0) + margin
        candidates = np.flatnonzero(
            (self.nearest > depths.min() + 1e-8)
            & (self.high[:, 0] >= low[0]) & (self.low[:, 0] <= high[0])
            & (self.high[:, 1] >= low[1]) & (self.low[:, 1] <= high[1])
        )
        if not len(candidates):
            return None
        gradient = _gradient(points, depths)
        visible = CrossSection.square(high - low).translate(low)
        original_area = visible.area()
        for index in candidates:
            contour, depth = self.surfaces[index]
            difference = depth - depths[0] - (contour - points[0]) @ gradient - 1e-8
            front = _front_part(contour, difference)
            if len(front) >= 3:
                visible = visible - CrossSection([front], FillRule.NonZero)
                if visible.is_empty():
                    return False
        if visible.area() >= original_area - 1e-12:
            return None
        return Path.make_compound_path(*(
            Path(np.vstack((loop, loop[0])), closed=True) for loop in visible.to_polygons()
        ))
