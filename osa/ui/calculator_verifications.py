"""Collapsible steel-member checks backed by existing memorial calculations."""

from collections import OrderedDict
from concurrent.futures import Future
from copy import copy
from html import escape
from math import isfinite
from threading import Event, Lock
from typing import ClassVar

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QSignalBlocker,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QTextBlockFormat, QTextCharFormat
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from osa.domain import AnalysisResult
from osa.memorial_data import calculation_memory
from osa.verification.cold_formed import CHECKS as FORMED_CHECKS, METHODS, RULES as FORMED_RULES
from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES
from osa.verification.elements import VerificationElement, verification_elements
from osa.verification.runner import _ROUTINES
from osa.verification.tubular_profiles import (
    CIRCULAR_RULES as CIRCULAR_TUBULAR_RULES,
    FAMILIES as TUBULAR_FAMILIES,
    RECTANGULAR_FAMILIES as RECTANGULAR_TUBULAR_FAMILIES,
    RULES as TUBULAR_RULES,
)

from .calculation_memorial_dialog import CalculationMemorialDialog
from .calculator_selectors import CalculatorSelector
from .math_equations import EQUATION_OBJECT_TYPE, EQUATION_SVG_PROPERTY, SvgEquationObject

_DETAIL_CACHE_LIMIT = 32
_DETAIL_CACHE_LOCK = Lock()
_DETAIL_CACHE = OrderedDict()
_ROLLED_FAMILIES = frozenset({
    "W Laminado", "HP Laminado", "I Laminado", "U Laminado", "L Laminado", "T Laminado",
})
_DIRECT_RESISTANCE_KEYS = {
    "axial_tension": ("Nt_Rd_kn",), "axial_compression": ("Nc_Rd_kn",),
    "flexion_y": ("Mrd_kn_cm", "My_Rd_kn_cm", "MRd_kn_cm"),
    "flexion_z": ("Mrd_z_kn_cm", "Mz_Rd_kn_cm", "MRd_kn_cm"),
    "shear_y": ("Vrd_y_kn", "Vrd_kn"), "shear_z": ("Vrd_z_kn", "Vrd_kn"),
}
_RESISTANCE_KEYS = {**_DIRECT_RESISTANCE_KEYS, "torsion": ("T_Rd_kn_cm",)}


def _resistance(key, result, *, rolled=False):
    parameters = result.get("parameters") or {}
    fields = _RESISTANCE_KEYS[key]
    if rolled and key.startswith("shear_"):
        fields += ("VRd_kn",)
    return next((parameters[name] for name in fields if name in parameters), None)


def _has_resistance(value):
    return isinstance(value, (int, float)) and isfinite(value) and value > 0


