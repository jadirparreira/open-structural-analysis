"""Calculator workspace and its dedicated verification toolbar."""

import re
import unicodedata
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPoint, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from osa.sections import section_shape
from osa.verification.elements import verification_elements

from .calculator_design_demands import CalculatorDesignDemands
from .calculator_design_parameters import CalculatorComplementaryParameters, CalculatorMaterial
from .calculator_member_lengths import CalculatorMemberLengths
from .calculator_section_properties import CalculatorSectionProperties
from .common import SECTION_PROFILE_OPTIONS
from .home import ScrollingNameLabel
from .palettes import _register_palette_tooltips
from .selector import SELECTOR_LIST_STYLE, SelectorComboBox
from .window_frame import WindowFrame


class ProfileSectionPreview(QWidget):
    """Draw the selected member's real section without a 3D viewport."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shape = None
        self.setMinimumSize(100, 100)
        self.setAccessibleName("Seção transversal do perfil selecionado")

    def set_member(self, member) -> None:
        self.shape = None
        if member is not None:
            try:
                self.shape = section_shape(
                    member.section, member.geometry_dict(), mirror_z=member.section_mirrored,
                )
            except (KeyError, TypeError, ValueError):
                pass
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.shape is None or not self.shape.loops:
            return
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        for loop in self.shape.loops:
            if not loop:
                continue
            path.moveTo(loop[0][0], -loop[0][1])
            for y, z in loop[1:]:
                path.lineTo(y, -z)
            path.closeSubpath()
        bounds = path.boundingRect()
        if bounds.width() <= 0 or bounds.height() <= 0:
            return
        scale = min((self.width() - 40) / bounds.width(), (self.height() - 32) / bounds.height())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(scale, scale)
        painter.translate(-bounds.center())
        pen = QPen(QColor("#57606a"), 1.3)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(QColor("#d0d7de"))
        painter.drawPath(path)


class _ElementItemDelegate(QStyledItemDelegate):
    """Paint the row background; ScrollingNameLabel alone draws its text."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        option.text = ""


