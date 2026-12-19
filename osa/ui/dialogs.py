import math
import copy
import hashlib
import logging
from datetime import date
from types import SimpleNamespace

import numpy as np
import pyvista as pv
import vtk
from PySide6.QtGui import QLinearGradient, QPalette, QPen, QPainterPath, QTextCharFormat, QTextCursor, QTextListFormat
from PySide6.QtCore import QObject, QPointF, QRunnable, QThreadPool, Signal
from .selector import SelectorComboBox
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHeaderView,
    QListWidgetItem,
    QScrollArea,
    QStyle,
    QStyleOptionSlider,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
)

from osa.domain.node_components import node_component_geometry_signature
from osa.domain import ActionDefinition, ActionGroup, LoadCombination
from osa.rendering.plate_result_display import PLATE_RESULT_DISPLAY_MODES
from osa.services.action_service import ACTION_GROUP_TEMPLATES
from osa.services.material_service import PROTECTED_MATERIALS
from osa.services.base_plate_details import ensure_base_plate_annotations, arrange_base_plate_views

from .special_dimensions import SPECIAL_DIMENSION_DEFAULTS
from .common import *
from .detailing_viewport import DetailingViewViewport
from .detailing_preview import (
    DETAILING_LINEWORK_VERSION,
)
from .detailing_viewport import _DetachedDetailingScene
from osa.rendering.detailing_2d import visible_segments_from_meshes
from osa.rendering.node_component_renderer import (
    _BASE_PLATE_PLANE_BASES,
    base_plate_component_meshes,
    stair_plate_mesh,
    stair_wood_mesh,
)
from .home import ScrollingNameLabel, _brand_lockup
from .profile_selector import ProfileComboBox
from .property_panel import CompactDoubleSpinBox

PROTECTED_ACTION_GROUP_NAMES = frozenset(("PP+AP+AV", "PP+AV+AP"))
PROJECT_SITE_URL = "https://www.opensa.com.br"
PROJECT_MANUAL_URL = "https://www.opensa.com.br/manual"
PROJECT_GITHUB_URL = "https://github.com/jadirparreira/open-structural-analysis"
PROJECT_VERSION = "2026.6-dev"
_LOGGER = logging.getLogger(__name__)


def _crea_input_row(parent: QWidget, settings: dict):
    row = QWidget(parent)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    state = SelectorComboBox(row)
    state.setObjectName("creaStateSelector")
    state.setAccessibleName("UF do CREA")
    state.addItems((
        "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO",
        "MA", "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI",
        "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
    ))
    index = state.findText(str(settings.get("crea_state", "SP")))
    state.setCurrentIndex(index if index >= 0 else state.findText("SP"))
    state.setFixedWidth(68)
    state.setStyleSheet(
        "QComboBox#creaStateSelector::drop-down { width: 0; border: 0; }"
        "QComboBox#creaStateSelector::down-arrow { image: none; }"
    )
    number = QLineEdit(str(settings.get("crea", "")), row)
    number.setAccessibleName("Número do CREA")
    layout.addWidget(state)
    layout.addWidget(number, 1)
    return row, state, number


