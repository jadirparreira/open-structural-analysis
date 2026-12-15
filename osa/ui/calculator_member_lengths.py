"""Selected member or group's unbraced lengths in the calculator."""

from math import dist
from typing import ClassVar

from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from osa.memorial_data import calculation_memory
from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES
from osa.verification.tubular_profiles import FAMILIES as TUBULAR_FAMILIES

from .calculator_section_properties import CalculatorSectionProperties
from .palettes import PaletteTooltip
from .section_panel import SectionPanel


class CalculatorMemberLengths(QFrame):
    _FIELDS: ClassVar[tuple] = (
        ("Ly", "L<sub>y</sub>", "Comprimento destravado associado à flexão no eixo transversal y; nos formados a frio, corresponde a K_yL_y."),
        ("Lz", "L<sub>z</sub>", "Comprimento destravado associado à flexão no eixo transversal z; nos formados a frio, corresponde a K_zL_z."),
        ("Lt", "L<sub>t</sub>", "Comprimento destravado associado à torção em x; nos formados a frio, corresponde a K_xL_x."),
        ("Lb", "L<sub>b</sub>", "Comprimento sem contenção lateral para flambagem lateral com torção."),
    )
    _FORMED_ORDER: ClassVar[tuple[str, ...]] = ("Lt", "Ly", "Lz", "Lb")
    _NORMAL_ORDER: ClassVar[tuple[str, ...]] = ("Ly", "Lz", "Lt", "Lb")
    _FORMED_LABELS: ClassVar[dict[str, str]] = {
        "Lt": "K<sub>x</sub>L<sub>x</sub>",
        "Ly": "K<sub>y</sub>L<sub>y</sub>",
        "Lz": "K<sub>z</sub>L<sub>z</sub>",
        "Lb": "L<sub>b</sub>",
    }
    _NORMAL_LABELS: ClassVar[dict[str, str]] = {
        "Ly": "L<sub>y</sub>", "Lz": "L<sub>z</sub>",
        "Lt": "L<sub>t</sub>", "Lb": "L<sub>b</sub>",
    }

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
        self._items = {}
        for column, (name, symbol, description) in enumerate(self._FIELDS):
            item = QWidget(self)
            row = QHBoxLayout(item)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            label = QLabel(symbol, item)
            label.setObjectName("propertyName")
            label.setFixedWidth(48)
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
            self._items[name] = item
        layout.addLayout(self.grid)
        self.configure_for(())

    def configure_for(self, member_names, memory=None) -> None:
        names = tuple(name for name in member_names if name in self.model.bars)
        members = [self.model.bars[name] for name in names]
        formed = bool(members) and all(
            member.section in FORMED_FAMILIES | TUBULAR_FAMILIES for member in members
        )
        order = self._FORMED_ORDER if formed else self._NORMAL_ORDER
        label_map = self._FORMED_LABELS if formed else self._NORMAL_LABELS
        for column, name in enumerate(order):
            item = self._items[name]
            self.grid.removeWidget(item)
            self.grid.addWidget(item, 0, column)
            self.labels[name].setText(label_map[name])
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
