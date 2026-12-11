"""Complementary design parameters and steel material display blocks."""

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from osa.verification.cb_display import calculator_cb
from osa.verification.cold_formed_buckling import FAMILIES

from .calculator_cb_dialog import CalculatorCbDialog
from .calculator_panel_restraint import CalculatorPanelRestraint
from .calculator_section_properties import CalculatorSectionProperties
from .calculator_selectors import CalculatorSelector
from .palettes import PaletteTooltip
from .section_panel import SectionPanel


class _PropertiesBlock(QFrame):
    def __init__(self, model, title, parent=None, *, columns=4):
        super().__init__(parent)
        self.model = model
        self.setObjectName("calculatorDesignBlock")
        self.setStyleSheet(
            "QFrame#calculatorDesignBlock { background: #ffffff; border: 1px solid #d0d7de; border-radius: 8px; }"
        )
        self._tooltip = PaletteTooltip(self.window())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("propertyTitle")
        layout.addWidget(heading)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        for column in range(columns):
            self.grid.setColumnStretch(column, 1)
        layout.addLayout(self.grid)
        self.fields = {}
        self.labels = {}
        self.boxes = {}

    def _add_field(self, name, symbol, description, unit, column, span=1, *, row_index=0):
        item = QWidget(self)
        row = QHBoxLayout(item)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        label = QLabel(symbol, item)
        label.setObjectName("propertyName")
        label.setFixedWidth(28)
        self._tooltip.track(label, description, placement="above")
        row.addWidget(label)
        box, value = SectionPanel._unit_box(unit)
        value.setAccessibleName(description)
        row.addWidget(box, 1)
        self.grid.addWidget(item, row_index, column, 1, span)
        self.fields[name] = value
        self.labels[name] = label
        self.boxes[name] = box

    @staticmethod
    def _uniform(values):
        if not values:
            return "—"
        if any(value != values[0] for value in values[1:]):
            return "Variado"
        return CalculatorSectionProperties._format(values[0])


