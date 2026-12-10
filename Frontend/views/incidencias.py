"""Histórico de incidencias: búsqueda, filtro por estado, detalle, cambio de estado y cierre.

El Backend decide qué incidencias llegan (el administrador ve todas; cada usuario, las suyas).
"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from models.dates import parse
from paths import image
from services import incidencias

ESTADOS = incidencias.ESTADOS
ROLES = {"user": "Técnico", "assistant": "Asistente"}


def _date(iso: str) -> str:
    d = parse(iso)
    return d.strftime("%d/%m/%Y %H:%M") if d else ""


def describe(item: dict) -> str:
    """Texto plano del detalle: resumen, cierre y conversación."""
    lines = [f"Incidencia nº {item['id']} · {ESTADOS.get(item['estado'], item['estado'])}",
             f"Abierta por {item.get('usuario') or 'usuario eliminado'} el {_date(item.get('creada_en', ''))}",
             "", item.get("resumen", "")]
    if item["estado"] == "resuelta":
        lines += ["", f"CAUSA\n{item['causa']}", "", f"SOLUCIÓN\n{item['solucion']}", "",
                  f"Resuelta por {item.get('resuelta_por') or '—'} el {_date(item.get('resuelta_en', ''))}"]
    lines += ["", "CONVERSACIÓN"]
    for message in item.get("conversacion", []):
        lines += ["", f"{ROLES.get(message.get('role'), message.get('role'))}: {message.get('contenido', '')}"]
        lines += [f"    · {s.get('documento', '')} §{s.get('seccion', '')}, pág. {s.get('pagina', '')}"
                  for s in message.get("fuentes") or []]
    return "\n".join(lines)


class IncidentsWindow(QWidget):
    def __init__(self, on_session_expired=lambda: None):
        super().__init__()
        self._on_session_expired = on_session_expired
        self._workers: list[incidencias.IncidentWorker] = []
        self._latest: dict[str, incidencias.IncidentWorker] = {}
        self._current: int | None = None
        self.setObjectName("incidentsWindow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setWindowTitle("Incidencias · MR BOT by ARSOFT")
        self.setWindowIcon(QIcon(image("logo.png")))
        self.resize(960, 640)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en resumen, conversación, causa o solución (Enter)")
        self.search.setMinimumHeight(34)
        self.search.setMaxLength(200)
        self.search.returnPressed.connect(self.reload)
        self.state = QComboBox()
        self.state.addItem("Todos los estados", "")
        for key, label in ESTADOS.items():
            self.state.addItem(label.capitalize(), key)
        self.state.currentIndexChanged.connect(lambda _: self.reload())
        self.btn_refresh = self._button("Buscar", self.reload)
        self.btn_manual = self._button("Casos del manual", self.show_references)

        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # el texto ya salta de línea
        self.list.currentRowChanged.connect(self._on_row)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)

        self.form = QWidget()
        self.cause = QPlainTextEdit()
        self.cause.setPlaceholderText("Causa encontrada")
        self.solution = QPlainTextEdit()
        self.solution.setPlaceholderText("Solución aplicada")
        for box in (self.cause, self.solution):
            box.setFixedHeight(70)
        self.btn_open = self._button("Marcar abierta", lambda: self._change("abierta"))
        self.btn_progress = self._button("Marcar en curso", lambda: self._change("en_curso"))
        self.btn_resolve = self._button("Resolver", lambda: self._change("resuelta"))
        actions = QHBoxLayout()
        actions.addWidget(self.btn_open)
        actions.addWidget(self.btn_progress)
        actions.addStretch()
        actions.addWidget(self.btn_resolve)
        form = QVBoxLayout(self.form)
        form.setContentsMargins(0, 0, 0, 0)
        form.addWidget(self.cause)
        form.addWidget(self.solution)
        form.addLayout(actions)

        right = QWidget()
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.detail)
        column.addWidget(self.form)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.list)
        split.addWidget(right)
        split.setSizes([330, 630])

        filters = QHBoxLayout()
        filters.addWidget(self.search, 1)
        for widget in (self.state, self.btn_refresh, self.btn_manual):
            filters.addWidget(widget)
        self.status = QLabel()
        self.status.setWordWrap(True)
        root = QVBoxLayout(self)
        root.addLayout(filters)
        root.addWidget(split, 1)
        root.addWidget(self.status)
        self._clear_detail()
        self.reload()

    @staticmethod
    def _button(text: str, action) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _=False: action())
        return button

    # ------------------------------------------------------------ red
    def _run(self, kind: str, operation, on_ok) -> None:
        """Lanza la operación en un hilo. De cada tipo solo se atiende la última que se pidió."""
        worker = incidencias.IncidentWorker(operation)
        self._workers.append(worker)
        self._latest[kind] = worker

        def done(result, w=worker):
            w.wait()
            if w in self._workers:
                self._workers.remove(w)
            if self._latest.get(kind) is not w:
                return
            if kind == "change":
                self._set_actions(True)
            if result.session_expired:
                self.close()
                self._on_session_expired()
            elif result.ok:
                on_ok(result.data)
            else:
                self.status.setText(result.error)

        worker.done.connect(done)
        worker.start()

    def reload(self) -> None:
        estado, q = self.state.currentData() or "", self.search.text().strip()
        self.status.setText("Cargando…")
        self._run("list", lambda: incidencias.list_incidents(estado, q), self._show_list)

    def _show_list(self, data: dict) -> None:
        items = data.get("incidencias", [])
        self.list.blockSignals(True)
        self.list.clear()
        for item in items:
            first = (item.get("resumen") or "").split("\n")[0][:90]
            self.list.addItem(f"nº {item['id']} · {ESTADOS.get(item['estado'], item['estado'])} · "
                              f"{item.get('usuario', '')} · {_date(item.get('creada_en', ''))}\n{first}")
            self.list.item(self.list.count() - 1).setData(Qt.UserRole, item["id"])
            if item["id"] == self._current:
                self.list.setCurrentRow(self.list.count() - 1)
        self.list.blockSignals(False)
        total = data.get("total", len(items))
        self.status.setText("No hay incidencias con ese filtro." if not items else
                            f"Mostrando {len(items)} de {total}." if total > len(items) else "")

    # ------------------------------------------------------------ detalle
    def _on_row(self, row: int) -> None:
        item = self.list.item(row)
        if item is None:
            return
        incident_id = item.data(Qt.UserRole)
        self._clear_detail()
        self._run("detail", lambda: incidencias.get_incident(incident_id), self._show_detail)

    def _clear_detail(self) -> None:
        self._current = None
        self._latest.pop("detail", None)
        self.detail.setPlainText("")
        self.cause.clear()
        self.solution.clear()
        self.form.hide()

    def _show_detail(self, item: dict) -> None:
        if item["id"] != self._current:
            self.cause.clear()
            self.solution.clear()
        self._current = item["id"]
        self.detail.setPlainText(describe(item))
        self.form.setVisible(item["estado"] != "resuelta")
        self.btn_open.setVisible(item["estado"] == "en_curso")
        self.btn_progress.setVisible(item["estado"] == "abierta")
        resolver = item.get("puede_resolver", True)      # solo quien la abrió
        for widget in (self.cause, self.solution, self.btn_resolve):
            widget.setVisible(resolver)

    def _set_actions(self, enabled: bool) -> None:
        for button in (self.btn_open, self.btn_progress, self.btn_resolve):
            button.setEnabled(enabled)

    def _change(self, estado: str) -> None:
        incident_id = self._current
        causa, solucion = self.cause.toPlainText().strip(), self.solution.toPlainText().strip()
        if incident_id is None:
            return
        if estado == "resuelta" and not (causa and solucion):
            self.status.setText("Para resolver la incidencia escribe la causa y la solución.")
            return
        self._set_actions(False)
        self._run("change", lambda: incidencias.update_incident(incident_id, estado, causa, solucion),
                  self._on_changed)

    def _on_changed(self, item: dict) -> None:
        if item["id"] == self._current:        # puede que ya se esté mirando otra
            self._show_detail(item)
        self.reload()

    # ------------------------------------------------------------ casos del corpus
    def show_references(self) -> None:
        self.list.setCurrentRow(-1)
        self._clear_detail()
        self._run("detail", incidencias.references, self._show_references)

    def _show_references(self, data: dict) -> None:
        cases = data.get("casos", [])
        if not cases:
            self.status.setText("No hay casos del manual indexados.")
            return
        self.status.setText("Solo de consulta: no son incidencias de este histórico.")
        self.detail.setPlainText("CASOS ANTERIORES · HTM240-HIS-001\n\n" + "\n\n".join(
            f"{c.get('seccion', '')} (pág. {c.get('pagina', '')})\n{c.get('texto', '')}" for c in cases))

    def closeEvent(self, event):
        for worker in list(self._workers):
            worker.wait(3000)
        super().closeEvent(event)
