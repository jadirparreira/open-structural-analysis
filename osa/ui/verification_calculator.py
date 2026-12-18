"""Calculator workspace and its dedicated verification toolbar."""

import re
import unicodedata
from dataclasses import replace
from math import cos, isfinite, radians, sin
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QSize,
    Qt,
    QSignalBlocker,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from osa.sections import section_shape
from osa.verification.elements import verification_elements
from osa.verification.utilization_colors import (
    UNAVAILABLE_UTILIZATION_COLOR,
    display_utilization,
    utilization_band_color,
)

from .calculator_design_demands import CalculatorDesignDemands
from .calculator_design_parameters import CalculatorComplementaryParameters, CalculatorMaterial
from .calculator_member_lengths import CalculatorMemberLengths
from .calculator_section_properties import CalculatorSectionProperties
from .calculator_selectors import CalculatorSelector
from .calculator_verifications import CalculatorVerifications
from .common import SECTION_PROFILE_DATA, SECTION_PROFILE_OPTIONS
from .home import ScrollingNameLabel
from .palettes import _register_palette_tooltips
from .selector import SELECTOR_LIST_STYLE
from .window_frame import WindowFrame


class ProfileSectionPreview(QWidget):
    """Draw the selected member's real section without a 3D viewport."""

    _DOUBLE_SYMMETRIC_SECTIONS = frozenset({
        "W Laminado", "HP Laminado", "I Laminado",
        "Tubular Circular", "Tubular Quadrado", "Tubular Retangular",
        "Barra Circular", "Barra Quadrada", "Barra Retangular",
    })

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shape = None
        self.show_centers = False
        self.shear_center = None
        self.special_axes_angle = None
        self.setMinimumSize(100, 100)
        self.setAccessibleName("Seção transversal do perfil selecionado")

    def set_member(self, member) -> None:
        self.shape = None
        self.show_centers = False
        self.shear_center = None
        self.special_axes_angle = None
        if member is not None:
            if not member.profile and not member.geometry_dict():
                profiles = SECTION_PROFILE_OPTIONS.get(member.section, ())
                data = SECTION_PROFILE_DATA.get(member.section, {}).get(profiles[0], {}) if profiles else {}
                dimensions = ("b", "t") if member.section == "L Laminado" else ("d", "bf", "tw", "tf")
                geometry = tuple((key, float(data[f"{key}_mm"])) for key in dimensions if f"{key}_mm" in data)
                if geometry:
                    member = replace(member, section_geometry=geometry)
            try:
                self.shape = section_shape(
                    member.section, member.geometry_dict(), mirror_z=member.section_mirrored,
                )
                self.show_centers = member.section not in self._DOUBLE_SYMMETRIC_SECTIONS
                if self.show_centers:
                    self.shear_center = self._shear_center_position(member)
                if member.section in {"L Laminado", "L Formado"}:
                    from osa.sections import calculate_section_properties

                    properties = calculate_section_properties(
                        member.section,
                        member.geometry_dict(),
                        mirror_z=bool(member.section_mirrored),
                    )
                    self.special_axes_angle = radians(properties.principal_axis_angle_deg)
            except (KeyError, TypeError, ValueError):
                pass
        self.update()

    @staticmethod
    def _shear_center_position(member) -> tuple[float, float] | None:
        """Return the shear-center offset from the centroid in local Y/Z (mm)."""
        family = member.section
        mirrored = bool(member.section_mirrored)
        if family == "U Laminado":
            from osa.memorial_data import _u_properties

            offset = float(_u_properties(member).get("x0", 0.0)) * 10.0
            return (offset if mirrored else -offset, 0.0)
        if family == "T Laminado":
            from osa.verification.t_rolled import _section

            properties = _section(member)
            thickness = float(properties["tf_mm"])
            return (0.0, float(properties["zc_mm"]) - thickness / 2.0)
        if family == "L Laminado":
            from osa.verification.l_rolled import _section

            properties = _section(member)
            leg = float(properties["b_mm"])
            thickness = float(properties["t_mm"])
            coordinate = -leg / 2.0 + thickness / 2.0
            centroid_y = float(properties["cy_mm"])
            centroid_z = float(properties["cz_mm"])
            offset_y = coordinate - centroid_y
            if mirrored:
                offset_y = -offset_y
            return (offset_y, coordinate - centroid_z)
        if family in {"Z Formado", "Z90 Formado"}:
            # Point symmetry places the shear center at the centroid. Drawing
            # both markers at the same point obscures their distinction.
            return None
        from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES

        if family in FORMED_FAMILIES:
            from osa.verification.cold_formed_buckling import section as formed_section

            geometry = member.geometry_dict()
            radius_override = dict(member.calculation_property_overrides).get("ri_formed")
            if radius_override is not None:
                geometry["ri"] = float(radius_override)
            properties = formed_section(
                family,
                tuple(sorted((key, float(value)) for key, value in geometry.items())),
                mirrored,
            )
            # The equal-leg formed angle is analyzed in principal axes. Convert
            # its shear-center coordinates back to the section's displayed Y/Z.
            shear_center = properties.principal_transform @ properties.shear_center
            if family == "L Formado":
                # The strip model places the vertical leg at x=0 and the
                # horizontal leg at y=0. The calculator sketch centers the
                # solid contour and draws that horizontal leg at +z, so map
                # both the coordinate origin and the reversed vertical axis.
                shape = section_shape(family, geometry, mirror_z=mirrored)
                if shape is not None:
                    point = properties.centerline_centroid + shear_center
                    y = (
                        float(geometry["bf"]) / 2.0 - point[0]
                        if mirrored
                        else point[0] - float(geometry["bf"]) / 2.0
                    ) - shape.centroid[0]
                    z = float(geometry["d"]) / 2.0 - point[1] - shape.centroid[1]
                    return (float(y), float(z))
            if family == "Cartola Formado":
                # The cartola contour uses the same vertical orientation as
                # the strip model. Reconcile their centerline/solid centroids.
                shape = section_shape(family, geometry, mirror_z=mirrored)
                if shape is not None:
                    point = properties.centerline_centroid + shear_center
                    y = point[0] - shape.centroid[0]
                    z = point[1] - shape.centroid[1]
                    return (float(y), float(z))
            return (float(shear_center[0]), float(shear_center[1]))
        return None

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.shape is None or not self.shape.loops:
            return
        left, right, bottom, top = self.shape.bounds
        extra_points = [(0.0, 0.0)]
        if self.shear_center is not None:
            extra_points.append(self.shear_center)
        left = min(left, *(point[0] for point in extra_points))
        right = max(right, *(point[0] for point in extra_points))
        bottom = min(bottom, *(point[1] for point in extra_points))
        top = max(top, *(point[1] for point in extra_points))
        world_width = max(right - left, 1.0)
        world_height = max(top - bottom, 1.0)
        scale = min((self.width() - 42) / world_width, (self.height() - 42) / world_height)
        if scale <= 0:
            return
        center_y = (left + right) / 2.0
        center_z = (bottom + top) / 2.0

        def to_screen(y: float, z: float) -> QPointF:
            return QPointF(
                self.width() / 2.0 + (y - center_y) * scale,
                self.height() / 2.0 - (z - center_z) * scale,
            )

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        origin = to_screen(0.0, 0.0)
        axis_pen = QPen(QColor("#8c959f"), 1.0, Qt.PenStyle.DashLine)
        axis_pen.setCosmetic(True)
        painter.setPen(axis_pen)
        painter.drawLine(QPointF(5.0, origin.y()), QPointF(self.width() - 5.0, origin.y()))
        painter.drawLine(QPointF(origin.x(), self.height() - 5.0), QPointF(origin.x(), 5.0))
        special_axis_labels = []
        if self.special_axes_angle is not None:
            angle = self.special_axes_angle
            directions = (
                (cos(angle), -sin(angle), "u"),
                (-sin(angle), -cos(angle), "v"),
            )

            def ray_limit(dx: float, dy: float) -> float:
                limits = []
                if dx > 0:
                    limits.append((self.width() - 16.0 - origin.x()) / dx)
                elif dx < 0:
                    limits.append((16.0 - origin.x()) / dx)
                if dy > 0:
                    limits.append((self.height() - 16.0 - origin.y()) / dy)
                elif dy < 0:
                    limits.append((16.0 - origin.y()) / dy)
                return min(limit for limit in limits if limit >= 0)

            for dx, dy, label in directions:
                positive_limit = ray_limit(dx, dy)
                negative_limit = ray_limit(-dx, -dy)
                painter.drawLine(
                    QPointF(origin.x() - dx * negative_limit, origin.y() - dy * negative_limit),
                    QPointF(origin.x() + dx * positive_limit, origin.y() + dy * positive_limit),
                )
                special_axis_labels.append((
                    QPointF(origin.x() + dx * (positive_limit - 12.0),
                            origin.y() + dy * (positive_limit - 12.0)),
                    label,
                ))

        painter.setPen(QColor("#57606a"))
        painter.drawText(QPointF(self.width() - 14.0, origin.y() - 7.0), "y")
        painter.drawText(QPointF(origin.x() + 7.0, 15.0), "z")

        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        for loop in self.shape.loops:
            if not loop:
                continue
            path.moveTo(to_screen(*loop[0]))
            for y, z in loop[1:]:
                path.lineTo(to_screen(y, z))
            path.closeSubpath()
        pen = QPen(QColor("#57606a"), 1.3)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(QColor("#d0d7de"))
        painter.drawPath(path)
        painter.setPen(QColor("#57606a"))
        for label_position, label in special_axis_labels:
            painter.drawText(label_position, label)
        if self.show_centers:
            painter.setPen(QPen(QColor("#24292f"), 1.0))
            painter.setBrush(QColor("#24292f"))
            painter.drawEllipse(origin, 3.2, 3.2)
            painter.setPen(QColor("#57606a"))
            painter.drawText(QPointF(origin.x() + 7.0, origin.y() + 13.0), "CG")
            if self.shear_center is not None:
                shear_center = to_screen(*self.shear_center)
                painter.setPen(QPen(QColor("#0969da"), 1.6))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(shear_center, 4.0, 4.0)
                painter.drawLine(
                    QPointF(shear_center.x() - 5.0, shear_center.y()),
                    QPointF(shear_center.x() + 5.0, shear_center.y()),
                )
                painter.drawLine(
                    QPointF(shear_center.x(), shear_center.y() - 5.0),
                    QPointF(shear_center.x(), shear_center.y() + 5.0),
                )
                painter.setPen(QColor("#0969da"))
                painter.drawText(QPointF(shear_center.x() - 18.0, shear_center.y() - 6.0), "CT")


