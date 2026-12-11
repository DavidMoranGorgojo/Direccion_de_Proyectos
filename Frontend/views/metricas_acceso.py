"""Botones «Panel de métricas» y «Usuarios» de la barra lateral, solo para administradores.

Ocultarlo es cuestión de interfaz: quien decide el acceso es el Backend (403 si no es admin).
Cada vista se importa al abrirla, para no cargarla en las sesiones de los técnicos.
"""

from PySide6.QtWidgets import QPushButton, QVBoxLayout

from services import session


def instalar(ventana) -> None:
    if session.rol != "admin":
        return
    barra = ventana.ui.findChild(QVBoxLayout, "sidebarLayout")
    for posicion, (texto, nombre, abrir) in enumerate((("Panel de métricas", "btnMetricas", _abrir_metricas),
                                                      ("Usuarios", "btnUsuarios", _abrir_usuarios)), start=2):
        boton = QPushButton(texto)
        boton.setObjectName(nombre)
        boton.clicked.connect(lambda _=False, a=abrir: a(ventana))
        barra.insertWidget(posicion, boton)  # bajo «Nuevo chat»


def _abrir_metricas(ventana) -> None:
    from views.metricas_window import PanelMetricas
    _mostrar(ventana, PanelMetricas)


def _abrir_usuarios(ventana) -> None:
    from views.usuarios import PanelUsuarios
    _mostrar(ventana, PanelUsuarios)


def _mostrar(ventana, vista) -> None:
    def caducada(mensaje: str) -> None:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(ventana, "Sesión caducada", mensaje)
        ventana.logged_out.emit()

    panel = vista(ventana)
    panel.session_expired.connect(caducada)
    panel.open()
