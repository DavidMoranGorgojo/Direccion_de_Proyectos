"""Ventana del modo guiado: elegir procedimiento, preparar, seguir los pasos y obtener el parte.

Todo el texto del documento se muestra como texto plano, tal y como llega del Backend.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QMarginsF, Qt, Signal
from PySide6.QtGui import (QColor, QFont, QPageLayout, QPageSize, QPdfWriter, QTextDocument, QTextFrameFormat,
                           QTextLength, QTextTable)
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from models import parte as modelo
from paths import icon
from services import procedimientos

ELIGE = "(elige)"
UNIDADES = ("", "l/min", "bar", "°C", "A", "V", "% PWM", "Nm", "mm")
_MARCA = Path(icon("check.svg")).as_posix()
# «10.7» es un decimal; «1.500» (millares), «V2.0» y «1.2.3» se dejan como están.
_PUNTO_DECIMAL = re.compile(r"(?<![\w.])(\d+)\.(\d{1,2})(?![\d.])")
ESTILO = """
QDialog, QScrollArea, QScrollArea > QWidget > QWidget { background: #171b25; border: none; }
QLabel { background: transparent; }
QLabel[rol="titulo"] { font-size: 18px; font-weight: 700; color: #ffffff; }
QLabel[rol="seccion"] { font-size: 12px; font-weight: 700; color: #75c4ff; padding-top: 8px; }
QLabel[rol="aviso"] { color: #f0c05a; }
QFrame[rol="paso"] { background: #1e2330; border: 1px solid #2a303b; border-radius: 10px; }
QListWidget, QPlainTextEdit, QComboBox, QLineEdit {
    background: #12151d; border: 1px solid #2f3647; border-radius: 6px; padding: 4px 8px; }
QComboBox QAbstractItemView { background: #1e2330; selection-background-color: #0893fa; }
QPushButton { background: #2b313c; border: 1px solid #3a4250; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { background: #3a4250; }
QPushButton:disabled { color: #7b8494; }
QCheckBox::indicator { width: 16px; height: 16px; background: #ffffff; border: 1px solid #8a93a3; border-radius: 3px; }
/* diálogo de exportar: sin esto la lista de carpetas es texto claro sobre blanco */
QTreeView, QListView { background: #12151d; color: #e6e8ec; }
QHeaderView::section { background: #212836; color: #e6e8ec; border: none; padding: 4px 8px; }
""" + f'QCheckBox::indicator:checked {{ image: url("{_MARCA}"); }}\n'


def medida_con_unidad(texto: str, unidad: str) -> str:
    """«11» + «l/min» -> «11 l/min». Sin número no hay medida; la unidad no se repite."""
    texto = _PUNTO_DECIMAL.sub(r"\1,\2", texto.strip())
    if not texto or not unidad or texto.endswith(unidad):
        return texto
    return f"{texto} {unidad}"


def _etiqueta(texto: str, rol: str = "") -> QLabel:
    etiqueta = QLabel()
    etiqueta.setTextFormat(Qt.PlainText)
    etiqueta.setWordWrap(True)
    etiqueta.setTextInteractionFlags(Qt.TextSelectableByMouse)
    etiqueta.setText(texto)
    if rol:
        etiqueta.setProperty("rol", rol)
    return etiqueta


def _boton(texto: str, accion) -> QPushButton:
    boton = QPushButton(texto)
    boton.setAutoDefault(False)          # Enter en una medida no debe pulsar ningún botón
    boton.clicked.connect(lambda *_: accion())
    return boton


@dataclass
class FilaPaso:
    estado: QComboBox
    medida: QLineEdit
    unidad: QComboBox
    observaciones: QLineEdit


class ProcedureWindow(QDialog):
    sesion_caducada = Signal()

    def __init__(self, usuario: str, parent=None):
        super().__init__(parent)
        self.usuario = usuario
        self.parte: modelo.Parte | None = None
        self._procedimiento: dict | None = None
        self._worker: procedimientos.Consulta | None = None
        self.setWindowTitle("Modo guiado de procedimientos")
        self.setStyleSheet(ESTILO)
        self.resize(760, 680)

        self.pila = QStackedWidget()
        inicio = QWidget()
        lay = QVBoxLayout(inicio)
        lay.addWidget(_etiqueta("Elige un procedimiento", "titulo"))
        self.lista = QListWidget()
        self.lista.setWordWrap(True)
        self.lista.itemActivated.connect(self._elegir)
        self.lista.itemClicked.connect(self._elegir)
        lay.addWidget(self.lista)
        self.pila.addWidget(inicio)
        self._pagina_preparacion, self._pagina_pasos, self._pagina_parte = (QScrollArea() for _ in range(3))
        for pagina in (self._pagina_preparacion, self._pagina_pasos, self._pagina_parte):
            pagina.setWidgetResizable(True)
            self.pila.addWidget(pagina)

        self.estado = _etiqueta("", "aviso")
        raiz = QVBoxLayout(self)
        raiz.addWidget(self.pila)
        raiz.addWidget(self.estado)
        self.reiniciar()

    # ------------------------------------------------------------- carga
    def reiniciar(self) -> None:
        """Vuelve a la lista de procedimientos y la pide de nuevo."""
        # Con otra petición en vuelo, su resultado ya no interesa: al llegar se pide la lista.
        self._relistar = self._worker is not None
        self.parte = self._procedimiento = None
        self._sin_guardar = False
        self.pila.setCurrentIndex(0)
        self.lista.clear()
        self._consultar(self._on_lista, procedimientos.listar)

    def _consultar(self, al_terminar, funcion, *args) -> None:
        if self._worker is not None:
            return
        self.estado.setText("Cargando…")
        self.lista.setEnabled(False)
        self._worker = procedimientos.Consulta(funcion, *args)
        self._worker.done.connect(al_terminar)
        self._worker.start()

    def _recibido(self, res: procedimientos.Resultado) -> bool:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.wait()
        if self._relistar:
            self._relistar = False
            self._consultar(self._on_lista, procedimientos.listar)
            return False
        self.lista.setEnabled(True)
        self.estado.setText("" if res.ok else res.error)
        if res.sesion_caducada:
            QMessageBox.information(self, "Sesión caducada", res.error)
            self.sesion_caducada.emit()
        return res.ok

    def _on_lista(self, res: procedimientos.Resultado) -> None:
        if not self._recibido(res):
            return
        self.lista.clear()
        for p in res.datos:
            item = QListWidgetItem(f"{p['codigo']} · v{p['version']} · {p['titulo']}\n"
                                   f"Vehículos: {', '.join(p['versiones_vehiculo'])}")
            item.setData(Qt.UserRole, p["codigo"])
            self.lista.addItem(item)
        if not res.datos:
            self.estado.setText("No hay procedimientos vigentes en la documentación indexada.")

    def _elegir(self, item: QListWidgetItem) -> None:
        self._consultar(self._on_procedimiento, procedimientos.obtener, item.data(Qt.UserRole))

    def _on_procedimiento(self, res: procedimientos.Resultado) -> None:
        if self._recibido(res):
            self._procedimiento = res.datos
            self._mostrar_preparacion()

    # ------------------------------------------------------------- páginas
    def _pagina(self, area: QScrollArea) -> QVBoxLayout:
        contenido = QWidget()
        lay = QVBoxLayout(contenido)
        lay.setAlignment(Qt.AlignTop)
        area.setWidget(contenido)       # Qt destruye el contenido anterior
        self.pila.setCurrentWidget(area)
        return lay

    def _cabecera(self, lay: QVBoxLayout) -> None:
        p = self._procedimiento
        lay.addWidget(_etiqueta(f"{p['codigo']} · {p['titulo']}", "titulo"))
        lay.addWidget(_etiqueta(f"Versión del documento: {p['version']}"))

    def _secciones(self, lay: QVBoxLayout, nombres) -> None:
        for nombre in nombres:
            texto = self._procedimiento["secciones"].get(nombre)
            if texto:
                lay.addWidget(_etiqueta(nombre, "seccion"))
                lay.addWidget(_etiqueta(texto))

    def _boletines(self, lay: QVBoxLayout) -> None:
        for b in self._procedimiento["boletines"]:
            lay.addWidget(_etiqueta(f"Atención: el boletín {b['codigo']} afecta a este procedimiento", "seccion"))
            lay.addWidget(_etiqueta(b["texto"] or "Su texto no está en el índice: consúltalo antes de seguir.",
                                    "aviso"))

    def _mostrar_preparacion(self) -> None:
        lay = self._pagina(self._pagina_preparacion)
        self._cabecera(lay)
        self._secciones(lay, modelo.SECCIONES_ANTES)
        self._boletines(lay)

        lay.addWidget(_etiqueta("Versión del vehículo", "seccion"))
        self.vehiculo = QComboBox()
        self.vehiculo.addItems((ELIGE,) + modelo.VERSIONES_VEHICULO)
        lay.addWidget(self.vehiculo)
        self.aviso_version = _etiqueta("", "aviso")
        lay.addWidget(self.aviso_version)
        self.confirmo = QCheckBox("Tengo el perfil autorizado, los EPI y las herramientas,\n"
                                  "y he comprobado las condiciones previas.")
        lay.addWidget(self.confirmo)
        botones = QHBoxLayout()
        botones.addWidget(_boton("Volver", lambda: self.pila.setCurrentIndex(0)))
        botones.addStretch()
        self.btn_empezar = _boton("Empezar", self._empezar)
        botones.addWidget(self.btn_empezar)
        lay.addLayout(botones)
        self.vehiculo.currentTextChanged.connect(self._revisar_preparacion)
        self.confirmo.toggled.connect(self._revisar_preparacion)
        self._revisar_preparacion()

    def _revisar_preparacion(self, *_) -> None:
        version = self.vehiculo.currentText()
        aplicable = version in self._procedimiento["versiones_vehiculo"]
        self.aviso_version.setText(
            "" if aplicable or version == ELIGE else
            f"La versión vigente de este procedimiento no es aplicable a {version}. "
            "Consulta la documentación antes de intervenir.")
        self.btn_empezar.setEnabled(aplicable and self.confirmo.isChecked())

    def _empezar(self) -> None:
        self.parte = modelo.Parte(self._procedimiento, self.usuario, self.vehiculo.currentText(), datetime.now())
        lay = self._pagina(self._pagina_pasos)
        self._cabecera(lay)
        lay.addWidget(_etiqueta(f"Vehículo {self.parte.version_vehiculo}"))
        self._secciones(lay, ("Riesgos", "Equipos de protección individual"))
        self._boletines(lay)
        lay.addWidget(_etiqueta("Pasos", "seccion"))
        self.filas: list[FilaPaso] = []
        for paso in self.parte.pasos:
            marco = QFrame()
            marco.setProperty("rol", "paso")
            caja = QVBoxLayout(marco)
            caja.addWidget(_etiqueta(paso.texto))
            fila = FilaPaso(QComboBox(), QLineEdit(), QComboBox(), QLineEdit())
            fila.estado.addItems(modelo.ESTADOS)
            fila.medida.setPlaceholderText("Medida")
            fila.unidad.addItems(UNIDADES)
            fila.unidad.setItemText(0, "unidad")
            fila.unidad.setMinimumWidth(80)
            fila.observaciones.setPlaceholderText("Observaciones")
            campos = QHBoxLayout()
            campos.addWidget(fila.estado)
            campos.addWidget(fila.medida, 1)
            campos.addWidget(fila.unidad)
            campos.addWidget(fila.observaciones, 2)
            caja.addLayout(campos)
            lay.addWidget(marco)
            self.filas.append(fila)

        self._secciones(lay, modelo.SECCIONES_DESPUES)
        self.criterios = QCheckBox("Se cumplen los criterios de aceptación")
        lay.addWidget(self.criterios)
        lay.addWidget(_etiqueta("Resultado", "seccion"))
        self.resultado = QComboBox()
        self.resultado.addItems((ELIGE,) + modelo.RESULTADOS)
        lay.addWidget(self.resultado)
        lay.addWidget(_etiqueta("Observaciones generales", "seccion"))
        self.observaciones = QPlainTextEdit()
        self.observaciones.setMinimumHeight(80)
        lay.addWidget(self.observaciones)
        self.btn_finalizar = _boton("Finalizar y generar el parte", self._finalizar)
        lay.addWidget(self.btn_finalizar)

    def _recoger(self) -> None:
        for paso, fila in zip(self.parte.pasos, self.filas):
            paso.estado = fila.estado.currentText()
            unidad = UNIDADES[max(fila.unidad.currentIndex(), 0)]
            paso.medida = medida_con_unidad(fila.medida.text(), unidad)
            paso.observaciones = fila.observaciones.text()

    def _finalizar(self) -> None:
        self._recoger()
        try:
            self.parte.cerrar(self.resultado.currentText(), self.criterios.isChecked(),
                              self.observaciones.toPlainText(), datetime.now())
        except ValueError as e:
            QMessageBox.warning(self, "Parte de intervención", str(e))
            return
        guardado = self._guardar()
        self._sin_guardar = guardado is None
        lay = self._pagina(self._pagina_parte)
        lay.addWidget(_etiqueta("Parte de intervención", "titulo"))
        lay.addWidget(_etiqueta(f"Guardado en {guardado}" if guardado else
                                "El parte NO se ha guardado: expórtalo ahora.", "aviso"))
        self.vista_parte = QPlainTextEdit()
        self.vista_parte.setReadOnly(True)
        self.vista_parte.setMinimumHeight(420)
        self.vista_parte.setPlainText(self.parte.texto())
        lay.addWidget(self.vista_parte)
        botones = QHBoxLayout()
        botones.addWidget(_boton("Otro procedimiento", self.reiniciar))
        botones.addStretch()
        botones.addWidget(_boton("Exportar a PDF", lambda: self._pedir_destino("pdf")))
        botones.addWidget(_boton("Exportar a texto", lambda: self._pedir_destino("txt")))
        lay.addLayout(botones)

    # ------------------------------------------------------------- ficheros
    def _guardar(self) -> Path | None:
        try:
            return modelo.guardar(self.parte, procedimientos.carpeta_partes())
        except OSError as e:
            QMessageBox.warning(self, "Parte de intervención", f"No se ha podido guardar el parte: {e}")
            return None

    def _pedir_destino(self, tipo: str) -> None:
        nombre = f"parte_{self.parte.procedimiento['codigo']}_{self.parte.inicio:%Y%m%d-%H%M}.{tipo}"
        carpeta = procedimientos.carpeta_partes()
        ruta, _ = QFileDialog.getSaveFileName(
            self, "Exportar parte", str(carpeta / nombre if carpeta.is_dir() else Path.home() / nombre),
            "PDF (*.pdf)" if tipo == "pdf" else "Texto (*.txt)")
        if ruta:
            self.exportar(ruta if ruta.lower().endswith(f".{tipo}") else f"{ruta}.{tipo}")

    def exportar(self, ruta: str) -> None:
        """PDF si la ruta termina en .pdf; texto en cualquier otro caso."""
        try:
            if ruta.lower().endswith(".pdf"):
                Path(ruta).write_bytes(_pdf(self.parte.html()))
            else:
                Path(ruta).write_text(self.parte.texto(), encoding="utf-8")
        except OSError as e:
            QMessageBox.warning(self, "Exportar parte", f"No se ha podido exportar: {e}")
            return
        self._sin_guardar = False
        self.estado.setText(f"Exportado a {ruta}")

    # ------------------------------------------------------------- cierre
    def _a_medias(self) -> bool:
        return self.parte is not None and not self.parte.resultado

    def abandonar(self) -> None:
        """Si hay un procedimiento a medias, guarda un parte «Incompleto» con lo anotado."""
        if self._a_medias():
            if self.pila.currentWidget() is self._pagina_pasos:
                self._recoger()
                observaciones = self.observaciones.toPlainText()
            else:
                observaciones = ""
            self.parte.cerrar(modelo.INCOMPLETO, False, observaciones, datetime.now())
            self._guardar()

    def _puede_cerrar(self) -> bool:
        if self.parte is not None and self._sin_guardar:
            return QMessageBox.question(
                self, "Parte sin guardar", "El parte no se ha guardado ni exportado. ¿Cerrar y perderlo?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        if not self._a_medias():
            return True
        respuesta = QMessageBox.question(
            self, "Procedimiento sin terminar",
            "¿Cerrar y guardar un parte «Incompleto» con lo anotado hasta ahora?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if respuesta != QMessageBox.Yes:
            return False
        self.abandonar()
        return True

    def reject(self) -> None:            # tecla Esc
        if self._puede_cerrar():
            super().reject()

    def closeEvent(self, e) -> None:
        if self._puede_cerrar():
            e.accept()
        else:
            e.ignore()


# Anchos de columna (%) de las tres tablas de la ficha: datos, pasos y firma.
_ANCHOS = {2: ((34, 66), (60, 40)), 4: ((40, 17, 15, 28),)}


def _dar_formato_tablas(documento: QTextDocument) -> None:
    """Líneas negras de 0,75 pt, cabecera con una línea inferior de 1,5 pt y anchos de columna.
    El HTML de Qt no admite estos bordes, así que se aplican sobre las tablas ya cargadas."""
    negro = QColor("#000000")
    tablas = [f for f in documento.rootFrame().childFrames() if isinstance(f, QTextTable)]
    vistas: dict[int, int] = {}
    for tabla in tablas:
        columnas = tabla.columns()
        indice = vistas[columnas] = vistas.get(columnas, -1) + 1
        formato = tabla.format()
        formato.setBorder(0.75)
        formato.setBorderBrush(negro)
        formato.setBorderStyle(QTextFrameFormat.BorderStyle_Solid)
        formato.setWidth(QTextLength(QTextLength.PercentageLength, 100))
        anchos = _ANCHOS.get(columnas, ())
        if indice < len(anchos):
            formato.setColumnWidthConstraints([QTextLength(QTextLength.PercentageLength, a) for a in anchos[indice]])
        if columnas == 4 or (columnas == 2 and indice == 1):     # tablas con fila de cabecera
            formato.setHeaderRowCount(1)                         # se repite si la tabla cambia de página
        tabla.setFormat(formato)
        if columnas == 4 or (columnas == 2 and indice == 1):
            for columna in range(columnas):
                celda = tabla.cellAt(0, columna)
                formato_celda = celda.format().toTableCellFormat()
                formato_celda.setBottomBorder(1.5)
                formato_celda.setBottomBorderStyle(QTextFrameFormat.BorderStyle_Solid)
                formato_celda.setBottomBorderBrush(negro)
                celda.setFormat(formato_celda)


def _pdf(ficha: str) -> bytes:
    """PDF A4 con los márgenes de la Guía de Formato Unificado: 2,5 cm arriba y abajo, 3 cm a los lados."""
    datos = QByteArray()
    destino = QBuffer(datos)
    destino.open(QIODevice.WriteOnly)
    escritor = QPdfWriter(destino)
    escritor.setPageSize(QPageSize(QPageSize.A4))
    escritor.setPageMargins(QMarginsF(30, 25, 30, 25), QPageLayout.Millimeter)
    documento = QTextDocument()
    documento.setDefaultFont(QFont("Arial", 11))
    documento.setHtml(ficha)
    _dar_formato_tablas(documento)
    documento.print_(escritor)
    del escritor                         # al destruirse termina de escribir el PDF
    destino.close()
    return bytes(datos.data())
