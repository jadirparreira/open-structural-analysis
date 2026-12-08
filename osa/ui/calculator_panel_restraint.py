"""Input dialog for a steel panel connected to a purlin flange."""

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
)


class CalculatorPanelRestraint(QDialog):
    def __init__(self, current, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Painel conectado à terça · Anexo F")
        self.setMinimumWidth(440)
        layout = QFormLayout(self)
        self.flange = QComboBox()
        for label, value in (("Sem contribuição do painel", 0), ("Mesa superior (+z)", 1), ("Mesa inferior (−z)", -1)):
            self.flange.addItem(label, value)
        self.flange.setCurrentIndex(self.flange.findData(current.get("F_mesa", 0)))
        layout.addRow("Mesa conectada", self.flange)
        self.span = QDoubleSpinBox()
        self.span.setRange(0.01, 9.99)
        self.span.setSuffix(" m")
        self.span.setValue(current.get("F_vao", 1.0))
        layout.addRow("Vão", self.span)
        self.continuous = QCheckBox("Barra contínua")
        self.continuous.setChecked("F_relacao" in current)
        layout.addRow(self.continuous)
        self.ratio = QDoubleSpinBox()
        self.ratio.setRange(1.0, 100.0)
        self.ratio.setSingleStep(0.1)
        self.ratio.setValue(current.get("F_relacao", 1.0))
        layout.addRow("Maior relação entre vãos adjacentes", self.ratio)

        conditions = QLabel(
            "Confirme o travamento lateral das duas mesas nos apoios e as dimensões, "
            "conectores, arruelas e espaçamentos exigidos em F.1. Em barras contínuas por "
            "sobreposição, confira o traspasse. Exclua balanços e trechos entre um ponto "
            "de inflexão e o apoio adjacente, conforme F.4."
        )
        conditions.setWordWrap(True)
        conditions.setMaximumWidth(440)
        layout.addRow(conditions)
        self.confirmed = QCheckBox("Conferi e atendo às condições de F.1 e F.4")
        layout.addRow(self.confirmed)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        def update():
            enabled = bool(self.flange.currentData())
            for widget in (self.span, self.continuous, self.confirmed, conditions):
                widget.setEnabled(enabled)
            self.ratio.setEnabled(enabled and self.continuous.isChecked())
            buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not enabled or self.confirmed.isChecked())

        self.flange.currentIndexChanged.connect(update)
        self.continuous.toggled.connect(update)
        self.confirmed.toggled.connect(update)
        update()

    def values(self):
        side = self.flange.currentData()
        return {
            "F_mesa": side or None,
            "F_vao": self.span.value() if side else None,
            "F_relacao": self.ratio.value() if side and self.continuous.isChecked() else None,
        }
