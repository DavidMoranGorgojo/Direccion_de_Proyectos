"""Botón «Panel de métricas» de la barra lateral, solo para administradores.

Ocultarlo es cuestión de interfaz: quien decide el acceso es el Backend (403 si no es admin).
La vista se importa al abrirla, para no cargarla en las sesiones de los técnicos.
"""

from PySide6.QtWidgets import QPushButton, QVBoxLayout

from services import session


def instalar(ventana) -> None:
    if session.rol != "admin":
        return
    boton = QPushButton("Panel de métricas")
    boton.setObjectName("btnMetricas")
    boton.clicked.connect(lambda: _abrir(ventana))
    ventana.ui.findChild(QVBoxLayout, "sidebarLayout").insertWidget(2, boton)  # bajo «Nuevo chat»


def _abrir(ventana) -> None:
    from views.metricas_window import PanelMetricas

    def caducada(mensaje: str) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(ventana, "Sesión caducada", mensaje)
        ventana.logged_out.emit()

    panel = PanelMetricas(ventana)
    panel.session_expired.connect(caducada)
    panel.open()