class VerificationCalculator(QWidget):
    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.setObjectName("verificationCalculator")
        self.setAccessibleName("Calculadora de verificações")
        self.setAutoFillBackground(True)
        self.setStyleSheet(
            "QWidget#verificationCalculator { background: #ffffff; }"
            "QFrame#calculatorSidebar, QFrame#calculatorContent { background: #f6f8fa; "
            "border: 1px solid #d0d7de; border-radius: 14px; }"
            "QFrame#calculatorProfile, QFrame#calculatorMembers { background: #ffffff; "
            "border: 1px solid #d0d7de; border-radius: 8px; }"
            "QLabel { background: transparent; border: 0; color: #57606a; }"
            "QLabel#propertyTitle { color: #24292f; font-size: 13px; font-weight: 600; }"
            "QLabel#calculatorElementName { color: #24292f; }"
            "QLineEdit#calculatorSearch { min-height: 0; padding: 5px 8px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #24292f; }"
            "QLineEdit#calculatorSearch:focus { border-color: #0969da; }"
            "QToolButton#calculatorSearchButton { border: 0; border-radius: 6px; background: transparent; }"
            "QToolButton#calculatorSearchButton:hover, QToolButton#calculatorSearchButton:checked "
            "{ background: #eaeef2; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(112, 80, 40, 100)
        layout.setSpacing(18)
        self.sidebar = QFrame(self)
        self.sidebar.setObjectName("calculatorSidebar")
        self.sidebar.setFixedWidth(320)
        self.sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(14, 14, 14, 14)
        sidebar_layout.setSpacing(12)
        self.profile_frame = QFrame(self.sidebar)
        self.profile_frame.setObjectName("calculatorProfile")
        self.profile_frame.setFixedSize(292, 292)
        profile_layout = QVBoxLayout(self.profile_frame)
        profile_layout.setContentsMargins(14, 12, 14, 12)
        profile_layout.setSpacing(6)
        title = QLabel("Seção do perfil")
        title.setObjectName("propertyTitle")
        profile_layout.addWidget(title)
        self.profile_preview = ProfileSectionPreview(self.profile_frame)
        profile_layout.addWidget(self.profile_preview, 1)
        sidebar_layout.addWidget(self.profile_frame)
        self.members_frame = QFrame(self.sidebar)
        self.members_frame.setObjectName("calculatorMembers")
        members_layout = QVBoxLayout(self.members_frame)
        members_layout.setContentsMargins(10, 12, 10, 10)
        members_layout.setSpacing(8)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self._elements_header = header
        title = QLabel("Elementos")
        title.setObjectName("propertyTitle")
        self._elements_title = title
        header.addWidget(title)
        header.addStretch()
        self.search_button = QToolButton(self.members_frame)
        self.search_button.setObjectName("calculatorSearchButton")
        self.search_button.setFixedSize(26, 26)
        self.search_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources/icons/funnel.svg")))
        self.search_button.setIconSize(QSize(18, 18))
        self.search_button.setCheckable(True)
        self.search_button.setToolTip("Buscar elementos")
        self.search_button.setAccessibleName("Buscar elementos")
        self.search_button.toggled.connect(self._toggle_search)
        self.search_input = QLineEdit(self.members_frame)
        self.search_input.setObjectName("calculatorSearch")
        self.search_input.setPlaceholderText("Nome ou identidade da barra")
        self.search_input.setAccessibleName("Buscar por barra ou grupo")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setFixedHeight(26)
        self.search_input.setMinimumWidth(0)
        self.search_input.setMaximumWidth(0)
        self.search_input.hide()
        self.search_input.textChanged.connect(self._filter_elements)
        header.addWidget(self.search_input)
        header.addWidget(self.search_button)
        members_layout.addLayout(header)
        self._search_animation = QVariantAnimation(self)
        self._search_animation.valueChanged.connect(lambda width: self.search_input.setFixedWidth(int(width)))
        self._search_animation.setDuration(160)
        self._search_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._search_animation.finished.connect(self._search_animation_finished)
        self.member_list = QListWidget(self.members_frame)
        self.member_list.setAccessibleName("Barras e grupos de barras do modelo")
        self.member_list.setItemDelegate(_ElementItemDelegate(self.member_list))
        self.member_list.setStyleSheet(SELECTOR_LIST_STYLE.replace("QListView", "QListWidget") +
                                      "QListWidget { border: 0; }")
        self.member_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.member_list.setWordWrap(False)
        self.member_list.setUniformItemSizes(True)
        self.member_list.currentItemChanged.connect(self._selection_changed)
        members_layout.addWidget(self.member_list, 1)
        sidebar_layout.addWidget(self.members_frame, 1)
        layout.addWidget(self.sidebar)
        self.content_frame = QFrame(self)
        self.content_frame.setObjectName("calculatorContent")
        self.content_frame.setAccessibleName("Informações da calculadora")
        outer_content_layout = QVBoxLayout(self.content_frame)
        outer_content_layout.setContentsMargins(14, 14, 14, 14)
        self.content_scroll = QScrollArea(self.content_frame)
        self.content_scroll.setObjectName("calculatorPanelsScroll")
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setStyleSheet(SELECTOR_LIST_STYLE +
            "QScrollArea#calculatorPanelsScroll { border: 0; background: transparent; }")
        panels = QWidget()
        panels.setStyleSheet("background: transparent;")
        self.content_scroll.setWidget(panels)
        outer_content_layout.addWidget(self.content_scroll)
        content_layout = QVBoxLayout(panels)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(14)
        self.section_properties = CalculatorSectionProperties(self.content_frame, model=self.model)
        self.section_properties.section_changed.connect(self._section_selected)
        self.section_properties.profile_changed.connect(self._profile_selected)
        content_layout.addWidget(self.section_properties)
        self.member_lengths = CalculatorMemberLengths(self.model, self.content_frame)
        content_layout.addWidget(self.member_lengths)
        self.complementary_parameters = CalculatorComplementaryParameters(self.model, panels)
        content_layout.addWidget(self.complementary_parameters)
        self.material_properties = CalculatorMaterial(self.model, panels)
        content_layout.addWidget(self.material_properties)
        self.design_demands = CalculatorDesignDemands(self.model, panels)
        content_layout.addWidget(self.design_demands)
        content_layout.addStretch(1)
        layout.addWidget(self.content_frame, 1)

    def refresh(self) -> None:
        current = self.member_list.currentItem()
        current_key = current.data(Qt.ItemDataRole.UserRole) if current else None
        self.member_list.blockSignals(True)
        self.member_list.clear()
        named_keys = {
            f"bar:{name}" for name, label in self.model.verification_element_names.items()
            if label.strip()
        }
        named_keys.update(
            f"group:{'|'.join(group['members'])}" for group in self.model.verification_element_groups
            if str(group.get("name", "")).strip()
        )

        def sort_key(element):
            natural_name = tuple(
                (1, int(part)) if part.isdigit() else (0, part.casefold())
                for part in re.split(r"(\d+)", element.name)
            )
            return element.key not in named_keys, natural_name, element.key

        elements = (
            element for element in verification_elements(self.model)
            if all(self._is_steel_member(self.model.bars[name]) for name in element.member_names)
        )
        for element in sorted(elements, key=sort_key):
            item = QListWidgetItem(element.name)
            item.setData(Qt.ItemDataRole.UserRole, element.key)
            item.setData(Qt.ItemDataRole.UserRole + 1, element.member_names)
            searchable = " ".join((element.name, *element.member_names, *(
                self.model.verification_element_names.get(name, "") for name in element.member_names
            )))
            item.setData(Qt.ItemDataRole.UserRole + 2, self._search_text(searchable))
            item.setSizeHint(QSize(1, 32))
            self.member_list.addItem(item)
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(9, 0, 9, 0)
            label = ScrollingNameLabel(element.name, row)
            label.setObjectName("calculatorElementName")
            label.setFont(self.member_list.font())
            label.setAccessibleName(element.name)
            row_layout.addWidget(label)
            self.member_list.setItemWidget(item, row)
            if element.key == current_key:
                self.member_list.setCurrentItem(item)
        self.member_list.blockSignals(False)
        self._filter_elements()

    def _is_steel_member(self, member) -> bool:
        kind = self.model.material_types.get(member.material)
        if kind is not None:
            return kind == "Aço"
        steel_sections = set(SECTION_PROFILE_OPTIONS) | {
            "U Formado", "C Formado", "Z Formado", "L Formado", "Cartola Formado",
            "Tubular Circular", "Tubular Quadrado", "Tubular Retangular",
            "Barra Circular", "Barra Quadrada", "Barra Retangular",
        }
        return member.section in steel_sections

    @staticmethod
    def _search_text(text: str) -> str:
        return "".join(
            character for character in unicodedata.normalize("NFKD", text.casefold())
            if not unicodedata.combining(character)
        )

    def _filter_elements(self, _text: str = "") -> None:
        query = self._search_text(self.search_input.text().strip())
        first_visible = None
        for index in range(self.member_list.count()):
            item = self.member_list.item(index)
            matches = query in item.data(Qt.ItemDataRole.UserRole + 2)
            item.setHidden(not matches)
            if matches and first_visible is None:
                first_visible = item
        current = self.member_list.currentItem()
        if current is None or current.isHidden():
            self.member_list.setCurrentItem(first_visible)
        self._selection_changed(self.member_list.currentItem())

    def _toggle_search(self, opened: bool) -> None:
        self._search_animation.stop()
        if opened:
            self.search_input.show()
        else:
            self.search_input.clear()
        self._search_animation.setStartValue(self.search_input.maximumWidth())
        available_width = (
            self._elements_header.geometry().width()
            - self._elements_title.sizeHint().width()
            - self.search_button.width()
            - 2 * self._elements_header.spacing()
        )
        self._search_animation.setEndValue(max(0, available_width) if opened else 0)
        self._search_animation.start()
        if opened:
            self.search_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _search_animation_finished(self) -> None:
        if not self.search_button.isChecked():
            self.search_input.hide()

    def update_content_margins(self) -> None:
        """Use the navigation palette's outer gap on all marked boundaries."""
        window = self.window()
        if not all(hasattr(window, name) for name in ("palette", "calculator_top_palette", "command_bar")):
            return
        origin = self.mapTo(window, QPoint(0, 0))
        gap = window.palette.x() - origin.x()
        left = window.palette.x() + window.palette.width() + gap - origin.x()
        top = window.calculator_top_palette.y() + window.calculator_top_palette.height() + gap - origin.y()
        bottom = self.height() - (window.command_bar.y() - gap - origin.y())
        self.layout().setContentsMargins(left, top, gap, bottom)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_content_margins()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.update_content_margins()
        self.refresh()

    def _selected_members(self) -> tuple[str, ...]:
        item = self.member_list.currentItem()
        return tuple(item.data(Qt.ItemDataRole.UserRole + 1)) if item else ()

    def _section_selected(self, family: str) -> None:
        names = self._selected_members()
        window = self.window()
        for name in names:
            if hasattr(window, "model_service"):
                window.model_service.assign_section(name, family)
                window.section_profiles.pop(name, None)
                window.section_geometry.pop(name, None)
            else:
                self.model.update_bar_section(name, family)
        self._refresh_changed_members(names)

    def _profile_selected(self, profile: str, geometry: dict) -> None:
        names = self._selected_members()
        window = self.window()
        for name in names:
            if hasattr(window, "model_service"):
                window.model_service.assign_profile(name, profile, geometry)
                window.section_profiles[name] = profile
                window.section_geometry[name] = dict(geometry)
            else:
                self.model.update_member_profile(name, profile, geometry)
        self._refresh_changed_members(names)

    def _refresh_changed_members(self, names: tuple[str, ...]) -> None:
        window = self.window()
        if hasattr(window, "refresh_member_geometry"):
            for name in names:
                window.refresh_member_geometry(name)
        self.refresh()

    def _selection_changed(self, item, _previous=None) -> None:
        names = item.data(Qt.ItemDataRole.UserRole + 1) if item else ()
        member = self.model.bars.get(names[0]) if names else None
        self.profile_preview.set_member(member)
        self.section_properties.configure_for(member)
        self.member_lengths.configure_for(names)
        self.complementary_parameters.configure_for(names)
        self.material_properties.configure_for(names)
        self.design_demands.configure_for(names)



class _CalculatorSelector(SelectorComboBox):
    """Keep the placeholder interactive for tooltips, without opening a popup."""

    def showPopup(self) -> None:
        pass


class CalculatorTopPalette(QFrame):
    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self.setObjectName("calculatorTopPalette")
        self.setStyleSheet(
            "QFrame#calculatorTopPalette { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px; }"
            "QComboBox { min-height: 30px; padding: 0 8px; border: 0; border-radius: 6px; "
            "background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 0; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
            "QToolButton { min-width: 30px; min-height: 30px; border: 0; border-radius: 6px; "
            "background: transparent; color: #24292f; }"
            "QToolButton:hover { background: #eaeef2; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 8, 4)
        layout.setSpacing(6)
        self.selector = _CalculatorSelector(self)
        self.selector.setFixedSize(180, 30)
        self.selector.setAccessibleName("Seletor da calculadora")
        self.selector.setToolTip("Seletor da calculadora")
        layout.addWidget(self.selector)
        self.settings_button = QToolButton(self)
        self.settings_button.setFixedSize(30, 30)
        self.settings_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.settings_button.setToolTip("Configurar calculadora")
        self.settings_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources/icons/settings.svg")))
        self.settings_button.setIconSize(QSize(18, 18))
        self.settings_button.setAccessibleName("Configurar calculadora")
        layout.addWidget(self.settings_button)
        self.hide()
        _register_palette_tooltips(self)

    def set_calculator_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
        self.setVisible(visible)
        if visible:
            self.reposition()

    def reposition(self) -> None:
        self.adjustSize()
        margin = 0 if self._window.isMaximized() else WindowFrame.MARGIN
        self.move((self._window.width() - self.width()) // 2, margin + 52)
        self.raise_()
