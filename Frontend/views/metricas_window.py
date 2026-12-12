"""Panel de métricas del administrador (GET /metricas), con filtro por rango de fechas."""

import re
from datetime import datetime

from PySide6.QtCharts import (QBarCategoryAxis, QBarSet, QChart, QChartView, QPieSeries, QStackedBarSeries,
                              QValueAxis)
from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QDateEdit, QDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QTabWidget, QToolTip, QVBoxLayout, QWidget)

from models.dates import parse
from services import metricas

ESTADOS = {"respuesta": "Respondidas", "sin_evidencia": "Sin evidencia", "aclaracion": "Aclaración",
           "fuera_de_ambito": "Fuera de ámbito", "error": "Error"}
DIAS_POR_DEFECTO = 30
# Fondo de cada estado: el que más se ve es «Respondidas»; los errores, apagados.
COLOR_ESTADO = {"respuesta": "#1f7a4a", "aclaracion": "#223a5e", "sin_evidencia": "#4a3b17",
                "fuera_de_ambito": "#2c313c", "error": "#43262b"}


def _nivel(valor: float | None, bien: float, regular: float) -> str:
    """Latencias: cuanto menos, mejor."""
    return "neutro" if valor is None else "bien" if valor <= bien else "regular" if valor <= regular else "mal"


def nivel_mediana(ms: float | None) -> str:
    return _nivel(ms, 8000, 15000)


def nivel_p95(ms: float | None) -> str:
    return _nivel(ms, 15000, 25000)       # 25 s es el máximo Backend→Agentes (RF-BE-02)


def nivel_utiles(porcentaje: float | None) -> str:
    if porcentaje is None:
        return "neutro"
    return "mal" if porcentaje < 50 else "regular" if porcentaje <= 75 else "bien"


class _CeldaFecha(QTableWidgetItem):
    """Ordena por la fecha real y no por el texto dd/mm/aaaa."""

    def __lt__(self, otra):
        return str(self.data(Qt.UserRole)) < str(otra.data(Qt.UserRole))


# Un color por modelo, el mismo en las barras y en el queso.
MODELOS = {"rapido": ("Modelo rápido", "#38bdf8"), "potente": ("Modelo potente", "#f59e0b")}
FONDO_GRAFICA = "#151a21"


def _miles(n: float) -> str:
    return f"{n:,.0f}".replace(",", ".")


def _porcentaje(parte: float, total: float) -> str:
    return f"{100 * parte / total:.1f}".replace(".", ",")


def _negrita(fuente):
    fuente.setBold(True)
    fuente.setPointSize(max(fuente.pointSize(), 11))
    return fuente


def _grafica(titulo: str) -> QChart:
    grafica = QChart()
    grafica.setTheme(QChart.ChartThemeDark)
    grafica.setBackgroundBrush(QBrush(QColor(FONDO_GRAFICA)))
    grafica.setTitle(titulo)
    grafica.setTitleBrush(QBrush(QColor("#e6e8ec")))
    grafica.legend().setAlignment(Qt.AlignBottom)
    grafica.legend().setLabelColor(QColor("#e6e8ec"))
    return grafica


_CITA = re.compile(r"\s*\[HTM240-[^\]]*\]")        # [chunk_id…]: no dicen nada a quien lee el panel
DETALLE = Qt.UserRole + 1