class ProjectSheetTextDialog(QDialog):
    """Small rich-text editor for a text box placed on a project sheet."""

    def __init__(self, parent=None, *, html: str = "", text_height_mm: float = 3.0) -> None:
        super().__init__(parent)
        self.setWindowTitle("Editar texto")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(640, 440)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QLabel { color: #57606a; }"
            "QFrame#unitValueBox { min-height: 32px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; }"
            "QFrame#unitValueBox QDoubleSpinBox { border: 0; padding: 2px 9px; color: #24292f; }"
            "QFrame#unitValueBox QLabel { padding-right: 9px; }"
            "QToolButton { border: 1px solid #d0d7de; border-radius: 6px; background: #ffffff; }"
            "QToolButton:hover, QToolButton:checked { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
            "QTextEdit { border: 1px solid #d0d7de; border-radius: 6px; padding: 8px; }"
            "QPushButton#textApply { min-height: 34px; padding: 4px 16px; border: 1px solid #0969da; "
            "border-radius: 6px; color: #ffffff; background: #0969da; }"
            "QPushButton#textApply:hover { background: #0550ae; border-color: #0550ae; }"
            "QPushButton#textClose { min-height: 34px; padding: 4px 16px; border: 1px solid #d0d7de; "
            "border-radius: 6px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#textClose:hover { background: #eaeef2; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame(self)
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        title_layout = QHBoxLayout(titlebar)
        title_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel("Editar texto", titlebar)
        title.setObjectName("windowTitle")
        title_layout.addWidget(title)
        title_layout.addStretch()
        outer.addWidget(titlebar)
        body = QWidget(self)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        outer.addWidget(body, 1)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(4)
        icon_root = Path(__file__).parents[1] / "resources" / "icons"
        self.editor = QTextEdit(self)
        self.editor.setAcceptRichText(True)
        self.editor.setHtml(html or "<html><body></body></html>")
        controls = (
            ("bold.svg", "Negrito", self._toggle_bold, True),
            ("italic.svg", "Itálico", self._toggle_italic, True),
            ("underline.svg", "Sublinhado", self._toggle_underline, True),
            ("align-left.svg", "Alinhar à esquerda", lambda _checked=False: self.editor.setAlignment(Qt.AlignmentFlag.AlignLeft), False),
            ("align-center.svg", "Centralizar", lambda _checked=False: self.editor.setAlignment(Qt.AlignmentFlag.AlignHCenter), False),
            ("align-right.svg", "Alinhar à direita", lambda _checked=False: self.editor.setAlignment(Qt.AlignmentFlag.AlignRight), False),
            ("align-justify.svg", "Justificado", lambda _checked=False: self.editor.setAlignment(Qt.AlignmentFlag.AlignJustify), False),
            ("list.svg", "Lista com marcadores", self._toggle_bullets, False),
        )
        for filename, tooltip, callback, checkable in controls:
            button = QToolButton(self)
            button.setFixedSize(34, 34)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setIcon(QIcon(str(icon_root / filename)))
            button.setIconSize(QSize(18, 18))
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setCheckable(checkable)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        toolbar.addSpacing(8)
        self.text_height_button = QToolButton(self)
        self.text_height_button.setFixedSize(30, 30)
        self.text_height_button.setStyleSheet(
            "QToolButton { border: 0; background: transparent; }"
            "QToolButton:hover { background: #eaeef2; }"
        )
        self.text_height_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_height_button.setIcon(QIcon(str(icon_root / "text-height.svg")))
        self.text_height_button.setIconSize(QSize(18, 18))
        self.text_height_button.setToolTip("Altura do texto em milímetros da folha")
        self.text_height_button.setAccessibleName("Altura do texto")
        height_box = QFrame(self)
        height_box.setObjectName("unitValueBox")
        height_box.setFixedSize(154, 34)
        height_layout = QHBoxLayout(height_box)
        height_layout.setContentsMargins(1, 1, 1, 1)
        height_layout.setSpacing(0)
        height_layout.addWidget(self.text_height_button)
        self.text_height_input = QDoubleSpinBox(height_box)
        self.text_height_input.setStyleSheet(
            "QDoubleSpinBox, QDoubleSpinBox:focus { min-height: 0; border: 0; "
            "border-radius: 0; padding: 0 6px; margin: 0; background: transparent; }"
        )
        self.text_height_input.setFixedHeight(30)
        self.text_height_input.setMinimumWidth(0)
        self.text_height_input.lineEdit().setStyleSheet(
            "QLineEdit { min-height: 0; border: 0; border-radius: 0; "
            "padding: 0; margin: 0; background: transparent; }"
        )
        self.text_height_input.setAccessibleName("Altura do texto em milímetros da folha")
        self.text_height_input.setRange(0.5, 100.0)
        self.text_height_input.setDecimals(1)
        self.text_height_input.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.text_height_input.setValue(text_height_mm)
        height_layout.addWidget(self.text_height_input, 1)
        height_layout.addWidget(QLabel("mm", height_box))
        self.text_height_button.clicked.connect(self.text_height_input.setFocus)
        self.text_height_button.clicked.connect(self.text_height_input.selectAll)
        toolbar.addWidget(height_box)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        layout.addWidget(self.editor, 1)
        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch()
        close_button = QPushButton("Fechar", self)
        close_button.setObjectName("textClose")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.reject)
        apply_button = QPushButton("Aplicar", self)
        apply_button.setObjectName("textApply")
        apply_button.setAutoDefault(False)
        apply_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        footer.addWidget(apply_button)
        layout.addLayout(footer)

    def _merge_format(self, char_format: QTextCharFormat) -> None:
        self.editor.mergeCurrentCharFormat(char_format)

    def _toggle_bold(self, checked: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontWeight(700 if checked else 400)
        self._merge_format(char_format)

    def _toggle_italic(self, checked: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontItalic(checked)
        self._merge_format(char_format)

    def _toggle_underline(self, checked: bool) -> None:
        char_format = QTextCharFormat()
        char_format.setFontUnderline(checked)
        self._merge_format(char_format)

    def _toggle_bullets(self, _checked: bool = False) -> None:
        list_format = QTextListFormat()
        list_format.setStyle(QTextListFormat.Style.ListDisc)
        self.editor.textCursor().createList(list_format)

    def html(self) -> str:
        cursor = QTextCursor(self.editor.document())
        cursor.select(QTextCursor.SelectionType.Document)
        char_format = QTextCharFormat()
        char_format.setForeground(QColor("#000000"))
        cursor.mergeCharFormat(char_format)
        return self.editor.toHtml()


class _SettingsChoiceSwitch(QFrame):
    """Animated pill selector matching the A/B switch in member restraints."""

    def __init__(self, choices, selected: str, on_change, parent=None, *, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        self._choices = tuple(choices)
        self._selected = selected
        self._on_change = on_change
        self._buttons = {}
        self._animation = None
        widths = (
            ((90, 90) if any(len(label) > 6 for _, label in self._choices) else (46, 46))
            if len(self._choices) == 2
            else (46, 46, 46)
            if len(self._choices) == 3 and all(len(label) <= 4 for _, label in self._choices)
            else (50, 76, 50)
        )
        if compact:
            widths = (24,) * len(self._choices)
        self._widths = widths
        self.setObjectName("settingsChoiceSwitch")
        self.setFixedSize(sum(widths) + (6 * (len(widths) - 1) if compact else 6), 24 if compact else 30)
        self.setStyleSheet(
            "QFrame#settingsChoiceSwitch { background: #ffffff; border: 1px solid #d0d7de; "
            "border-radius: 15px; }"
        )
        self._indicator = QFrame(self)
        self._indicator.setObjectName("settingsChoiceIndicator")
        self._indicator.setStyleSheet(
            "QFrame#settingsChoiceIndicator { background: #0969da; border: 0; border-radius: 10px; }"
        )
        layout = QHBoxLayout(self)
        margin = 0 if compact else 3
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(6 if compact else 0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for (value, label), width in zip(self._choices, widths):
            button = QToolButton(self)
            button.setText(label)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedSize(width, 24)
            button.setStyleSheet(
                "QToolButton { border: 0; border-radius: 12px; padding: 0; background: transparent; "
                "font-size: 12px; font-weight: 600; }"
                "QToolButton:hover { background: transparent; }"
            )
            button.setChecked(value == self._selected)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _checked=False, choice=value: self._select(choice))
            self._group.addButton(button)
            layout.addWidget(button)
            self._buttons[value] = button
        self._indicator.setGeometry(self._indicator_geometry())
        self._indicator.lower()
        self._update_text()

    def _indicator_geometry(self) -> QRect:
        index = next(
            (position for position, (value, _label) in enumerate(self._choices)
             if value == self._selected),
            0,
        )
        if self._compact:
            return QRect(sum(self._widths[:index]) + 6 * index, 0, self._widths[index], 24)
        left = 4 + sum(self._widths[:index])
        return QRect(left, 5, self._widths[index] - 2, 20)

    def _update_text(self) -> None:
        for value, button in self._buttons.items():
            color = "#ffffff" if value == self._selected else "#57606a"
            palette = button.palette()
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(color))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
            button.setPalette(palette)
            button.update()

    def _select(self, value: str) -> None:
        if value == self._selected:
            return
        self._selected = value
        if self._animation is not None:
            self._animation.stop()
        animation = QPropertyAnimation(self._indicator, b"geometry", self)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        animation.setStartValue(self._indicator.geometry())
        animation.setEndValue(self._indicator_geometry())
        self._animation = animation
        self._update_text()
        self._on_change(value)
        animation.start()


class UnsavedChangesDialog(QDialog):
    """Confirma o destino das alterações usando o visual dos diálogos compactos."""

    SAVE = "save"
    DISCARD = "discard"
    CANCEL = "cancel"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.choice = self.CANCEL
        self.setWindowTitle("Alterações não salvas")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(350, 175)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 0; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QPushButton#secondaryButton { min-height: 34px; padding: 4px 16px; "
            "border: 1px solid #d0d7de; border-radius: 7px; "
            "background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover { background: #eaeef2; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(8)

        title = QLabel("Alterações não salvas")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        hint = QLabel("Deseja salvar o modelo atual?")
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 8, 0, 0)
        buttons.addStretch()
        cancel_button = QPushButton("Cancelar")
        discard_button = QPushButton("Descartar")
        save_button = QPushButton("Salvar")
        for button in (cancel_button, discard_button, save_button):
            button.setObjectName("secondaryButton")
            button.setIcon(QIcon())
            buttons.addWidget(button)
        cancel_button.clicked.connect(lambda: self._finish(self.CANCEL))
        discard_button.clicked.connect(lambda: self._finish(self.DISCARD))
        save_button.clicked.connect(lambda: self._finish(self.SAVE))
        layout.addLayout(buttons)

    def _finish(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class PlateClosureDialog(UnsavedChangesDialog):
    """Escolha de fechamento do contorno de placa ainda aberto."""

    def __init__(self, parent=None):
        QDialog.__init__(self, parent)
        self.choice = self.CANCEL
        self.setWindowTitle("Fechar contorno")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(420, 175)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 0; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QPushButton { min-height: 34px; padding: 4px 16px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton:hover { background: #eaeef2; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        title = QLabel("Fechar contorno")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel("O contorno está aberto. Como deseja fechá-lo?"))
        row = QHBoxLayout()
        row.addStretch()
        for label, choice in (("Cancelar", self.CANCEL), ("Manual", "manual"), ("Automático", "automatic")):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, value=choice: self._finish(value))
            row.addWidget(button)
        layout.addLayout(row)


class _CompactQuestionDialog(QDialog):
    def __init__(self, title_text: str, question: str, action: str, parent=None, *, cancel_text="Não"):
        super().__init__(parent)
        self.setWindowTitle(title_text)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(370, 170)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QPushButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton:hover { background: #eaeef2; }"
            "QPushButton#primaryButton { border: 0; background: #0969da; color: #ffffff; font-weight: 600; }"
            "QPushButton#primaryButton:hover { background: #0550ae; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        title = QLabel(title_text)
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        prompt = QLabel(question)
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        self.buttons = QHBoxLayout()
        self.buttons.addStretch()
        cancel_button = QPushButton(cancel_text)
        action_button = QPushButton(action)
        action_button.setObjectName("primaryButton")
        cancel_button.clicked.connect(self.reject)
        action_button.clicked.connect(self.accept)
        self.buttons.addWidget(cancel_button)
        self.buttons.addWidget(action_button)
        layout.addLayout(self.buttons)


class MemberSnapSplitDialog(_CompactQuestionDialog):
    """Small confirmation shown before connecting a snap point to a member."""

    def __init__(self, member_name: str, node_label: str = "final", parent=None):
        super().__init__(
            "Ligar à barra",
            f"Deseja segmentar a barra {member_name} para ligar o nó {node_label} a ele?",
            "Segmentar", parent,
        )
        self.should_split = False
        self.accepted.connect(self._confirm_split)

    def _confirm_split(self) -> None:
        self.should_split = True


class MemorialGenerationDialog(_CompactQuestionDialog):
    GENERATE_DIRECTLY = 2

    def __init__(self, parent=None):
        super().__init__(
            "Gerar memorial", "Deseja configurar o memorial antes de gerá-lo?",
            "Configurar", parent, cancel_text="Cancelar",
        )
        self.setStyleSheet(self.styleSheet() + "QDialog { border-radius: 0px; }")
        no_button = QPushButton("Não")
        no_button.clicked.connect(lambda: self.done(self.GENERATE_DIRECTLY))
        self.buttons.insertWidget(self.buttons.count() - 1, no_button)


class SelfweightDialog(QDialog):
    """Seleciona os tipos de material considerados no peso próprio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        self.selected_material_types: tuple[str, ...] = ()
        self._material_checkboxes: dict[str, QCheckBox] = {}
        material_types = ("Aço", "Concreto", "Madeira")

        self.setWindowTitle("Aplicar peso próprio")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedWidth(380)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
            "QLabel#hint { color: #57606a; }"
            "QCheckBox { color: #57606a; spacing: 8px; min-height: 30px; }"
            "QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #d0d7de; "
            "border-radius: 5px; background: #ffffff; }"
            "QCheckBox::indicator:hover { border-color: #0969da; }"
            "QCheckBox::indicator:checked { background: #0969da; border-color: #0969da; }"
            "QPushButton#primaryButton { min-height: 34px; padding: 4px 16px; border: 0; "
            "border-radius: 7px; background: #0969da; color: #ffffff; font-weight: 700; }"
            "QPushButton#primaryButton:hover { background: #0550ae; }"
            "QPushButton#primaryButton:disabled { background: #d0d7de; color: #8c959f; }"
            "QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover { background: #eaeef2; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Aplicar peso próprio")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(8)
        hint = QLabel("Selecione os tipos de material que receberão o peso próprio:")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        content.addWidget(hint)

        for material_type in material_types:
            checkbox = QCheckBox(material_type)
            checkbox.setAccessibleName(f"Tipo de material {material_type}")
            checkbox.setChecked(True)
            checkbox.toggled.connect(self._update_apply_state)
            self._material_checkboxes[material_type] = checkbox
            content.addWidget(checkbox)

        content.addStretch(1)
        footer = QHBoxLayout()
        footer.addStretch()
        cancel_button = QPushButton("Cancelar")
        cancel_button.setObjectName("secondaryButton")
        cancel_button.setAutoDefault(False)
        cancel_button.clicked.connect(self.reject)
        self.apply_button = QPushButton("Aplicar")
        self.apply_button.setObjectName("primaryButton")
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self._apply)
        footer.addWidget(cancel_button)
        footer.addWidget(self.apply_button)
        content.addLayout(footer)
        outer.addLayout(content, 1)
        self._update_apply_state()

    def _selected_material_types(self) -> tuple[str, ...]:
        return tuple(
            material_type for material_type, checkbox in self._material_checkboxes.items()
            if checkbox.isChecked()
        )

    def _update_apply_state(self, _checked: bool = False) -> None:
        self.apply_button.setEnabled(bool(self._selected_material_types()))

    def _apply(self) -> None:
        self.selected_material_types = self._selected_material_types()
        if self.selected_material_types:
            self.accept()


class ActionDialog(QDialog):
    """Configure an action before selecting its nodes or members graphically."""

    _field_labels = ("FX", "FY", "FZ", "MX", "MY", "MZ", "PX", "PY")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.target_kind = "node"
        self.reference = "global"
        self._fields: dict[str, QLineEdit] = {}
        self._unit_labels: dict[str, QLabel] = {}
        self._value_boxes: dict[str, QFrame] = {}
        self._field_rows = {}
        self._reference_buttons: dict[str, QToolButton] = {}
        self._reference_group: QButtonGroup | None = None
        self._reference_indicator: QFrame | None = None
        self._reference_switch_animation: QPropertyAnimation | None = None

        self.setWindowTitle("Adicionar ação")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedWidth(390)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
            "QLabel#sectionLabel { color: #57606a; font-size: 12px; font-weight: 600; }"
            "QLabel#hint { color: #57606a; }"
            "QRadioButton { color: #57606a; spacing: 7px; }"
            "QRadioButton::indicator { width: 16px; height: 16px; border: 1px solid #d0d7de; "
            "border-radius: 8px; background: #ffffff; }"
            "QRadioButton::indicator:hover { border-color: #0969da; }"
            "QRadioButton::indicator:checked { background: #0969da; border-color: #0969da; }"
            "QFrame#referenceSwitch { background: #ffffff; border: 1px solid #d0d7de; "
            "border-radius: 15px; }"
            "QToolButton#referenceButton { border: 0; border-radius: 12px; padding: 0; "
            "background: transparent; font-size: 12px; font-weight: 600; }"
            "QToolButton#referenceButton:hover { background: transparent; }"
            "QFrame#unitValueBox { min-height: 30px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; }"
            "QFrame#unitValueBox[disabledValue=\"true\"] { background: #eaeef2; "
            "border-color: #d0d7de; }"
            "QFrame#unitValueBox QLineEdit { border: 0; background: transparent; color: #57606a; "
            "padding: 2px 9px; }"
            "QFrame#unitValueBox QLabel { color: #57606a; padding-right: 9px; }"
            "QPushButton#primaryButton { min-height: 34px; padding: 4px 16px; border: 0; "
            "border-radius: 7px; background: #0969da; color: #ffffff; font-weight: 700; }"
            "QPushButton#primaryButton:hover { background: #0550ae; }"
            "QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover { background: #eaeef2; }"
            "QPushButton#primaryButton:disabled { background: #d0d7de; color: #8c959f; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Adicionar ação")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(10)

        target_row = QHBoxLayout()
        target_row.setContentsMargins(0, 0, 0, 0)
        target_row.setSpacing(20)
        self.node_button = QRadioButton("Nó")
        self.member_button = QRadioButton("Barra")
        self.plate_button = QRadioButton("Placa")
        self.plate_button.setAccessibleName("Lançar ação em placas")
        self.node_button.setAccessibleName("Lançar ação em nós")
        self.member_button.setAccessibleName("Lançar ação em barras")
        self.node_button.setChecked(True)
        self.node_button.toggled.connect(self._target_changed)
        self.member_button.toggled.connect(self._target_changed)
        self.plate_button.toggled.connect(self._target_changed)
        target_row.addWidget(self.node_button)
        target_row.addWidget(self.member_button)
        target_row.addWidget(self.plate_button)
        target_row.addStretch(1)
        content.addLayout(target_row)

        reference_row = QHBoxLayout()
        reference_row.setContentsMargins(0, 0, 0, 0)
        reference_row.setSpacing(8)
        reference_title = QLabel("Referência")
        reference_title.setObjectName("sectionLabel")
        reference_row.addWidget(reference_title)
        self.reference_switch = QFrame()
        self.reference_switch.setObjectName("referenceSwitch")
        reference_row.addWidget(self.reference_switch)
        reference_row.addStretch(1)
        content.addLayout(reference_row)

        self.values_layout = QVBoxLayout()
        self.values_layout.setContentsMargins(0, 0, 0, 0)
        self.values_layout.setSpacing(6)
        for label in self._field_labels:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            field_label = QLabel(label)
            field_label.setObjectName("sectionLabel")
            field_label.setFixedWidth(28)
            unit = "kN/m²" if label.startswith("P") else "kN" if label.startswith("F") and self.target_kind == "node" else "kNm"
            value_box = QFrame()
            value_box.setObjectName("unitValueBox")
            value_layout = QHBoxLayout(value_box)
            value_layout.setContentsMargins(0, 0, 0, 0)
            value_layout.setSpacing(0)
            field = QLineEdit()
            field.setObjectName("unitValue")
            field.setPlaceholderText("—")
            field.setAccessibleName(f"{label} ({unit})")
            value_layout.addWidget(field, 1)
            unit_label = QLabel(unit)
            unit_label.setObjectName(f"unit_{label}")
            value_layout.addWidget(unit_label)
            row.addWidget(field_label)
            row.addWidget(value_box, 1)
            self.values_layout.addLayout(row)
            self._field_rows[label] = (field_label, value_box)
            self._fields[label] = field
            self._unit_labels[label] = unit_label
            self._value_boxes[label] = value_box
        content.addLayout(self.values_layout)
        self.plate_hint = QLabel("Pressão normal à superfície, com perfis nos eixos locais X e Y. "
                                 "Informe um valor uniforme ou inicial;final (kN/m²).")
        self.plate_hint.setObjectName("hint")
        self.plate_hint.setWordWrap(True)
        content.addWidget(self.plate_hint)

        self.error_label = QLabel()
        self.error_label.setObjectName("hint")
        self.error_label.setStyleSheet("color: #cf222e;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        content.addWidget(self.error_label)

        content.addStretch(1)
        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel_button = QPushButton("Cancelar")
        cancel_button.setObjectName("secondaryButton")
        cancel_button.setAutoDefault(False)
        cancel_button.clicked.connect(self.reject)
        launch_button = QPushButton("Lançar")
        launch_button.setObjectName("primaryButton")
        launch_button.setDefault(True)
        launch_button.clicked.connect(self._launch)
        footer.addWidget(cancel_button)
        footer.addWidget(launch_button)
        content.addLayout(footer)
        outer.addLayout(content, 1)
        self.launch_button = launch_button

        self._target_changed(True)

    def _target_changed(self, checked: bool) -> None:
        if not checked:
            return
        self.target_kind = "plate" if self.plate_button.isChecked() else "node" if self.node_button.isChecked() else "bar"
        options = ("local",) if self.target_kind == "plate" else ("global",) if self.target_kind == "node" else ("global", "local")
        if self.reference not in options:
            self.reference = options[0]
        self._set_reference_options(options)
        force_unit = "kN" if self.target_kind == "node" else "kN/m"
        moment_unit = "kNm" if self.target_kind == "node" else "kNm/m"
        for label in self._fields:
            self._unit_labels[label].setText(force_unit if label.startswith("F") else moment_unit)
        self._update_field_editability()

    def _set_reference_options(self, options: tuple[str, ...]) -> None:
        layout = self.reference_switch.layout()
        if layout is None:
            layout = QHBoxLayout(self.reference_switch)
            layout.setContentsMargins(3, 3, 3, 3)
            layout.setSpacing(0)
        else:
            while layout.count():
                item = layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
        self._reference_buttons.clear()
        self._reference_group = QButtonGroup(self.reference_switch)
        self._reference_group.setExclusive(True)
        width = 62 if len(options) == 1 else 98
        self.reference_switch.setFixedSize(width, 30)
        if self._reference_indicator is None:
            self._reference_indicator = QFrame(self.reference_switch)
            self._reference_indicator.setObjectName("referenceIndicator")
            self._reference_indicator.setStyleSheet(
                "QFrame#referenceIndicator { background: #0969da; border: 0; border-radius: 10px; }"
            )
        button_width = 54 if len(options) == 1 else 46
        for reference in options:
            button = QToolButton(self.reference_switch)
            button.setObjectName("referenceButton")
            button.setText(reference.capitalize())
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedSize(button_width, 24)
            button.setChecked(reference == self.reference)
            button.clicked.connect(
                lambda checked=False, selected=reference: self._set_reference(selected)
            )
            self._reference_group.addButton(button)
            self._reference_buttons[reference] = button
            layout.addWidget(button)
        self._reference_indicator.setGeometry(self._reference_indicator_geometry(options))
        self._reference_indicator.lower()
        self._update_reference_switch_text()

    def _reference_indicator_geometry(self, options: tuple[str, ...] | None = None) -> QRect:
        active_options = options or tuple(self._reference_buttons)
        if len(active_options) == 1:
            return QRect(4, 5, 54, 20)
        return QRect(4, 5, 44, 20) if self.reference == "global" else QRect(51, 5, 42, 20)

    def _update_reference_switch_text(self) -> None:
        for reference, button in self._reference_buttons.items():
            color = "#ffffff" if reference == self.reference else "#57606a"
            palette = button.palette()
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(color))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
            button.setPalette(palette)
            button.update()

    def _set_reference(self, reference: str) -> None:
        if reference == self.reference:
            return
        self.reference = reference
        self._update_field_editability()
        self._update_reference_switch_text()
        self._animate_reference_switch()

    def _animate_reference_switch(self) -> None:
        indicator = self._reference_indicator
        if indicator is None:
            return
        if self._reference_switch_animation is not None:
            self._reference_switch_animation.stop()
        animation = QPropertyAnimation(indicator, b"geometry", indicator)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        animation.setStartValue(indicator.geometry())
        animation.setEndValue(self._reference_indicator_geometry())
        self._reference_switch_animation = animation
        animation.start()

    def _update_field_editability(self) -> None:
        member_global = self.target_kind == "bar" and self.reference == "global"
        self.plate_hint.setVisible(self.target_kind == "plate")
        for label, field in self._fields.items():
            visible = label.startswith("P") == (self.target_kind == "plate")
            for widget in self._field_rows[label]:
                widget.setVisible(visible)
            disabled = not visible or (member_global and label.startswith("M"))
            field.setReadOnly(disabled)
            field.setEnabled(not disabled)
            value_box = self._value_boxes[label]
            value_box.setProperty("disabledValue", disabled)
            value_box.style().unpolish(value_box)
            value_box.style().polish(value_box)
            if disabled:
                self._unit_labels[label].clear()
                field.setPlaceholderText("")
            else:
                self._unit_labels[label].setText(
                    "kN/m²" if label.startswith("P") else "kN" if label.startswith("F") and self.target_kind == "node"
                    else "kN/m" if label.startswith("F")
                    else "kNm" if self.target_kind == "node"
                    else "kNm/m"
                )
                field.setPlaceholderText("—")

    def _launch(self) -> None:
        values: dict[str, tuple[float, ...]] = {}
        for label, field in self._fields.items():
            if not field.isEnabled():
                continue
            raw = field.text().strip()
            if not raw:
                continue
            parts = [part.strip() for part in raw.split(";")]
            if self.target_kind == "node" or label.startswith("M"):
                if len(parts) != 1:
                    self._show_error(f"Informe apenas um valor para {label}.")
                    return
            elif len(parts) not in (1, 2):
                self._show_error(f"Informe {label} como valor ou inicial;final.")
                return
            try:
                parsed = tuple(float(part.replace(",", ".")) for part in parts)
            except ValueError:
                self._show_error(f"Informe valores numéricos para {label}.")
                return
            if not all(math.isfinite(value) for value in parsed):
                self._show_error(f"Informe valores finitos para {label}.")
                return
            values[label] = parsed
        if not values:
            self._show_error("Informe pelo menos uma componente da ação.")
            return
        self._launch_data = self.target_kind, self.reference, values
        self.accept()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def launch_data(self) -> tuple[str, str, dict[str, tuple[float, ...]]]:
        return self._launch_data


class ErrorDialog(QDialog):
    """Mensagem de erro com a mesma moldura visual dos demais modais."""

    def __init__(self, message: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dados inválidos")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
            "QLabel#dialogMessage { color: #57606a; }"
            "QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover { background: #eaeef2; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Dados inválidos")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(12)
        message_label = QLabel(message)
        message_label.setObjectName("dialogMessage")
        message_label.setWordWrap(True)
        longest_line = max(message.splitlines() or [message], key=message_label.fontMetrics().horizontalAdvance)
        natural_width = message_label.fontMetrics().horizontalAdvance(longest_line) + 64
        self.setFixedWidth(max(360, min(620, natural_width)))
        content.addWidget(message_label)
        footer = QHBoxLayout()
        footer.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("secondaryButton")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        content.addLayout(footer)
        outer.addLayout(content)
        self.adjustSize()


class DetailingExportSuccessDialog(QDialog):
    """Compact confirmation for a successfully exported detailing view."""

    def __init__(self, parent=None, message="Arquivo DXF exportado com sucesso"):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedWidth(360)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QLabel { color: #24292f; }"
            "QPushButton#closeProperties { min-height: 34px; padding: 4px 14px; "
            "border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#closeProperties:hover { background: #eaeef2; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(16)
        message_label = QLabel(message)
        message_label.setWordWrap(False)
        layout.addWidget(message_label)
        footer = QHBoxLayout()
        footer.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("closeProperties")
        close_button.setAutoDefault(False)
        close_button.setIcon(QIcon())
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        layout.addLayout(footer)
        self.adjustSize()


class AboutDialog(QDialog):
    """Informações do aplicativo no mesmo quadro dos demais diálogos."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sobre")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(480, 360)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
            "QLabel#aboutTitle { color: #24292f; font-size: 18px; font-weight: 700; }"
            "QLabel#aboutVersion, QLabel#aboutDescription, QLabel#aboutLicense { color: #57606a; }"
            "QLabel#aboutSection { color: #57606a; font-size: 12px; font-weight: 600; }"
            "QLabel#aboutLink { color: #0969da; }"
            "QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover { background: #eaeef2; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Sobre")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(22, 20, 22, 18)
        content.setSpacing(8)
        content.addWidget(_brand_lockup(self, f"Versão {PROJECT_VERSION}"))
        content.addSpacing(6)

        site_label = QLabel("Site do projeto")
        site_label.setObjectName("aboutSection")
        content.addWidget(site_label)
        site_link = QLabel(f'<a href="{PROJECT_SITE_URL}">www.opensa.com.br</a>')
        site_link.setObjectName("aboutLink")
        site_link.setOpenExternalLinks(True)
        site_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        content.addWidget(site_link)

        github_label = QLabel("Código-fonte")
        github_label.setObjectName("aboutSection")
        content.addWidget(github_label)
        github_link = QLabel(f'<a href="{PROJECT_GITHUB_URL}">github.com/jadirparreira/open-structural-analysis</a>')
        github_link.setObjectName("aboutLink")
        github_link.setOpenExternalLinks(True)
        github_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        content.addWidget(github_link)

        license_label = QLabel("Distribuído sob a licença GPL-3.0-or-later.")
        license_label.setObjectName("aboutLicense")
        content.addWidget(license_label)
        content.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("secondaryButton")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        content.addLayout(footer)
        outer.addLayout(content, 1)


def _settings_navigation(parent=None) -> QListWidget:
    navigation = QListWidget(parent)
    navigation.setFixedWidth(170)
    navigation.setSpacing(8)
    navigation.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    navigation.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    navigation.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
    navigation.setStyleSheet(
        "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
        "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
        "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
        "QListWidget:focus { outline: none; border: 0; }"
    )
    return navigation


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        self.setWindowTitle("Propriedades")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(640, 400)
        self.materials = parent.model.materials if parent is not None and hasattr(parent, "model") else {}
        self.material_types = parent.model.material_types if parent is not None and hasattr(parent, "model") else {}
        self.setStyleSheet("QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
                           "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
                           "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
                           "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
                           "QListWidget:focus { outline: none; border: 0; }"
                           "QComboBox::drop-down { width: 0px; border: 0; }"
                           "QComboBox::down-arrow { image: none; }"
                           "QPushButton#closeProperties { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #f6f8fa; }"
                           "QPushButton#closeProperties:hover { background: #eaeef2; }")
        outer = QVBoxLayout(self); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        titlebar = QFrame(); titlebar.setObjectName("titleBar"); titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar); titlebar_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel("Propriedades"); title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title); titlebar_layout.addStretch()
        outer.addWidget(titlebar)
        layout = QHBoxLayout(); layout.setContentsMargins(0, 0, 0, 0)
        categories = _settings_navigation(self)
        categories.addItems(["Materiais", "Seções"])
        pages = QStackedWidget()
        for title in ("Materiais", "Seções"):
            page = QWidget(); page_layout = QVBoxLayout(page)
            heading = QLabel(title); heading.setObjectName("dialogTitle")
            if title == "Materiais":
                page_layout.addSpacing(10)
                values = self.materials
                material_combo = SelectorComboBox(); material_combo.addItems(values)
                material_row = QHBoxLayout(); material_row.addWidget(material_combo, 1)
                add_button = QToolButton(); add_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "plus.svg"))); add_button.setToolTip("Adicionar material")
                remove_button = QToolButton(); remove_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "trash-2.svg"))); remove_button.setToolTip("Remover material")
                for tool_button in (add_button, remove_button):
                    tool_button.setFixedSize(36, 36); tool_button.setIconSize(QSize(30, 30))
                    tool_button.setStyleSheet("QToolButton { background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; }"
                                             "QToolButton:hover { background: #eaeef2; }")
                material_row.addWidget(add_button); material_row.addWidget(remove_button); page_layout.addLayout(material_row)
                form = QFormLayout(); fields = []; field_labels = []
                labels = (
                    "Módulo de elasticidade", "Módulo de cisalhamento", "Coeficiente de Poisson",
                    "Peso específico", "Tensão de escoamento", "Tensão de ruptura",
                )
                type_combo = SelectorComboBox(); type_combo.addItems(["Aço", "Concreto", "Madeira"])
                type_combo.setCurrentText(self.material_types.get(material_combo.currentText(), "Aço"))
                form.addRow("Tipo de material", type_combo)
                units = ("kN/m²", "kN/m²", "", "kN/m³", "kN/m²", "kN/m²")
                initial_material = material_combo.currentText()
                initial_values = tuple(values[initial_material])
                if len(initial_values) < len(labels):
                    initial_values += (0.0,) * (len(labels) - len(initial_values))
                for label, unit, value in zip(labels, units, initial_values):
                    box = QFrame(); box.setObjectName("unitInputBox")
                    box.setStyleSheet("QFrame#unitInputBox { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; background: #ffffff; } QFrame#unitInputBox QDoubleSpinBox { border: 0; background: transparent; color: #24292f; padding: 2px 9px; } QFrame#unitInputBox QLabel { color: #57606a; padding-right: 9px; }")
                    row = QHBoxLayout(box); row.setContentsMargins(0, 0, 0, 0); row.setSpacing(0)
                    field = QDoubleSpinBox(); field.setDecimals(3); field.setRange(0, 1e12); field.setValue(value)
                    field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons); field.setMinimumWidth(0)
                    row.addWidget(field, 1)
                    if unit:
                        row.addWidget(QLabel(unit))
                    label_widget = QLabel(label)
                    form.addRow(label_widget, box); fields.append(field); field_labels.append(label_widget)
                def current_values():
                    properties = [field.value() for field in fields[:4]]
                    strengths = [field.value() for field in fields[4:]] if type_combo.currentText() == "Aço" else [0.0, 0.0]
                    return tuple(properties + strengths)

                def save_current_material(*_args):
                    self.window.material_service.upsert(
                        material_combo.currentText(), type_combo.currentText(), current_values()
                    )
                    update_remove_button()

                def set_strength_visibility(material_type):
                    visible = material_type == "Aço"
                    for field, label in zip(fields[4:], field_labels[4:]):
                        label.setVisible(visible)
                        field.parentWidget().setVisible(visible)
                    # Poisson is also used by the equivalent isotropic plate model.
                    fields[2].parentWidget().setVisible(True)
                    field_labels[2].setVisible(True)
                    field_labels[0].setText({
                        "Concreto": "Elasticidade secante (Ecs)",
                        "Madeira": "Elasticidade paralela (E0,m)",
                    }.get(material_type, "Módulo de elasticidade"))

                def update_remove_button():
                    remove_button.setEnabled(material_combo.currentText() not in PROTECTED_MATERIALS)

                for field in fields:
                    field.valueChanged.connect(save_current_material)
                type_combo.currentTextChanged.connect(save_current_material)
                type_combo.currentTextChanged.connect(set_strength_visibility)
                set_strength_visibility(type_combo.currentText())
                update_remove_button()
                def load_material(material):
                    for field in fields:
                        field.blockSignals(True)
                    material_values = tuple(values[material])
                    if len(material_values) < len(fields):
                        material_values += (0.0,) * (len(fields) - len(material_values))
                    for field, value in zip(fields, material_values):
                        field.setValue(value)
                    for field in fields:
                        field.blockSignals(False)
                    type_combo.blockSignals(True)
                    type_combo.setCurrentText(self.material_types.get(material, "Aço"))
                    type_combo.blockSignals(False)
                    set_strength_visibility(type_combo.currentText())
                    update_remove_button()
                material_combo.currentTextChanged.connect(load_material)
                def add_material():
                    dialog = QInputDialog(self)
                    dialog.setWindowTitle("Adicionar material")
                    dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
                    dialog.setLabelText("Nome do material:")
                    dialog.setOkButtonText("Adicionar")
                    dialog.setCancelButtonText("Cancelar")
                    dialog.setStyleSheet("QInputDialog { background: #ffffff; border: 0; }"
                                         "QLabel { color: #57606a; }"
                                         "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; padding: 2px 9px; background: #ffffff; }"
                                         "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; background: #f6f8fa; color: #57606a; }"
                                         "QPushButton:hover { background: #eaeef2; }")
                    for dialog_button in dialog.findChildren(QPushButton):
                        dialog_button.setIcon(QIcon())
                    ok = dialog.exec() == QDialog.DialogCode.Accepted
                    name = dialog.textValue()
                    if ok and name.strip() and name.strip() not in values:
                        self.window.material_service.upsert(
                            name.strip(), type_combo.currentText(), current_values()
                        )
                        material_combo.addItem(name.strip()); material_combo.setCurrentText(name.strip())
                def remove_material():
                    name = material_combo.currentText()
                    if name not in PROTECTED_MATERIALS:
                        self.window.material_service.remove(name); material_combo.removeItem(material_combo.currentIndex())
                add_button.clicked.connect(add_material); remove_button.clicked.connect(remove_material)
                page_layout.addLayout(form)
            else:
                section_row = QHBoxLayout()
                section_row.addWidget(QLabel("Tipo de material"))
                section_material = SelectorComboBox()
                section_material.addItems(["Aço", "Concreto", "Madeira"])
                section_row.addWidget(section_material, 1)
                page_layout.addLayout(section_row)
                section_catalog = {
                    "Aço": ["W Laminado", "HP Laminado", "I Laminado", "U Laminado", "L Laminado", "T Laminado", "U Formado", "C Formado", "Z Formado", "Z90 Formado", "L Formado", "Cartola Formado", "Tubular Circular", "Tubular Quadrado", "Tubular Retangular", "Barra Circular", "Barra Quadrada", "Barra Retangular"],
                    "Concreto": ["Retangular", "Circular", "Tipo L", "Tipo T", "Tipo I", "Tipo U", "Tipo +", "Retangular Vazado", "Circular Vazado"],
                    "Madeira": ["Circular", "Quadrada", "Retangular"],
                }
                all_sections = section_catalog["Aço"]
                included = self.window.model.sections.get("Aço") or all_sections
                available = [section for section in all_sections if section not in included]
                lists = QHBoxLayout(); available_list = QListWidget(); included_list = QListWidget()
                lists.setContentsMargins(0, 0, 0, 0)
                available_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                included_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
                for section_list in (available_list, included_list):
                    section_list.setSpacing(0)
                    section_list.setUniformItemSizes(True)
                available_list.addItems([s.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado") for s in available]); included_list.addItems([s.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado") for s in included])
                for section_list in (available_list, included_list):
                    for row in range(section_list.count()):
                        item = section_list.item(row)
                        item.setData(Qt.ItemDataRole.UserRole, all_sections.index(item.text().replace("Ue Formado", "C Formado").replace("Cr Formado", "Cartola Formado")))
                        item.setSizeHint(QSize(0, 34))
                transfer = QVBoxLayout(); transfer.addStretch()
                add_section = QToolButton(); add_section.setText("←")
                remove_section = QToolButton(); remove_section.setText("→")
                transfer.addWidget(add_section); transfer.addWidget(remove_section); transfer.addStretch()
                included_label = QLabel("Inclusos")
                available_label = QLabel("Disponíveis")
                list_columns = QVBoxLayout(); list_columns.setContentsMargins(0, 0, 0, 0); list_columns.addWidget(included_label); list_columns.addWidget(included_list, 1)
                available_columns = QVBoxLayout(); available_columns.setContentsMargins(0, 0, 0, 0); available_columns.addWidget(available_label); available_columns.addWidget(available_list, 1)
                lists.addLayout(list_columns, 1); lists.addLayout(transfer); lists.addLayout(available_columns, 1)
                lists_widget = QWidget()
                lists_widget.setLayout(lists)
                page_layout.addWidget(lists_widget, 1)
                add_section.clicked.connect(lambda: (self._transfer_section(available_list, included_list), self._save_sections(section_material.currentText(), included_list)))
                remove_section.clicked.connect(lambda: (self._transfer_section(included_list, available_list), self._save_sections(section_material.currentText(), included_list)))
                section_material.currentTextChanged.connect(
                    lambda material: load_sections(material)
                )

                def load_sections(material):
                    catalog = section_catalog[material]
                    saved = self.window.model.sections.get(material, [])
                    included_list.clear(); available_list.clear()
                    included_list.addItems([item.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado") for item in catalog if item in saved])
                    available_list.addItems([item.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado") for item in catalog if item not in saved])
                    for section_list in (available_list, included_list):
                        for row in range(section_list.count()):
                            item = section_list.item(row)
                            item.setData(Qt.ItemDataRole.UserRole, catalog.index(item.text().replace("Ue Formado", "C Formado").replace("Cr Formado", "Cartola Formado")))
                            item.setSizeHint(QSize(0, 34))
            page_layout.addStretch()
            close_button = QPushButton("Fechar"); close_button.setObjectName("closeProperties")
            close_button.clicked.connect(self.accept)
            close_row = QHBoxLayout(); close_row.addStretch(); close_row.addWidget(close_button)
            page_layout.addLayout(close_row)
            pages.addWidget(page)
        categories.currentRowChanged.connect(pages.setCurrentIndex)
        categories.setCurrentRow(0)
        layout.addWidget(categories); layout.addWidget(pages, 1)
        outer.addLayout(layout, 1)

    @staticmethod
    def _transfer_section(source: QListWidget, target: QListWidget) -> None:
        for item in source.selectedItems():
            target.addItem(source.takeItem(source.row(item)))
        items = [target.takeItem(0) for _ in range(target.count())]
        for item in sorted(items, key=lambda item: item.data(Qt.ItemDataRole.UserRole)):
            item.setSizeHint(QSize(0, 34))
            target.addItem(item)

    def _save_sections(self, material: str, included_list: QListWidget) -> None:
        self.window.section_service.set_included_families(
            material, [included_list.item(i).text().replace("Ue Formado", "C Formado").replace("Cr Formado", "Cartola Formado") for i in range(included_list.count())]
        )


class _ComponentDetailPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._segments = ()
        self._rotation_degrees = 0
        self.setMinimumSize(140, 112)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_segments(self, segments) -> None:
        self._segments = tuple(segments or ())
        self.update()

    def set_rotation(self, degrees: int) -> None:
        self._rotation_degrees = int(degrees) % 360
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        pen = QPen(QColor("#57606a"))
        pen.setWidthF(1.25)
        painter.setPen(pen)
        if not self._segments:
            return
        points = [point for segment in self._segments for point in segment]
        min_x = min(point[0] for point in points)
        max_x = max(point[0] for point in points)
        min_y = min(point[1] for point in points)
        max_y = max(point[1] for point in points)
        width = max(max_x - min_x, 1e-9)
        height = max(max_y - min_y, 1e-9)
        margin = 12.0
        rotated_width, rotated_height = (
            (height, width) if self._rotation_degrees % 180 else (width, height)
        )
        scale = min(max(1.0, self.width() - 2 * margin) / rotated_width,
                    max(1.0, self.height() - 2 * margin) / rotated_height)
        center_x = (min_x + max_x) / 2.0
        center_y = (min_y + max_y) / 2.0
        path = QPainterPath()
        painter.save()
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(self._rotation_degrees)
        for start, end in self._segments:
            path.moveTo(
                (start[0] - center_x) * scale,
                -(start[1] - center_y) * scale,
            )
            path.lineTo(
                (end[0] - center_x) * scale,
                -(end[1] - center_y) * scale,
            )
        painter.drawPath(path)
        painter.restore()


class _ComponentDetailWorkerSignals(QObject):
    finished = Signal(object, int, object, object)


class _ComponentDetailViewsWorker(QRunnable):
    def __init__(self, model, marker_radius, group_key, generation, group):
        super().__init__()
        self.model = model
        self.marker_radius = marker_radius
        self.group_key = group_key
        self.generation = generation
        self.group = group
        self.signals = _ComponentDetailWorkerSignals()

    def run(self):
        try:
            views = ComponentDetailsDialog._build_group_views(
                self.model, self.marker_radius, self.group,
            )
            self.signals.finished.emit(self.group_key, self.generation, views, None)
        except Exception as exc:
            _LOGGER.exception("Falha ao gerar visualizações do componente")
            self.signals.finished.emit(self.group_key, self.generation, None, str(exc))


class ComponentDetailsDialog(QDialog):
    """Choose orthographic detail views for groups of identical node components."""

    CONNECTED_MEMBER_LIMIT_MM = 1000.0
    _VIEW_DEFINITIONS = (
        ("superior", "Superior", "top"),
        ("inferior", "Inferior", "bottom"),
        ("leste", "Leste", "east"),
        ("oeste", "Oeste", "west"),
        ("norte", "Norte", "north"),
        ("sul", "Sul", "south"),
    )
    _DIRECTIONS = {
        "top": (2, 1), "bottom": (2, -1),
        "east": (0, 1), "west": (0, -1),
        "north": (1, 1), "south": (1, -1),
    }

    def __init__(self, parent=None, *, editing_group_id: str | None = None, existing_views=()):
        super().__init__(parent)
        self._window = parent
        self._groups = self._collect_component_groups()
        self._editing_group_id = str(editing_group_id) if editing_group_id else None
        self._existing_views_by_direction = {}
        self._preview_rotations: dict[tuple[object, str], int] = {}
        if self._editing_group_id:
            for view in existing_views:
                metadata = view.get("component_detail_group")
                if isinstance(metadata, dict) and str(metadata.get("id")) == self._editing_group_id:
                    direction = str(metadata.get("direction", "")).casefold()
                    self._existing_views_by_direction[direction] = copy.deepcopy(view)
            target_key = next((
                key for key in self._groups
                if hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:12] == self._editing_group_id
                or any(
                    hashlib.sha1(repr(legacy_key).encode("utf-8")).hexdigest()[:12]
                    == self._editing_group_id
                    for legacy_key in self._groups[key]["legacy_parameter_keys"]
                )
                or any(
                    hashlib.sha1(repr(node_name).encode("utf-8")).hexdigest()[:12]
                    == self._editing_group_id
                    for node_name in self._groups[key]["nodes"]
                )
            ), None)
            self._groups = ({target_key: self._groups[target_key]} if target_key is not None else {})
            if target_key is not None:
                for view in self._existing_views_by_direction.values():
                    metadata = view.get("component_detail_group", {})
                    direction_name = str(metadata.get("direction", "")).casefold()
                    direction_key = next((
                        direction for _key, title, direction in self._VIEW_DEFINITIONS
                        if title.casefold() == direction_name
                    ), None)
                    if direction_key is not None:
                        self._preview_rotations[(target_key, direction_key)] = int(
                            metadata.get("preview_rotation_degrees", 0)
                        ) % 360
        self._active_group_key = None
        self._group_views_cache = {}
        self._generation = 0
        self._loading_key = None
        self._views_ready = False
        self._thread_pool = QThreadPool.globalInstance()
        self.result_views = []
        dialog_title = "Configurar vistas do grupo" if self._editing_group_id else "Adicionar detalhe"
        self.setWindowTitle(dialog_title)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(1120, 600)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:hover { background: #eaeef2; color: #24292f; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QListWidget:focus { outline: none; border: 0; }"
            "QPushButton#detailViewButton { border: 0; border-radius: 6px; padding: 8px 10px; "
            "text-align: left; background: transparent; }"
            "QPushButton#detailViewButton:hover, QPushButton#detailViewButton:checked { background: transparent; }"
            "QPushButton#detailViewButton:checked QLabel#detailViewTitle { color: #24292f; }"
            "QLabel#detailViewTitle { color: #57606a; font-size: 14px; font-weight: 400; background: transparent; }"
            "QLabel#detailViewSystemName { color: #57606a; font-size: 10px; background: transparent; }"
            "QFrame#componentDetailCard { background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; }"
            "QLabel#componentDetailLoading { color: #57606a; font-size: 14px; background: transparent; }"
            "QPushButton#componentDetailsClose { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#componentDetailsClose:hover { background: #eaeef2; }"
            "QPushButton#componentDetailsAdd { min-height: 34px; padding: 4px 14px; border: 1px solid #0969da; border-radius: 7px; color: #ffffff; background: #0969da; }"
            "QPushButton#componentDetailsAdd:hover { background: #0550ae; }"
            "QCheckBox { color: #24292f; spacing: 8px; background: transparent; }"
            "QCheckBox::indicator { width: 17px; height: 17px; border: 1px solid #8c959f; border-radius: 4px; background: #ffffff; }"
            "QCheckBox::indicator:checked { background: #0969da; border-color: #0969da; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        title_bar = QFrame()
        title_bar.setObjectName("titleBar")
        title_bar.setFixedHeight(40)
        title_layout = QHBoxLayout(title_bar)
        title_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel(dialog_title)
        title.setObjectName("windowTitle")
        title_layout.addWidget(title)
        title_layout.addStretch()
        outer.addWidget(title_bar)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        self.component_list = QListWidget()
        self.component_list.setFixedWidth(255)
        self.component_list.setSpacing(4)
        self.component_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.component_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.component_list.setCursor(Qt.CursorShape.PointingHandCursor)
        content.addWidget(self.component_list)

        main = QWidget()
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(12, 12, 12, 10)
        main_layout.setSpacing(0)
        self._loading_label = QLabel("Carregando visualização do componente…")
        self._loading_label.setObjectName("componentDetailLoading")
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(self._loading_label, 1)
        grid_host = QWidget()
        self._grid_host = grid_host
        self._cards_grid = QGridLayout(grid_host)
        self._cards_grid.setContentsMargins(0, 0, 0, 0)
        self._cards_grid.setSpacing(10)
        self._cards = {}
        self._card_rotate_buttons = {}
        for index, (key, title_text, direction_key) in enumerate(self._VIEW_DEFINITIONS):
            card = QFrame()
            card.setObjectName("componentDetailCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(10, 8, 10, 8)
            card_layout.setSpacing(5)
            card_header = QHBoxLayout()
            card_header.setContentsMargins(0, 0, 0, 0)
            card_header.setSpacing(6)
            checkbox = QCheckBox(title_text)
            checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
            checkbox.setEnabled(False)
            checkbox.toggled.connect(self._update_add_button)
            card_header.addWidget(checkbox)
            card_header.addStretch(1)
            rotate_button = QToolButton(card)
            rotate_button.setFixedSize(34, 34)
            rotate_button.setCursor(Qt.CursorShape.PointingHandCursor)
            rotate_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "rotate-cw.svg")))
            rotate_button.setIconSize(QSize(18, 18))
            rotate_button.setToolTip("Girar a prévia em 90°")
            rotate_button.setAccessibleName(f"Girar prévia {title_text} em 90 graus")
            rotate_button.setEnabled(False)
            rotate_button.setStyleSheet(
                "QToolButton { background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; } "
                "QToolButton:hover { background: #eaeef2; }"
            )
            rotate_button.clicked.connect(
                lambda _checked=False, direction=direction_key: self._rotate_preview(direction)
            )
            card_header.addWidget(rotate_button)
            card_layout.addLayout(card_header)
            preview = _ComponentDetailPreview(card)
            card_layout.addWidget(preview, 1)
            row, column = divmod(index, 3)
            self._cards_grid.addWidget(card, row, column)
            self._cards[key] = (checkbox, preview, direction_key)
            self._card_rotate_buttons[key] = rotate_button
        for index in range(3):
            self._cards_grid.setColumnStretch(index, 1)
        self._cards_grid.setRowStretch(0, 1)
        self._cards_grid.setRowStretch(1, 1)
        main_layout.addWidget(grid_host, 1)
        footer = QHBoxLayout()
        footer.setSpacing(8)
        footer.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("componentDetailsClose")
        close_button.setAutoDefault(False)
        close_button.clicked.connect(self.reject)
        footer.addWidget(close_button)
        self._add_button = QPushButton("Adicionar detalhes")
        if self._editing_group_id:
            self._add_button.setText("Aplicar")
        self._add_button.setObjectName("componentDetailsAdd")
        self._add_button.setAutoDefault(False)
        self._add_button.setEnabled(False)
        self._add_button.clicked.connect(self._accept_selected_views)
        footer.addWidget(self._add_button)
        main_layout.addLayout(footer)
        content.addWidget(main, 1)
        outer.addLayout(content, 1)

        for key, group in self._groups.items():
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 62))
            self.component_list.addItem(item)
            group["item"] = item
            button = QPushButton()
            button.setObjectName("detailViewButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAutoDefault(False)
            button.setToolTip(group.get("members_tooltip", group["label"]))
            layout = QVBoxLayout(button)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(1)
            title_label = QLabel(group["label"])
            title_label.setObjectName("detailViewTitle")
            component_label = QLabel(group["component_label"])
            component_label.setObjectName("detailViewSystemName")
            layout.addWidget(title_label)
            layout.addWidget(component_label)
            self.component_list.setItemWidget(item, button)
            button.clicked.connect(lambda _checked=False, group_key=key: self._select_group(group_key))
            group["button"] = button
        if self._groups:
            first = next(iter(self._groups))
            self._select_group(first)
        else:
            self._loading_label.setText("Nenhuma chapa de base/topo ou de degrau foi encontrada no modelo")
            self._grid_host.hide()

    def _collect_component_groups(self):
        groups = {}
        model = getattr(self._window, "model", None)
        display_names = getattr(model, "node_display_names", {})

        def freeze(value):
            if isinstance(value, dict):
                return tuple(sorted((str(key), freeze(item)) for key, item in value.items()))
            if isinstance(value, (list, tuple)):
                return tuple(freeze(item) for item in value)
            if isinstance(value, set):
                return tuple(sorted((freeze(item) for item in value), key=repr))
            if hasattr(value, "item"):
                try:
                    return freeze(value.item())
                except (TypeError, ValueError):
                    pass
            return value

        for node_name, node in getattr(model, "nodes", {}).items():
            assignment = getattr(node, "component", None)
            if assignment is None or assignment.component_id not in {"base_plate", "stair_plate"}:
                continue
            parameters = dict(assignment.parameters)
            full_parameter_key = tuple(sorted(
                (str(key), freeze(value)) for key, value in parameters.items()
            ))
            parameter_key = tuple(
                (key, value) for key, value in full_parameter_key
                if key.casefold() != "plano"
            )
            # Preserve existing base-plate group IDs and namespace stair groups.
            if assignment.component_id == "stair_plate":
                parameter_key = (("component_id", "stair_plate"), *parameter_key)
            component_label = ("Chapa de degrau" if assignment.component_id == "stair_plate"
                               else "Chapa de base/topo")
            identity = str(node.name)
            display_name = str(display_names.get(node_name, "")).strip()
            label = f"{identity} · {display_name}" if display_name else identity
            if parameter_key not in groups:
                groups[parameter_key] = {
                    "parameters": parameters,
                    "nodes": [],
                    "labels": [],
                    "label": label,
                    "component_label": component_label,
                    "component_id": assignment.component_id,
                    "legacy_parameter_keys": set(),
                }
            groups[parameter_key]["legacy_parameter_keys"].add(full_parameter_key)
            groups[parameter_key]["nodes"].append(str(node_name))
            groups[parameter_key]["labels"].append(label)
        for group in groups.values():
            members = group.pop("labels")
            if len(members) > 1:
                group["label"] = f"{members[0]} ({len(members)}x)"
                group["component_label"] += f" · {len(members)} nós"
                group["members_tooltip"] = "\n".join(members)
            else:
                group["members_tooltip"] = members[0] if members else ""
        return groups

    def _select_group(self, key) -> None:
        if key not in self._groups:
            return
        if key == self._active_group_key and self._loading_key == key:
            return
        self._active_group_key = key
        self._generation += 1
        generation = self._generation
        self._views_ready = False
        for group_key, group in self._groups.items():
            group["button"].setChecked(group_key == key)
        group = self._groups[key]
        self.component_list.setCurrentItem(group["item"])
        for checkbox, _preview, _direction in self._cards.values():
            checkbox.setEnabled(False)
        for button in self._card_rotate_buttons.values():
            button.setEnabled(False)
        if key not in self._group_views_cache:
            self._loading_key = key
            self._loading_label.setText("Carregando visualização do componente…")
            self._loading_label.show()
            self._grid_host.hide()
            self._update_add_button()
            model = self._window.model
            marker_radius = float(getattr(self._window.scene, "_marker_radius_current", 0.05))
            worker = _ComponentDetailViewsWorker(
                model, marker_radius, key, generation, group,
            )
            worker.signals.finished.connect(self._component_views_ready)
            self._thread_pool.start(worker)
            return
        self._display_group_views(self._group_views_cache[key])

    def _component_views_ready(self, key, generation: int, views, error) -> None:
        if generation != self._generation or key != self._active_group_key:
            return
        self._loading_key = None
        if error is not None:
            self._loading_label.setText("Não foi possível carregar a visualização do componente.")
            self._grid_host.hide()
            self._loading_label.show()
            self._views_ready = False
            self._update_add_button()
            return
        self._group_views_cache[key] = views
        self._display_group_views(views)

    def _display_group_views(self, views) -> None:
        for name, (_checkbox, preview, direction_key) in self._cards.items():
            preview.set_segments(views[direction_key]["segments"])
            preview.set_rotation(self._preview_rotations.get((self._active_group_key, direction_key), 0))
            self._card_rotate_buttons[name].setEnabled(True)
        for name, (checkbox, _preview, _direction) in self._cards.items():
            if self._editing_group_id:
                direction_name = next(
                    title for key, title, _direction_key in self._VIEW_DEFINITIONS if key == name
                ).casefold()
                checkbox.setChecked(direction_name in self._existing_views_by_direction)
            checkbox.setEnabled(True)
        self._views_ready = True
        self._loading_key = None
        self._loading_label.hide()
        self._grid_host.show()
        self._update_add_button()

    def _rotate_preview(self, direction_key: str) -> None:
        if self._active_group_key is None or not self._views_ready:
            return
        rotation_key = (self._active_group_key, direction_key)
        rotation = (self._preview_rotations.get(rotation_key, 0) + 90) % 360
        self._preview_rotations[rotation_key] = rotation
        card_key = next(
            key for key, (_checkbox, _preview, direction) in self._cards.items()
            if direction == direction_key
        )
        self._cards[card_key][1].set_rotation(rotation)

    @staticmethod
    def _rotate_xy_clockwise(point):
        return (float(point[1]), -float(point[0]))

    @classmethod
    def _rotate_component_view_data(cls, source: dict, rotation_degrees: int) -> dict:
        data = copy.deepcopy(source)
        quarter_turns = (int(rotation_degrees) // 90) % 4
        rotate = cls._rotate_xy_clockwise
        for _ in range(quarter_turns):
            data["segments"] = tuple(
                (rotate(start), rotate(end)) for start, end in data.get("segments", ())
            )
            dimensions = []
            for original in data.get("dimensions", ()):
                dimension = dict(original)
                for key in ("start", "end"):
                    if dimension.get(key) is not None:
                        dimension[key] = rotate(dimension[key])
                if dimension.get("orthogonal_axis") in {"x", "y"}:
                    dimension["orthogonal_axis"] = "y" if dimension["orthogonal_axis"] == "x" else "x"
                dimensions.append(dimension)
            data["dimensions"] = tuple(dimensions)
            geometry = data.get("component_annotation_geometry")
            if isinstance(geometry, dict):
                geometry = dict(geometry)
                for key in ("plate_bounds", "body_bounds"):
                    bounds = geometry.get(key)
                    if bounds is not None and len(bounds) == 4:
                        x0, y0, x1, y1 = (float(value) for value in bounds)
                        corners = [rotate(point) for point in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))]
                        geometry[key] = (
                            min(point[0] for point in corners), min(point[1] for point in corners),
                            max(point[0] for point in corners), max(point[1] for point in corners),
                        )
                if geometry.get("weld_points") is not None:
                    geometry["weld_points"] = tuple(rotate(point) for point in geometry["weld_points"])
                data["component_annotation_geometry"] = geometry
            coordinate = data.get("coordinate")
            if coordinate is not None and len(coordinate) == 3:
                origin, right_point, up_point = coordinate
                origin = tuple(float(value) for value in origin)
                right = tuple(float(right_point[i]) - origin[i] for i in range(3))
                up = tuple(float(up_point[i]) - origin[i] for i in range(3))
                data["coordinate"] = (
                    origin,
                    tuple(origin[i] + up[i] for i in range(3)),
                    tuple(origin[i] - right[i] for i in range(3)),
                )
        geometry = data.get("component_annotation_geometry")
        plate_bounds = geometry.get("plate_bounds") if isinstance(geometry, dict) else None
        if plate_bounds is not None and len(plate_bounds) == 4:
            plate_min_x, plate_min_y = float(plate_bounds[0]), float(plate_bounds[1])
            normalized_dimensions = []
            for original in data.get("dimensions", ()):
                dimension = dict(original)
                axis = dimension.get("orthogonal_axis")
                if axis in {"x", "y"}:
                    offset = dimension.get("offset", (0.0, 0.0))
                    distance = math.hypot(float(offset[0]), float(offset[1]))
                    start = tuple(float(value) for value in dimension["start"])
                    end = tuple(float(value) for value in dimension["end"])
                    if axis == "x":
                        dimension["start"] = (start[0], plate_min_y)
                        dimension["end"] = (end[0], plate_min_y)
                        dimension["offset"] = (0.0, -distance)
                    else:
                        dimension["start"] = (plate_min_x, start[1])
                        dimension["end"] = (plate_min_x, end[1])
                        dimension["offset"] = (-distance, 0.0)
                normalized_dimensions.append(dimension)
            data["dimensions"] = tuple(normalized_dimensions)
        return data

    @classmethod
    def _rotate_existing_component_view(cls, view: dict, rotation_degrees: int) -> dict:
        result = copy.deepcopy(view)
        projection = result.get("projection", {})
        data = cls._rotate_component_view_data({
            "segments": result.get("segments", ()),
            "dimensions": result.get("dimensions", ()),
            "coordinate": projection.get("coordinate"),
            "component_annotation_geometry": result.get("component_annotation_geometry"),
        }, rotation_degrees)
        result["segments"] = data["segments"]
        result["dimensions"] = data["dimensions"]
        result["component_annotation_geometry"] = data.get("component_annotation_geometry")
        if data.get("coordinate") is not None:
            result.setdefault("projection", {})["coordinate"] = data["coordinate"]
        metadata = result.get("component_detail_group")
        if isinstance(metadata, dict):
            metadata["preview_rotation_degrees"] = int(rotation_degrees) % 360
        return result

    @staticmethod
    def _basis_for_parameters(parameters):
        plane = str(parameters.get("plano", "XY+"))
        basis = _BASE_PLATE_PLANE_BASES.get(plane, _BASE_PLATE_PLANE_BASES["XY+"])
        local_x, local_y, normal = (tuple(float(v) for v in axis) for axis in basis)
        angle = math.radians(float(parameters.get("rotacao_deg", 0.0)))
        cosine, sine = math.cos(angle), math.sin(angle)
        u = tuple(cosine * local_x[i] + sine * local_y[i] for i in range(3))
        v = tuple(-sine * local_x[i] + cosine * local_y[i] for i in range(3))
        return u, v, normal

    @classmethod
    def _build_group_views(cls, model, marker_radius, group, *, excluded_owners=()):
        parameters = group["parameters"]
        node_name = group["nodes"][0]
        node = model.nodes[node_name]
        origin = np.asarray((node.x, node.y, node.z), dtype=float)
        component_id = group.get("component_id", "base_plate")
        basis_parameters = parameters if component_id == "base_plate" else {**parameters, "plano": "XY+"}
        u, v, normal = cls._basis_for_parameters(basis_parameters)
        frame = np.asarray((u, v, normal), dtype=float)

        def to_component_coordinates(mesh):
            local = mesh.copy(deep=True)
            local.points = (np.asarray(local.points) - origin) @ frame.T
            return local

        mesh_origin = tuple(float(value) for value in origin)
        if component_id == "stair_plate":
            plate = stair_plate_mesh(parameters, mesh_origin)
            wood = stair_wood_mesh(parameters, mesh_origin)
            rods, washers, nuts = (), (), ()
            raw_meshes = (plate, wood) if wood.n_points else (plate,)
            owner_prefix = "componente:chapa_degrau"
        else:
            plate, rods, washers, nuts = base_plate_component_meshes(parameters, mesh_origin)
            raw_meshes = (plate, *rods, *washers, *nuts)
            owner_prefix = "componente:chapa_base"
        component_meshes = tuple(to_component_coordinates(mesh) for mesh in raw_meshes)
        meshes = list(component_meshes)
        owners = [f"{owner_prefix}:{index}" for index in range(len(component_meshes))]

        connected_members = {
            name for name, member in (
                *model.bars.items(), *getattr(model, "rigid_bars", {}).items(),
            )
            if node_name in (member.start_node, member.end_node)
        }
        detail_scene = _DetachedDetailingScene(
            SimpleNamespace(_marker_radius_current=marker_radius)
        )
        detail_solids = detail_scene.detailing_view_solid_meshes(model)
        half_limit = cls.CONNECTED_MEMBER_LIMIT_MM / 2000.0
        connection_points = []
        for name, solid in detail_solids:
            if name not in connected_members:
                continue
            local = to_component_coordinates(solid)
            planes = vtk.vtkPlaneCollection()
            for axis in range(3):
                for bound, sign in ((-half_limit, 1.0), (half_limit, -1.0)):
                    plane = vtk.vtkPlane()
                    plane.SetOrigin(*(bound if index == axis else 0.0 for index in range(3)))
                    plane.SetNormal(*(sign if index == axis else 0.0 for index in range(3)))
                    planes.AddItem(plane)
            clipper = vtk.vtkClipClosedSurface()
            clipper.SetInputData(local)
            clipper.SetClippingPlanes(planes)
            clipper.GenerateFacesOn()
            clipper.GenerateOutlineOn()
            clipper.Update()
            clipped = pv.wrap(clipper.GetOutput()).copy(deep=True)
            if not clipped.n_points or not clipped.n_cells:
                continue
            # Sample the connected profile at the plate face, not at the cropped cap.
            member = model.bars.get(name)
            if member is not None:
                other_name = member.end_node if member.start_node == node_name else member.start_node
                other = model.nodes[other_name]
                direction = (np.asarray((other.x, other.y, other.z)) - origin) @ frame.T
                face = float(parameters.get("espessura_mm", 20.0))/1000 if direction[2] >= 0 else 0.
                section = clipped.slice(normal=(0, 0, 1), origin=(0, 0, face))
                px0, px1, py0, py1, _pz0, _pz1 = component_meshes[0].bounds
                if section.n_points:
                    section = section.clip_box((px0, px1, py0, py1, face-1e-5, face+1e-5), invert=False)
                points = np.asarray(section.points)
                if not len(points):
                    all_points = np.asarray(clipped.points)
                    distances = np.abs(all_points[:, 2] - face)
                    points = all_points[(distances <= distances.min() + 1e-6)
                                        & (all_points[:, 0] >= px0-1e-6) & (all_points[:, 0] <= px1+1e-6)
                                        & (all_points[:, 1] >= py0-1e-6) & (all_points[:, 1] <= py1+1e-6)]
                connection_points.extend(points.tolist())
            meshes.append(clipped)
            owners.append(name)

        feature_edges = tuple(
            mesh.extract_feature_edges(
                boundary_edges=True, feature_edges=True, manifold_edges=False,
                non_manifold_edges=True, feature_angle=25.0,
            )
            for mesh in meshes
        )
        excluded = set(excluded_owners)
        visible_geometry = [
            (mesh, edge, owner) for mesh, edge, owner in zip(meshes, feature_edges, owners)
            if owner not in excluded
        ]
        visible_meshes = tuple(mesh for mesh, _edge, _owner in visible_geometry)
        visible_edges = tuple(edge for _mesh, edge, _owner in visible_geometry)
        visible_owners = tuple(owner for _mesh, _edge, owner in visible_geometry)
        local_axes = (
            (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0),
        )
        local_up = {
            "top": local_axes[1], "bottom": local_axes[1],
            "east": local_axes[2], "west": local_axes[2],
            "north": local_axes[2], "south": local_axes[2],
        }
        result = {}
        for key, (axis, sign) in cls._DIRECTIONS.items():
            camera = tuple(float(sign) * component for component in local_axes[axis])
            view_up = local_up[key]
            segments, segment_owners = (visible_segments_from_meshes(
                visible_meshes, camera, view_up, feature_edge_meshes=visible_edges,
                element_names=visible_owners, return_sources=True,
            ) if visible_meshes else ([], []))
            view_direction = tuple(-component for component in camera)
            right = (
                view_direction[1] * view_up[2] - view_direction[2] * view_up[1],
                view_direction[2] * view_up[0] - view_direction[0] * view_up[2],
                view_direction[0] * view_up[1] - view_direction[1] * view_up[0],
            )
            right_world = tuple(float(value) for value in np.asarray(right) @ frame)
            up_world = tuple(float(value) for value in np.asarray(view_up) @ frame)
            world_origin = tuple(float(value) for value in origin)
            plate_points = np.asarray(component_meshes[0].points, dtype=float)
            plate_projected = np.column_stack((plate_points @ np.asarray(right), plate_points @ np.asarray(view_up)))
            plate_min = plate_projected.min(axis=0)
            plate_max = plate_projected.max(axis=0)
            body_points = [point for line in segments for point in line]
            if not body_points:
                body_points = plate_projected.tolist()
            margin = max(0.04, float(parameters.get("largura_mm", 300.0)) / 1000.0 * 0.15)
            dimensions = []
            if component_id == "stair_plate":
                # Dimension steel and optional wooden tread separately, including thickness.
                for index, mesh in enumerate(component_meshes):
                    points = np.asarray(mesh.points, dtype=float)
                    projected = np.column_stack((points @ np.asarray(right), points @ np.asarray(view_up)))
                    lower, upper = projected.min(axis=0), projected.max(axis=0)
                    offset = margin * (2.0 + index * 1.5)
                    for axis, axis_name in enumerate(("x", "y")):
                        end = lower.copy()
                        end[axis] = upper[axis]
                        dimensions.append({
                            "start": tuple(map(float, lower)), "end": tuple(map(float, end)),
                            "offset": (0.0, -offset) if axis == 0 else (-offset, 0.0),
                            "orthogonal_axis": axis_name, "decimal_places": 1,
                        })
            elif key in {"top", "bottom"}:
                bolt_centers = []
                washer_start = 1 + len(rods)
                for bolt_mesh in component_meshes[washer_start:washer_start + len(washers)]:
                    points = np.asarray(bolt_mesh.points, dtype=float)
                    projected = np.column_stack((points @ np.asarray(right), points @ np.asarray(view_up)))
                    bolt_centers.append(tuple(projected.mean(axis=0)))
                bolt_x = sorted({round(center[0], 9) for center in bolt_centers})
                bolt_y = sorted({round(center[1], 9) for center in bolt_centers})
                chain_offset = margin * 2.0
                total_offset = margin * 3.5
                for first, second in zip([float(plate_min[0]), *bolt_x], [*bolt_x, float(plate_max[0])]):
                    dimensions.append({
                        "start": (first, float(plate_min[1])),
                        "end": (second, float(plate_min[1])),
                        "offset": (0.0, -chain_offset), "orthogonal_axis": "x",
                        "decimal_places": 0,
                    })
                dimensions.append({
                    "start": (float(plate_min[0]), float(plate_min[1])),
                    "end": (float(plate_max[0]), float(plate_min[1])),
                    "offset": (0.0, -total_offset), "orthogonal_axis": "x",
                    "decimal_places": 0,
                })
                for first, second in zip([float(plate_min[1]), *bolt_y], [*bolt_y, float(plate_max[1])]):
                    dimensions.append({
                        "start": (float(plate_min[0]), first),
                        "end": (float(plate_min[0]), second),
                        "offset": (-chain_offset, 0.0), "orthogonal_axis": "y",
                        "decimal_places": 0,
                    })
                dimensions.append({
                    "start": (float(plate_min[0]), float(plate_min[1])),
                    "end": (float(plate_min[0]), float(plate_max[1])),
                    "offset": (-total_offset, 0.0), "orthogonal_axis": "y",
                    "decimal_places": 0,
                })
            else:
                local_rods = component_meshes[1:1 + len(rods)]
                rod_points = min((np.asarray(rod.points, dtype=float) for rod in local_rods),
                                 key=lambda points: float(np.mean(points @ np.asarray(right))))
                rod_projected = np.column_stack((rod_points @ np.asarray(right), rod_points @ np.asarray(view_up)))
                rod_lower_y = float(rod_projected[:, 1].min())
                bottom_points = rod_projected[
                    np.isclose(rod_projected[:, 1], rod_lower_y, atol=1e-7),
                ]
                rod_center_x = float(bottom_points[:, 0].mean())
                plate_lower_y = float(plate_min[1])
                dimensions = [{
                    "start": (rod_center_x, plate_lower_y),
                    "end": (rod_center_x, rod_lower_y),
                    "offset": (float(plate_min[0]) - rod_center_x - margin * 2.0, 0.0), "orthogonal_axis": "y",
                    "decimal_places": 0,
                }]
            result[key] = {
                "segments": segments,
                "segment_owners": segment_owners,
                "dimensions": tuple(dimensions),
                "component_annotation_geometry": {
                    "plate_bounds": (*map(float, plate_min), *map(float, plate_max)),
                    "body_bounds": (
                        min(p[0] for p in body_points),
                        min(p[1] for p in body_points),
                        max(p[0] for p in body_points),
                        max(p[1] for p in body_points),
                    ),
                    "weld_points": tuple((float(np.dot(point, right)), float(np.dot(point, view_up)))
                                         for point in connection_points),
                },
                "coordinate": (
                    world_origin,
                    tuple(world_origin[i] + right_world[i] for i in range(3)),
                    tuple(world_origin[i] + up_world[i] for i in range(3)),
                ),
            }
        return result

    def _update_add_button(self, *_args) -> None:
        has_selection = any(
            checkbox.isChecked() for checkbox, _preview, _direction in self._cards.values()
        )
        self._add_button.setEnabled(
            self._active_group_key is not None and self._views_ready
            and (self._editing_group_id is not None or has_selection)
        )

    def _accept_selected_views(self) -> None:
        if self._active_group_key is None or not self._views_ready:
            return
        group = self._groups[self._active_group_key]
        generated = self._group_views_cache[self._active_group_key]
        component_id = group.get("component_id", "base_plate")
        model_revision = getattr(self._window.model, "revision", None)
        group_id = hashlib.sha1(repr(self._active_group_key).encode("utf-8")).hexdigest()[:12]
        self.result_views = []
        selected_definitions = [
            definition for definition in self._VIEW_DEFINITIONS
            if self._cards[definition[0]][0].isChecked()
        ]
        existing_metadata = next((
            view.get("component_detail_group") for view in self._existing_views_by_direction.values()
            if isinstance(view.get("component_detail_group"), dict)
        ), {})
        existing_identity = str(existing_metadata.get("identity", existing_metadata.get("title", "")))
        for view_slot, (key, title, direction_key) in enumerate(selected_definitions):
            preserved = self._existing_views_by_direction.get(title.casefold())
            if preserved is not None:
                preserved_metadata = preserved.get("component_detail_group", {})
                current_rotation = int(preserved_metadata.get("preview_rotation_degrees", 0)) % 360
                desired_rotation = self._preview_rotations.get(
                    (self._active_group_key, direction_key), current_rotation,
                )
                preserved = self._rotate_existing_component_view(
                    preserved, (desired_rotation - current_rotation) % 360,
                )
                metadata = preserved.setdefault("component_detail_group", {})
                metadata.update({
                    "id": group_id,
                    "parameter_key": group_id,
                    "members": tuple(group["nodes"]),
                    "direction": title,
                    "offset": view_slot,
                    "view_count": len(selected_definitions),
                    "preview_rotation_degrees": desired_rotation,
                })
                preserved["detail_view_key"] = f"component:{component_id}:{group_id}:{direction_key}"
                self.result_views.append(preserved)
                continue
            rotation = self._preview_rotations.get((self._active_group_key, direction_key), 0)
            data = self._rotate_component_view_data(generated[direction_key], rotation)
            identity = existing_identity or group["label"]
            view = {
                "name": f'{group["label"]} - {title}',
                "detail_view_key": f"component:{component_id}:{group_id}:{direction_key}",
                "model_revision": model_revision,
                "component_geometry_signature": node_component_geometry_signature(self._window.model),
                "linework_version": DETAILING_LINEWORK_VERSION,
                "segments": tuple(data["segments"]),
                "segment_owners": tuple(data["segment_owners"]),
                "projection": {
                    "plane": "custom", "coordinate": data["coordinate"],
                    "orientation": "Superior para inferior", "rotation_degrees": 0.0,
                    "upper_offset_cm": 0.0, "lower_offset_cm": 0.0,
                },
                "scale_denominator": 10.0,
                "identifications": [],
                "component_annotation_geometry": data.get("component_annotation_geometry"),
                "component_detail_group": {
                    "id": group_id,
                    "component_id": component_id, "parameter_key": group_id,
                    "members": tuple(group["nodes"]), "direction": title,
                    "title": identity, "identity": identity,
                    "preview_rotation_degrees": rotation,
                    "group_position": existing_metadata.get("group_position", (0.5, 0.53)),
                    "offset": view_slot,
                    "view_count": len(selected_definitions),
                    "label_position": existing_metadata.get("label_position", (0.5, 0.47)),
                },
                "dimensions": tuple(data.get("dimensions", ())),
            }
            self.result_views.append(view)
        palette = getattr(self._window, "project_sheets_palette", None)
        project = getattr(palette, "_project_settings", {})
        ensure_base_plate_annotations(self._window.model, self.result_views,
                                      float(project.get("view_element_text_height_mm", 3.)))
        if not self._editing_group_id:
            from .project_sheet import PAPER_SIZES_MM
            sheet_name = palette.sheet_selector.currentText() if palette is not None else ""
            sheet = getattr(palette, "_sheet_settings", {}).get(sheet_name, {})
            width, height = PAPER_SIZES_MM.get(sheet.get("paper_size", "A3"),
                (float(sheet.get("custom_width_mm", 420)), float(sheet.get("custom_height_mm", 297))))
            width, height = ((max(width, height), min(width, height)) if sheet.get("orientation", "Paisagem") == "Paisagem"
                             else (min(width, height), max(width, height)))
            width -= float(sheet.get("margin_left_mm", 25)) + float(sheet.get("margin_right_mm", 10))
            height -= float(sheet.get("margin_top_mm", 10)) + float(sheet.get("margin_bottom_mm", 10))
            reserved_top = 80. if sheet.get("title_block_visible", True) and sheet.get("title_block_position") == "Superior" else 0.
            reserved_bottom = 80. if sheet.get("title_block_visible", True) and not reserved_top else 0.
            arrange_base_plate_views(self.result_views, max(80, width-20), max(80, height),
                                     reserved_top, reserved_bottom)
        self.accept()