class CalculatorComplementaryParameters(_PropertiesBlock):
    parameters_changed = Signal()

    def __init__(self, model, parent=None):
        super().__init__(model, "Parâmetros complementares", parent)
        self._add_field("Cb", "C<sub>b</sub>", "Fator de modificação para flambagem lateral com torção", "", 0)
        self.cb_button = QToolButton(self)
        self.cb_button.setText("ⓘ")
        self.cb_button.setAccessibleName("Mostrar cálculo de Cb")
        self.cb_button.setToolTip("Mostrar cálculo de Cb")
        self.cb_button.setStyleSheet("QToolButton { border: 0; color: #57606a; padding: 3px 8px; }")
        self.boxes["Cb"].layout().addWidget(self.cb_button)
        self.cb_button.clicked.connect(self._show_cb)
        self.panel_button = QToolButton(self)
        self.panel_button.setText("Anexo F…")
        self.panel_button.setToolTip("Configurar painel conectado à mesa tracionada")
        self.panel_button.clicked.connect(self._edit_panel)
        self.grid.addWidget(self.panel_button, 0, 1)
        self.configure_for(())

    def configure_for(self, member_names, *, group_member_names=()):
        names = tuple(name for name in member_names if name in self.model.bars)
        cb_names = tuple(name for name in group_member_names if name in self.model.bars) or names
        self._names = names
        self.panel_button.setVisible(bool(names) and all(
            self.model.bars[name].section in {"C Formado", "Z90 Formado"} for name in names
        ))
        if cb_names and all(self.model.bars[name].section in FAMILIES for name in cb_names):
            unequal_angle = any(
                self.model.bars[name].section == "L Formado"
                and (geometry := self.model.bars[name].geometry_dict()).get("d") is not None
                and geometry.get("bf") is not None
                and abs(geometry["d"] - geometry["bf"])
                > 1e-8 * max(geometry["d"], geometry["bf"])
                for name in cb_names
            )
            if unequal_angle:
                self.fields["Cb"].setText("Não aplicável")
                self.labels["Cb"].setText("C<sub>b</sub>")
                self.cb_button.setEnabled(False)
                self.cb_button.setToolTip("A verificação de FLT não se aplica à cantoneira de abas desiguais.")
                return
            pairs = []
            for name in cb_names:
                overrides = dict(self.model.bars[name].calculation_property_overrides)
                base = overrides.get("Cb", 1.0)
                pairs.append((overrides.get("Cbx", base), overrides.get("Cby", base)))
            if any(pair != pairs[0] for pair in pairs[1:]):
                value = "Variado"
            elif abs(pairs[0][0] - pairs[0][1]) < 1e-12:
                value = CalculatorSectionProperties._format(pairs[0][0])
            else:
                value = (
                    f"x: {CalculatorSectionProperties._format(pairs[0][0])} · "
                    f"y: {CalculatorSectionProperties._format(pairs[0][1])}"
                )
            self.fields["Cb"].setText(value)
            self.labels["Cb"].setText("C<sub>b,x/y</sub>")
            self.cb_button.setEnabled(False)
            self.cb_button.setToolTip("Fatores Cb da NBR 14762. Ajuste em Propriedades de Cálculo.")
            return
        self.labels["Cb"].setText("C<sub>b</sub>")
        self.cb_button.setToolTip("Mostrar cálculo de Cb")
        self._cb_data = calculator_cb(self.model, cb_names)
        self.fields["Cb"].setText(CalculatorSectionProperties._format(self._cb_data.get("value")))
        self.cb_button.setEnabled(bool(cb_names))

    def _edit_panel(self):
        current = [dict(self.model.bars[name].calculation_property_overrides) for name in self._names]
        saved = {key: current[0][key] for key in ("F_mesa", "F_vao", "F_relacao")
                 if key in current[0] and all(values.get(key) == current[0][key] for values in current)}
        dialog = CalculatorPanelRestraint(saved, self.window())
        if not dialog.exec():
            return
        for name in self._names:
            for key, value in dialog.values().items():
                self.model.update_bar_calculation_property(name, key, value)
        self.parameters_changed.emit()

    def _show_cb(self):
        window = self.window()
        dialog = CalculatorCbDialog(self._cb_data, window)
        dialog.move(window.geometry().center() - dialog.rect().center())
        dialog.exec()


class CalculatorMaterial(_PropertiesBlock):
    material_changed = Signal(str)

    def __init__(self, model, parent=None):
        super().__init__(model, "Material", parent)
        self._add_field("material", "Aço", "Aço atribuído ao elemento selecionado", "", 0, 2)
        box = self.boxes["material"]
        row = box.parentWidget().layout()
        self.material_selector = CalculatorSelector(self)
        self.material_selector.setAccessibleName("Aço")
        self.material_selector.setStyleSheet(
            "QComboBox::drop-down { width: 0; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
        )
        row.replaceWidget(box, self.material_selector)
        box.hide()
        self.material_selector.currentTextChanged.connect(self.material_changed.emit)
        self._add_field("fy", "f<sub>y</sub>", "Resistência ao escoamento do aço", "MPa", 2)
        self._add_field("fu", "f<sub>u</sub>", "Resistência à ruptura do aço", "MPa", 3)
        self.configure_for(())

    def configure_for(self, member_names):
        members = [self.model.bars[name] for name in member_names if name in self.model.bars]
        materials = [member.material for member in members]
        self.fields["material"].setText(
            (materials[0] if all(name == materials[0] for name in materials) else "Variado")
            if materials else "—"
        )
        with QSignalBlocker(self.material_selector):
            self.material_selector.clear()
            self.material_selector.addItems(sorted(name for name in self.model.materials if self.model.material_types.get(name) == "Aço"))
            selected = materials[0] if materials and all(name == materials[0] for name in materials) else ""
            self.material_selector.setCurrentIndex(self.material_selector.findText(selected))
            self.material_selector.setEnabled(bool(members))
        for name, index in (("fy", 4), ("fu", 5)):
            values = [self.model.materials.get(member.material, ()) for member in members]
            strengths = [float(value[index]) / 1000.0 if len(value) > index else None for value in values]
            self.fields[name].setText(self._uniform(strengths))