def detalle_negativa(x: dict) -> str:
    """Pregunta, respuesta y motivo de una valoración negativa, como texto plano."""
    return (f"Pregunta:\n{x.get('pregunta', '')}\n\nRespuesta:\n{_CITA.sub('', x.get('respuesta', ''))}\n\n"
            f"Motivo:\n{x.get('motivo') or '(sin motivo)'}")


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
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                            | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        self._cajas: dict[str, QFrame] = {}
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

        self._pintar_cifras()
        pestanas = QTabWidget()
        self.t_estados = self._tabla(pestanas, "Por estado", "tablaEstados", ["Estado", "Consultas", "%"], 0)
        self.t_dias = self._tabla(pestanas, "Por día", "tablaDias", ["Día", "Consultas", "Respondidas"], 0)
        self.t_documentos = self._tabla(pestanas, "Documentos más citados", "tablaDocumentos",
                                        ["Documento", "Versión", "Consultas que lo citan"], 0)
        self.t_sin = self._tabla(pestanas, "Sin respuesta", "tablaSinRespuesta",
                                 ["Fecha", "Estado", "Pregunta"], 2)
        self._tokens(pestanas)
        self._negativas(pestanas)
        self._ordenable(self.t_dias, Qt.AscendingOrder)
        self._ordenable(self.t_sin, Qt.DescendingOrder)
        self._ordenable(self.t_neg, Qt.DescendingOrder)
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
        caja.setObjectName(f"cifra{nombre}")
        caja.setProperty("rol", "cifra")
        caja.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)    # al ampliar crecen las tablas
        lay = QVBoxLayout(caja)
        valor, detalle = QLabel("—"), QLabel()
        valor.setObjectName(f"valor{nombre}")
        detalle.setObjectName(f"detalle{nombre}")
        interior = QFrame()                     # el número, en una caja más clara
        interior.setProperty("rol", "valor")
        dentro = QVBoxLayout(interior)
        for w in (valor, detalle):
            w.setAlignment(Qt.AlignCenter)
            dentro.addWidget(w)
        rotulo = QLabel(titulo)
        rotulo.setProperty("rol", "titulo")
        lay.addWidget(rotulo)
        lay.addWidget(interior, 1)
        self._cajas[nombre] = caja
        fila.addWidget(caja)
        return valor, detalle

    def _pintar_cifras(self, latencia: dict | None = None, porcentaje: float | None = None) -> None:
        latencia = latencia or {}
        niveles = {"Total": "total", "Mediana": nivel_mediana(latencia.get("mediana")),
                   "P95": nivel_p95(latencia.get("p95")), "Utiles": nivel_utiles(porcentaje)}
        for nombre, nivel in niveles.items():
            caja = self._cajas[nombre]
            caja.setProperty("nivel", nivel)
            for w in (caja, *caja.findChildren(QFrame), *caja.findChildren(QLabel)):
                w.style().unpolish(w)           # la hoja de estilos depende de la propiedad
                w.style().polish(w)

    def _ordenable(self, tabla: QTableWidget, orden: Qt.SortOrder) -> None:
        """Pulsar la cabecera de la fecha (columna 0) invierte el orden; las demás no ordenan."""
        cabecera = tabla.horizontalHeader()
        cabecera.setSortIndicatorShown(True)
        cabecera.setSectionsClickable(True)
        cabecera.setSortIndicator(0, orden)
        tabla.setProperty("orden", orden == Qt.AscendingOrder)

        def invertir(columna: int) -> None:
            if columna == 0:
                tabla.setProperty("orden", not tabla.property("orden"))
            self._ordenar(tabla)

        cabecera.sectionClicked.connect(invertir)

    @staticmethod
    def _ordenar(tabla: QTableWidget) -> None:
        orden = Qt.AscendingOrder if tabla.property("orden") else Qt.DescendingOrder
        tabla.horizontalHeader().setSortIndicator(0, orden)
        tabla.sortItems(0, orden)

    def _tokens(self, pestanas: QTabWidget) -> None:
        """Gasto de tokens: tarjetas, barras por día (un color por modelo) y el reparto en un queso."""
        pagina = QWidget()
        lay = QVBoxLayout(pagina)
        cifras = QHBoxLayout()
        self.tk_total = self._cifra(cifras, "Tokens gastados", "TokensTotal")
        self.tk_media = self._cifra(cifras, "Media por consulta", "TokensMedia")
        self.tk_dato = self._cifra(cifras, "Consultas con dato", "TokensDato")
        for nombre in ("TokensTotal", "TokensMedia", "TokensDato"):
            self._cajas[nombre].setProperty("nivel", "total")
        lay.addLayout(cifras)
        graficas = QHBoxLayout()
        self.g_dia, self.g_queso = QChartView(), QChartView()
        self.g_dia.setObjectName("graficaTokensDia")
        self.g_queso.setObjectName("quesoTokens")
        for vista in (self.g_dia, self.g_queso):
            vista.setRenderHint(QPainter.Antialiasing)
            vista.setBackgroundBrush(QBrush(QColor(FONDO_GRAFICA)))
            vista.setFrameShape(QFrame.NoFrame)
            vista.setMinimumHeight(220)
        graficas.addWidget(self.g_dia, 3)
        graficas.addWidget(self.g_queso, 2)
        lay.addLayout(graficas, 1)
        pestanas.addTab(pagina, "Uso de tokens")
        self._pintar_tokens(None)

    def _pintar_tokens(self, datos: dict | None, consultas: int = 0) -> None:
        datos = datos or {}
        por_dia = datos.get("por_dia", [])
        total_modelo = {m: sum(datos.get(m, {}).values()) for m in MODELOS}
        total = sum(total_modelo.values())
        con_dato = datos.get("consultas_con_dato", 0)
        self.tk_total[0].setText(_miles(total) if con_dato else "—")
        self.tk_media[0].setText(_miles(total / con_dato) if con_dato else "—")
        self.tk_dato[0].setText(f"{con_dato} de {consultas}" if con_dato else "—")
        vacio = "Sin datos de tokens en este periodo"

        barras = _grafica("Tokens por día" if por_dia else vacio)
        if por_dia:
            serie = QStackedBarSeries()
            for modelo, (nombre, color) in MODELOS.items():
                barra = QBarSet(nombre)
                barra.setColor(QColor(color))
                barra.setBorderColor(QColor(color))
                barra.setLabelColor(QColor("#0b0d12"))
                barra.append([float(x[f"{modelo}_entrada"] + x[f"{modelo}_salida"]) for x in por_dia])
                serie.append(barra)
            serie.hovered.connect(lambda dentro, i, barra, d=por_dia: self._tip_barra(dentro, i, barra, d))
            barras.addSeries(serie)
            eje_x = QBarCategoryAxis()
            eje_x.append([_fecha(x["fecha"], "%d/%m") for x in por_dia])
            eje_y = QValueAxis()
            eje_y.setLabelFormat("%d")
            eje_y.setTitleText("Tokens")
            eje_y.setRange(0, max(sum(x[f"{m}_entrada"] + x[f"{m}_salida"] for m in MODELOS) for x in por_dia))
            eje_y.applyNiceNumbers()
            barras.addAxis(eje_x, Qt.AlignBottom)
            barras.addAxis(eje_y, Qt.AlignLeft)
            serie.attachAxis(eje_x)
            serie.attachAxis(eje_y)
        self.g_dia.setChart(barras)

        queso = _grafica("Reparto entre modelos" if total else vacio)
        if total:
            serie = QPieSeries()
            for modelo, (nombre, color) in MODELOS.items():
                if total_modelo[modelo]:
                    # el porcentaje va dentro del trozo y el nombre en la leyenda: así no se corta
                    trozo = serie.append(nombre, float(total_modelo[modelo]))
                    trozo.setBrush(QColor(color))
                    trozo.setLabel(f"{_porcentaje(total_modelo[modelo], total)} %")
                    trozo.setLabelVisible(True)
                    trozo.setLabelColor(QColor("#0b0d12"))
                    trozo.setLabelFont(_negrita(trozo.labelFont()))
                    trozo.setLabelPosition(trozo.LabelPosition.LabelInsideHorizontal)
                    trozo.hovered.connect(lambda dentro, m=modelo, d=datos: self._tip_queso(dentro, m, d))
            queso.addSeries(serie)
            for marcador, modelo in zip(queso.legend().markers(serie), (m for m in MODELOS if total_modelo[m])):
                marcador.setLabel(MODELOS[modelo][0])      # la leyenda dice el modelo; el trozo, el porcentaje
        self.g_queso.setChart(queso)

    @staticmethod
    def _tip_barra(dentro: bool, indice: int, barra: QBarSet, por_dia: list[dict]) -> None:
        if not dentro:
            QToolTip.hideText()
            return
        modelo = next(m for m, (nombre, _) in MODELOS.items() if nombre == barra.label())
        x = por_dia[indice]
        QToolTip.showText(QCursor.pos(), f"{barra.label()} · {_fecha(x['fecha'], '%d/%m/%Y')}\n"
                                         f"Entrada: {_miles(x[modelo + '_entrada'])}\n"
                                         f"Salida: {_miles(x[modelo + '_salida'])}")

    @staticmethod
    def _tip_queso(dentro: bool, modelo: str, datos: dict) -> None:
        if not dentro:
            QToolTip.hideText()
            return
        uso = datos[modelo]
        QToolTip.showText(QCursor.pos(), f"{MODELOS[modelo][0]}\nEntrada: {_miles(uso['entrada'])}\n"
                                         f"Salida: {_miles(uso['salida'])}")

    def _negativas(self, pestanas: QTabWidget) -> None:
        """Valoraciones 👎: la lista y, debajo, el texto completo de la que se elija."""
        pagina = QWidget()
        lay = QVBoxLayout(pagina)
        self.t_neg = self._tabla(None, "", "tablaNegativas", ["Fecha", "Pregunta", "Motivo"], 1)
        self.detalle_neg = QPlainTextEdit()
        self.detalle_neg.setObjectName("detalleNegativa")
        self.detalle_neg.setReadOnly(True)
        self.detalle_neg.setPlaceholderText("Elige una valoración para ver la respuesta completa.")
        self.t_neg.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.t_neg.itemSelectionChanged.connect(self._ver_negativa)
        lay.addWidget(self.t_neg, 2)
        lay.addWidget(self.detalle_neg, 3)
        pestanas.addTab(pagina, "Valoraciones negativas")

    def _ver_negativa(self) -> None:
        fila = self.t_neg.currentRow()
        celda = self.t_neg.item(fila, 0) if self.t_neg.selectionModel().hasSelection() else None
        self.detalle_neg.setPlainText(detalle_negativa(celda.data(DETALLE)) if celda else "")

    def _tabla(self, pestanas: QTabWidget | None, titulo: str, nombre: str, columnas: list[str],
               ancha: int) -> QTableWidget:
        tabla = QTableWidget(0, len(columnas))
        tabla.setObjectName(nombre)
        tabla.setHorizontalHeaderLabels(columnas)
        tabla.verticalHeader().setVisible(False)
        tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tabla.horizontalHeader().setMinimumSectionSize(90)                # «100,0 %» sin recortar
        tabla.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        tabla.horizontalHeader().setSectionResizeMode(ancha, QHeaderView.Stretch)
        if pestanas is not None:
            pestanas.addTab(tabla, titulo)
        return tabla

    @staticmethod
    def _rellenar(tabla: QTableWidget, filas: list[tuple], claves: list[str] | None = None) -> None:
        tabla.setRowCount(len(filas))
        for f, fila in enumerate(filas):
            for c, valor in enumerate(fila):
                # texto plano: la pregunta no se interpreta
                celda = (_CeldaFecha if claves and c == 0 else QTableWidgetItem)(str(valor))
                if claves and c == 0:
                    celda.setData(Qt.UserRole, claves[f])
                tabla.setItem(f, c, celda)

    @staticmethod
    def _colorear(tabla: QTableWidget, fila: int, columnas, estado: str) -> None:
        for c in columnas:
            celda = tabla.item(fila, c)
            celda.setBackground(QBrush(QColor(COLOR_ESTADO[estado])))
            if estado == "respuesta":
                fuente = celda.font()
                fuente.setBold(True)
                celda.setFont(fuente)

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
        self._pintar_cifras(latencia, votos["porcentaje_utiles"])
        self._rellenar(self.t_estados, [
            (texto, d["por_estado"].get(clave, 0),
             _numero(100 * d["por_estado"].get(clave, 0) / total if total else None, "%"))
            for clave, texto in ESTADOS.items()])
        for fila, clave in enumerate(ESTADOS):
            self._colorear(self.t_estados, fila, range(3), clave)
        self._rellenar(self.t_dias, [(_fecha(x["fecha"], "%d/%m/%Y"), x["total"], x["respondidas"])
                                     for x in d["por_dia"]], [x["fecha"] for x in d["por_dia"]])
        for fila in range(self.t_dias.rowCount()):
            self._colorear(self.t_dias, fila, (1,), "aclaracion")
            self._colorear(self.t_dias, fila, (2,), "respuesta")
        self._ordenar(self.t_dias)
        self._rellenar(self.t_documentos, [(x["documento"], x["version"], x["citas"])
                                           for x in d["documentos"]])
        self._rellenar(self.t_sin, [
            (_fecha(x["creado_en"], "%d/%m/%Y %H:%M"), ESTADOS.get(x["estado"], x["estado"]), x["pregunta"])
            for x in d["sin_respuesta"]], [x["creado_en"] for x in d["sin_respuesta"]])
        self._ordenar(self.t_sin)
        self._pintar_tokens(d.get("tokens"), total)
        negativas = d.get("negativas", [])
        self.t_neg.clearSelection()
        self._rellenar(self.t_neg, [(_fecha(x["creado_en"], "%d/%m/%Y %H:%M"), x["pregunta"], x["motivo"] or "—")
                                    for x in negativas], [x["creado_en"] for x in negativas])
        for fila, x in enumerate(negativas):
            self.t_neg.item(fila, 0).setData(DETALLE, x)
        self._ordenar(self.t_neg)
        self.detalle_neg.clear()

    def _vaciar(self) -> None:
        for valor, detalle in (self.total, self.mediana, self.p95, self.utiles):
            valor.setText("—")
            detalle.setText("")
        self._pintar_cifras()
        for tabla in (self.t_estados, self.t_dias, self.t_documentos, self.t_sin, self.t_neg):
            tabla.setRowCount(0)
        self._pintar_tokens(None)
        self.detalle_neg.clear()
