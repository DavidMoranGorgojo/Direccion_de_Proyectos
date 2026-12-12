from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

from models.criticality import Criticidad


class CriticalityBanner(QFrame):
    """Distintivo de criticidad: nivel, acción recomendada y dato documentado que lo justifica.
    Los colores por nivel están en style.qss; el nivel va además escrito."""

    def __init__(self, criticidad: Criticidad, parent=None):
        super().__init__(parent)
        self.setObjectName("criticality")
        self.setProperty("nivel", str(criticidad.nivel))
        col = QVBoxLayout(self)
        col.setContentsMargins(10, 8, 10, 8)
        col.setSpacing(2)
        self.title = self._label(f"CRITICIDAD: {criticidad.nombre.upper()}", "criticalityTitle", criticidad)
        self.action = self._label(criticidad.accion, "criticalityAction", criticidad)
        self.reason = self._label(criticidad.motivo, "criticalityReason", criticidad)
        for label in (self.title, self.action, self.reason):
            col.addWidget(label)

    @staticmethod
    def _label(text: str, name: str, criticidad: Criticidad) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        label.setProperty("nivel", str(criticidad.nivel))
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        return label
