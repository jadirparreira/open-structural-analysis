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
        label.setFixedWidth(38)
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
        self._add_field(
            "Cby", "C<sub>b,y</sub>",
            "Fator Cb associado ao eixo de referência Y.", "", 0, row_index=1,
        )
        self._add_field(
            "Cbz", "C<sub>b,z</sub>",
            "Fator Cb associado ao eixo de referência Z.", "", 1, row_index=1,
        )
        self._add_field(
            "Cmy", "C<sub>m,y</sub>",
            "Fator Cm associado ao eixo de referência Y.", "", 2, row_index=1,
        )
        self._add_field(
            "Cmz", "C<sub>m,z</sub>",
            "Fator Cm associado ao eixo de referência Z.", "", 3, row_index=1,
        )
        self.fields["Cby"].parentWidget().parentWidget().hide()
        self.fields["Cbz"].parentWidget().parentWidget().hide()
        self.fields["Cmy"].parentWidget().parentWidget().hide()
        self.fields["Cmz"].parentWidget().parentWidget().hide()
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
        self.panel_button.hide()
        self.configure_for(())

    def configure_for(self, member_names, *, group_members=()):
        names = tuple(name for name in member_names if name in self.model.bars)
        self._names = names
        group_key = f"group:{'|'.join(group_members)}" if len(group_members) > 1 else ""
        summary = self.model.verification_results.get(f"bar:{names[0]}", {}) if len(names) == 1 else {}
        if group_key:
            group_result = self.model.verification_results.get(group_key, {})
            if not summary:
                summary = ((group_result.get("individual_results") or {}).get(names[0], {})
                           if len(names) == 1 else group_result)
        elif len(names) > 1:
            summary = self.model.verification_results.get(f"group:{'|'.join(names)}", {})
        checks = summary.get("checks") or {}

        def calculated_cb(axis):
            check = checks.get(f"flexion_{axis}") or {}
            if check.get("status") not in {"checked", "not_applicable"}:
                return None
            return (check.get("parameters") or {}).get("Cb")

        self.panel_button.hide()
        if names and all(self.model.bars[name].section in FAMILIES for name in names):
            self.fields["Cb"].parentWidget().parentWidget().hide()
            self.fields["Cby"].parentWidget().parentWidget().show()
            self.fields["Cbz"].parentWidget().parentWidget().show()
            self.fields["Cmy"].parentWidget().parentWidget().show()
            self.fields["Cmz"].parentWidget().parentWidget().show()
            unequal_angle = any(
                self.model.bars[name].section == "L Formado"
                and (geometry := self.model.bars[name].geometry_dict()).get("d") is not None
                and geometry.get("bf") is not None
                and abs(geometry["d"] - geometry["bf"])
                > 1e-8 * max(geometry["d"], geometry["bf"])
                for name in names
            )
            if unequal_angle:
                self.fields["Cby"].setText("Não aplicável")
                self.fields["Cbz"].setText("Não aplicável")
                self.fields["Cmy"].setText("Não aplicável")
                self.fields["Cmz"].setText("Não aplicável")
                self.cb_button.setEnabled(False)
                self.cb_button.setToolTip("A verificação de FLT não se aplica à cantoneira de abas desiguais.")
                return
            pairs = []
            for name in names:
                overrides = dict(self.model.bars[name].calculation_property_overrides)
                base = overrides.get("Cb")
                pairs.append((overrides.get("Cby", base), overrides.get("Cbz", base)))
            if checks:
                pairs = [(
                    calculated_cb("y") if calculated_cb("y") is not None else pair[0],
                    calculated_cb("z") if calculated_cb("z") is not None else pair[1],
                ) for pair in pairs]
            reference_y_values = [pair[0] for pair in pairs]
            reference_z_values = [pair[1] for pair in pairs]
            self.fields["Cby"].setText(
                "Variado" if any(value != reference_y_values[0] for value in reference_y_values[1:])
                else CalculatorSectionProperties._format(reference_y_values[0])
            )
            self.fields["Cbz"].setText(
                "Variado" if any(value != reference_z_values[0] for value in reference_z_values[1:])
                else CalculatorSectionProperties._format(reference_z_values[0])
            )
            cm_y_values = [dict(self.model.bars[name].calculation_property_overrides).get("Cmy", 1.0)
                           for name in names]
            cm_z_values = [dict(self.model.bars[name].calculation_property_overrides).get("Cmz", 1.0)
                           for name in names]
            self.fields["Cmy"].setText(self._uniform(cm_y_values))
            self.fields["Cmz"].setText(self._uniform(cm_z_values))
            self.cb_button.setEnabled(False)
            self.cb_button.setToolTip("Fatores Cb usados nas verificações de flexão de cada eixo.")
            return
        family = self.model.bars[names[0]].section if names else ""
        if family in {"Tubular Quadrado", "Tubular Retangular"}:
            self.fields["Cb"].parentWidget().parentWidget().hide()
            for axis in ("y", "z"):
                key = "Cb" + axis
                self.fields[key].parentWidget().parentWidget().show()
                value = calculated_cb(axis)
                if value is None:
                    overrides = [dict(self.model.bars[name].calculation_property_overrides) for name in names]
                    values = [item.get(key, item.get("Cb", 1.0)) for item in overrides]
                    self.fields[key].setText(self._uniform(values))
                else:
                    self.fields[key].setText(CalculatorSectionProperties._format(value))
            for key in ("Cmy", "Cmz"):
                self.fields[key].parentWidget().parentWidget().hide()
                self.fields[key].setText("—")
            return

        self.fields["Cb"].parentWidget().parentWidget().show()
        self.fields["Cby"].parentWidget().parentWidget().hide()
        self.fields["Cbz"].parentWidget().parentWidget().hide()
        self.fields["Cmy"].parentWidget().parentWidget().hide()
        self.fields["Cmz"].parentWidget().parentWidget().hide()
        for key in ("Cby", "Cbz", "Cmy", "Cmz"):
            self.fields[key].setText("—")
        self.labels["Cb"].setText("C<sub>b</sub>")
        self.cb_button.setToolTip("Mostrar cálculo de Cb")
        if family in {"Barra Circular", "Tubular Circular"}:
            self.fields["Cb"].setText("Não aplicável")
            self.cb_button.setEnabled(False)
            self.cb_button.setToolTip("Cb não é utilizado na verificação desta seção.")
        elif family in {"Barra Retangular", "Barra Quadrada"}:
            values = [value for axis in ("y", "z") if (value := calculated_cb(axis)) is not None]
            self.fields["Cb"].setText(self._uniform(values))
            self.cb_button.setEnabled(False)
            self.cb_button.setToolTip("Valor utilizado na verificação de flexão governante.")
        else:
            self._cb_data = calculator_cb(self.model, names)
            self.fields["Cb"].setText(CalculatorSectionProperties._format(self._cb_data.get("value")))
            self.cb_button.setEnabled(bool(names))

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