class _ElementItemDelegate(QStyledItemDelegate):
    """Paint the row background; ScrollingNameLabel alone draws its text."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        option.text = ""


class VerificationCalculator(QWidget):
    verify_model_requested = Signal()
    verify_profile_requested = Signal(tuple, str)

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self._identity_group_members: tuple[str, ...] = ()
        self._identity_selected_name: str | None = None
        self._identity_user_selected = False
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
            "QToolButton#calculatorOrganizeButton { border: 0; border-radius: 6px; background: transparent; }"
            "QToolButton#calculatorOrganizeButton:hover { background: #eaeef2; }"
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
        self.organize_button = QToolButton(self.members_frame)
        self.organize_button.setObjectName("calculatorOrganizeButton")
        self.organize_button.setFixedSize(26, 26)
        self.organize_button.setIcon(QIcon(str(
            Path(__file__).parents[1] / "resources/icons/list-sort-descending.svg"
        )))
        self.organize_button.setIconSize(QSize(18, 18))
        self.organize_button.setToolTip("Organizar elementos")
        self.organize_button.setAccessibleName("Organizar lista de elementos")
        self.organize_button.clicked.connect(self._show_organize_menu)
        header.addWidget(self.organize_button)
        members_layout.addLayout(header)
        self._list_sort_mode = "name_ascending"
        self._build_organize_menu()
        self._search_animation = QVariantAnimation(self)
        self._search_animation.valueChanged.connect(lambda width: self.search_input.setFixedWidth(int(width)))
        self._search_animation.setDuration(160)
        self._search_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._search_animation.finished.connect(self._search_animation_finished)
        self.member_list = QListWidget(self.members_frame)
        self.member_list.setAccessibleName("Barras e grupos de barras do modelo")
        self.member_list.setItemDelegate(_ElementItemDelegate(self.member_list))
        self.member_list.setStyleSheet(SELECTOR_LIST_STYLE.replace("QListView", "QListWidget") +
                                      "QListWidget { border: 0; }"
                                      "QListWidget::item { padding: 0 9px 0 0; }")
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
        self._outer_content_layout = outer_content_layout
        self._content_edge_gap = 14
        self.content_scroll = QScrollArea(self.content_frame)
        self.content_scroll.setObjectName("calculatorPanelsScroll")
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.content_scroll.setStyleSheet(SELECTOR_LIST_STYLE +
            "QScrollArea#calculatorPanelsScroll { border: 0; background: transparent; }")
        self._content_scrollbar = self.content_scroll.verticalScrollBar()
        self._content_scrollbar.installEventFilter(self)
        self._content_scrollbar.rangeChanged.connect(
            lambda *_: QTimer.singleShot(0, self._sync_scrollbar_edge_gap)
        )
        panels = QWidget()
        panels.setObjectName("calculatorPanels")
        panels.setStyleSheet("QWidget#calculatorPanels { background: transparent; }")
        self.content_scroll.setWidget(panels)
        outer_content_layout.addWidget(self.content_scroll)
        content_layout = QVBoxLayout(panels)
        content_layout.setContentsMargins(0, 0, 2, 0)
        content_layout.setSpacing(14)
        self.section_properties = CalculatorSectionProperties(self.content_frame, model=self.model)
        self.section_properties.identity_changed.connect(self._identity_member_changed)
        self.section_properties.section_changed.connect(self._section_selected)
        self.section_properties.profile_changed.connect(self._profile_selected)
        content_layout.addWidget(self.section_properties)
        self.member_lengths = CalculatorMemberLengths(self.model, self.content_frame)
        content_layout.addWidget(self.member_lengths)
        self.complementary_parameters = CalculatorComplementaryParameters(self.model, panels)
        self.complementary_parameters.parameters_changed.connect(self._refresh_edited_element)
        content_layout.addWidget(self.complementary_parameters)
        self.material_properties = CalculatorMaterial(self.model, panels)
        self.material_properties.material_changed.connect(self._material_selected)
        content_layout.addWidget(self.material_properties)
        self.design_demands = CalculatorDesignDemands(self.model, panels)
        content_layout.addWidget(self.design_demands)
        self.verifications = CalculatorVerifications(self.model, panels)
        self.verifications.verify_requested.connect(self.verify_profile_requested.emit)
        content_layout.addWidget(self.verifications)
        content_layout.addStretch(1)
        layout.addWidget(self.content_frame, 1)
        self.verify_model_button = QPushButton("Verificar modelo", self)
        self.verify_model_button.setObjectName("primaryButton")
        self.verify_model_button.setAccessibleName("Verificar modelo")
        self.verify_model_button.clicked.connect(lambda: self.verify_model_requested.emit())
        self._position_verification_button()
        QTimer.singleShot(0, self._sync_scrollbar_edge_gap)

    def refresh(self) -> None:
        self.verify_model_button.setEnabled(bool(self.model.bars))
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

        elements = (
            element for element in verification_elements(self.model)
            if all(self._is_steel_member(self.model.bars[name]) for name in element.member_names)
        )
        for element in self._ordered_elements(elements, named_keys):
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
            row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 9, 0)
            row_layout.setSpacing(8)
            utilization = self._element_utilization(element)
            utilization_text = (
                f"{utilization * 100.0:.1f}%".replace(".", ",")
                if utilization is not None else "—"
            )
            utilization_label = QLabel(utilization_text, row)
            utilization_label.setObjectName("calculatorElementUtilization")
            utilization_label.setFixedWidth(52)
            utilization_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            utilization_label.setFont(self.member_list.font())
            utilization_label.setAccessibleName(f"Taxa de solicitação: {utilization_text}")
            utilization_label.setStyleSheet(
                "QLabel#calculatorElementUtilization { "
                f"color: {utilization_band_color(utilization) or UNAVAILABLE_UTILIZATION_COLOR}; "
                "font-weight: 600; background: transparent; }"
            )
            row_layout.addWidget(utilization_label)
            label = ScrollingNameLabel(element.name, row)
            label.setObjectName("calculatorElementName")
            label.setFont(self.member_list.font())
            label.setAccessibleName(element.name)
            row_layout.addWidget(label, 1)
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
            "U Formado", "C Formado", "Z Formado", "Z90 Formado", "L Formado", "Cartola Formado",
            "Tubular Circular", "Tubular Quadrado", "Tubular Retangular",
            "Barra Circular", "Barra Quadrada", "Barra Retangular",
        }
        return member.section in steel_sections

    @staticmethod
    def _natural_name_key(name: str) -> tuple:
        return tuple(
            (1, int(part)) if part.isdigit() else (0, part.casefold())
            for part in re.split(r"(\d+)", name)
        )

    def _element_utilization(self, element) -> float | None:
        result = self.model.verification_results.get(element.key)
        value = display_utilization(result)
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        return value if isfinite(value) else None

    def _ordered_elements(self, elements, named_keys: set[str]) -> list:
        elements = list(elements)
        mode = self._list_sort_mode
        if mode in {"name_ascending", "name_descending"}:
            named = [element for element in elements if element.key in named_keys]
            unnamed = [element for element in elements if element.key not in named_keys]
            reverse = mode == "name_descending"
            named.sort(key=lambda element: (self._natural_name_key(element.name), element.key),
                       reverse=reverse)
            unnamed.sort(key=lambda element: (self._natural_name_key(element.name), element.key),
                         reverse=reverse)
            return named + unnamed

        descending = mode == "utilization_descending"

        def utilization_key(element):
            value = self._element_utilization(element)
            return (
                value is None,
                -(value or 0.0) if descending else (value or 0.0),
                self._natural_name_key(element.name),
                element.key,
            )

        return sorted(elements, key=utilization_key)

    def _build_organize_menu(self) -> None:
        self.organize_menu = QMenu(self.organize_button)
        self.organize_menu.setStyleSheet(
            "QMenu { background: #ffffff; border: 1px solid #d0d7de; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 7px 12px 7px 8px; border-radius: 4px; color: #24292f; }"
            "QMenu::item:selected { background: #eaeef2; color: #0969da; }"
            "QMenu::item:checked { color: #0969da; font-weight: 600; }"
            "QMenu::indicator { width: 0; height: 0; image: none; }"
        )
        self._organize_actions = {}
        self._organize_icon_cache = {}
        self._organize_icon_paths = {
            "name_ascending": "arrow-down-a-z.svg",
            "name_descending": "arrow-down-z-a.svg",
            "utilization_ascending": "arrow-down-0-1.svg",
            "utilization_descending": "arrow-down-1-0.svg",
        }
        self._add_organize_action("name_ascending", "Alfabético")
        self._add_organize_action("name_descending", "Alfabético")
        self._add_organize_action("utilization_ascending", "Taxa de solicitação")
        self._add_organize_action("utilization_descending", "Taxa de solicitação")

    def _add_organize_action(self, mode: str, label: str) -> None:
        action = QAction(self._organize_icon(mode, mode == self._list_sort_mode), label, self.organize_menu)
        action.setCheckable(True)
        action.setChecked(mode == self._list_sort_mode)
        action.setData(mode)
        self.organize_menu.addAction(action)
        action.triggered.connect(
            lambda _checked=False, selected_mode=mode: self._set_list_sort(selected_mode)
        )
        self._organize_actions[mode] = action

    def _organize_icon(self, mode: str, selected: bool) -> QIcon:
        cache_key = mode, selected
        if cache_key in self._organize_icon_cache:
            return self._organize_icon_cache[cache_key]
        icon_path = Path(__file__).parents[1] / "resources" / "icons" / self._organize_icon_paths[mode]
        svg = icon_path.read_text(encoding="utf-8").replace(
            "currentColor", "#0969da" if selected else "#57606a",
        )
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        icon = QIcon(pixmap)
        self._organize_icon_cache[cache_key] = icon
        return icon

    def _show_organize_menu(self) -> None:
        size = self.organize_menu.sizeHint()
        position = self.organize_button.mapToGlobal(
            QPoint(self.organize_button.width() - size.width(), self.organize_button.height())
        )
        self.organize_menu.popup(position)

    def _set_list_sort(self, mode: str) -> None:
        if mode == self._list_sort_mode:
            return
        self._list_sort_mode = mode
        for action_mode, action in self._organize_actions.items():
            selected = action_mode == mode
            action.setChecked(selected)
            action.setIcon(self._organize_icon(action_mode, selected))
        self.refresh()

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
            - self.organize_button.width()
            - 3 * self._elements_header.spacing()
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

    def _sync_scrollbar_edge_gap(self) -> None:
        scrollbar_width = self._content_scrollbar.width() if self._content_scrollbar.isVisible() else 0
        edge_gap = max(self._content_edge_gap, scrollbar_width)
        right_gap = edge_gap - scrollbar_width
        margins = self._outer_content_layout.contentsMargins()
        if margins.left() != edge_gap or margins.right() != right_gap:
            self._outer_content_layout.setContentsMargins(
                edge_gap, margins.top(), right_gap, margins.bottom(),
            )

    def eventFilter(self, watched, event):
        if watched is self._content_scrollbar and event.type() in (
            QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Resize,
        ):
            QTimer.singleShot(0, self._sync_scrollbar_edge_gap)
        return super().eventFilter(watched, event)

    def _position_verification_button(self) -> None:
        if not hasattr(self, "verify_model_button"):
            return
        self.verify_model_button.adjustSize()
        self.verify_model_button.move(
            max(0, self.width() - self.verify_model_button.width() - 24),
            max(0, self.height() - self.verify_model_button.height() - 24),
        )
        self.verify_model_button.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_content_margins()
        self._position_verification_button()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.update_content_margins()
        self._position_verification_button()
        self.refresh()

    def _selected_members(self) -> tuple[str, ...]:
        item = self.member_list.currentItem()
        return tuple(item.data(Qt.ItemDataRole.UserRole + 1)) if item else ()

    def select_member_or_group(self, member_names) -> bool:
        """Select a calculator group, or a member identity inside its group."""
        names = tuple(dict.fromkeys(name for name in member_names if name in self.model.bars))
        if not names:
            return False
        if self.search_input.text():
            self.search_input.clear()
        self.refresh()

        selected = set(names)
        exact_item = None
        containing_item = None
        for index in range(self.member_list.count()):
            item = self.member_list.item(index)
            item_members = tuple(item.data(Qt.ItemDataRole.UserRole + 1) or ())
            if set(item_members) == selected:
                exact_item = item
                break
            if len(selected) == 1 and selected.issubset(item_members):
                containing_item = item
        item = exact_item or containing_item
        if item is None:
            return False
        self.member_list.setCurrentItem(item)
        item_members = tuple(item.data(Qt.ItemDataRole.UserRole + 1) or ())
        if len(selected) == 1 and len(item_members) > 1:
            self._identity_member_changed(names[0])
        return True

    def _identity_member_changed(self, name: str) -> None:
        group_members = self._selected_members()
        if len(group_members) <= 1 or name not in group_members:
            return
        self._identity_selected_name = name
        self._identity_user_selected = True
        self._configure_member_details((name,), group_members)

    def _member_utilization(self, name: str, group_members: tuple[str, ...]) -> float | None:
        direct = self.model.verification_results.get(f"bar:{name}")
        result = direct
        if result is None and len(group_members) > 1:
            group_result = self.model.verification_results.get(f"group:{'|'.join(group_members)}", {})
            result = (group_result.get("individual_results") or {}).get(name)
        value = display_utilization(result)
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        return value if isfinite(value) else None

    def _configure_member_details(
        self, member_names: tuple[str, ...], group_members: tuple[str, ...],
    ) -> None:
        names = tuple(name for name in member_names if name in self.model.bars)
        member = self.model.bars.get(names[0]) if names else None
        self.profile_preview.set_member(member)
        self.section_properties.configure_for(member)
        memory = self.verifications.configure_for(names, group_members=group_members)
        self.member_lengths.configure_for(names, memory)
        self.complementary_parameters.configure_for(names, group_members=group_members)
        self.material_properties.configure_for(names)
        self.design_demands.configure_for(names)

    def _section_selected(self, family: str) -> None:
        names = self._selected_members()
        window = self.window()
        if hasattr(window, "begin_calculator_model_edit"):
            window.begin_calculator_model_edit()
        try:
            for name in names:
                if hasattr(window, "model_service"):
                    window.model_service.assign_section(name, family)
                    window.section_profiles.pop(name, None)
                    window.section_geometry.pop(name, None)
                else:
                    self.model.update_bar_section(name, family)
            self._refresh_changed_members(names)
        finally:
            if hasattr(window, "end_calculator_model_edit"):
                window.end_calculator_model_edit(names)
        self._refresh_edited_element()

    def _profile_selected(self, profile: str, geometry: dict) -> None:
        names = self._selected_members()
        window = self.window()
        if hasattr(window, "begin_calculator_model_edit"):
            window.begin_calculator_model_edit()
        try:
            for name in names:
                if hasattr(window, "model_service"):
                    window.model_service.assign_profile(name, profile, geometry)
                    window.section_profiles[name] = profile
                    window.section_geometry[name] = dict(geometry)
                else:
                    self.model.update_member_profile(name, profile, geometry)
            self._refresh_changed_members(names)
        finally:
            if hasattr(window, "end_calculator_model_edit"):
                window.end_calculator_model_edit(names)
        self._refresh_edited_element()

    def _material_selected(self, material: str) -> None:
        names = self._selected_members()
        if not names or material not in self.model.materials:
            return
        if all(self.model.bars[name].material == material for name in names):
            return
        window = self.window()
        if hasattr(window, "begin_calculator_model_edit"):
            window.begin_calculator_model_edit()
        try:
            for name in names:
                self.model.update_bar_material(name, material, self.model.materials[material])
            self._refresh_changed_members(names)
        finally:
            if hasattr(window, "end_calculator_model_edit"):
                window.end_calculator_model_edit(names)
        self._refresh_edited_element()

    def _refresh_changed_members(self, names: tuple[str, ...]) -> None:
        window = self.window()
        if hasattr(window, "refresh_member_geometry"):
            for name in names:
                window.refresh_member_geometry(name)

    def _refresh_edited_element(self) -> None:
        if self._list_sort_mode.startswith("utilization_"):
            self.refresh()
            return
        item = self.member_list.currentItem()
        if item is None:
            self.refresh()
            return
        row = self.member_list.itemWidget(item)
        label = row.findChild(QLabel, "calculatorElementUtilization") if row else None
        if label is not None:
            label.setText("—")
            label.setAccessibleName("Taxa de solicitação: —")
            label.setStyleSheet(
                "QLabel#calculatorElementUtilization { "
                f"color: {UNAVAILABLE_UTILIZATION_COLOR}; "
                "font-weight: 600; background: transparent; }"
            )
        self._selection_changed(item)

    def _selection_changed(self, item, _previous=None) -> None:
        names = item.data(Qt.ItemDataRole.UserRole + 1) if item else ()
        names = tuple(names)
        if len(names) > 1:
            if names != self._identity_group_members:
                self._identity_group_members = names
                self._identity_user_selected = False
            member_utilizations = {
                name: self._member_utilization(name, names) for name in names
            }
            available = {
                name: value for name, value in member_utilizations.items()
                if value is not None and isfinite(value)
            }
            highest = max(available.values(), default=None)
            critical_names = {
                name for name, value in available.items()
                if highest is not None and value == highest
            }
            if self._identity_user_selected and self._identity_selected_name in names:
                preferred_name = self._identity_selected_name
            elif critical_names:
                preferred_name = next(name for name in names if name in critical_names)
            elif self._identity_selected_name in names:
                preferred_name = self._identity_selected_name
            else:
                preferred_name = names[0]
            selected_name = self.section_properties.configure_identity(
                names, preferred_name, critical_names,
            )
            self._identity_selected_name = selected_name
            self._configure_member_details((selected_name,) if selected_name else names, names)
            return

        self._identity_group_members = ()
        self._identity_user_selected = False
        selected_name = self.section_properties.configure_identity(names, names[0] if names else None)
        self._identity_selected_name = selected_name
        self._configure_member_details(names, ())



class _CalculatorSelector(CalculatorSelector):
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