class DetailingViewsDialog(QDialog):
    """Preliminary view manager for the detailing workspace."""

    def __init__(self, parent=None, *, view_instance: dict | None = None):
        super().__init__(parent)
        self._editing_view_instance = isinstance(view_instance, dict)
        self._instance_view_settings_result = None
        self._instance_view_key = None
        self.setWindowTitle(
            "Configurações da vista" if self._editing_view_instance else "Adicionar vista"
        )
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(1120, 600)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:hover { background: #eaeef2; color: #24292f; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QListWidget:focus { outline: none; border: 0; }"
            "QPushButton#detailViewButton { border: 0; border-radius: 6px; padding: 8px 10px; "
            "text-align: left; background: transparent; }"
            "QPushButton#detailViewButton:hover, "
            "QPushButton#detailViewButton:checked { background: transparent; }"
            "QPushButton#detailViewButton:checked QLabel#detailViewTitle { color: #24292f; }"
            "QLabel#detailViewTitle { color: #57606a; font-size: 14px; font-weight: 400; "
            "background: transparent; }"
            "QLabel#detailViewSystemName { color: #57606a; font-size: 10px; background: transparent; }"
            "QPushButton#detailViewAddPlaneButton { min-height: 36px; padding: 4px 10px; "
            "border: 1px solid #d0d7de; border-radius: 6px; color: #24292f; background: #ffffff; }"
            "QPushButton#detailViewAddPlaneButton:hover { background: #eaeef2; }"
            "QToolButton#detailViewRemovePlaneButton { background: #ffffff; "
            "border: 1px solid #d0d7de; border-radius: 6px; }"
            "QToolButton#detailViewRemovePlaneButton:hover { background: #eaeef2; }"
            "QToolButton#detailViewRemovePlaneButton:disabled { background: #f6f8fa; "
            "border-color: #eaeef2; }"
            "QLineEdit#detailViewNameInput { min-height: 34px; border: 1px solid #d0d7de; "
            "border-radius: 6px; padding: 2px 9px; background: #ffffff; color: #24292f; }"
            "QLineEdit#detailViewNameInput:focus { border: 2px solid #0969da; }"
            "QPushButton#closeProperties { min-height: 34px; padding: 4px 14px; "
            "border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#closeProperties:hover { background: #eaeef2; }"
            "QPushButton#detailViewExportDxfButton { min-height: 34px; padding: 4px 14px; "
            "border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #ffffff; }"
            "QPushButton#detailViewExportDxfButton:hover { background: #eaeef2; }"
            "QPushButton#detailViewAddViewButton { min-height: 34px; padding: 4px 14px; "
            "border: 1px solid #0969da; border-radius: 7px; color: #ffffff; background: #0969da; }"
            "QPushButton#detailViewAddViewButton:hover { background: #0550ae; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel(
            "Configurações da vista" if self._editing_view_instance else "Adicionar vista"
        )
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        view_list = QListWidget()
        view_list.setFixedWidth(255)
        view_list.setSpacing(4)
        view_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        view_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        view_list.setCursor(Qt.CursorShape.PointingHandCursor)
        axes = parent.model.axes if parent is not None and hasattr(parent, "model") else {}
        model_key = id(parent.model) if parent is not None and hasattr(parent, "model") else id(self)
        if parent is not None:
            if not hasattr(parent, "_detailing_view_names"):
                parent._detailing_view_names = {}
            if not hasattr(parent, "_detailing_view_settings"):
                parent._detailing_view_settings = {}
            if not hasattr(parent, "_detailing_custom_planes"):
                parent._detailing_custom_planes = {}
            if self._editing_view_instance:
                saved_view_names = copy.deepcopy(parent._detailing_view_names)
                saved_view_settings = copy.deepcopy(parent._detailing_view_settings)
                saved_custom_planes = copy.deepcopy(parent._detailing_custom_planes)
            else:
                saved_view_names = parent._detailing_view_names
                saved_view_settings = parent._detailing_view_settings
                saved_custom_planes = parent._detailing_custom_planes
        else:
            saved_view_names = {}
            saved_view_settings = {}
            saved_custom_planes = {}
        self._view_items = {}
        self._view_buttons = {}
        self._view_titles = {}
        self._view_fallbacks = {}
        self._view_definitions = {}
        self._view_is_custom = {}
        self._pending_view_name_key = None
        self._pending_view_name = ""
        self._add_plane_requested = False
        self._add_view_requested = False
        self._requested_sheet_view = None
        view_keys = []
        for plane, direction in (("XY", "Z"), ("XZ", "Y"), ("YZ", "X")):
            ordered_axes = sorted(
                axes.get(direction, ()),
                key=lambda axis: float(axis.value),
            )
            for axis in ordered_axes:
                coordinate_cm = round(float(axis.value) * 100)
                coordinate_label = (
                    f"−{abs(coordinate_cm)}" if coordinate_cm < 0 else str(coordinate_cm)
                )
                system_name = f"{plane} ({coordinate_label} cm)"
                fallback_name = f"Plano {plane} com {direction} em {coordinate_label}cm"
                view_key = (model_key, system_name)
                view_keys.append(view_key)
                self._append_detail_view(
                    view_list,
                    view_key,
                    plane,
                    float(axis.value),
                    system_name,
                    fallback_name,
                    saved_view_names,
                    is_custom=False,
                )
        for direction, title in (
            ("SE", "sudeste"),
            ("NE", "nordeste"),
            ("NW", "noroeste"),
            ("SW", "sudoeste"),
        ):
            plane = f"ISO-{direction}"
            system_name = f"Isométrica {direction}"
            fallback_name = f"Vista isométrica {title}"
            view_key = (model_key, f"isometric:{direction}")
            view_keys.append(view_key)
            self._append_detail_view(
                view_list,
                view_key,
                plane,
                0.0,
                system_name,
                fallback_name,
                saved_view_names,
                is_custom=False,
            )
        custom_plane_records = saved_custom_planes.setdefault(model_key, [])
        for record in custom_plane_records:
            plane = "custom"
            coordinate = tuple(tuple(float(value) for value in point) for point in record["points"])
            system_name = "Plano personalizado"
            fallback_name = record.get("name", "Plano definido por 3 pontos")
            view_key = (model_key, f"custom:{record['id']}")
            view_keys.append(view_key)
            self._append_detail_view(
                view_list,
                view_key,
                plane,
                coordinate,
                system_name,
                fallback_name,
                saved_view_names,
                is_custom=True,
            )
        if self._editing_view_instance:
            projection = view_instance.get("projection", {})
            if isinstance(projection, dict):
                plane = str(projection.get("plane", ""))
                coordinate = projection.get("coordinate", 0.0)
                stable_key = str(view_instance.get("detail_view_key", ""))
                instance_key = (model_key, stable_key) if stable_key else None
                if instance_key not in self._view_definitions:
                    instance_key = next((
                        key for key, (candidate_plane, candidate_coordinate) in self._view_definitions.items()
                        if candidate_plane == plane and self._coordinates_match(
                            candidate_coordinate, coordinate, plane == "custom",
                        )
                    ), None)
                if instance_key is None:
                    stable_key = stable_key or f"sheet-instance:{id(view_instance)}"
                    instance_key = (model_key, stable_key)
                    display_name = str(view_instance.get("name", "Vista inserida"))
                    self._append_detail_view(
                        view_list,
                        instance_key,
                        plane,
                        coordinate,
                        "Configuração da vista inserida",
                        display_name,
                        saved_view_names,
                        is_custom=plane == "custom",
                    )
                    view_keys.append(instance_key)
                orientation_names = ("Superior para inferior", "Inferior para superior")
                orientation_index = (
                    orientation_names.index(projection.get("orientation"))
                    if projection.get("orientation") in orientation_names else 0
                )
                saved_view_settings[instance_key] = {
                    "top": float(projection.get("upper_offset_cm", 50.0)),
                    "bottom": float(projection.get("lower_offset_cm", 50.0)),
                    "orientation": orientation_index,
                    "rotation": float(projection.get("rotation_degrees", 0.0)),
                }
                saved_view_names[instance_key] = str(view_instance.get("name", ""))
                self._instance_view_key = instance_key
        self._saved_view_names = saved_view_names
        self._saved_view_settings = saved_view_settings
        self._saved_custom_planes = saved_custom_planes
        self._custom_plane_records = custom_plane_records
        self._model_key = model_key
        self._active_view_key = None
        self._initial_preview_deferred = True
        self._view_list = view_list
        self._view_keys = tuple(view_keys)
        sidebar = QWidget()
        sidebar.setFixedWidth(255)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)
        sidebar_layout.addWidget(view_list, 1)
        list_actions = QHBoxLayout()
        list_actions.setContentsMargins(8, 8, 8, 8)
        list_actions.setSpacing(8)
        self.add_detail_plane_button = QPushButton("Adicionar plano")
        self.add_detail_plane_button.setObjectName("detailViewAddPlaneButton")
        self.add_detail_plane_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_detail_plane_button.clicked.connect(self._add_detail_plane)
        list_actions.addWidget(self.add_detail_plane_button, 1)
        self.remove_detail_plane_button = QToolButton()
        self.remove_detail_plane_button.setObjectName("detailViewRemovePlaneButton")
        self.remove_detail_plane_button.setFixedSize(36, 36)
        self.remove_detail_plane_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "delete.svg"))
        )
        self.remove_detail_plane_button.setIconSize(QSize(20, 20))
        self.remove_detail_plane_button.setToolTip("Remover plano personalizado")
        self.remove_detail_plane_button.setAccessibleName("Remover plano selecionado")
        self.remove_detail_plane_button.setEnabled(False)
        self.remove_detail_plane_button.clicked.connect(self._remove_selected_detail_plane)
        list_actions.addWidget(self.remove_detail_plane_button)
        sidebar_layout.addLayout(list_actions)
        content.addWidget(sidebar)

        preview_area = QWidget()
        preview_layout = QVBoxLayout(preview_area)
        preview_layout.setContentsMargins(9, 9, 9, 9)
        name_row = QHBoxLayout()
        name_label = QLabel("Nome da vista")
        name_row.addWidget(name_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.view_name_input = QLineEdit()
        self.view_name_input.setObjectName("detailViewNameInput")
        input_height = max(34, self.view_name_input.sizeHint().height())
        self.view_name_input.setFixedHeight(input_height)
        self.view_name_input.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        name_label.setFixedHeight(input_height)
        self.view_name_input.setEnabled(False)
        self.view_name_input.textEdited.connect(self._queue_view_name_update)
        self.view_name_input.editingFinished.connect(self._commit_view_name_update)
        name_row.addWidget(
            self.view_name_input,
            1,
            Qt.AlignmentFlag.AlignVCenter,
        )
        self.view_settings_button = QToolButton()
        self.view_settings_button.setObjectName("detailViewSettingsButton")
        self.view_settings_button.setFixedSize(input_height, input_height)
        self.view_settings_button.setCheckable(True)
        self.view_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view_settings_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "settings.svg"))
        )
        self.view_settings_button.setIconSize(QSize(19, 19))
        self.view_settings_button.setToolTip("Configurações da vista")
        self.view_settings_button.setAccessibleName("Configurações da vista")
        self.view_settings_button.setStyleSheet(
            "QToolButton { background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; } "
            "QToolButton:hover, QToolButton:checked { background: #eaeef2; }"
        )
        self.view_settings_button.toggled.connect(self._toggle_view_settings)
        name_row.addWidget(
            self.view_settings_button,
            0,
            Qt.AlignmentFlag.AlignVCenter,
        )
        preview_layout.addLayout(name_row)
        self._preview = DetailingViewViewport(
            preview_area,
            antialiasing_samples=parent.scene.antialiasing_samples(),
        )
        self._preview.view_ready.connect(self._export_dxf_button_ready)
        preview_layout.addWidget(self._preview, 1)
        export_button = QPushButton("Exportar DXF")
        export_button.setObjectName("detailViewExportDxfButton")
        export_button.setAutoDefault(False)
        export_button.setCursor(Qt.CursorShape.PointingHandCursor)
        export_button.setToolTip("Exportar o desenho 2D da vista atual para DXF")
        export_button.setAccessibleName("Exportar vista atual para DXF")
        export_button.setEnabled(False)
        export_button.clicked.connect(self._export_selected_view_dxf)
        self.export_dxf_button = export_button
        close_button = QPushButton("Fechar")
        close_button.setObjectName("closeProperties")
        close_button.setAutoDefault(False)
        if self._editing_view_instance:
            close_button.setText("Cancelar")
            close_button.clicked.connect(self.reject)
        else:
            close_button.clicked.connect(self._commit_view_name_update)
            close_button.clicked.connect(self.accept)
        self._instance_cancel_button = close_button
        add_view_button = QPushButton("Adicionar vista")
        add_view_button.setObjectName("detailViewAddViewButton")
        add_view_button.setAutoDefault(False)
        add_view_button.setCursor(Qt.CursorShape.PointingHandCursor)
        add_view_button.setEnabled(False)
        if self._editing_view_instance:
            add_view_button.setText("Salvar")
            add_view_button.clicked.connect(self._save_instance_view_settings)
        else:
            add_view_button.clicked.connect(self._add_selected_view_to_sheet)
        self.add_view_button = add_view_button
        footer = QHBoxLayout()
        footer.addWidget(export_button)
        footer.addStretch()
        footer.addWidget(close_button)
        footer.addWidget(add_view_button)
        preview_layout.addLayout(footer)
        content.addWidget(preview_area, 1)
        outer.addLayout(content, 1)
        self._view_settings_panel = QFrame(self)
        self._view_settings_panel.setObjectName("detailViewSettingsPanel")
        self._view_settings_panel.setStyleSheet(
            "QFrame#detailViewSettingsPanel { background: #f6f8fa; "
            "border: 1px solid #d0d7de; border-radius: 6px; }"
        )
        self._view_settings_panel.setFixedSize(225, 340)
        settings_layout = QVBoxLayout(self._view_settings_panel)
        settings_layout.setContentsMargins(14, 14, 14, 14)
        settings_layout.setSpacing(10)
        self.view_displacement_inputs = {}
        self._detail_view_input_boxes = {}
        self._detail_view_offset_groups = {}
        for key, label_text in (
            ("top", "Deslocamento superior"),
            ("bottom", "Deslocamento inferior"),
        ):
            field_group = QWidget(self._view_settings_panel)
            field_layout = QVBoxLayout(field_group)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(4)
            field_label = QLabel(label_text, field_group)
            field_label.setObjectName("propertySection")
            field = CompactDoubleSpinBox(field_group)
            field.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            field.setRange(0, 1e9)
            field.setDecimals(1)
            field.setKeyboardTracking(False)
            field.setValue(50)
            field.valueChanged.connect(self._detail_view_settings_changed)
            field.setAccessibleName(f"{label_text} (cm)")
            unit_box = QFrame(field_group)
            unit_box.setObjectName("unitValueBox")
            unit_box.setStyleSheet(
                "QFrame#unitValueBox { min-height: 30px; border: 1px solid #d0d7de; "
                "border-radius: 6px; background: #ffffff; }"
                "QFrame#unitValueBox[focused=\"true\"] { border: 2px solid #0969da; }"
                "QFrame#unitValueBox QDoubleSpinBox { border: 0; background: transparent; "
                "color: #57606a; padding: 2px 9px; }"
                "QFrame#unitValueBox QLabel { color: #57606a; padding-right: 9px; }"
            )
            unit_layout = QHBoxLayout(unit_box)
            unit_layout.setContentsMargins(0, 0, 0, 0)
            unit_layout.setSpacing(0)
            unit_layout.addWidget(field, 1)
            unit_layout.addWidget(QLabel("cm", unit_box))
            self._detail_view_input_boxes[field] = unit_box
            self._detail_view_input_boxes[field.lineEdit()] = unit_box
            field_layout.addWidget(field_label)
            field_layout.addWidget(unit_box)
            settings_layout.addWidget(field_group)
            self._detail_view_offset_groups[key] = field_group
            self.view_displacement_inputs[key] = field
        rotation_group = QWidget(self._view_settings_panel)
        rotation_layout = QVBoxLayout(rotation_group)
        rotation_layout.setContentsMargins(0, 0, 0, 0)
        rotation_layout.setSpacing(4)
        rotation_label = QLabel("Rotação", rotation_group)
        rotation_label.setObjectName("propertySection")
        rotation_layout.addWidget(rotation_label)
        rotation_row = QHBoxLayout()
        rotation_row.setContentsMargins(0, 0, 0, 0)
        rotation_row.setSpacing(8)
        rotation_box = QFrame(rotation_group)
        rotation_box.setObjectName("unitValueBox")
        rotation_box.setStyleSheet(
            "QFrame#unitValueBox { min-height: 34px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; }"
            "QFrame#unitValueBox[focused=\"true\"] { border: 2px solid #0969da; }"
            "QFrame#unitValueBox QDoubleSpinBox { border: 0; background: transparent; "
            "color: #57606a; padding: 2px 9px; }"
            "QFrame#unitValueBox QLabel { color: #57606a; padding-right: 9px; }"
        )
        rotation_box_layout = QHBoxLayout(rotation_box)
        rotation_box_layout.setContentsMargins(0, 0, 0, 0)
        rotation_box_layout.setSpacing(0)
        self.view_rotation_input = CompactDoubleSpinBox(rotation_box)
        self.view_rotation_input.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.view_rotation_input.setRange(-1e12, 1e12)
        self.view_rotation_input.setDecimals(1)
        self.view_rotation_input.setKeyboardTracking(False)
        self.view_rotation_input.setValue(0)
        self.view_rotation_input.setAccessibleName("Rotação (graus)")
        self.view_rotation_input.valueChanged.connect(self._view_rotation_changed)
        rotation_box_layout.addWidget(self.view_rotation_input, 1)
        rotation_box_layout.addWidget(QLabel("°", rotation_box))
        self._detail_view_input_boxes[self.view_rotation_input] = rotation_box
        self._detail_view_input_boxes[self.view_rotation_input.lineEdit()] = rotation_box
        rotation_row.addWidget(rotation_box, 1)
        self.view_rotation_button = QToolButton(rotation_group)
        self.view_rotation_button.setFixedSize(36, 36)
        self.view_rotation_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.view_rotation_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "rotate-cw.svg"))
        )
        self.view_rotation_button.setIconSize(QSize(20, 20))
        self.view_rotation_button.setToolTip("Girar a vista em 90°")
        self.view_rotation_button.setAccessibleName("Girar a vista em 90 graus")
        self.view_rotation_button.setStyleSheet(
            "QToolButton { background: #ffffff; border: 1px solid #d0d7de; border-radius: 6px; } "
            "QToolButton:hover { background: #eaeef2; }"
        )
        self.view_rotation_button.clicked.connect(self._advance_view_rotation)
        rotation_row.addWidget(self.view_rotation_button, 0, Qt.AlignmentFlag.AlignVCenter)
        rotation_layout.addLayout(rotation_row)
        settings_layout.addWidget(rotation_group)
        self.view_direction_selector = SelectorComboBox(self._view_settings_panel)
        self.view_direction_selector.setObjectName("detailViewDirectionSelector")
        self.view_direction_selector.addItems(
            ("Superior para inferior", "Inferior para superior")
        )
        self.view_direction_selector.currentIndexChanged.connect(
            self._detail_view_settings_changed
        )
        self.view_direction_selector.setAccessibleName("Direção da vista")
        self.view_direction_selector.setStyleSheet(
            "QComboBox { min-height: 34px; padding: 2px 9px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #24292f; }"
            "QComboBox:focus { border: 2px solid #0969da; }"
            "QComboBox::drop-down { width: 0px; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
        )
        orientation_group = QWidget(self._view_settings_panel)
        self._detail_view_orientation_group = orientation_group
        orientation_layout = QVBoxLayout(orientation_group)
        orientation_layout.setContentsMargins(0, 0, 0, 0)
        orientation_layout.setSpacing(4)
        orientation_label = QLabel("Orientação", orientation_group)
        orientation_label.setObjectName("propertySection")
        orientation_layout.addWidget(orientation_label)
        orientation_layout.addWidget(self.view_direction_selector)
        settings_layout.addWidget(orientation_group)
        self._view_settings_panel.hide()
        preferred_view_key = getattr(parent, "_detailing_preferred_view_key", None)
        if self._editing_view_instance and self._instance_view_key in self._view_definitions:
            self._select_detail_view(self._instance_view_key)
            sidebar.hide()
            self.add_detail_plane_button.hide()
            self.remove_detail_plane_button.hide()
            self.view_name_input.setEnabled(False)
            self.export_dxf_button.hide()
            self.view_settings_button.setChecked(True)
        elif preferred_view_key in self._view_definitions:
            self._select_detail_view(preferred_view_key)
        elif view_keys:
            self._select_detail_view(view_keys[0])

    def _append_detail_view(
        self,
        view_list: QListWidget,
        view_key: tuple[int, str],
        plane: str,
        coordinate: object,
        system_name: str,
        fallback_name: str,
        saved_view_names: dict,
        *,
        is_custom: bool,
    ) -> None:
        item = QListWidgetItem()
        item.setSizeHint(QSize(0, 54))
        view_list.addItem(item)
        button = QPushButton()
        button.setObjectName("detailViewButton")
        button.setCheckable(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setAutoDefault(False)
        button_layout = QVBoxLayout(button)
        button_layout.setContentsMargins(0, 0, 0, 0)
        button_layout.setSpacing(1)
        title_label = ScrollingNameLabel(
            saved_view_names.get(view_key, "").strip() or fallback_name
        )
        title_label.setObjectName("detailViewTitle")
        system_label = QLabel(system_name)
        system_label.setObjectName("detailViewSystemName")
        button_layout.addWidget(title_label)
        button_layout.addWidget(system_label)
        view_list.setItemWidget(item, button)
        button.clicked.connect(
            lambda _checked=False, key=view_key: self._select_detail_view(key)
        )
        self._view_items[view_key] = item
        self._view_buttons[view_key] = button
        self._view_titles[view_key] = title_label
        self._view_fallbacks[view_key] = fallback_name
        self._view_definitions[view_key] = (plane, coordinate)
        self._view_is_custom[view_key] = is_custom

    @staticmethod
    def _coordinates_match(first, second, custom: bool) -> bool:
        if custom:
            try:
                first_points = tuple(tuple(float(value) for value in point) for point in first)
                second_points = tuple(tuple(float(value) for value in point) for point in second)
            except (TypeError, ValueError):
                return False
            return first_points == second_points
        try:
            return math.isclose(float(first), float(second), rel_tol=0.0, abs_tol=1e-9)
        except (TypeError, ValueError):
            return False

    def _add_detail_plane(self) -> None:
        self._commit_view_name_update()
        self._save_active_detail_view_settings()
        self._add_plane_requested = True
        parent = self.parent()
        if parent is not None:
            parent._detailing_preferred_view_key = self._active_view_key
        self.done(QDialog.DialogCode.Rejected)

    def _add_selected_view_to_sheet(self) -> None:
        view_key = self._active_view_key
        if view_key is None or self._preview._render_pending:
            return
        self._commit_view_name_update()
        plane, coordinate = self._view_definitions[view_key]
        parent = self.parent()
        model = parent.model if parent is not None else None
        if model is None:
            return
        try:
            segments, segment_owners = self._preview.generate_dxf_segments_with_sources(
                model,
                plane,
                coordinate,
                upper_offset_cm=self.view_displacement_inputs["top"].value(),
                lower_offset_cm=self.view_displacement_inputs["bottom"].value(),
                orientation=self.view_direction_selector.currentText(),
                rotation_degrees=self.view_rotation_input.value(),
            )
        except (IndexError, KeyError, RuntimeError, TypeError, ValueError) as error:
            QMessageBox.warning(self, "Adicionar vista", f"Não foi possível gerar a vista:\n{error}")
            return
        if not segments:
            QMessageBox.warning(
                self,
                "Vista sem geometria",
                "Não foi possível gerar linhas para adicionar esta vista à folha.",
            )
            return
        self._requested_sheet_view = {
            "name": self._saved_view_names.get(view_key, "").strip()
            or self._view_fallbacks[view_key],
            "detail_view_key": str(view_key[1]),
            "model_revision": model.revision,
            "component_geometry_signature": node_component_geometry_signature(model),
            "linework_version": DETAILING_LINEWORK_VERSION,
            "segments": tuple(segments),
            "segment_owners": tuple(segment_owners),
            "projection": {
                "plane": plane,
                "coordinate": coordinate,
                "orientation": self.view_direction_selector.currentText(),
                "rotation_degrees": self.view_rotation_input.value(),
                "upper_offset_cm": self.view_displacement_inputs["top"].value(),
                "lower_offset_cm": self.view_displacement_inputs["bottom"].value(),
            },
            "scale_denominator": 100.0,
            "identifications": [],
        }
        self._add_view_requested = True
        self.done(QDialog.DialogCode.Rejected)

    def _save_instance_view_settings(self) -> None:
        if not self._editing_view_instance or self._active_view_key is None:
            return
        self._save_active_detail_view_settings()
        self._instance_view_settings_result = {
            "upper_offset_cm": self.view_displacement_inputs["top"].value(),
            "lower_offset_cm": self.view_displacement_inputs["bottom"].value(),
            "orientation": self.view_direction_selector.currentText(),
            "rotation_degrees": self.view_rotation_input.value(),
        }
        self.accept()

    def _remove_selected_detail_plane(self) -> None:
        view_key = self._active_view_key
        if view_key is None or not self._view_is_custom.get(view_key, False):
            return
        self._commit_view_name_update()
        row = self._view_list.row(self._view_items[view_key])
        record_id = view_key[1].removeprefix("custom:")
        self._custom_plane_records[:] = [
            record for record in self._custom_plane_records if record["id"] != record_id
        ]
        self._saved_view_names.pop(view_key, None)
        self._saved_view_settings.pop(view_key, None)
        self._view_items.pop(view_key)
        self._view_list.takeItem(row)
        button = self._view_buttons.pop(view_key)
        button.deleteLater()
        self._view_titles.pop(view_key, None)
        self._view_fallbacks.pop(view_key, None)
        self._view_definitions.pop(view_key, None)
        self._view_is_custom.pop(view_key, None)
        self._view_keys = tuple(key for key in self._view_keys if key != view_key)
        self._active_view_key = None
        if self._view_keys:
            self._select_detail_view(self._view_keys[min(row, len(self._view_keys) - 1)])
        else:
            self.view_name_input.clear()
            self.view_name_input.setPlaceholderText("")
            self.view_name_input.setEnabled(False)
            self.remove_detail_plane_button.setEnabled(False)
            self._preview.request_view(None, "", 0.0)

    def _toggle_view_settings(self, opened: bool) -> None:
        if not opened:
            self._close_view_settings_panel()
            return
        button = self.view_settings_button
        button_position = button.mapTo(self, QPoint(0, button.height() + 9))
        x = button_position.x() + button.width() - self._view_settings_panel.width()
        y = button_position.y()
        x = max(8, min(x, self.width() - self._view_settings_panel.width() - 8))
        y = max(48, min(y, self.height() - self._view_settings_panel.height() - 8))
        self._view_settings_panel.move(x, y)
        self._view_settings_panel.show()
        self._view_settings_panel.raise_()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _close_view_settings_panel(self) -> None:
        panel = getattr(self, "_view_settings_panel", None)
        if panel is not None:
            panel.hide()
        button = getattr(self, "view_settings_button", None)
        if button is not None and button.isChecked():
            button.setChecked(False)

    def eventFilter(self, watched, event) -> bool:
        panel = getattr(self, "_view_settings_panel", None)
        button = getattr(self, "view_settings_button", None)
        input_boxes = getattr(self, "_detail_view_input_boxes", {})
        input_box = input_boxes.get(watched)
        if input_box is not None and event.type() in (
            QEvent.Type.FocusIn,
            QEvent.Type.FocusOut,
        ):
            input_box.setProperty("focused", event.type() == QEvent.Type.FocusIn)
            input_box.style().unpolish(input_box)
            input_box.style().polish(input_box)
            input_box.update()
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(watched, QWidget):
            position = event.globalPosition().toPoint()
            input_field = getattr(self, "view_name_input", None)
            if input_field is not None:
                inside_name_input = input_field.rect().contains(
                    input_field.mapFromGlobal(position)
                )
                if not inside_name_input and input_field.hasFocus():
                    input_field.clearFocus()

            if panel is not None and panel.isVisible() and button is not None:
                inside_panel = (
                    panel.rect().contains(panel.mapFromGlobal(position))
                    or watched is panel
                    or panel.isAncestorOf(watched)
                )
                combo_view = self.view_direction_selector.view()
                inside_combo_popup = (
                    combo_view.isVisible()
                    and combo_view.rect().contains(combo_view.mapFromGlobal(position))
                )
                inside_button = button.rect().contains(button.mapFromGlobal(position))
                if not inside_panel and not inside_combo_popup and not inside_button:
                    self._close_view_settings_panel()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def hideEvent(self, event) -> None:
        self._close_view_settings_panel()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        super().hideEvent(event)

    def done(self, result: int) -> None:
        self._save_active_detail_view_settings()
        self._close_view_settings_panel()
        super().done(result)

    def _select_detail_view(self, view_key: tuple[int, str]) -> None:
        if self._active_view_key != view_key:
            self._commit_view_name_update()
            self._save_active_detail_view_settings()
        plane, _coordinate = self._view_definitions[view_key]
        self._active_view_key = view_key
        settings = self._saved_view_settings.setdefault(
            view_key,
            {"top": 50.0, "bottom": 50.0, "orientation": 0, "rotation": 0.0},
        )
        settings.setdefault("rotation", 0.0)
        setting_widgets = (
            *self.view_displacement_inputs.values(),
            self.view_rotation_input,
            self.view_direction_selector,
        )
        blocked_states = [widget.blockSignals(True) for widget in setting_widgets]
        self.view_displacement_inputs["top"].setValue(
            max(0.0, float(settings.get("top", 50.0)))
        )
        self.view_displacement_inputs["bottom"].setValue(
            max(0.0, float(settings.get("bottom", 50.0)))
        )
        self.view_rotation_input.setValue(
            self._normalize_view_rotation(float(settings.get("rotation", 0.0)))
        )
        self.view_direction_selector.setCurrentIndex(
            min(1, max(0, int(settings.get("orientation", 0))))
        )
        for widget, was_blocked in zip(setting_widgets, blocked_states):
            widget.blockSignals(was_blocked)
        isometric = plane in DetailingViewViewport._isometric_directions
        for group in self._detail_view_offset_groups.values():
            group.setEnabled(not isometric)
        self._detail_view_orientation_group.setEnabled(not isometric)
        if self._initial_preview_deferred:
            self._initial_preview_deferred = False
            self._preview._render_pending = True
            self._preview.update()
            QTimer.singleShot(16, self._start_initial_preview)
        else:
            self._refresh_selected_detail_preview()
        for key, button in self._view_buttons.items():
            button.setChecked(key == view_key)
        self.add_view_button.setEnabled(not self._preview._render_pending)
        self._view_list.setCurrentItem(self._view_items[view_key])
        user_name = self._saved_view_names.get(view_key, "").strip()
        self.view_name_input.setEnabled(True)
        self.view_name_input.setText(user_name)
        self.view_name_input.setPlaceholderText(self._view_fallbacks[view_key])
        self.remove_detail_plane_button.setEnabled(
            self._view_is_custom.get(view_key, False)
        )

    def _start_initial_preview(self) -> None:
        if self._preview._render_generation:
            return
        if not self.isVisible():
            self._preview._render_pending = False
            self._preview.update()
            return
        self._refresh_selected_detail_preview()

    def _save_active_detail_view_settings(self) -> None:
        view_key = self._active_view_key
        if view_key is None or not hasattr(self, "view_displacement_inputs"):
            return
        self._saved_view_settings[view_key] = {
            "top": self.view_displacement_inputs["top"].value(),
            "bottom": self.view_displacement_inputs["bottom"].value(),
            "orientation": self.view_direction_selector.currentIndex(),
            "rotation": self.view_rotation_input.value(),
        }

    def _detail_view_settings_changed(self, *_args) -> None:
        self._save_active_detail_view_settings()
        self._refresh_selected_detail_preview()

    @staticmethod
    def _normalize_view_rotation(value: float) -> float:
        normalized = round(float(value) % 360.0, 1)
        return 0.0 if normalized >= 360.0 else normalized

    def _view_rotation_changed(self, value: float) -> None:
        normalized = self._normalize_view_rotation(value)
        if normalized != value:
            previous = self.view_rotation_input.blockSignals(True)
            self.view_rotation_input.setValue(normalized)
            self.view_rotation_input.blockSignals(previous)
        self._detail_view_settings_changed()

    def _advance_view_rotation(self, _checked: bool = False) -> None:
        current = self._normalize_view_rotation(self.view_rotation_input.value())
        self.view_rotation_input.setValue(self._normalize_view_rotation(current + 90.0))

    def _refresh_selected_detail_preview(self) -> None:
        view_key = self._active_view_key
        if view_key is None:
            return
        plane, coordinate = self._view_definitions[view_key]
        parent = self.parent()
        model = parent.model if parent is not None else None
        self._preview.request_view(
            model,
            plane,
            coordinate,
            upper_offset_cm=self.view_displacement_inputs["top"].value(),
            lower_offset_cm=self.view_displacement_inputs["bottom"].value(),
            orientation=self.view_direction_selector.currentText(),
            rotation_degrees=self.view_rotation_input.value(),
        )

    def _export_dxf_button_ready(self, ready: bool) -> None:
        self.export_dxf_button.setEnabled(ready)
        if hasattr(self, "add_view_button"):
            self.add_view_button.setEnabled(ready)

    def _export_selected_view_dxf(self) -> None:
        if self._preview._render_pending:
            return

        self._commit_view_name_update()
        view_key = self._active_view_key
        if view_key is None:
            return
        default_name = (
            self._saved_view_names.get(view_key, "").strip()
            or self._view_fallbacks[view_key]
        )
        safe_name = "".join(
            character if character.isalnum() or character in " -_()" else "_"
            for character in default_name
        ).strip(" .") or "vista"
        filename, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Exportar vista para DXF",
            f"{safe_name}.dxf",
            "Desenho DXF (*.dxf)",
        )
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".dxf":
            path = path.with_suffix(".dxf")

        try:
            plane, coordinate = self._view_definitions[self._active_view_key]
            parent = self.parent()
            model = parent.model if parent is not None else None
            if model is None:
                return
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
            segments = self._preview.generate_dxf_segments(
                model,
                plane,
                coordinate,
                upper_offset_cm=self.view_displacement_inputs["top"].value(),
                lower_offset_cm=self.view_displacement_inputs["bottom"].value(),
                orientation=self.view_direction_selector.currentText(),
                rotation_degrees=self.view_rotation_input.value(),
            )
            if not segments:
                QMessageBox.warning(
                    self,
                    "Vista sem geometria",
                    "Não foi possível gerar linhas para exportar esta vista.",
                )
                return
            from osa.exporters.view_dxf import export_view_to_dxf

            export_view_to_dxf(path, segments)
        except (OSError, RuntimeError, ValueError) as error:
            QMessageBox.warning(
                self,
                "Falha ao exportar DXF",
                f"Não foi possível salvar o desenho:\n{error}",
            )
            return
        finally:
            if QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        DetailingExportSuccessDialog(self).exec()

    def _queue_view_name_update(self, text: str) -> None:
        if self._pending_view_name_key is None:
            self._pending_view_name_key = self._active_view_key
        self._pending_view_name = text

    def _commit_view_name_update(self) -> None:
        view_key = self._pending_view_name_key
        if view_key is None:
            return
        user_name = self._pending_view_name.strip()
        self._saved_view_names[view_key] = user_name
        self._view_titles[view_key].setText(user_name or self._view_fallbacks[view_key])
        self._pending_view_name_key = None
        self._pending_view_name = ""


