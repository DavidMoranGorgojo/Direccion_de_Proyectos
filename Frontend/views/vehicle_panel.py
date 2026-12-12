"""Panel lateral del vehículo simulado: lecturas frente a su rango, códigos, testigos y envío al chat."""
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from models import vehicle_sim as sim

PANEL_WIDTH = 380

_STYLE = """
QFrame#vehiclePanel, QWidget#simContent { background: #12151d; }
QScrollArea#simScroll { background: #12151d; border: none; }
QLabel { background: transparent; }
QLabel#simTitle { font-size: 15px; font-weight: 700; color: #ffffff; }
QLabel#simBanner { background: #3a2f12; color: #f0c05a; border-radius: 8px; padding: 6px 8px; font-weight: 600; }
QLabel#simSection { color: #7b8494; font-size: 11px; font-weight: 600; padding-top: 6px; }
QPushButton { background: #1e2330; border: 1px solid #2a303b; border-radius: 8px; padding: 5px 8px; }
QPushButton:checked { background: #12324a; border: 1px solid #0893fa; }
QPushButton#btnSendCase { background: #0893fa; border: none; color: #ffffff; font-weight: 600; padding: 9px; }
"""
_TOGGLE_STYLE = ("QPushButton { background: #1e2330; border: 1px solid #2f3541; border-radius: 8px;"
                 " padding: 5px 12px; } QPushButton:hover { border: 1px solid #0893fa; }")
_ROW = "padding: 5px 8px; border-radius: 8px; border: 1px solid {border}; background: {background};"
_ROW_OK = _ROW.format(border="#2a303b", background="#171b25")
_ROW_OUT = _ROW.format(border="#b23a48", background="#2a1f26") + " color: #ff8d97;"


def _label(text: str = "", name: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


def _choice(text: str, name: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setCheckable(True)
    return button


class VehiclePanel(QFrame):
    case_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("vehiclePanel")
        self.setStyleSheet(_STYLE)
        self.setMinimumWidth(PANEL_WIDTH)
        self.setMaximumWidth(PANEL_WIDTH)
        self._version, self._scenario = "V1.1", "normal"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(6)
        outer.addWidget(_label("Vehículo simulado · HTM-240", "simTitle"))
        self.banner = _label("DATOS SIMULADOS: no proceden de ningún vehículo real.", "simBanner")
        outer.addWidget(self.banner)

        content = QWidget()
        content.setObjectName("simContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 4, 0)
        body.setSpacing(4)

        body.addWidget(_label("VERSIÓN", "simSection"))
        row = QHBoxLayout()
        self.version_buttons = {}
        for version in sim.VERSIONS:
            button = _choice(version, "btnSimVersion")
            button.clicked.connect(lambda *_, v=version: self.set_version(v))
            row.addWidget(button)
            self.version_buttons[version] = button
        body.addLayout(row)

        body.addWidget(_label("ESCENARIO", "simSection"))
        self.scenario_buttons = {}
        for key, text in sim.SCENARIOS:
            button = _choice(text, "btnSimScenario")
            button.clicked.connect(lambda *_, k=key: self.set_scenario(k))
            body.addWidget(button)
            self.scenario_buttons[key] = button

        body.addWidget(_label("CÓDIGOS ACTIVOS", "simSection"))
        self.codes_label = _label()
        body.addWidget(self.codes_label)
        body.addWidget(_label("TESTIGOS", "simSection"))
        self.telltales_label = _label()
        body.addWidget(self.telltales_label)

        body.addWidget(_label("LECTURAS Y RANGO DOCUMENTADO", "simSection"))
        self.reading_labels = {}
        for reading in sim.build(self._scenario, self._version).readings:
            label = _label()
            body.addWidget(label)
            self.reading_labels[reading.sensor.key] = label
        body.addStretch()

        scroll = QScrollArea()
        scroll.setObjectName("simScroll")
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        outer.addWidget(scroll)

        self.status_label = _label()
        outer.addWidget(self.status_label)
        self.btn_send_case = QPushButton("Enviar el caso al chat")
        self.btn_send_case.setObjectName("btnSendCase")
        self.btn_send_case.clicked.connect(
            lambda *_: self.case_requested.emit(sim.compose_question(self.snapshot)))
        outer.addWidget(self.btn_send_case)
        self._refresh()

    def set_version(self, version: str) -> None:
        self._version = version
        self._refresh()

    def set_scenario(self, scenario: str) -> None:
        self._scenario = scenario
        self._refresh()

    def _refresh(self) -> None:
        snapshot = self.snapshot = sim.build(self._scenario, self._version)
        for key, button in self.version_buttons.items():
            button.setChecked(key == snapshot.version)
        for key, button in self.scenario_buttons.items():
            button.setChecked(key == snapshot.scenario)
        self.status_label.setText("")
        self.codes_label.setText("\n".join(
            f"{c.code} · {c.title}  ({c.source})" for c in snapshot.codes) or "Ninguno")
        self.telltales_label.setText(
            "\n".join(f"{i} · {n}" for i, n in snapshot.telltales) or "Ninguno encendido")
        for reading in snapshot.readings:
            sensor = reading.sensor
            label = self.reading_labels[sensor.key]
            mark = "  ⚠ FUERA DE RANGO" if reading.out else ""
            label.setText(f"{sensor.name}\n{reading.value_text}{mark}\n"
                          f"Rango: {sensor.range_text} · {sensor.source}")
            label.setStyleSheet(_ROW_OUT if reading.out else _ROW_OK)


def send_case(window, text: str) -> bool:
    """Envía el caso como una pregunta escrita, en un chat nuevo y sin tocar el borrador del usuario."""
    if not window.btn_send.isEnabled():
        return False
    draft = window.prompt.toPlainText()
    window.new_chat()                     # cada caso aparte: no se mezcla con otra versión o avería
    window.prompt.setPlainText(text)
    window.send()
    window.prompt.setPlainText(draft)
    return True


def install_vehicle_panel(window) -> VehiclePanel:
    """Añade a MainWindow el botón de cabecera y el panel (oculto) a la derecha del chat."""
    panel = VehiclePanel()
    panel.hide()
    window.ui.findChild(QHBoxLayout, "rootLayout").addWidget(panel)

    panel.btn_toggle = QPushButton("Vehículo simulado")
    panel.btn_toggle.setObjectName("btnVehicle")
    panel.btn_toggle.setStyleSheet(_TOGGLE_STYLE)
    window.ui.findChild(QHBoxLayout, "headerLayout").addWidget(panel.btn_toggle)

    def toggle(*_):
        panel.setVisible(panel.isHidden())
        QTimer.singleShot(0, window._update_widths)      # el chat cambia de ancho

    def request(text: str):
        sent = send_case(window, text)
        panel.status_label.setText("Caso enviado al chat." if sent else
                                   "Espera a que termine la operación en curso y vuelve a enviarlo.")

    panel.btn_toggle.clicked.connect(toggle)
    panel.case_requested.connect(request)
    return panel