def _rolled_display_checks(model, names, family, checks):
    """Prepare calculator cards for checks with no governing demand."""
    without_demand = {key for key, check in checks.items() if (check or {}).get("status") == "not_applicable"}
    if not without_demand:
        return checks

    display = dict(checks)
    reference = None
    for key, routine in zip(_DIRECT_RESISTANCE_KEYS, _ROUTINES[family][:6], strict=True):
        if key not in without_demand:
            continue
        check = checks[key]
        if not _has_resistance(_resistance(key, check, rolled=True)) or (family == "T Laminado" and key == "flexion_y"):
            if reference is None:
                # Some routines skip resistance calculations without demand. Give them
                # both signs in an isolated reference case and use only their parameters.
                fields = ("axial", "moment_y", "moment_z", "shear_y", "shear_z")
                samples = tuple(dict.fromkeys(fields, sign) for sign in (1.0, -1.0))
                reference = (AnalysisResult(
                    model.revision, "", member_results={name: {"samples": samples} for name in names},
                ),)
                reference_model = copy(model)
                element = VerificationElement("", "", names)
            check = routine(element, reference_model, reference)
        demand_key = "applied_kn_cm" if key.startswith("flexion_") else "applied_kn"
        available = check.get("status") != "not_checked" and _has_resistance(_resistance(key, check, rolled=True))
        display[key] = {
            "status": "checked" if available else "not_checked",
            "detail": "" if available else check.get("detail") or "resistência de cálculo indisponível",
            "parameters": check.get("parameters") or {},
            demand_key: 0.0, "utilization": 0.0, "zero_demand": True,
        }

    for key, axial_key in (("flexao_obliqua", None), ("flexotracao", "axial_tension"),
                           ("flexocompressao", "axial_compression")):
        if key not in without_demand:
            continue
        component_keys = {"My_Rd_kn_cm": "flexion_y", "Mz_Rd_kn_cm": "flexion_z"}
        if axial_key is not None:
            component_keys["N_Rd_kn"] = axial_key
        capacities = {
            parameter: _resistance(component, display.get(component) or {})
            for parameter, component in component_keys.items()
        }
        available = all(
            (display.get(component) or {}).get("status") == "checked" and _has_resistance(capacities[parameter])
            for parameter, component in component_keys.items()
        )
        display[key] = {
            "status": "checked" if available else "not_checked",
            "detail": "resistência de cálculo indisponível para a interação" if not available else "",
            "parameters": capacities,
            "applied_kn": 0.0, "applied_my_kn_cm": 0.0, "applied_mz_kn_cm": 0.0,
            "utilization": 0.0, "zero_demand": True,
        }
    return display


def _number(value, decimals=3):
    if value is None:
        return "—"
    return f"{float(value):.{decimals}f}".replace(".", ",")


def _panel_cache_key(context, key, width):
    return context, key, round(float(width), 2)


def _cached_panel(context, key, width):
    cache_key = _panel_cache_key(context, key, width)
    with _DETAIL_CACHE_LOCK:
        content = _DETAIL_CACHE.get(cache_key)
        if content is not None:
            _DETAIL_CACHE.move_to_end(cache_key)
        return content


def _store_panel(context, key, width, content):
    cache_key = _panel_cache_key(context, key, width)
    with _DETAIL_CACHE_LOCK:
        _DETAIL_CACHE[cache_key] = content
        _DETAIL_CACHE.move_to_end(cache_key)
        while len(_DETAIL_CACHE) > _DETAIL_CACHE_LIMIT:
            _DETAIL_CACHE.popitem(last=False)


def _render_panel(memory, key, width):
    try:
        return CalculationMemorialDialog.render_verification_section(memory, key, width)
    except (KeyError, TypeError, ValueError, ArithmeticError, RuntimeError) as error:
        return f"<p>Detalhamento indisponível: {escape(str(error))}</p>", {}


class _RenderTask(QRunnable):
    def __init__(self, memory, key, width, context, completion):
        super().__init__()
        self.memory, self.key, self.width, self.context = memory, key, width, context
        self.completion = completion

    def run(self):
        content = _cached_panel(self.context, self.key, self.width)
        if content is None:
            content = _render_panel(self.memory, self.key, self.width)
            _store_panel(self.context, self.key, self.width, content)
        self.completion.set_result(content)


class _PrewarmTask(QRunnable):
    def __init__(self, context, memory, keys, width, cancelled):
        super().__init__()
        self.context, self.memory, self.keys, self.width = context, memory, keys, width
        self.cancelled = cancelled

    def run(self):
        for key in self.keys:
            if self.cancelled.is_set():
                break
            if _cached_panel(self.context, key, self.width) is not None:
                continue
            _store_panel(self.context, key, self.width, _render_panel(self.memory, key, self.width))