class _SliderScale(QWidget):
    """Draw quality markers at the actual centers of a slider's handles."""

    def __init__(self, slider: QSlider):
        super().__init__()
        self._slider = slider
        self.setFixedHeight(30)
        slider.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self._slider and event.type() in (QEvent.Type.Resize, QEvent.Type.StyleChange):
            self.update()
        return super().eventFilter(watched, event)

    def _marker_centers(self) -> tuple[int, ...]:
        option = QStyleOptionSlider()
        self._slider.initStyleOption(option)
        centers = []
        for position in range(self._slider.minimum(), self._slider.maximum() + 1):
            option.sliderPosition = position
            option.sliderValue = position
            handle = self._slider.style().subControlRect(
                QStyle.ComplexControl.CC_Slider,
                option,
                QStyle.SubControl.SC_SliderHandle,
                self._slider,
            )
            centers.append(handle.center().x())
        return tuple(centers)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for center, text in zip(self._marker_centers(), ("0x", "2x", "4x", "8x")):
            painter.setPen(QColor("#afb8c1"))
            painter.drawLine(center, 0, center, 5)
            painter.setPen(QColor("#57606a"))
            painter.drawText(
                QRectF(center - 25, 9, 50, 21),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                text,
            )


class ProgramSettingsDialog(QDialog):
    """Application settings window using the same navigation as properties."""

    _snap_options = (
        ("intersection", "Interseção", "x.svg"),
        ("endpoint", "Extremidade", "square.svg"),
        ("center", "Centro", "triangle.svg"),
        ("perpendicular", "Perpendicular", "perpendicular.svg"),
        ("orthogonal", "Ortogonal", "axis-3d.svg"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        self.setWindowTitle("Configurações")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(640, 400)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QListWidget:focus { outline: none; border: 0; }"
            "QCheckBox { color: #57606a; spacing: 8px; min-height: 30px; }"
            "QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #d0d7de; "
            "border-radius: 5px; background: #ffffff; }"
            "QCheckBox::indicator:hover { border-color: #0969da; }"
            "QCheckBox::indicator:checked { background: #0969da; border-color: #0969da; }"
            "QLineEdit#mcpEndpoint { min-height: 32px; padding: 2px 9px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #57606a; }"
            "QFrame#braceRestraintAngleBox { border: 1px solid #d0d7de; border-radius: 6px; "
            "background: #ffffff; }"
            "QFrame#braceRestraintAngleBox QDoubleSpinBox { border: 0; background: transparent; "
            "color: #24292f; padding: 2px 9px; }"
            "QFrame#braceRestraintAngleBox QLabel { color: #57606a; padding-right: 9px; }"
            "QPushButton#copyEndpoint { min-height: 32px; padding: 4px 12px; border: 1px solid #d0d7de; "
            "border-radius: 7px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#copyEndpoint:hover { background: #eaeef2; }"
            "QPushButton#closeProperties { min-height: 34px; padding: 4px 14px; "
            "border: 1px solid #d0d7de; border-radius: 7px; color: #24292f; background: #f6f8fa; }"
            "QPushButton#closeProperties:hover { background: #eaeef2; }"
            "QSlider#antialiasingSlider:horizontal { min-height: 26px; }"
            "QSlider#antialiasingSlider::groove:horizontal { height: 6px; border-radius: 3px; "
            "background: #d0d7de; }"
            "QSlider#antialiasingSlider::sub-page:horizontal { background: #0969da; border-radius: 3px; }"
            "QSlider#antialiasingSlider::add-page:horizontal { background: #d0d7de; border-radius: 3px; }"
            "QSlider#antialiasingSlider::handle:horizontal { width: 18px; height: 18px; margin: -7px 0; "
            "border: 2px solid #0969da; border-radius: 9px; background: #ffffff; }"
            "QSlider#antialiasingSlider::handle:horizontal:hover { background: #ddf4ff; }"
            "QSlider#antialiasingSlider::handle:horizontal:pressed { background: #0969da; }"
            "QLabel#settingValue { color: #0969da; font-weight: 600; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel("Configurações")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        categories = _settings_navigation(self)
        categories.addItem("Snaps")
        categories.addItem("Barras")
        categories.addItem("Placas")
        categories.addItem("Vídeo")
        categories.addItem("MCP")
        categories.addItem("Comandos")
        pages = QStackedWidget()
        snaps_page = QWidget()
        page_layout = QVBoxLayout(snaps_page)
        page_layout.addSpacing(10)
        hint = QLabel("Selecione os pontos que podem atrair o cursor durante o lançamento.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        page_layout.addWidget(hint)
        page_layout.addSpacing(8)
        self._snap_checkboxes: dict[str, QCheckBox] = {}
        icon_path = Path(__file__).parents[1] / "resources" / "icons"
        for snap_kind, label, icon_name in self._snap_options:
            row = QWidget()
            if snap_kind == "orthogonal":
                row.setToolTip("Alinhamento nos eixos do plano e na direção normal ao plano")
            elif snap_kind == "perpendicular":
                row.setToolTip(
                    "Captura a projeção perpendicular do ponto inicial sobre uma barra, referência ou aresta sólida ao medir"
                )
            elif snap_kind == "intersection":
                row.setToolTip("Captura o cruzamento entre linhas visíveis da malha, barras, arestas, eixos e barras rígidas")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            checkbox = QCheckBox()
            checkbox.setAccessibleName(f"Snap {label.casefold()}")
            checkbox.setChecked(self.window.scene.snap_type_enabled(snap_kind))
            checkbox.toggled.connect(
                lambda enabled, kind=snap_kind: self.window.scene.set_snap_type_enabled(kind, enabled)
            )
            icon = QLabel()
            icon.setFixedSize(22, 22)
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon.setPixmap(QIcon(str(icon_path / icon_name)).pixmap(QSize(20, 20)))
            name = QLabel(label)
            self._snap_checkboxes[snap_kind] = checkbox
            row_layout.addWidget(checkbox)
            row_layout.addWidget(icon)
            row_layout.addWidget(name)
            row_layout.addStretch(1)
            page_layout.addWidget(row)
        page_layout.addStretch(1)
        close_button = QPushButton("Fechar")
        close_button.setObjectName("closeProperties")
        close_button.clicked.connect(self.accept)
        close_row = QHBoxLayout()
        close_row.addStretch()
        close_row.addWidget(close_button)
        page_layout.addLayout(close_row)
        pages.addWidget(snaps_page)

        members_page = QWidget()
        members_layout = QVBoxLayout(members_page)
        members_layout.setSpacing(8)
        members_scroll = QScrollArea()
        members_scroll.setObjectName("memberSettingsScrollArea")
        members_scroll.setFrameShape(QFrame.Shape.NoFrame)
        members_scroll.setWidgetResizable(True)
        members_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        members_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        members_content = QWidget()
        members_content_layout = QVBoxLayout(members_content)
        members_content_layout.setContentsMargins(0, 10, 0, 10)
        members_content_layout.setSpacing(0)
        members_scroll.setWidget(members_content)
        members_layout.addWidget(members_scroll, 1)
        members_content_layout.addSpacing(10)
        split_section = QVBoxLayout()
        split_section.setContentsMargins(0, 0, 0, 0)
        split_section.setSpacing(6)
        split_label = QLabel(
            "Segmentar a barra capturada por snap intermediário ao lançar barras ou barras rígidas"
        )
        split_label.setObjectName("hint")
        split_label.setWordWrap(True)
        split_label.setAccessibleName(
            "Segmentar a barra capturada por snap intermediário ao lançar barras ou barras rígidas"
        )
        split_section.addWidget(split_label)
        self._member_split_switch = _SettingsChoiceSwitch(
            (("sim", "Sim"), ("perguntar", "Perguntar"), ("nao", "Não")),
            self.window.member_intermediate_snap_split_mode,
            self.window.set_member_intermediate_snap_split_mode,
            self,
        )
        split_section.addWidget(self._member_split_switch, 0, Qt.AlignmentFlag.AlignLeft)
        members_content_layout.addLayout(split_section)
        members_content_layout.addSpacing(12)

        brace_angle_section = QVBoxLayout()
        brace_angle_section.setContentsMargins(0, 0, 0, 0)
        brace_angle_section.setSpacing(8)
        brace_angle_label = QLabel("Ângulo mínimo para promover travamento entre barras")
        brace_angle_label.setObjectName("hint")
        brace_angle_label.setWordWrap(True)
        brace_angle_label.setAccessibleName(
            "Ângulo mínimo para promover travamento entre barras"
        )
        brace_angle_section.addWidget(brace_angle_label)
        brace_angle_box = QFrame()
        brace_angle_box.setObjectName("braceRestraintAngleBox")
        brace_angle_box.setFixedSize(112, 46)
        brace_angle_box_layout = QHBoxLayout(brace_angle_box)
        brace_angle_box_layout.setContentsMargins(0, 0, 0, 0)
        brace_angle_box_layout.setSpacing(0)
        self._brace_restraint_angle = QDoubleSpinBox()
        self._brace_restraint_angle.setRange(1.0, 90.0)
        self._brace_restraint_angle.setDecimals(1)
        self._brace_restraint_angle.setSingleStep(1.0)
        self._brace_restraint_angle.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self._brace_restraint_angle.setMinimumWidth(0)
        self._brace_restraint_angle.setValue(
            self.window.minimum_bar_restraint_angle_degrees
        )
        self._brace_restraint_angle.setAccessibleName(
            "Ângulo mínimo para promover travamento entre barras"
        )
        self._brace_restraint_angle.valueChanged.connect(
            self.window.set_minimum_bar_restraint_angle_degrees
        )
        brace_angle_box_layout.addWidget(self._brace_restraint_angle, 1)
        brace_angle_box_layout.addWidget(QLabel("°"))
        brace_angle_section.addWidget(brace_angle_box, 0, Qt.AlignmentFlag.AlignLeft)
        members_content_layout.addLayout(brace_angle_section)
        members_content_layout.addSpacing(12)

        solid_face_angle_section = QVBoxLayout()
        solid_face_angle_section.setContentsMargins(0, 0, 0, 0)
        solid_face_angle_section.setSpacing(8)
        solid_face_angle_label = QLabel("Limite angular para face de barras")
        solid_face_angle_label.setObjectName("hint")
        solid_face_angle_label.setWordWrap(True)
        solid_face_angle_label.setAccessibleName(
            "Limite angular para face de barras"
        )
        solid_face_angle_section.addWidget(solid_face_angle_label)
        solid_face_angle_box = QFrame()
        solid_face_angle_box.setObjectName("braceRestraintAngleBox")
        solid_face_angle_box.setFixedSize(112, 46)
        solid_face_angle_box_layout = QHBoxLayout(solid_face_angle_box)
        solid_face_angle_box_layout.setContentsMargins(0, 0, 0, 0)
        solid_face_angle_box_layout.setSpacing(0)
        self._solid_face_angle_limit = QDoubleSpinBox()
        self._solid_face_angle_limit.setRange(0.0, 89.9)
        self._solid_face_angle_limit.setDecimals(1)
        self._solid_face_angle_limit.setSingleStep(1.0)
        self._solid_face_angle_limit.setButtonSymbols(
            QAbstractSpinBox.ButtonSymbols.NoButtons
        )
        self._solid_face_angle_limit.setMinimumWidth(0)
        self._solid_face_angle_limit.setValue(
            self.window.solid_face_angle_limit_degrees
        )
        self._solid_face_angle_limit.setAccessibleName(
            "Limite angular para face de barras"
        )
        self._solid_face_angle_limit.valueChanged.connect(
            self.window.set_solid_face_angle_limit_degrees
        )
        solid_face_angle_box_layout.addWidget(self._solid_face_angle_limit, 1)
        solid_face_angle_box_layout.addWidget(QLabel("°"))
        solid_face_angle_section.addWidget(
            solid_face_angle_box, 0, Qt.AlignmentFlag.AlignLeft
        )
        members_content_layout.addLayout(solid_face_angle_section)
        members_close_button = QPushButton("Fechar")
        members_close_button.setObjectName("closeProperties")
        members_close_button.clicked.connect(self.accept)
        members_close_row = QHBoxLayout()
        members_close_row.addStretch()
        members_close_row.addWidget(members_close_button)
        members_layout.addLayout(members_close_row)
        pages.addWidget(members_page)

        plates_page = QWidget()
        plates_layout = QVBoxLayout(plates_page)
        plates_layout.addSpacing(10)
        results_label = QLabel("Visualização dos resultados das placas")
        results_label.setObjectName("hint")
        results_label.setWordWrap(True)
        plates_layout.addWidget(results_label)
        self._plate_result_display_combo = SelectorComboBox()
        self._plate_result_display_combo.setObjectName("plateResultDisplayMode")
        self._plate_result_display_combo.setAccessibleName(
            "Visualização dos resultados das placas"
        )
        self._selected_plate_result_display_mode = (
            self.window.plate_result_display_mode
        )
        for mode, label in PLATE_RESULT_DISPLAY_MODES:
            self._plate_result_display_combo.addItem(label, mode)
        selected_index = self._plate_result_display_combo.findData(
            self._selected_plate_result_display_mode
        )
        self._plate_result_display_combo.setCurrentIndex(max(0, selected_index))
        self._plate_result_display_combo.currentIndexChanged.connect(
            self._stage_plate_result_display_mode
        )
        self._plate_result_display_combo.setMinimumWidth(300)
        plates_layout.addWidget(self._plate_result_display_combo, 0, Qt.AlignmentFlag.AlignLeft)
        result_display_hint = QLabel(
            "A alteração será aplicada ao fechar Configurações."
        )
        result_display_hint.setObjectName("hint")
        result_display_hint.setWordWrap(True)
        plates_layout.addWidget(result_display_hint)
        plates_layout.addSpacing(12)
        closure_label = QLabel("Fechar contorno")
        closure_label.setObjectName("hint")
        closure_label.setWordWrap(True)
        closure_label.setAccessibleName("Fechar contorno")
        plates_layout.addWidget(closure_label)
        self._plate_closure_switch = _SettingsChoiceSwitch(
            (("perguntar", "Perguntar"), ("automatico", "Automático")),
            self.window.plate_closure_mode,
            self.window.set_plate_closure_mode,
            self,
        )
        plates_layout.addWidget(self._plate_closure_switch, 0, Qt.AlignmentFlag.AlignLeft)
        plates_layout.addStretch(1)
        plates_close_button = QPushButton("Fechar")
        plates_close_button.setObjectName("closeProperties")
        plates_close_button.clicked.connect(self.accept)
        plates_close_row = QHBoxLayout()
        plates_close_row.addStretch()
        plates_close_row.addWidget(plates_close_button)
        plates_layout.addLayout(plates_close_row)
        pages.addWidget(plates_page)
        video_page = QWidget()
        video_layout = QVBoxLayout(video_page)
        video_layout.addSpacing(10)
        video_hint = QLabel(
            "Ajuste a suavidade das bordas das barras, sólidos e eixos locais. "
            "Valores maiores melhoram o acabamento, mas podem consumir mais recursos gráficos."
        )
        video_hint.setObjectName("hint")
        video_hint.setWordWrap(True)
        video_layout.addWidget(video_hint)
        video_layout.addSpacing(10)

        self._face_intersection_edges_checkbox = QCheckBox(
            "Mostrar arestas nas interseções das faces"
        )
        self._face_intersection_edges_checkbox.setAccessibleName(
            "Mostrar arestas nas interseções das faces"
        )
        self._face_intersection_edges_checkbox.setToolTip(
            "Desative para reduzir o processamento em modelos grandes."
        )
        self._face_intersection_edges_checkbox.setChecked(
            self.window.face_intersection_edges_enabled
        )
        self._face_intersection_edges_checkbox.toggled.connect(
            self.window.set_face_intersection_edges_enabled
        )
        video_layout.addWidget(self._face_intersection_edges_checkbox)
        video_layout.addSpacing(8)

        antialiasing_header = QHBoxLayout()
        antialiasing_label = QLabel("Qualidade do antialiasing")
        antialiasing_label.setObjectName("propertySection")
        antialiasing_header.addWidget(antialiasing_label)
        antialiasing_header.addStretch(1)
        self._antialiasing_value = QLabel()
        self._antialiasing_value.setObjectName("settingValue")
        antialiasing_header.addWidget(self._antialiasing_value)
        video_layout.addLayout(antialiasing_header)

        self._antialiasing_slider = QSlider(Qt.Orientation.Horizontal)
        self._antialiasing_slider.setObjectName("antialiasingSlider")
        self._antialiasing_slider.setRange(0, 3)
        self._antialiasing_slider.setSingleStep(1)
        self._antialiasing_slider.setPageStep(1)
        self._antialiasing_slider.setTickPosition(QSlider.TickPosition.NoTicks)
        self._antialiasing_slider.setAccessibleName("Qualidade do antialiasing")
        self._antialiasing_slider.setAccessibleDescription("Níveis disponíveis: 0x, 2x, 4x e 8x")
        current_samples = self.window.scene.antialiasing_samples()
        self._antialiasing_slider.setValue(self._antialiasing_index(current_samples))
        self._set_antialiasing_label(current_samples)
        self._antialiasing_slider.valueChanged.connect(self._set_antialiasing_level)
        video_layout.addWidget(self._antialiasing_slider)

        self._antialiasing_scale = _SliderScale(self._antialiasing_slider)
        video_layout.addWidget(self._antialiasing_scale)
        video_layout.addStretch(1)
        video_close_button = QPushButton("Fechar")
        video_close_button.setObjectName("closeProperties")
        video_close_button.clicked.connect(self.accept)
        video_close_row = QHBoxLayout()
        video_close_row.addStretch()
        video_close_row.addWidget(video_close_button)
        video_layout.addLayout(video_close_row)
        pages.addWidget(video_page)

        mcp_page = QWidget()
        mcp_layout = QVBoxLayout(mcp_page)
        mcp_layout.addSpacing(10)
        mcp_hint = QLabel(
            "Permita que o ChatGPT Desktop, Claude ou outro cliente MCP compatível "
            "acesse o modelo estrutural aberto no OpenSA."
        )
        mcp_hint.setObjectName("hint")
        mcp_hint.setWordWrap(True)
        mcp_layout.addWidget(mcp_hint)
        self._mcp_checkbox = QCheckBox("Ativar servidor MCP")
        self._mcp_checkbox.setAccessibleName("Ativar servidor MCP")
        self._mcp_checkbox.setChecked(self.window.mcp_enabled)
        self._mcp_checkbox.toggled.connect(self._toggle_mcp)
        mcp_layout.addWidget(self._mcp_checkbox)

        endpoint_label = QLabel("Endereço do servidor")
        endpoint_label.setObjectName("propertySection")
        mcp_layout.addWidget(endpoint_label)
        endpoint_row = QHBoxLayout()
        endpoint_row.setSpacing(8)
        self._mcp_endpoint = QLineEdit(self.window.mcp_endpoint)
        self._mcp_endpoint.setObjectName("mcpEndpoint")
        self._mcp_endpoint.setReadOnly(True)
        self._mcp_endpoint.setAccessibleName("Endereço do servidor MCP")
        copy_button = QPushButton("Copiar")
        copy_button.setObjectName("copyEndpoint")
        copy_button.setAccessibleName("Copiar endereço do servidor MCP")
        copy_button.clicked.connect(self._copy_mcp_endpoint)
        endpoint_row.addWidget(self._mcp_endpoint, 1)
        endpoint_row.addWidget(copy_button)
        mcp_layout.addLayout(endpoint_row)

        access_hint = QLabel(
            "Enquanto ativo, programas neste computador podem consultar e alterar "
            "o modelo pelo endereço local. Desative o servidor quando terminar."
        )
        access_hint.setObjectName("hint")
        access_hint.setWordWrap(True)
        mcp_layout.addWidget(access_hint)

        mcp_layout.addStretch(1)
        mcp_close_button = QPushButton("Fechar")
        mcp_close_button.setObjectName("closeProperties")
        mcp_close_button.clicked.connect(self.accept)
        mcp_close_row = QHBoxLayout()
        mcp_close_row.addStretch()
        mcp_close_row.addWidget(mcp_close_button)
        mcp_layout.addLayout(mcp_close_row)
        pages.addWidget(mcp_page)

        commands_page = QWidget()
        commands_layout = QVBoxLayout(commands_page)
        commands_layout.addSpacing(10)
        self._command_history_checkbox = QCheckBox("Ativar histórico de comandos")
        self._command_history_checkbox.setAccessibleName("Ativar histórico de comandos")
        self._command_history_checkbox.setChecked(self.window.command_history_enabled)
        self._command_history_checkbox.toggled.connect(self.window.set_command_history_enabled)
        commands_layout.addWidget(self._command_history_checkbox)
        commands_layout.addStretch(1)
        commands_close = QPushButton("Fechar")
        commands_close.setObjectName("closeProperties")
        commands_close.clicked.connect(self.accept)
        commands_close_row = QHBoxLayout()
        commands_close_row.addStretch()
        commands_close_row.addWidget(commands_close)
        commands_layout.addLayout(commands_close_row)
        pages.addWidget(commands_page)

        categories.currentRowChanged.connect(pages.setCurrentIndex)
        categories.setCurrentRow(0)
        layout.addWidget(categories)
        layout.addWidget(pages, 1)
        outer.addLayout(layout, 1)

    @property
    def selected_plate_result_display_mode(self) -> str:
        return self._selected_plate_result_display_mode

    def _stage_plate_result_display_mode(self, index: int) -> None:
        mode = self._plate_result_display_combo.itemData(index)
        if mode:
            self._selected_plate_result_display_mode = str(mode)

    def _toggle_mcp(self, enabled: bool) -> None:
        try:
            self.window.set_mcp_enabled(enabled)
        except RuntimeError as error:
            self._mcp_checkbox.blockSignals(True)
            self._mcp_checkbox.setChecked(False)
            self._mcp_checkbox.blockSignals(False)
            QMessageBox.warning(self, "Servidor MCP", str(error))

    def _copy_mcp_endpoint(self) -> None:
        QApplication.clipboard().setText(self.window.mcp_endpoint)

    @staticmethod
    def _antialiasing_index(samples: int) -> int:
        levels = (0, 2, 4, 8)
        return levels.index(samples)

    def _set_antialiasing_label(self, samples: int) -> None:
        self._antialiasing_value.setText(f"{samples}x")

    def _set_antialiasing_level(self, index: int) -> None:
        samples = (0, 2, 4, 8)[int(index)]
        self._set_antialiasing_label(samples)
        self.window.scene.set_antialiasing_samples(samples)


class _DimensionColorSpectrum(QWidget):
    """Opaque hue/saturation/value picker shown inside the color modal."""

    def __init__(self, color: QColor, on_change, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(238)
        self._on_change = on_change
        self._active_region = None
        self._hue = max(0, color.hsvHue())
        self._saturation = color.hsvSaturation() / 255.0
        self._value = color.value() / 255.0

    def set_color(self, color: QColor) -> None:
        hue = color.hsvHue()
        if hue >= 0:
            self._hue = hue
        self._saturation = color.hsvSaturation() / 255.0
        self._value = color.value() / 255.0
        self.update()

    def _color(self) -> QColor:
        return QColor.fromHsv(
            self._hue,
            round(self._saturation * 255),
            round(self._value * 255),
        )

    def _geometry(self):
        bounds = self.rect().adjusted(1, 1, -1, -1)
        hue_height = 16
        hue_top = bounds.bottom() - hue_height
        square = QRectF(bounds.left(), bounds.top(), bounds.width(), max(1, hue_top - bounds.top() - 10))
        hue = QRectF(bounds.left(), hue_top, bounds.width(), hue_height)
        return square, hue

    def paintEvent(self, event) -> None:
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        square, hue_rect = self._geometry()
        hue_color = QColor.fromHsv(self._hue, 255, 255)
        painter.fillRect(square, hue_color)
        white = QLinearGradient(square.left(), square.top(), square.right(), square.top())
        white.setColorAt(0.0, QColor(255, 255, 255, 255))
        white.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(square, white)
        black = QLinearGradient(square.left(), square.top(), square.left(), square.bottom())
        black.setColorAt(0.0, QColor(0, 0, 0, 0))
        black.setColorAt(1.0, QColor(0, 0, 0, 255))
        painter.fillRect(square, black)
        painter.setPen(QPen(QColor("#d0d7de"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(square)

        hue_gradient = QLinearGradient(hue_rect.left(), hue_rect.top(), hue_rect.right(), hue_rect.top())
        for step in range(7):
            hue_gradient.setColorAt(step / 6.0, QColor.fromHsv((step * 60) % 360, 255, 255))
        painter.fillRect(hue_rect, hue_gradient)
        painter.setPen(QPen(QColor("#d0d7de"), 1))
        painter.drawRect(hue_rect)

        marker_x = square.left() + 6 + self._saturation * max(1.0, square.width() - 12)
        marker_y = square.top() + 6 + (1.0 - self._value) * max(1.0, square.height() - 12)
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(QPointF(marker_x, marker_y), 6, 6)
        hue_x = hue_rect.left() + self._hue / 359.0 * hue_rect.width()
        painter.setPen(QPen(QColor("#ffffff"), 3))
        painter.drawLine(QPointF(hue_x, hue_rect.top() - 2), QPointF(hue_x, hue_rect.bottom() + 2))
        painter.setPen(QPen(QColor("#24292f"), 1))
        painter.drawLine(QPointF(hue_x, hue_rect.top() - 2), QPointF(hue_x, hue_rect.bottom() + 2))

    def _update_from_position(self, position) -> None:
        square, hue = self._geometry()
        if self._active_region == "square":
            self._saturation = min(1.0, max(0.0, (position.x() - square.left() - 6) / max(1.0, square.width() - 12)))
            self._value = 1.0 - min(1.0, max(0.0, (position.y() - square.top() - 6) / max(1.0, square.height() - 12)))
        elif self._active_region == "hue":
            self._hue = round(min(1.0, max(0.0, (position.x() - hue.left()) / max(1.0, hue.width()))) * 359)
        else:
            return
        self.update()
        self._on_change(self._color())

    def mousePressEvent(self, event) -> None:
        square, hue = self._geometry()
        if square.contains(event.position()):
            self._active_region = "square"
        elif hue.adjusted(-4, -5, 4, 5).contains(event.position()):
            self._active_region = "hue"
        else:
            event.ignore()
            return
        self._update_from_position(event.position())
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._active_region is not None:
            self._update_from_position(event.position())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._active_region = None
        super().mouseReleaseEvent(event)


class _DimensionColorDialog(QDialog):
    """Modal palette, saved swatches, and inline opaque color picker."""

    PRESET_COLORS = (
        "#000000", "#ffffff", "#ff0000", "#c62828", "#ff7f0e", "#f2c744",
        "#2e7d32", "#00a884", "#00a6c7", "#1976d2", "#673ab7", "#8e24aa",
        "#6e7781", "#9e9e9e", "#c8c8c8", "#6b4423",
    )
    CUSTOM_SLOT_COUNT = 8

    def __init__(self, color: str, custom_colors=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Selecionar cor")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(390, 570)
        self.selected_color = QColor(color).name(QColor.NameFormat.HexRgb)
        self.custom_colors = list(custom_colors or ())[:self.CUSTOM_SLOT_COUNT]
        self.custom_colors.extend([None] * (self.CUSTOM_SLOT_COUNT - len(self.custom_colors)))
        self._swatch_buttons = {}
        self._custom_buttons = []
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; }"
            "QLabel { color: #57606a; }"
            "QLabel#pickerTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QPushButton { min-height: 32px; padding: 3px 10px; border: 1px solid #d0d7de; "
            "border-radius: 6px; color: #24292f; background: #f6f8fa; }"
            "QPushButton:hover { background: #eaeef2; }"
            "QPushButton#applyColor { color: #ffffff; background: #0969da; border: 0; font-weight: 600; }"
            "QPushButton#applyColor:hover { background: #0550ae; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(7)
        heading = QLabel("Selecionar cor", self)
        heading.setObjectName("pickerTitle")
        layout.addWidget(heading)
        layout.addWidget(QLabel("Cores predefinidas", self))
        preset_grid = QGridLayout()
        preset_grid.setSpacing(6)
        for index, preset in enumerate(self.PRESET_COLORS):
            swatch = QToolButton(self)
            swatch.setFixedSize(32, 28)
            swatch.setToolTip(preset.upper())
            swatch.setAccessibleName(f"Cor {preset.upper()}")
            self._swatch_buttons[preset] = swatch
            swatch.clicked.connect(lambda _checked=False, value=preset: self._set_color(value))
            preset_grid.addWidget(swatch, index // 8, index % 8)
        layout.addLayout(preset_grid)
        self._update_preset_styles()

        layout.addWidget(QLabel("Minhas cores", self))
        custom_row = QHBoxLayout()
        custom_row.setSpacing(6)
        for index in range(self.CUSTOM_SLOT_COUNT):
            slot = QToolButton(self)
            slot.setFixedSize(32, 28)
            slot.setAccessibleName(f"Cor salva {index + 1}")
            slot.setToolTip("Clique para salvar a cor atual ou selecionar uma cor salva")
            slot.clicked.connect(lambda _checked=False, slot_index=index: self._custom_slot_clicked(slot_index))
            self._custom_buttons.append(slot)
            custom_row.addWidget(slot)
        layout.addLayout(custom_row)
        self._update_custom_styles()

        layout.addWidget(QLabel("Seletor de matiz, saturação e luminosidade", self))
        self._spectrum = _DimensionColorSpectrum(QColor(self.selected_color), self._spectrum_color_changed, self)
        layout.addWidget(self._spectrum, 1)
        hex_row = QHBoxLayout()
        hex_row.addWidget(QLabel("HEX", self))
        self._hex_edit = QLineEdit(self.selected_color.upper(), self)
        self._hex_edit.setMaxLength(7)
        self._hex_edit.setAccessibleName("Código hexadecimal da cor")
        self._hex_edit.setToolTip("Código hexadecimal RGB, sem transparência")
        self._hex_edit.editingFinished.connect(self._hex_edited)
        hex_row.addWidget(self._hex_edit, 1)
        self._color_preview = QFrame(self)
        self._color_preview.setFixedSize(28, 28)
        hex_row.addWidget(self._color_preview)
        layout.addLayout(hex_row)

        footer = QHBoxLayout()
        footer.addStretch(1)
        cancel = QPushButton("Cancelar", self)
        cancel.clicked.connect(self.reject)
        apply_button = QPushButton("Usar cor", self)
        apply_button.setObjectName("applyColor")
        apply_button.clicked.connect(self.accept)
        footer.addWidget(cancel)
        footer.addWidget(apply_button)
        layout.addLayout(footer)
        self._refresh_color_display()

    def _set_color(self, color: str) -> None:
        selected = QColor(color)
        if selected.isValid():
            self.selected_color = selected.name(QColor.NameFormat.HexRgb)
            self._spectrum.set_color(selected)
            self._refresh_color_display()
            self._update_preset_styles()

    def _spectrum_color_changed(self, color: QColor) -> None:
        self.selected_color = color.name(QColor.NameFormat.HexRgb)
        self._refresh_color_display()
        self._update_preset_styles()

    def _hex_edited(self) -> None:
        color = QColor(self._hex_edit.text().strip())
        if color.isValid():
            self._set_color(color.name(QColor.NameFormat.HexRgb))
        else:
            self._hex_edit.setText(self.selected_color.upper())

    def _refresh_color_display(self) -> None:
        self._hex_edit.setText(self.selected_color.upper())
        self._color_preview.setStyleSheet(
            f"QFrame {{ background: {self.selected_color}; border: 1px solid #8c959f; border-radius: 4px; }}"
        )

    def _update_preset_styles(self) -> None:
        for color, button in self._swatch_buttons.items():
            border = "2px solid #0969da" if color.lower() == self.selected_color.lower() else "1px solid #d0d7de"
            button.setStyleSheet(
                f"QToolButton {{ background: {color}; border: {border}; border-radius: 5px; }}"
                "QToolButton:hover { border: 2px solid #0969da; }"
            )

    def _update_custom_styles(self) -> None:
        for color, button in zip(self.custom_colors, self._custom_buttons):
            if color:
                button.setStyleSheet(
                    f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
                    "QToolButton:hover { border: 2px solid #0969da; }"
                )
            else:
                button.setStyleSheet(
                    "QToolButton { background: #ffffff; border: 1px dashed #8c959f; border-radius: 5px; }"
                    "QToolButton:hover { background: #f6f8fa; border: 2px solid #0969da; }"
                )

    def _custom_slot_clicked(self, index: int) -> None:
        if self.custom_colors[index]:
            self._set_color(self.custom_colors[index])
        else:
            self.custom_colors[index] = self.selected_color
            self._update_custom_styles()


class MemorialSettingsDialog(QDialog):
    """Settings for the structural memorial, including shared project data."""

    def __init__(self, project_settings: dict, cover_settings: dict, parent=None, *, model=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configurações do memorial")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(760, 650)
        self._project_settings = dict(project_settings)
        self._cover_settings = dict(cover_settings)
        self._initial_cover_settings = dict(cover_settings)
        self._object_model = model
        self.result_project_settings: dict | None = None
        self.result_cover_settings: dict | None = None
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QCheckBox { color: #57606a; spacing: 8px; min-height: 30px; }"
            "QLineEdit, QComboBox, QTextEdit, QSpinBox { min-height: 32px; padding: 2px 9px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #24292f; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox:disabled { color: #8c959f; background: #f6f8fa; border-color: #d8dee4; }"
            "QPushButton#cancelMemorialSettings, QPushButton#saveMemorialSettings { min-height: 34px; "
            "padding: 4px 14px; border: 1px solid #d0d7de; border-radius: 7px; "
            "color: #24292f; background: #f6f8fa; }"
            "QPushButton#cancelMemorialSettings:hover { background: #eaeef2; }"
            "QPushButton#saveMemorialSettings { border: 0; background: #0969da; color: #ffffff; "
            "font-weight: 600; }"
            "QPushButton#saveMemorialSettings:hover { background: #0550ae; }"
            "QPushButton#attachMemorialIdentityButton { min-height: 34px; padding: 4px 12px; "
            "border: 1px solid #d0d7de; border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#attachMemorialIdentityButton:hover { background: #eaeef2; }"
            "QPushButton#restoreObjectText, QPushButton#restoreDescriptionText, "
            "QPushButton#restoreReferencesText, QPushButton#automaticReferences { "
            "min-height: 28px; padding: 3px 10px; "
            "border: 1px solid #d0d7de; border-radius: 6px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#restoreObjectText:hover { background: #eaeef2; }"
            "QPushButton#restoreDescriptionText:hover { background: #eaeef2; }"
            "QPushButton#restoreReferencesText:hover, QPushButton#automaticReferences:hover { background: #eaeef2; }"
            "QPushButton#restoreObjectText:disabled { color: #8c959f; background: #f6f8fa; "
            "border-color: #d8dee4; }"
            "QPushButton#restoreDescriptionText:disabled { color: #8c959f; background: #f6f8fa; "
            "border-color: #d8dee4; }"
            "QPushButton#restoreReferencesText:disabled, QPushButton#automaticReferences:disabled "
            "{ color: #8c959f; background: #f6f8fa; border-color: #d8dee4; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame(self)
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        title_layout = QHBoxLayout(titlebar)
        title_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel("Configurações do memorial", titlebar)
        title.setObjectName("windowTitle")
        title_layout.addWidget(title)
        title_layout.addStretch(1)
        outer.addWidget(titlebar)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        navigation = _settings_navigation(self)
        navigation.addItems((
            "Memorial", "Capa", "Objeto", "Descrição", "Geometria", "Referências",
            "Materiais", "Critérios", "Ações", "Resultados",
            "Verificações", "Quantitativo", "Conclusões", "Anexos",
        ))
        navigation.setCurrentRow(0)
        content.addWidget(navigation)
        pages = QStackedWidget(self)
        pages.addWidget(self._build_memorial_settings())
        page_builders = (
            ("Capa", self._build_cover_settings, True),
            ("Objeto", self._build_object_settings, True),
            ("Descrição", self._build_description_settings, True),
            ("Geometria", self._build_geometry_settings, True),
            ("Referências", self._build_references_settings, True),
            ("Materiais", lambda: self._build_empty_memorial_settings("Materiais"), False),
            ("Critérios", lambda: self._build_empty_memorial_settings("Critérios"), False),
            ("Ações", self._build_actions_settings, True),
            ("Resultados", self._build_results_settings, True),
            ("Verificações", self._build_verification_settings, False),
            ("Quantitativo", lambda: self._build_empty_memorial_settings("Quantitativo de material"), False),
            ("Conclusões", self._build_conclusions_settings, False),
            ("Anexos", self._build_annex_settings, True),
        )
        for _name, build_page, scrollable in page_builders:
            page = build_page()
            if scrollable:
                scroll = QScrollArea(self)
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.Shape.NoFrame)
                scroll.setWidget(page)
                page = scroll
            pages.addWidget(page)
        navigation.currentRowChanged.connect(pages.setCurrentIndex)
        content.addWidget(pages, 1)
        outer.addLayout(content, 1)

        footer_widget = QWidget(self)
        footer = QHBoxLayout(footer_widget)
        footer.setContentsMargins(14, 8, 14, 10)
        footer.addStretch(1)
        cancel_button = QPushButton("Cancelar", footer_widget)
        cancel_button.setObjectName("cancelMemorialSettings")
        cancel_button.clicked.connect(self.reject)
        save_button = QPushButton("Salvar", footer_widget)
        save_button.setObjectName("saveMemorialSettings")
        save_button.clicked.connect(self._save)
        footer.addWidget(cancel_button)
        footer.addWidget(save_button)
        outer.addWidget(footer_widget)

    def _build_empty_memorial_settings(self, title: str) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        heading = QLabel(title, page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        layout.addStretch(1)
        return page

    def _build_verification_settings(self) -> QWidget:
        page = self._build_empty_memorial_settings("Verificações")
        layout = page.layout()
        self.verification_grouped_check = QCheckBox("Agrupar barras", page)
        self.verification_grouped_check.setChecked(bool(self._cover_settings.get("verification_grouped", False)))
        self.verification_grouped_check.setToolTip("Usar os grupos de barras na figura, na tabela e nos anexos.")
        layout.insertWidget(1, self.verification_grouped_check)
        return page

    def _build_annex_settings(self) -> QWidget:
        from osa.reports.geometry_options import GEOMETRY_ANNEXES

        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Anexos", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        self.separate_annexes_check = QCheckBox("Gerar anexos em um único PDF separado", page)
        self.separate_annexes_check.setChecked(bool(self._cover_settings.get("separate_annexes", False)))
        layout.addWidget(self.separate_annexes_check)
        hint = QLabel("Todos os anexos selecionados serão reunidos em um único arquivo na pasta do memorial.", page)
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        self.separate_annexes_check.toggled.connect(hint.setVisible)
        hint.setVisible(self.separate_annexes_check.isChecked())
        layout.addWidget(hint)

        def group(title):
            box = QGroupBox(title, page)
            box.setObjectName("memorialSettingsGroup")
            box.setStyleSheet(
                "QGroupBox#memorialSettingsGroup { border: 0; margin-top: 10px; padding: 8px 0; color: #57606a; }"
                "QGroupBox#memorialSettingsGroup::title { subcontrol-origin: margin; left: 0; padding: 0; }"
            )
            layout.addWidget(box)
            return QVBoxLayout(box)

        def option(container, label, key, settings):
            check = QCheckBox(label, container.parentWidget())
            check.setChecked(bool(settings.get(key, False)))
            container.addWidget(check)
            return check

        geometry = group("Geometria")
        saved = self._cover_settings.get("geometry_annexes", {})
        self.geometry_annex_checks = {
            key: option(geometry, label, key, saved) for key, label in GEOMETRY_ANNEXES
        }
        self.actions_show_tables_check = option(
            group("Ações"), "Exibir tabela de ações", "actions_show_tables", self._cover_settings,
        )
        self.results_show_tables_check = option(
            group("Resultados"), "Exibir tabelas de resultados por combinação", "results_show_tables", self._cover_settings,
        )
        self.verification_details_check = option(
            group("Verificações"), "Verificações detalhadas", "verification_details", self._cover_settings,
        )
        layout.addStretch(1)
        return page

    def _build_actions_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Ações", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        group_style = (
            "QGroupBox#memorialSettingsGroup { border: 0; margin-top: 10px; padding: 8px 0; color: #57606a; }"
            "QGroupBox#memorialSettingsGroup::title { subcontrol-origin: margin; left: 0; padding: 0; }"
        )
        views_group = QGroupBox("Vistas", page)
        views_group.setObjectName("memorialSettingsGroup")
        views_group.setStyleSheet(group_style)
        views_layout = QVBoxLayout(views_group)
        views_layout.setSpacing(10)
        self.actions_view_selector = SelectorComboBox(views_group)
        self.actions_view_selector.setAccessibleName("Vista das ações")
        views_layout.addWidget(self.actions_view_selector)
        self.actions_view_stack = QStackedWidget(views_group)
        views_layout.addWidget(self.actions_view_stack)
        saved_views = self._cover_settings.get("actions_scene_views", {})
        saved_labels = self._cover_settings.get("actions_scene_labels", {})
        names = ["Completo"]
        if self._object_model is not None:
            names.extend(name for name in self._object_model.scene_views if name != "Completo")
        self.actions_view_selector.addItems(names)
        self.actions_scene_controls = {}
        for name in names:
            card = QFrame(self.actions_view_stack)
            card.setObjectName("memorialGeometryViewCard")
            card.setStyleSheet(
                "QFrame#memorialGeometryViewCard { border: 1px solid #d0d7de; "
                "border-radius: 6px; background: #ffffff; }"
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(8)
            visible = QCheckBox("Exibir esta vista", card)
            visible.setChecked(bool(saved_views.get(name, name == "Completo")))
            show_labels = QCheckBox("Exibir etiqueta das ações", card)
            show_labels.setChecked(bool(saved_labels.get(name, True)))
            card_layout.addWidget(visible)
            card_layout.addWidget(show_labels)
            visible.toggled.connect(show_labels.setEnabled)
            show_labels.setEnabled(visible.isChecked())
            self.actions_scene_controls[name] = {"enabled": visible, "labels": show_labels}
            self.actions_view_stack.addWidget(card)
        self.actions_view_selector.currentIndexChanged.connect(self.actions_view_stack.setCurrentIndex)
        layout.addWidget(views_group)
        layout.addStretch(1)
        return page

    def _build_conclusions_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        heading = QLabel("Conclusões", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        self.conclusions_edit = QTextEdit(page)
        self.conclusions_edit.setAcceptRichText(False)
        self.conclusions_edit.setPlaceholderText(
            "Escreva as conclusões do memorial. Se este campo ficar vazio, a seção não será incluída."
        )
        self.conclusions_edit.setPlainText(str(self._cover_settings.get("conclusions_text", "")))
        layout.addWidget(self.conclusions_edit, 1)
        return page

    def _build_results_settings(self) -> QWidget:
        from osa.rendering.analysis_diagrams import BAR_DIAGRAMS
        from osa.reports.result_figures import BAR_RESULT_DIAGRAMS, PLATE_RESULT_DIAGRAMS

        from osa.reports.result_options import result_scene_settings

        self._results_scene_settings = result_scene_settings(self._object_model, self._cover_settings)
        self._results_active_scene = None
        page = QWidget(self)
        page.setObjectName("memorialResultsSettings")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Resultados", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        group_style = (
            "QGroupBox#memorialSettingsGroup { border: 0; margin-top: 10px; padding: 8px 0; color: #57606a; }"
            "QGroupBox#memorialSettingsGroup::title { subcontrol-origin: margin; left: 0; padding: 0; }"
        )
        combinations_group = QGroupBox("Combinações", page)
        combinations_group.setObjectName("memorialSettingsGroup")
        combinations_group.setStyleSheet(group_style)
        combinations_layout = QVBoxLayout(combinations_group)
        self.results_combination_checks = {}
        model = self._object_model
        available = {result.load_reference for result in model.analysis_results} if model else set()
        saved_combinations = self._cover_settings.get("results_combinations", {})
        if model:
            for combination in model.load_combinations.values():
                if (combination.name not in available or
                        combination.action_group not in (None, model.selected_action_group)):
                    continue
                check = QCheckBox(f"{combination.name} — {combination.limit_state}", combinations_group)
                check.setChecked(saved_combinations.get(combination.name, True))
                combinations_layout.addWidget(check)
                self.results_combination_checks[combination.name] = check
        if not self.results_combination_checks:
            combinations_layout.addWidget(QLabel("Execute a análise para selecionar combinações.", combinations_group))
        layout.addWidget(combinations_group)
        views_group = QGroupBox("Vistas", page)
        views_group.setObjectName("memorialSettingsGroup")
        views_group.setStyleSheet(group_style)
        views_layout = QVBoxLayout(views_group)
        self.results_scene_selector = SelectorComboBox(views_group)
        self.results_scene_selector.addItems(tuple(self._results_scene_settings))
        self.results_scene_selector.setAccessibleName("Vista dos resultados")
        views_layout.addWidget(self.results_scene_selector)
        view_card = QFrame(views_group)
        view_card.setObjectName("memorialGeometryViewCard")
        view_card.setStyleSheet(
            "QFrame#memorialGeometryViewCard { border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; }"
        )
        view_card_layout = QVBoxLayout(view_card)
        view_card_layout.setContentsMargins(12, 10, 12, 10)
        view_card_layout.setSpacing(8)
        self.results_scene_enabled_check = QCheckBox("Exibir esta vista", view_card)
        view_card_layout.addWidget(self.results_scene_enabled_check)
        self.results_options_widget = QWidget(view_card)
        self.results_options_widget.setStyleSheet("background: transparent; border: 0;")
        view_card_layout.addWidget(self.results_options_widget)
        views_layout.addWidget(view_card)
        layout.addWidget(views_group)
        options_layout = QVBoxLayout(self.results_options_widget)
        options_layout.setContentsMargins(0, 0, 0, 0)
        options_layout.setSpacing(6)
        option_group_style = (
            "QGroupBox#memorialResultsOptionGroup { border: 0; margin-top: 10px; "
            "padding: 4px 0; color: #57606a; background: transparent; }"
            "QGroupBox#memorialResultsOptionGroup::title { subcontrol-origin: margin; left: 0; padding: 0; }"
        )
        reactions_group = QGroupBox("Reações de apoio", view_card)
        reactions_group.setObjectName("memorialResultsOptionGroup")
        reactions_group.setStyleSheet(option_group_style)
        reactions_layout = QVBoxLayout(reactions_group)
        self.results_show_characteristic_reactions_check = QCheckBox(
            "Exibir diagramas de forças e momentos nos apoios", reactions_group,
        )
        self.results_show_characteristic_reactions_check.setChecked(bool(
            self._cover_settings.get("results_show_characteristic_reactions", True)
        ))
        self.results_show_characteristic_reactions_check.setToolTip(
            "Inclui diagramas para cada combinação selecionada e analisada do grupo ativo, "
            "com forças em kN e momentos em kN·m nos eixos globais. "
            "As tabelas seguem a opção Exibir tabelas de resultados por combinação."
        )
        reactions_layout.addWidget(self.results_show_characteristic_reactions_check)
        self.results_scene_enabled_check.toggled.connect(self.results_options_widget.setEnabled)
        bar_labels = {value: label for label, value in BAR_DIAGRAMS}
        self.results_bar_diagram_checks = {}
        self.results_plate_diagram_checks = {}
        for title, diagrams, key, controls in (
            ("Diagrama de barras", BAR_RESULT_DIAGRAMS, "results_bar_diagrams", self.results_bar_diagram_checks),
            ("Diagramas de placas", PLATE_RESULT_DIAGRAMS, "results_plate_diagrams", self.results_plate_diagram_checks),
        ):
            group = QGroupBox(title, self.results_options_widget)
            group.setObjectName("memorialResultsOptionGroup")
            group.setStyleSheet(option_group_style)
            group_layout = QVBoxLayout(group)
            group_layout.setSpacing(8)
            settings = self._cover_settings.get(key, {})
            for index, diagram in enumerate(diagrams):
                label = bar_labels.get(diagram, diagram) if key == "results_bar_diagrams" else diagram
                check = QCheckBox(label, group)
                check.setChecked(bool(settings.get(diagram, True)))
                controls[diagram] = check
                group_layout.addWidget(check)
            options_layout.addWidget(group)
        deformation_group = QGroupBox("Deformada", self.results_options_widget)
        deformation_group.setObjectName("memorialResultsOptionGroup")
        deformation_group.setStyleSheet(option_group_style)
        deformation_layout = QVBoxLayout(deformation_group)
        self.results_show_deformation_check = QCheckBox("Exibir deformada do modelo", deformation_group)
        self.results_show_deformation_check.setChecked(bool(self._cover_settings.get("results_show_deformation", True)))
        deformation_layout.addWidget(self.results_show_deformation_check)
        form = QFormLayout()
        self.results_scale_input = QSpinBox(deformation_group)
        self.results_scale_input.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.results_scale_input.setRange(1, 1000)
        self.results_scale_input.setValue(round(float(self._cover_settings.get("deformation_scale", 50))))
        self.results_scale_unit_box = QFrame(deformation_group)
        self.results_scale_unit_box.setObjectName("resultsScaleUnitBox")
        self.results_scale_unit_box.setStyleSheet(
            "QFrame#resultsScaleUnitBox { border: 1px solid #d0d7de; border-radius: 6px; background: white; }"
            "QFrame#resultsScaleUnitBox QSpinBox { border: 0; background: transparent; }"
            "QFrame#resultsScaleUnitBox QLabel { padding-right: 9px; }"
        )
        unit_layout = QHBoxLayout(self.results_scale_unit_box)
        unit_layout.setContentsMargins(0, 0, 0, 0)
        unit_layout.setSpacing(0)
        unit_layout.addWidget(self.results_scale_input, 1)
        self.results_scale_unit_label = QLabel("×", self.results_scale_unit_box)
        unit_layout.addWidget(self.results_scale_unit_label)
        form.addRow("Fator de escala da deformada", self.results_scale_unit_box)
        deformation_layout.addLayout(form)
        self.results_show_deformation_check.toggled.connect(self.results_scale_unit_box.setEnabled)
        options_layout.addWidget(deformation_group)
        view_card_layout.addWidget(reactions_group)
        self.results_scene_selector.currentTextChanged.connect(self._load_results_scene)
        self._load_results_scene(self.results_scene_selector.currentText())
        layout.addStretch(1)
        return page

    def _store_results_scene_controls(self) -> None:
        if self._results_active_scene is None:
            return
        self._results_scene_settings[self._results_active_scene] = {
            "enabled": self.results_scene_enabled_check.isChecked(),
            "results_bar_diagrams": {name: check.isChecked() for name, check in self.results_bar_diagram_checks.items()},
            "results_plate_diagrams": {name: check.isChecked() for name, check in self.results_plate_diagram_checks.items()},
            "results_show_deformation": self.results_show_deformation_check.isChecked(),
            "deformation_scale": self.results_scale_input.value(),
        }

    def _load_results_scene(self, name: str) -> None:
        self._store_results_scene_controls()
        self._results_active_scene = name
        settings = self._results_scene_settings[name]
        self.results_scene_enabled_check.setChecked(settings["enabled"])
        self.results_options_widget.setEnabled(settings["enabled"])
        for key, controls in (("results_bar_diagrams", self.results_bar_diagram_checks),
                              ("results_plate_diagrams", self.results_plate_diagram_checks)):
            for diagram, check in controls.items():
                check.setChecked(bool(settings[key].get(diagram, True)))
        self.results_show_deformation_check.setChecked(settings["results_show_deformation"])
        self.results_scale_unit_box.setEnabled(settings["results_show_deformation"])
        self.results_scale_input.setValue(round(settings["deformation_scale"]))

    def _build_memorial_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Dados do memorial")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Estas informações também são usadas nas Configurações de projeto")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.client_edit = QLineEdit(str(self._project_settings.get("client", "")), page)
        form.addRow("Cliente", self.client_edit)
        self.work_edit = QLineEdit(str(self._project_settings.get("work", "")), page)
        form.addRow("Obra", self.work_edit)
        self.address_edit = QLineEdit(str(self._project_settings.get("address", "")), page)
        form.addRow("Endereço", self.address_edit)
        self.responsible_edit = QLineEdit(str(self._project_settings.get("responsible", "")), page)
        form.addRow("Responsável", self.responsible_edit)
        crea_row, self.crea_state_selector, self.crea_edit = _crea_input_row(page, self._project_settings)
        form.addRow("CREA", crea_row)
        layout.addLayout(form)

        layout.addStretch(1)
        return page

    def _build_object_settings(self) -> QWidget:
        from osa.reports.memorial_text import OBJECT_PURPOSES

        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Objeto", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        layout.addWidget(QLabel("Finalidade do estudo", page))
        self.object_purpose_selector = SelectorComboBox(page)
        for label, value in OBJECT_PURPOSES:
            self.object_purpose_selector.addItem(label, value)
        index = self.object_purpose_selector.findData(self._cover_settings.get("object_purpose", "verification"))
        self.object_purpose_selector.setCurrentIndex(index if index >= 0 else 1)
        layout.addWidget(self.object_purpose_selector)
        self.object_checks = {}
        for key, label in (
            ("object_show_location", "Apresentar localização"),
            ("object_show_dimensions", "Apresentar dimensões em planta"),
            ("object_show_software", "Apresentar programa e versão"),
        ):
            check = QCheckBox(label, page)
            check.setChecked(bool(self._cover_settings.get(key, True)))
            self.object_checks[key] = check
            layout.addWidget(check)
        layout.addWidget(QLabel("Exclusões de escopo (opcional)", page))
        self.object_exclusions_edit = QTextEdit(page)
        self.object_exclusions_edit.setAcceptRichText(False)
        self.object_exclusions_edit.setPlainText(str(self._cover_settings.get("object_exclusions", "")))
        self.object_exclusions_edit.setPlaceholderText("Ex.: dimensionamento das fundações e das ligações")
        self.object_exclusions_edit.setFixedHeight(70)
        layout.addWidget(self.object_exclusions_edit)
        self._object_custom_text = None
        layout.addStretch(1)
        return page

    def _build_description_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Descrição", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        layout.addWidget(QLabel("Descrição qualitativa", page))
        self.description_edit = QTextEdit(page)
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setPlainText(str(self._cover_settings.get("description_text", "")))
        self.description_edit.setPlaceholderText(
            "Descreva a estrutura, sua organização e os aspectos que deseja apresentar no início do capítulo."
        )
        self.description_edit.setFixedHeight(100)
        layout.addWidget(self.description_edit)
        self._description_custom_text = None
        layout.addStretch(1)
        return page

    def _build_references_settings(self) -> QWidget:
        from osa.reports.memorial_references import REFERENCES, automatic_references, selected_references

        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Referências", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        selection_heading = QHBoxLayout()
        selection_heading.addWidget(QLabel("Normas", page))
        selection_heading.addStretch(1)
        self.references_automatic_button = QPushButton("Seleção automática", page)
        self.references_automatic_button.setObjectName("automaticReferences")
        self.references_automatic_button.clicked.connect(self._restore_reference_selection)
        selection_heading.addWidget(self.references_automatic_button)
        layout.addLayout(selection_heading)
        saved = self._cover_settings.get("references_overrides", {})
        self._references_overrides = {
            reference.key: saved[reference.key] for reference in REFERENCES
            if isinstance(saved, dict) and isinstance(saved.get(reference.key), bool)
        }
        selected = selected_references(self._object_model, self._references_overrides)
        automatic = automatic_references(self._object_model)
        self.references_checks = {}
        for reference in REFERENCES:
            check = QCheckBox(f"ABNT NBR {reference.edition.split(' ')[0]} — {reference.label}", page)
            check.setToolTip(reference.text + "\nSeleção automática: " +
                             ("ativada" if automatic[reference.key] else "desativada"))
            check.setChecked(selected[reference.key])
            check.toggled.connect(lambda value, key=reference.key: self._reference_toggled(key, value))
            self.references_checks[reference.key] = check
            layout.addWidget(check)
        self._references_custom_text = None
        self.references_automatic_button.setEnabled(bool(self._references_overrides))
        layout.addStretch(1)
        return page

    def _reference_toggled(self, key: str, value: bool) -> None:
        self._references_overrides[key] = value
        self.references_automatic_button.setEnabled(bool(self._references_overrides))

    def _restore_reference_selection(self) -> None:
        from osa.reports.memorial_references import automatic_references

        self._references_overrides.clear()
        for key, selected in automatic_references(self._object_model).items():
            with QSignalBlocker(self.references_checks[key]):
                self.references_checks[key].setChecked(selected)
        self.references_automatic_button.setEnabled(bool(self._references_overrides))

    def _build_geometry_settings(self) -> QWidget:
        from osa.reports.geometry_options import DEFAULT_GEOMETRY_VIEWS, GEOMETRY_VIEWS

        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Geometria", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        group_style = (
            "QGroupBox#memorialSettingsGroup { border: 0; margin-top: 10px; padding: 8px 0; color: #57606a; }"
            "QGroupBox#memorialSettingsGroup::title { subcontrol-origin: margin; left: 0; padding: 0; }"
        )
        views_group = QGroupBox("Vistas", page)
        views_group.setObjectName("memorialSettingsGroup")
        views_group.setStyleSheet(group_style)
        views_layout = QVBoxLayout(views_group)
        views_layout.setSpacing(10)
        self.geometry_view_selector = SelectorComboBox(views_group)
        self.geometry_view_selector.setAccessibleName("Vista da geometria")
        views_layout.addWidget(self.geometry_view_selector)
        self.geometry_view_stack = QStackedWidget(views_group)
        views_layout.addWidget(self.geometry_view_stack)
        layout.addWidget(views_group)
        names = ["Completo"]
        if self._object_model is not None:
            names.extend(name for name in self._object_model.scene_views if name != "Completo")
        self.geometry_view_selector.addItems(names)
        saved = self._cover_settings.get("geometry_scene_views", {})
        self.geometry_scene_controls = {}
        for name in names:
            settings = saved.get(name, {})
            card = QFrame(self.geometry_view_stack)
            card.setObjectName("memorialGeometryViewCard")
            card.setStyleSheet(
                "QFrame#memorialGeometryViewCard { border: 1px solid #d0d7de; "
                "border-radius: 6px; background: #ffffff; }"
            )
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 10, 12, 10)
            card_layout.setSpacing(8)
            header = QHBoxLayout()
            enabled = QCheckBox("Exibir esta vista", card)
            enabled.setChecked(bool(settings.get("enabled", True)))
            header.addWidget(enabled, 1)
            card_layout.addLayout(header)
            directions = QGridLayout()
            directions.setHorizontalSpacing(12)
            directions.setVerticalSpacing(6)
            selected = settings.get("views", self._cover_settings.get("geometry_views", DEFAULT_GEOMETRY_VIEWS))
            checks, mode_selectors = {}, {}
            default_mode = settings.get("model_mode", self._cover_settings.get("geometry_model_mode", "analytic"))
            saved_modes = settings.get("direction_modes", {})
            for index, (key, label, _view, _direction) in enumerate(GEOMETRY_VIEWS):
                check = QCheckBox(label, card)
                check.setChecked(key in selected)
                checks[key] = check
                selector = SelectorComboBox(card)
                selector.setFixedWidth(120)
                selector.setAccessibleName(f"Modelo da direção {label} na vista {name}")
                for model_label, value in (("Analítico", "analytic"), ("Executivo", "executive"), ("Ambos", "both")):
                    selector.addItem(model_label, value)
                selector.setCurrentIndex(max(0, selector.findData(saved_modes.get(key, default_mode))))
                mode_selectors[key] = selector
                row, column = index // 2, (index % 2) * 2
                directions.addWidget(check, row, column)
                directions.addWidget(selector, row, column + 1)
                check.toggled.connect(
                    lambda active, selector=selector, enabled=enabled: selector.setEnabled(active and enabled.isChecked())
                )
            directions.setColumnStretch(0, 1)
            directions.setColumnStretch(2, 1)
            card_layout.addLayout(directions)

            def set_enabled(active, checks=checks, selectors=mode_selectors):
                for key, check in checks.items():
                    check.setEnabled(active)
                    selectors[key].setEnabled(active and check.isChecked())

            enabled.toggled.connect(set_enabled)
            set_enabled(enabled.isChecked())
            self.geometry_scene_controls[name] = {"enabled": enabled, "modes": mode_selectors, "views": checks}
            self.geometry_view_stack.addWidget(card)
        self.geometry_view_selector.currentIndexChanged.connect(self.geometry_view_stack.setCurrentIndex)
        layout.addStretch(1)
        return page

    def _build_cover_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Capa")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        form = QGridLayout()
        form.setColumnStretch(1, 1)
        form.setColumnStretch(3, 1)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(10)
        self.cover_title_edit = QLineEdit(
            str(self._cover_settings.get("title", "Memorial de cálculo estrutural")), page
        )
        form.addWidget(QLabel("Título", page), 0, 0)
        form.addWidget(self.cover_title_edit, 0, 1, 1, 3)
        self.cover_model_selector = SelectorComboBox(page)
        self.cover_model_selector.setObjectName("memorialCoverModelSelector")
        self.cover_model_selector.addItem("Analítico", "analytic")
        self.cover_model_selector.addItem("Executivo", "executive")
        mode = str(self._cover_settings.get("model_mode", "analytic"))
        self.cover_model_selector.setCurrentIndex(max(0, self.cover_model_selector.findData(mode)))
        self.cover_direction_selector = SelectorComboBox(page)
        self.cover_direction_selector.setObjectName("memorialCoverDirectionSelector")
        for label, value in (
            ("Sudeste", "ISO-SE"), ("Nordeste", "ISO-NE"),
            ("Noroeste", "ISO-NW"), ("Sudoeste", "ISO-SW"),
        ):
            self.cover_direction_selector.addItem(label, value)
        direction = str(self._cover_settings.get("direction", "ISO-SE"))
        self.cover_direction_selector.setCurrentIndex(
            max(0, self.cover_direction_selector.findData(direction))
        )
        form.addWidget(QLabel("Modelo", page), 1, 0)
        form.addWidget(self.cover_model_selector, 1, 1)
        form.addWidget(QLabel("Direção", page), 1, 2)
        form.addWidget(self.cover_direction_selector, 1, 3)
        self.cover_revision_edit = QLineEdit(str(self._cover_settings.get("revision", "")), page)
        self.cover_revision_edit.editingFinished.connect(self._normalize_cover_revision)
        self._normalize_cover_revision()
        form.addWidget(QLabel("Revisão", page), 2, 2)
        form.addWidget(self.cover_revision_edit, 2, 3)
        self.cover_date_edit = QLineEdit(str(self._cover_settings.get("date", "")), page)
        self.cover_date_edit.setPlaceholderText("dd/mm/aaaa")
        from PySide6.QtCore import QRegularExpression
        from PySide6.QtGui import QRegularExpressionValidator

        self.cover_date_edit.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"(?:[0-9]{2}/[0-9]{2}/[0-9]{4})?"), self.cover_date_edit,
        ))
        form.addWidget(QLabel("Data", page), 2, 0)
        form.addWidget(self.cover_date_edit, 2, 1)
        identity_row = QHBoxLayout()
        self._identity_path = str(self._cover_settings.get(
            "visual_identity_path", self._project_settings.get("visual_identity_path", "")
        ))
        self.identity_path_label = ScrollingNameLabel("", page)
        self.identity_path_label.setObjectName("memorialIdentityFileName")
        self.identity_path_label.setFont(self.cover_title_edit.font())
        self.identity_path_label.set_fade_color("#ffffff")
        identity_row.addWidget(self.identity_path_label, 1)
        attach_button = QPushButton("Importar imagem", page)
        attach_button.setObjectName("attachMemorialIdentityButton")
        attach_button.setToolTip("Importar imagem")
        attach_button.clicked.connect(self._attach_identity_image)
        identity_row.addWidget(attach_button)
        form.addWidget(QLabel("Identidade", page), 3, 0)
        form.addLayout(identity_row, 3, 1, 1, 3)
        self.identity_preview = QLabel(page)
        self.identity_preview.setFixedHeight(90)
        self.identity_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.identity_preview.setStyleSheet(
            "background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px;"
        )
        form.addWidget(self.identity_preview, 4, 1, 1, 3)
        self._refresh_identity_preview()
        layout.addLayout(form)
        layout.addStretch(1)
        return page

    def _normalize_cover_revision(self) -> None:
        if self.cover_revision_edit.text().strip() == "0":
            self.cover_revision_edit.setText("Emissão inicial")

    def _attach_identity_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, "Anexar identidade visual", "", "Imagens (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            from PySide6.QtGui import QPixmap

            if QPixmap(path).isNull():
                QMessageBox.warning(self, "Imagem inválida", "Não foi possível abrir esta imagem.")
                return
            self._identity_path = path
            self._refresh_identity_preview()

    def _refresh_identity_preview(self) -> None:
        from PySide6.QtGui import QPixmap

        self.identity_path_label.setText(
            Path(self._identity_path).name if self._identity_path else "Nenhuma imagem anexada"
        )
        pixmap = QPixmap(self._identity_path)
        if pixmap.isNull():
            self.identity_preview.setText("Prévia indisponível" if self._identity_path else "Nenhuma imagem anexada")
        else:
            self.identity_preview.setPixmap(pixmap.scaled(
                300, 80, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ))

    def _save(self) -> None:
        self._normalize_cover_revision()
        self._store_results_scene_controls()
        geometry_scene_views = {
            name: {
                "enabled": controls["enabled"].isChecked(),
                "direction_modes": {key: selector.currentData() for key, selector in controls["modes"].items()},
                "views": [key for key, check in controls["views"].items() if check.isChecked()],
            }
            for name, controls in self.geometry_scene_controls.items()
        }
        actions_scene_views = {
            name: controls["enabled"].isChecked() for name, controls in self.actions_scene_controls.items()
        }
        actions_scene_labels = {
            name: controls["labels"].isChecked() for name, controls in self.actions_scene_controls.items()
        }
        if not any(settings["enabled"] for settings in geometry_scene_views.values()) and not any(
            check.isChecked() for check in self.geometry_annex_checks.values()
        ):
            QMessageBox.warning(self, "Geometria", "Selecione pelo menos um anexo ou uma vista de visibilidade.")
            return
        for name, settings in geometry_scene_views.items():
            if settings["enabled"] and not settings["views"]:
                QMessageBox.warning(self, "Vistas da geometria", f"Selecione pelo menos uma direção para {name}.")
                return
        cover_date = self.cover_date_edit.text().strip()
        if cover_date:
            try:
                if not self.cover_date_edit.hasAcceptableInput():
                    raise ValueError
                day, month, year = map(int, cover_date.split("/"))
                date(year, month, day)
            except ValueError:
                QMessageBox.warning(self, "Data inválida", "Informe uma data válida no formato dd/mm/aaaa.")
                self.cover_date_edit.setFocus()
                return
        self._project_settings.update({
            "client": self.client_edit.text().strip(),
            "work": self.work_edit.text().strip(),
            "address": self.address_edit.text().strip(),
            "responsible": self.responsible_edit.text().strip(),
            "crea": self.crea_edit.text().strip(),
            "crea_state": self.crea_state_selector.currentText(),
        })
        for key in ("work", "client", "author", "crea", "crea_state", "address"):
            self._cover_settings.pop(key, None)
        self._cover_settings.pop("visual_identity_height_cm", None)
        self._cover_settings.pop("visual_identity_width_cm", None)
        self._cover_settings.update({
            "visual_identity_path": self._identity_path,
            "title": self.cover_title_edit.text().strip() or "Memorial de cálculo estrutural",
            "model_mode": self.cover_model_selector.currentData() or "analytic",
            "model_mode_version": 1,
            "direction": self.cover_direction_selector.currentData() or "ISO-SE",
            "revision": self.cover_revision_edit.text().strip(),
            "date": cover_date,
            "object_purpose": self.object_purpose_selector.currentData(),
            "object_exclusions": self.object_exclusions_edit.toPlainText().strip(),
            "object_custom_text": self._object_custom_text,
            "conclusions_text": self.conclusions_edit.toPlainText().strip(),
            "description_text": self.description_edit.toPlainText().strip(),
            "description_custom_text": self._description_custom_text,
            "references_overrides": dict(self._references_overrides),
            "references_custom_text": self._references_custom_text,
            "results_combinations": {name: check.isChecked() for name, check in self.results_combination_checks.items()},
            "results_scene_views": copy.deepcopy(self._results_scene_settings),
            **{key: value for key, value in self._results_scene_settings["Completo"].items() if key != "enabled"},
            "results_show_tables": self.results_show_tables_check.isChecked(),
            "results_show_characteristic_reactions": self.results_show_characteristic_reactions_check.isChecked(),
            "geometry_scene_views": geometry_scene_views,
            "verification_grouped": self.verification_grouped_check.isChecked(),
            "separate_annexes": self.separate_annexes_check.isChecked(),
            "verification_details": self.verification_details_check.isChecked(),
            "geometry_annexes": {key: check.isChecked() for key, check in self.geometry_annex_checks.items()},
            "actions_scene_views": actions_scene_views,
            "actions_scene_labels": actions_scene_labels,
            "actions_show_tables": self.actions_show_tables_check.isChecked(),
            **{key: check.isChecked() for key, check in self.object_checks.items()},
        })
        self._cover_settings.pop("results_table_mode", None)
        self._cover_settings.pop("results_show_undeformed", None)
        self._cover_settings.pop("results_show_max_displacement", None)
        self._cover_settings.pop("results_show_diagrams", None)
        self._cover_settings.pop("actions_label_mode", None)
        self._cover_settings.pop("actions_show_diagrams", None)
        self.result_project_settings = self._project_settings
        self.result_cover_settings = self._cover_settings
        self.cover_settings_changed = self._cover_settings != self._initial_cover_settings
        self.accept()


class ProjectSheetSettingsDialog(QDialog):
    """Page, identification, and title block settings for one project sheet."""

    def __init__(
        self, sheet_name: str, settings: dict, project_settings: dict,
        sheet_count: int, parent=None, rename_sheet_callback=None,
        sheet_settings: dict | None = None, sheet_names: list[str] | None = None,
        manage_sheets_callback=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Configurações do projeto")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(760, 650)
        self._settings = dict(settings)
        self._settings["visible_fields"] = dict(settings.get("visible_fields", {}))
        self._settings["visible_fields"].pop("phase", None)
        self._project_settings = dict(project_settings)
        self._project_settings.pop("phase", None)
        self._sheet_count = sheet_count
        self._manage_sheets_callback = manage_sheets_callback
        self._rename_sheet_callback = rename_sheet_callback
        self._sheet_names = list(sheet_names if sheet_names is not None else (sheet_name,))
        self._active_sheet_label = sheet_name
        self._sheet_settings_by_name = {}
        for label, values in (sheet_settings if sheet_settings is not None else {sheet_name: settings}).items():
            cloned = dict(values)
            cloned["visible_fields"] = dict(values.get("visible_fields", {}))
            cloned["visible_fields"].pop("phase", None)
            self._sheet_settings_by_name[label] = cloned
        if sheet_name:
            self._sheet_settings_by_name.setdefault(sheet_name, dict(settings))
        self._loading_sheet_settings = False
        self.result_settings: dict | None = None
        self.result_project_settings: dict | None = None
        self.result_sheet_settings: dict | None = None
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 8px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QListWidget:focus { outline: none; border: 0; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QSpinBox { min-height: 32px; padding: 2px 9px; "
            "border: 1px solid #d0d7de; border-radius: 6px; background: #ffffff; color: #24292f; }"
            "QComboBox#sheetFormatSelector::drop-down, QComboBox#sheetOrientationSelector::drop-down "
            "{ width: 0; border: 0; }"
            "QComboBox#sheetFormatSelector::down-arrow, QComboBox#sheetOrientationSelector::down-arrow "
            "{ image: none; }"
            "QComboBox#sheetSubjectSelector::drop-down { width: 0; border: 0; }"
            "QComboBox#sheetSubjectSelector::down-arrow { image: none; }"
            "QComboBox#sheetNumberSelector::drop-down { width: 0; border: 0; }"
            "QComboBox#sheetNumberSelector::down-arrow { image: none; }"
            "QComboBox#dimensionSettingSelector::drop-down { width: 0; border: 0; }"
            "QComboBox#dimensionSettingSelector::down-arrow { image: none; }"
            "QCheckBox { color: #57606a; spacing: 8px; min-height: 28px; }"
            "QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid #d0d7de; "
            "border-radius: 4px; background: #ffffff; }"
            "QCheckBox::indicator:checked { background: #0969da; border-color: #0969da; }"
            "QPushButton#cancelSheetSettings, QPushButton#saveSheetSettings { min-height: 34px; "
            "padding: 4px 14px; border: 1px solid #d0d7de; border-radius: 7px; "
            "color: #24292f; background: #f6f8fa; }"
            "QPushButton#cancelSheetSettings:hover { background: #eaeef2; }"
            "QPushButton#saveSheetSettings { border: 0; background: #0969da; color: #ffffff; "
            "font-weight: 600; }"
            "QPushButton#saveSheetSettings:hover { background: #0550ae; }"
            "QPushButton#attachIdentityButton { min-height: 34px; padding: 4px 12px; "
            "border: 1px solid #d0d7de; border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#attachIdentityButton:hover { background: #eaeef2; }"
        )
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame(self)
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 6, 8, 6)
        title = QLabel("Configurações do projeto", titlebar)
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch(1)
        outer.addWidget(titlebar)

        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        navigation = QListWidget(self)
        navigation.setFixedWidth(170)
        navigation.setSpacing(8)
        navigation.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        navigation.addItems(("Projeto", "Folha", "Carimbo", "Tipografia", "Cota", "Detalhe", "Corte", "Elevação", "Solda", "Preliminar"))
        pages = QStackedWidget(self)
        pages.addWidget(self._build_project_data_settings())
        pages.addWidget(self._build_sheet_settings())
        pages.addWidget(self._build_title_block_settings())
        pages.addWidget(self._build_view_settings())
        pages.addWidget(self._build_dimension_settings())
        pages.addWidget(self._build_detail_identifier_settings())
        pages.addWidget(self._build_section_settings())
        pages.addWidget(self._build_elevation_identifier_settings())
        pages.addWidget(self._build_weld_settings())
        pages.addWidget(self._build_preliminary_settings())
        navigation.currentRowChanged.connect(pages.setCurrentIndex)
        navigation.setCurrentRow(0)
        content.addWidget(navigation)
        content.addWidget(pages, 1)
        outer.addLayout(content, 1)

        footer_widget = QWidget(self)
        footer = QHBoxLayout(footer_widget)
        footer.setContentsMargins(14, 8, 14, 10)
        footer.addStretch(1)
        cancel_button = QPushButton("Cancelar", footer_widget)
        cancel_button.setObjectName("cancelSheetSettings")
        cancel_button.setIcon(QIcon())
        cancel_button.clicked.connect(self.reject)
        save_button = QPushButton("Salvar", footer_widget)
        save_button.setObjectName("saveSheetSettings")
        save_button.setIcon(QIcon())
        save_button.clicked.connect(self._save)
        footer.addWidget(cancel_button)
        footer.addWidget(save_button)
        outer.addWidget(footer_widget)

    def _build_project_data_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Dados do projeto")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Estas informações são compartilhadas por todas as folhas.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.client_edit = QLineEdit(str(self._project_settings.get("client", "")), page)
        form.addRow("Cliente", self.client_edit)
        self.work_edit = QLineEdit(str(self._project_settings.get("work", "")), page)
        form.addRow("Obra", self.work_edit)
        self.address_edit = QLineEdit(str(self._project_settings.get("address", "")), page)
        form.addRow("Endereço", self.address_edit)
        self.responsible_edit = QLineEdit(str(self._project_settings.get("responsible", "")), page)
        form.addRow("Responsável", self.responsible_edit)
        crea_row, self.crea_state_selector, self.crea_edit = _crea_input_row(page, self._project_settings)
        form.addRow("CREA", crea_row)
        layout.addLayout(form)
        identity_row = QHBoxLayout()
        self.identity_path_label = QLabel(self._identity_file_label(), page)
        self.identity_path_label.setWordWrap(True)
        identity_row.addWidget(self.identity_path_label, 1)
        attach_button = QPushButton("Anexar imagem", page)
        attach_button.setObjectName("attachIdentityButton")
        attach_button.setIcon(QIcon())
        attach_button.clicked.connect(self._attach_identity_image)
        identity_row.addWidget(attach_button)
        layout.addWidget(QLabel("Identidade visual", page))
        layout.addLayout(identity_row)
        layout.addStretch(1)
        return page

    def _build_preliminary_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Preliminar", page)
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Selecione as informações ocultadas na exportação preliminar das folhas", page)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.preliminary_dimensions_check = QCheckBox("Cotas", page)
        self.preliminary_dimensions_check.setChecked(
            bool(self._project_settings.get("preliminary_dimensions", True))
        )
        layout.addWidget(self.preliminary_dimensions_check)
        self.preliminary_element_identifiers_check = QCheckBox("Identificador do elemento", page)
        self.preliminary_element_identifiers_check.setChecked(
            bool(self._project_settings.get("preliminary_element_identifiers", True))
        )
        layout.addWidget(self.preliminary_element_identifiers_check)
        self.preliminary_weld_marks_check = QCheckBox("Marcas de solda", page)
        self.preliminary_weld_marks_check.setChecked(
            bool(self._project_settings.get("preliminary_weld_marks", True))
        )
        layout.addWidget(self.preliminary_weld_marks_check)
        self.preliminary_table_checks = {}
        for kind, label in (("steel_profiles", "Lista de perfis de aço"),
                            ("steel_plates", "Lista de chapas de aço"),
                            ("accessories", "Lista de acessórios")):
            checkbox = QCheckBox(label, page)
            checkbox.setChecked(bool(self._project_settings.get(f"preliminary_{kind}", True)))
            self.preliminary_table_checks[kind] = checkbox
            layout.addWidget(checkbox)
        layout.addStretch(1)
        return page

    def _identity_file_label(self) -> str:
        path = str(self._project_settings.get("visual_identity_path", ""))
        return Path(path).name if path else "Nenhuma imagem anexada"

    def _attach_identity_image(self) -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            self,
            "Anexar identidade visual",
            "",
            "Imagens (*.png *.jpg *.jpeg *.bmp)",
        )
        if path:
            self._project_settings["visual_identity_path"] = path
            self.identity_path_label.setText(Path(path).name)

    def _build_sheet_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(12)
        heading = QLabel("Dados da Folha")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Estas informações são exclusivas da folha de projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        dimensions = QGridLayout()
        dimensions.setHorizontalSpacing(12)
        dimensions.setVerticalSpacing(6)
        self.subject_edit = SelectorComboBox(page)
        self.subject_edit.setObjectName("sheetSubjectSelector")
        for label in self._sheet_names:
            self.subject_edit.addItem(label, label)
        self.subject_edit.setCurrentIndex(
            max(0, self.subject_edit.findData(self._active_sheet_label))
        )
        self.subject_edit.setToolTip("Assunto desta folha")
        subject_row = QWidget(page)
        subject_layout = QHBoxLayout(subject_row)
        subject_layout.setContentsMargins(0, 0, 0, 0)
        subject_layout.setSpacing(6)
        subject_layout.addWidget(self.subject_edit, 1)
        self.rename_subject_button = QToolButton(subject_row)
        icons_path = Path(__file__).parents[1] / "resources" / "icons"
        self.rename_subject_button.setIcon(QIcon(str(icons_path / "pencil.svg")))
        self.rename_subject_button.setIconSize(QSize(18, 18))
        self.rename_subject_button.setFixedSize(34, 34)
        self.rename_subject_button.setToolTip("Renomear folha")
        self.rename_subject_button.setAccessibleName("Renomear folha")
        self.rename_subject_button.setStyleSheet(
            "QToolButton { border: 1px solid #d0d7de; border-radius: 6px; background: #f6f8fa; }"
            "QToolButton:hover { background: #eaeef2; }"
        )
        self.rename_subject_button.clicked.connect(self._rename_sheet_from_settings)
        subject_layout.addWidget(self.rename_subject_button)
        for attribute, icon, title, operation in (
            ("add_sheet_button", "plus.svg", "Adicionar folha", "add"),
            ("remove_sheet_button", "minus.svg", "Remover folha", "remove"),
        ):
            button = QToolButton(subject_row)
            button.setIcon(QIcon(str(icons_path / icon)))
            button.setIconSize(QSize(18, 18))
            button.setFixedSize(34, 34)
            button.setToolTip(title)
            button.setAccessibleName(title)
            button.setStyleSheet(self.rename_subject_button.styleSheet())
            button.clicked.connect(lambda _checked=False, op=operation: self._manage_sheet_from_settings(op))
            button.setEnabled(self._manage_sheets_callback is not None and (operation == "add" or bool(self._sheet_names)))
            subject_layout.addWidget(button)
            setattr(self, attribute, button)
        self.rename_subject_button.setEnabled(bool(self._sheet_names) and self._rename_sheet_callback is not None)
        self._add_sheet_setting_field(dimensions, "Assunto", subject_row, 0, 0, 2)
        self.paper_size_combo = SelectorComboBox(page)
        self.paper_size_combo.setObjectName("sheetFormatSelector")
        self.paper_size_combo.addItems(("A4", "A3", "A2", "A1", "A0", "Personalizado"))
        self.paper_size_combo.setCurrentText(self._settings.get("paper_size", "A3"))
        self.orientation_combo = SelectorComboBox(page)
        self.orientation_combo.setObjectName("sheetOrientationSelector")
        self.orientation_combo.addItems(("Paisagem", "Retrato"))
        self.orientation_combo.setCurrentText(self._settings.get("orientation", "Paisagem"))
        self.custom_width_box, self.custom_width_spin = self._unit_input(
            page, self._settings.get("custom_width_mm", 420), 50, 3000,
        )
        self.custom_height_box, self.custom_height_spin = self._unit_input(
            page, self._settings.get("custom_height_mm", 297), 50, 3000,
        )
        self._updating_sheet_dimensions = False
        self.paper_size_combo.currentTextChanged.connect(self._update_paper_dimensions)
        self.orientation_combo.currentTextChanged.connect(self._update_paper_dimensions)
        self.custom_width_spin.valueChanged.connect(self._custom_dimensions_changed)
        self.custom_height_spin.valueChanged.connect(self._custom_dimensions_changed)
        self.margin_top_box, self.margin_top_spin = self._unit_input(
            page, self._settings.get("margin_top_mm", 10), 0, 100,
        )
        self.margin_bottom_box, self.margin_bottom_spin = self._unit_input(
            page, self._settings.get("margin_bottom_mm", 10), 0, 100,
        )
        self.margin_left_box, self.margin_left_spin = self._unit_input(
            page, self._settings.get("margin_left_mm", 25), 0, 100,
        )
        self.margin_right_box, self.margin_right_spin = self._unit_input(
            page, self._settings.get("margin_right_mm", 10), 0, 100,
        )
        for label, widget, row, column in (
            ("Formato", self.paper_size_combo, 0, 0),
            ("Orientação", self.orientation_combo, 0, 1),
            ("Largura", self.custom_width_box, 1, 0),
            ("Altura", self.custom_height_box, 1, 1),
            ("Margem superior", self.margin_top_box, 2, 0),
            ("Margem inferior", self.margin_bottom_box, 2, 1),
            ("Margem esquerda", self.margin_left_box, 3, 0),
            ("Margem direita", self.margin_right_box, 3, 1),
        ):
            self._add_sheet_setting_field(dimensions, label, widget, (row + 1) * 2, column)
        dimensions.setColumnStretch(0, 1)
        dimensions.setColumnStretch(1, 1)
        layout.addLayout(dimensions)

        identification = QGridLayout()
        identification.setHorizontalSpacing(12)
        identification.setVerticalSpacing(6)
        self.file_edit = QLineEdit(str(self._settings.get("file", "")), page)
        self.date_edit = QLineEdit(str(self._settings.get("date", "")), page)
        self.date_edit.setPlaceholderText("dd/mm/aaaa")
        self.scale_edit = QLineEdit(str(self._settings.get("scale", "INDICADA")), page)
        self.revision_edit = QLineEdit(str(self._settings.get("revision", "00")), page)
        self.sheet_number_combo = SelectorComboBox(page)
        self.sheet_number_combo.setObjectName("sheetNumberSelector")
        self.sheet_number_combo.addItems(
            f"{number:02d}" for number in range(1, self._sheet_count + 1)
        )
        self.sheet_number_combo.setCurrentText(
            str(self._settings.get("sheet_number", "01")).zfill(2)
        )
        self._add_sheet_setting_field(identification, "Folha", self.sheet_number_combo, 0, 0)
        self._add_sheet_setting_field(identification, "Escala", self.scale_edit, 0, 1)
        self._add_sheet_setting_field(identification, "Data", self.date_edit, 2, 0)
        self._add_sheet_setting_field(identification, "Revisão", self.revision_edit, 2, 1)
        self._add_sheet_setting_field(identification, "Arquivo", self.file_edit, 4, 0, 2)
        identification.setColumnStretch(0, 1)
        identification.setColumnStretch(1, 1)
        layout.addLayout(identification)
        layout.addStretch(1)
        self._update_paper_dimensions()
        self.subject_edit.currentIndexChanged.connect(self._sheet_selection_changed)
        scroll.setWidget(page)
        return scroll

    def _unit_input(
        self, parent: QWidget, value: float, minimum: float, maximum: float,
        decimals: int = 0, unit: str = "mm",
    ) -> tuple[QFrame, QDoubleSpinBox]:
        box = QFrame(parent)
        box.setObjectName("unitValueBox")
        box.setStyleSheet(
            "QFrame#unitValueBox { min-height: 32px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; }"
            "QFrame#unitValueBox QDoubleSpinBox { border: 0; background: transparent; "
            "color: #24292f; padding: 2px 9px; }"
            "QFrame#unitValueBox QLabel { color: #57606a; padding-right: 9px; }"
        )
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        control = QDoubleSpinBox(box)
        control.setRange(minimum, maximum)
        control.setDecimals(decimals)
        control.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        control.setKeyboardTracking(False)
        control.setValue(float(value))
        row.addWidget(control, 1)
        row.addWidget(QLabel(unit, box))
        return box, control

    @staticmethod
    def _add_sheet_setting_field(
        grid: QGridLayout, label: str, widget: QWidget,
        row: int, column: int, column_span: int = 1,
    ) -> None:
        grid.addWidget(QLabel(label), row, column, 1, column_span)
        grid.addWidget(widget, row + 1, column, 1, column_span)

    def _manage_sheet_from_settings(self, operation: str) -> None:
        if self._manage_sheets_callback is None:
            return
        if self._active_sheet_label:
            self._sheet_settings_by_name[self._active_sheet_label] = dict(self._collect_sheet_settings())
        state = self._manage_sheets_callback(operation, self._active_sheet_label)
        drafts = {label.partition(" - ")[2]: (label, values)
                  for label, values in self._sheet_settings_by_name.items()}
        self._sheet_names = list(state["names"])
        self._sheet_count = len(self._sheet_names)
        self._sheet_settings_by_name = {}
        for label in self._sheet_names:
            old_label, draft = drafts.get(label.partition(" - ")[2], (label, state["settings"][label]))
            values = dict(draft)
            if old_label != label:
                values["sheet_number"] = state["settings"][label].get("sheet_number", label.partition(" - ")[0])
            self._sheet_settings_by_name[label] = values
        self._active_sheet_label = state["active"]
        self.subject_edit.blockSignals(True)
        self.subject_edit.clear()
        for label in self._sheet_names:
            self.subject_edit.addItem(label, label)
        self.subject_edit.setCurrentIndex(self.subject_edit.findData(self._active_sheet_label))
        self.subject_edit.blockSignals(False)
        self.sheet_number_combo.blockSignals(True)
        self.sheet_number_combo.clear()
        self.sheet_number_combo.addItems(f"{number:02d}" for number in range(1, self._sheet_count + 1))
        self.sheet_number_combo.blockSignals(False)
        self._load_sheet_settings(self._sheet_settings_by_name.get(self._active_sheet_label, {}))
        has_sheets = bool(self._sheet_names)
        self.remove_sheet_button.setEnabled(has_sheets)
        self.rename_subject_button.setEnabled(has_sheets and self._rename_sheet_callback is not None)

    def _rename_sheet_from_settings(self) -> None:
        if self._rename_sheet_callback is None:
            return
        self._sheet_settings_by_name[self._active_sheet_label] = self._collect_sheet_settings()
        old_label = self._active_sheet_label
        new_label = self._rename_sheet_callback(old_label)
        if not new_label:
            return
        self._sheet_settings_by_name[new_label] = self._sheet_settings_by_name.pop(old_label)
        self._sheet_settings_by_name[new_label]["subject"] = str(new_label).partition(" - ")[2]
        self._sheet_names = [new_label if label == old_label else label for label in self._sheet_names]
        index = self.subject_edit.findData(old_label)
        if index >= 0:
            self.subject_edit.setItemText(index, new_label)
            self.subject_edit.setItemData(index, new_label)
        self._active_sheet_label = new_label
        self._settings = self._sheet_settings_by_name[new_label]

    def _sheet_selection_changed(self, _index: int) -> None:
        if self._loading_sheet_settings:
            return
        new_label = str(self.subject_edit.currentData() or "")
        if not new_label or new_label == self._active_sheet_label:
            return
        self._sheet_settings_by_name[self._active_sheet_label] = self._collect_sheet_settings()
        self._active_sheet_label = new_label
        self._load_sheet_settings(self._sheet_settings_by_name.get(new_label, {}))

    def _load_sheet_settings(self, settings: dict) -> None:
        self._loading_sheet_settings = True
        self._settings = dict(settings)
        self._settings["visible_fields"] = dict(settings.get("visible_fields", {}))
        self._settings["visible_fields"].pop("phase", None)
        self._updating_sheet_dimensions = True
        self.paper_size_combo.setCurrentText(str(settings.get("paper_size", "A3")))
        self.orientation_combo.setCurrentText(str(settings.get("orientation", "Paisagem")))
        self.custom_width_spin.setValue(float(settings.get("custom_width_mm", 420)))
        self.custom_height_spin.setValue(float(settings.get("custom_height_mm", 297)))
        self.margin_top_spin.setValue(float(settings.get("margin_top_mm", 10)))
        self.margin_bottom_spin.setValue(float(settings.get("margin_bottom_mm", 10)))
        self.margin_left_spin.setValue(float(settings.get("margin_left_mm", 25)))
        self.margin_right_spin.setValue(float(settings.get("margin_right_mm", 10)))
        self.file_edit.setText(str(settings.get("file", "")))
        self.date_edit.setText(str(settings.get("date", "")))
        self.scale_edit.setText(str(settings.get("scale", "INDICADA")))
        self.revision_edit.setText(str(settings.get("revision", "00")))
        self.sheet_number_combo.setCurrentText(str(settings.get("sheet_number", "01")).zfill(2))
        self._updating_sheet_dimensions = False
        self._loading_sheet_settings = False
        self._update_paper_dimensions()

    def _collect_sheet_settings(self) -> dict:
        self._settings.update({
            "paper_size": self.paper_size_combo.currentText(),
            "orientation": self.orientation_combo.currentText(),
            "custom_width_mm": self.custom_width_spin.value(),
            "custom_height_mm": self.custom_height_spin.value(),
            "margin_left_mm": self.margin_left_spin.value(),
            "margin_right_mm": self.margin_right_spin.value(),
            "margin_top_mm": self.margin_top_spin.value(),
            "margin_bottom_mm": self.margin_bottom_spin.value(),
            "subject": self._active_sheet_label.partition(" - ")[2],
            "file": self.file_edit.text().strip(),
            "scale": self.scale_edit.text().strip(),
            "sheet_number": self.sheet_number_combo.currentText(),
            "revision": self.revision_edit.text().strip(),
            "date": self.date_edit.text().strip(),
        })
        return self._settings

    def _custom_dimensions_changed(self, *_args) -> None:
        if self._updating_sheet_dimensions or self.paper_size_combo.currentText() != "Personalizado":
            return
        width = self.custom_width_spin.value()
        height = self.custom_height_spin.value()
        self._updating_sheet_dimensions = True
        self.orientation_combo.setCurrentText("Paisagem" if width >= height else "Retrato")
        self._updating_sheet_dimensions = False

    def _update_paper_dimensions(self, *_args) -> None:
        if self._updating_sheet_dimensions:
            return
        custom = self.paper_size_combo.currentText() == "Personalizado"
        self.custom_width_spin.setEnabled(custom)
        self.custom_height_spin.setEnabled(custom)
        self.orientation_combo.setEnabled(not custom)
        if custom:
            self._custom_dimensions_changed()
            return
        sizes = {
            "A4": (297.0, 210.0),
            "A3": (420.0, 297.0),
            "A2": (594.0, 420.0),
            "A1": (841.0, 594.0),
            "A0": (1189.0, 841.0),
        }
        size = sizes.get(self.paper_size_combo.currentText())
        if size is None:
            return
        width, height = size
        if self.orientation_combo.currentText() == "Retrato":
            width, height = height, width
        self._updating_sheet_dimensions = True
        self.custom_width_spin.setValue(width)
        self.custom_height_spin.setValue(height)
        self._updating_sheet_dimensions = False

    def _build_title_block_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Carimbo")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Estas alturas são aplicadas ao carimbo de todas as folhas do projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.property_text_height_box, self.property_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("title_block_property_text_height_mm", 2.5),
            0.5,
            20,
            decimals=1,
        )
        self.value_text_height_box, self.value_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("title_block_value_text_height_mm", 4.0),
            0.5,
            20,
            decimals=1,
        )
        form.addRow("Altura do texto da propriedade", self.property_text_height_box)
        form.addRow("Altura do texto do valor", self.value_text_height_box)
        layout.addLayout(form)
        layout.addStretch(1)
        return page

    def _build_view_settings(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Tipografia")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Estas alturas são aplicadas aos nomes, escalas e identificações dos elementos nas vistas do projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        self.view_name_text_height_box, self.view_name_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("view_name_text_height_mm", 4.0),
            0.5,
            20,
            decimals=1,
        )
        self.view_scale_text_height_box, self.view_scale_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("view_scale_text_height_mm", 3.0),
            0.5,
            20,
            decimals=1,
        )
        self.view_element_text_height_box, self.view_element_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("view_element_text_height_mm", 3.0),
            0.5,
            20,
            decimals=1,
        )
        self.view_section_text_height_box, self.view_section_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("view_section_text_height_mm", 2.5),
            0.5,
            20,
            decimals=1,
        )
        form.addRow("Tamanho do texto do nome da vista", self.view_name_text_height_box)
        form.addRow("Tamanho do texto da escala", self.view_scale_text_height_box)
        form.addRow("Tamanho do texto do elemento", self.view_element_text_height_box)
        form.addRow("Tamanho do texto da seção", self.view_section_text_height_box)
        layout.addLayout(form)
        layout.addStretch(1)
        return page

    def _build_dimension_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Cota")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Defina a aparência das cotas em todas as folhas do projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QFormLayout()
        color_defaults = {
            "dimension_text_color": "#000000",
            "dimension_line_color": "#ff0000",
            "dimension_extension_color": "#ff0000",
            "dimension_terminator_color": "#ff0000",
        }
        self._dimension_color_values = {}
        for key, default in color_defaults.items():
            color = QColor(str(self._project_settings.get(key, default)))
            self._dimension_color_values[key] = (
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else default
            )
        self._dimension_custom_colors = []
        for value in self._project_settings.get("dimension_custom_colors", ()):
            color = QColor(str(value)) if value else QColor()
            self._dimension_custom_colors.append(
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else None
            )
        self._dimension_custom_colors = self._dimension_custom_colors[:_DimensionColorDialog.CUSTOM_SLOT_COUNT]
        self._dimension_custom_colors.extend(
            [None] * (_DimensionColorDialog.CUSTOM_SLOT_COUNT - len(self._dimension_custom_colors))
        )
        self._dimension_color_buttons = {}
        color_rows = (
            ("dimension_text_color", "Cor do valor da cota"),
            ("dimension_line_color", "Cor da linha de cota"),
            ("dimension_extension_color", "Cor da linha de extensão"),
            ("dimension_terminator_color", "Cor do terminador"),
        )
        for key, label in color_rows:
            button = QToolButton(page)
            button.setFixedSize(34, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _checked=False, color_key=key: self._choose_dimension_color(color_key))
            self._dimension_color_buttons[key] = button
            self._set_dimension_color_button(key)
            form.addRow(label, button)
        self.dimension_text_height_box, self.dimension_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("dimension_text_height_mm", 3.0),
            0.5,
            20,
            decimals=1,
        )
        self.dimension_terminator_height_box, self.dimension_terminator_height_spin = self._unit_input(
            page,
            self._project_settings.get("dimension_terminator_height_mm", 3.0),
            0.5,
            20,
            decimals=1,
        )
        self.dimension_extension_gap_box, self.dimension_extension_gap_spin = self._unit_input(
            page,
            self._project_settings.get("dimension_extension_gap_mm", 1.0),
            0.0,
            20,
            decimals=1,
        )
        self.dimension_line_extension_box, self.dimension_line_extension_spin = self._unit_input(
            page,
            self._project_settings.get("dimension_line_extension_mm", 3.0),
            0.0,
            20,
            decimals=1,
        )
        self.dimension_extension_overrun_box, self.dimension_extension_overrun_spin = self._unit_input(
            page,
            self._project_settings.get("dimension_extension_overrun_mm", 3.0),
            0.0,
            20,
            decimals=1,
        )
        self.dimension_text_position_combo = SelectorComboBox(page)
        self.dimension_text_position_combo.setObjectName("dimensionSettingSelector")
        self.dimension_text_position_combo.addItem("Centro", "centro")
        self.dimension_text_position_combo.addItem("Superior", "superior")
        self.dimension_text_position_combo.addItem("Inferior", "inferior")
        position_index = self.dimension_text_position_combo.findData(
            self._project_settings.get("dimension_text_position", "superior")
        )
        self.dimension_text_position_combo.setCurrentIndex(max(0, position_index))
        self.dimension_unit_combo = SelectorComboBox(page)
        self.dimension_unit_combo.setObjectName("dimensionSettingSelector")
        for label, unit in (("Metros", "m"), ("Centímetros", "cm"),
                            ("Decímetros", "dm"), ("Milímetros", "mm")):
            self.dimension_unit_combo.addItem(label, unit)
        unit_index = self.dimension_unit_combo.findData(
            self._project_settings.get("dimension_unit", "cm")
        )
        self.dimension_unit_combo.setCurrentIndex(max(0, unit_index))
        self.dimension_decimal_places_spin = QSpinBox(page)
        self.dimension_decimal_places_spin.setRange(0, 8)
        self.dimension_decimal_places_spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        try:
            decimal_places = int(self._project_settings.get("dimension_decimal_places", 0))
        except (TypeError, ValueError):
            decimal_places = 0
        self.dimension_decimal_places_spin.setValue(max(0, min(8, decimal_places)))
        self.dimension_decimal_places_spin.setToolTip("Casas decimais exibidas no valor da cota")
        form.addRow("Altura do valor da cota", self.dimension_text_height_box)
        form.addRow("Altura do terminador", self.dimension_terminator_height_box)
        form.addRow("Distância da linha de extensão", self.dimension_extension_gap_box)
        form.addRow("Comprimento excedente na linha de cota", self.dimension_line_extension_box)
        form.addRow("Comprimento excedente na linha de extensão", self.dimension_extension_overrun_box)
        form.addRow("Posição do valor da cota", self.dimension_text_position_combo)
        form.addRow("Unidade do valor da cota", self.dimension_unit_combo)
        form.addRow("Unidades decimais da cota", self.dimension_decimal_places_spin)
        self._special_dimension_inputs = {}
        for kind, title in (("angular", "Cota angular — graus"), ("level", "Cota de nível — metros")):
            subtitle = QLabel(title)
            subtitle.setObjectName("propertySection")
            form.addRow(subtitle)
            prefix = kind+"_dimension_"
            fields = [("text_height_mm", "Altura do texto", "mm", .5, 30.),
                      ("terminator_height_mm", "Altura da seta", "mm", .5, 15.),
                      ("min_radius_mm", "Raio mínimo do arco", "mm", 1., 200.)] if kind == "angular" else [
                      ("text_height_mm", "Altura do texto", "mm", .5, 30.),
                      ("symbol_height_mm", "Altura do símbolo", "mm", .5, 30.),
                      ("line_length_mm", "Comprimento mínimo da chamada", "mm", 3., 200.),
                      ("reference_m", "Elevação de referência (zero)", "m", -1e6, 1e6)]
            for suffix, label, unit, minimum, maximum in fields:
                key = prefix+suffix
                box, spin = self._unit_input(page, self._project_settings.get(key, SPECIAL_DIMENSION_DEFAULTS[key]), minimum, maximum, decimals=3 if suffix == "reference_m" else 1, unit=unit)
                if suffix == "reference_m":
                    spin.setDecimals(3)
                    spin.setValue(float(self._project_settings.get(key, 0.)))
                self._special_dimension_inputs[key] = spin
                form.addRow(label, box)
            key = prefix+"decimal_places"
            spin = QSpinBox(page); spin.setRange(0, 8)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setValue(int(self._project_settings.get(key, SPECIAL_DIMENSION_DEFAULTS[key])))
            self._special_dimension_inputs[key] = spin
            form.addRow("Casas decimais", spin)
            for suffix, label in (("text_color", "Cor do texto"), ("line_color", "Cor das linhas e símbolos")):
                key = prefix+suffix
                self._dimension_color_values[key] = self._project_settings.get(key, SPECIAL_DIMENSION_DEFAULTS[key])
                button = QPushButton(page)
                button.setFixedSize(64, 30)
                button.clicked.connect(lambda _checked=False, color_key=key: self._choose_dimension_color(color_key))
                self._dimension_color_buttons[key] = button
                self._set_dimension_color_button(key)
                form.addRow(label, button)
        layout.addLayout(form)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _set_dimension_color_button(self, key: str) -> None:
        color = self._dimension_color_values[key]
        button = self._dimension_color_buttons[key]
        button.setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
            "QToolButton:hover { border: 2px solid #0969da; }"
        )

    def _choose_dimension_color(self, key: str) -> None:
        picker = _DimensionColorDialog(
            self._dimension_color_values[key], self._dimension_custom_colors, self,
        )
        if picker.exec() == QDialog.DialogCode.Accepted:
            selected = QColor(picker.selected_color)
            if selected.isValid():
                self._dimension_color_values[key] = selected.name(QColor.NameFormat.HexRgb)
                self._dimension_custom_colors = list(picker.custom_colors)
                self._set_dimension_color_button(key)

    def _build_detail_identifier_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Detalhe")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Defina a aparência dos identificadores de detalhe em todas as folhas do projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        defaults = {
            "detail_identifier_circle_color": "#ff0000",
            "detail_identifier_leader_color": "#ff0000",
            "detail_identifier_text_color": "#000000",
        }
        self._detail_identifier_color_values = {}
        for key, default in defaults.items():
            color = QColor(str(self._project_settings.get(key, default)))
            self._detail_identifier_color_values[key] = (
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else default
            )
        self._detail_identifier_custom_colors = []
        for value in self._project_settings.get("detail_identifier_custom_colors", ()):
            color = QColor(str(value)) if value else QColor()
            self._detail_identifier_custom_colors.append(
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else None
            )
        self._detail_identifier_custom_colors = self._detail_identifier_custom_colors[
            :_DimensionColorDialog.CUSTOM_SLOT_COUNT
        ]
        self._detail_identifier_custom_colors.extend(
            [None] * (_DimensionColorDialog.CUSTOM_SLOT_COUNT - len(self._detail_identifier_custom_colors))
        )
        self._detail_identifier_color_buttons = {}
        form = QFormLayout()
        for key, label in (
            ("detail_identifier_circle_color", "Cor do círculo de detalhe"),
            ("detail_identifier_leader_color", "Cor da linha de chamada"),
            ("detail_identifier_text_color", "Cor do texto"),
        ):
            button = QToolButton(page)
            button.setFixedSize(34, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, color_key=key: self._choose_detail_identifier_color(color_key)
            )
            self._detail_identifier_color_buttons[key] = button
            self._set_detail_identifier_color_button(key)
            form.addRow(label, button)

        self.detail_identifier_leader_length_box, self.detail_identifier_leader_length_spin = self._unit_input(
            page,
            self._project_settings.get("detail_identifier_leader_length_mm", 5.0),
            0.0,
            1000.0,
            decimals=1,
        )
        self.detail_identifier_text_height_box, self.detail_identifier_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("detail_identifier_text_height_mm", 3.0),
            0.5,
            100.0,
            decimals=1,
        )
        form.addRow("Comprimento da linha de chamada", self.detail_identifier_leader_length_box)
        form.addRow("Altura do texto", self.detail_identifier_text_height_box)
        layout.addLayout(form)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _set_detail_identifier_color_button(self, key: str) -> None:
        color = self._detail_identifier_color_values[key]
        button = self._detail_identifier_color_buttons[key]
        button.setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
            "QToolButton:hover { border: 2px solid #0969da; }"
        )

    def _choose_detail_identifier_color(self, key: str) -> None:
        picker = _DimensionColorDialog(
            self._detail_identifier_color_values[key], self._detail_identifier_custom_colors, self,
        )
        if picker.exec() == QDialog.DialogCode.Accepted:
            selected = QColor(picker.selected_color)
            if selected.isValid():
                self._detail_identifier_color_values[key] = selected.name(QColor.NameFormat.HexRgb)
                self._detail_identifier_custom_colors = list(picker.custom_colors)
                self._set_detail_identifier_color_button(key)

    def _build_section_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Corte")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Defina a aparência dos identificadores de corte em todas as folhas do projeto.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        defaults = {"section_line_color": "#ff0000", "section_text_color": "#000000"}
        self._section_color_values = {}
        for key, default in defaults.items():
            color = QColor(str(self._project_settings.get(key, default)))
            self._section_color_values[key] = color.name(QColor.NameFormat.HexRgb) if color.isValid() else default
        self._section_custom_colors = []
        for value in self._project_settings.get("section_custom_colors", ()):
            color = QColor(str(value)) if value else QColor()
            self._section_custom_colors.append(color.name(QColor.NameFormat.HexRgb) if color.isValid() else None)
        self._section_custom_colors = self._section_custom_colors[:_DimensionColorDialog.CUSTOM_SLOT_COUNT]
        self._section_custom_colors.extend([None] * (_DimensionColorDialog.CUSTOM_SLOT_COUNT - len(self._section_custom_colors)))
        self._section_color_buttons = {}
        form = QFormLayout()
        for key, label in (("section_line_color", "Cor das linhas"), ("section_text_color", "Cor do texto")):
            button = QToolButton(page)
            button.setFixedSize(34, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _checked=False, color_key=key: self._choose_section_color(color_key))
            self._section_color_buttons[key] = button
            self._set_section_color_button(key)
            form.addRow(label, button)
        self.section_text_height_box, self.section_text_height_spin = self._unit_input(
            page, self._project_settings.get("section_text_height_mm", 3.0), 0.5, 100.0, decimals=1,
        )
        form.addRow("Altura do texto", self.section_text_height_box)
        layout.addLayout(form)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _set_section_color_button(self, key: str) -> None:
        color = self._section_color_values[key]
        self._section_color_buttons[key].setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
            "QToolButton:hover { border: 2px solid #0969da; }"
        )

    def _choose_section_color(self, key: str) -> None:
        picker = _DimensionColorDialog(self._section_color_values[key], self._section_custom_colors, self)
        if picker.exec() == QDialog.DialogCode.Accepted:
            selected = QColor(picker.selected_color)
            if selected.isValid():
                self._section_color_values[key] = selected.name(QColor.NameFormat.HexRgb)
                self._section_custom_colors = list(picker.custom_colors)
                self._set_section_color_button(key)

    def _build_elevation_identifier_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Elevação")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Defina a aparência e o snap angular dos identificadores de elevação.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        defaults = {
            "elevation_identifier_symbol_color": "#ff0000",
            "elevation_identifier_text_color": "#000000",
        }
        self._elevation_identifier_color_values = {}
        for key, default in defaults.items():
            color = QColor(str(self._project_settings.get(key, default)))
            self._elevation_identifier_color_values[key] = (
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else default
            )
        self._elevation_identifier_custom_colors = []
        for value in self._project_settings.get("elevation_identifier_custom_colors", ()):
            color = QColor(str(value)) if value else QColor()
            self._elevation_identifier_custom_colors.append(
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else None
            )
        self._elevation_identifier_custom_colors = self._elevation_identifier_custom_colors[
            :_DimensionColorDialog.CUSTOM_SLOT_COUNT
        ]
        self._elevation_identifier_custom_colors.extend(
            [None] * (_DimensionColorDialog.CUSTOM_SLOT_COUNT - len(self._elevation_identifier_custom_colors))
        )
        self._elevation_identifier_color_buttons = {}
        form = QFormLayout()
        for key, label in (
            ("elevation_identifier_symbol_color", "Cor do símbolo"),
            ("elevation_identifier_text_color", "Cor do texto"),
        ):
            button = QToolButton(page)
            button.setFixedSize(34, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, color_key=key: self._choose_elevation_identifier_color(color_key)
            )
            self._elevation_identifier_color_buttons[key] = button
            self._set_elevation_identifier_color_button(key)
            form.addRow(label, button)

        self.elevation_identifier_text_height_box, self.elevation_identifier_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("elevation_identifier_text_height_mm", 3.0),
            0.5,
            100.0,
            decimals=1,
        )
        self.elevation_identifier_direction_snap_spin = QDoubleSpinBox(page)
        self.elevation_identifier_direction_snap_spin.setRange(1.0, 180.0)
        self.elevation_identifier_direction_snap_spin.setDecimals(0)
        self.elevation_identifier_direction_snap_spin.setButtonSymbols(
            QAbstractSpinBox.ButtonSymbols.NoButtons
        )
        self.elevation_identifier_direction_snap_spin.setKeyboardTracking(False)
        self.elevation_identifier_direction_snap_spin.setSuffix("°")
        try:
            direction_snap = float(self._project_settings.get(
                "elevation_identifier_direction_snap_degrees", 45.0,
            ))
        except (TypeError, ValueError):
            direction_snap = 45.0
        self.elevation_identifier_direction_snap_spin.setValue(
            max(1.0, min(180.0, direction_snap))
        )
        form.addRow("Altura do texto", self.elevation_identifier_text_height_box)
        form.addRow("Snap da direção", self.elevation_identifier_direction_snap_spin)
        layout.addLayout(form)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _set_elevation_identifier_color_button(self, key: str) -> None:
        color = self._elevation_identifier_color_values[key]
        button = self._elevation_identifier_color_buttons[key]
        button.setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
            "QToolButton:hover { border: 2px solid #0969da; }"
        )

    def _choose_elevation_identifier_color(self, key: str) -> None:
        picker = _DimensionColorDialog(
            self._elevation_identifier_color_values[key],
            self._elevation_identifier_custom_colors,
            self,
        )
        if picker.exec() == QDialog.DialogCode.Accepted:
            selected = QColor(picker.selected_color)
            if selected.isValid():
                self._elevation_identifier_color_values[key] = selected.name(QColor.NameFormat.HexRgb)
                self._elevation_identifier_custom_colors = list(picker.custom_colors)
                self._set_elevation_identifier_color_button(key)

    def _build_weld_settings(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(10)
        heading = QLabel("Solda")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("Defina a aparência das marcas de solda em todas as folhas.")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        defaults = {
            "weld_symbol_color": "#000000",
            "weld_line_color": "#ff0000",
            "weld_text_color": "#000000",
        }
        self._weld_color_values = {}
        for key, default in defaults.items():
            color = QColor(str(self._project_settings.get(key, default)))
            self._weld_color_values[key] = (
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else default
            )
        self._weld_custom_colors = []
        for value in self._project_settings.get("weld_custom_colors", ()):
            color = QColor(str(value)) if value else QColor()
            self._weld_custom_colors.append(
                color.name(QColor.NameFormat.HexRgb) if color.isValid() else None
            )
        self._weld_custom_colors = self._weld_custom_colors[
            :_DimensionColorDialog.CUSTOM_SLOT_COUNT
        ]
        self._weld_custom_colors.extend(
            [None] * (_DimensionColorDialog.CUSTOM_SLOT_COUNT - len(self._weld_custom_colors))
        )
        self._weld_color_buttons = {}
        form = QFormLayout()
        for key, label in (
            ("weld_line_color", "Cor da linha"),
            ("weld_symbol_color", "Cor dos símbolos"),
            ("weld_text_color", "Cor do texto"),
        ):
            button = QToolButton(page)
            button.setFixedSize(34, 34)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.clicked.connect(
                lambda _checked=False, color_key=key: self._choose_weld_color(color_key)
            )
            self._weld_color_buttons[key] = button
            self._set_weld_color_button(key)
            form.addRow(label, button)

        self.weld_text_height_box, self.weld_text_height_spin = self._unit_input(
            page,
            self._project_settings.get("weld_text_height_mm", 3.0),
            0.5,
            100.0,
            decimals=1,
        )
        form.addRow("Altura do texto", self.weld_text_height_box)
        layout.addLayout(form)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _set_weld_color_button(self, key: str) -> None:
        color = self._weld_color_values[key]
        button = self._weld_color_buttons[key]
        button.setStyleSheet(
            f"QToolButton {{ background: {color}; border: 1px solid #8c959f; border-radius: 5px; }}"
            "QToolButton:hover { border: 2px solid #0969da; }"
        )

    def _choose_weld_color(self, key: str) -> None:
        picker = _DimensionColorDialog(
            self._weld_color_values[key],
            self._weld_custom_colors,
            self,
        )
        if picker.exec() == QDialog.DialogCode.Accepted:
            selected = QColor(picker.selected_color)
            if selected.isValid():
                self._weld_color_values[key] = selected.name(QColor.NameFormat.HexRgb)
                self._weld_custom_colors = list(picker.custom_colors)
                self._set_weld_color_button(key)

    def _save(self) -> None:
        if self._active_sheet_label:
            self._sheet_settings_by_name[self._active_sheet_label] = self._collect_sheet_settings()
        self.result_sheet_settings = self._sheet_settings_by_name
        self._project_settings.update({
            "preliminary_dimensions": self.preliminary_dimensions_check.isChecked(),
            "preliminary_element_identifiers": self.preliminary_element_identifiers_check.isChecked(),
            "preliminary_weld_marks": self.preliminary_weld_marks_check.isChecked(),
            **{f"preliminary_{kind}": checkbox.isChecked()
               for kind, checkbox in self.preliminary_table_checks.items()},
            "client": self.client_edit.text().strip(),
            "work": self.work_edit.text().strip(),
            "address": self.address_edit.text().strip(),
            "responsible": self.responsible_edit.text().strip(),
            "crea": self.crea_edit.text().strip(),
            "crea_state": self.crea_state_selector.currentText(),
            "title_block_property_text_height_mm": self.property_text_height_spin.value(),
            "title_block_value_text_height_mm": self.value_text_height_spin.value(),
            "view_name_text_height_mm": self.view_name_text_height_spin.value(),
            "view_scale_text_height_mm": self.view_scale_text_height_spin.value(),
            "view_element_text_height_mm": self.view_element_text_height_spin.value(),
            "view_section_text_height_mm": self.view_section_text_height_spin.value(),
            "dimension_text_height_mm": self.dimension_text_height_spin.value(),
            **{key: spin.value() for key, spin in self._special_dimension_inputs.items()},
            **self._dimension_color_values,
            "dimension_custom_colors": list(self._dimension_custom_colors),
            "dimension_terminator_height_mm": self.dimension_terminator_height_spin.value(),
            "dimension_unit": self.dimension_unit_combo.currentData(),
            "dimension_decimal_places": self.dimension_decimal_places_spin.value(),
            "dimension_extension_gap_mm": self.dimension_extension_gap_spin.value(),
            "dimension_line_extension_mm": self.dimension_line_extension_spin.value(),
            "dimension_extension_overrun_mm": self.dimension_extension_overrun_spin.value(),
            "dimension_text_position": self.dimension_text_position_combo.currentData(),
            **self._detail_identifier_color_values,
            "detail_identifier_custom_colors": list(self._detail_identifier_custom_colors),
            "detail_identifier_leader_length_mm": self.detail_identifier_leader_length_spin.value(),
            "detail_identifier_text_height_mm": self.detail_identifier_text_height_spin.value(),
            **self._section_color_values,
            "section_custom_colors": list(self._section_custom_colors),
            "section_text_height_mm": self.section_text_height_spin.value(),
            **self._weld_color_values,
            "weld_custom_colors": list(self._weld_custom_colors),
            "weld_text_height_mm": self.weld_text_height_spin.value(),
            **self._elevation_identifier_color_values,
            "elevation_identifier_custom_colors": list(self._elevation_identifier_custom_colors),
            "elevation_identifier_text_height_mm": self.elevation_identifier_text_height_spin.value(),
            "elevation_identifier_direction_snap_degrees": (
                self.elevation_identifier_direction_snap_spin.value()
            ),
        })
        self.result_settings = self._sheet_settings_by_name.get(self._active_sheet_label, {})
        self.result_project_settings = self._project_settings
        self.accept()


class RemoveProjectSheetDialog(QDialog):
    """Standard confirmation modal for deleting a project sheet."""

    def __init__(self, sheet_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Remover folha")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setFixedSize(390, 160)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; }"
            "QLabel { color: #57606a; }"
            "QLabel#dialogTitle { color: #24292f; font-size: 14px; font-weight: 600; }"
            "QPushButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de; "
            "border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton:hover { background: #eaeef2; }"
            "QPushButton#removeSheetButton { border: 0; background: #0969da; color: #ffffff; "
            "font-weight: 600; }"
            "QPushButton#removeSheetButton:hover { background: #0550ae; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        title = QLabel("Remover folha")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        message = QLabel(f"Deseja remover a folha ‘{sheet_name}’?")
        message.setWordWrap(True)
        layout.addWidget(message)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel_button = QPushButton("Cancelar")
        cancel_button.setIcon(QIcon())
        cancel_button.clicked.connect(self.reject)
        remove_button = QPushButton("Remover")
        remove_button.setObjectName("removeSheetButton")
        remove_button.setIcon(QIcon())
        remove_button.clicked.connect(self.accept)
        buttons.addWidget(cancel_button)
        buttons.addWidget(remove_button)
        layout.addLayout(buttons)


class ActionGroupDialog(QDialog):
    """Cadastro dos grupos e das siglas usadas nas combinações."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        self.action_service = parent.action_service
        self._editing_name: str | None = None
        self._current_group_name: str | None = None
        self._loading_actions = False
        self.setWindowTitle("Grupo de ações")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(780, 540)
        self.setStyleSheet(
            "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
            "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
            "QLabel#sectionLabel { color: #57606a; font-size: 12px; font-weight: 600; }"
            "QListWidget { background: #f6f8fa; border: 0; padding: 8px; }"
            "QListWidget::item { padding: 9px 10px; border-radius: 6px; color: #57606a; }"
            "QListWidget::item:selected { background: #d0d7de; color: #24292f; }"
            "QLineEdit, QComboBox { min-height: 34px; border: 1px solid #d0d7de;"
            " border-radius: 6px; padding: 2px 9px; background: #ffffff; color: #24292f; }"
            "QComboBox::drop-down { width: 0px; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
            "QFrame#actionTableFrame { background: #ffffff; border: 0; }"
            "QTableWidget#actionTable { padding: 0; border-left: 1px solid #d0d7de; border-right: 1px solid #d0d7de;"
            " border-bottom: 1px solid #d0d7de; border-top: 0; border-top-left-radius: 0; border-top-right-radius: 0;"
            " border-bottom-left-radius: 6px;"
            " border-bottom-right-radius: 6px; gridline-color: #eaeef2; }"
            "QFrame#actionTableHeader { background: #f6f8fa; border-left: 1px solid #d0d7de;"
            " border-right: 1px solid #d0d7de; border-top: 1px solid #d0d7de; border-bottom: 0;"
            " border-top-left-radius: 6px; border-top-right-radius: 6px; }"
            "QLabel#actionTableHeaderLabel { background: transparent; padding: 7px 9px; color: #57606a; font-weight: 600; }"
            "QLabel#actionTableHeaderSigla { background: transparent; border-left: 1px solid #d0d7de;"
            " padding: 7px 9px; color: #57606a; font-weight: 600; }"
            "QTableWidget#actionTable::item { background: #ffffff; padding: 4px 8px; }"
            "QTableWidget#actionTable::item:selected { background: #ffffff; color: #24292f; }"
            "QTableWidget#actionTable::item:selected:active { background: #ffffff; color: #24292f; }"
            "QTableWidget#actionTable::item:selected:!active { background: #ffffff; color: #24292f; }"
            "QTableWidget#actionTable QLineEdit { min-height: 0px; border: 0; border-radius: 0;"
            " padding: 0 8px; background: #ffffff; color: #24292f; }"
            "QHeaderView { background: #f6f8fa; }"
            "QHeaderView::section { background: #f6f8fa; border-left: 1px solid #d0d7de;"
            " border-right: 1px solid #d0d7de; border-top: 1px solid #d0d7de; border-bottom: 0;"
            " padding: 7px 9px; color: #57606a; font-weight: 600; }"
            "QTableWidget QHeaderView::section:first { border-top-left-radius: 6px; }"
            "QTableWidget QHeaderView::section:last { border-top-right-radius: 6px; }"
            "QPushButton#primaryButton { min-height: 34px; padding: 4px 16px; border: 0;"
            " border-radius: 7px; background: #0969da; color: #ffffff; font-weight: 700; }"
            "QPushButton#primaryButton:hover { background: #0550ae; }"
            "QPushButton#secondaryButton, QPushButton#closeProperties { min-height: 34px; padding: 4px 14px;"
            " border: 1px solid #d0d7de; border-radius: 7px; background: #f6f8fa; color: #24292f; }"
            "QPushButton#secondaryButton:hover, QPushButton#closeProperties:hover { background: #eaeef2; }"
            "QPushButton#secondaryButton:disabled { background: #f6f8fa; color: #afb8c1; }"
            "QToolButton#groupActionButton { border: 1px solid #d0d7de; border-radius: 6px;"
            " background: #ffffff; padding: 4px; color: #24292f; }"
            "QToolButton#groupActionButton:hover { background: #eaeef2; }"
            "QToolButton#groupActionButton:disabled { background: #f6f8fa; color: #afb8c1; }"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Grupo de ações")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(8)
        right = QVBoxLayout()
        right.setSpacing(8)
        template_row = QHBoxLayout()
        template_row.addWidget(QLabel("Grupo"))
        self.template_combo = ProfileComboBox()
        template_row.addWidget(self.template_combo, 1)
        new_button = QToolButton()
        new_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "plus.svg")))
        new_button.setIconSize(QSize(24, 24))
        new_button.setFixedSize(36, 36)
        new_button.setToolTip("Novo grupo")
        new_button.setAccessibleName("Novo grupo")
        new_button.setObjectName("groupActionButton")
        new_button.clicked.connect(self._new_group)
        template_row.addWidget(new_button)
        icons_path = Path(__file__).parents[1] / "resources" / "icons"

        def group_icon(name: str) -> QIcon:
            icon = QIcon()
            icon.addFile(str(icons_path / f"{name}.svg"), QSize(24, 24), QIcon.Mode.Normal)
            icon.addFile(str(icons_path / f"{name}-disabled.svg"), QSize(24, 24), QIcon.Mode.Disabled)
            return icon

        self.edit_group_button = QToolButton()
        self.edit_group_button.setIcon(group_icon("pencil"))
        self.edit_group_button.setIconSize(QSize(24, 24))
        self.edit_group_button.setFixedSize(36, 36)
        self.edit_group_button.setToolTip("Renomear grupo")
        self.edit_group_button.setAccessibleName("Renomear grupo")
        self.edit_group_button.setObjectName("groupActionButton")
        self.edit_group_button.clicked.connect(self._rename_group)
        template_row.addWidget(self.edit_group_button)
        self.remove_group_button = QToolButton()
        self.remove_group_button.setIcon(group_icon("x"))
        self.remove_group_button.setIconSize(QSize(24, 24))
        self.remove_group_button.setFixedSize(36, 36)
        self.remove_group_button.setToolTip("Remover grupo")
        self.remove_group_button.setAccessibleName("Remover grupo")
        self.remove_group_button.setObjectName("groupActionButton")
        self.remove_group_button.clicked.connect(self._remove_group)
        template_row.addWidget(self.remove_group_button)
        self.template_combo.currentIndexChanged.connect(self._select_group)
        right.addLayout(template_row)

        actions_label = QLabel("Ações do grupo")
        actions_label.setObjectName("sectionLabel")
        right.addWidget(actions_label)
        self.actions_table = QTableWidget(0, 2)
        self.actions_table.setObjectName("actionTable")
        self.actions_table.setHorizontalHeaderLabels(("Nome da ação", "Sigla"))
        self.actions_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.actions_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.actions_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.actions_table.setAlternatingRowColors(False)
        self.actions_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.actions_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.actions_table.horizontalHeader().setVisible(False)
        self.actions_table.verticalHeader().setVisible(False)
        self.actions_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.actions_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.actions_table.setColumnWidth(1, 110)
        table_palette = self.actions_table.palette()
        table_palette.setColor(QPalette.ColorRole.Highlight, QColor("#ffffff"))
        table_palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#24292f"))
        self.actions_table.setPalette(table_palette)
        self.actions_table.itemChanged.connect(lambda _item: self._persist_current_group())
        action_table_frame = QFrame()
        action_table_frame.setObjectName("actionTableFrame")
        action_table_layout = QVBoxLayout(action_table_frame)
        action_table_layout.setContentsMargins(1, 1, 1, 1)
        action_table_layout.setSpacing(0)
        action_header = QFrame()
        action_header.setObjectName("actionTableHeader")
        action_header_layout = QHBoxLayout(action_header)
        action_header_layout.setContentsMargins(0, 0, 0, 0)
        action_header_layout.setSpacing(0)
        action_name_header = QLabel("Nome da ação")
        action_name_header.setObjectName("actionTableHeaderLabel")
        action_sigla_header = QLabel("Sigla")
        action_sigla_header.setObjectName("actionTableHeaderSigla")
        action_sigla_header.setFixedWidth(110)
        action_header_layout.addWidget(action_name_header, 1)
        action_header_layout.addWidget(action_sigla_header)
        action_header_layout.addSpacing(self.actions_table.verticalScrollBar().sizeHint().width())
        action_table_layout.addWidget(action_header)
        action_table_layout.addWidget(self.actions_table)
        right.addWidget(action_table_frame, 1)

        table_buttons = QHBoxLayout()
        table_buttons.setContentsMargins(0, 0, 0, 0)
        table_buttons.setSpacing(8)
        self.add_action_button = QPushButton("Adicionar ação")
        self.add_action_button.setObjectName("secondaryButton")
        self.add_action_button.clicked.connect(self._add_action_row)
        self.remove_action_button = QPushButton("Remover ação")
        self.remove_action_button.setObjectName("secondaryButton")
        self.remove_action_button.clicked.connect(self._remove_action_rows)
        table_buttons.addWidget(self.add_action_button)
        table_buttons.addWidget(self.remove_action_button)
        table_buttons.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(self._close_and_save)
        table_buttons.addWidget(close_button)
        right.addLayout(table_buttons)
        content.addLayout(right, 1)
        outer.addLayout(content, 1)

        self._refresh_group_selector(self.window.model.selected_action_group)
        if self.template_combo.currentIndex() < 0:
            self.template_combo.setCurrentIndex(0)
        self._select_group()

    def _refresh_group_selector(self, select_name: str | None = None) -> None:
        self.template_combo.blockSignals(True)
        self.template_combo.clear()
        added_names = set()
        for name in ACTION_GROUP_TEMPLATES:
            alias = self.window.model.action_group_aliases.get(name)
            if alias and alias in self.window.model.action_groups:
                self.template_combo.addItem(alias, ("saved", alias))
                added_names.add(alias)
            else:
                self.template_combo.addItem(name, ("template", name))
                added_names.add(name)
        for name in self.window.model.action_groups:
            if name not in added_names:
                self.template_combo.addItem(name, ("saved", name))
        self.template_combo.blockSignals(False)
        if select_name:
            index = self.template_combo.findText(select_name, Qt.MatchFlag.MatchExactly)
            if index >= 0:
                self.template_combo.setCurrentIndex(index)
        self._update_remove_button()

    def _rename_group(self) -> None:
        index = self.template_combo.currentIndex()
        if index < 0:
            return
        kind, name = self.template_combo.currentData() or ("", "")
        if not name or name in PROTECTED_ACTION_GROUP_NAMES:
            return
        template_source = next(
            (template for template, group in self.window.model.action_group_aliases.items() if group == name),
            None,
        )
        if template_source is None and name in ACTION_GROUP_TEMPLATES:
            template_source = name
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Renomear grupo")
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setLabelText("Novo nome do grupo:")
        dialog.setOkButtonText("Renomear")
        dialog.setCancelButtonText("Cancelar")
        dialog.setStyleSheet("QInputDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
                             "QLabel { color: #57606a; }"
                             "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; padding: 2px 9px; background: #ffffff; }"
                             "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; background: #f6f8fa; color: #57606a; }"
                             "QPushButton:hover { background: #eaeef2; }")
        for dialog_button in dialog.findChildren(QPushButton):
            dialog_button.setIcon(QIcon())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_name = dialog.textValue().strip()
        if not new_name or new_name == name:
            return
        if new_name in self.window.model.action_groups or new_name in ACTION_GROUP_TEMPLATES:
            QMessageBox.warning(self, "Renomear grupo", f"Já existe um grupo chamado '{new_name}'.")
            return
        template_actions = None
        if name in ACTION_GROUP_TEMPLATES and name not in self.window.model.action_groups:
            template_actions = ACTION_GROUP_TEMPLATES[name].actions
        if name in self.window.model.action_groups:
            group = self.window.model.action_groups[name]
            self.action_service.update_action_group(name, ActionGroup(new_name, group.actions))
            kind = "saved"
        elif template_actions is not None:
            self.action_service.add_action_group(ActionGroup(new_name, template_actions))
            kind = "saved"
        if template_source is not None:
            self.action_service.set_action_group_alias(template_source, new_name)
        self.template_combo.setItemText(index, new_name)
        self.template_combo.setItemData(index, (kind, new_name))
        self._current_group_name = new_name
        self._editing_name = new_name if kind == "saved" else None
        self.action_service.select_action_group(new_name)
        self._update_remove_button()

    def _prepare_blank_group(self, name: str | None = None) -> None:
        self._editing_name = None
        self._current_group_name = name
        self._replace_action_rows(())
        self._add_action_row()
        self._update_remove_button()

    def _new_group(self) -> None:
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Adicionar grupo")
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setLabelText("Nome do novo grupo:")
        dialog.setOkButtonText("Adicionar")
        dialog.setCancelButtonText("Cancelar")
        dialog.setStyleSheet("QInputDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
                             "QLabel { color: #57606a; }"
                             "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; padding: 2px 9px; background: #ffffff; }"
                             "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; background: #f6f8fa; color: #57606a; }"
                             "QPushButton:hover { background: #eaeef2; }")
        for dialog_button in dialog.findChildren(QPushButton):
            dialog_button.setIcon(QIcon())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = dialog.textValue().strip()
        if not name:
            return
        if name in self.window.model.action_groups or name in ACTION_GROUP_TEMPLATES:
            QMessageBox.warning(self, "Novo grupo", f"Já existe um grupo chamado '{name}'.")
            return
        self.template_combo.addItem(name, ("new", name))
        self.template_combo.setCurrentIndex(self.template_combo.count() - 1)
        self._prepare_blank_group(name)

    def _confirm_group_removal(self, name: str) -> bool:
        dialog = QDialog(self)
        dialog.setWindowTitle("Remover grupo")
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setMinimumWidth(max(420, min(760, 260 + len(name) * 8)))
        dialog.setStyleSheet("QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
                             "QLabel { color: #57606a; }"
                             "QLabel#groupName { color: #24292f; font-weight: 600; }"
                             "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; background: #f6f8fa; color: #57606a; }"
                             "QPushButton:hover { background: #eaeef2; }")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        message = QLabel("Deseja remover o grupo")
        group_name = QLabel(name)
        group_name.setObjectName("groupName")
        layout.addWidget(message)
        layout.addWidget(group_name)
        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel_button = QPushButton("Cancelar")
        remove_button = QPushButton("Remover")
        cancel_button.clicked.connect(dialog.reject)
        remove_button.clicked.connect(dialog.accept)
        buttons.addWidget(cancel_button)
        buttons.addWidget(remove_button)
        layout.addLayout(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def _remove_group(self) -> None:
        index = self.template_combo.currentIndex()
        if index < 0:
            return
        kind, name = self.template_combo.currentData() or ("", "")
        if name in PROTECTED_ACTION_GROUP_NAMES:
            return
        template_source = next(
            (template for template, group in self.window.model.action_group_aliases.items() if group == name),
            None,
        )
        if not self._confirm_group_removal(name):
            return
        if kind != "new" and name in self.window.model.action_groups:
            self.action_service.remove_action_group(name)
        if template_source is not None:
            self._refresh_group_selector()
            self.template_combo.setCurrentIndex(0)
        else:
            self.template_combo.removeItem(index)
            self.template_combo.setCurrentIndex(min(index, self.template_combo.count() - 1))

    def _load_saved_group(self, name: str) -> None:
        group = self.window.model.action_groups[name]
        self._editing_name = group.name
        self._current_group_name = group.name
        self._replace_action_rows(group.actions)
        self._update_remove_button()

    def _replace_action_rows(self, actions) -> None:
        self._loading_actions = True
        self.actions_table.setRowCount(0)
        for action in actions:
            self._add_action_row(action.name, action.abbreviation)
        self._loading_actions = False

    def _apply_template(self) -> None:
        template = ACTION_GROUP_TEMPLATES.get(self.template_combo.currentText())
        if template is None:
            return
        self._editing_name = None
        self._current_group_name = template.name
        self._replace_action_rows(template.actions)
        self._update_remove_button()

    def _select_group(self, _index: int | None = None) -> None:
        kind, name = self.template_combo.currentData() or ("custom", "")
        if name:
            self.action_service.select_action_group(name)
        if kind == "saved" or name in self.window.model.action_groups:
            self._load_saved_group(name)
        elif kind == "template":
            self._apply_template()
        elif kind == "new":
            self._prepare_blank_group(name)
        else:
            self._prepare_blank_group()

    def _update_remove_button(self) -> None:
        kind, name = self.template_combo.currentData() or ("", "")
        editable = bool(name) and name not in PROTECTED_ACTION_GROUP_NAMES
        self.edit_group_button.setEnabled(editable)
        self.remove_group_button.setEnabled(
            editable
            and (kind in ("saved", "new", "template") or name in self.window.model.action_groups)
        )
        self.add_action_button.setEnabled(editable)
        self.remove_action_button.setEnabled(editable)

    def _add_action_row(self, name: str = "", abbreviation: str = "") -> None:
        if not self._loading_actions:
            _, group_name = self.template_combo.currentData() or ("", "")
            if group_name in PROTECTED_ACTION_GROUP_NAMES:
                return
        row = self.actions_table.rowCount()
        self.actions_table.insertRow(row)
        self.actions_table.setItem(row, 0, QTableWidgetItem(name))
        self.actions_table.setItem(row, 1, QTableWidgetItem(abbreviation))
        self.actions_table.setCurrentCell(row, 0)

    def _remove_action_rows(self) -> None:
        _, group_name = self.template_combo.currentData() or ("", "")
        if group_name in PROTECTED_ACTION_GROUP_NAMES:
            return
        rows = sorted({index.row() for index in self.actions_table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.actions_table.removeRow(row)
        self._persist_current_group()

    def _persist_current_group(self) -> None:
        if self._loading_actions or not self._current_group_name:
            return
        try:
            group = self._group_from_form()
        except ValueError:
            return
        if any(not action.name or not action.abbreviation for action in group.actions):
            return
        try:
            if self._editing_name is None:
                if group.name in self.window.model.action_groups:
                    self.action_service.update_action_group(group.name, group)
                else:
                    self.action_service.add_action_group(group)
                self._editing_name = group.name
            else:
                self.action_service.update_action_group(self._editing_name, group)
        except ValueError:
            return
        self.action_service.select_action_group(group.name)

    def _group_from_form(self) -> ActionGroup:
        actions = []
        for row in range(self.actions_table.rowCount()):
            name_item = self.actions_table.item(row, 0)
            abbreviation_item = self.actions_table.item(row, 1)
            actions.append(ActionDefinition(
                name_item.text().strip() if name_item else "",
                abbreviation_item.text().strip() if abbreviation_item else "",
            ))
        return ActionGroup(self._current_group_name or "", tuple(actions))

    def _normalized_group_from_form(self) -> ActionGroup:
        actions = []
        abbreviations: set[str] = set()
        pending_abbreviations: list[tuple[int, str]] = []
        for row in range(self.actions_table.rowCount()):
            name_item = self.actions_table.item(row, 0)
            abbreviation_item = self.actions_table.item(row, 1)
            name = name_item.text().strip() if name_item else ""
            abbreviation = abbreviation_item.text().strip() if abbreviation_item else ""
            if not name:
                continue
            actions.append(ActionDefinition(name, abbreviation))
            if abbreviation:
                abbreviations.add(abbreviation.casefold())
            else:
                pending_abbreviations.append((len(actions) - 1, name))

        for action_index, name in pending_abbreviations:
            words = [word for word in name.replace("-", " ").split() if word]
            base = "".join(word[0] for word in words).upper() or "A"
            candidate = base
            suffix = 2
            while candidate.casefold() in abbreviations:
                candidate = f"{base}{suffix}"
                suffix += 1
            abbreviations.add(candidate.casefold())
            actions[action_index] = ActionDefinition(name, candidate)
        return ActionGroup(self._current_group_name or "", tuple(actions))

    def _close_and_save(self) -> None:
        try:
            group = self._normalized_group_from_form()
            if self._editing_name is None:
                self.action_service.add_action_group(group)
            else:
                self.action_service.update_action_group(self._editing_name, group)
        except ValueError as error:
            QMessageBox.warning(self, "Grupo de ações", str(error))
            return
        self.accept()


class CombinationsDialog(QDialog):
    """Edição inicial das combinações vinculadas ao grupo de ações ativo."""

    _STYLE = (
        "QDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
        "QFrame#titleBar { background: #e1e4e8; border-bottom: 1px solid #d0d7de; }"
        "QLabel#windowTitle { color: #24292f; font-weight: 600; }"
        "QLabel#sectionLabel { color: #57606a; font-size: 12px; font-weight: 600; }"
        "QLabel#emptyHint { color: #57606a; padding: 16px; }"
        "QListWidget#combinationList { background: #ffffff; border: 1px solid #d0d7de;"
        " border-radius: 6px; padding: 6px; }"
        "QListWidget#combinationList::item { padding: 6px 10px; border-radius: 6px; color: #57606a; }"
        "QListWidget#combinationList::item:selected { background: #f6f8fa; color: #24292f; }"
        "QLabel#combinationName { color: #24292f; }"
        "QLabel#combinationExpression { color: #57606a; font-size: 8pt; }"
        "QLabel#combinationLimitState { min-width: 27px; padding: 3px 4px; border-radius: 5px;"
        " background: #eaeef2; color: #57606a; font-size: 8pt; font-weight: 600; }"
        "QLineEdit#activeGroup { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px;"
        " padding: 2px 9px; background: #ffffff; color: #24292f; }"
        "QTableWidget#combinationTable { border: 1px solid #d0d7de; border-radius: 6px;"
        " gridline-color: #eaeef2; background: #ffffff; }"
        "QHeaderView::section { background: #f6f8fa; border: 0; border-bottom: 1px solid #d0d7de;"
        " padding: 7px 9px; color: #57606a; font-weight: 600; }"
        "QTableWidget#combinationTable::item { padding: 4px 8px; color: #24292f; }"
        "QTableWidget#combinationTable QLineEdit { min-height: 0; border: 0; border-radius: 0;"
        " padding: 0 8px; background: #ffffff; color: #24292f; }"
        "QTableWidget#combinationTable QLineEdit:disabled { background: #ffffff; color: #afb8c1; }"
        "QTableWidget#combinationTable QCheckBox::indicator { width: 18px; height: 18px;"
        " border: 1px solid #d0d7de; border-radius: 5px; background: #ffffff; }"
        "QTableWidget#combinationTable QCheckBox::indicator:hover { border-color: #0969da; }"
        "QTableWidget#combinationTable QCheckBox::indicator:checked {"
        " background: #0969da; border-color: #0969da; }"
        "QLabel#combinationAction { color: #24292f; padding-left: 4px; }"
        "QToolButton#groupActionButton { border: 1px solid #d0d7de; border-radius: 6px;"
        " background: #ffffff; padding: 4px; color: #24292f; }"
        "QToolButton#groupActionButton:hover { background: #eaeef2; }"
        "QToolButton#groupActionButton:disabled { background: #f6f8fa; color: #afb8c1; }"
        "QToolButton#limitStateButton { min-width: 38px; min-height: 30px; padding: 0 7px;"
        " border: 1px solid #d0d7de; border-radius: 6px; background: #ffffff; color: #57606a; }"
        "QToolButton#limitStateButton:checked { background: #eaeef2; color: #24292f; font-weight: 600; }"
        "QToolButton#limitStateButton:disabled { background: #ffffff; color: #afb8c1; }"
        "QPushButton#secondaryButton { min-height: 34px; padding: 4px 14px; border: 1px solid #d0d7de;"
        " border-radius: 7px; background: #f6f8fa; color: #24292f; }"
        "QPushButton#secondaryButton:hover { background: #eaeef2; }"
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.window = parent
        self.action_service = parent.action_service
        self._loading = False
        self.setWindowTitle("Combinações")
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.resize(920, 540)
        self.setStyleSheet(self._STYLE)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        titlebar = QFrame()
        titlebar.setObjectName("titleBar")
        titlebar.setFixedHeight(40)
        titlebar_layout = QHBoxLayout(titlebar)
        titlebar_layout.setContentsMargins(12, 4, 8, 4)
        title = QLabel("Combinações")
        title.setObjectName("windowTitle")
        titlebar_layout.addWidget(title)
        titlebar_layout.addStretch()
        outer.addWidget(titlebar)

        content = QVBoxLayout()
        content.setContentsMargins(16, 14, 16, 16)
        content.setSpacing(12)
        group_row = QHBoxLayout()
        group_row.addWidget(QLabel("Grupo de ações"))
        self.active_group = QLineEdit()
        self.active_group.setObjectName("activeGroup")
        self.active_group.setReadOnly(True)
        group_row.addWidget(self.active_group, 1)
        content.addLayout(group_row)

        body = QHBoxLayout()
        body.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(8)
        combinations_header_widget = QWidget()
        combinations_header_widget.setFixedHeight(36)
        combinations_header = QHBoxLayout(combinations_header_widget)
        combinations_header.setContentsMargins(0, 0, 0, 0)
        combinations_label = QLabel("Combinações")
        combinations_label.setObjectName("sectionLabel")
        combinations_header.addWidget(combinations_label)
        combinations_header.addStretch()
        self._add_icon_button(combinations_header, "plus", "Adicionar combinação", self._add_combination)
        self.edit_button = self._add_icon_button(combinations_header, "pencil", "Renomear combinação", self._rename_combination)
        self.remove_button = self._add_icon_button(combinations_header, "x", "Excluir combinação", self._remove_combination)
        left.addWidget(combinations_header_widget)
        self.combination_list = QListWidget()
        self.combination_list.setObjectName("combinationList")
        self.combination_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.combination_list.currentItemChanged.connect(
            lambda current, _previous: self._load_combination(self._combination_name(current))
        )
        left.addWidget(self.combination_list, 1)
        body.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(8)
        actions_header = QWidget()
        actions_header.setFixedHeight(36)
        actions_header_layout = QHBoxLayout(actions_header)
        actions_header_layout.setContentsMargins(0, 0, 0, 0)
        actions_label = QLabel("Ações do grupo")
        actions_label.setObjectName("sectionLabel")
        actions_header_layout.addWidget(actions_label)
        actions_header_layout.addStretch()
        self.limit_state_group = QButtonGroup(self)
        self.limit_state_buttons: dict[str, QToolButton] = {}
        actions_header_layout.setSpacing(4)
        state_descriptions = {
            "CAR": "Combinação Característica",
            "ELU": "Estado Limite Último",
            "ELS": "Estado Limite de Serviço",
        }
        for state in ("CAR", "ELU", "ELS"):
            button = QToolButton()
            button.setObjectName("limitStateButton")
            button.setText(state)
            button.setCheckable(True)
            button.setFixedSize(38, 30)
            button.setEnabled(False)
            button.setToolTip(state_descriptions[state])
            button.setAccessibleName(state_descriptions[state])
            self.limit_state_group.addButton(button)
            button.toggled.connect(lambda checked, value=state: checked and self._set_limit_state(value))
            self.limit_state_buttons[state] = button
            actions_header_layout.addWidget(button)
        right.addWidget(actions_header)
        self.factors_table = QTableWidget(0, 4)
        self.factors_table.setObjectName("combinationTable")
        self.factors_table.setHorizontalHeaderLabels(("Ação", "γf", "ψ₀", "ψ₁; ψ₂"))
        self.factors_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.factors_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.factors_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.factors_table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.factors_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.factors_table.verticalHeader().setVisible(False)
        self.factors_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in (1, 2, 3):
            self.factors_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.factors_table.setColumnWidth(column, 100)
        right.addWidget(self.factors_table, 1)
        body.addLayout(right, 7)
        content.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        close_button = QPushButton("Fechar")
        close_button.setObjectName("secondaryButton")
        close_button.setAutoDefault(False)
        close_button.setDefault(False)
        close_button.clicked.connect(self.accept)
        footer.addWidget(close_button)
        content.addLayout(footer)
        outer.addLayout(content, 1)

        self._refresh_group()
        self._ensure_default_combinations()
        self._refresh_combinations()

    def _add_icon_button(self, layout, icon_name: str, tooltip: str, callback):
        icons_path = Path(__file__).parents[1] / "resources" / "icons"
        button = QToolButton()
        icon = QIcon()
        icon.addFile(str(icons_path / f"{icon_name}.svg"), QSize(24, 24), QIcon.Mode.Normal)
        disabled_icon = icons_path / f"{icon_name}-disabled.svg"
        if disabled_icon.exists():
            icon.addFile(str(disabled_icon), QSize(24, 24), QIcon.Mode.Disabled)
        button.setIcon(icon)
        button.setIconSize(QSize(20, 20))
        button.setFixedSize(30, 30)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.setObjectName("groupActionButton")
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _refresh_group(self) -> None:
        group = self.action_service.selected_group()
        self._group_actions = group.actions if group is not None else ()
        self._active_group_name = group.name if group is not None else ""
        self.active_group.setText(group.name if group is not None else "Nenhum grupo selecionado")

    def _visible_combinations(self):
        return tuple(
            combination
            for combination in self.window.model.load_combinations.values()
            if combination.action_group in (None, self._active_group_name)
        )

    def _ensure_default_combinations(self) -> None:
        """Cria uma única vez as três combinações usuais do grupo padrão."""
        self.action_service.ensure_default_combinations()

    def _refresh_combinations(self, selected_name: str | None = None) -> None:
        selected_name = selected_name or self._combination_name(self.combination_list.currentItem())
        self.combination_list.blockSignals(True)
        self.combination_list.clear()
        for combination in self._visible_combinations():
            name = combination.name
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.combination_list.addItem(item)
            self._update_combination_item(item, name)
        self.combination_list.blockSignals(False)
        if selected_name:
            for row in range(self.combination_list.count()):
                item = self.combination_list.item(row)
                if self._combination_name(item) == selected_name:
                    self.combination_list.setCurrentItem(item)
                    break
        if self.combination_list.currentRow() < 0 and self.combination_list.count():
            self.combination_list.setCurrentRow(0)
        self._load_combination(self._combination_name(self.combination_list.currentItem()))

    @staticmethod
    def _combination_name(item: QListWidgetItem | None) -> str:
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else ""

    def _combination_expression(self, name: str) -> str:
        combination = self.window.model.load_combinations.get(name)
        if combination is None:
            return ""
        active_actions = set(combination.active_actions) if combination.active_actions is not None else {
            action.abbreviation for action in self._group_actions
        }
        gamma_f = dict(combination.factors)
        psi_0 = dict(combination.factors_2)
        psi_service = dict(combination.factors_3)
        terms = [
            f"{self._format_factor(\
                gamma_f.get(action.abbreviation, 1.0)\
                * psi_0.get(action.abbreviation, 1.0)\
                * psi_service.get(action.abbreviation, 1.0)\
            )}{action.abbreviation}"
            for action in self._group_actions
            if action.abbreviation in active_actions
        ]
        return " + ".join(terms) or "Sem ações selecionadas"

    def _update_combination_item(self, item: QListWidgetItem, name: str) -> None:
        expression = self._combination_expression(name)
        # O conteúdo visual é renderizado pelo widget com duas linhas abaixo.
        # Manter texto no item faria o QListWidget desenhá-lo novamente por
        # baixo desse widget, duplicando nome e expressão.
        item.setText("")
        item.setSizeHint(QSize(0, 52))
        widget = self.combination_list.itemWidget(item)
        if widget is None:
            widget = QWidget()
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout = QHBoxLayout(widget)
            layout.setContentsMargins(0, 5, 0, 5)
            layout.setSpacing(7)
            state_label = QLabel()
            state_label.setObjectName("combinationLimitState")
            state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(state_label, 0, Qt.AlignmentFlag.AlignVCenter)
            text_widget = QWidget()
            text_layout = QVBoxLayout(text_widget)
            text_layout.setContentsMargins(0, 0, 0, 0)
            text_layout.setSpacing(1)
            name_label = QLabel()
            name_label.setObjectName("combinationName")
            expression_label = QLabel()
            expression_label.setObjectName("combinationExpression")
            text_layout.addWidget(name_label)
            text_layout.addWidget(expression_label)
            layout.addWidget(text_widget, 1)
            self.combination_list.setItemWidget(item, widget)
        combination = self.window.model.load_combinations[name]
        widget.findChild(QLabel, "combinationLimitState").setText(combination.limit_state)
        widget.findChild(QLabel, "combinationName").setText(name)
        widget.findChild(QLabel, "combinationExpression").setText(expression)

    def _refresh_current_expression(self) -> None:
        item = self.combination_list.currentItem()
        name = self._combination_name(item)
        if item is not None and name:
            self._update_combination_item(item, name)

    def _add_combination(self) -> None:
        name = self._request_combination_name(
            "Adicionar combinação", "Nome da nova combinação:", "Adicionar",
        )
        if not name:
            return
        if name in self.window.model.load_combinations:
            QMessageBox.warning(self, "Combinações", f"Já existe uma combinação chamada '{name}'.")
            return
        factors = tuple((action.abbreviation, 1.0) for action in self._group_actions)
        active_actions = tuple(action.abbreviation for action in self._group_actions)
        from osa.domain import LoadCombination
        self.action_service.set_combination(LoadCombination(
            name, factors, factors, factors, active_actions, self._active_group_name,
        ))
        self._refresh_combinations(name)

    def _rename_combination(self) -> None:
        current = self.combination_list.currentItem()
        if current is None:
            return
        old_name = self._combination_name(current)
        name = self._request_combination_name(
            "Renomear combinação", "Novo nome da combinação:", "Renomear", old_name,
        )
        if not name or name == old_name:
            return
        if name in self.window.model.load_combinations:
            QMessageBox.warning(self, "Combinações", f"Já existe uma combinação chamada '{name}'.")
            return
        combination = self.window.model.load_combinations.pop(old_name)
        from osa.domain import LoadCombination
        self.action_service.set_combination(LoadCombination(
            name, combination.factors, combination.factors_2, combination.factors_3,
            combination.active_actions, combination.action_group or self._active_group_name, combination.limit_state,
        ))
        self._refresh_combinations(name)

    def _request_combination_name(
        self, title: str, label: str, accept_text: str, initial_value: str = "",
    ) -> str | None:
        """Aplica ao pedido de nome o mesmo padrão dos grupos de ações."""
        dialog = QInputDialog(self)
        dialog.setWindowTitle(title)
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setLabelText(label)
        dialog.setTextValue(initial_value)
        dialog.setOkButtonText(accept_text)
        dialog.setCancelButtonText("Cancelar")
        dialog.setStyleSheet(
            "QInputDialog { background: #ffffff; border: 1px solid #d0d7de; border-radius: 0px; }"
            "QLabel { color: #57606a; }"
            "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px;"
            " padding: 2px 9px; background: #ffffff; }"
            "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px;"
            " background: #f6f8fa; color: #57606a; }"
            "QPushButton:hover { background: #eaeef2; }"
        )
        for button in dialog.findChildren(QPushButton):
            button.setIcon(QIcon())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.textValue().strip()

    def _remove_combination(self) -> None:
        current = self.combination_list.currentItem()
        if current is None:
            return
        self.action_service.remove_combination(self._combination_name(current))
        self._refresh_combinations()

    def _load_combination(self, name: str) -> None:
        self._loading = True
        combination = self.window.model.load_combinations.get(name)
        factors = (dict(combination.factors), dict(combination.factors_2), dict(combination.factors_3)) if combination else ({}, {}, {})
        active_actions = set(combination.active_actions) if combination and combination.active_actions is not None else {
            action.abbreviation for action in self._group_actions
        }
        # A grade pode ser recarregada ao reabrir a janela ou alternar a
        # combinação. Remover os widgets anteriores evita que um editor de
        # fator permaneça associado a uma coluna antiga.
        self.factors_table.clearContents()
        self.factors_table.setRowCount(len(self._group_actions))
        for row, action in enumerate(self._group_actions):
            checkbox = QCheckBox()
            checkbox.setAccessibleName(f"Incluir {action.name}")
            is_active = combination is not None and action.abbreviation in active_actions
            checkbox.setChecked(is_active)
            checkbox.setEnabled(combination is not None)
            action_container = QWidget()
            action_layout = QHBoxLayout(action_container)
            action_layout.setContentsMargins(10, 0, 8, 0)
            action_layout.setSpacing(8)
            action_layout.addWidget(checkbox)
            action_label = QLabel(f"{action.name} ({action.abbreviation})")
            action_label.setObjectName("combinationAction")
            action_layout.addWidget(action_label, 1)
            self.factors_table.setCellWidget(row, 0, action_container)
            for factor_index, values in enumerate(factors):
                field = QLineEdit(self._format_factor(values.get(action.abbreviation, 1.0)) if is_active else "")
                field.setAlignment(Qt.AlignmentFlag.AlignCenter)
                field.setEnabled(is_active)
                field.editingFinished.connect(
                    lambda r=row, index=factor_index, input_field=field: self._save_factor(r, index, input_field)
                )
                self.factors_table.setCellWidget(row, factor_index + 1, field)
            checkbox.toggled.connect(lambda checked, r=row: self._set_action_enabled(r, checked))
        self._loading = False
        has_selection = combination is not None
        self.edit_button.setEnabled(has_selection)
        self.remove_button.setEnabled(has_selection)
        for state, button in self.limit_state_buttons.items():
            button.blockSignals(True)
            button.setChecked(combination is not None and combination.limit_state == state)
            button.setEnabled(has_selection)
            button.blockSignals(False)

    def _set_action_enabled(self, row: int, enabled: bool) -> None:
        if self._loading or self.combination_list.currentItem() is None or row >= len(self._group_actions):
            return
        name = self._combination_name(self.combination_list.currentItem())
        combination = self.window.model.load_combinations[name]
        action = self._group_actions[row]
        selected = set(combination.active_actions) if combination.active_actions is not None else {
            item.abbreviation for item in self._group_actions
        }
        if enabled:
            selected.add(action.abbreviation)
        else:
            selected.discard(action.abbreviation)
        active_actions = tuple(
            item.abbreviation for item in self._group_actions if item.abbreviation in selected
        )
        from osa.domain import LoadCombination
        self.action_service.set_combination(LoadCombination(
            name, combination.factors, combination.factors_2, combination.factors_3,
            active_actions, combination.action_group or self._active_group_name, combination.limit_state,
        ))
        values = (dict(combination.factors), dict(combination.factors_2), dict(combination.factors_3))
        for factor_index, factors_for_column in enumerate(values):
            field = self.factors_table.cellWidget(row, factor_index + 1)
            field.setEnabled(enabled)
            field.setText(self._format_factor(factors_for_column.get(action.abbreviation, 1.0)) if enabled else "")
        self._refresh_current_expression()

    def _set_limit_state(self, state: str) -> None:
        if self._loading or self.combination_list.currentItem() is None:
            return
        name = self._combination_name(self.combination_list.currentItem())
        combination = self.window.model.load_combinations[name]
        if combination.limit_state == state:
            return
        self.action_service.set_combination(LoadCombination(
            name, combination.factors, combination.factors_2, combination.factors_3,
            combination.active_actions, combination.action_group or self._active_group_name, state,
        ))
        self._refresh_current_expression()

    @staticmethod
    def _format_factor(value: float) -> str:
        return f"{value:.2f}".replace(".", ",")

    def _save_factor(self, row: int, factor_index: int, field: QLineEdit) -> None:
        if self._loading or self.combination_list.currentItem() is None or row >= len(self._group_actions):
            return
        try:
            value = float(field.text().strip().replace(",", "."))
        except ValueError:
            self._load_combination(self._combination_name(self.combination_list.currentItem()))
            return
        name = self._combination_name(self.combination_list.currentItem())
        combination = self.window.model.load_combinations[name]
        all_factors = [dict(combination.factors), dict(combination.factors_2), dict(combination.factors_3)]
        all_factors[factor_index][self._group_actions[row].abbreviation] = value
        from osa.domain import LoadCombination
        self.action_service.set_combination(LoadCombination(
            name, *(tuple(values.items()) for values in all_factors),
            combination.active_actions, combination.action_group or self._active_group_name, combination.limit_state,
        ))
        field.setText(self._format_factor(value))
        self._refresh_current_expression()
