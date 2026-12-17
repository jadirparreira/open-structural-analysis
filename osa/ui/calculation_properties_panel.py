"""Manual design-property overrides for the selected verification member."""

from __future__ import annotations

from math import dist
from typing import ClassVar

from osa.memorial_data import calculation_memory
from osa.verification.cold_formed_buckling import FAMILIES, LIPPED
from osa.verification.tubular_profiles import FAMILIES as TUBULAR_FAMILIES

from .common import *


class CalculationPropertiesPanel(QFrame):
    WIDTH = 300
    _TOOLTIPS: ClassVar[dict[str, str]] = {
        "Ly": "Comprimento destravado associado à flambagem por flexão em torno do eixo transversal y.",
        "Lz": "Comprimento destravado associado à flambagem por flexão em torno do eixo transversal z.",
        "Lt": "Comprimento destravado associado à flambagem por torção em torno do eixo longitudinal x.",
        "Lb": (
            "Comprimento sem contenção lateral usado na verificação de flambagem lateral com torção "
            "(FLT) e no cálculo de Cb (NBR 8800:2024, 5.4.2.3). "
            "No cálculo automático atual do OSA, Lb acompanha Ly."
        ),
        "Ct": (
            "Coeficiente de redução da área líquida efetiva à tração. "
            "O valor depende da norma aplicável e da configuração da ligação."
        ),
        "ri_formed": "Raio interno de dobra usado na verificação. Vazio adota a espessura da chapa.",
        "Lm": "Distância entre contenções que restringem o modo distorcional. Vazio deixa o comprimento crítico sem limitação.",
        "kphi": "Rigidez rotacional distribuída da contenção distorcional, em kN·cm/cm. A formulação analítica usa esse valor; os modos diretos por faixas finitas não incluem a mola.",
        "Cby": "Fator Cb,y associado à flexão no eixo de referência Y (momento M_y). Vazio adota 1,0.",
        "Cbz": "Fator Cb,z associado à flexão no eixo de referência Z (momento M_z). Vazio adota 1,0.",
        "Cmy": "Fator Cm associado à flexão no eixo de referência Y para a verificação de flambagem lateral com torção.",
        "Cmz": "Fator Cm associado à flexão no eixo de referência Z para a verificação de flambagem lateral com torção.",
        "a_web": "Distância entre enrijecedores transversais de alma que atendem ao item 9.5 da NBR 14762.",
        "An0": "Área líquida fora da ligação. Vazio usa a área bruta (seção sem furos).",
        "Cb": (
            "Fator de modificação da resistência à flambagem lateral com torção (FLT) "
            "para diagrama de momento não uniforme ao longo de Lb (NBR 8800:2024, "
            "5.4.2.3 a 5.4.2.5). O cálculo automático do OSA usa o diagrama de momentos. "
            "Informe um valor justificado pelas condições do elemento e pela norma."
        ),
    }
    _FIELDS: ClassVar[tuple[tuple[str, str, str, int, float, float], ...]] = (
        ("Ly", "L<sub>y</sub>", "m", 3, 0.001, 100_000.0),
        ("Lz", "L<sub>z</sub>", "m", 3, 0.001, 100_000.0),
        ("Lt", "L<sub>t</sub>", "m", 3, 0.001, 100_000.0),
        ("Lb", "L<sub>b</sub>", "m", 3, 0.001, 100_000.0),
        ("Ct", "C<sub>t</sub>", "", 3, 0.001, 1.0),
        ("Cb", "C<sub>b</sub>", "", 3, 1.0, 1.0e12),
    )
    _FORMED_FIELDS: ClassVar[tuple] = (
        ("ri_formed", "r<sub>i</sub>", "mm", 2, -1., 1000.),
        ("a_web", "a", "m", 3, .001, 100.),
        ("An0", "A<sub>n0</sub>", "mm²", 2, .01, 1e7),
        ("Lm", "L<sub>m</sub>", "m", 3, 0., 100_000.),
        ("kphi", "k<sub>φ</sub>", "kN·cm/cm", 3, 0., 1e12),
        ("Cby", "C<sub>b,y</sub>", "", 3, 1., 1e12),
        ("Cbz", "C<sub>b,z</sub>", "", 3, 1., 1e12),
        ("Cmy", "C<sub>m,y</sub>", "", 3, .001, 1e12),
        ("Cmz", "C<sub>m,z</sub>", "", 3, .001, 1e12),
    )
    _CB_SECTIONS: ClassVar[frozenset[str]] = frozenset({
        "I Laminado", "W Laminado", "HP Laminado", "U Laminado",
        "Barra Retangular", "Barra Quadrada",
    })
    _LB_SECTIONS: ClassVar[frozenset[str]] = _CB_SECTIONS | {"T Laminado"}
    _LT_SECTIONS: ClassVar[frozenset[str]] = frozenset(
        {"I Laminado", "W Laminado", "HP Laminado", "U Laminado"}
    )

    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.setObjectName("propertyPanel")
        self.setFixedWidth(self.WIDTH)
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self._member_names: tuple[str, ...] = ()
        self._automatic_lengths_m: dict[str, float] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)
        title = QLabel("Propriedades de Cálculo")
        title.setObjectName("propertyTitle")
        layout.addWidget(title)

        self._inputs: dict[str, QDoubleSpinBox] = {}
        self._formed_inputs: dict[str, QDoubleSpinBox] = {}
        self._displayed_values: dict[str, float] = {}
        self._labels: dict[str, QLabel] = {}
        self._reset_buttons: dict[str, QToolButton] = {}
        self._unit_labels: dict[str, QLabel] = {}
        fields_grid = QGridLayout()
        fields_grid.setContentsMargins(0, 0, 0, 0)
        fields_grid.setHorizontalSpacing(10)
        fields_grid.setVerticalSpacing(10)
        fields_grid.setColumnStretch(0, 1)
        fields_grid.setColumnStretch(1, 1)
        for index, (name, label_text, unit, decimals, minimum, maximum) in enumerate(self._FIELDS + self._FORMED_FIELDS):
            item = QWidget(self)
            item_layout = QVBoxLayout(item)
            item_layout.setContentsMargins(0, 0, 0, 0)
            item_layout.setSpacing(2)
            label_row = QWidget(item)
            label_layout = QHBoxLayout(label_row)
            label_layout.setContentsMargins(0, 0, 0, 0)
            label_layout.setSpacing(3)
            label = QLabel(label_text)
            label.setObjectName("propertyName")
            label.setToolTip(self._TOOLTIPS[name])
            self._labels[name] = label
            label_layout.addWidget(label)
            reset = QToolButton(label_row)
            reset.setAutoRaise(True)
            reset.setFixedSize(16, 16)
            reset.setIcon(QIcon(str(
                Path(__file__).parents[1] / "resources" / "icons" / "pen.svg"
            )))
            reset.setIconSize(QSize(13, 13))
            reset.setToolTip("Restaurar valor automático")
            reset.setAccessibleName(f"Restaurar valor automático de {name}")
            reset.setStyleSheet("QToolButton { color: #57606a; border: 0; padding: 0; }")
            reset.clicked.connect(lambda _checked=False, key=name: self._reset_value(key))
            reset.hide()
            self._reset_buttons[name] = reset
            label_layout.addWidget(reset)
            label_layout.addStretch(1)
            spin = QDoubleSpinBox()
            spin.setDecimals(decimals)
            spin.setRange(minimum, maximum)
            spin.setSingleStep(0.1 if unit == "m" else 0.05)
            spin.setKeyboardTracking(False)
            spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            spin.setAccessibleName(f"Valor manual de {name}")
            spin.setToolTip(self._TOOLTIPS[name])
            spin.editingFinished.connect(lambda key=name: self._value_changed(key))
            item_layout.addWidget(label_row)
            value_box = QFrame(item)
            value_box.setObjectName("unitValueBox")
            value_box.setToolTip(self._TOOLTIPS[name])
            value_box.setStyleSheet(
                "QFrame#unitValueBox { min-height: 30px; border: 1px solid #d0d7de; "
                "border-radius: 6px; background: #ffffff; }"
                "QFrame#unitValueBox QDoubleSpinBox { border: 0; background: transparent; "
                "color: #57606a; padding: 2px 9px; }"
                "QFrame#unitValueBox QLabel { color: #57606a; padding-right: 9px; }"
            )
            value_layout = QHBoxLayout(value_box)
            value_layout.setContentsMargins(0, 0, 0, 0)
            value_layout.setSpacing(0)
            value_layout.addWidget(spin, 1)
            unit_label = QLabel(unit)
            unit_label.setVisible(bool(unit))
            value_layout.addWidget(unit_label)
            self._unit_labels[name] = unit_label
            item_layout.addWidget(value_box)
            fields_grid.addWidget(item, index // 2, index % 2)
            if name in {"a_web", "An0", "ri_formed", "Lm", "kphi"}:
                self._formed_inputs[name] = spin
                spin.setSpecialValueText("—")
                if name not in {"ri_formed"}:
                    spin.setMinimum(0.)
                item.hide()
            else:
                self._inputs[name] = spin
        layout.addLayout(fields_grid)
        self.hide()

    def configure_for(self, member_names: tuple[str, ...] | list[str]) -> None:
        self._member_names = tuple(dict.fromkeys(
            name for name in member_names if name in self.window.model.bars
        ))
        memory = calculation_memory(self.window.model, self._member_names)
        geometric_parameters = memory.get("geometric_parameters", {})
        self._automatic_lengths_m = {
            name: float(value) / 100.0
            for name in ("Ly", "Lz", "Lt", "Lb")
            if (value := geometric_parameters.get(f"{name}_cm")) is not None
        }
        members = [self.window.model.bars[name] for name in self._member_names]
        sections = {member.section for member in members}
        formed = bool(sections) and sections <= FAMILIES
        tubular = bool(sections) and sections <= TUBULAR_FAMILIES
        has_unequal_angle = any(
            member.section == "L Formado"
            and (geometry := member.geometry_dict()).get("d") is not None
            and geometry.get("bf") is not None
            and abs(geometry["d"] - geometry["bf"])
            > 1e-8 * max(geometry["d"], geometry["bf"])
            for member in members
        )
        for name, _label, _unit, _decimals, _minimum, _maximum in self._FIELDS + self._FORMED_FIELDS:
            overrides = [dict(member.calculation_property_overrides) for member in members]
            values = [item.get(name) for item in overrides]
            present = [value for value in values if value is not None]
            display_values = values
            if name in {"Cby", "Cbz"}:
                display_values = [item.get(name, item.get("Cb", 1.0)) for item in overrides]
            spin = self._input(name)
            reset = self._reset_buttons[name]
            self._labels[name].setToolTip(self._TOOLTIPS[name])
            spin.setToolTip(self._TOOLTIPS[name])
            spin.parentWidget().setToolTip(self._TOOLTIPS[name])
            applicable = (
                name != "Cb" or sections <= self._CB_SECTIONS
            ) and (
                name != "Lb" or sections <= self._LB_SECTIONS
            ) and (
                name != "Lt" or sections <= self._LT_SECTIONS
            )
            if name in {"a_web", "An0", "ri_formed", "Lm", "kphi"}:
                visible = formed or (name == "An0" and tubular)
                if name in {"Lm", "kphi"}:
                    visible = bool(sections) and sections <= LIPPED
                spin.parentWidget().parentWidget().setVisible(visible)
                applicable = visible
            elif name == "Ct":
                spin.parentWidget().parentWidget().setVisible(True)
                applicable = True
            elif name in {"Cby", "Cbz"}:
                visible = formed and not has_unequal_angle
                spin.parentWidget().parentWidget().setVisible(visible)
                applicable = visible
            elif name in {"Cmy", "Cmz"}:
                visible = (
                    bool(sections)
                    and sections <= {"U Formado", "C Formado", "L Formado", "Cartola Formado"}
                    and not has_unequal_angle
                )
                spin.parentWidget().parentWidget().setVisible(visible)
                applicable = visible
            elif name == "Cb" and formed:
                spin.parentWidget().parentWidget().hide()
                applicable = False
            elif formed:
                applicable = True
                tips = {"Cb": "Fator Cb para a flambagem lateral com torção pela NBR 14762. Padrão: 1,0."}
                if name in tips:
                    self._labels[name].setToolTip(tips[name])
                    spin.setToolTip(tips[name])
            enabled = bool(members) and applicable
            spin.setEnabled(enabled)
            with QSignalBlocker(spin):
                shown = display_values[0] if display_values and display_values[0] is not None else self._initial_value(name)
                spin.setValue(shown)
            self._displayed_values[name] = spin.value()
            reset.setVisible(bool(present))
            reset.setEnabled(enabled)

    def _input(self, name):
        return self._formed_inputs[name] if name in self._formed_inputs else self._inputs[name]

    def _initial_value(self, name: str) -> float:
        if name in self._formed_inputs:
            return self._formed_inputs[name].minimum()
        if name in {"Ct", "Cb", "Cby", "Cbz", "Cmy", "Cmz"}:
            return 1.0
        if name in self._automatic_lengths_m:
            return max(0.001, self._automatic_lengths_m[name])
        lengths = []
        for member_name in self._member_names:
            member = self.window.model.bars[member_name]
            start, end = self.window.model.nodes[member.start_node], self.window.model.nodes[member.end_node]
            lengths.append(dist((start.x, start.y, start.z), (end.x, end.y, end.z)))
        return max(0.001, sum(lengths))

    def _value_changed(self, name: str) -> None:
        spin = self._input(name)
        if not spin.isEnabled():
            return
        value = spin.value()
        previous = self._displayed_values.get(name)
        if previous is not None and value == previous:
            return
        try:
            self._save_value(name, None if name in self._formed_inputs and value == spin.minimum() else value)
        except ValueError as error:
            with QSignalBlocker(spin):
                spin.setValue(previous if previous is not None else spin.minimum())
            self.window.verification_panel.status.setText(str(error))
            return
        self._displayed_values[name] = spin.value()

    def _reset_value(self, name: str) -> None:
        self._save_value(name, None)

    def _save_value(self, name: str, value: float | None) -> None:
        model = self.window.model
        changed = False
        preserve_existing_path = not all(model.bars[member].section in FAMILIES for member in self._member_names)
        if preserve_existing_path and hasattr(self.window, "begin_calculator_model_edit"):
            self.window.begin_calculator_model_edit()
        try:
            for member_name in self._member_names:
                before = dict(model.bars[member_name].calculation_property_overrides).get(name)
                if before != value:
                    model.update_bar_calculation_property(member_name, name, value)
                    changed = True
        finally:
            if preserve_existing_path and hasattr(self.window, "end_calculator_model_edit"):
                self.window.end_calculator_model_edit(self._member_names)
        if not changed:
            return
        self.window.refresh_scene()
        self.window.refresh_selected_property_panel(self.window.palette.active_group)
        affected = ", ".join(self._member_names)
        self.window.verification_panel.status.setText(
            f"Propriedades de cálculo de {affected} alteradas. "
            "Execute novamente a verificação desse elemento."
        )

    def reposition(self) -> None:
        prop = self.window.properties
        # This is an overlay child, not part of a parent layout. Its initial
        # QWidget height is therefore only the default (roughly one row),
        # which clips every control unless we apply the layout's size hint.
        self.adjustSize()
        panel_height = min(self.height(), max(1, self.window.height() - 24))
        self.resize(self.WIDTH, panel_height)
        x = prop.x() - self.width() - 12
        y = prop.y() + (prop.height() - self.height()) // 2
        x = max(12, min(x, self.window.width() - self.width() - 12))
        y = max(12, min(y, self.window.height() - self.height() - 12))
        self.move(
            x,
            y,
        )
        self.raise_()
