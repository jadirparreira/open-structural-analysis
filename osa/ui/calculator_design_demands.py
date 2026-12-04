"""Read-only design-demand envelope for the selected calculator element."""

from typing import ClassVar

from osa.services.member_design_demands import member_design_demands

from .calculator_design_parameters import _PropertiesBlock
from .calculator_section_properties import CalculatorSectionProperties


class CalculatorDesignDemands(_PropertiesBlock):
    _FIELDS: ClassVar[tuple] = (
        ("Nc", "N<sub>c,Sd</sub>", "Maior força normal de compressão", "kN"),
        ("Nt", "N<sub>t,Sd</sub>", "Maior força normal de tração", "kN"),
        ("Vy", "V<sub>y,Sd</sub>", "Maior força cortante em módulo no eixo local y", "kN"),
        ("Vz", "V<sub>z,Sd</sub>", "Maior força cortante em módulo no eixo local z", "kN"),
        ("Mx", "M<sub>x,Sd</sub>", "Maior momento torsor em módulo no eixo local x", "kN·m"),
        ("My", "M<sub>y,Sd</sub>", "Maior momento fletor em módulo em torno do eixo local y", "kN·m"),
        ("Mz", "M<sub>z,Sd</sub>", "Maior momento fletor em módulo em torno do eixo local z", "kN·m"),
    )

    def __init__(self, model, parent=None):
        super().__init__(model, "Solicitações de cálculo", parent, columns=4)
        self.grid.setVerticalSpacing(10)
        for index, (name, symbol, description, unit) in enumerate(self._FIELDS):
            self._add_field(name, symbol, description, unit, index % 4, row_index=index // 4)
            self.labels[name].setFixedWidth(44)
        self.configure_for(())

    def configure_for(self, member_names) -> None:
        values = member_design_demands(self.model, member_names)
        for name, field in self.fields.items():
            field.setText(CalculatorSectionProperties._format(values[name]))
