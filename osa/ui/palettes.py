import re

from PySide6.QtCore import QPointF

from .common import *
from .project_sheet import default_project_settings, default_project_sheet_settings
from .window_frame import WindowFrame
from .selector import SelectorComboBox
from PySide6.QtWidgets import QAbstractItemView, QWidgetAction
from osa.rendering.analysis_diagrams import BAR_DIAGRAMS, PLATE_DIAGRAMS, PLATE_FIELDS, plate_diagram_tooltip


def _command_tooltip(label: str, command: str) -> str:
    """Show the button label and its one-word text command on separate lines."""
    return f"{label}<br><span style='font-size: 10px;'>{command}</span>"


class PaletteTooltip(QLabel):
    """Tooltip compacto que fica ancorado ao lado do botão da paleta."""

    SHOW_DELAY_MS = 220
    FADE_DURATION_MS = 140

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("paletteTooltip")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pending: tuple[QWidget, str, str, int] | None = None
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._show_pending)
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity_effect)
        self._fade_animation = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self._fade_animation.setDuration(self.FADE_DURATION_MS)
        self._fade_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fade_animation.finished.connect(self._fade_finished)

    def track(self, widget: QWidget, text: str, placement: str = "below") -> None:
        """Use this visual tooltip for any interactive control in a top palette."""
        widget.setToolTip(text)
        widget.setProperty("paletteTooltip", text)
        widget.setProperty("paletteTooltipPlacement", placement)
        if not widget.accessibleName():
            widget.setAccessibleName(widget.text() if hasattr(widget, "text") else text)
        if not widget.property("paletteTooltipTracked"):
            widget.installEventFilter(self)
            widget.setProperty("paletteTooltipTracked", True)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        selector_view = watched.parentWidget() if (
            isinstance(watched, QWidget) and watched.property("paletteTooltipSelectorView")
        ) else None
        if isinstance(selector_view, QAbstractItemView):
            if event.type() in (QEvent.Type.MouseMove, QEvent.Type.ToolTip):
                position = event.position().toPoint() if hasattr(event, "position") else event.pos()
                index = selector_view.indexAt(position)
                text = str(index.data(Qt.ItemDataRole.ToolTipRole) or "") if index.isValid() else ""
                if text:
                    self._schedule(selector_view, text, "below", 10)
                else:
                    self.dismiss()
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self.dismiss()
            if event.type() == QEvent.Type.ToolTip:
                return True
        if isinstance(watched, QWidget) and watched.property("paletteTooltipTracked"):
            if event.type() == QEvent.Type.Enter:
                # Read the live tooltip so controls with changing descriptions stay current.
                text = watched.toolTip() or str(watched.property("paletteTooltip") or "")
                placement = str(watched.property("paletteTooltipPlacement") or "below")
                self._schedule(watched, text, placement, 10)
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def schedule_for(self, button: QWidget, text: str, gap: int = 10) -> None:
        self._schedule(button, text, "right", gap)

    def schedule_below(self, button: QWidget, text: str) -> None:
        self._schedule(button, text, "below", 10)

    def schedule_upper_right(self, button: QWidget, text: str) -> None:
        self._schedule(button, text, "upper-right", 10)

    def schedule_left(self, button: QWidget, text: str) -> None:
        self._schedule(button, text, "left", 10)

    def schedule_above(self, button: QWidget, text: str) -> None:
        self._schedule(button, text, "above", 10)

    def _schedule(self, button: QWidget, text: str, placement: str, gap: int) -> None:
        self._show_timer.stop()
        self._pending = button, text, placement, gap
        if self.isVisible():
            self._animate_to(0.0)
        self._show_timer.start(self.SHOW_DELAY_MS)

    def _show_pending(self) -> None:
        pending = self._pending
        self._pending = None
        if pending is None:
            return
        button, text, placement, gap = pending
        if not button.isVisible():
            return
        self._show_now(button, text, placement, gap)

    def _show_now(self, button: QWidget, text: str, placement: str, gap: int) -> None:
        self._show_timer.stop()
        self._pending = None
        self.setText(text)
        self.adjustSize()
        parent = self.parentWidget()
        if parent is None:
            return
        if placement == "below":
            global_position = button.mapToGlobal(QPoint(0, button.height() + 10))
            button_position = parent.mapFromGlobal(global_position)
            self.move(
                button_position.x() + (button.width() - self.width()) // 2,
                button_position.y(),
            )
        elif placement == "upper-right":
            global_position = button.mapToGlobal(QPoint(button.width() + 10, -self.height() - 10))
            button_position = parent.mapFromGlobal(global_position)
            self.move(button_position)
        elif placement == "above":
            global_position = button.mapToGlobal(QPoint(0, -self.height() - 10))
            button_position = parent.mapFromGlobal(global_position)
            self.move(
                button_position.x() + (button.width() - self.width()) // 2,
                button_position.y(),
            )
        elif placement == "left":
            global_position = button.mapToGlobal(QPoint(-self.width() - 10, 0))
            button_position = parent.mapFromGlobal(global_position)
            self.move(
                button_position.x(),
                button_position.y() + (button.height() - self.height()) // 2,
            )
        else:
            global_position = button.mapToGlobal(QPoint(button.width() + gap, 0))
            button_position = parent.mapFromGlobal(global_position)
            self.move(
                button_position.x(),
                button_position.y() + (button.height() - self.height()) // 2,
            )
        self._fade_animation.stop()
        self._opacity_effect.setOpacity(0.0)
        self.show()
        self.raise_()
        self._animate_to(1.0)

    def _animate_to(self, opacity: float, hide_when_done: bool = False) -> None:
        self._fade_animation.stop()
        self._fade_animation.setStartValue(self._opacity_effect.opacity())
        self._fade_animation.setEndValue(opacity)
        self._hide_when_done = hide_when_done
        self._fade_animation.start()

    def _fade_finished(self) -> None:
        if getattr(self, "_hide_when_done", False):
            self.hide()

    def dismiss(self) -> None:
        self._show_timer.stop()
        self._pending = None
        if not self.isVisible():
            self._opacity_effect.setOpacity(0.0)
            return
        self._animate_to(0.0, hide_when_done=True)


def _register_palette_tooltips(palette: QFrame) -> None:
    """Normalize tooltip presentation for every interactive control in a top palette."""
    tooltip = getattr(palette, "_tooltip", None)
    if tooltip is None:
        tooltip = PaletteTooltip(palette.window())
        palette._tooltip = tooltip

    controls = (QToolButton, QPushButton, QCheckBox, QRadioButton, QComboBox,
                QAbstractSpinBox, QSlider, QLineEdit)
    for widget in palette.findChildren(QWidget):
        # Group menus already label each option in the menu itself. The hidden
        # source buttons used to build those entries also don't need a tooltip.
        ancestor = widget.parentWidget()
        inside_group_menu = False
        while ancestor is not None and ancestor is not palette:
            if isinstance(ancestor, QMenu):
                inside_group_menu = True
                break
            ancestor = ancestor.parentWidget()
        if inside_group_menu or widget.property("paletteMenuItem"):
            continue
        if isinstance(widget, QComboBox):
            view = widget.view()
            viewport = view.viewport()
            if not viewport.property("paletteTooltipSelectorView"):
                viewport.setProperty("paletteTooltipSelectorView", True)
                viewport.installEventFilter(tooltip)
        if not isinstance(widget, controls):
            continue
        text = widget.toolTip().strip() or widget.accessibleName().strip()
        if not text and hasattr(widget, "text"):
            text = str(widget.text()).strip()
        if not text:
            # Keep icon-only controls understandable even if a tooltip was omitted.
            name = widget.objectName()
            text = " ".join(part for part in re.split(r"(?<=[a-z])(?=[A-Z])|[_-]+", name) if part)
        if text:
            tooltip.track(widget, text)


def _standardize_palette_button_sizes(palette: QFrame) -> None:
    """Match top-palette buttons to the 30 px controls in the project palette."""
    for button in palette.findChildren(QToolButton):
        ancestor = button.parentWidget()
        skip_button = False
        while ancestor is not None and ancestor is not palette:
            if isinstance(ancestor, QMenu) or ancestor.objectName() == "settingsChoiceSwitch":
                skip_button = True
                break
            ancestor = ancestor.parentWidget()
        if not skip_button:
            button.setFixedSize(30, 30)
            if button.iconSize().width() > 19 or button.iconSize().height() > 19:
                button.setIconSize(QSize(19, 19))


