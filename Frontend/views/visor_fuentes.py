"""Visor de fuentes: el documento entero con las frases usadas subrayadas."""
from __future__ import annotations
import logging

from PySide6.QtCore import QPoint, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from models.source import Source
from services import documentos

ESCALA = 1.4                                    # puntos del PDF -> píxeles
ILEGIBLE = "No se ha podido abrir el documento."
MODOS = {
    "frases": "Subrayadas las frases en las que se apoya la respuesta (coincidencia de texto).",
    "fragmento": "No se han podido identificar las frases exactas: se marca el fragmento citado.",
    "pagina": "No se ha podido localizar el texto citado: se muestra la página de la fuente.",
}
_en_curso: set[QThread] = set()                 # evita destruir un hilo si se cierra el visor


class DescargaWorker(QThread):
    done = Signal(object)                       # documentos.Descarga

    def __init__(self, fuente: Source):
        super().__init__()
        self._fuente = fuente

    def run(self) -> None:
        self.done.emit(documentos.descargar(self._fuente))


class VisorFuentes(QDialog):
    def __init__(self, fuente: Source, respuesta: str, numero: int, parent=None):
        super().__init__(parent)
        self.fuente, self.respuesta, self.numero = fuente, respuesta, numero
        self.paginas: list[QLabel] = []
        self._imagenes: list[QImage] = []
        self.resaltado = None
        self.actual = 0
        self.setObjectName("visorFuentes")
        self.setWindowTitle(f"[{numero}] {fuente.documento} · {fuente.seccion}")
        self.resize(940, 760)

        col = QVBoxLayout(self)
        self.aviso_obsoleto = self._aviso("⚠ Documento sustituido (obsoleto): no es la versión vigente.")
        self.aviso_obsoleto.setVisible(fuente.obsoleto)
        self.aviso_version = self._aviso("")
        self.aviso_version.hide()
        self.estado = QLabel("Cargando el documento…")
        self.estado.setWordWrap(True)
        barra = QHBoxLayout()
        self.btn_anterior = QPushButton("◀ Anterior")
        self.btn_siguiente = QPushButton("Siguiente ▶")
        self.posicion = QLabel()
        for boton, paso in ((self.btn_anterior, -1), (self.btn_siguiente, 1)):
            boton.setEnabled(False)
            boton.setAutoDefault(False)
            boton.clicked.connect(lambda _=False, p=paso: self.ir(self.actual + p))
        barra.addWidget(self.btn_anterior)
        barra.addWidget(self.posicion)
        barra.addWidget(self.btn_siguiente)
        barra.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.hojas = QWidget()
        self._lista = QVBoxLayout(self.hojas)
        self._lista.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.scroll.setWidget(self.hojas)
        for w in (self.aviso_obsoleto, self.aviso_version, self.estado):
            col.addWidget(w)
        col.addLayout(barra)
        col.addWidget(self.scroll, 1)

        self.worker = DescargaWorker(fuente)
        _en_curso.add(self.worker)
        self.worker.done.connect(self._cargado)
        self.worker.finished.connect(lambda w=self.worker: _en_curso.discard(w))
        self.worker.start()

    @staticmethod
    def _aviso(texto: str) -> QLabel:
        aviso = QLabel(texto)
        aviso.setWordWrap(True)
        aviso.setStyleSheet("background:#4a3a12; color:#f0c05a; font-weight:600; padding:8px;")
        return aviso

    # ------------------------------------------------------------ documento
    def _cargado(self, res: documentos.Descarga) -> None:
        if not res.ok:
            self.estado.setText(res.error)
            return
        try:
            self._pintar_documento(res.contenido)
        except Exception:                       # PDF dañado o PyMuPDF sin instalar
            logging.getLogger(__name__).exception("No se pudo mostrar %s", self.fuente.documento)
            self.estado.setText(ILEGIBLE)

    def _pintar_documento(self, contenido: bytes) -> None:
        import pymupdf

        from services.resaltado import localizar, version_pdf

        with pymupdf.open(stream=contenido, filetype="pdf") as doc:
            if not doc.page_count:
                raise ValueError("PDF sin páginas")
            citada, mostrada = documentos.version_citada(self.fuente), version_pdf(doc)
            if citada and mostrada and citada != mostrada:
                self.aviso_version.setText(f"⚠ La respuesta se apoyó en la versión {citada} del "
                                           f"documento; se muestra la versión {mostrada}.")
                self.aviso_version.show()
            self.resaltado = localizar(doc, self.respuesta, self.numero, self.fuente.seccion,
                                       self.fuente.pagina)
            for pagina in doc:
                pix = pagina.get_pixmap(matrix=pymupdf.Matrix(ESCALA, ESCALA), alpha=False)
                self._imagenes.append(QImage(pix.samples, pix.width, pix.height, pix.stride,
                                             QImage.Format_RGB888).copy())
        for i, imagen in enumerate(self._imagenes):
            hoja = QLabel()
            hoja.setFixedSize(imagen.size())
            self.paginas.append(hoja)
            self._lista.addWidget(hoja)
            self._dibujar(i)
        self.estado.setText(MODOS[self.resaltado.modo])
        varias = self.resaltado.modo == "frases" and len(self.resaltado.marcas) > 1
        self.btn_anterior.setEnabled(varias)
        self.btn_siguiente.setEnabled(varias)
        self.ir(0)

    def _dibujar(self, indice: int) -> None:
        imagen = self._imagenes[indice].copy()
        frases = self.resaltado.modo == "frases"
        pintor = QPainter(imagen)
        for n, marca in enumerate(self.resaltado.marcas):
            if marca.pagina != indice:
                continue
            actual = frases and n == self.actual
            for x0, y0, x1, y1 in marca.rects:
                x, y = int(x0 * ESCALA), int(y0 * ESCALA)
                ancho, alto = int((x1 - x0) * ESCALA), int((y1 - y0) * ESCALA)
                if frases:
                    pintor.fillRect(x, y, ancho, alto,
                                    QColor(255, 170, 0, 90) if actual else QColor(255, 230, 0, 45))
                pintor.setPen(QPen(QColor("#d9480f" if actual else "#0873c4"), 3 if actual else 2,
                                   Qt.SolidLine if frases else Qt.DotLine))
                pintor.drawLine(x, y + alto, x + ancho, y + alto)
        pintor.end()
        self.paginas[indice].setPixmap(QPixmap.fromImage(imagen))

    # ------------------------------------------------------------ navegación
    def ir(self, n: int) -> None:
        """Salta a la frase `n` (circular); sin frases, va al fragmento o a la página."""
        marcas = self.resaltado.marcas
        if self.resaltado.modo == "frases":
            antes = marcas[self.actual].pagina
            self.actual = n % len(marcas)
            for pagina in {antes, marcas[self.actual].pagina}:
                self._dibujar(pagina)
            self.posicion.setText(f"Frase {self.actual + 1} de {len(marcas)}")
        QTimer.singleShot(0, self, self._desplazar)    # tras colocar las páginas

    def _desplazar(self) -> None:
        marcas = self.resaltado.marcas
        if marcas:
            marca = marcas[self.actual]
            pagina, y = marca.pagina, marca.rects[0][1] * ESCALA - 120
        else:
            pagina, y = self.resaltado.pagina, 0
        self._lista.activate()
        self.hojas.resize(self.hojas.sizeHint())    # sin esto la barra aún no tiene recorrido al abrir
        arriba = self.paginas[pagina].mapTo(self.hojas, QPoint(0, 0)).y()
        self.scroll.verticalScrollBar().setValue(max(0, int(arriba + y)))


def abrir_visor(padre, fuente: Source, respuesta: str, numero: int) -> VisorFuentes:
    """Abre el visor sin bloquear el chat."""
    visor = VisorFuentes(fuente, respuesta, numero, padre)
    visor.setAttribute(Qt.WA_DeleteOnClose)
    visor.show()
    return visor
