"""Complementary design parameters and steel material display blocks."""

from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from osa.verification.elements import verification_elements

from .calculation_properties_panel import CalculationPropertiesPanel
from .calculator_section_properties import CalculatorSectionProperties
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
    def __init__(self, model, parent=None):
        super().__init__(model, "Parâmetros complementares", parent)
        self._add_field("Cb", "C<sub>b</sub>", "Fator de modificação para flambagem lateral com torção", "", 0)
        self.configure_for(())

    def configure_for(self, member_names):
        names = tuple(name for name in member_names if name in self.model.bars)
        members = [self.model.bars[name] for name in names]
        value = "—"
        if members and all(member.section in CalculationPropertiesPanel._CB_SECTIONS for member in members):
            overrides = [dict(member.calculation_property_overrides).get("Cb") for member in members]
            if any(override is not None for override in overrides):
                value = self._uniform(overrides)
            else:
                element = next((element for element in verification_elements(self.model)
                                if set(element.member_names) == set(names)), None)
                result = self.model.verification_results.get(element.key, {}) if element else {}
                parameters = ((result.get("checks") or {}).get("flexion_y") or {}).get("parameters") or {}
                value = CalculatorSectionProperties._format(parameters.get("Cb", 1.0))
        self.fields["Cb"].setText(value)


class CalculatorMaterial(_PropertiesBlock):
    def __init__(self, model, parent=None):
        super().__init__(model, "Material", parent)
        self._add_field("material", "Aço", "Aço atribuído ao elemento selecionado", "", 0, 2)
        self._add_field("fy", "f<sub>y</sub>", "Resistência ao escoamento do aço", "MPa", 2)
        self._add_field("fu", "f<sub>u</sub>", "Resistência à ruptura do aço", "MPa", 3)
        self.configure_for(())

    def configure_for(self, member_names):
        members = [self.model.bars[name] for name in member_names if name in self.model.bars]
        materials = [member.material for member in members]
        self.fields["material"].setText(
            (materials[0] if all(name == materials[0] for name in materials) else "Variado") if materials else "—"
        )
        for name, index in (("fy", 4), ("fu", 5)):
            values = [self.model.materials.get(member.material, ()) for member in members]
            strengths = [float(value[index]) / 1000.0 if len(value) > index else None for value in values]
            self.fields[name].setText(self._uniform(strengths))
