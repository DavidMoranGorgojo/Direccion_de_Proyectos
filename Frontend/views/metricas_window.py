"""Panel de métricas del administrador (GET /metricas), con filtro por rango de fechas."""

from datetime import datetime

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDateEdit, QDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout)

from models.dates import parse
from services import metricas

ESTADOS = {"respuesta": "Respondidas", "sin_evidencia": "Sin evidencia", "aclaracion": "Aclaración",
           "fuera_de_ambito": "Fuera de ámbito", "error": "Error"}
DIAS_POR_DEFECTO = 30


def _numero(valor: float | None, unidad: str, divisor: int = 1) -> str:
    return "—" if valor is None else f"{valor / divisor:.1f}".replace(".", ",") + f" {unidad}"


def _fecha(iso: str, formato: str) -> str:
    fecha: datetime | None = parse(iso)
    return fecha.strftime(formato) if fecha else iso


class PanelMetricas(QDialog):
    session_expired = Signal(str)
    en_curso: set = set()  # mantiene vivos los hilos aunque se cierre el panel antes de que acaben

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("panelMetricas")
        self.setWindowTitle("Panel de métricas")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(820, 580)
        raiz = QVBoxLayout(self)

        hoy = QDate.currentDate()
        filtro = QHBoxLayout()
        self.desde = self._selector(hoy.addDays(1 - DIAS_POR_DEFECTO))
        self.hasta = self._selector(hoy)
        self.boton = QPushButton("Actualizar")
        self.boton.setObjectName("btnActualizarMetricas")
        self.boton.clicked.connect(self.cargar)
        for w in (QLabel("Desde"), self.desde, QLabel("Hasta"), self.hasta, self.boton):
            filtro.addWidget(w)
        filtro.addStretch()
        raiz.addLayout(filtro)

        self.estado = QLabel()
        self.estado.setObjectName("estadoMetricas")
        raiz.addWidget(self.estado)

        cifras = QHBoxLayout()
        self.total = self._cifra(cifras, "Consultas", "Total")
        self.mediana = self._cifra(cifras, "Latencia mediana", "Mediana")
        self.p95 = self._cifra(cifras, "Latencia p95", "P95")
        self.utiles = self._cifra(cifras, "Valoraciones útiles", "Utiles")
        raiz.addLayout(cifras)

        pestanas = QTabWidget()
        self.t_estados = self._tabla(pestanas, "Por estado", "tablaEstados", ["Estado", "Consultas", "%"], 0)
        self.t_dias = self._tabla(pestanas, "Por día", "tablaDias", ["Día", "Consultas", "Respondidas"], 0)
        self.t_documentos = self._tabla(pestanas, "Documentos más citados", "tablaDocumentos",
                                        ["Documento", "Versión", "Consultas que lo citan"], 0)
        self.t_sin = self._tabla(pestanas, "Sin respuesta", "tablaSinRespuesta",
                                 ["Fecha", "Estado", "Pregunta"], 2)
        raiz.addWidget(pestanas)
        self.cargar()

    # ------------------------------------------------------------ construcción
    def _selector(self, fecha: QDate) -> QDateEdit:
        selector = QDateEdit(fecha)
        selector.setCalendarPopup(True)
        selector.setDisplayFormat("dd/MM/yyyy")
        return selector

    def _cifra(self, fila: QHBoxLayout, titulo: str, nombre: str) -> tuple[QLabel, QLabel]:
        caja = QFrame()
        caja.setObjectName("cifraMetrica")
        lay = QVBoxLayout(caja)
        valor, detalle = QLabel("—"), QLabel()
        valor.setObjectName(f"valor{nombre}")
        detalle.setObjectName(f"detalle{nombre}")
        for w in (QLabel(titulo), valor, detalle):
            lay.addWidget(w)
        fila.addWidget(caja)
        return valor, detalle

    def _tabla(self, pestanas: QTabWidget, titulo: str, nombre: str, columnas: list[str],
               ancha: int) -> QTableWidget:
        tabla = QTableWidget(0, len(columnas))
        tabla.setObjectName(nombre)
        tabla.setHorizontalHeaderLabels(columnas)
        tabla.verticalHeader().setVisible(False)
        tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        tabla.horizontalHeader().setSectionResizeMode(ancha, QHeaderView.Stretch)
        pestanas.addTab(tabla, titulo)
        return tabla

    @staticmethod
    def _rellenar(tabla: QTableWidget, filas: list[tuple]) -> None:
        tabla.setRowCount(len(filas))
        for f, fila in enumerate(filas):
            for c, valor in enumerate(fila):
                celda = QTableWidgetItem(str(valor))  # texto plano: la pregunta no se interpreta
                tabla.setItem(f, c, celda)

    # ------------------------------------------------------------ datos
    def cargar(self) -> None:
        if self.desde.date() > self.hasta.date():
            self.estado.setText(metricas.RANGO_INVALIDO)
            return
        self.boton.setEnabled(False)
        self.estado.setText("Cargando…")
        worker = metricas.MetricsWorker(self.desde.date().toString(Qt.ISODate),
                                        self.hasta.date().toString(Qt.ISODate))
        PanelMetricas.en_curso.add(worker)
        worker.done.connect(self._mostrar)
        worker.finished.connect(lambda w=worker: PanelMetricas.en_curso.discard(w))
        worker.start()

    def _mostrar(self, res: metricas.MetricsResult) -> None:
        self.boton.setEnabled(True)
        if res.session_expired:
            self.close()
            self.session_expired.emit(res.error)
            return
        if not res.ok:
            self._vaciar()  # no dejar las cifras de otro rango junto a un error
            self.estado.setText(res.error)
            return
        d = res.datos
        total, votos, latencia = d["total"], d["valoraciones"], d["latencia_ms"]
        self.estado.setText("" if total else "No hay consultas en ese periodo.")
        self.total[0].setText(str(total))
        self.mediana[0].setText(_numero(latencia["mediana"], "s", 1000))
        self.p95[0].setText(_numero(latencia["p95"], "s", 1000))
        self.utiles[0].setText(_numero(votos["porcentaje_utiles"], "%"))
        self.utiles[1].setText(f"{votos['utiles']} de {votos['total']} valoradas")
        self._rellenar(self.t_estados, [
            (texto, d["por_estado"].get(clave, 0),
             _numero(100 * d["por_estado"].get(clave, 0) / total if total else None, "%"))
            for clave, texto in ESTADOS.items()])
        self._rellenar(self.t_dias, [(_fecha(x["fecha"], "%d/%m/%Y"), x["total"], x["respondidas"])
                                     for x in d["por_dia"]])
        self._rellenar(self.t_documentos, [(x["documento"], x["version"], x["citas"])
                                           for x in d["documentos"]])
        self._rellenar(self.t_sin, [
            (_fecha(x["creado_en"], "%d/%m/%Y %H:%M"), ESTADOS.get(x["estado"], x["estado"]), x["pregunta"])
            for x in d["sin_respuesta"]])

    def _vaciar(self) -> None:
        for valor, detalle in (self.total, self.mediana, self.p95, self.utiles):
            valor.setText("—")
            detalle.setText("")
        for tabla in (self.t_estados, self.t_dias, self.t_documentos, self.t_sin):
            tabla.setRowCount(0)