class FloatingPalette(QFrame):
    """Compact session selector overlaid on the 3D viewport."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window
        self.setObjectName("floatingPalette")
        self.setFixedWidth(54)
        self.setStyleSheet("""
            QFrame#floatingPalette {
                background: rgba(246, 248, 250, 248); border: 1px solid #d0d7de;
                border-radius: 14px;
            }
            QToolButton#palettePrimary {
                border: 0; border-radius: 6px; padding: 0;
                background: transparent; color: #24292f;
            }
            QToolButton#palettePrimary:hover { background: #eaeef2; }
            QToolButton#palettePrimary:checked,
            QToolButton#palettePrimary:checked:hover {
                border: 0; background: transparent; color: #24292f;
            }
            QFrame#paletteSelectionIndicator {
                background: #eaeef2; border: 1px solid #d0d7de; border-radius: 6px;
            }
            QToolButton#paletteUnavailable {
                border: 0; border-radius: 6px; padding: 0;
                background: transparent; color: #8c959f;
            }
            QToolButton#paletteUnavailable:hover { background: #eaeef2; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 7, 7, 7)
        layout.setSpacing(4)
        self._layout = layout
        self._primary_buttons: dict[str, QToolButton] = {}
        self._sections: dict[str, QWidget] = {}
        self._expanded: str | None = None
        self._actions_view_state: dict[str, bool] | None = None
        self._analysis_view_state: dict[str, bool] | None = None
        self._verification_view_state: dict[str, bool] | None = None
        self._detailing_view_state: dict[str, bool] | None = None
        self._tooltip = PaletteTooltip(window)
        self._selection_indicator = QFrame(self)
        self._selection_indicator.setObjectName("paletteSelectionIndicator")
        self._selection_indicator.setFixedSize(38, 38)
        self._selection_indicator.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._selection_animation = QPropertyAnimation(self._selection_indicator, b"geometry", self)
        self._selection_animation.setDuration(180)
        self._selection_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._selection_indicator.hide()
        self._add_group(
            "Geometria",
            "geometry-vector-square.svg",
            (),
        )
        self._add_group(
            "Ações",
            "actions-anvil.svg",
            (),
        )
        self._add_group(
            "Análise",
            "analysis-cpu.svg",
            (),
        )
        self._add_group(
            "Memorial",
            "verification-book-text.svg",
            (),
            palette_label="Verificação",
        )
        self._add_group("Detalhamento", "detailing-map.svg", ())
        self._add_unavailable_button("Rotinas", "routines-chevrons.svg")
        self.toggle_group("Geometria", animate=False)
        _register_palette_tooltips(self)

    def set_analysis_stale(self, stale: bool) -> None:
        filename = "analysis-cpu-refresh.svg" if stale else "analysis-cpu.svg"
        button = self._primary_buttons.get("Análise")
        if button is not None:
            button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / filename)))

    def _add_group(
        self,
        name: str,
        icon_filename: str,
        items: tuple[tuple[str, str, object], ...],
        *,
        palette_label: str | None = None,
    ) -> None:
        primary = QToolButton(self)
        primary.setObjectName("palettePrimary")
        primary.setFixedSize(38, 38)
        primary.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon_filename)))
        primary.setIconSize(QSize(22, 22))
        self._configure_tooltip(primary, palette_label or name)
        primary.setCheckable(True)
        primary.clicked.connect(lambda _checked=False, group=name: self.toggle_group(group))
        self._layout.addWidget(primary, 0, Qt.AlignmentFlag.AlignHCenter)
        self._primary_buttons[name] = primary
        if not items:
            return

        section = QWidget(self)
        section_layout = QVBoxLayout(section)
        section_layout.setContentsMargins(0, 0, 0, 3)
        section_layout.setSpacing(3)
        section_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        for label, item_icon, callback in items:
            button = QToolButton(self)
            button.setObjectName("paletteSecondary")
            button.setFixedSize(38, 34)
            button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / item_icon)))
            button.setIconSize(QSize(21, 21))
            self._configure_tooltip(button, label)
            button.clicked.connect(callback)
            section_layout.addWidget(button)
        section.hide()
        self._layout.addWidget(section)
        self._sections[name] = section

    def _add_unavailable_button(self, name: str, icon_filename: str) -> None:
        button = QToolButton(self)
        button.setObjectName("paletteUnavailable")
        button.setFixedSize(38, 38)
        icon_path = Path(__file__).parents[1] / "resources" / "icons" / icon_filename
        source_icon = QIcon(str(icon_path))
        button.setIcon(QIcon(source_icon.pixmap(QSize(22, 22), QIcon.Mode.Disabled)))
        button.setIconSize(QSize(22, 22))
        tooltip = f"{name}<br><span style='font-size: 10px;'>(em desenvolvimento)</span>"
        self._configure_tooltip(button, tooltip)
        button.setAccessibleName(f"{name} (em desenvolvimento)")
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)

    def _configure_tooltip(self, button: QToolButton, text: str) -> None:
        """Register the label for the custom tooltip and block Qt's default one."""
        button.setToolTip(text)
        button.setProperty("paletteTooltip", text)
        button.setAccessibleName(text)
        button.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QToolButton):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_for(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def toggle_group(self, name: str, *, animate: bool = True) -> None:
        next_group = name
        previous_group = self._expanded
        if next_group == "Geometria" and hasattr(self.window, "top_icon_palette"):
            # Geometry always keeps the node and node-label controls available,
            # even when solid members are visible.
            self.window.top_icon_palette.set_solid_node_controls_locked(False)
        if previous_group == "Memorial" and next_group != "Memorial":
            self.window.set_verification_memorial_mode(False)
            self._set_verification_view(False)
        if previous_group == "Detalhamento" and next_group != "Detalhamento":
            self._set_detailing_view(False)
            self._restore_geometry_solid_representation()
        if previous_group == "Ações" and next_group != "Ações":
            self._set_actions_view(False)
        if previous_group == "Análise" and next_group != "Análise":
            self._set_analysis_view(False)
        command_mode = getattr(self.window, "_command_mode", None)
        if command_mode in {
            "endpoint_alignment_bar_selection", "endpoint_alignment_face_selection",
            "connect_member_ends_selection", "detail_subtraction_target_selection",
            "detail_subtraction_cutter_selection", "detail_end_cut_target_selection",
            "detail_end_cut_face_selection",
        } and next_group != "Detalhamento":
            self.window.cancel_member_placement()
        elif name != "Geometria" and command_mode in {
            "scene_hide_selection", "scene_reveal_selection", "member_placement",
            "reference_axis_placement",
        }:
            self.window.cancel_member_placement()
        self._tooltip.dismiss()
        for group, button in self._primary_buttons.items():
            expanded = group == next_group
            button.setChecked(expanded)
            section = self._sections.get(group)
            if section is not None:
                section.setVisible(expanded)
        self._expanded = next_group
        if next_group == "Memorial" and previous_group != "Memorial":
            self._set_verification_view(True)
        if next_group == "Detalhamento" and previous_group != "Detalhamento":
            self._set_detailing_view(True)
            self.window.scene.set_solid_members_visible(True)
        if next_group == "Ações" and previous_group != "Ações":
            self._set_actions_view(True)
        if next_group == "Análise" and previous_group != "Análise":
            self._set_analysis_view(True)
        self._layout.activate()
        self.setFixedHeight(self.sizeHint().height())
        self._move_selection_indicator(next_group, animate=animate)
        if hasattr(self.window, "top_icon_palette"):
            self.window.top_icon_palette.set_geometry_visible(next_group == "Geometria")
        if hasattr(self.window, "verification_top_palette"):
            self.window.verification_top_palette.set_verification_visible(
                next_group == "Memorial"
                and not (self.window._verification_memorial_mode or self.window._verification_calculator_mode)
            )
        if hasattr(self.window, "calculator_top_palette"):
            self.window.calculator_top_palette.set_calculator_visible(
                next_group == "Memorial" and self.window._verification_calculator_mode
            )
        if hasattr(self.window, "verification_mode_palette"):
            self.window.verification_mode_palette.set_verification_visible(next_group == "Memorial")
        if hasattr(self.window, "memorial_top_palette"):
            self.window.memorial_top_palette.set_memorial_visible(
                next_group == "Memorial"
                and getattr(self.window, "_verification_memorial_mode", False)
            )
        if hasattr(self.window, "action_top_palette"):
            self.window.action_top_palette.set_actions_visible(next_group == "Ações")
        if hasattr(self.window, "analysis_top_palette"):
            if next_group == "Análise":
                self.window.prepare_analysis_palette()
            self.window.analysis_top_palette.set_analysis_visible(next_group == "Análise")
        if hasattr(self.window, "detailing_top_palette"):
            project_mode = getattr(self.window, "_detailing_project_mode", False)
            self.window.detailing_top_palette.set_detailing_visible(
                next_group == "Detalhamento" and not project_mode
            )
        if hasattr(self.window, "detailing_mode_palette"):
            self.window.detailing_mode_palette.set_detailing_visible(next_group == "Detalhamento")
        if hasattr(self.window, "project_sheets_palette"):
            self.window.project_sheets_palette.set_project_mode(
                next_group == "Detalhamento"
                and getattr(self.window, "_detailing_project_mode", False)
            )
        if hasattr(self.window, "scene"):
            self.window.scene.set_solid_positioning_enabled(next_group == "Detalhamento")
            self.window.scene.set_detailing_session_active(next_group == "Detalhamento")
            if next_group == "Ações":
                self.window.scene.set_actions_visible(True)
                self.window.scene.set_analysis_visible(False)
            elif next_group == "Análise":
                self.window.scene.set_analysis_visible(True)
                self.window.scene.set_actions_visible(False)
            else:
                self.window.scene.set_actions_visible(False)
                self.window.scene.set_analysis_visible(False)
            self.window.scene.set_verification_group_selection_active(
                next_group in {"Memorial", "Detalhamento"},
            )
        if hasattr(self.window, "refresh_selected_property_panel"):
            self.window.refresh_selected_property_panel(next_group)

    def _restore_geometry_solid_representation(self) -> None:
        """Restore the solid/analytical choice made in the Geometry palette."""
        palette = getattr(self.window, "top_icon_palette", None)
        if palette is None:
            return
        solid_button = palette._visibility_buttons.get("solid")
        if solid_button is not None:
            self.window.scene.set_solid_members_visible(solid_button.isChecked())

    def _set_verification_view(self, enabled: bool) -> None:
        """Hide modeling annotations while the verification session is active."""
        options = (
            "nodes_visible",
            "local_axes_visible",
            "member_releases_visible",
            "semirigid_links_visible",
            "node_supports_visible",
        )
        if enabled:
            if self._verification_view_state is None:
                state = self.window.scene.view_state()
                self._verification_view_state = {option: state[option] for option in options}
            target = {
                "nodes_visible": True,
                "local_axes_visible": False,
                "member_releases_visible": False,
                "semirigid_links_visible": False,
                "node_supports_visible": True,
            }
        else:
            if self._verification_view_state is None:
                return
            target = self._verification_view_state
            self._verification_view_state = None

        for option, visible in target.items():
            self.window._apply_mcp_view_change(option, visible)

    def _set_detailing_view(self, enabled: bool) -> None:
        """Hide modeling annotations while the detailing session is active."""
        options = (
            "nodes_visible",
            "node_labels_visible",
            "member_labels_visible",
            "plate_labels_visible",
            "local_axes_visible",
            "member_releases_visible",
            "semirigid_links_visible",
            "node_supports_visible",
        )
        if enabled:
            if self._detailing_view_state is None:
                state = self.window.scene.view_state()
                self._detailing_view_state = {option: state[option] for option in options}
            target = {option: False for option in options}
        else:
            if self._detailing_view_state is None:
                return
            target = self._detailing_view_state
            self._detailing_view_state = None

        for option, visible in target.items():
            self.window._apply_mcp_view_change(option, visible)

    def _set_actions_view(self, enabled: bool) -> None:
        self._set_annotation_view(
            enabled,
            "_actions_view_state",
            ("local_axes_visible", "member_releases_visible", "semirigid_links_visible"),
        )

    def _set_analysis_view(self, enabled: bool) -> None:
        self._set_annotation_view(
            enabled,
            "_analysis_view_state",
            ("local_axes_visible", "member_releases_visible", "semirigid_links_visible"),
        )

    def _set_annotation_view(
        self, enabled: bool, state_attribute: str, options: tuple[str, ...],
    ) -> None:
        saved_state = getattr(self, state_attribute)
        if enabled:
            if saved_state is None:
                state = self.window.scene.view_state()
                saved_state = {option: state[option] for option in options}
                setattr(self, state_attribute, saved_state)
            target = {option: False for option in options}
        else:
            if saved_state is None:
                return
            target = saved_state
            setattr(self, state_attribute, None)
        for option, visible in target.items():
            self.window._apply_mcp_view_change(option, visible)

    def _move_selection_indicator(self, name: str, *, animate: bool) -> None:
        button = self._primary_buttons.get(name)
        if button is None:
            return
        target = QRect(button.geometry())
        self._selection_animation.stop()
        if not animate or not self._selection_indicator.isVisible():
            self._selection_indicator.setGeometry(target)
            self._selection_indicator.show()
            self._selection_indicator.lower()
            return
        self._selection_animation.setStartValue(self._selection_indicator.geometry())
        self._selection_animation.setEndValue(target)
        self._selection_animation.start()

    @property
    def active_group(self) -> str | None:
        """The currently open primary palette section."""
        return self._expanded

    def show_group(self, name: str) -> None:
        """Abre um grupo sem alterná-lo para fechado quando já está ativo."""
        if self._expanded != name:
            self.toggle_group(name)

    def reposition(self) -> None:
        margin = 0 if self.window.isMaximized() else WindowFrame.MARGIN
        x = margin + 24
        y = max(24, (self.window.height() - self.height()) // 2)
        self.move(QPoint(x, y))
        self.raise_()


class MemberPropertyCopyPanel(QFrame):
    """Compact property picker anchored below the copy-members button."""

    _options = (
        ("color", "Cor"),
        ("material", "Material"),
        ("section", "Seção"),
        ("rotation", "Rotação"),
        ("releases", "Vinculações"),
    )

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window
        self._button: QToolButton | None = None
        self.setObjectName("memberPropertyCopyPanel")
        self.setStyleSheet(
            "QFrame#memberPropertyCopyPanel { background: rgba(246, 248, 250, 245); "
            "border: 1px solid #d0d7de; border-radius: 8px; }"
            "QLabel#memberPropertyCopyTitle { color: #57606a; background: transparent; border: 0; "
            "font-size: 11px; font-weight: 600; padding: 0; }"
            "QCheckBox { color: #24292f; background: transparent; border: 0; spacing: 6px; "
            "font-size: 11px; min-height: 22px; }"
            "QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #d0d7de; "
            "border-radius: 5px; background: #ffffff; }"
            "QCheckBox::indicator:hover { border-color: #0969da; }"
            "QCheckBox::indicator:checked { background: #0969da; border-color: #0969da; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(3)
        from .dialogs import _SettingsChoiceSwitch
        self.kind = "bar"
        self.kind_switch = _SettingsChoiceSwitch(
            (("node", "Nó"), ("bar", "Barra"), ("plate", "Placa")),
            self.kind, self._change_kind, self,
        )
        layout.addWidget(self.kind_switch, 0, Qt.AlignmentFlag.AlignHCenter)
        choices = QGridLayout()
        self._choices_layout = choices
        choices.setContentsMargins(0, 0, 0, 0)
        choices.setHorizontalSpacing(12)
        choices.setVerticalSpacing(0)
        self.checkboxes: dict[str, QCheckBox] = {}
        for index, (key, label) in enumerate(self._options):
            checkbox = QCheckBox(label, self)
            checkbox.setAccessibleName(f"Copiar {label.casefold()}")
            checkbox.setChecked(True)
            self.checkboxes[key] = checkbox
            choices.addWidget(checkbox, index // 2, index % 2)
        layout.addLayout(choices)
        self.adjustSize()
        self.hide()

    def _change_kind(self, kind: str) -> None:
        self.kind = kind
        for checkbox in self.checkboxes.values():
            self._choices_layout.removeWidget(checkbox)
            checkbox.hide()
            checkbox.setParent(None)
            checkbox.deleteLater()
        self.checkboxes = {}
        options = {
            "node": (("component", "Componente"), ("restrictions", "Restrições")),
            "bar": self._options,
            "plate": (("color", "Cor"), ("material", "Material"),
                      ("section", "Seção"), ("restrictions", "Restrições")),
        }[kind]
        for index, (key, label) in enumerate(options):
            checkbox = QCheckBox(label, self)
            checkbox.setAccessibleName(f"Copiar {label.casefold()}")
            checkbox.setChecked(True)
            self.checkboxes[key] = checkbox
            self._choices_layout.addWidget(checkbox, index // 2, index % 2)
            checkbox.show()
        self._choices_layout.invalidate()
        self.layout().invalidate()
        self.layout().activate()
        self.resize(self.sizeHint())
        self.layout().setGeometry(self.rect())
        self.reposition()
        self.window._copy_property_kind_changed()

    def begin(self, button: QToolButton) -> None:
        self._button = button
        for checkbox in self.checkboxes.values():
            checkbox.setChecked(True)
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()

    def selected_properties(self) -> frozenset[str]:
        return frozenset(
            key for key, checkbox in self.checkboxes.items() if checkbox.isChecked()
        )

    def reposition(self) -> None:
        if self._button is None:
            return
        position = self._button.mapTo(
            self.window,
            QPoint((self._button.width() - self.width()) // 2, self._button.height() + 10),
        )
        self.move(position)


class VerificationTopPalette(QFrame):
    """Top palette for element names and memorial grouping."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.setObjectName("verificationTopPalette")
        self.setStyleSheet(
            "QFrame#verificationTopPalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self._window = window
        self._tooltip = PaletteTooltip(window)
        self.utilization_button = self._identifier_button(
            "percent.svg", "Taxa de utilização", "utilization",
        )
        layout.addWidget(self.utilization_button)
        self.utilization_thermometer_button = QToolButton(self)
        self.utilization_thermometer_button.setObjectName("paletteUtilization")
        self.utilization_thermometer_button.setFixedSize(24, 24)
        thermometer_icon = QIcon(
            str(Path(__file__).parents[1] / "resources" / "icons" / "utilization-thermometer.svg")
        )
        self.utilization_thermometer_button.setIcon(thermometer_icon)
        self.utilization_thermometer_button.setIconSize(QSize(19, 19))
        self.utilization_thermometer_button.setCheckable(True)
        self.utilization_thermometer_button.setChecked(
            self._window.scene._utilization_thermometer_visible
        )
        utilization_thermometer_tooltip = "Termômetro de utilização"
        self.utilization_thermometer_button.setToolTip(utilization_thermometer_tooltip)
        self.utilization_thermometer_button.setProperty(
            "paletteTooltip", utilization_thermometer_tooltip
        )
        self.utilization_thermometer_button.setAccessibleName(utilization_thermometer_tooltip)
        self.utilization_thermometer_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.utilization_thermometer_button.toggled.connect(
            self._window.scene.set_utilization_thermometer_visible
        )
        self.utilization_thermometer_button.installEventFilter(self)
        self.utilization_thermometer_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(self.utilization_thermometer_button)
        self.grouped_bars_button = QToolButton(self)
        self.grouped_bars_button.setObjectName("paletteGroupedBars")
        self.grouped_bars_button.setFixedSize(24, 24)
        self.grouped_bars_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "group-elements-only.svg"))
        )
        self.grouped_bars_button.setIconSize(QSize(19, 19))
        self.grouped_bars_button.setCheckable(True)
        self.grouped_bars_button.setChecked(self._window.scene._verification_bars_grouped)
        grouped_bars_tooltip = "Barras agrupadas"
        self.grouped_bars_button.setToolTip(grouped_bars_tooltip)
        self.grouped_bars_button.setProperty("paletteTooltip", grouped_bars_tooltip)
        self.grouped_bars_button.setAccessibleName(grouped_bars_tooltip)
        self.grouped_bars_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.grouped_bars_button.toggled.connect(
            self._window.scene.set_verification_bars_grouped
        )
        self.grouped_bars_button.installEventFilter(self)
        self.grouped_bars_button.setStyleSheet(self.utilization_thermometer_button.styleSheet())
        layout.addWidget(self.grouped_bars_button)
        separator = QFrame(self)
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(18)
        separator.setStyleSheet("QFrame { color: #d0d7de; }")
        layout.addWidget(separator, 0, Qt.AlignmentFlag.AlignVCenter)
        self.group_button = QToolButton(self)
        self.group_button.setFixedSize(24, 24)
        self.group_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "group-elements.svg"))
        )
        self.group_button.setIconSize(QSize(19, 19))
        tooltip = _command_tooltip("Agrupar barras", "GROUP")
        self.group_button.setToolTip(tooltip)
        self.group_button.setProperty("paletteTooltip", tooltip)
        self.group_button.setAccessibleName("Agrupar barras")
        self.group_button.clicked.connect(window.start_group_verification_elements)
        self.group_button.installEventFilter(self)
        self.group_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(self.group_button)
        self.ungroup_button = QToolButton(self)
        self.ungroup_button.setFixedSize(24, 24)
        self.ungroup_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "ungroup-elements.svg"))
        )
        self.ungroup_button.setIconSize(QSize(19, 19))
        tooltip = _command_tooltip("Desagrupar barras", "UNGROUP")
        self.ungroup_button.setToolTip(tooltip)
        self.ungroup_button.setProperty("paletteTooltip", tooltip)
        self.ungroup_button.setAccessibleName("Desagrupar barras")
        self.ungroup_button.clicked.connect(window.start_ungroup_verification_elements)
        self.ungroup_button.installEventFilter(self)
        self.ungroup_button.setStyleSheet(self.group_button.styleSheet())
        layout.addWidget(self.ungroup_button)
        self.verify_button = QToolButton(self)
        self.verify_button.setFixedSize(24, 24)
        self.verify_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "verification-book-check.svg"))
        )
        self.verify_button.setIconSize(QSize(19, 19))
        tooltip = _command_tooltip("Verificar modelo", "VERIFY")
        self.verify_button.setToolTip(tooltip)
        self.verify_button.setProperty("paletteTooltip", tooltip)
        self.verify_button.setAccessibleName("Verificar modelo")
        self.verify_button.clicked.connect(window.verify_model)
        self.verify_button.installEventFilter(self)
        self.verify_button.setStyleSheet(self.group_button.styleSheet())
        layout.addWidget(self.verify_button)
        utilization_tooltip = "Taxa de utilização"
        self.utilization_button.setToolTip(utilization_tooltip)
        self.utilization_button.setProperty("paletteTooltip", utilization_tooltip)
        self.utilization_button.setAccessibleName(utilization_tooltip)
        self.hide()

        _standardize_palette_button_sizes(self)
        _register_palette_tooltips(self)

    def _identifier_button(self, icon_name: str, label: str, kind: str) -> QToolButton:
        button = QToolButton(self)
        button.setFixedSize(24, 24)
        button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon_name)))
        button.setIconSize(QSize(19, 19))
        button.setCheckable(True)
        button.setChecked(self._window.scene._verification_identifier_modes[kind])
        tooltip = label
        button.setToolTip(tooltip)
        button.setProperty("paletteTooltip", tooltip)
        button.setAccessibleName(label)
        button.toggled.connect(
            lambda visible, identifier_kind=kind:
            self._window.scene.set_verification_identifier_visible(identifier_kind, visible)
        )
        button.installEventFilter(self)
        button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        return button

    def set_verification_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
        self._window.scene.set_verification_palette_visible(visible)
        self.setVisible(visible)
        if visible:
            self.reposition()

    def sync_model_view_state(self) -> None:
        """Sync checkable controls after a model's saved view state is loaded."""
        controls = (
            (self.utilization_button, self._window.scene._verification_identifier_modes["utilization"]),
            (self.utilization_thermometer_button, self._window.scene._utilization_thermometer_visible),
            (self.grouped_bars_button, self._window.scene._verification_bars_grouped),
        )
        for button, checked in controls:
            previous = button.blockSignals(True)
            button.setChecked(bool(checked))
            button.blockSignals(previous)

    def reposition(self) -> None:
        self.adjustSize()
        margin = 0 if self._window.isMaximized() else WindowFrame.MARGIN
        self.move((self._window.width() - self.width()) // 2, margin + 52)
        self.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched in (
            self.utilization_button,
            self.utilization_thermometer_button,
            self.grouped_bars_button,
            self.group_button,
            self.ungroup_button,
            self.verify_button,
        ):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_below(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)


class DetailingTopPalette(QFrame):
    """Top palette for detailing view management."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self.setObjectName("detailingTopPalette")
        self.setStyleSheet(
            "QFrame#detailingTopPalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self._tooltip = PaletteTooltip(window)
        self.name_button = self._identifier_button(window)
        layout.addWidget(self.name_button)
        separator = QFrame(self)
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(18)
        separator.setStyleSheet("QFrame { color: #d0d7de; }")
        layout.addWidget(separator, 0, Qt.AlignmentFlag.AlignVCenter)
        self.align_faces_button = QToolButton(self)
        self.align_faces_button.setFixedSize(30, 30)
        self.align_faces_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "align-faces.svg"))
        )
        self.align_faces_button.setIconSize(QSize(21, 21))
        self.align_faces_button.setToolTip("Alinhar faces")
        self.align_faces_button.setProperty("paletteTooltip", "Alinhar faces")
        self.align_faces_button.setAccessibleName("Alinhar faces")
        self.align_faces_button.clicked.connect(window.start_face_alignment)
        self.align_faces_button.installEventFilter(self)
        self.align_faces_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        layout.addWidget(self.align_faces_button)
        self.additional_detailing_button = QToolButton(self)
        self.additional_detailing_button.setFixedSize(30, 30)
        self.additional_detailing_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "detailing-layout.svg"))
        )
        self.additional_detailing_button.setIconSize(QSize(21, 21))
        self.additional_detailing_button.setToolTip("Alinhar extremidade")
        self.additional_detailing_button.setProperty(
            "paletteTooltip", "Alinhar extremidade"
        )
        self.additional_detailing_button.setAccessibleName("Alinhar extremidade")
        self.additional_detailing_button.clicked.connect(window.start_member_endpoint_alignment)
        self.additional_detailing_button.installEventFilter(self)
        self.additional_detailing_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        layout.addWidget(self.additional_detailing_button)
        self.connect_ends_button = QToolButton(self)
        self.connect_ends_button.setFixedSize(30, 30)
        self.connect_ends_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "connect-bar-ends.svg"))
        )
        self.connect_ends_button.setIconSize(QSize(21, 21))
        self.connect_ends_button.setToolTip("Conectar extremidades")
        self.connect_ends_button.setProperty("paletteTooltip", "Conectar extremidades")
        self.connect_ends_button.setAccessibleName("Conectar extremidades")
        self.connect_ends_button.clicked.connect(window.start_connect_member_ends)
        self.connect_ends_button.installEventFilter(self)
        self.connect_ends_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        layout.addWidget(self.connect_ends_button)
        self.subtract_end_button = QToolButton(self)
        self.subtract_end_button.setFixedSize(30, 30)
        self.subtract_end_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "subtract-end.svg"))
        )
        self.subtract_end_button.setIconSize(QSize(21, 21))
        self.subtract_end_button.setToolTip("Subtrair extremidade")
        self.subtract_end_button.setProperty("paletteTooltip", "Subtrair extremidade")
        self.subtract_end_button.setAccessibleName("Subtrair extremidade")
        self.subtract_end_button.clicked.connect(window.start_detail_end_cut)
        self.subtract_end_button.installEventFilter(self)
        self.subtract_end_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        layout.addWidget(self.subtract_end_button)
        self.subtract_button = QToolButton(self)
        self.subtract_button.setFixedSize(30, 30)
        self.subtract_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "subtract-shape.svg"))
        )
        self.subtract_button.setIconSize(QSize(21, 21))
        self.subtract_button.setToolTip("Subtrair trecho")
        self.subtract_button.setProperty("paletteTooltip", "Subtrair trecho")
        self.subtract_button.setAccessibleName("Subtrair trecho")
        self.subtract_button.clicked.connect(window.start_detail_subtraction)
        self.subtract_button.installEventFilter(self)
        self.subtract_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #d0d7de; }"
        )
        layout.addWidget(self.subtract_button)
        self.hide()

        _standardize_palette_button_sizes(self)
        _register_palette_tooltips(self)

    def set_detailing_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
        self.setVisible(visible)
        if visible:
            self.reposition()

    def _identifier_button(self, window: "MainWindow") -> QToolButton:
        button = QToolButton(self)
        button.setFixedSize(24, 24)
        button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "tag.svg")))
        button.setIconSize(QSize(19, 19))
        button.setToolTip("Nome")
        button.setProperty("paletteTooltip", "Nome")
        button.setAccessibleName("Nome")
        button.setCheckable(True)
        button.setChecked(window.scene._verification_identifier_modes["name"])
        button.toggled.connect(
            lambda visible: window.scene.set_verification_identifier_visible("name", visible)
        )
        button.installEventFilter(self)
        button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        return button

    def reposition(self) -> None:
        self.adjustSize()
        margin = 0 if self._window.isMaximized() else WindowFrame.MARGIN
        self.move((self._window.width() - self.width()) // 2, margin + 52)
        self.raise_()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched in (
            self.name_button,
            self.align_faces_button,
            self.additional_detailing_button,
            self.connect_ends_button,
            self.subtract_button,
            self.subtract_end_button,
        ):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_below(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)


class VerificationModePalette(QFrame):
    """Switch between the verification model, calculator, and report preview."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self._selected = 0
        self.setObjectName("verificationModePalette")
        self.setFixedSize(274, 30)
        self.setStyleSheet(
            "QFrame#verificationModePalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 15px; }"
        )
        self._indicator = QFrame(self)
        self._indicator.setObjectName("verificationModeIndicator")
        self._indicator.setStyleSheet(
            "QFrame#verificationModeIndicator { background: #0969da; border: 0; border-radius: 10px; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(0)
        self._buttons: list[QToolButton] = []
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        for index, label in enumerate(("Modelo", "Calculadora", "Memorial")):
            button = QToolButton(self)
            button.setText(label)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedSize(88, 22)
            button.setAccessibleName(label)
            button.setStyleSheet(
                "QToolButton { border: 0; border-radius: 11px; padding: 0; background: transparent; "
                "font-size: 12px; font-weight: 600; }"
                "QToolButton:hover { background: transparent; }"
            )
            button.setChecked(index == self._selected)
            button.clicked.connect(lambda _checked=False, choice=index: self._select(choice))
            self._button_group.addButton(button)
            layout.addWidget(button)
            self._buttons.append(button)
        self._indicator.setGeometry(self._indicator_geometry())
        self._indicator.lower()
        self._update_text()
        self.hide()
        _register_palette_tooltips(self)

    def _indicator_geometry(self) -> QRect:
        return QRect(4 + 88 * self._selected, 5, 86, 20)

    def _update_text(self) -> None:
        for index, button in enumerate(self._buttons):
            color = "#ffffff" if index == self._selected else "#57606a"
            palette = button.palette()
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(color))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
            button.setPalette(palette)
            button.update()

    def _select(self, index: int, *, notify: bool = True) -> None:
        if index == self._selected:
            return
        self._selected = index
        animation = QPropertyAnimation(self._indicator, b"geometry", self)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        animation.setStartValue(self._indicator.geometry())
        animation.setEndValue(self._indicator_geometry())
        animation.start()
        self._indicator_animation = animation
        self._update_text()
        if notify:
            self._window.set_verification_mode(("model", "calculator", "memorial")[index])

    def set_verification_visible(self, visible: bool) -> None:
        if not visible and self._selected != 0:
            self._buttons[0].setChecked(True)
            self._select(0)
        self.setVisible(visible)
        if visible:
            self.reposition()

    def set_mode(self, mode: str) -> None:
        index = ("model", "calculator", "memorial").index(mode)
        self._buttons[index].setChecked(True)
        self._select(index, notify=False)

    def set_memorial_mode(self, active: bool) -> None:
        self.set_mode("memorial" if active else "model")

    def reposition(self) -> None:
        self.adjustSize()
        self._window.verification_top_palette.adjustSize()
        self._window.verification_top_palette.reposition()
        top = self._window.verification_top_palette
        margin = 0 if self._window.isMaximized() else WindowFrame.MARGIN
        x = self._window.width() - self.width() - margin - 24
        y = top.y() + (top.height() - self.height()) // 2
        self.move(x, y)
        self.raise_()


class MemorialTopPalette(QFrame):
    """Chapter selector, memorial settings, and preview zoom controls."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self.setObjectName("memorialTopPalette")
        self.setStyleSheet(
            "QFrame#memorialTopPalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
            "QComboBox { min-height: 30px; padding: 0 8px; border: 0; "
            "border-radius: 6px; background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox QAbstractItemView { border: 1px solid #d0d7de; background: #ffffff; "
            "selection-background-color: #d0d7de; selection-color: #24292f; }"
            "QToolButton { min-width: 30px; min-height: 30px; border: 0; border-radius: 6px; "
            "background: transparent; color: #24292f; }"
            "QToolButton:hover { background: #eaeef2; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 8, 4)
        layout.setSpacing(6)

        self.chapter_selector = SelectorComboBox(self)
        self.chapter_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.chapter_selector.setFixedHeight(30)
        self.chapter_selector.setToolTip("Seções do memorial")
        self.chapter_selector.setAccessibleName("Seções do memorial")
        self.chapter_selector.currentIndexChanged.connect(self._chapter_selected)
        layout.addWidget(self.chapter_selector)

        self.settings_button = QToolButton(self)
        self.settings_button.setFixedSize(30, 30)
        self.settings_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "settings.svg"))
        )
        self.settings_button.setIconSize(QSize(18, 18))
        self.settings_button.setToolTip("Configurar memorial")
        self.settings_button.setAccessibleName("Configurar memorial")
        self.settings_button.clicked.connect(window.open_memorial_settings)
        layout.addWidget(self.settings_button)

        self.zoom_button = QToolButton(self)
        self.zoom_button.setFixedSize(24, 24)
        self.zoom_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "lens.svg"))
        )
        self.zoom_button.setIconSize(QSize(19, 19))
        self.zoom_button.setToolTip("Zoom do memorial")
        self.zoom_button.setProperty("paletteTooltip", "Zoom do memorial")
        self.zoom_button.setAccessibleName("Zoom do memorial")
        self.zoom_button.clicked.connect(self._toggle_zoom_popup)
        layout.addWidget(self.zoom_button)

        self.page_indicator = QLabel("— / —", self)
        self.page_indicator.setAccessibleName("Página atual e total de páginas")
        self.page_indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_indicator.setStyleSheet("color: #24292f; background: transparent; border: none;")
        layout.addWidget(self.page_indicator)

        self.zoom_popup = QFrame(
            window, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
        )
        self.zoom_popup.setObjectName("memorialZoomPopup")
        self.zoom_popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.zoom_popup.setStyleSheet(
            "QFrame#memorialZoomPopup { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
            "QSlider#memorialZoomSlider { background: transparent; }"
            "QSlider#memorialZoomSlider:vertical { min-width: 18px; }"
            "QSlider#memorialZoomSlider::groove:vertical { width: 6px; border-radius: 3px; "
            "background: #d0d7de; }"
            "QSlider#memorialZoomSlider::sub-page:vertical { background: #0969da; border-radius: 2px; }"
            "QSlider#memorialZoomSlider::add-page:vertical { background: #d0d7de; border-radius: 2px; }"
            "QSlider#memorialZoomSlider::handle:vertical { width: 12px; height: 12px; margin: 0 -3px; "
            "border: 2px solid #0969da; border-radius: 6px; background: #ffffff; }"
            "QSlider#memorialZoomSlider::handle:vertical:hover { background: #ddf4ff; }"
        )
        zoom_popup_layout = QVBoxLayout(self.zoom_popup)
        zoom_popup_layout.setContentsMargins(4, 8, 4, 8)
        zoom_popup_layout.setSpacing(0)
        self.zoom_slider = QSlider(Qt.Orientation.Vertical, self.zoom_popup)
        self.zoom_slider.setObjectName("memorialZoomSlider")
        self.zoom_slider.setRange(0, 10)
        self.zoom_slider.setSingleStep(1)
        self.zoom_slider.setPageStep(1)
        self.zoom_slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
        self.zoom_slider.setTickInterval(1)
        self.zoom_slider.setValue(10)
        self.zoom_slider.setInvertedAppearance(True)
        self.zoom_slider.setFixedWidth(18)
        self.zoom_slider.setFixedHeight(144)
        self.zoom_slider.setAccessibleName("Zoom do memorial")
        self.zoom_slider.setAccessibleDescription("Níveis de 30% a 80% da largura da área")
        self.zoom_slider.setEnabled(False)
        self.zoom_slider.valueChanged.connect(self._zoom_changed)
        zoom_popup_layout.addWidget(self.zoom_slider, 0, Qt.AlignmentFlag.AlignHCenter)

        preview = window.structure_report_preview
        preview.position_changed.connect(self._sync_position)
        preview.document_ready.connect(self._schedule_chapter_refresh)
        preview.document_unavailable.connect(self.clear_document_state)
        self.hide()
        _standardize_palette_button_sizes(self)
        _register_palette_tooltips(self)

    def _sync_position(self, page: int, offset: float) -> None:
        preview = self._window.structure_report_preview
        total = preview.pdf_document.pageCount()
        if not total or not self.chapter_selector.count():
            return
        self.page_indicator.setText(f"{page + 1} / {total}")
        # At the end, the last heading may never reach the viewport's top.
        bar = preview.scroll_area.verticalScrollBar()
        limit = float("inf") if bar.maximum() and bar.value() == bar.maximum() else offset + 1.0
        best = (0, 0.0)
        selected = 0
        for index in range(1, self.chapter_selector.count()):
            start, location = self.chapter_selector.itemData(index)
            destination = (start, max(0.0, location.y()))
            if best < destination <= (page, limit):
                best, selected = destination, index
        with QSignalBlocker(self.chapter_selector):
            self.chapter_selector.setCurrentIndex(selected)

    def _chapter_selected(self, index: int) -> None:
        destination = self.chapter_selector.itemData(index)
        if isinstance(destination, tuple) and len(destination) == 2:
            page, location = destination
            self._window.structure_report_preview.go_to_location(int(page), location)

    @staticmethod
    def _zoom_percent_for_position(position: int) -> int:
        return 30 + max(0, min(10, int(position))) * 5

    @staticmethod
    def _zoom_position_for_percent(percent: int) -> int:
        return round((max(30, min(80, int(percent))) - 30) / 5)

    def _zoom_changed(self, position: int) -> None:
        value = self._zoom_percent_for_position(position)
        self.zoom_slider.setToolTip("Zoom do memorial")
        preview = self._window.structure_report_preview
        if preview._has_document:
            preview.set_zoom_percent(value)

    def _toggle_zoom_popup(self) -> None:
        if not self.zoom_slider.isEnabled():
            return
        if self.zoom_popup.isVisible():
            self.zoom_popup.hide()
            return
        self._position_zoom_popup()
        self.zoom_popup.show()
        self.zoom_popup.raise_()

    def _position_zoom_popup(self) -> None:
        self.zoom_popup.setFixedWidth(max(56, self.height()))
        self.zoom_popup.adjustSize()
        anchor = self.zoom_button.mapToGlobal(
            QPoint(self.zoom_button.width() // 2, self.zoom_button.height() + 10)
        )
        x = anchor.x() - self.zoom_popup.width() // 2
        y = anchor.y()
        screen = QApplication.screenAt(anchor)
        if screen is not None:
            bounds = screen.availableGeometry()
            x = max(bounds.left(), min(x, bounds.right() - self.zoom_popup.width() + 1))
            y = max(bounds.top(), min(y, bounds.bottom() - self.zoom_popup.height() + 1))
        self.zoom_popup.move(x, y)

    def refresh_chapters(self) -> None:
        preview = self._window.structure_report_preview
        chapters = preview.chapter_bookmarks()
        self.chapter_selector.blockSignals(True)
        self.chapter_selector.clear()
        self.chapter_selector.addItem("Capa", (0, QPointF()))
        summary = next(
            (chapter for chapter in chapters
             if chapter[0].strip().casefold().replace("á", "a") == "sumario"),
            None,
        )
        summary_page = (
            summary[1] if summary is not None else
            min(1, max(0, preview.pdf_document.pageCount() - 1))
        )
        summary_location = summary[2] if summary is not None else QPointF()
        self.chapter_selector.addItem("Sumário", (summary_page, summary_location))
        for title, page, location in chapters:
            if title.strip().casefold().replace("á", "a") == "sumario":
                continue
            self.chapter_selector.addItem(title, (page, location))
        self.chapter_selector.setCurrentIndex(0)
        self.chapter_selector.setEnabled(preview._has_document)
        self.chapter_selector.blockSignals(False)
        digits = len(str(preview.pdf_document.pageCount()))
        self.page_indicator.setFixedWidth(self.page_indicator.fontMetrics().horizontalAdvance(
            "8" * digits + " / " + "8" * digits
        ) + 8)
        self._sync_position(*preview.reading_position())
        value = preview.zoom_percent()
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(self._zoom_position_for_percent(value))
        self.zoom_slider.blockSignals(False)
        self.zoom_slider.setEnabled(preview._has_document)
        self.adjustSize()
        if self.isVisible():
            self.reposition()

    def _schedule_chapter_refresh(self) -> None:
        QTimer.singleShot(0, self.refresh_chapters)

    def clear_document_state(self) -> None:
        self.page_indicator.setText("— / —")
        self.chapter_selector.blockSignals(True)
        self.chapter_selector.clear()
        self.chapter_selector.setEnabled(False)
        self.chapter_selector.blockSignals(False)
        self.zoom_slider.setEnabled(False)
        self.adjustSize()
        if self.isVisible():
            self.reposition()

    def set_memorial_visible(self, visible: bool) -> None:
        if not visible:
            self.zoom_popup.hide()
        self.setVisible(visible)
        if visible:
            self.reposition()

    def reposition(self) -> None:
        self.adjustSize()
        top = self._window.verification_top_palette
        top.adjustSize()
        top.reposition()
        self.setFixedHeight(top.height())
        self.move((self._window.width() - self.width()) // 2, top.y())
        self.raise_()
        if self.zoom_popup.isVisible():
            self._position_zoom_popup()


class DetailingModePalette(QFrame):
    """Mode switch anchored at the upper-right of the detailing workspace."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self._selected = 0
        self.setObjectName("detailingModePalette")
        self.setFixedSize(186, 30)
        self.setStyleSheet(
            "QFrame#detailingModePalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 15px; }"
        )
        self._indicator = QFrame(self)
        self._indicator.setObjectName("detailingModeIndicator")
        self._indicator.setStyleSheet(
            "QFrame#detailingModeIndicator { background: #0969da; border: 0; border-radius: 10px; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(0)
        self._buttons: list[QToolButton] = []
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        for index, label in enumerate(("Modelo", "Projeto")):
            button = QToolButton(self)
            button.setText(label)
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setFixedSize(88, 22)
            button.setAccessibleName(label)
            button.setStyleSheet(
                "QToolButton { border: 0; border-radius: 11px; padding: 0; background: transparent; "
                "font-size: 12px; font-weight: 600; }"
                "QToolButton:hover { background: transparent; }"
            )
            button.setChecked(index == self._selected)
            button.clicked.connect(lambda _checked=False, choice=index: self._select(choice))
            self._button_group.addButton(button)
            layout.addWidget(button)
            self._buttons.append(button)
        self._indicator.setGeometry(self._indicator_geometry())
        self._indicator.lower()
        self._update_text()
        self.hide()

        _register_palette_tooltips(self)

    def _indicator_geometry(self) -> QRect:
        return QRect(4 + 88 * self._selected, 5, 86, 20)

    def _update_text(self) -> None:
        for index, button in enumerate(self._buttons):
            color = "#ffffff" if index == self._selected else "#57606a"
            palette = button.palette()
            palette.setColor(QPalette.ColorRole.ButtonText, QColor(color))
            palette.setColor(QPalette.ColorRole.WindowText, QColor(color))
            button.setPalette(palette)
            button.update()

    def _select(self, index: int) -> None:
        if index == self._selected:
            return
        self._selected = index
        animation = QPropertyAnimation(self._indicator, b"geometry", self)
        animation.setDuration(160)
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        animation.setStartValue(self._indicator.geometry())
        animation.setEndValue(self._indicator_geometry())
        animation.start()
        self._indicator_animation = animation
        self._update_text()
        self._window.set_detailing_project_mode(index == 1)

    def set_detailing_visible(self, visible: bool) -> None:
        if not visible and self._selected == 1:
            self._buttons[0].setChecked(True)
            self._select(0)
        self.setVisible(visible)
        if visible:
            self.reposition()

    def set_project_mode(self, active: bool) -> None:
        index = int(bool(active))
        self._buttons[index].setChecked(True)
        self._select(index)

    def reposition(self) -> None:
        self.adjustSize()
        self._window.detailing_top_palette.adjustSize()
        self._window.detailing_top_palette.reposition()
        top = self._window.detailing_top_palette
        margin = 0 if self._window.isMaximized() else WindowFrame.MARGIN
        x = self._window.width() - self.width() - margin - 24
        y = top.y() + (top.height() - self.height()) // 2
        self.move(x, y)
        self.raise_()


class ProjectSheetsPalette(QFrame):
    """Sheet selector and controls shown in project view mode."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self._sheet_names = ["01 - Folha Geral"]
        self._project_settings = default_project_settings()
        self._sheet_settings = {
            self._sheet_names[0]: default_project_sheet_settings(self._sheet_names[0]),
        }
        self._sheet_views: dict[str, list[dict]] = {self._sheet_names[0]: []}
        self._sheet_texts: dict[str, list[dict]] = {self._sheet_names[0]: []}
        self._sheet_lines: dict[str, list[dict]] = {self._sheet_names[0]: []}
        self.setObjectName("projectSheetsPalette")
        self.setStyleSheet(
            "QFrame#projectSheetsPalette { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
            "QComboBox { min-width: 300px; min-height: 30px; padding: 0 8px; border: 0; "
            "border-radius: 6px; background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox QAbstractItemView { border: 1px solid #d0d7de; background: #ffffff; "
            "selection-background-color: #d0d7de; selection-color: #24292f; }"
            "QToolButton { min-width: 30px; min-height: 30px; border: 0; border-radius: 6px; "
            "background: transparent; color: #24292f; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:disabled { color: #afb8c1; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self.sheet_selector = SelectorComboBox(self)
        self.sheet_selector.setToolTip("Folha de projeto")
        self.sheet_selector.setAccessibleName("Folha de projeto")
        self.sheet_selector.addItems(self._sheet_names)
        self.sheet_selector.currentTextChanged.connect(self._on_sheet_selected)
        layout.addWidget(self.sheet_selector)
        self.settings_button = self._action_button(
            "settings.svg", "Configurar projeto", window.open_project_sheet_settings,
        )
        self.settings_button.setEnabled(True)
        layout.addWidget(self.settings_button)
        self.identify_button = self._action_button(
            "tag.svg", "Identificador de elemento", window.start_project_view_identification,
        )
        self.identify_button.setEnabled(True)
        self.detail_identifier_button = self._action_button(
            "detail-identifier.svg", "Identificador de detalhe",
            window.start_project_detail_identifier,
        )
        self.detail_identifier_button.setIconSize(QSize(21, 21))
        self.section_button = self._action_button(
            "section-cut.svg", "Corte", window.start_project_section,
        )
        self.section_button.setIconSize(QSize(21, 21))
        self.elevation_identifier_button = self._action_button(
            "elevation-identifier.svg", "Identificador de elevação",
            window.start_project_elevation_identifier,
        )
        self.elevation_identifier_button.setIconSize(QSize(21, 21))
        self.hide_view_elements_button = self._action_button(
            "lightbulb-off.svg", "Ocultar elemento",
            lambda: window.start_project_sheet_visibility("hide"),
        )
        self.reveal_view_elements_button = self._action_button(
            "lightbulb.svg", "Reexibir elemento",
            lambda: window.start_project_sheet_visibility("reveal"),
        )
        self.reveal_all_view_elements_button = self._action_button(
            "lightbulb-all.svg", "Reexibir todos elementos",
            lambda: window.start_project_sheet_visibility("reveal_all"),
        )
        self.weld_button = self._action_button(
            "weld.svg", "Marca de solda", window.start_project_weld,
        )
        self.weld_button.setIconSize(QSize(21, 21))
        self.member_break_button = self._action_button(
            "member-break.svg", "Zig-zag", window.start_project_member_break,
        )
        self.member_break_button.setIconSize(QSize(21, 21))
        self.dimension_button = self._action_button(
            "dimension.svg", "Cota alinhada", window.start_project_view_dimension,
        )
        self.dimension_button.setIconSize(QSize(21, 21))
        self.orthogonal_dimension_button = self._action_button(
            "dimension-orthogonal.svg", "Cota ortogonal",
            window.start_project_view_orthogonal_dimension,
        )
        self.orthogonal_dimension_button.setIconSize(QSize(21, 21))
        self.angular_dimension_button = self._action_button(
            "dimension-angular.svg", "Cota angular", window.start_project_view_angular_dimension,
        )
        self.level_dimension_button = self._action_button(
            "dimension-level.svg", "Cota de nível", window.start_project_view_level_dimension,
        )
        self.angular_dimension_button.setIconSize(QSize(21, 21))
        self.level_dimension_button.setIconSize(QSize(21, 21))
        self.sheet_text_button = self._action_button(
            "square-text.svg", "Inserir texto na folha", window.start_project_sheet_text,
        )
        self.sheet_text_button.setIconSize(QSize(21, 21))
        self.sheet_table_button = self._action_button(
            "insert-table.svg", "Inserir tabela", window.open_project_sheet_tables,
        )
        self.sheet_table_button.setIconSize(QSize(21, 21))
        self.sheet_line_button = self._action_button(
            "draw-line.svg", "Desenhar linha na folha", window.start_project_sheet_line,
        )
        self.sheet_line_button.setIconSize(QSize(21, 21))
        self.sheet_rectangle_button = self._action_button(
            "draw-rectangle.svg", "Desenhar retângulo na folha", window.start_project_sheet_rectangle,
        )
        self.sheet_rectangle_button.setIconSize(QSize(21, 21))
        self.sheet_circle_button = self._action_button(
            "draw-circle.svg", "Desenhar círculo na folha", window.start_project_sheet_circle,
        )
        self.sheet_circle_button.setIconSize(QSize(21, 21))
        self.sheet_image_button = self._action_button(
            "image.svg", "Inserir imagem na folha", window.start_project_sheet_image,
        )
        self.sheet_image_button.setIconSize(QSize(21, 21))
        self.manage_views_button = self._action_button(
            "scan-square.svg", "Adicionar vistas", window.open_detailing_views,
        )
        self.manage_views_button.setIconSize(QSize(21, 21))
        layout.addWidget(self.manage_views_button)
        self.component_details_button = self._action_button(
            "component.svg", "Adicionar detalhe",
            window.open_component_details,
        )
        self.component_details_button.setIconSize(QSize(21, 21))
        layout.addWidget(self.component_details_button)
        self.visibility_group_button = self._group_button("lightbulb.svg", "Visualização", (
            self.hide_view_elements_button, self.reveal_view_elements_button, self.reveal_all_view_elements_button,
        ))
        self.model_elements_group_button = self._group_button("tag.svg", "Elementos do modelo", (
            self.identify_button, self.detail_identifier_button, self.section_button,
            self.elevation_identifier_button, self.member_break_button, self.weld_button,
        ))
        self.dimensions_group_button = self._group_button("dimension.svg", "Cotas", (
            self.dimension_button, self.orthogonal_dimension_button, self.angular_dimension_button, self.level_dimension_button,
        ))
        self.drawing_group_button = self._group_button("draw-line.svg", "Desenho", (
            self.sheet_line_button, self.sheet_rectangle_button, self.sheet_circle_button,
        ))
        self.insert_group_button = self._group_button("image.svg", "Inserir", (
            self.sheet_image_button, self.sheet_text_button, self.sheet_table_button,
        ))
        layout.addWidget(self.visibility_group_button)
        layout.addWidget(self.model_elements_group_button)
        layout.addWidget(self.dimensions_group_button)
        layout.addWidget(self.drawing_group_button)
        layout.addWidget(self.insert_group_button)
        self._on_sheet_selected(self.sheet_selector.currentText())
        self.hide()

        _register_palette_tooltips(self)

    def _action_button(self, icon_filename: str, tooltip: str, callback) -> QToolButton:
        button = QToolButton(self)
        button.setFixedSize(30, 30)
        button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon_filename)))
        button.setIconSize(QSize(17, 17))
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        button.clicked.connect(callback)
        return button

    def _group_button(self, icon_filename: str, tooltip: str, tools) -> QToolButton:
        button = self._action_button(icon_filename, tooltip, lambda: None)
        button.setIconSize(QSize(21, 21))
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        menu = QMenu(button)
        menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        menu.setStyleSheet(
            "QMenu { background: #ffffff; border: 1px solid #d0d7de; padding: 5px; color: #24292f; }"
            "QMenu::item { padding: 7px 28px 7px 10px; }"
            "QMenu::item:selected { background: #eaeef2; }"
            "QMenu::item:disabled { color: #8c959f; }"
        )
        for tool in tools:
            tool.setProperty("paletteMenuItem", True)
            action = menu.addAction(tool.icon(), tool.toolTip())
            action.triggered.connect(tool.click)
            tool.hide()
        button.setMenu(menu)
        return button

    def set_project_mode(self, active: bool) -> None:
        self.setVisible(active)
        if active:
            self.reposition()

    def restore_detailing_state(self, state: dict | None) -> None:
        state = state if isinstance(state, dict) else {}
        names = state.get("sheet_names", [])
        names = [name for name in names if isinstance(name, str) and name.strip()]
        if not names:
            names = ["01 - Folha Geral"]
        raw_settings = state.get("sheet_settings", {})
        raw_views = state.get("sheet_views", {})
        raw_texts = state.get("sheet_texts", {})
        raw_lines = state.get("sheet_lines", {})
        self._sheet_names = list(names)
        self._sheet_settings = {}
        self._sheet_views = {}
        for name in names:
            settings = default_project_sheet_settings(name)
            if isinstance(raw_settings, dict) and isinstance(raw_settings.get(name), dict):
                saved = raw_settings[name]
                settings.update(saved)
                settings["visible_fields"] = {
                    **default_project_sheet_settings(name)["visible_fields"],
                    **saved.get("visible_fields", {}),
                }
            self._sheet_settings[name] = settings
            saved_views = raw_views.get(name, []) if isinstance(raw_views, dict) else []
            self._sheet_views[name] = [
                dict(view) for view in saved_views if isinstance(view, dict)
            ] if isinstance(saved_views, list) else []
            texts = raw_texts.get(name, []) if isinstance(raw_texts, dict) else []
            lines = raw_lines.get(name, []) if isinstance(raw_lines, dict) else []
            self._sheet_texts[name] = [dict(item) for item in texts if isinstance(item, dict)] if isinstance(texts, list) else []
            self._sheet_lines[name] = [dict(item) for item in lines if isinstance(item, dict)] if isinstance(lines, list) else []
        project_settings = default_project_settings()
        saved_project_settings = state.get("project_settings", {})
        if isinstance(saved_project_settings, dict):
            project_settings.update(saved_project_settings)
        self._project_settings = project_settings
        self.sheet_selector.blockSignals(True)
        self.sheet_selector.clear()
        self.sheet_selector.addItems(self._sheet_names)
        active_sheet = state.get("active_sheet")
        active_index = self._sheet_names.index(active_sheet) if active_sheet in self._sheet_names else 0
        self.sheet_selector.setCurrentIndex(active_index)
        self.sheet_selector.blockSignals(False)
        has_sheets = bool(self._sheet_names)
        self.sheet_selector.setEnabled(has_sheets)
        self.settings_button.setEnabled(True)
        self._on_sheet_selected(self.sheet_selector.currentText())

    def _on_sheet_selected(self, sheet_name: str) -> None:
        self._window.refresh_project_sheet_views(sheet_name)
        settings = self._sheet_settings.get(sheet_name)
        if settings is not None:
            self._window.project_sheet_workspace.set_sheet_settings(
                sheet_name, settings, self._project_settings, len(self._sheet_names),
            )
            self._window.project_sheet_workspace.set_sheet_views(
                self._sheet_views.get(sheet_name, ()), clear_selection=True,
            )
            self._window.project_sheet_workspace.set_sheet_annotations(
                self._sheet_texts.get(sheet_name, ()), self._sheet_lines.get(sheet_name, ()),
            )
        else:
            self._window.project_sheet_workspace.set_sheet_settings(
                "", default_project_sheet_settings(""), self._project_settings,
                len(self._sheet_names),
            )
            self._window.project_sheet_workspace.set_sheet_views((), clear_selection=True)
            self._window.project_sheet_workspace.set_sheet_annotations((), ())

    def add_view_to_active_sheet(self, view: dict) -> None:
        sheet_name = self.sheet_selector.currentText()
        if not sheet_name:
            return
        self._sheet_views.setdefault(sheet_name, []).append(view)
        self._window.project_sheet_workspace.set_sheet_views(self._sheet_views[sheet_name])
        self._window.project_sheet_workspace.select_view(len(self._sheet_views[sheet_name]) - 1)
        self._window._store_detailing_state()

    def remove_view_from_active_sheet(self, index: int) -> None:
        sheet_name = self.sheet_selector.currentText()
        views = self._sheet_views.get(sheet_name, [])
        if not 0 <= index < len(views):
            return
        views.pop(index)
        self._window.project_sheet_workspace.set_sheet_views(views, clear_selection=True)
        self._window._store_detailing_state()

    def remove_component_detail_group_from_active_sheet(self, group_id: str) -> None:
        sheet_name = self.sheet_selector.currentText()
        views = self._sheet_views.get(sheet_name, [])
        remaining = [
            view for view in views
            if not isinstance(view.get("component_detail_group"), dict)
            or str(view["component_detail_group"].get("id")) != str(group_id)
        ]
        if len(remaining) == len(views):
            return
        self._sheet_views[sheet_name] = remaining
        self._window.project_sheet_workspace.set_sheet_views(remaining, clear_selection=True)
        self._window._store_detailing_state()

    def reposition(self) -> None:
        self.adjustSize()
        top = self._window.detailing_top_palette
        top.adjustSize()
        top.reposition()
        self.setFixedHeight(top.height())
        self.move((self._window.width() - self.width()) // 2, top.y())
        self.raise_()

    def _sheet_name_dialog(
        self, title: str = "Adicionar folha", current_name: str = "",
    ) -> tuple[bool, str]:
        dialog = QInputDialog(self._window)
        dialog.setWindowTitle(title)
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setLabelText("Nome da folha:")
        dialog.setTextValue(current_name)
        dialog.setOkButtonText("Salvar" if current_name else "Adicionar")
        dialog.setCancelButtonText("Cancelar")
        dialog.setStyleSheet(
            "QInputDialog { background: #ffffff; border: 0; }"
            "QLabel { color: #57606a; }"
            "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; "
            "padding: 2px 9px; background: #ffffff; }"
            "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; "
            "background: #f6f8fa; color: #57606a; }"
            "QPushButton:hover { background: #eaeef2; }"
        )
        for button in dialog.findChildren(QPushButton):
            button.setIcon(QIcon())
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return accepted, dialog.textValue().strip()

    def _add_sheet(self) -> None:
        accepted, name = self._sheet_name_dialog()
        if not accepted or not name:
            return
        if any(sheet.partition(" - ")[2] == name for sheet in self._sheet_names):
            QMessageBox.warning(self._window, "Adicionar folha", "Já existe uma folha com esse nome.")
            return
        next_index = max(
            (int(sheet[:2]) for sheet in self._sheet_names if sheet[:2].isdigit()),
            default=0,
        ) + 1
        sheet_label = f"{next_index:02d} - {name}"
        self._sheet_names.append(sheet_label)
        self._sheet_settings[sheet_label] = default_project_sheet_settings(sheet_label)
        self._sheet_views[sheet_label] = []
        self._sheet_texts[sheet_label] = []
        self._sheet_lines[sheet_label] = []
        self.sheet_selector.addItem(sheet_label)
        self.sheet_selector.setCurrentText(sheet_label)
        self.sheet_selector.setEnabled(True)
        self.settings_button.setEnabled(True)
        self._window._store_detailing_state()

    def _rename_sheet(self, sheet_label: str | None = None) -> str | None:
        index = (
            self._sheet_names.index(sheet_label)
            if sheet_label in self._sheet_names
            else self.sheet_selector.currentIndex()
        )
        if index < 0 or index >= len(self._sheet_names):
            return None
        old_label = self._sheet_names[index]
        old_name = old_label.partition(" - ")[2]
        accepted, name = self._sheet_name_dialog("Renomear folha", old_name)
        if not accepted or not name or name == old_name:
            return None
        if any(
            index_other != index and sheet.partition(" - ")[2] == name
            for index_other, sheet in enumerate(self._sheet_names)
        ):
            QMessageBox.warning(self._window, "Renomear folha", "Já existe uma folha com esse nome.")
            return None
        index_label = old_label.partition(" - ")[0]
        new_label = f"{index_label} - {name}"
        settings = self._sheet_settings.pop(old_label)
        settings["subject"] = name
        self._sheet_settings[new_label] = settings
        self._sheet_views[new_label] = self._sheet_views.pop(old_label, [])
        self._sheet_texts[new_label] = self._sheet_texts.pop(old_label, [])
        self._sheet_lines[new_label] = self._sheet_lines.pop(old_label, [])
        self._sheet_names[index] = new_label
        self.sheet_selector.setItemText(index, new_label)
        if self.sheet_selector.currentIndex() == index:
            self._on_sheet_selected(new_label)
        self._window._store_detailing_state()
        return new_label

    def reorder_sheet(self, sheet_label: str, requested_number: str) -> str:
        if sheet_label not in self._sheet_names:
            return sheet_label
        old_index = self._sheet_names.index(sheet_label)
        ordered = [
            (
                label.partition(" - ")[2],
                self._sheet_settings[label],
                self._sheet_views.get(label, []),
                self._sheet_texts.get(label, []),
                self._sheet_lines.get(label, []),
            )
            for label in self._sheet_names
        ]
        selected = ordered.pop(old_index)
        new_index = max(0, min(int(requested_number) - 1, len(ordered)))
        ordered.insert(new_index, selected)

        self._sheet_names = []
        self._sheet_settings = {}
        self._sheet_views = {}
        self._sheet_texts = {}
        self._sheet_lines = {}
        for index, (title, settings, views, texts, lines) in enumerate(ordered, start=1):
            label = f"{index:02d} - {title}"
            settings["sheet_number"] = f"{index:02d}"
            self._sheet_names.append(label)
            self._sheet_settings[label] = settings
            self._sheet_views[label] = views
            self._sheet_texts[label] = texts
            self._sheet_lines[label] = lines

        self.sheet_selector.blockSignals(True)
        self.sheet_selector.clear()
        self.sheet_selector.addItems(self._sheet_names)
        self.sheet_selector.setCurrentIndex(new_index)
        self.sheet_selector.blockSignals(False)
        selected_label = self._sheet_names[new_index]
        self._on_sheet_selected(selected_label)
        self._window._store_detailing_state()
        return selected_label

    def _remove_sheet(self) -> None:
        name = self.sheet_selector.currentText()
        if not name:
            return
        if not self._window.confirm_remove_project_sheet(name):
            return
        index = self.sheet_selector.currentIndex()
        self._sheet_names.pop(index)
        self._sheet_settings.pop(name, None)
        self._sheet_views.pop(name, None)
        self._sheet_texts.pop(name, None)
        self._sheet_lines.pop(name, None)
        self.sheet_selector.removeItem(index)
        has_sheets = bool(self._sheet_names)
        self.sheet_selector.setEnabled(has_sheets)
        self.settings_button.setEnabled(True)
        if not has_sheets:
            self._on_sheet_selected("")
        else:
            current_index = self.sheet_selector.currentIndex()
            current_label = self._sheet_names[current_index]
            self.reorder_sheet(current_label, f"{current_index + 1:02d}")
        self._window._store_detailing_state()


class TopIconPalette(QFrame):
    """Small floating icon palette centered above the 3D viewport."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.setObjectName("topIconPalette")
        self.setStyleSheet("QFrame#topIconPalette { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px; }")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self._tooltip = PaletteTooltip(window)
        self._visibility_buttons: dict[str, QToolButton] = {}
        self._solid_node_states: dict[str, tuple[bool, bool]] | None = None
        self._window = window
        self.identifier_group_button, self.identifier_group_menu = self._create_popup_group(
            "tag.svg", "Identificadores"
        )
        self.geometry_options_button, self.geometry_options_menu = self._create_popup_group(
            "axis-3d.svg", "Opções de geometria"
        )
        self.scene_options_button, self.scene_options_menu = self._create_popup_group(
            "hash.svg", "Opções de cena"
        )
        self.member_tools_button, self.member_tools_menu = self._create_popup_group(
            "member-spline.svg", "Barras"
        )
        self.plate_tools_button, self.plate_tools_menu = self._create_popup_group(
            "plate.svg", "Placas"
        )
        group_buttons = {
            "grid": self.scene_options_button,
            "node": self.identifier_group_button,
            "bar": self.identifier_group_button,
            "plate": self.identifier_group_button,
            "axes": self.geometry_options_button,
            "releases": self.geometry_options_button,
            "semirigid": self.geometry_options_button,
            "supports": self.geometry_options_button,
            "components": self.geometry_options_button,
        }
        group_menus = {
            "grid": self.scene_options_menu,
            "node": self.identifier_group_menu,
            "bar": self.identifier_group_menu,
            "plate": self.identifier_group_menu,
            "axes": self.geometry_options_menu,
            "releases": self.geometry_options_menu,
            "semirigid": self.geometry_options_menu,
            "supports": self.geometry_options_menu,
            "components": self.geometry_options_menu,
        }
        self._added_popup_groups: set[QToolButton] = set()
        for filename, tooltip, kind in (("hash.svg", "Planos", "grid"),
                                        ("reference-axes.svg", "Eixos", "reference-axes"),
                                        ("box.svg", "Seções", "solid"),
                                        ("node-circle.svg", "Nós", "nodes"),
                                        ("dot-n.svg", "Identificadores dos nós", "node"),
                                        ("minus-m.svg", "Identificadores das barras", "bar"),
                                        ("square-p.svg", "Identificadores das placas", "plate"),
                                        ("axis-3d.svg", "Eixos locais", "axes"),
                                        ("release.svg", "Vinculações", "releases"),
                                        ("elastic-support.svg", "Flexibilização dos vínculos", "semirigid"),
                                        ("support-3d.svg", "Apoios dos nós", "supports"),
                                        ("component.svg", "Componente", "components")):
            button = QToolButton(self)
            button.setFixedSize(24, 24)
            button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / filename)))
            button.setIconSize(QSize(19, 19))
            command = {
                "grid": "GRID",
                "reference-axes": "AXES",
                "node": "NODELABELS",
                "bar": "MEMBERLABELS",
                "plate": "PLATELABELS",
                "axes": "LOCALAXES",
                "nodes": "NODES",
                "solid": "SOLIDS",
                "releases": "RELEASES",
                "semirigid": "SEMIRIGID",
                "supports": "SUPPORTS",
                "components": "COMPONENTS",
            }[kind]
            palette_tooltip = _command_tooltip(tooltip, command)
            button.setToolTip(palette_tooltip)
            button.setProperty("paletteTooltip", palette_tooltip)
            button.setAccessibleName(tooltip)
            button.installEventFilter(self)
            button.setCheckable(True)
            button.setChecked(kind != "solid")
            if kind == "grid":
                button.toggled.connect(window.scene.set_grid_visible)
            elif kind == "reference-axes":
                button.toggled.connect(window.scene.set_reference_axes_visible)
            elif kind == "nodes":
                button.toggled.connect(self._on_node_visibility_toggled)
            elif kind == "axes":
                button.toggled.connect(window.scene.set_local_axes_visible)
            elif kind == "solid":
                button.toggled.connect(self._on_solid_visibility_toggled)
            elif kind == "releases":
                button.toggled.connect(window.scene.set_member_releases_visible)
            elif kind == "semirigid":
                button.toggled.connect(window.scene.set_semirigid_links_visible)
            elif kind == "supports":
                button.toggled.connect(window.scene.set_node_supports_visible)
            elif kind == "components":
                button.toggled.connect(window.scene.set_node_components_visible)
            elif kind == "node":
                button.toggled.connect(
                    lambda visible: window._apply_mcp_view_change("node_labels_visible", visible)
                )
            elif kind == "bar":
                button.toggled.connect(
                    lambda visible: window._apply_mcp_view_change("member_labels_visible", visible)
                )
            elif kind == "plate":
                button.toggled.connect(
                    lambda visible: window._apply_mcp_view_change("plate_labels_visible", visible)
                )
            else:
                button.toggled.connect(lambda visible, element_kind=kind:
                                       window.scene.set_labels_visible(element_kind, visible))
            button.setStyleSheet(
                "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
                "QToolButton:hover { background: #eaeef2; }"
                "QToolButton:checked { background: #d0d7de; }"
                "QToolButton:pressed { background: #afb8c1; }"
            )
            group_button = group_buttons.get(kind)
            if kind == "reference-axes":
                button.hide()
            elif group_button is not None:
                if (
                    group_button is not self.scene_options_button
                    and group_button not in self._added_popup_groups
                ):
                    layout.addWidget(group_button)
                    self._added_popup_groups.add(group_button)
                self._add_menu_item(group_menus[kind], button, tooltip, toggle=True)
                button.hide()
                if kind == "axes" and self.scene_options_button not in self._added_popup_groups:
                    layout.addWidget(self.scene_options_button)
                    self._added_popup_groups.add(self.scene_options_button)
            else:
                layout.addWidget(button)
            self._visibility_buttons[kind] = button

        scene_button = QToolButton(self)
        scene_button.setFixedSize(24, 24)
        self._scene_icons = {
            False: QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "eye-closed.svg")),
            True: QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "eye.svg")),
        }
        scene_button.setIcon(self._scene_icons[False])
        scene_button.setIconSize(QSize(19, 19))
        scene_tooltip = "Visibilidade"
        scene_button.setToolTip(scene_tooltip)
        scene_button.setProperty("paletteTooltip", scene_tooltip)
        scene_button.setAccessibleName("Visibilidade")
        scene_button.setCheckable(True)
        scene_button.setChecked(False)
        scene_button.toggled.connect(self._on_scene_toggled)
        scene_button.installEventFilter(self)
        scene_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(scene_button)
        self.scene_button = scene_button
        self.scene_palette = QFrame(window)
        self.scene_palette.setObjectName("scenePalette")
        self.scene_palette.setStyleSheet(
            "QFrame#scenePalette { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px; }"
            "QComboBox { min-width: 120px; min-height: 30px; padding: 0 8px; border: 0; "
            "border-radius: 6px; background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox QAbstractItemView { border: 1px solid #d0d7de; background: #ffffff; "
            "selection-background-color: #d0d7de; selection-color: #24292f; }"
            "QToolButton { min-width: 30px; min-height: 30px; border: 0; border-radius: 6px; "
            "background: transparent; color: #24292f; }"
            "QToolButton:hover { background: #eaeef2; }"
        )
        scene_palette_layout = QHBoxLayout(self.scene_palette)
        scene_palette_layout.setContentsMargins(4, 4, 4, 4)
        scene_palette_layout.setSpacing(6)
        self.scene_view_selector = SelectorComboBox(self.scene_palette)
        self.scene_view_selector.setFixedHeight(30)
        self.scene_view_selector.addItem("Completo")
        self.scene_view_selector.setToolTip("Vista da cena")
        self.scene_view_selector.setAccessibleName("Vista da cena")
        self.scene_view_selector.currentTextChanged.connect(self._on_scene_view_selected)
        scene_palette_layout.addWidget(self.scene_view_selector)
        self.add_scene_view_button = self._scene_view_action_button(
            "plus.svg", "Adicionar vista", self._add_scene_view
        )
        scene_palette_layout.addWidget(self.add_scene_view_button)
        self.remove_scene_view_button = self._scene_view_action_button(
            "minus.svg", "Remover vista", self._remove_scene_view
        )
        scene_palette_layout.addWidget(self.remove_scene_view_button)
        self.rename_scene_view_button = self._scene_view_action_button(
            "pencil.svg", "Renomear vista", self._rename_scene_view
        )
        scene_palette_layout.addWidget(self.rename_scene_view_button)

        scene_separator = QFrame(self.scene_palette)
        scene_separator.setFrameShape(QFrame.Shape.VLine)
        scene_separator.setFrameShadow(QFrame.Shadow.Plain)
        scene_separator.setFixedHeight(18)
        scene_separator.setStyleSheet("QFrame { color: #d0d7de; }")
        scene_palette_layout.addWidget(scene_separator, 0, Qt.AlignmentFlag.AlignVCenter)

        self.hide_scene_items_button = self._scene_view_action_button(
            "lightbulb-off.svg", "Ocultar", window.start_scene_hide_selection
        )
        scene_palette_layout.addWidget(self.hide_scene_items_button)
        self.show_hidden_items_button = self._scene_view_action_button(
            "lightbulb.svg", "Reexibir", window.start_scene_reveal_selection
        )
        scene_palette_layout.addWidget(self.show_hidden_items_button)
        self.show_all_button = self._scene_view_action_button(
            "lightbulb-all.svg", "Reexibir tudo", window.show_all_scene_members
        )
        scene_palette_layout.addWidget(self.show_all_button)
        self._update_scene_view_actions()
        self.scene_palette.hide()

        configure_axes_button = QToolButton(self)
        configure_axes_button.setFixedSize(24, 24)
        configure_axes_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "axis-configuration.svg"))
        )
        configure_axes_button.setIconSize(QSize(19, 19))
        configure_axes_tooltip = _command_tooltip("Eixos", "CONFIGAXES")
        configure_axes_button.setToolTip(configure_axes_tooltip)
        configure_axes_button.setProperty("paletteTooltip", configure_axes_tooltip)
        configure_axes_button.setAccessibleName("Eixos")
        configure_axes_button.setCheckable(True)
        configure_axes_button.clicked.connect(window.toggle_axes_panel)
        configure_axes_button.installEventFilter(self)
        configure_axes_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        self.configure_axes_button = configure_axes_button
        self._add_menu_item(self.scene_options_menu, configure_axes_button, configure_axes_button.accessibleName())
        configure_axes_button.hide()

        configure_reference_button = QToolButton(self)
        configure_reference_button.setFixedSize(24, 24)
        configure_reference_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources/icons/scan-box.svg"))
        )
        configure_reference_button.setIconSize(QSize(19, 19))
        configure_reference_tooltip = _command_tooltip("Referências", "CONFIGREFERENCE")
        configure_reference_button.setToolTip(configure_reference_tooltip)
        configure_reference_button.setProperty("paletteTooltip", configure_reference_tooltip)
        configure_reference_button.setAccessibleName("Referências")
        configure_reference_button.setCheckable(True)
        configure_reference_button.clicked.connect(window.toggle_reference_panel)
        configure_reference_button.installEventFilter(self)
        configure_reference_button.setStyleSheet(configure_axes_button.styleSheet())
        self.configure_reference_button = configure_reference_button
        self._add_menu_item(self.scene_options_menu, configure_reference_button, configure_reference_button.accessibleName())
        configure_reference_button.hide()

        add_member_button = QToolButton(self)
        add_member_button.setFixedSize(24, 24)
        add_member_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "member-spline.svg"))
        )
        add_member_button.setIconSize(QSize(19, 19))
        add_member_tooltip = _command_tooltip("Adicionar barra", "BAR")
        add_member_button.setToolTip(add_member_tooltip)
        add_member_button.setProperty("paletteTooltip", add_member_tooltip)
        add_member_button.setAccessibleName("Adicionar barra")
        add_member_button.clicked.connect(window.start_member_placement)
        add_member_button.installEventFilter(self)
        add_member_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(self.member_tools_button)
        self._add_menu_item(self.member_tools_menu, add_member_button, add_member_button.accessibleName())
        add_member_button.hide()
        self.add_member_button = add_member_button

        plate_button = QToolButton(self)
        plate_button.setFixedSize(24, 24)
        plate_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "plate.svg"))
        )
        plate_button.setIconSize(QSize(19, 19))
        plate_tooltip = _command_tooltip("Placa", "PLATE")
        plate_button.setToolTip(plate_tooltip)
        plate_button.setProperty("paletteTooltip", plate_tooltip)
        plate_button.setAccessibleName("Placa")
        plate_button.clicked.connect(lambda: window.handle_command("PLATE"))
        plate_button.installEventFilter(self)
        plate_button.setStyleSheet(add_member_button.styleSheet())
        layout.addWidget(self.plate_tools_button)
        self._add_menu_item(self.plate_tools_menu, plate_button, "Adicionar placa")
        plate_button.hide()
        self.plate_button = plate_button

        split_plate_button = QToolButton(self)
        split_plate_button.setFixedSize(24, 24)
        split_plate_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "split-member.svg")))
        split_plate_button.setIconSize(QSize(19, 19))
        split_plate_button.setAccessibleName("Dividir placa")
        split_plate_button.setToolTip(_command_tooltip("Dividir placa", "SPLITPLATE"))
        split_plate_button.clicked.connect(window.start_split_plate)
        split_plate_button.setStyleSheet(add_member_button.styleSheet())
        self._add_menu_item(self.plate_tools_menu, split_plate_button, split_plate_button.accessibleName())
        split_plate_button.hide()
        self.split_plate_button = split_plate_button

        join_plate_button = QToolButton(self)
        join_plate_button.setFixedSize(24, 24)
        join_plate_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "join-member-link.svg")))
        join_plate_button.setIconSize(QSize(19, 19))
        join_plate_button.setAccessibleName("Unir placas")
        join_plate_button.setToolTip(_command_tooltip("Unir placas", "JOINPLATES"))
        join_plate_button.clicked.connect(window.start_join_plates)
        join_plate_button.setStyleSheet(add_member_button.styleSheet())
        self._add_menu_item(self.plate_tools_menu, join_plate_button, join_plate_button.accessibleName())
        join_plate_button.hide()
        self.join_plate_button = join_plate_button

        split_member_button = QToolButton(self)
        split_member_button.setFixedSize(24, 24)
        split_member_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "split-member.svg"))
        )
        split_member_button.setIconSize(QSize(19, 19))
        split_member_tooltip = _command_tooltip("Dividir barra", "SPLIT")
        split_member_button.setToolTip(split_member_tooltip)
        split_member_button.setProperty("paletteTooltip", split_member_tooltip)
        split_member_button.setAccessibleName("Dividir barra")
        split_member_button.clicked.connect(window.start_split_member)
        split_member_button.installEventFilter(self)
        split_member_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        self._add_menu_item(self.member_tools_menu, split_member_button, split_member_button.accessibleName())
        split_member_button.hide()
        self.split_member_button = split_member_button

        join_members_button = QToolButton(self)
        join_members_button.setFixedSize(24, 24)
        join_members_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "join-member-link.svg"))
        )
        join_members_button.setIconSize(QSize(19, 19))
        join_members_tooltip = _command_tooltip("Unir barras", "JOIN")
        join_members_button.setToolTip(join_members_tooltip)
        join_members_button.setProperty("paletteTooltip", join_members_tooltip)
        join_members_button.setAccessibleName("Unir barras")
        join_members_button.clicked.connect(window.start_join_members)
        join_members_button.installEventFilter(self)
        join_members_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        self._add_menu_item(self.member_tools_menu, join_members_button, join_members_button.accessibleName())
        join_members_button.hide()
        self.join_members_button = join_members_button

        rigid_member_button = QToolButton(self)
        rigid_member_button.setFixedSize(24, 24)
        rigid_member_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "rigid-member.svg"))
        )
        rigid_member_button.setIconSize(QSize(19, 19))
        rigid_member_tooltip = _command_tooltip("Adicionar barra rígida", "RIGID")
        rigid_member_button.setToolTip(rigid_member_tooltip)
        rigid_member_button.setProperty("paletteTooltip", rigid_member_tooltip)
        rigid_member_button.setAccessibleName("Adicionar barra rígida")
        rigid_member_button.clicked.connect(window.start_rigid_bar_placement)
        rigid_member_button.installEventFilter(self)
        rigid_member_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        self._add_menu_item(self.member_tools_menu, rigid_member_button, rigid_member_button.accessibleName())
        rigid_member_button.hide()
        self.rigid_member_button = rigid_member_button

        copy_properties_button = QToolButton(self)
        copy_properties_button.setFixedSize(24, 24)
        copy_properties_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "copy-member-properties.svg"))
        )
        copy_properties_button.setIconSize(QSize(19, 19))
        copy_properties_tooltip = _command_tooltip("Copiar propriedades", "CPROP")
        copy_properties_button.setToolTip(copy_properties_tooltip)
        copy_properties_button.setProperty("paletteTooltip", copy_properties_tooltip)
        copy_properties_button.setAccessibleName("Copiar propriedades")
        copy_properties_button.clicked.connect(window.start_copy_member_properties)
        copy_properties_button.installEventFilter(self)
        copy_properties_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(copy_properties_button)
        self.copy_properties_button = copy_properties_button

        measure_button = QToolButton(self)
        measure_button.setFixedSize(24, 24)
        measure_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "ruler.svg"))
        )
        measure_button.setIconSize(QSize(19, 19))
        measure_tooltip = _command_tooltip("Medir", "MEASURE")
        measure_button.setToolTip(measure_tooltip)
        measure_button.setProperty("paletteTooltip", measure_tooltip)
        measure_button.setAccessibleName("Medir")
        measure_button.clicked.connect(window.start_measurement)
        measure_button.installEventFilter(self)
        measure_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.addWidget(measure_button)
        self.measure_button = measure_button

        copy_elements_button = QToolButton(self)
        copy_elements_button.setFixedSize(24, 24)
        copy_elements_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "copy.svg"))
        )
        copy_elements_button.setIconSize(QSize(19, 19))
        copy_elements_tooltip = _command_tooltip("Copiar elementos", "COPY")
        copy_elements_button.setToolTip(copy_elements_tooltip)
        copy_elements_button.setProperty("paletteTooltip", copy_elements_tooltip)
        copy_elements_button.setAccessibleName("Copiar elementos")
        copy_elements_button.clicked.connect(window.start_copy_elements)
        copy_elements_button.installEventFilter(self)
        copy_elements_button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout.insertWidget(layout.indexOf(copy_properties_button), copy_elements_button)
        self.copy_elements_button = copy_elements_button
        move_elements_button = QToolButton(self)
        move_elements_button.setFixedSize(24, 24)
        move_elements_button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "move.svg")))
        move_elements_button.setIconSize(QSize(19, 19))
        move_tooltip = _command_tooltip("Mover", "MOVE")
        move_elements_button.setToolTip(move_tooltip)
        move_elements_button.setProperty("paletteTooltip", move_tooltip)
        move_elements_button.setAccessibleName("Mover")
        move_elements_button.clicked.connect(window.start_move_elements)
        move_elements_button.installEventFilter(self)
        move_elements_button.setStyleSheet(copy_elements_button.styleSheet())
        layout.insertWidget(layout.indexOf(copy_elements_button), move_elements_button)
        self.move_elements_button = move_elements_button
        _standardize_palette_button_sizes(self)
        _standardize_palette_button_sizes(self.scene_palette)
        self.adjustSize()

        _register_palette_tooltips(self)

    def _add_menu_item(
        self, menu: QMenu, button: QToolButton, label: str, *, toggle: bool = False,
    ) -> None:
        button.setProperty("paletteMenuItem", True)
        action = QWidgetAction(menu)
        action.setText(label)
        action.setCheckable(toggle)
        action.setChecked(toggle and button.isChecked())
        row = QPushButton(menu)
        row.setAccessibleName(label)
        row.setMinimumHeight(38)
        row.setStyleSheet(
            "QPushButton { background: transparent; border: 0; border-radius: 5px; }"
            "QPushButton:hover { background: #eaeef2; }"
        )
        layout = QHBoxLayout(row)
        layout.setContentsMargins(5, 5, 15, 5)
        layout.setSpacing(10)
        icon = QToolButton(row)
        icon.setFixedSize(28, 28)
        icon.setIcon(button.icon())
        icon.setIconSize(QSize(19, 19))
        icon.setCheckable(toggle)
        icon.setChecked(toggle and button.isChecked())
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        icon.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        icon.setStyleSheet(
            "QToolButton { background: transparent; border: 0; border-radius: 6px; }"
            "QToolButton:checked { background: #d0d7de; }"
        )
        text = QLabel(label, row)
        text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text.setStyleSheet("QLabel { color: #24292f; background: transparent; border: 0; }")
        layout.addWidget(icon)
        layout.addWidget(text, 1)
        # QPushButton derives its size hint from its own text, not from child
        # widgets. Give the menu the actual size required by the icon and label.
        row.ensurePolished()
        text.ensurePolished()
        row.setMinimumSize(layout.sizeHint())
        if toggle:
            action.toggled.connect(button.setChecked)
            button.toggled.connect(action.setChecked)
            action.toggled.connect(icon.setChecked)
        else:
            action.triggered.connect(button.click)
        row.clicked.connect(action.trigger)
        row.clicked.connect(menu.close)
        action.setDefaultWidget(row)
        menu.addAction(action)

    def _create_popup_group(self, icon_filename: str, label: str) -> tuple[QToolButton, QMenu]:
        button = QToolButton(self)
        button.setFixedSize(24, 24)
        button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon_filename)))
        button.setIconSize(QSize(19, 19))
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setStyleSheet(
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton::menu-indicator { image: none; }"
        )
        menu = QMenu(button)
        menu.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        menu.setStyleSheet(
            "QMenu { background: #ffffff; border: 1px solid #d0d7de; padding: 5px; color: #24292f; }"
            "QMenu::item { padding: 7px 28px 7px 10px; }"
            "QMenu::item:selected { background: #eaeef2; }"
        )
        button.setMenu(menu)
        return button, menu

    def _on_scene_toggled(self, active: bool) -> None:
        self.scene_button.setIcon(self._scene_icons[bool(active)])
        self._position_scene_palette()
        self.scene_palette.setVisible(bool(active) and self.isVisible())
        if active:
            self.scene_palette.raise_()

    def _position_scene_palette(self) -> None:
        palette_position = self.mapTo(self._window, QPoint(0, self.height() + 4))
        self.scene_palette.adjustSize()
        x = palette_position.x() + (self.width() - self.scene_palette.width()) // 2
        x = max(8, min(x, self._window.width() - self.scene_palette.width() - 8))
        self.scene_palette.move(
            x,
            palette_position.y(),
        )

    def _scene_view_action_button(self, icon_filename: str, tooltip: str, callback=None) -> QToolButton:
        button = QToolButton(self.scene_palette)
        button.setFixedSize(24, 24)
        button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / icon_filename)))
        button.setIconSize(QSize(17, 17))
        button.setToolTip(tooltip)
        button.setProperty("paletteTooltip", tooltip)
        button.setAccessibleName(tooltip)
        if callback is not None:
            button.clicked.connect(callback)
        button.installEventFilter(self)
        return button

    def _update_scene_view_actions(self, *_args) -> None:
        selected_view = self.scene_view_selector.currentText()
        can_edit = bool(selected_view) and selected_view != "Completo"
        self.remove_scene_view_button.setEnabled(can_edit)
        self.rename_scene_view_button.setEnabled(can_edit)
        self.hide_scene_items_button.setEnabled(can_edit)
        self.show_hidden_items_button.setEnabled(can_edit)
        self.show_all_button.setEnabled(can_edit)

    def reload_scene_views(self) -> None:
        with QSignalBlocker(self.scene_view_selector):
            self.scene_view_selector.clear()
            self.scene_view_selector.addItems(self._window.model.scene_views)
            self.scene_view_selector.setCurrentText(self._window.model.active_scene_view)
        self._update_scene_view_actions()

    def _on_scene_view_selected(self, name: str) -> None:
        self._update_scene_view_actions()
        if name:
            self._window.select_scene_view(name)

    def _scene_view_name_dialog(self, title: str, initial_name: str = "") -> tuple[bool, str]:
        dialog = QInputDialog(self._window)
        dialog.setWindowTitle(title)
        dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        dialog.setLabelText("Nome da vista:")
        dialog.setTextValue(initial_name)
        dialog.setOkButtonText("Salvar")
        dialog.setCancelButtonText("Cancelar")
        dialog.setStyleSheet(
            "QInputDialog { background: #ffffff; border: 0; }"
            "QLabel { color: #57606a; }"
            "QLineEdit { min-height: 34px; border: 1px solid #d0d7de; border-radius: 6px; "
            "padding: 2px 9px; background: #ffffff; }"
            "QPushButton { min-height: 34px; padding: 4px 16px; border: 0; border-radius: 6px; "
            "background: #f6f8fa; color: #57606a; }"
            "QPushButton:hover { background: #eaeef2; }"
        )
        for dialog_button in dialog.findChildren(QPushButton):
            dialog_button.setIcon(QIcon())
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return accepted, dialog.textValue().strip()

    def _add_scene_view(self) -> None:
        accepted, name = self._scene_view_name_dialog("Adicionar vista")
        existing_names = {
            self.scene_view_selector.itemText(index)
            for index in range(self.scene_view_selector.count())
        }
        if accepted and name and name not in existing_names:
            self._window.model.add_scene_view(name)
            self.reload_scene_views()
            self._window.select_scene_view(name)

    def _remove_scene_view(self) -> None:
        index = self.scene_view_selector.currentIndex()
        if index <= 0:
            return
        self._window.cancel_member_placement()
        self._window.model.remove_scene_view(self.scene_view_selector.itemText(index))
        self.reload_scene_views()
        self._window.scene.render_model(self._window.model)
        self._window.clear_selection()

    def _rename_scene_view(self) -> None:
        index = self.scene_view_selector.currentIndex()
        if index <= 0:
            return
        current_name = self.scene_view_selector.itemText(index)
        accepted, name = self._scene_view_name_dialog("Renomear vista", current_name)
        existing_names = {
            self.scene_view_selector.itemText(item_index)
            for item_index in range(self.scene_view_selector.count())
            if item_index != index
        }
        if accepted and name and name not in existing_names:
            self._window.model.rename_scene_view(current_name, name)
            self.reload_scene_views()

    def _on_solid_visibility_toggled(self, visible: bool) -> None:
        self._window.scene.set_solid_members_visible(visible)
        lock_node_controls = (
            visible and self._window.palette.active_group != "Geometria"
        )
        self.set_solid_node_controls_locked(lock_node_controls)

    def set_solid_node_controls_locked(self, locked: bool) -> None:
        """Temporarily hide and disable node controls outside Geometria."""
        if locked and self._solid_node_states is None:
            self._solid_node_states = {
                kind: (self._visibility_buttons[kind].isChecked(), self._visibility_buttons[kind].isEnabled())
                for kind in ("nodes", "node")
            }
            for kind in self._solid_node_states:
                button = self._visibility_buttons[kind]
                button.setChecked(False)
                button.setEnabled(False)
        elif not locked and self._solid_node_states is not None:
            for kind, (checked, enabled) in self._solid_node_states.items():
                button = self._visibility_buttons[kind]
                button.setEnabled(enabled)
                button.setChecked(checked)
            self._solid_node_states = None

    def _on_node_visibility_toggled(self, visible: bool) -> None:
        self._window.scene.set_nodes_visible(visible)

    def toggle_visibility_command(self, kind: str) -> None:
        button = self._visibility_buttons.get(kind)
        if button is not None and button.isEnabled():
            button.setChecked(not button.isChecked())

    def set_view_option(self, option: str, visible: bool) -> None:
        kind = {
            "grid_visible": "grid",
            "reference_axes_visible": "reference-axes",
            "node_labels_visible": "node",
            "member_labels_visible": "bar",
            "plate_labels_visible": "plate",
            "local_axes_visible": "axes",
            "nodes_visible": "nodes",
            "solid_members_visible": "solid",
            "member_releases_visible": "releases",
            "semirigid_links_visible": "semirigid",
            "node_supports_visible": "supports",
            "node_components_visible": "components",
        }.get(option)
        if kind is not None:
            button = self._visibility_buttons.get(kind)
            if button is not None:
                blocked = button.blockSignals(True)
                button.setChecked(bool(visible))
                button.blockSignals(blocked)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QToolButton):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_below(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def set_geometry_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
        self.setVisible(visible)
        self.scene_palette.setVisible(visible and self.scene_button.isChecked())
        if visible and self.scene_button.isChecked():
            self._position_scene_palette()
            self.scene_palette.raise_()

    def reposition(self) -> None:
        margin = 0 if self.window().isMaximized() else WindowFrame.MARGIN
        self.move((self.window().width() - self.width()) // 2, margin + 52)
        self.raise_()
        self._position_scene_palette()
        if self.scene_button.isChecked() and self.isVisible():
            self.scene_palette.raise_()


class ActionTopPalette(QFrame):
    """Barra superior contextual para a edição de ações estruturais."""

    class ActionSelector(SelectorComboBox):
        """Seletor que mostra o indicador de peso próprio dentro do campo."""

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self._weight_rows: set[int] = set()
            self.setIconSize(QSize(15, 15))
            self._weight_icon = QIcon(
                str(Path(__file__).parents[1] / "resources" / "icons" / "weight.svg")
            )

        def set_weight_rows(self, rows: set[int]) -> None:
            self._weight_rows = set(rows)
            for index in range(self.count()):
                self.setItemIcon(index, self._weight_icon if index in self._weight_rows else QIcon())
            self.update()

        def set_selfweight_active(self, active: bool) -> None:
            index = self.currentIndex()
            if index < 0:
                return
            if active:
                self._weight_rows.add(index)
                self.setItemIcon(index, self._weight_icon)
            else:
                self._weight_rows.discard(index)
                self.setItemIcon(index, QIcon())
            self.update()

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.setObjectName("topIconPalette")
        self.setStyleSheet(
            "QFrame#topIconPalette { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px; }"
            "QComboBox { min-width: 210px; min-height: 30px; padding: 0 8px; border: 0; "
            "border-radius: 6px; background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox QAbstractItemView { border: 1px solid #d0d7de; background: #ffffff; "
            "selection-background-color: #d0d7de; selection-color: #24292f; }"
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self._tooltip = PaletteTooltip(window)
        self.action_selector = self.ActionSelector(self)
        self.action_selector.setToolTip("Ação ativa")
        self.action_selector.setAccessibleName("Ação ativa")
        self.action_selector.currentTextChanged.connect(window._select_active_action)
        layout.addWidget(self.action_selector)

        self._action_visibility_buttons: dict[str, QToolButton] = {}
        for filename, tooltip, kind in (
            ("node-force.svg", "Forças nos nós", "node_forces"),
            ("node-moment.svg", "Momentos nos nós", "node_moments"),
            ("member-force.svg", "Forças nas barras", "member_forces"),
            ("member-moment.svg", "Momentos nas barras", "member_moments"),
            ("plate.svg", "Pressões nas lajes", "plate_pressures"),
        ):
            button = QToolButton(self)
            button.setFixedSize(24, 24)
            button.setIcon(QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / filename)))
            button.setIconSize(QSize(19, 19))
            command = {
                "node_forces": "NODEFORCE",
                "node_moments": "NODEMOMENT",
                "member_forces": "MEMBERFORCE",
                "member_moments": "MEMBERMOMENT",
                "plate_pressures": "PLATEPRESSURE",
            }[kind]
            palette_tooltip = _command_tooltip(tooltip, command)
            button.setToolTip(palette_tooltip)
            button.setProperty("paletteTooltip", palette_tooltip)
            button.setAccessibleName(tooltip)
            button.setCheckable(True)
            button.setChecked(True)
            button.toggled.connect(
                lambda visible, action_kind=kind: window.scene.set_action_visibility(action_kind, visible)
            )
            button.installEventFilter(self)
            layout.addWidget(button)
            self._action_visibility_buttons[kind] = button

        separator = QFrame(self)
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(18)
        separator.setStyleSheet("QFrame { color: #d0d7de; }")
        layout.addWidget(separator, 0, Qt.AlignmentFlag.AlignVCenter)

        group_actions_button = QToolButton(self)
        group_actions_button.setFixedSize(24, 24)
        group_actions_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "group-actions.svg"))
        )
        group_actions_button.setIconSize(QSize(19, 19))
        group_actions_tooltip = _command_tooltip("Grupo de ações", "GROUP")
        group_actions_button.setToolTip(group_actions_tooltip)
        group_actions_button.setProperty("paletteTooltip", group_actions_tooltip)
        group_actions_button.setAccessibleName("Grupo de ações")
        group_actions_button.clicked.connect(window.open_action_groups)
        group_actions_button.installEventFilter(self)
        layout.addWidget(group_actions_button)
        self.group_actions_button = group_actions_button

        # Botão de aplicação do peso próprio.
        self.selfweight_button = QToolButton(self)
        self.selfweight_button.setObjectName("selfweightButton")
        self.selfweight_button.setFixedSize(24, 24)
        self.selfweight_button.setIcon(QIcon(str(
            Path(__file__).parents[1] / "resources" / "icons" / "selfweight.svg"
        )))
        self.selfweight_button.setIconSize(QSize(19, 19))
        selfweight_tooltip = _command_tooltip("Aplicar peso próprio", "SELFWEIGHT")
        self.selfweight_button.setToolTip(selfweight_tooltip)
        self.selfweight_button.setProperty("paletteTooltip", selfweight_tooltip)
        self.selfweight_button.setAccessibleName("Aplicar peso próprio")
        self.selfweight_button.clicked.connect(window.start_selfweight_command)
        self.selfweight_button.installEventFilter(self)
        layout.addWidget(self.selfweight_button)
        self.action_selector.setFixedHeight(30)
        _standardize_palette_button_sizes(self)
        self.adjustSize()
        _register_palette_tooltips(self)

    def toggle_action_visibility_command(self, kind: str) -> None:
        button = self._action_visibility_buttons.get(kind)
        if button is not None:
            button.setChecked(not button.isChecked())

    def set_view_option(self, option: str, visible: bool) -> None:
        kind = {
            "node_forces_visible": "node_forces",
            "node_moments_visible": "node_moments",
            "member_forces_visible": "member_forces",
            "member_moments_visible": "member_moments",
            "plate_pressures_visible": "plate_pressures",
        }.get(option)
        button = self._action_visibility_buttons.get(kind) if kind is not None else None
        if button is not None:
            with QSignalBlocker(button):
                button.setChecked(bool(visible))

    def set_actions(
        self,
        action_names: tuple[str, ...],
        selected_name: str | None = None,
        selfweight_names: set[str] | frozenset[str] = frozenset(),
    ) -> None:
        self.action_selector.blockSignals(True)
        self.action_selector.clear()
        self.action_selector.addItems(action_names)
        self.action_selector.set_weight_rows({
            index for index, name in enumerate(action_names) if name in selfweight_names
        })
        index = self.action_selector.findText(selected_name or "", Qt.MatchFlag.MatchExactly)
        self.action_selector.setCurrentIndex(index if index >= 0 else (0 if action_names else -1))
        self.action_selector.blockSignals(False)
        self.adjustSize()

    def set_selfweight_active(self, active: bool) -> None:
        self.action_selector.set_selfweight_active(active)
        self.adjustSize()

    def set_actions_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
        self.setVisible(visible)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QToolButton):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_below(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def reposition(self) -> None:
        margin = 0 if self.window().isMaximized() else WindowFrame.MARGIN
        self.move((self.window().width() - self.width()) // 2, margin + 52)
        self.raise_()


class AnalysisTopPalette(QFrame):
    """Barra contextual de combinação e diagrama para a seção Análise."""

    diagram_options = tuple(label for label, _key in BAR_DIAGRAMS)

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self._window = window
        self.setObjectName("topIconPalette")
        self.setStyleSheet(
            "QFrame#topIconPalette { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px; }"
            "QComboBox { min-height: 30px; padding: 0 8px; border: 0; "
            "border-radius: 6px; background: #d0d7de; color: #24292f; }"
            "QComboBox:hover { background: #afb8c1; }"
            "QComboBox::drop-down { width: 22px; border: 0; }"
            "QComboBox QAbstractItemView { border: 1px solid #d0d7de; background: #ffffff; "
            "selection-background-color: #d0d7de; selection-color: #24292f; }"
            "QFrame#analysisPending { min-width: 376px; min-height: 30px; border: 0; border-radius: 6px; "
            "background: #d0d7de; }"
            "QLabel#analysisPendingLabel { color: #57606a; padding: 0 8px; }"
            "QToolButton { border: 0; border-radius: 6px; background: transparent; padding: 2px; }"
            "QToolButton:hover { background: #eaeef2; }"
            "QToolButton:checked { background: #d0d7de; }"
            "QToolButton:pressed { background: #afb8c1; }"
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(6)
        self._tooltip = PaletteTooltip(window)
        self.selectors = QWidget(self)
        selectors_layout = QHBoxLayout(self.selectors)
        selectors_layout.setContentsMargins(0, 0, 0, 0)
        selectors_layout.setSpacing(6)
        self.combination_selector = SelectorComboBox(self)
        self.combination_selector.setToolTip("Combinação de carga para os diagramas")
        self.combination_selector.setAccessibleName("Combinação de análise")
        self.combination_selector.currentTextChanged.connect(window._select_analysis_combination)
        self.diagram_selector = SelectorComboBox(self)
        self.diagram_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.result_kind = "bar"
        self._selected_diagrams = {"bar": "Normal", "plate": PLATE_DIAGRAMS[0][1]}
        for label, key in BAR_DIAGRAMS:
            self.diagram_selector.addItem(label, key)
        # Polish first: stylesheet minimum widths can override setFixedWidth,
        # and the inherited font must be resolved before measuring labels.
        self.diagram_selector.ensurePolished()
        self.combination_selector.ensurePolished()
        # Reserve room for either family before the user switches between them.
        diagram_width = max(
            self.diagram_selector.fontMetrics().horizontalAdvance(label)
            for label, _key in (*BAR_DIAGRAMS, *PLATE_DIAGRAMS)
        ) + 48
        self.diagram_selector.setFixedWidth(max(224, diagram_width))
        self.combination_selector.setFixedWidth(224)
        self.diagram_selector.setFixedHeight(30)
        self.combination_selector.setFixedHeight(30)
        self.diagram_selector.setToolTip(
            "Tipo de diagrama a exibir. Y e Z referem-se aos eixos locais de cada barra."
        )
        self.diagram_selector.setAccessibleName("Tipo de diagrama")
        self.diagram_selector.currentIndexChanged.connect(
            lambda _index: window._select_analysis_diagram(self.diagram_selector.currentData())
        )
        selectors_layout.addWidget(self.combination_selector)
        selectors_layout.addWidget(self.diagram_selector)

        from .dialogs import _SettingsChoiceSwitch
        self.result_kind_switch = _SettingsChoiceSwitch(
            (("bar", "Barras"), ("plate", "Placas")), "bar", self._select_result_kind, self,
            compact=True,
        )
        self.result_kind_switch.setStyleSheet(
            "QFrame#settingsChoiceSwitch { background: transparent; border: 0; }"
        )
        self.result_kind_switch._indicator.setStyleSheet(
            "QFrame#settingsChoiceIndicator { background: #0969da; border: 0; border-radius: 6px; }"
        )
        icons = Path(__file__).parents[1] / "resources" / "icons"
        for kind, icon_name, tooltip in (
            ("bar", "result-diagram.svg", "Diagramas de barras"),
            ("plate", "plate.svg", "Diagramas de placas"),
        ):
            button = self.result_kind_switch._buttons[kind]
            button.setText("")
            button.setIcon(QIcon(str(icons / icon_name)))
            button.setIconSize(QSize(19, 19))
            button.setToolTip(tooltip)
            button.setAccessibleName(tooltip)
            button.setProperty("paletteTooltip", tooltip)
            button.installEventFilter(self)
        self.result_diagrams_button = self.result_kind_switch._buttons["bar"]
        self.plate_diagrams_button = self.result_kind_switch._buttons["plate"]
        selectors_layout.addWidget(self.result_kind_switch)
        self._update_result_kind_icons()
        self._window.scene.set_analysis_result_kind("bar")
        self.deformation_scale_button = QToolButton(self)
        self.deformation_scale_button.setFixedSize(24, 24)
        self.deformation_scale_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "lens.svg"))
        )
        self.deformation_scale_button.setIconSize(QSize(19, 19))
        scale_button_tooltip = "Escala"
        self.deformation_scale_button.setToolTip(scale_button_tooltip)
        self.deformation_scale_button.setProperty("paletteTooltip", scale_button_tooltip)
        self.deformation_scale_button.setAccessibleName("Escala")
        self.deformation_scale_button.installEventFilter(self)
        self.deformation_scale_button.clicked.connect(self._toggle_deformation_scale_popup)
        selectors_layout.addWidget(self.deformation_scale_button)

        self.deformation_scale_popup = QFrame(
            window, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint,
        )
        self.deformation_scale_popup.setObjectName("deformationScalePopup")
        self.deformation_scale_popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.deformation_scale_popup.setStyleSheet(
            "QFrame#deformationScalePopup { background: #f6f8fa; border: 1px solid #d0d7de; "
            "border-radius: 8px; }"
            "QSlider#deformationScaleSlider { background: transparent; }"
            "QSlider#deformationScaleSlider:vertical { min-width: 18px; }"
            "QSlider#deformationScaleSlider::groove:vertical { width: 6px; border-radius: 3px; "
            "background: #d0d7de; }"
            "QSlider#deformationScaleSlider::sub-page:vertical { background: #0969da; border-radius: 2px; }"
            "QSlider#deformationScaleSlider::add-page:vertical { background: #d0d7de; border-radius: 2px; }"
            "QSlider#deformationScaleSlider::handle:vertical { width: 12px; height: 12px; margin: 0 -3px; "
            "border: 2px solid #0969da; border-radius: 6px; background: #ffffff; }"
            "QSlider#deformationScaleSlider::handle:vertical:hover { background: #ddf4ff; }"
        )
        popup_layout = QVBoxLayout(self.deformation_scale_popup)
        popup_layout.setContentsMargins(4, 8, 4, 8)
        popup_layout.setSpacing(0)
        self.deformation_scale_slider = QSlider(
            Qt.Orientation.Vertical, self.deformation_scale_popup,
        )
        self.deformation_scale_slider.setObjectName("deformationScaleSlider")
        # The same control keeps separate positions for deformations and
        # force diagrams, whose scale ranges have different meanings.
        self.deformation_scale_slider.setRange(0, 10)
        self.deformation_scale_slider.setSingleStep(1)
        self.deformation_scale_slider.setPageStep(1)
        self.deformation_scale_slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
        self.deformation_scale_slider.setTickInterval(1)
        self.deformation_scale_slider.setValue(0)
        self.deformation_scale_slider.setInvertedAppearance(True)
        self.deformation_scale_slider.setFixedWidth(18)
        self.deformation_scale_slider.setFixedHeight(144)
        self.deformation_scale_slider.setAccessibleName("Escala")
        self._deformation_scale_position = 0
        self._bar_diagram_scale_position = 9
        self.deformation_scale_slider.valueChanged.connect(self._deformation_scale_changed)
        popup_layout.addWidget(self.deformation_scale_slider, 0, Qt.AlignmentFlag.AlignHCenter)
        self.deformation_scale_value = QLabel("1×", self.deformation_scale_popup)
        self.deformation_scale_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.deformation_scale_value.setMinimumWidth(48)
        self.deformation_scale_value.setObjectName("deformationScaleValue")
        popup_layout.addWidget(self.deformation_scale_value)
        self.diagram_selector.currentTextChanged.connect(self._update_scale_controls)
        self._update_scale_controls(self.diagram_selector.currentText())
        self.pending = QFrame(self)
        self.pending.setObjectName("analysisPending")
        pending_layout = QHBoxLayout(self.pending)
        pending_layout.setContentsMargins(0, 0, 0, 0)
        pending_label = QLabel("A estrutura não foi analisada.")
        pending_label.setObjectName("analysisPendingLabel")
        pending_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pending_layout.addWidget(pending_label)
        layout.addWidget(self.selectors)
        layout.addWidget(self.pending)

        separator = QFrame(self)
        separator.setFrameShape(QFrame.Shape.VLine)
        separator.setFrameShadow(QFrame.Shadow.Plain)
        separator.setFixedHeight(18)
        separator.setStyleSheet("QFrame { color: #d0d7de; }")
        layout.addWidget(separator, 0, Qt.AlignmentFlag.AlignVCenter)

        combinations_button = QToolButton(self)
        combinations_button.setFixedSize(24, 24)
        combinations_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "add-combination.svg"))
        )
        combinations_button.setIconSize(QSize(19, 19))
        combinations_tooltip = _command_tooltip("Configurar combinações", "COMBINATIONS")
        combinations_button.setToolTip(combinations_tooltip)
        combinations_button.setProperty("paletteTooltip", combinations_tooltip)
        combinations_button.setAccessibleName("Configurar combinações")
        combinations_button.clicked.connect(window.open_combinations)
        combinations_button.installEventFilter(self)
        layout.addWidget(combinations_button)
        self.combinations_button = combinations_button

        process_button = QToolButton(self)
        process_button.setFixedSize(24, 24)
        process_button.setIcon(
            QIcon(str(Path(__file__).parents[1] / "resources" / "icons" / "process-analysis.svg"))
        )
        process_button.setIconSize(QSize(19, 19))
        process_tooltip = _command_tooltip("Analisar estrutura", "ANALYZE")
        process_button.setToolTip(process_tooltip)
        process_button.setProperty("paletteTooltip", process_tooltip)
        process_button.setAccessibleName("Analisar estrutura")
        process_button.clicked.connect(window.process_analysis)
        process_button.installEventFilter(self)
        layout.addWidget(process_button)
        self.process_button = process_button
        self.pending.setFixedHeight(30)
        _standardize_palette_button_sizes(self)
        self.adjustSize()

        _register_palette_tooltips(self)

    def set_combinations(self, names: tuple[str, ...], selected_name: str | None = None) -> None:
        self.combination_selector.blockSignals(True)
        self.combination_selector.clear()
        self.combination_selector.addItems(names)
        index = self.combination_selector.findText(selected_name or "", Qt.MatchFlag.MatchExactly)
        self.combination_selector.setCurrentIndex(index if index >= 0 else (0 if names else -1))
        self.combination_selector.blockSignals(False)
        self.adjustSize()
        self.reposition()

    def set_analysis_ready(self, ready: bool) -> None:
        self.selectors.setVisible(ready)
        self.pending.setVisible(not ready)
        if not ready:
            self.deformation_scale_popup.hide()
        self.adjustSize()
        self.reposition()

    def reset_result_view(self) -> None:
        """Return to the neutral view when analysis results are unavailable."""
        self.diagram_selector.blockSignals(True)
        self.diagram_selector.setCurrentIndex(0)
        self.diagram_selector.blockSignals(False)
        result_type = self.diagram_selector.currentText()
        self._update_scale_controls(result_type)

    def _select_result_kind(self, kind: str) -> None:
        self._selected_diagrams[self.result_kind] = self.diagram_selector.currentData()
        self.result_kind = kind
        self.diagram_selector.blockSignals(True)
        self.diagram_selector.clear()
        options = BAR_DIAGRAMS if kind == "bar" else PLATE_DIAGRAMS
        for label, key in options:
            self.diagram_selector.addItem(label, key)
            if kind == "plate":
                self.diagram_selector.setItemData(
                    self.diagram_selector.count() - 1, plate_diagram_tooltip(key), Qt.ItemDataRole.ToolTipRole,
                )
        index = self.diagram_selector.findData(self._selected_diagrams[kind])
        self.diagram_selector.setCurrentIndex(max(0, index))
        self.diagram_selector.blockSignals(False)
        self.diagram_selector.setToolTip(
            "Esforços nos eixos locais da barra; deslocamentos nos eixos globais."
            if kind == "bar" else
            "Esforços e tensões nos eixos locais da placa; deslocamentos nos eixos globais."
        )
        self._window.selected_analysis_diagram = self.diagram_selector.currentData()
        self._update_result_kind_icons()
        self._window.scene.set_analysis_result_kind(kind, self._window.selected_analysis_diagram)
        self._window._sync_analysis_result()
        self._update_scale_controls(self.diagram_selector.currentText())
        self.adjustSize()
        self.reposition()

    def select_diagram(self, key: str, result_kind: str | None = None) -> None:
        kind = "plate" if key in PLATE_FIELDS else "bar"
        if key.startswith("Deformação"):
            kind = self.result_kind
        if result_kind is not None:
            kind = result_kind
        if kind != self.result_kind:
            self.result_kind_switch._buttons[kind].setChecked(True)
            self.result_kind_switch._select(kind)
        index = self.diagram_selector.findData(key)
        if index >= 0:
            self.diagram_selector.setCurrentIndex(index)

    def _update_result_kind_icons(self) -> None:
        icons = Path(__file__).parents[1] / "resources" / "icons"
        for kind, name in (("bar", "result-diagram.svg"), ("plate", "plate.svg")):
            pixmap = QIcon(str(icons / name)).pixmap(QSize(34, 34))
            painter = QPainter(pixmap)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            painter.fillRect(pixmap.rect(), QColor("#ffffff" if kind == self.result_kind else "#57606a"))
            painter.end()
            self.result_kind_switch._buttons[kind].setIcon(QIcon(pixmap))

    def _deformation_scale_changed(self, position: int) -> None:
        result_type = self.diagram_selector.currentText()
        if result_type.startswith("Deformação"):
            self._deformation_scale_position = position
            scale = self._deformation_scale_for_position(position)
            self.deformation_scale_value.setText(f"{scale}×")
            self.deformation_scale_slider.setToolTip(f"Escala da deformação: {scale}×")
            self._window.scene.set_analysis_deformation_scale(scale)
        else:
            self._bar_diagram_scale_position = position
            scale = self._bar_diagram_scale_for_position(position)
            label = f"{scale:.1f}×".replace(".", ",")
            self.deformation_scale_value.setText(label)
            self.deformation_scale_slider.setToolTip(f"Escala do diagrama: {label}")
            self._window.scene.set_analysis_diagram_scale(scale)

    @staticmethod
    def _deformation_scale_for_position(position: int) -> int:
        return 1 if position == 0 else int(position) * 10

    @staticmethod
    def _bar_diagram_scale_for_position(position: int) -> float:
        return (int(position) + 1) / 10.0

    def _update_scale_controls(self, result_type: str) -> None:
        if self.result_kind == "plate":
            self.diagram_selector.setToolTip(plate_diagram_tooltip(result_type))
        deformation = result_type.startswith("Deformação")
        enabled = deformation or (self.result_kind == "bar" and result_type != "Reações de apoio")
        self.deformation_scale_button.setEnabled(enabled)
        if not enabled:
            self.deformation_scale_popup.hide()
            return
        slider = self.deformation_scale_slider
        slider.blockSignals(True)
        if deformation:
            slider.setRange(0, 10)
            slider.setSingleStep(1)
            slider.setPageStep(1)
            slider.setTickInterval(1)
            slider.setAccessibleDescription("Níveis: 1× e de 10× a 100× em passos de 10×")
            slider.setValue(self._deformation_scale_position)
            scale = self._deformation_scale_for_position(self._deformation_scale_position)
            label = f"{scale}×"
            tooltip = f"Escala da deformação: {label}"
        else:
            slider.setRange(0, 9)
            slider.setSingleStep(1)
            slider.setPageStep(1)
            slider.setTickInterval(1)
            slider.setAccessibleDescription("Níveis: 0,1× a 1,0× em passos de 0,1×")
            slider.setValue(self._bar_diagram_scale_position)
            scale = self._bar_diagram_scale_for_position(self._bar_diagram_scale_position)
            label = f"{scale:.1f}×".replace(".", ",")
            tooltip = f"Escala do diagrama: {label}"
        slider.blockSignals(False)
        self.deformation_scale_value.setText(label)
        slider.setToolTip(tooltip)

    def _toggle_deformation_scale_popup(self) -> None:
        if not self.deformation_scale_button.isEnabled():
            return
        if self.deformation_scale_popup.isVisible():
            self.deformation_scale_popup.hide()
            return
        self._position_deformation_scale_popup()
        self.deformation_scale_popup.show()
        self.deformation_scale_popup.raise_()

    def _position_deformation_scale_popup(self) -> None:
        self.deformation_scale_popup.setFixedWidth(max(56, self.height()))
        self.deformation_scale_popup.adjustSize()
        anchor = self.deformation_scale_button.mapToGlobal(
            QPoint(self.deformation_scale_button.width() // 2, self.deformation_scale_button.height() + 10)
        )
        x = anchor.x() - self.deformation_scale_popup.width() // 2
        y = anchor.y()
        screen = QApplication.screenAt(anchor)
        if screen is not None:
            bounds = screen.availableGeometry()
            x = max(bounds.left(), min(x, bounds.right() - self.deformation_scale_popup.width() + 1))
            y = max(bounds.top(), min(y, bounds.bottom() - self.deformation_scale_popup.height() + 1))
        self.deformation_scale_popup.move(x, y)

    def set_analysis_visible(self, visible: bool) -> None:
        if not visible:
            self._tooltip.dismiss()
            self.deformation_scale_popup.hide()
        self.setVisible(visible)
        if visible:
            self.adjustSize()
            self.reposition()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if isinstance(watched, QToolButton):
            if event.type() == QEvent.Type.Enter:
                self._tooltip.schedule_below(watched, watched.property("paletteTooltip"))
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Hide):
                self._tooltip.dismiss()
            elif event.type() == QEvent.Type.ToolTip:
                return True
        return super().eventFilter(watched, event)

    def reposition(self) -> None:
        margin = 0 if self.window().isMaximized() else WindowFrame.MARGIN
        self.move((self.window().width() - self.width()) // 2, margin + 52)
        self.raise_()
        if self.deformation_scale_popup.isVisible():
            self._position_deformation_scale_popup()
