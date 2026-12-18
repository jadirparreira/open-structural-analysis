"""Moment diagram and calculation details for the calculator's Cb field."""

from itertools import pairwise

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .math_equations import equation_svg


class _Equation(QWidget):
    """Display the same vector equations used by the calculation memorial."""

    def __init__(self, latex, fallback, parent=None):
        super().__init__(parent)
        self.latex = latex
        self.setAccessibleName(fallback)
        svg = equation_svg(latex)
        self._renderer = QSvgRenderer(QByteArray(svg), self) if svg else None
        self._fallback = fallback
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.sizeHint().height())

    def sizeHint(self):
        if self._renderer and self._renderer.isValid():
            return self._renderer.defaultSize() + QSize(0, 6)
        return QSize(200, self.fontMetrics().height() + 6)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        if self._renderer and self._renderer.isValid():
            size = self._renderer.defaultSize()
            scale = min(1.0, self.width() / max(1, size.width()))
            self._renderer.render(painter, QRectF(0, 3, size.width()*scale, size.height()*scale))
        else:
            painter.setPen(QColor('#57606a'))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._fallback)


class _MomentDiagram(QWidget):
    def __init__(self, diagram, nodes=(), parent=None):
        super().__init__(parent)
        self.diagram = diagram
        self.nodes = nodes
        self.setMinimumHeight(240)
        self.setAccessibleName('Diagrama de momento fletor no trecho destravado')

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        left, right = 68., self.width()-68.
        middle = self.height()/2
        painter.setPen(QPen(QColor('#57606a'), 1.5))
        painter.drawLine(QPointF(left, middle), QPointF(right, middle))
        if not self.diagram:
            return
        first, last = self.diagram[0][0], self.diagram[-1][0]
        if last <= first:
            return
        max_moment = max(abs(y) for _, y in self.diagram) or 1.
        amplitude = max(1., self.height()/2-64)
        path = QPainterPath()
        for i, (x, moment) in enumerate(self.diagram):
            px = left + (right-left)*(x-first)/(last-first)
            py = middle + moment/max_moment*amplitude
            (path.moveTo if i == 0 else path.lineTo)(px, py)
        painter.setPen(QPen(QColor('#8c959f'), 1, Qt.PenStyle.DashLine))
        for x, moment in self._marked_ordinates():
            px = left + (right-left)*(x-first)/(last-first)
            py = middle + moment/max_moment*amplitude
            painter.drawLine(QPointF(px, middle), QPointF(px, py))
        painter.setPen(QPen(QColor('#0969da'), 2))
        painter.drawPath(path)
        painter.setPen(QPen(QColor('#57606a'), 1.5))
        painter.drawLine(QPointF(left, middle), QPointF(right, middle))
        painter.setBrush(QColor('#57606a'))
        for position, name in self.nodes:
            if not first - 1e-8 <= position <= last + 1e-8:
                continue
            px = left + (right-left)*(min(last, max(first, position))-first)/(last-first)
            painter.drawEllipse(QPointF(px, middle), 3.0, 3.0)
            painter.drawText(QPointF(px - painter.fontMetrics().horizontalAdvance(name) / 2, middle - 8), name)
        # The marks on the curve use the same signed moments as the diagram;
        # the Cb calculation separately uses their absolute values.
        marks = [(name, x, value) for name, (x, value) in zip(('MA', 'MB', 'MC'), self._quarter_points())]
        maximum_x, maximum_value = max(self.diagram, key=lambda item: abs(item[1]))
        coincident = next((name for name, x, _ in marks if abs(x - maximum_x) <= 1e-8*(last-first)), None)
        marks.append(('Mmáx', maximum_x, maximum_value))
        painter.setBrush(QColor('#0969da'))
        painter.setPen(QPen(QColor('#0969da'), 1))
        font = painter.font()
        font.setPointSizeF(max(8., font.pointSizeF() - 1))
        painter.setFont(font)
        for name, x, value in marks:
            px = left + (right-left)*(x-first)/(last-first)
            py = middle + value/max_moment*amplitude
            painter.drawEllipse(QPointF(px, py), 3.0, 3.0)
            text = f"{name} = {value:.3f} kN·m".replace('.', ',')
            text_width = painter.fontMetrics().horizontalAdvance(text) + 4
            label_x = max(1., min(self.width()-text_width-1, px-text_width/2))
            # Leave a separate upper line for Mmáx at a coincident point.
            label_y = py + 6 if value >= 0 else py - 22
            if name == 'Mmáx' and coincident:
                label_y = py - 22 if value >= 0 else py - 40
            label_y = max(0., min(self.height()-18., label_y))
            painter.drawText(QRectF(label_x, label_y, text_width, 18), Qt.AlignmentFlag.AlignCenter, text)

    def _marked_ordinates(self):
        if len(self.diagram) < 2:
            return []
        first, last = self.diagram[0][0], self.diagram[-1][0]
        if last <= first:
            return []
        marks = []
        if abs(self.diagram[0][1]) > 1e-9:
            marks.append(self.diagram[0])
        marks.extend(self._quarter_points())
        if abs(self.diagram[-1][1]) > 1e-9:
            marks.append(self.diagram[-1])
        return marks

    def _quarter_points(self):
        if len(self.diagram) < 2:
            return []
        first, last = self.diagram[0][0], self.diagram[-1][0]
        if last <= first:
            return []
        marks = []
        for fraction in (.25, .5, .75):
            position = first + (last-first)*fraction
            for (x0, y0), (x1, y1) in pairwise(self.diagram):
                if x0 <= position <= x1 and x1 > x0:
                    marks.append((position, y0 + (y1-y0)*(position-x0)/(x1-x0)))
                    break
        return marks


