from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (QLabel, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QInputDialog, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from components.chat_message import ChatMessage
from components.conversation_item import ConversationItem
from models.conversation import Conversation
from models.criticality import de_conversacion
from models.dates import parse
from models.message import ROLE_USER, Message
from models.response import Response
from paths import UI_FILE, icon, image
from services import api
from views import metricas_acceso
from services.speech import MAX_AUDIO_BYTES, TranscriptionWorker
from views.vehicle_panel import install_vehicle_panel
from views.incidencias_chat import IncidentsFeature

MAX_BUBBLE_RATIO = 0.80
MAX_BUBBLE_PX = 780


class _EnterToSend(QObject):
    """Enter envía; Shift+Enter inserta salto de línea."""
    def __init__(self, on_send):
        super().__init__()
        self._on_send = on_send

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not (ev.modifiers() & Qt.ShiftModifier):
                self._on_send()
                return True
        return False


class MainWindow(QMainWindow):
    logged_out = Signal()

    def __init__(self, username: str = "anon"):
        super().__init__()
        self.username = username
        self.setWindowTitle("MR BOT by ARSOFT · Asistente técnico")
        self.setWindowIcon(QIcon(image("logo.png")))
        self.resize(1100, 720)
        self.setMinimumSize(720, 480)

        # --- cargar la interfaz diseñada en Qt Designer ---
        self.ui = QUiLoader().load(str(UI_FILE), self)
        self.setCentralWidget(self.ui)
        f = self.ui.findChild
        self.conversation_list: QListWidget = f(QListWidget, "conversationList")
        self.btn_new: QPushButton = f(QPushButton, "btnNewChat")
        self.btn_send: QPushButton = f(QPushButton, "btnSend")
        self.btn_mic: QPushButton = f(QPushButton, "btnMic")
        self.prompt: QPlainTextEdit = f(QPlainTextEdit, "promptInput")
        self.scroll: QScrollArea = f(QScrollArea, "chatScroll")
        self.chat_layout: QVBoxLayout = f(QVBoxLayout, "chatLayout")
        self.title_label: QLabel = f(QLabel, "labelChatTitle")
        self.mode_label: QLabel = f(QLabel, "labelMode")
        self.brand_label: QLabel = f(QLabel, "labelBrand")
        self.user_label: QLabel = f(QLabel, "labelUser")
        self.btn_logout: QPushButton = f(QPushButton, "btnLogout")
        self.brand_label.setTextFormat(Qt.RichText)
        self.brand_label.setText('MR <span style="color:#0893fa;">BOT</span> '
                                 '<span style="font-size:11px; color:#b7d3df;">by ARSOFT</span>')
        self.user_label.setText(f"👤 {username}")
        self.btn_logout.clicked.connect(self._logout)
        self.vehicle_panel = install_vehicle_panel(self)
        metricas_acceso.instalar(self)         # botón del panel, solo si es admin

        # iconos + modo
        self.btn_new.setIcon(QIcon(icon("plus.svg")))
        self.btn_send.setIcon(QIcon(icon("send.svg")))
        self.btn_send.setIconSize(QSize(20, 20))
        self.btn_mic.setAccessibleName("Grabar consulta de voz")
        self._mock = api.is_mock()
        if self._mock:
            self.mode_label.setText("⚠ Modo simulado: sin backend conectado.\n"
                                    "Configura ARSOFT_API_URL en .env para usar el asistente real.")

        # --- estado ---
        # Modo real y simulado obtienen el historial por la misma vía: GET /chats (CTR-006).
        self.conversations = []
        self.current: Conversation | None = None
        self._rows: list[ChatMessage] = []
        self._typing: ChatMessage | None = None
        self._worker: api.ChatWorker | None = None
        self._hist_worker: api.HistoryWorker | None = None
        self._speech_worker: TranscriptionWorker | None = None
        self._audio_stream = None
        self._audio_chunks: list[bytes] = []
        self._audio_bytes = 0
        self._audio_sample_rate = 0
        self._audio_capture_error = ""
        self._sounddevice = None
        self._ondas = None                      # barras de volumen; se crean al grabar
        self._audio_level = 0.0
        self._rating_workers: list[api.RatingWorker] = []
        self._history_action_worker: api.HistoryActionWorker | None = None
        self.incidencias = IncidentsFeature(self)   # escalado e histórico

        # --- señales ---
        self.btn_new.clicked.connect(self.new_chat)
        self.btn_send.clicked.connect(self.send)
        self.btn_mic.clicked.connect(self._toggle_recording)
        self.conversation_list.currentItemChanged.connect(self._on_select)
        self._filter = _EnterToSend(self.send)
        self.prompt.installEventFilter(self._filter)
        self.prompt.textChanged.connect(self._autosize_prompt)

        self._refresh_list()
        self.new_chat()
        self._load_history()

    # ------------------------------------------------------------ historial
    def _load_history(self) -> None:
        """GET /chats (CTR-006) en un hilo aparte, con estado de carga."""
        self.mode_label.setText("Cargando historial…")
        self.btn_send.setEnabled(False)
        self.btn_mic.setEnabled(False)
        self._hist_worker = api.HistoryWorker()
        self._hist_worker.done.connect(self._on_history)
        self._set_history_actions_enabled(False)
        self._hist_worker.start()

    def _on_history(self, res: api.HistoryResult) -> None:
        worker, self._hist_worker = self._hist_worker, None
        if worker:
            worker.wait()
        if res.ok:
            if self._mock:
                self.mode_label.setText("⚠ Modo simulado: sin backend conectado.\n"
                                        "Configura ARSOFT_API_URL en .env para usar el asistente real.")
            else:
                self.mode_label.setText(
                    "" if res.conversations else "Todavía no tienes conversaciones.")
            self.conversations = res.conversations
            self.current = None
            if self.conversations:
                self.conversations.sort(key=self._sort_key, reverse=True)
                self._select(self.conversations[0].id)
            else:
                self.new_chat()
            self._refresh_list()
            self.btn_send.setEnabled(True)
            self.btn_mic.setEnabled(True)
            return
        if res.session_expired:
            QMessageBox.information(self, "Sesión caducada", res.error)
            self.logged_out.emit()
            return
        self.mode_label.setText("No se ha podido cargar el historial.")
        self.btn_send.setEnabled(True)
        self.btn_mic.setEnabled(True)
        self._set_history_actions_enabled(True)
        if QMessageBox.warning(self, "Historial", f"{res.error}\n¿Quieres reintentarlo?",
                               QMessageBox.Retry | QMessageBox.Cancel) == QMessageBox.Retry:
            self._load_history()

    @staticmethod
    def _sort_key(c: Conversation) -> datetime:
        return parse(c.updated_at) or datetime.min

    def _refresh_list(self) -> None:
        self.conversations.sort(key=self._sort_key, reverse=True)
        self.conversation_list.blockSignals(True)
        self.conversation_list.clear()
        for c in self.conversations:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, c.id)
            w = ConversationItem(c, editable=bool(c.server_id))
            w.rename_requested.connect(self._rename_conversation)
            w.delete_requested.connect(self._delete_conversation)
            w.set_actions_enabled(self._history_actions_available())
            item.setSizeHint(QSize(0, 52))
            self.conversation_list.addItem(item)
            self.conversation_list.setItemWidget(item, w)
            if self.current and c.id == self.current.id:
                self.conversation_list.setCurrentItem(item)
        self.conversation_list.blockSignals(False)

    def _history_actions_available(self) -> bool:
        return (self._worker is None and self._hist_worker is None
                and self._history_action_worker is None)

    def _set_history_actions_enabled(self, enabled: bool) -> None:
        enabled = enabled and self._history_actions_available()
        for index in range(self.conversation_list.count()):
            widget = self.conversation_list.itemWidget(self.conversation_list.item(index))
            if isinstance(widget, ConversationItem):
                widget.set_actions_enabled(enabled)

    def _on_select(self, item, _prev=None) -> None:
        if item is not None:
            self._select(item.data(Qt.UserRole))

    def _select(self, conv_id: str) -> None:
        conv = next((c for c in self.conversations if c.id == conv_id), None)
        if conv is None or (self.current and self.current.id == conv_id and self._rows):
            return
        self.current = conv
        self.title_label.setText(conv.title)
        self._render_conversation()
        self._refresh_list()

    def _rename_conversation(self, conv_id: str) -> None:
        conv = next((c for c in self.conversations if c.id == conv_id), None)
        if conv is None or not conv.server_id or not self._history_actions_available():
            return
        title, accepted = QInputDialog.getText(
            self, "Renombrar conversación", "Nuevo título:", QLineEdit.Normal, conv.title)
        if not accepted:
            return
        title = title.strip()
        if not title or len(title) > 200:
            QMessageBox.warning(self, "Título no válido",
                                "El título debe tener entre 1 y 200 caracteres.")
            return
        self._run_history_action("rename", conv.server_id, title)

    def _delete_conversation(self, conv_id: str) -> None:
        conv = next((c for c in self.conversations if c.id == conv_id), None)
        if conv is None or not conv.server_id or not self._history_actions_available():
            return
        answer = QMessageBox.question(
            self,
            "Eliminar conversación",
            f"¿Eliminar «{conv.title}»? Esta acción no se puede deshacer.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self._run_history_action("delete", conv.server_id)

    def _run_history_action(self, action: str, conv_id: str, title: str = "") -> None:
        self._history_action_worker = api.HistoryActionWorker(action, conv_id, title)
        self._history_action_worker.done.connect(self._on_history_action)
        self._set_history_actions_enabled(False)
        self._history_action_worker.start()

    def _on_history_action(self, result) -> None:
        worker, self._history_action_worker = self._history_action_worker, None
        if worker:
            worker.wait()
        action, conv_id, res = result
        if res.session_expired:
            QMessageBox.information(self, "Sesión caducada", res.error)
            self.logged_out.emit()
            return
        if not res.ok:
            QMessageBox.warning(self, "Historial", res.error)
            if res.error == api.CONVERSATION_NOT_FOUND:
                self._load_history()
            else:
                self._set_history_actions_enabled(True)
            return

        conv = next((c for c in self.conversations if c.server_id == conv_id), None)
        if action == "rename":
            if conv is not None and res.conversation is not None:
                conv.title = res.conversation.title
                conv.updated_at = res.conversation.updated_at
                if self.current is conv:
                    self.title_label.setText(conv.title)
                self._refresh_list()
            return

        if conv is not None:
            self.conversations.remove(conv)
            if self.current is conv:
                self.current = None
                self._clear_chat()
                self.title_label.setText("Nuevo chat")
                if self.conversations:
                    self.conversations.sort(key=self._sort_key, reverse=True)
                    self._select(self.conversations[0].id)
                else:
                    self.new_chat()
                    if not self._mock:
                        self.mode_label.setText("Todavía no tienes conversaciones.")
            else:
                self._refresh_list()
        else:
            self._refresh_list()

    def new_chat(self) -> None:
        # Si ya hay un chat vacío, se reutiliza en vez de apilar chats vacíos.
        empty = next((c for c in self.conversations if not c.messages), None)
        if empty is None:
            empty = Conversation()
            self.conversations.append(empty)
        self.current = None
        self._select(empty.id)
        self.prompt.setFocus()

    # ---------------------------------------------------------------- chat
    def _clear_chat(self) -> None:
        while self.chat_layout.count():
            w = self.chat_layout.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rows.clear()
        self._typing = None
        self._empty = None

    def _render_conversation(self) -> None:
        self._clear_chat()
        if not self.current.messages:
            self._add_empty_state()
        for m in self.current.messages:
            self._add_bubble(m)
        self.chat_layout.addStretch()
        self._update_widths()
        self._scroll_bottom()

    def _add_empty_state(self) -> None:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setAlignment(Qt.AlignHCenter)
        lay.setSpacing(6)
        ico = QLabel()
        ico.setPixmap(QPixmap(icon("app.svg")).scaled(56, 56, Qt.KeepAspectRatio,
                                                      Qt.SmoothTransformation))
        ico.setAlignment(Qt.AlignHCenter)
        t = QLabel("¿En qué puedo ayudarte?")
        t.setObjectName("labelEmptyTitle")
        t.setAlignment(Qt.AlignHCenter)
        s = QLabel("Pregunta cualquier duda técnica sobre un vehículo.\n"
                   "Responderé solo con la documentación disponible y te mostraré la fuente.")
        s.setObjectName("labelEmptyText")
        s.setAlignment(Qt.AlignHCenter)
        for w in (ico, t, s):
            lay.addWidget(w)
        box.setContentsMargins(0, 80, 0, 0)
        self.chat_layout.addWidget(box)
        self._empty = box

    def _remove_empty_state(self) -> None:
        box = getattr(self, "_empty", None)
        if box is not None:
            self.chat_layout.removeWidget(box)
            box.hide()
            box.setParent(None)
            box.deleteLater()
            self._empty = None

    def _add_bubble(self, m: Message) -> ChatMessage:
        row = ChatMessage(m, criticidad=de_conversacion(self.current.messages, m))
        if row.btn_up is not None:                # respuesta valorable (estado "respuesta" con trace_id)
            row.rating_requested.connect(lambda util, r=row, msg=m: self._rate(r, msg, util))
        self.incidencias.decorate(row, m)
        self._insert_row(row)
        return row

    # ----------------------------------------------------------- valoración
    def _rate(self, row: ChatMessage, msg: Message, util: bool) -> None:
        """POST /valoracion. Se marca el botón al momento; si falla, se vuelve al valor anterior."""
        if msg.rating is not None or not msg.trace_id:   # un voto no se cambia
            row.set_rating(msg.rating)            # el botón es marcable: se deja como estaba
            return
        previous = msg.rating
        motivo = "" if util else self._ask_reason()
        row.clear_rating_error()
        row.set_rating(util)
        row.set_rating_enabled(False)
        worker = api.RatingWorker(msg.trace_id, util, motivo)
        worker.done.connect(lambda res, r=row, m=msg, p=previous, w=worker:
                            self._on_rating(r, m, p, w, res))
        self._rating_workers.append(worker)
        worker.start()

    def _ask_reason(self) -> str:
        """Motivo opcional de un 👎. El voto cuenta aunque se cierre el cuadro sin escribir nada."""
        texto, aceptado = QInputDialog.getMultiLineText(
            self, "Valoración", "¿Qué ha fallado en la respuesta? (opcional)\n"
                                "Tu valoración se envía aunque no escribas nada.")
        return texto.strip()[:1000] if aceptado else ""

    def _on_rating(self, row: ChatMessage, msg: Message, previous: bool | None,
                   worker: api.RatingWorker, res: api.RatingResult) -> None:
        worker.wait()
        if worker in self._rating_workers:
            self._rating_workers.remove(worker)
        alive = row in self._rows                 # la fila ya no existe si se cambió de chat
        if res.ok:
            msg.rating = res.util
            if alive:
                row.set_rating(res.util)
                row.set_rating_enabled(True)
            return
        if alive:
            row.set_rating(previous)
            row.set_rating_enabled(True)
            row.show_rating_error(res.error)
        if res.session_expired:
            QMessageBox.information(self, "Sesión caducada", res.error)
            self.logged_out.emit()

    def _insert_row(self, row: ChatMessage) -> None:
        # inserta antes del stretch final (si existe)
        idx = self.chat_layout.count()
        if idx and self.chat_layout.itemAt(idx - 1).spacerItem():
            idx -= 1
        self.chat_layout.insertWidget(idx, row)
        self._rows.append(row)
        row.set_max_width(self._bubble_width())

    def _bubble_width(self) -> int:
        return min(MAX_BUBBLE_PX, int(self.scroll.viewport().width() * MAX_BUBBLE_RATIO))

    def _update_widths(self) -> None:
        for r in self._rows:
            r.set_max_width(self._bubble_width())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._update_widths()

    def _scroll_bottom(self) -> None:
        QTimer.singleShot(30, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))

    def _autosize_prompt(self) -> None:
        h = int(self.prompt.document().size().height()) + 14
        self.prompt.setFixedHeight(max(40, min(140, h)))

    # ------------------------------------------------------- entrada por voz
    def _toggle_recording(self) -> None:
        if self._audio_stream is None:
            self._start_recording()
        else:
            self._stop_recording()

    def _start_recording(self) -> None:
        try:
            import sounddevice as sd
        except (ImportError, OSError) as error:  # OSError: falta la biblioteca del sistema PortAudio
            QMessageBox.warning(
                self, "Transcripción de voz",
                f"La captura de audio no está disponible ({error}). "
                "Instala las dependencias de Frontend (y PortAudio en el sistema) para continuar.",
            )
            return

        stream = None
        try:
            device = sd.query_devices(kind="input")
            self._audio_sample_rate = int(device["default_samplerate"])
            self._audio_chunks = []
            self._audio_bytes = 0
            self._audio_capture_error = ""
            stream = sd.InputStream(
                samplerate=self._audio_sample_rate,
                channels=1,
                dtype="int16",
                callback=self._on_audio_chunk,
            )
            stream.start()
        except (sd.PortAudioError, KeyError, RuntimeError, ValueError) as error:
            cleanup_error = ""
            if stream is not None:
                try:
                    stream.close()
                except (sd.PortAudioError, RuntimeError) as close_error:
                    cleanup_error = f" Además, no se pudo liberar el micrófono: {close_error}"
            QMessageBox.warning(
                self, "Micrófono no disponible",
                f"No se ha podido iniciar la grabación: {error}.{cleanup_error}",
            )
            return

        self._sounddevice = sd
        self._audio_stream = stream
        self.btn_mic.setText("■")
        self.btn_mic.setToolTip("Detener y transcribir")
        self.btn_send.setEnabled(False)
        self._ondas_empezar()

    def _ondas_empezar(self) -> None:
        """Mientras se graba, las barras ocupan el sitio del texto."""
        try:
            from components.ondas import OndasVoz
            caja = self.prompt.parentWidget().layout()
            if self._ondas is None:
                self._ondas = OndasVoz(lambda: self._audio_level)
                caja.insertWidget(caja.indexOf(self.prompt), self._ondas, 1)
        except (ImportError, AttributeError):   # sin barras se graba igual
            return
        self._audio_level = 0.0
        self.prompt.hide()
        self._ondas.empezar()

    def _on_audio_chunk(self, data, _frames, _time_info, _status) -> None:
        # Un aviso puntual de PortAudio (p. ej. overflow) no invalida lo grabado: solo el límite de tamaño.
        if self._audio_capture_error:
            return
        chunk = data.copy().tobytes()
        if self._audio_bytes + len(chunk) > MAX_AUDIO_BYTES:
            self._audio_capture_error = "La grabación es demasiado larga. Graba un audio más corto."
            return
        self._audio_chunks.append(chunk)
        self._audio_bytes += len(chunk)
        if self._ondas is not None:             # lo lee el hilo de la interfaz
            from components.ondas import nivel_audio
            self._audio_level = nivel_audio(chunk)

    def _stop_recording(self) -> None:
        stream, self._audio_stream = self._audio_stream, None
        try:
            stream.stop()
            stream.close()
        except (OSError, RuntimeError) as error:
            QMessageBox.warning(
                self, "Transcripción de voz",
                f"No se ha podido finalizar la grabación: {error}",
            )
            self._reset_microphone_button()
            self._audio_chunks = []
            self.btn_send.setEnabled(self._worker is None and self._hist_worker is None)
            return

        if self._audio_capture_error:
            QMessageBox.warning(
                self, "Transcripción de voz",
                f"Se ha producido un problema durante la grabación: {self._audio_capture_error}",
            )
            self._reset_microphone_button()
            self._audio_chunks = []
            self.btn_send.setEnabled(self._worker is None and self._hist_worker is None)
            return

        self._reset_microphone_button()
        self.btn_mic.setEnabled(False)
        self.btn_mic.setText("…")
        self.btn_mic.setToolTip("Transcribiendo audio")
        worker = TranscriptionWorker(
            b"".join(self._audio_chunks), self._audio_sample_rate,
        )
        self._audio_chunks = []
        self._speech_worker = worker
        worker.done.connect(self._on_transcription_done)
        worker.start()

    def _reset_microphone_button(self) -> None:
        if self._ondas is not None:
            self._ondas.parar()
            self.prompt.show()
        self.btn_mic.setText("🎙")
        self.btn_mic.setToolTip("Grabar consulta de voz")

    def _on_transcription_done(self, text: str, error: str) -> None:
        worker, self._speech_worker = self._speech_worker, None
        if worker is not None:
            worker.wait()
        self._reset_microphone_button()
        self.btn_mic.setEnabled(self._worker is None and self._hist_worker is None)
        self.btn_send.setEnabled(self._worker is None and self._hist_worker is None)
        if error:
            QMessageBox.warning(self, "Transcripción de voz", error)
            return

        current_text = self.prompt.toPlainText()
        self.prompt.setPlainText(
            f"{current_text.rstrip()}\n{text}" if current_text.strip() else text
        )
        self.prompt.setFocus()

    # -------------------------------------------------------------- envío
    def send(self) -> None:
        # CTR-001: la pregunta llega a Agentes EXACTAMENTE como se escribió (sin strip ni recortes).
        text = self.prompt.toPlainText()
        if (not text.strip() or self._worker is not None or self._speech_worker is not None
                or self._audio_stream is not None or self.current is None):
            return
        if self._hist_worker is not None:         # mientras carga el historial
            return
        conv = self.current
        if not conv.messages:                     # primer mensaje: quitar pantalla vacía
            self._remove_empty_state()
            short = text.strip()
            conv.title = short[:40] + ("…" if len(short) > 40 else "")
            self.title_label.setText(conv.title)
            if not self._mock:
                self.mode_label.setText("")

        user_msg = Message(ROLE_USER, text)
        conv.messages.append(user_msg)
        conv.touch()
        self._add_bubble(user_msg)
        self.prompt.clear()
        self._refresh_list()

        self._worker = api.ChatWorker(conv.server_id, text)   # sin historial: lo guarda Agentes
        self._worker.finished_ok.connect(lambda r, c=conv: self._on_response(c, r))
        self._typing = ChatMessage(None)
        self._insert_row(self._typing)
        self._set_busy(True)
        self._scroll_bottom()
        self._worker.start()

    def _on_response(self, conv: Conversation, resp: Response) -> None:
        worker, self._worker = self._worker, None
        if worker:
            worker.wait()
        if self._typing is not None:
            self._rows.remove(self._typing)
            self._typing.deleteLater()
            self._typing = None
        if resp.conversacion_id:
            conv.server_id = resp.conversacion_id
        msg = Message.from_response(resp)
        conv.messages.append(msg)
        conv.touch()
        if self.current is conv:                 # solo se pinta si sigue abierta
            self._add_bubble(msg)
            self._scroll_bottom()
        self._refresh_list()
        self._set_busy(False)
        self.prompt.setFocus()
        if resp.codigo_error == "sesion_caducada":   # como con el historial: no se deja seguir sin sesión
            QMessageBox.information(self, "Sesión caducada", resp.texto)
            self.logged_out.emit()

    def _set_busy(self, busy: bool) -> None:
        self.btn_send.setEnabled(not busy)
        self.btn_mic.setEnabled(not busy and self._speech_worker is None)
        self._set_history_actions_enabled(not busy)

    def _logout(self) -> None:
        if (self._worker is not None or self._hist_worker is not None
                or self._history_action_worker is not None or self._speech_worker is not None
                or self._audio_stream is not None):
            QMessageBox.information(self, "Cerrar sesión",
                                    "Espera a que termine la operación en curso.")
            return
        self.logged_out.emit()

    def closeEvent(self, e):
        if self._audio_stream is not None:
            stream, self._audio_stream = self._audio_stream, None
            try:
                stream.stop()
                stream.close()
            except (self._sounddevice.PortAudioError, OSError, RuntimeError) as error:
                QMessageBox.warning(
                    self, "Transcripción de voz",
                    f"No se ha podido cerrar el micrófono correctamente: {error}",
                )
        for w in (self._worker, self._hist_worker, self._history_action_worker,
                  self._speech_worker, *self._rating_workers):
            if w is not None:
                w.wait(35000 if w is self._speech_worker else 3000)
        self.incidencias.close()
        super().closeEvent(e)
