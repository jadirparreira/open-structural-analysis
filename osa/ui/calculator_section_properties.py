"""Read-only section properties shared with the calculation memorial."""

from math import isfinite, sqrt
from typing import ClassVar

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QSizePolicy,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from osa.memorial_data import member_section_properties
from osa.sections import calculate_section_properties
from osa.verification.cold_formed_buckling import FAMILIES as FORMED_FAMILIES, section as formed_section

from .calculator_selectors import CalculatorProfileSelector, CalculatorSelector
from .common import SECTION_PROFILE_DATA, SECTION_PROFILE_OPTIONS
from .palettes import PaletteTooltip
from .section_panel import SectionPanel


class _CriticalMemberItemDelegate(QStyledItemDelegate):
    """Bold the highest-utilization member only in the identity popup."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        font = option.font
        font.setBold(bool(index.data(Qt.ItemDataRole.UserRole + 1)))
        option.font = font


class CalculatorSectionProperties(QFrame):
    section_changed = Signal(str)
    profile_changed = Signal(str, dict)
    identity_changed = Signal(str)

    _DIMENSIONS: ClassVar[tuple] = (
        ("d", "d", "mm", "Altura total da seção"),
        ("bf", "b<sub>f</sub>", "mm", "Largura da mesa"),
        ("tw", "t<sub>w</sub>", "mm", "Espessura da alma"),
        ("tf", "t<sub>f</sub>", "mm", "Espessura da mesa"),
        ("d_prime", "d′", "mm", "Altura livre da alma entre as concordâncias"),
        ("r", "r", "mm", "Raio de concordância"),
    )
    _PROPERTIES: ClassVar[tuple] = (
        ("area", "A<sub>g</sub>", "cm²", "Área bruta da seção"),
        ("mass", "m", "kg/m", "Massa por unidade de comprimento"),
        ("Iy", "I<sub>y</sub>", "cm⁴", "Momento de inércia em torno do eixo local y"),
        ("Iz", "I<sub>z</sub>", "cm⁴", "Momento de inércia em torno do eixo local z"),
        ("Wy", "W<sub>y</sub>", "cm³", "Módulo resistente elástico em torno do eixo local y"),
        ("Wz", "W<sub>z</sub>", "cm³", "Módulo resistente elástico em torno do eixo local z"),
        ("Zy", "Z<sub>y</sub>", "cm³", "Módulo resistente plástico em torno do eixo local y"),
        ("Zz", "Z<sub>z</sub>", "cm³", "Módulo resistente plástico em torno do eixo local z"),
        ("ry", "r<sub>y</sub>", "cm", "Raio de giração em torno do eixo local y"),
        ("rz", "r<sub>z</sub>", "cm", "Raio de giração em torno do eixo local z"),
        ("rt", "r<sub>t</sub>", "cm", "Raio de giração para torção usado no memorial"),
        ("It", "J", "cm⁴", "Constante de torção da seção (It no memorial)"),
        ("Cw", "C<sub>w</sub>", "cm⁶", "Constante de empenamento da seção"),
    )

    def __init__(self, parent=None, *, model=None):
        super().__init__(parent)
        self.model = model
        self._member = None
        self._tooltip = PaletteTooltip(self.window())
        self.setObjectName("calculatorSectionProperties")
        self.setStyleSheet(
            "QFrame#calculatorSectionProperties { background: #ffffff; "
            "border: 1px solid #d0d7de; border-radius: 8px; }"
            "QComboBox { min-height: 30px; padding: 2px 9px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #57606a; }"
            "QComboBox::drop-down { width: 0; border: 0; }"
            "QComboBox::down-arrow { image: none; }"
            "QLineEdit { min-height: 30px; padding: 2px 9px; border: 1px solid #d0d7de; "
            "border-radius: 6px; background: #ffffff; color: #57606a; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        title = QLabel("Propriedades da seção")
        title.setObjectName("propertyTitle")
        layout.addWidget(title)
        selectors = QGridLayout()
        selectors.setHorizontalSpacing(12)
        selectors.setVerticalSpacing(4)
        for column in range(3):
            selectors.setColumnStretch(column, 1)
        self.identity_selector = CalculatorSelector(self)
        self.identity_selector.setAccessibleName("Identidade da barra selecionada")
        self.identity_selector.view().setItemDelegate(
            _CriticalMemberItemDelegate(self.identity_selector.view())
        )
        self.identity_selector.currentIndexChanged.connect(self._identity_selected)
        self.identity_value = QLineEdit(self)
        self.identity_value.setReadOnly(True)
        self.identity_value.setAccessibleName("Identidade da barra")
        identity_label = QLabel("Identidade")
        identity_label.setObjectName("propertySection")
        identity_label.setBuddy(self.identity_selector)
        selectors.addWidget(identity_label, 0, 0)
        selectors.addWidget(self.identity_selector, 1, 0)
        selectors.addWidget(self.identity_value, 1, 0)
        self.section_selector = CalculatorSelector(self)
        self.section_selector.setPlaceholderText("Indefinido")
        self.section_selector.setAccessibleName("Seção")
        self.section_selector.currentTextChanged.connect(self._section_selected)
        self.profile_selector = CalculatorProfileSelector(self)
        self.profile_selector.setPlaceholderText("Indefinido")
        self.profile_selector.setAccessibleName("Perfil")
        self.profile_selector.setMinimumWidth(0)
        self.profile_selector.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.profile_selector.currentTextChanged.connect(self._profile_selected)
        for column, (name, selector) in enumerate((
            ("Seção", self.section_selector), ("Perfil", self.profile_selector),
        ), start=1):
            label = QLabel(name)
            label.setObjectName("propertySection")
            label.setBuddy(selector)
            selectors.addWidget(label, 0, column)
            selectors.addWidget(selector, 1, column)
        layout.addLayout(selectors)
        self.grid = QGridLayout()
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(10)
        for column in range(4):
            self.grid.setColumnStretch(column, 1)
        layout.addLayout(self.grid)
        self.fields = {}
        self.labels = {}
        self.boxes = {}
        self._signature = None
        self._field_layout = None
        self._sections = None
        self._profiles = None
        self.configure_for(None)
        self.configure_identity(())

    def configure_identity(
        self,
        member_names,
        selected_name: str | None = None,
        critical_names=(),
    ) -> str | None:
        names = tuple(member_names)
        grouped = len(names) > 1
        self.identity_selector.setVisible(grouped)
        self.identity_value.setVisible(not grouped)
        if not grouped:
            identity = names[0] if names else ""
            self.identity_value.setText(identity)
            return identity or None
        critical = set(critical_names)
        with QSignalBlocker(self.identity_selector):
            self.identity_selector.clear()
            for name in names:
                self.identity_selector.addItem(name, name)
                self.identity_selector.setItemData(
                    self.identity_selector.count() - 1,
                    name in critical,
                    Qt.ItemDataRole.UserRole + 1,
                )
            index = self.identity_selector.findData(selected_name)
            self.identity_selector.setCurrentIndex(index if index >= 0 else 0)
        return self.identity_selector.currentData()

    def _identity_selected(self, _index: int) -> None:
        name = self.identity_selector.currentData()
        if name:
            self.identity_changed.emit(str(name))

    def configure_for(self, member) -> None:
        self._member = member
        self._sync_selectors(member)
        signature = (
            member.section, member.profile, member.section_geometry,
            member.section_mirrored, member.material_values,
            dict(member.calculation_property_overrides).get("ri_formed") if member.section in FORMED_FAMILIES else None,
        ) if member else ()
        if signature == self._signature:
            return
        self._signature = signature
        stored = member.geometry_dict() if member else {}
        values = dict(stored)
        if member:
            try:
                values.update(member_section_properties(member))
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                pass
            try:
                density = member.material_values[3] / 9.80665e-3
                properties = calculate_section_properties(
                    member.section, stored, density, mirror_z=member.section_mirrored,
                )
                values["mass"] = properties.mass_kg_m
                values.setdefault("area", properties.area_cm2)
                values.setdefault("Iy", properties.iy_cm4)
                values.setdefault("Iz", properties.iz_cm4)
                values.setdefault("It", properties.j_cm4)
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                pass
        dimensions = self._DIMENSIONS
        family = member.section if member else ""
        if family in FORMED_FAMILIES:
            dimensions = self._DIMENSIONS[:2] + (
                ("t", "t", "mm", "Espessura da chapa"),
                ("ri", "r<sub>i</sub>", "mm", "Raio interno de dobra usado na verificação"),
            )
            if family in {"C Formado", "Z90 Formado", "Cartola Formado"}:
                dimensions += (("c", "D", "mm", "Comprimento do enrijecedor"),)
            try:
                radius = dict(member.calculation_property_overrides).get("ri_formed", stored.get("ri", stored["t"]))
                sec = formed_section(family, tuple(sorted({**stored, "ri": radius}.items())), member.section_mirrored)
                iy, iz = float(sec.inertia[1, 1]), float(sec.inertia[0, 0])
                values.update(
                    ri=radius, area=sec.area/100, Iy=iy/1e4, Iz=iz/1e4, It=sec.torsion/1e4,
                    Wy=iy/float(abs(sec.fibres[:, 1]).max())/1000,
                    Wz=iz/float(abs(sec.fibres[:, 0]).max())/1000,
                    ry=sqrt(iy/sec.area)/10, rz=sqrt(iz/sec.area)/10,
                    rt=sqrt((iy+iz)/sec.area+float(sec.shear_center@sec.shear_center))/10,
                    Cw=sec.warping/1e6,
                )
            except (TypeError, ValueError, KeyError, ArithmeticError):
                pass
        elif family in {"Tubular Circular", "Tubular Quadrado", "Tubular Retangular"}:
            dimension_keys = {
                "Tubular Circular": (("D", "D", "Diâmetro externo"), ("t", "t", "Espessura")),
                "Tubular Quadrado": (("b", "b", "Largura externa"), ("t", "t", "Espessura")),
                "Tubular Retangular": (("b", "b", "Largura externa"), ("h", "h", "Altura externa"),
                                       ("t", "t", "Espessura")),
            }[family]
            dimensions = tuple((key, label, "mm", description) for key, label, description in dimension_keys)
            try:
                from osa.verification.tubular_profiles import _tube_section
                section = _tube_section(member)
                values.update(
                    {key: section[f"{key}_mm"] for key in ("b", "h", "t") if section.get(f"{key}_mm") is not None},
                    area=section["Ag_cm2"], Iy=section["Iy_cm4"], Iz=section["Iz_cm4"],
                    Wy=section["Wy_cm3"], Wz=section["Wz_cm3"], ry=section["ry_cm"],
                    rz=section["rz_cm"], rt=section["r0_cm"], It=section["J_cm4"],
                )
                if section["D_mm"] is not None:
                    values["D"] = section["D_mm"]
                    values["Zy"] = values["Zz"] = section["Zp_cm3"]
            except (TypeError, ValueError, KeyError, ArithmeticError):
                pass
        elif family in {"W Laminado", "HP Laminado"} and all(key in values for key in ("d", "tf", "r")):
            values["d_prime"] = values["d"] - 2 * (values["tf"] + values["r"])
        elif family == "I Laminado":
            dimensions = dimensions[:4] + (
                ("d_prime", "d′", "mm", "Altura da alma estimada para a verificação de cisalhamento: d − 2tf − 2r"),
                ("r", "r", "mm", "Raio interno adotado no cálculo; sem valor informado, usa-se tf"),
            )
            if "d" in values and "tf" in values:
                radius = stored.get("r1", stored.get("r1_mm", values["tf"]))
                values["r"] = float(radius)
                values["d_prime"] = values["d"] - 2 * (values["tf"] + values["r"])
        elif family and family not in {"W Laminado", "HP Laminado"}:
            expected = {
                "U Laminado": {"d", "bf", "tw", "tf", "r", "h"},
                "L Laminado": {"b", "t"},
                "T Laminado": {"d", "bf", "tw", "tf"},
            }.get(family, set())
            expected = {
                "Barra Circular": {"d"},
                "Barra Quadrada": {"b"},
                "Barra Retangular": {"b", "h"},
            }.get(family, expected)
            dimensions = tuple(field for field in dimensions if field[0] in expected)
            for key, symbol, description in (
                ("b", "b", "Largura da seção"), ("h", "h", "Altura da seção"),
                ("t", "t", "Espessura da seção"), ("D", "D", "Diâmetro externo da seção"),
            ):
                if key in expected:
                    dimensions += ((key, symbol, "mm", description),)
        properties = tuple(
            field for field in self._PROPERTIES
            if (field[0] != "Cw" or family not in {"L Laminado", "T Laminado"})
            and (family not in FORMED_FAMILIES or field[0] not in {"Zy", "Zz"})
            and (family not in {"Tubular Quadrado", "Tubular Retangular"} or field[0] not in {"Zy", "Zz", "Cw"})
            and (family not in {"Tubular Circular", "Barra Circular", "Barra Quadrada", "Barra Retangular"} or field[0] != "Cw")
        )
        if family in FORMED_FAMILIES or family.startswith(("Tubular ", "Barra ")):
            properties = tuple(
                (key, "r<sub>0</sub>", unit, "Raio polar de giração em torno do centro de torção")
                if key == "rt" else (key, symbol, unit, description)
                for key, symbol, unit, description in properties
            )
        fields = (*dimensions, *properties)
        if fields == self._field_layout:
            for key, field in self.fields.items():
                field.setText(self._format(values.get(key)))
            return
        self._field_layout = fields
        self._tooltip.dismiss()
        while self.grid.count():
            item = self.grid.takeAt(0)
            item.widget().deleteLater()
        self.fields.clear()
        self.labels.clear()
        self.boxes.clear()
        for index, (key, symbol, unit, description) in enumerate(fields):
            field = QWidget(self)
            field_layout = QHBoxLayout(field)
            field_layout.setContentsMargins(0, 0, 0, 0)
            field_layout.setSpacing(6)
            label = QLabel(symbol, field)
            label.setObjectName("propertyName")
            label.setFixedWidth(28)
            self._tooltip.track(label, description, placement="above")
            field_layout.addWidget(label)
            box, value = SectionPanel._unit_box(unit)
            value.setAccessibleName(description)
            number = values.get(key)
            value.setText(self._format(number))
            field_layout.addWidget(box, 1)
            self.grid.addWidget(field, index // 4, index % 4)
            self.fields[key] = value
            self.labels[key] = label
            self.boxes[key] = box

    def _sync_selectors(self, member) -> None:
        if member is not None and self.model is not None:
            material_type = self.model.material_types.get(member.material, "Aço")
            sections = list(self.model.sections.get(material_type, ())) if member.material != "Indefinido" else []
        else:
            sections = list(SECTION_PROFILE_OPTIONS) if member else []
        family = member.section if member else ""
        if family and family not in sections:
            sections.append(family)
        with QSignalBlocker(self.section_selector):
            if sections != self._sections:
                self.section_selector.clear()
                self.section_selector.addItems([s.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado") for s in sections])
                self._sections = sections
            self.section_selector.setCurrentIndex(self.section_selector.findText(family.replace("C Formado", "Ue Formado").replace("Cartola Formado", "Cr Formado")) if family else -1)
            self.section_selector.setEnabled(member is not None and bool(sections))
        self._populate_profiles(family, member.profile if member else "")

    def _populate_profiles(self, family: str, profile: str = "") -> None:
        profiles = tuple(SECTION_PROFILE_OPTIONS.get(family, ()))
        if profile and profile not in profiles:
            profiles += (profile,)
        signature = (family, profiles)
        with QSignalBlocker(self.profile_selector):
            if signature != self._profiles:
                self.profile_selector.clear()
                self.profile_selector.addItems(profiles)
                for index, name in enumerate(profiles):
                    data = SECTION_PROFILE_DATA.get(family, {}).get(name, {})
                    secondary = data.get("inch_name") or data.get("commercial_name")
                    if secondary:
                        self.profile_selector.setItemData(index, secondary, Qt.ItemDataRole.UserRole + 1)
                self._profiles = signature
            self.profile_selector.setCurrentIndex(self.profile_selector.findText(profile) if profile else -1)
            self.profile_selector.setEnabled(self._member is not None and self.profile_selector.count() > 0)

    def _section_selected(self, family: str) -> None:
        family = family.replace("Ue Formado", "C Formado").replace("Cr Formado", "Cartola Formado")
        if self._member is None or not family:
            return
        self._populate_profiles(family)
        self.section_changed.emit(family)

    def _profile_selected(self, profile: str) -> None:
        family = self.section_selector.currentText().replace("Ue Formado", "C Formado").replace("Cr Formado", "Cartola Formado")
        data = SECTION_PROFILE_DATA.get(family, {}).get(profile)
        if self._member is None or not data:
            return
        dimensions = (("b", "t") if family == "L Laminado" else
                      ("d", "bf", "c", "t") if family in {"C Formado", "Z90 Formado", "Cartola Formado"} else
                      ("d", "bf", "t") if family in {"U Formado", "Z Formado", "L Formado"} else ("d", "bf", "tw", "tf"))
        geometry = {name: float(data[f"{name}_mm"]) for name in dimensions if f"{name}_mm" in data}
        self.profile_changed.emit(profile, geometry)

    @staticmethod
    def _format(value) -> str:
        if value is None or not isfinite(float(value)):
            return "—"
        return f"{float(value):.3f}".rstrip("0").rstrip(".").replace(".", ",")