class CalculatorCbDialog(QDialog):
    def __init__(self, data, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Cálculo de Cb')
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setStyleSheet(
            'QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }'
            'QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }'
            'QLabel#windowTitle { color: #24292f; font-weight: 600; }'
            'QLabel#dialogMessage { color: #57606a; }'
            'QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; '
            'border: 1px solid #d0d7de; border-radius: 7px; background: #f6f8fa; color: #24292f; }'
            'QPushButton#secondaryButton:hover { background: #eaeef2; }'
        )
        self.setFixedWidth(800)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        bar = QFrame(self)
        bar.setObjectName('titleBar')
        bar.setFixedHeight(40)
        title = QHBoxLayout(bar)
        title.setContentsMargins(12, 4, 8, 4)
        title_label = QLabel('Cálculo de Cb', bar)
        title_label.setObjectName('windowTitle')
        title.addWidget(title_label)
        title.addStretch()
        outer.addWidget(bar)
        body = QVBoxLayout()
        body.setContentsMargins(16, 14, 16, 16)
        body.setSpacing(12)
        if 'value' in data:
            lo, hi = data['interval']
            header = QLabel(f"Combinação: {data['combination']} · Flexão {data['axis']} · Lb = {hi-lo:.3f} m")
            header.setWordWrap(True)
            body.addWidget(header)
            body.addWidget(_MomentDiagram(data['diagram'], data.get('nodes', ()), self))
            fmt = lambda value: f'{value:.3f}'.replace('.', ',')
            number = lambda key: fmt(data[key]).replace(',', '{,}')
            formula = (r'C_b = \dfrac{12{,}5\,M_{\mathrm{máx}}}'
                       r'{2{,}5\,M_{\mathrm{máx}} + 3M_A + 4M_B + 3M_C}\cdot R_m')
            substituted = (rf'C_b = \dfrac{{12{{,}}5\cdot {number("mmax")}}}'
                           rf'{{2{{,}}5\cdot {number("mmax")} + 3\cdot {number("ma")} '
                           rf'+ 4\cdot {number("mb")} + 3\cdot {number("mc")}}}\cdot 1')
            result = rf'C_b = {number("value")}'
            for index, (latex, fallback) in enumerate((
                (formula, 'Cb = [12,5 Mmáx / (2,5 Mmáx + 3 MA + 4 MB + 3 MC)] · Rm'),
                (substituted, (f"Cb = [12,5 · {fmt(data['mmax'])} / (2,5 · {fmt(data['mmax'])} + "
                               f"3 · {fmt(data['ma'])} + 4 · {fmt(data['mb'])} + 3 · {fmt(data['mc'])})] · 1")),
                (result, f"Cb = {fmt(data['value'])}"),
            )):
                equation = _Equation(latex, fallback, self)
                equation.setObjectName(f'cbEquation{index + 1}')
                body.addWidget(equation)
            note = QLabel('NBR 8800:2024 - 5.4.2.3(a). Valores interpolados das amostras da análise. '
                          'Hipóteses: carga na semialtura e contenções compatíveis; confirme-as no projeto. '
                          'Valor informativo: as verificações atuais não são alteradas.')
        else:
            note = QLabel(data.get('reason', 'Dados indisponíveis.'))
        note.setObjectName('dialogMessage')
        note.setWordWrap(True)
        note.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        body.addWidget(note)
        button = QPushButton('Fechar')
        button.setObjectName('secondaryButton')
        button.setAutoDefault(False)
        button.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button)
        body.addLayout(row)
        outer.addLayout(body)
        # Resolve wrapped-label height at the fixed content width before showing.
        for label in self.findChildren(QLabel):
            if label.wordWrap():
                label.setMinimumHeight(label.heightForWidth(self.width() - 32))
        self.adjustSize()