class _VerificationDetails(QTextBrowser):
    content_ready = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("calculatorCheckDetails")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenExternalLinks(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QTextBrowser { border: 0; background: #ffffff; color: #57606a; padding: 0; }")
        self.document().setDocumentMargin(8)
        self._handler = SvgEquationObject(self)
        self.document().documentLayout().registerHandler(EQUATION_OBJECT_TYPE, self._handler)
        self._memory = {}
        self._key = ""
        self._cache_context = ()
        self._generation = 0
        self._pending_render = None
        self._result_timer = QTimer(self)
        self._result_timer.setInterval(20)
        self._result_timer.timeout.connect(self._collect_render)
        self._rendered_width = -1
        self.ready = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._render)
        self.setFixedHeight(0)

    def set_memory(self, memory, key, cache_context):
        if (
            key == self._key
            and cache_context == self._cache_context
            and memory == self._memory
            and self._rendered_width > 0
        ):
            return
        self._memory, self._key, self._cache_context = memory, key, cache_context
        self._generation += 1
        self.ready = False
        self._rendered_width = -1
        self._timer.start(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() != self._rendered_width:
            self._timer.start(60)

    def _render(self):
        if not self._key or self.width() == self._rendered_width:
            return
        self._generation += 1
        self._rendered_width = self.width()
        self.ready = False
        equation_width = max(180, self.viewport().width() - 36)
        content = _cached_panel(self._cache_context, self._key, equation_width)
        if content is not None:
            self._apply_render(self._generation, self._cache_context, *content)
            return
        completion = Future()
        self._pending_render = self._generation, self._cache_context, completion
        QThreadPool.globalInstance().start(
            _RenderTask(self._memory, self._key, equation_width, self._cache_context, completion), 1,
        )
        self._result_timer.start()

    def _collect_render(self):
        if self._pending_render is None:
            return
        generation, context, completion = self._pending_render
        if completion.done():
            self._result_timer.stop()
            self._pending_render = None
            self._apply_render(generation, context, *completion.result())

    def _apply_render(self, generation, cache_context, html, equations):
        if generation != self._generation:
            return
        document = self.document()
        document.setLayoutEnabled(False)
        try:
            self.setHtml('<div style="font-family:sans-serif;font-size:12px;color:#57606a">' + html + '</div>')
            for marker, svg in equations.items():
                cursor = document.find(marker)
                if cursor.isNull():
                    continue
                format = QTextCharFormat()
                format.setObjectType(EQUATION_OBJECT_TYPE)
                format.setProperty(EQUATION_SVG_PROPERTY, QByteArray(svg))
                cursor.insertText("\uFFFC", format)
                block = QTextBlockFormat(cursor.blockFormat())
                block.setAlignment(Qt.AlignmentFlag.AlignLeft)
                block.setLeftMargin(20)
                block.setTextIndent(0)
                cursor.setBlockFormat(block)
            document.setTextWidth(max(1, self.viewport().width()))
        finally:
            document.setLayoutEnabled(True)
        height = max(40, int(document.size().height()) + 6)
        self.setFixedHeight(height)
        self.ready = True
        self.content_ready.emit(height)


class _DetailsReveal(QWidget):
    """Clip the prepared document while preserving the rounded lower corners."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.viewport = QWidget(self)
        self.details = _VerificationDetails(self.viewport)
        self.setFixedHeight(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.viewport.setGeometry(0, 0, self.width(), max(0, self.height() - 7))
        self.details.resize(self.width(), self.details.height())


class _CheckAccordion(QFrame):
    def __init__(self, key, title, reference, parent=None):
        super().__init__(parent)
        self.key = key
        self._memory = {}
        self.details = None
        self.reveal = None
        self._hovered = False
        self._bar_color = "#57606a"
        self._cache_context = ()
        self.setObjectName("calculatorCheck")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = QPushButton(self)
        self.header.setObjectName("calculatorCheckHeader")
        self.header.setCheckable(True)
        self.header.setFixedHeight(58)
        self.header.setAccessibleName(f"Expandir {title}")
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.toggled.connect(self._toggle)
        self.header.installEventFilter(self)
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.arrow = QLabel("›")
        self.arrow.setFixedWidth(12)
        top.addWidget(self.arrow)
        label = self.title_label = QLabel(title)
        label.setObjectName("calculatorCheckTitle")
        label.setWordWrap(False)
        top.addWidget(label)
        clause = self.clause = QLabel(reference)
        clause.setObjectName("calculatorCheckReference")
        top.addWidget(clause)
        top.addStretch()
        self.ratio = QLabel("Pendente")
        self.ratio.setObjectName("calculatorCheckRatio")
        top.addWidget(self.ratio)
        header_layout.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(20, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        bottom.addWidget(self.progress, 1)
        self.values = QLabel("Sd / Rd: —")
        self.values.setObjectName("calculatorCheckReference")
        bottom.addWidget(self.values)
        header_layout.addLayout(bottom)
        for child in self.header.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.header)

    def update_result(self, memory, result, cache_context):
        self._memory, self._cache_context = memory, cache_context
        status = result.get("status")
        utilization = result.get("utilization")
        valid = isinstance(utilization, (int, float)) and isfinite(utilization)
        if (status == "checked" or result.get("zero_demand")) and valid:
            text = f"{_number(utilization * 100, 1)}%"
            color = "#0969da" if utilization <= 1 else "#cf222e"
            bar_color = "#0969da" if utilization < 1 else "#cf222e"
        else:
            text = {
                "not_applicable": "Não se aplica", "not_checked": "Não verificado",
                "checked": "Dados disponíveis",
            }.get(status, "Pendente")
            color = "#9a6700" if status == "not_checked" else "#57606a"
            bar_color = color
        self.ratio.setText(text)
        self.ratio.setStyleSheet(f"color: {color}; font-weight: 600; background: transparent;")
        self.progress.setValue(min(1000, max(0, round(utilization * 1000))) if valid else 0)
        self._bar_color = bar_color
        self._update_progress_style()
        self.values.setText(self._demand_resistance(result))
        if self.details is not None and self.header.isChecked():
            self.details.set_memory(memory, self.key, cache_context)

    def _demand_resistance(self, result):
        if self.key not in _RESISTANCE_KEYS:
            return "Sd / Rd" if self.key != "slenderness" else "Limites de esbeltez"
        moment = self.key.startswith("flexion_") or self.key == "torsion"
        demand = result.get("applied_kn_cm" if moment else "applied_kn")
        resistance = _resistance(self.key, result, rolled=self._memory.get("profile_type") in _ROLLED_FAMILIES)
        scale = 100.0 if moment else 1.0
        unit = "kN·m" if moment else "kN"
        demand = demand / scale if demand is not None else None
        resistance = resistance / scale if resistance is not None else None
        return f"{_number(demand, 2)} / {_number(resistance, 2)} {unit}"

    def _update_progress_style(self):
        track = "#b8c4d1" if self._hovered else "#dfe5ec"
        self.progress.setStyleSheet(
            f"QProgressBar {{ background: {track}; border: 0; border-radius: 2px; }}"
            f"QProgressBar::chunk {{ background: {self._bar_color}; border-radius: 2px; }}"
        )

    def eventFilter(self, watched, event):
        if watched is self.header and event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            self._hovered = event.type() == QEvent.Type.Enter
            self._update_progress_style()
        return super().eventFilter(watched, event)

    def _toggle(self, expanded):
        self.arrow.setText("⌄" if expanded else "›")
        if expanded:
            self._ensure_details()
            self.details.set_memory(self._memory, self.key, self._cache_context)
        if self.reveal is None:
            return

        if expanded:
            if self.details.ready:
                self._show_details(self.details.height())
        else:
            self.reveal.hide()
            self.reveal.setFixedHeight(0)
            self._sync_expanded_geometry()

    def _ensure_details(self):
        if self.details is None:
            self.reveal = _DetailsReveal(self)
            self.layout().addWidget(self.reveal)
            self.reveal.resize(max(1, self.contentsRect().width()), 0)
            self.reveal.details.resize(max(1, self.contentsRect().width()), 48)
            self.details = self.reveal.details
            self.details.content_ready.connect(self._details_ready)

    def _details_ready(self, height):
        if self.header.isChecked():
            self._show_details(height)

    def _show_details(self, height):
        reveal_height = height + 7
        header_geometry = self.header.geometry()
        self.reveal.setFixedHeight(reveal_height)
        # Put the detail below the complete summary before it can paint over the header.
        self.reveal.setGeometry(
            header_geometry.x(),
            header_geometry.y() + header_geometry.height(),
            header_geometry.width(),
            reveal_height,
        )
        self.reveal.show()
        self.header.raise_()
        self._sync_expanded_geometry()

    def _sync_expanded_geometry(self):
        widget = self
        while widget is not None:
            layout = widget.layout()
            if layout is not None:
                layout.invalidate()
                layout.activate()
            widget.updateGeometry()
            widget = widget.parentWidget()


class CalculatorVerifications(QFrame):
    verify_requested = Signal(tuple, str)
    _FAMILIES: ClassVar[frozenset] = _ROLLED_FAMILIES | frozenset({
        "Barra Circular", "Barra Quadrada", "Barra Retangular",
    }) | FORMED_FAMILIES
    _FAMILIES = _FAMILIES | TUBULAR_FAMILIES
    _CHECKS: ClassVar[tuple] = (
        ("axial_tension", "Tração axial", "5.2"),
        ("axial_compression", "Compressão axial", "5.3"),
        ("flexion_y", "Flexão em y", "5.4.2"),
        ("flexion_z", "Flexão em z", "5.4.2"),
        ("shear_y", "Cortante em y", "5.4.3"),
        ("shear_z", "Cortante em z", "5.4.3"),
        ("flexao_obliqua", "Flexão oblíqua", "5.5.1"),
        ("flexotracao", "Flexotração", "5.5.1"),
        ("flexocompressao", "Flexocompressão", "5.5.1"),
        ("slenderness", "Limitação do índice de esbeltez", "5.2.8 / 5.3.7"),
    )

    _EXTRA_CHECKS: ClassVar[tuple] = tuple(
        (key, label, clause) for key, label, clause, _ in FORMED_CHECKS
        if key in {"moment_shear", "width_thickness"}
    )
    _TUBULAR_EXTRA_CHECKS: ClassVar[tuple] = (
        ("torsion", "Torção", "NBR 8800:2024 · 5.5.2.1"),
        ("torsion_interaction", "Interação com torção", "NBR 8800:2024 · 5.5.2.2"),
    )
    _ALL_CHECKS: ClassVar[tuple] = _CHECKS + _EXTRA_CHECKS + _TUBULAR_EXTRA_CHECKS

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self._names = ()
        self._token = None
        self._prewarm_memory = {}
        self._prewarm_order = ()
        self._can_prewarm = False
        self._prewarm_cancel = None
        self._prewarm_widget_width = -1
        self._prewarm_timer = QTimer(self)
        self._prewarm_timer.setSingleShot(True)
        self._prewarm_timer.setInterval(180)
        self._prewarm_timer.timeout.connect(self._start_prewarm)
        self.setObjectName("calculatorVerifications")
        self.setStyleSheet(
            "QFrame#calculatorVerifications { background: #ffffff; border: 1px solid #d0d7de; border-radius: 8px; }"
            "QFrame#calculatorCheck { background: #ffffff; border: 1px solid #d0d7de; border-radius: 7px; }"
            "QPushButton#calculatorCheckHeader { background: #f6f8fa; border: 0; border-radius: 6px; text-align: left; }"
            "QPushButton#calculatorCheckHeader:hover { background: #eaeef2; }"
            "QPushButton#calculatorCheckHeader:checked { border-bottom-left-radius: 0; border-bottom-right-radius: 0; }"
            "QLabel#calculatorCheckTitle { color: #24292f; font-weight: 600; background: transparent; }"
            "QLabel#calculatorCheckReference { color: #57606a; font-size: 11px; background: transparent; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        title = QLabel("Verificações")
        title.setObjectName("propertyTitle")
        heading.addWidget(title)
        heading.addStretch()
        self.method_selector = CalculatorSelector(self)
        self.method_selector.setAccessibleName("Método de verificação")
        for code, name in METHODS.items():
            self.method_selector.addItem(f"{code} · {name}", code)
        self.method_selector.setCurrentIndex(self.method_selector.findData("MRD"))
        self.method_selector.currentIndexChanged.connect(self._method_changed)
        self.method_selector.setStyleSheet(
            "QComboBox { min-height: 30px; padding: 0 10px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #57606a; }"
            "QComboBox::drop-down { width: 0; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
        )
        heading.addWidget(self.method_selector)
        self.verify_button = QPushButton("Verificar perfil")
        self.verify_button.setObjectName("primaryButton")
        self.verify_button.setAccessibleName("Verificar perfil selecionado")
        self.verify_button.clicked.connect(lambda: self.verify_requested.emit(
            self._names, self.method_selector.currentData() if not self.method_selector.isHidden() else "MRD",
        ))
        heading.addWidget(self.verify_button)
        layout.addLayout(heading)
        self.accordions = {}
        for key, name, reference in self._ALL_CHECKS:
            accordion = _CheckAccordion(key, name, reference, self)
            self.accordions[key] = accordion
            layout.addWidget(accordion)
        self.configure_for(())

    def _result_for_names(self, names, group_members=()):
        names = tuple(names)
        if not names:
            return None
        if len(names) == 1:
            result = self.model.verification_results.get(f"bar:{names[0]}")
            if result is not None:
                return result
            group_names = tuple(group_members)
            if not group_names:
                group = self.model.verification_group_for(names[0])
                group_names = tuple(group.get("members", ())) if group else ()
            if len(group_names) > 1:
                group_result = self.model.verification_results.get(f"group:{'|'.join(group_names)}", {})
                result = (group_result.get("individual_results") or {}).get(names[0])
                if result is not None:
                    return result
        element = next((element for element in verification_elements(self.model)
                        if set(element.member_names) == set(names)), None)
        return self.model.verification_results.get(element.key) if element else None

    def configure_for(self, names, *, group_members=()):
        self._names = tuple(name for name in names if name in self.model.bars)
        summary = self._result_for_names(self._names, group_members)
        result_token = id(summary)
        summary = summary or {}
        analysis_outdated = bool(getattr(self.model, "_analysis_results_outdated", False))
        current = bool(self.model.analysis_results) and (
            analysis_outdated
            or all(result.model_revision == self.model.revision for result in self.model.analysis_results)
        )
        token = (
            self._names, self.model.revision, self.model.calculation_properties_revision,
            self.model.verification_group_revision, analysis_outdated, result_token,
            tuple(group_members),
            tuple(id(result) for result in self.model.analysis_results),
        )
        if token == self._token:
            return self._prewarm_memory
        self._prewarm_timer.stop()
        if self._prewarm_cancel is not None:
            self._prewarm_cancel.set()
        self._token = token
        members = [self.model.bars[name] for name in self._names]
        formed = bool(members) and all(member.section in FORMED_FAMILIES for member in members)
        tubular = bool(members) and all(member.section in TUBULAR_FAMILIES for member in members)
        rectangular_tubular = tubular and all(
            member.section in RECTANGULAR_TUBULAR_FAMILIES for member in members
        )
        circular_tubular = tubular and all(member.section == "Tubular Circular" for member in members)
        show_slenderness = rectangular_tubular or circular_tubular
        hide_slenderness = not show_slenderness
        self.method_selector.setVisible(formed)
        if formed:
            with QSignalBlocker(self.method_selector):
                selected = summary.get("method", "MRD")
                self.method_selector.setCurrentIndex(max(0, self.method_selector.findData(selected)))
        supported = bool(members) and all(member.section in self._FAMILIES for member in members)
        self.verify_button.setEnabled(supported and current)
        try:
            memory = calculation_memory(
                self.model, self._names,
                individual=bool(group_members and len(self._names) == 1),
            ) if supported else {}
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            memory = {"profile_type": members[0].section if members else ""}
        if not current:
            memory = {**memory, "verification_summary": {}}
            for key, _title, _reference in self._ALL_CHECKS:
                memory[key] = {}
            summary = {}
        checks = summary.get("checks") or {}
        family = memory.get("profile_type")
        if family in _ROLLED_FAMILIES:
            display_checks = _rolled_display_checks(self.model, self._names, family, checks)
            if display_checks is not checks:
                memory = {
                    **memory,
                    "verification_summary": {**summary, "checks": display_checks},
                    **{key: {"verification": result} for key, result in display_checks.items()
                       if (result or {}).get("zero_demand")},
                }
                checks = display_checks
        prewarm_priority = {}
        original_clauses = {key: clause for key, _, clause in self._CHECKS}
        for key, accordion in self.accordions.items():
            visible = supported and (formed or key in original_clauses)
            if key in {"torsion", "torsion_interaction"}:
                visible = supported and tubular
            if key == "moment_shear":
                visible = supported and (formed or rectangular_tubular or circular_tubular)
            if key == "width_thickness":
                visible = supported and (rectangular_tubular or circular_tubular)
            if key == "slenderness" and hide_slenderness:
                visible = False
            if key == "width_thickness" and formed:
                visible = False
            accordion.setVisible(visible)
            if key == "width_thickness" and circular_tubular:
                accordion.title_label.setText("Relação D/t")
            elif key == "width_thickness":
                accordion.title_label.setText("Relação largura/espessura")
            if key == "slenderness":
                accordion.title_label.setText(
                    "Índice de esbeltez recomendado" if circular_tubular
                    else "Limitação do índice de esbeltez"
                )
            if formed and key in FORMED_RULES:
                clause = FORMED_RULES[key][1]
            elif circular_tubular and key in CIRCULAR_TUBULAR_RULES:
                clause = CIRCULAR_TUBULAR_RULES[key][1]
            elif tubular and key in TUBULAR_RULES:
                clause = TUBULAR_RULES[key][1]
            else:
                clause = original_clauses.get(key, "")
            accordion.clause.setText(clause)
            result = (summary.get("slenderness_summary") or checks.get(key) or {}) if key == "slenderness" else checks.get(key) or {}
            if formed and result.get("clause"):
                accordion.clause.setText(result["clause"])
            utilization = result.get("utilization")
            accordion.update_result(memory, result, token)
            prewarm_priority[key] = (
                utilization if result.get("status") == "checked"
                and isinstance(utilization, (int, float)) and isfinite(utilization) else -1.0
            )
        self._prewarm_memory = memory
        self._prewarm_order = tuple(sorted(prewarm_priority, key=prewarm_priority.get, reverse=True))
        self._can_prewarm = supported and current and bool(checks)
        if self._can_prewarm:
            self._prewarm_timer.start()
        return memory

    def _method_changed(self, _index):
        if not self._names or self.method_selector.isHidden() or not self.verify_button.isEnabled():
            return
        summary = self._result_for_names(self._names)
        summary = summary or {}
        method = self.method_selector.currentData()
        if summary and summary.get("method") != method:
            self.verify_requested.emit(self._names, method)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        if self._can_prewarm and width != self._prewarm_widget_width:
            self._prewarm_widget_width = width
            self._prewarm_timer.start()

    def _start_prewarm(self):
        if not self._can_prewarm or not self._prewarm_order:
            return
        if self._prewarm_cancel is not None:
            self._prewarm_cancel.set()
        first = self.accordions[self._prewarm_order[0]]
        content_width = first.contentsRect().width()
        if content_width < 200:
            return
        equation_width = max(180, content_width - 36)
        cancelled = Event()
        task = _PrewarmTask(
            self._token, self._prewarm_memory, self._prewarm_order, equation_width, cancelled,
        )
        self._prewarm_cancel = cancelled
        QThreadPool.globalInstance().start(task, -1)

    def hideEvent(self, event):
        self._prewarm_timer.stop()
        if self._prewarm_cancel is not None:
            self._prewarm_cancel.set()
        super().hideEvent(event)
