"""Gestión de usuarios (solo administradores): lista, alta y baja.

La baja desactiva la cuenta sin borrar nada. Si quien se va tiene incidencias sin resolver, hay que elegir
quién las lleva.
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from services import session, usuarios

ROLES = {"usuario": "Técnico", "admin": "Administrador"}
NOMBRE_USUARIO = re.compile(r"[a-z0-9._-]{1,64}")     # lo mismo que admite el Backend
CLAVE_MINIMA = 8


def _botones(dialogo: QDialog, texto: str) -> QPushButton:
    """Aceptar (con el texto de la acción) y Cancelar. Devuelve el de aceptar."""
    caja = QDialogButtonBox()
    aceptar = caja.addButton(texto, QDialogButtonBox.AcceptRole)
    caja.addButton("Cancelar", QDialogButtonBox.RejectRole)
    caja.accepted.connect(dialogo.accept)
    caja.rejected.connect(dialogo.reject)
    dialogo.layout().addWidget(caja)
    return aceptar


class DialogoAlta(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("altaUsuario")
        self.setWindowTitle("Dar de alta un usuario")
        self.setMinimumWidth(380)
        raiz = QVBoxLayout(self)
        formulario = QFormLayout()
        self.usuario, self.nombre, self.clave = QLineEdit(), QLineEdit(), QLineEdit()
        self.usuario.setPlaceholderText("sin espacios, p. ej. marta.garcia")
        self.usuario.setMaxLength(64)
        self.nombre.setMaxLength(100)
        self.clave.setEchoMode(QLineEdit.Password)
        self.clave.setPlaceholderText(f"mínimo {CLAVE_MINIMA} caracteres")
        self.clave.setMaxLength(72)
        self.rol = QComboBox()
        for clave, rotulo in ROLES.items():
            self.rol.addItem(rotulo, clave)
        for rotulo, campo in (("Usuario", self.usuario), ("Nombre", self.nombre), ("Contraseña", self.clave)):
            campo.setMinimumHeight(32)
            campo.textChanged.connect(lambda _: self._revisar())
            formulario.addRow(rotulo, campo)
        formulario.addRow("Rol", self.rol)
        raiz.addLayout(formulario)
        self.aceptar = _botones(self, "Dar de alta")
        self._revisar()

    def datos(self) -> dict:
        return {"nombre_usuario": self.usuario.text().strip().lower(), "nombre": self.nombre.text().strip(),
                "contrasena": self.clave.text(), "rol": self.rol.currentData()}

    def _revisar(self) -> None:
        d = self.datos()
        self.aceptar.setEnabled(bool(NOMBRE_USUARIO.fullmatch(d["nombre_usuario"]) and d["nombre"])
                                and len(d["contrasena"]) >= CLAVE_MINIMA)


class DialogoBaja(QDialog):
    def __init__(self, parent, usuario: dict, todos: list[dict]):
        super().__init__(parent)
        self.setObjectName("bajaUsuario")
        self.setWindowTitle("Dar de baja")
        self.setMinimumWidth(380)
        raiz = QVBoxLayout(self)
        self.responsable: QComboBox | None = None
        pendientes = usuario.get("incidencias_pendientes", 0)
        texto = (f"{usuario['nombre']} ({usuario['nombre_usuario']}) no podrá volver a entrar. "
                 "Sus datos se conservan.")
        if pendientes:
            texto += (f"\n\nTiene {pendientes} incidencia(s) sin resolver. "
                      "Elige quién las lleva a partir de ahora:")
        aviso = QLabel(texto)
        aviso.setTextFormat(Qt.PlainText)
        aviso.setWordWrap(True)
        raiz.addWidget(aviso)
        if pendientes:
            self.responsable = QComboBox()
            self.responsable.addItem("Elige un usuario…", None)
            for otro in todos:
                if otro["activo"] and otro["id"] != usuario["id"]:
                    self.responsable.addItem(f"{otro['nombre']} ({otro['nombre_usuario']})", otro["id"])
            self.responsable.currentIndexChanged.connect(lambda _: self._revisar())
            raiz.addWidget(self.responsable)
        self.aceptar = _botones(self, "Dar de baja")
        self._revisar()

    def elegido(self) -> int | None:
        return None if self.responsable is None else self.responsable.currentData()

    def _revisar(self) -> None:
        self.aceptar.setEnabled(self.responsable is None or self.elegido() is not None)


class PanelUsuarios(QDialog):
    session_expired = Signal(str)
    en_curso: set = set()  # mantiene vivos los hilos aunque se cierre el panel antes de que acaben

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panelUsuarios")
        self.setWindowTitle("Usuarios")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(700, 480)
        self._usuarios: list[dict] = []
        raiz = QVBoxLayout(self)

        self.tabla = QTableWidget(0, 4)
        self.tabla.setObjectName("tablaUsuarios")
        self.tabla.setHorizontalHeaderLabels(["Usuario", "Nombre", "Rol", "Estado"])
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tabla.itemSelectionChanged.connect(self._revisar)
        raiz.addWidget(self.tabla)

        self.estado = QLabel()
        self.estado.setObjectName("estadoUsuarios")
        self.estado.setWordWrap(True)
        raiz.addWidget(self.estado)

        botones = QHBoxLayout()
        self.btn_alta = QPushButton("Dar de alta…")
        self.btn_alta.setObjectName("btnAltaUsuario")
        self.btn_alta.clicked.connect(lambda _=False: self._alta())
        self.btn_baja = QPushButton("Dar de baja…")
        self.btn_baja.setObjectName("btnBajaUsuario")
        self.btn_baja.clicked.connect(lambda _=False: self._baja())
        botones.addWidget(self.btn_alta)
        botones.addStretch()
        botones.addWidget(self.btn_baja)
        raiz.addLayout(botones)
        self._revisar()
        self.cargar()

    # ------------------------------------------------------------ red
    def _lanzar(self, operacion, al_ir_bien) -> None:
        hilo = usuarios.UserWorker(operacion)
        PanelUsuarios.en_curso.add(hilo)
        self.btn_alta.setEnabled(False)
        self.btn_baja.setEnabled(False)

        def listo(resultado, h=hilo):
            h.wait()
            PanelUsuarios.en_curso.discard(h)
            self.btn_alta.setEnabled(True)
            self._revisar()
            if resultado.session_expired:
                self.close()
                self.session_expired.emit(resultado.error)
            elif resultado.ok:
                al_ir_bien(resultado.data)
            else:
                self.estado.setText(resultado.error)

        hilo.done.connect(listo)
        hilo.start()

    def cargar(self, aviso: str = "") -> None:
        self.estado.setText(aviso or "Cargando…")
        self._lanzar(usuarios.list_users, lambda data: self._mostrar(data.get("usuarios", []), aviso))

    def _mostrar(self, lista: list[dict], aviso: str) -> None:
        self._usuarios = lista
        self.tabla.clearSelection()
        self.tabla.setRowCount(len(lista))
        for f, u in enumerate(lista):
            celdas = (u["nombre_usuario"], u["nombre"], ROLES.get(u["rol"], u["rol"]),
                      "Activo" if u["activo"] else "De baja")
            for c, valor in enumerate(celdas):
                self.tabla.setItem(f, c, QTableWidgetItem(str(valor)))
        self.estado.setText(aviso)
        self._revisar()

    # ------------------------------------------------------------ acciones
    def _elegido(self) -> dict | None:
        filas = self.tabla.selectionModel().selectedRows()
        return self._usuarios[filas[0].row()] if filas and filas[0].row() < len(self._usuarios) else None

    def _revisar(self) -> None:
        u = self._elegido()
        # No se ofrece la baja propia ni la de quien ya está de baja; el Backend lo rechaza igualmente.
        self.btn_baja.setEnabled(bool(u and u["activo"] and str(u["id"]) != str(session.user_id)))

    def _alta(self) -> None:
        dialogo = DialogoAlta(self)
        if dialogo.exec() != QDialog.Accepted:
            return
        datos = dialogo.datos()
        self._lanzar(lambda: usuarios.create_user(datos),
                     lambda _: self.cargar(f"Usuario «{datos['nombre_usuario']}» dado de alta."))

    def _baja(self) -> None:
        u = self._elegido()
        if u is None:
            return
        dialogo = DialogoBaja(self, u, self._usuarios)
        if dialogo.exec() != QDialog.Accepted:
            return
        responsable = dialogo.elegido()
        self._lanzar(lambda: usuarios.deactivate_user(u["id"], responsable),
                     lambda _: self.cargar(f"Usuario «{u['nombre_usuario']}» dado de baja."))
