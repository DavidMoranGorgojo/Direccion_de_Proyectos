"""Escalado a un especialista desde la ventana principal.

MainWindow crea un IncidentsFeature y le pasa cada burbuja; todo lo demás está aquí. Este módulo solo usa
widgets básicos: la ventana del histórico (views/incidencias.py) se importa al abrirla.
"""
from PySide6.QtWidgets import QFrame, QInputDialog, QLineEdit, QMessageBox, QPushButton

from models.message import Message
from models.response import STATUS_ERROR, STATUS_NO_EVIDENCE
from services import incidencias

ESCALATE_TEXT = "Escalar a especialista"
OFFERED_ON = (STATUS_NO_EVIDENCE, STATUS_ERROR)


class IncidentsFeature:
    def __init__(self, window):
        self.window = window
        self.history = None
        self._worker: incidencias.IncidentWorker | None = None
        header = window.ui.findChild(QFrame, "header").layout()
        self.btn_escalate = self._button(ESCALATE_TEXT, "btnEscalate", self.escalate)
        self.btn_history = self._button("Incidencias", "btnIncidents", self.open_history)
        header.addWidget(self.btn_escalate)
        header.addWidget(self.btn_history)

    @staticmethod
    def _button(text: str, name: str, action) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(name)
        button.clicked.connect(lambda _=False: action())
        return button

    def decorate(self, row, message: Message) -> None:
        """Ofrece escalar bajo las respuestas sin evidencia o con error."""
        if not message.is_user and message.status in OFFERED_ON:
            row.bubble.layout().addWidget(self._button(ESCALATE_TEXT, "btnEscalate", self.escalate))

    # ------------------------------------------------------------ escalado
    def escalate(self) -> None:
        """Escala la conversación abierta; el Backend copia los mensajes que tiene guardados."""
        conv = self.window.current
        if self._worker is not None:
            return
        if self.window._worker is not None:
            self._info("Espera a que llegue la respuesta antes de escalar.")
            return
        if conv is None or not conv.server_id:
            self._info("Esta conversación todavía no está guardada en el servidor: envía primero la consulta.")
            return
        comentario, accepted = QInputDialog.getText(
            self.window, "Escalar a un especialista",
            "Se enviará esta conversación. ¿Qué has comprobado ya? (opcional)", QLineEdit.Normal, "")
        if not accepted:
            return
        server_id = conv.server_id
        self.btn_escalate.setEnabled(False)
        self._worker = incidencias.IncidentWorker(lambda: incidencias.escalate(server_id, comentario.strip()))
        self._worker.done.connect(self._on_escalated)
        self._worker.start()

    def _on_escalated(self, result: incidencias.IncidentResult) -> None:
        worker, self._worker = self._worker, None
        if worker:
            worker.wait()
        self.btn_escalate.setEnabled(True)
        if result.session_expired:
            QMessageBox.information(self.window, "Sesión caducada", result.error)
            self.window.logged_out.emit()
        elif not result.ok:
            QMessageBox.warning(self.window, "Incidencias", result.error)
        else:
            number = result.data.get("id")
            self._info(f"Se ha creado la incidencia nº {number}." if result.created else
                       f"La incidencia nº {number} de esta conversación sigue sin resolver: se ha actualizado.")

    def _info(self, text: str) -> None:
        QMessageBox.information(self.window, "Incidencias", text)

    # ------------------------------------------------------------ histórico
    def open_history(self) -> None:
        from views.incidencias import IncidentsWindow
        if self.history is None:
            self.history = IncidentsWindow(on_session_expired=self.window.logged_out.emit)
        else:
            self.history.close()               # cerrar y volver a mostrar la trae al frente
            self.history.reload()
        self.history.show()

    def close(self) -> None:
        """Al cerrarse la ventana principal: espera los hilos y cierra el histórico."""
        if self._worker is not None:
            self._worker.wait(3000)
        if self.history is not None:
            self.history.close()
