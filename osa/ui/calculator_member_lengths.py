"""Selected member or group's unbraced lengths in the calculator."""

from math import dist
from typing import ClassVar

from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from osa.memorial_data import calculation_memory

from .calculator_section_properties import CalculatorSectionProperties
from .palettes import PaletteTooltip
from .section_panel import SectionPanel


class CalculatorMemberLengths(QFrame):
    _FIELDS: ClassVar[tuple] = (
        ("Ly", "L<sub>y</sub>", "Comprimento destravado associado à flambagem por flexão em torno do eixo transversal y."),
        ("Lz", "L<sub>z</sub>", "Comprimento destravado associado à flambagem por flexão em torno do eixo transversal z."),
        ("Lt", "L<sub>t</sub>", "Comprimento destravado associado à flambagem por torção em torno do eixo longitudinal x."),
        ("Lb", "L<sub>b</sub>", "Comprimento sem contenção lateral para flambagem lateral com torção"),
    )

    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model
        self.setObjectName("calculatorMemberLengths")
        self.setStyleSheet(
            "QFrame#calculatorMemberLengths { background: #ffffff; "
            "border: 1px solid #d0d7de; border-radius: 8px; }"
        )
        self._tooltip = PaletteTooltip(self.window())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        title = QLabel("Comprimentos da barra")
        title.setObjectName("propertyTitle")
        layout.addWidget(title)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.fields = {}
        self.labels = {}
        self.boxes = {}
        for column, (name, symbol, description) in enumerate(self._FIELDS):
            item = QWidget(self)
            row = QHBoxLayout(item)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            label = QLabel(symbol, item)
            label.setObjectName("propertyName")
            label.setFixedWidth(28)
            self._tooltip.track(label, description, placement="above")
            row.addWidget(label)
            box, value = SectionPanel._unit_box("m")
            value.setAccessibleName(description)
            row.addWidget(box, 1)
            self.grid.addWidget(item, 0, column)
            self.grid.setColumnStretch(column, 1)
            self.fields[name] = value
            self.labels[name] = label
            self.boxes[name] = box
        layout.addLayout(self.grid)
        self.configure_for(())

    def configure_for(self, member_names, memory=None) -> None:
        names = tuple(name for name in member_names if name in self.model.bars)
        members = [self.model.bars[name] for name in names]
        geometry = {}
        if names and memory is not None:
            geometry = memory.get("geometric_parameters", {})
        elif names:
            try:
                geometry = calculation_memory(self.model, names).get("geometric_parameters", {})
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                pass
        total_length = sum(
            dist(
                (self.model.nodes[member.start_node].x, self.model.nodes[member.start_node].y,
                 self.model.nodes[member.start_node].z),
                (self.model.nodes[member.end_node].x, self.model.nodes[member.end_node].y,
                 self.model.nodes[member.end_node].z),
            )
            for member in members
        )
        for name, field in self.fields.items():
            overrides = [dict(member.calculation_property_overrides).get(name) for member in members]
            if any(value is not None for value in overrides):
                uniform = all(value == overrides[0] for value in overrides)
                field.setText(CalculatorSectionProperties._format(overrides[0]) if uniform else "Variado")
            elif members:
                value = geometry.get(f"{name}_cm")
                field.setText(CalculatorSectionProperties._format(value / 100.0 if value is not None else total_length))
            else:
                field.setText("—")
