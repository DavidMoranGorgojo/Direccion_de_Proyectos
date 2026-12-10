"""Añade el acceso al modo guiado a la ventana principal sin modificarla."""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QPushButton


class _GuardarAlCerrar(QObject):
    """Al cerrar la ventana principal no se pierde un procedimiento a medias."""

    def __init__(self, ventana, parent):
        super().__init__(parent)
        self._ventana = ventana

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Close:
            _terminar(self._ventana)
        return False


def _terminar(ventana) -> None:
    ventana.abandonar()
    ventana.hide()


def abrir(chat) -> None:
    ventana = getattr(chat, "_modo_guiado", None)
    if ventana is None:
        from views.procedure_window import ProcedureWindow
        ventana = chat._modo_guiado = ProcedureWindow(chat.username, chat)
        ventana.sesion_caducada.connect(chat.logged_out.emit)
        chat.logged_out.connect(lambda: _terminar(ventana))
        chat.installEventFilter(_GuardarAlCerrar(ventana, chat))
    elif not ventana.isVisible():
        ventana.reiniciar()
    ventana.show()
    ventana.raise_()
    ventana.activateWindow()


def instalar(chat) -> None:
    """Botón «Modo guiado» en la barra lateral, debajo de «Nuevo chat»."""
    boton = QPushButton("Modo guiado", chat)
    boton.setObjectName("btnGuiado")
    # El tipo de otro layout de la ventana: así coincide también con el Qt simulado de los tests
    chat.ui.findChild(type(chat.chat_layout), "sidebarLayout").insertWidget(2, boton)
    boton.clicked.connect(lambda *_: abrir(chat))
