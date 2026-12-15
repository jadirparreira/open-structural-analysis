"""Create and draw vector LaTeX-style equations in Qt rich-text documents."""

from __future__ import annotations

import logging
from functools import lru_cache
from threading import RLock

from PySide6.QtCore import QByteArray, QRectF, QSizeF
from PySide6.QtGui import QPainter, QPyTextObject, QTextDocument, QTextFormat
from PySide6.QtSvg import QSvgRenderer

_EQUATION_RENDER_LOCK = RLock()

EQUATION_OBJECT_TYPE = int(QTextFormat.ObjectTypes.UserObject) + 1
EQUATION_SVG_PROPERTY = int(QTextFormat.Property.UserProperty) + 1


@lru_cache(maxsize=256)
def equation_svg(latex: str, color: str = "#57606a", font_size: float = 13.0) -> bytes | None:
    """Render MathText to cached SVG bytes without rasterizing the equation."""
    try:
        # Matplotlib logs benign font fallbacks such as ``\perp`` at INFO.
        # Keep actual font problems visible while avoiding terminal noise.
        logging.getLogger("matplotlib.mathtext").setLevel(logging.WARNING)
        from io import BytesIO

        from matplotlib.font_manager import FontProperties
        from matplotlib.mathtext import math_to_image

        svg = BytesIO()
        with _EQUATION_RENDER_LOCK:
            math_to_image(
                f"${latex}$",
                svg,
                format="svg",
                dpi=120,
                color=color,
                prop=FontProperties(size=font_size),
            )
        return svg.getvalue()
    except Exception:  # noqa: BLE001 - Unsupported MathText must not hide the memorial.
        # Keep the memorial readable if one MathText expression is unsupported.
        return None


@lru_cache(maxsize=256)
def _svg_renderer(svg_data: bytes) -> QSvgRenderer | None:
    renderer = QSvgRenderer(QByteArray(svg_data))
    return renderer if renderer.isValid() else None


class SvgEquationObject(QPyTextObject):
    """Paint SVG paths directly into a QTextDocument as vector content."""

    def intrinsicSize(self, document: QTextDocument, position: int, format: QTextFormat) -> QSizeF:
        renderer = _svg_renderer(bytes(format.property(EQUATION_SVG_PROPERTY)))
        if renderer is None:
            return QSizeF()
        size = renderer.defaultSize()
        return QSizeF(size.width(), size.height())

    def drawObject(
        self,
        painter: QPainter,
        rect: QRectF,
        document: QTextDocument,
        position: int,
        format: QTextFormat,
    ) -> None:
        renderer = _svg_renderer(bytes(format.property(EQUATION_SVG_PROPERTY)))
        if renderer is not None:
            renderer.render(painter, rect)
