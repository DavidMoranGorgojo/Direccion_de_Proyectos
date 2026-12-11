"""
Batería de Pruebas de Interfaz de Usuario (UI) y Flujos de Frontend
====================================================================
Pruebas funcionales de los componentes visuales y flujos de usuario:
- Formulario de Login: validación de entradas, errores visibles, alternancia de contraseña,
  estados de carga y bloqueo, emisión de señales y reseteo del formulario.
- Ventana Principal (MainWindow): renderizado de cabecera, estados vacíos, creación y reutilización
  de conversaciones, navegación en el historial, truncado automático de títulos en primer envío,
  estados de carga durante consulta, eliminación de burbuja de typing al responder y flujo de logout.
- Componentes visuales: ChatMessage (burbujas de usuario, bot y typing, badges de estado, fuentes),
  SourceCard (metadatos documentales y aviso de obsolescencia) y ConversationItem (formateo relativo de fechas).
- Coordinador de aplicación (App): ciclo de vida login -> chat -> logout -> login y gestión de sesión.

Ejecución:
    pytest Test/test_Frontend/test_interfaz_usuario.py
o bien:
    python -m unittest discover -s Test/test_Frontend -p "test_*.py"
"""

from __future__ import annotations
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

# Frontend/ y la raíz del repositorio en sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = ROOT_DIR / "Frontend"
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(1, str(ROOT_DIR))

from Test.test_Frontend import qt_test_harness

qt_test_harness.setup_qt_harness()
from PySide6.QtCore import Qt, QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox  # noqa: E402

from components.chat_message import ChatMessage  # noqa: E402
from components.conversation_item import ConversationItem, _fmt  # noqa: E402
from components.source_card import SourceCard  # noqa: E402
from models.conversation import Conversation  # noqa: E402
from models.message import Message, ROLE_USER, ROLE_BOT  # noqa: E402
from models.response import (  # noqa: E402
    Response,
    STATUS_OK,
    STATUS_CLARIFY,
    STATUS_NO_EVIDENCE,
    STATUS_OUT_OF_SCOPE,
    STATUS_ERROR,
)
from models.source import Source  # noqa: E402
from services import api, auth, session  # noqa: E402
from services.speech import TranscriptionWorker  # noqa: E402
from views.login_window import LoginWindow  # noqa: E402
from views.main_window import MainWindow, _EnterToSend  # noqa: E402


# ==============================================================================
# 1. PRUEBAS DEL FORMULARIO DE LOGIN (LoginWindow)
# ==============================================================================
class TestLoginWindowUI(unittest.TestCase):
    """Comprueba el comportamiento visible y la validación de la pantalla de Login."""

    def setUp(self):
        self._sleep_patcher = patch("time.sleep", return_value=None)
        self._sleep_patcher.start()
        session.clear()
        self.login = LoginWindow()

    def tearDown(self):
        self._sleep_patcher.stop()
        session.clear()

    def test_login_renderizado_inicial(self):
        """Verifica que los controles iniciales se renderizan con los valores y estados esperados."""
        self.assertIn("Iniciar sesión", self.login.windowTitle())
        self.assertEqual(self.login.btn_login.text(), "Entrar")
        self.assertTrue(self.login.btn_login.isEnabled())
        self.assertEqual(self.login.btn_show.text(), "Mostrar")
        self.assertFalse(self.login.btn_show.isChecked())
        self.assertEqual(self.login.edit_pass.echoMode(), QLineEdit.Password)
        self.assertEqual(self.login.error.text(), "")
        self.assertIn("Modo local simulado", self.login.mode.text())

    def test_login_validacion_campos_vacios_muestra_error(self):
        """Si usuario o contraseña están vacíos, _submit muestra error y no inicia autenticación."""
        # Ambos campos vacíos
        self.login.edit_user.setText("")
        self.login.edit_pass.setText("")
        self.login._submit()
        self.assertEqual(self.login.error.text(), "Introduce tu usuario y tu contraseña.")
        self.assertIsNone(self.login._worker)

        # Solo usuario relleno
        self.login.edit_user.setText("usuario_prueba")
        self.login.edit_pass.setText("")
        self.login._submit()
        self.assertEqual(self.login.error.text(), "Introduce tu usuario y tu contraseña.")
        self.assertIsNone(self.login._worker)

        # Solo contraseña rellena
        self.login.edit_user.setText("")
        self.login.edit_pass.setText("clave_secreta")
        self.login._submit()
        self.assertEqual(self.login.error.text(), "Introduce tu usuario y tu contraseña.")
        self.assertIsNone(self.login._worker)

    def test_login_limpieza_error_al_escribir(self):
        """Al escribir en editUser o editPassword, el mensaje de error anterior se borra."""
        self.login.error.setText("Error previo")
        self.login.edit_user.setText("nuevo_usuario")
        self.assertEqual(self.login.error.text(), "")

        self.login.error.setText("Otro error")
        self.login.edit_pass.setText("nueva_clave")
        self.assertEqual(self.login.error.text(), "")

    def test_login_toggle_visibilidad_contrasena(self):
        """El botón de mostrar contraseña alterna entre modo Password y Normal."""
        self.assertEqual(self.login.edit_pass.echoMode(), QLineEdit.Password)
        self.assertEqual(self.login.btn_show.text(), "Mostrar")

        # Activar visibilidad
        self.login.btn_show.setChecked(True)
        self.assertEqual(self.login.edit_pass.echoMode(), QLineEdit.Normal)
        self.assertEqual(self.login.btn_show.text(), "Ocultar")

        # Desactivar visibilidad
        self.login.btn_show.setChecked(False)
        self.assertEqual(self.login.edit_pass.echoMode(), QLineEdit.Password)
        self.assertEqual(self.login.btn_show.text(), "Mostrar")

    def test_login_estado_ocupado_durante_envio(self):
        """Durante el inicio de sesión, los controles se bloquean y el botón indica carga."""
        self.login.edit_user.setText("demo")
        self.login.edit_pass.setText("demo1234")

        with patch("services.auth.LoginWorker.start"):
            self.login._submit()
            self.assertFalse(self.login.btn_login.isEnabled())
            self.assertFalse(self.login.edit_user.isEnabled())
            self.assertFalse(self.login.edit_pass.isEnabled())
            self.assertEqual(self.login.btn_login.text(), "Entrando…")

    def test_login_resultado_exitoso_emite_senal_y_limpia_clave(self):
        """Una autenticación exitosa emite la señal authenticated y borra la contraseña introducida."""
        self.login.edit_user.setText("demo")
        self.login.edit_pass.setText("demo1234")
        emisiones = []
        self.login.authenticated.connect(lambda res: emisiones.append(res))

        resultado = auth.AuthResult(ok=True, user="demo", token="token-xyz", user_id="u-1")
        self.login._on_result(resultado)

        self.assertEqual(len(emisiones), 1)
        self.assertEqual(emisiones[0].user, "demo")
        self.assertEqual(self.login.edit_pass.text(), "")
        self.assertTrue(self.login.btn_login.isEnabled())
        self.assertEqual(self.login.btn_login.text(), "Entrar")

    def test_login_resultado_fallido_muestra_error_y_limpia_clave(self):
        """Una autenticación errónea muestra el error, borra la clave y permite reintentar."""
        self.login.edit_user.setText("demo")
        self.login.edit_pass.setText("clave_erronea")
        emisiones = []
        self.login.authenticated.connect(lambda res: emisiones.append(res))

        resultado = auth.AuthResult(ok=False, error="Credenciales inválidas")
        self.login._on_result(resultado)

        self.assertEqual(len(emisiones), 0)
        self.assertEqual(self.login.error.text(), "Credenciales inválidas")
        self.assertEqual(self.login.edit_pass.text(), "")
        self.assertTrue(self.login.btn_login.isEnabled())
        self.assertEqual(self.login.btn_login.text(), "Entrar")

    def test_login_reset_restaura_formulario_completo(self):
        """El método reset() limpia los campos, quita el error y devuelve los controles a su estado inicial."""
        self.login.edit_user.setText("admin")
        self.login.edit_pass.setText("clave")
        self.login.error.setText("Error temporal")
        self.login.btn_show.setChecked(True)
        self.login._set_busy(True)

        self.login.reset()

        self.assertEqual(self.login.edit_user.text(), "")
        self.assertEqual(self.login.edit_pass.text(), "")
        self.assertEqual(self.login.error.text(), "")
        self.assertFalse(self.login.btn_show.isChecked())
        self.assertEqual(self.login.btn_show.text(), "Mostrar")
        self.assertTrue(self.login.btn_login.isEnabled())
        self.assertEqual(self.login.btn_login.text(), "Entrar")


# ==============================================================================
# 2. PRUEBAS DE LA VENTANA PRINCIPAL (MainWindow)
# ==============================================================================
class TestMainWindowUI(unittest.TestCase):
    """Comprueba el renderizado, navegación, gestión de chats y estados de MainWindow."""

    def setUp(self):
        self._sleep_patcher = patch("time.sleep", return_value=None)
        self._sleep_patcher.start()
        session.clear()
        self.window = MainWindow("operario_taller")

    def tearDown(self):
        self._sleep_patcher.stop()
        session.clear()

    def test_main_window_renderizado_elementos_cabecera(self):
        """Comprueba que la ventana muestra el usuario conectado, la marca y el modo activo."""
        self.assertIn("Asistente técnico", self.window.windowTitle())
        self.assertEqual(self.window.user_label.text(), "👤 operario_taller")
        self.assertIn("MR", self.window.brand_label.text())
        self.assertIn("BOT", self.window.brand_label.text())
        self.assertIn("Modo simulado", self.window.mode_label.text())
        self.assertTrue(self.window.btn_send.isEnabled())

    def test_main_window_estado_vacio_al_abrir_chat_sin_mensajes(self):
        """Un chat sin mensajes renderiza el widget de estado vacío con las indicaciones iniciales."""
        self.window.new_chat()
        self.assertIsNotNone(self.window._empty)
        # Buscar el título del estado vacío
        empty_title = self.window._empty.findChild(None, "labelEmptyTitle")
        self.assertIsNotNone(empty_title)
        self.assertEqual(empty_title.text(), "¿En qué puedo ayudarte?")

    def test_main_window_nuevo_chat_reutiliza_vacio_existente(self):
        """Si ya hay un chat vacío, pulsar 'Nuevo chat' lo reutiliza en lugar de duplicarlo."""
        self.window.conversations.clear()
        self.window.new_chat()
        count_inicial = len(self.window.conversations)
        self.assertEqual(count_inicial, 1)

        # Pulsar de nuevo nuevo chat sin haber escrito nada
        self.window.new_chat()
        self.assertEqual(len(self.window.conversations), 1)

    def test_main_window_nuevo_chat_crea_uno_si_el_actual_tiene_mensajes(self):
        """Si la conversación actual ya tiene mensajes, pulsar 'Nuevo chat' añade una nueva conversación."""
        self.window.conversations.clear()
        self.window.new_chat()
        self.window.current.messages.append(Message(ROLE_USER, "¿Presión del turbo?"))

        self.window.new_chat()
        self.assertEqual(len(self.window.conversations), 2)
        self.assertEqual(len(self.window.current.messages), 0)

    def test_main_window_seleccion_conversacion_actualiza_interfaz(self):
        """Seleccionar una conversación de la lista actualiza el título y renderiza sus mensajes."""
        conv1 = Conversation(title="Chat Frenos")
        conv1.messages.append(Message(ROLE_USER, "¿Grosor de pastillas?"))
        conv2 = Conversation(title="Chat Embrague")
        conv2.messages.append(Message(ROLE_USER, "¿Purga de circuito?"))
        self.window.conversations = [conv1, conv2]

        self.window._select(conv1.id)
        self.assertEqual(self.window.current.id, conv1.id)
        self.assertEqual(self.window.title_label.text(), "Chat Frenos")
        self.assertEqual(len(self.window._rows), 1)

        self.window._select(conv2.id)
        self.assertEqual(self.window.current.id, conv2.id)
        self.assertEqual(self.window.title_label.text(), "Chat Embrague")
        self.assertEqual(len(self.window._rows), 1)

    def test_main_window_ordenacion_conversaciones_por_fecha(self):
        """Las conversaciones se ordenan de más reciente a más antigua según updated_at."""
        c_antigua = Conversation(title="Antigua", updated_at="2026-01-01T10:00:00Z")
        c_reciente = Conversation(title="Reciente", updated_at="2026-01-10T12:00:00Z")
        self.window.conversations = [c_antigua, c_reciente]

        self.window._refresh_list()
        self.assertEqual(self.window.conversations[0].title, "Reciente")
        self.assertEqual(self.window.conversations[1].title, "Antigua")

    def test_main_window_envio_ignora_texto_vacio(self):
        """Pulsar enviar con prompt vacío o solo espacios en blanco no envía nada."""
        self.window.new_chat()
        mensajes_iniciales = len(self.window.current.messages)
        self.window.prompt.setPlainText("    ")
        self.window.send()

        self.assertIsNone(self.window._worker)
        self.assertEqual(len(self.window.current.messages), mensajes_iniciales)

    def test_main_window_transcripcion_se_inserta_sin_perder_texto_existente(self):
        self.window.prompt.setPlainText("Consulta escrita")
        self.window._on_transcription_done("texto reconocido", "")

        self.assertEqual(self.window.prompt.toPlainText(), "Consulta escrita\ntexto reconocido")
        self.assertTrue(self.window.btn_mic.isEnabled())
        self.assertTrue(self.window.btn_send.isEnabled())

    def test_transcription_worker_procesa_wav_con_modelo_local(self):
        model = MagicMock()
        model.transcribe.return_value = ([MagicMock(text=" consulta reconocida ")], None)
        worker = TranscriptionWorker(b"\x00\x00", 16000)
        results = []
        worker.done.connect(lambda text, error: results.append((text, error)))

        with patch("services.speech._load_model", return_value=model):
            worker.run()

        model.transcribe.assert_called_once()
        self.assertEqual(Path(model.transcribe.call_args.args[0]).name, "consulta.wav")
        self.assertEqual(model.transcribe.call_args.kwargs,
                         {"language": "es", "vad_filter": True})
        self.assertEqual(results, [("consulta reconocida", "")])

    def test_transcription_worker_cualquier_excepcion_llega_a_la_interfaz(self):
        """Un fallo inesperado del modelo no debe dejar el botón del micrófono bloqueado."""
        worker = TranscriptionWorker(b"\x00\x00", 16000)
        results = []
        worker.done.connect(lambda text, error: results.append((text, error)))

        with patch("services.speech._load_model", side_effect=Exception("fallo inesperado")):
            worker.run()

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0], "")
        self.assertIn("fallo inesperado", results[0][1])

    def test_main_window_micro_sin_portaudio_muestra_aviso(self):
        """Si `import sounddevice` falla (ImportError, u OSError sin PortAudio), se avisa en vez de fallar en silencio."""
        with patch.dict(sys.modules, {"sounddevice": None}), \
                patch.object(QMessageBox, "warning") as aviso:
            self.window._start_recording()
        aviso.assert_called_once()
        self.assertIsNone(self.window._audio_stream)

    def test_main_window_aviso_de_portaudio_no_descarta_la_grabacion(self):
        """Un status puntual (overflow) no invalida los fragmentos ya capturados."""
        import numpy as np
        self.window._audio_chunks = []
        self.window._audio_bytes = 0
        self.window._audio_capture_error = ""
        self.window._on_audio_chunk(np.zeros((10, 1), dtype="int16"), 10, None, "input overflow")
        self.assertEqual(self.window._audio_capture_error, "")
        self.assertEqual(len(self.window._audio_chunks), 1)

    def test_main_window_envio_mensaje_valido_y_generacion_titulo(self):
        """Al enviar el primer mensaje se quita el estado vacío, se actualiza el título y se añade la burbuja."""
        self.window.new_chat()
        self.window.prompt.setPlainText("Nivel de aceite del motor")

        with patch("services.api.ChatWorker.start"):
            self.window.send()

            # El mensaje se agregó a la conversación
            self.assertEqual(len(self.window.current.messages), 1)
            self.assertEqual(self.window.current.messages[0].text, "Nivel de aceite del motor")

            # Título actualizado automáticamente sin truncar si <= 40 caracteres
            self.assertEqual(self.window.title_label.text(), "Nivel de aceite del motor")
            self.assertIsNone(self.window._empty)
            self.assertEqual(self.window.prompt.toPlainText(), "")
            self.assertFalse(self.window.btn_send.isEnabled())

    def test_main_window_envio_mensaje_largo_recorta_titulo_con_puntos_suspensivos(self):
        """Si el primer mensaje supera los 40 caracteres, el título se trunca en 40 caracteres y añade '…'."""
        self.window.new_chat()
        pregunta_larga = "Procedimiento completo de purga del circuito de refrigeración del sistema secundario"
        self.window.prompt.setPlainText(pregunta_larga)

        with patch("services.api.ChatWorker.start"):
            self.window.send()
            esperado = pregunta_larga[:40] + "…"
            self.assertEqual(self.window.title_label.text(), esperado)

    def test_main_window_recepcion_respuesta_elimina_typing_y_actualiza_chat(self):
        """Al recibir la respuesta del asistente, desaparece el typing, se añade la respuesta y se libera el botón."""
        conv = Conversation()
        self.window.conversations = [conv]
        self.window.current = conv
        self.window._typing = ChatMessage(None)
        self.window._insert_row(self.window._typing)
        self.window._set_busy(True)

        resp = Response(
            texto="Comprueba el nivel en frío.",
            estado=STATUS_OK,
            fuentes=[Source(documento="Manual de mantenimiento", seccion="Nivel de aceite", pagina=1,
                            chunk_id="manual-mantenimiento-p1")],
            trace_id="t-100",
            conversacion_id="server-conv-888"
        )
        self.window._on_response(conv, resp)

        self.assertIsNone(self.window._typing)
        self.assertTrue(self.window.btn_send.isEnabled())
        self.assertEqual(conv.server_id, "server-conv-888")
        self.assertEqual(len(conv.messages), 1)
        self.assertEqual(conv.messages[0].text, "Comprueba el nivel en frío.")

    def test_main_window_filtro_enter_y_shift_enter(self):
        """El filtro de eventos envía con Enter sin shift y permite salto de línea con Shift+Enter."""
        llamadas_send = []
        filtro = _EnterToSend(lambda: llamadas_send.append(True))

        # Enter solo -> interceptado y envía
        ev_enter = QEvent(QEvent.KeyPress, Qt.Key_Return, 0)
        ret = filtro.eventFilter(None, ev_enter)
        self.assertTrue(ret)
        self.assertEqual(len(llamadas_send), 1)

        # Shift + Enter -> no interceptado (permite salto de línea)
        ev_shift_enter = QEvent(QEvent.KeyPress, Qt.Key_Return, Qt.ShiftModifier)
        ret_shift = filtro.eventFilter(None, ev_shift_enter)
        self.assertFalse(ret_shift)
        self.assertEqual(len(llamadas_send), 1)

    def test_main_window_logout_bloqueado_si_ocupado(self):
        """Si hay una petición en curso, _logout no emite logged_out."""
        emisiones = []
        self.window.logged_out.connect(lambda: emisiones.append(True))

        self.window._worker = MagicMock()
        self.window._logout()
        self.assertEqual(len(emisiones), 0)

        # Sin trabajadores -> emite salida
        self.window._worker = None
        self.window._logout()
        self.assertEqual(len(emisiones), 1)

        self.window._history_action_worker = MagicMock()
        self.window._logout()
        self.assertEqual(len(emisiones), 1)

        self.window._history_action_worker = None
        self.window._logout()
        self.assertEqual(len(emisiones), 2)

    def test_main_window_historial_sesion_caducada_emite_logout(self):
        """Si la carga del historial responde con session_expired=True, la ventana emite logged_out."""
        emisiones = []
        self.window.logged_out.connect(lambda: emisiones.append(True))

        res = api.HistoryResult(ok=False, session_expired=True, error=api.SESSION_EXPIRED)
        self.window._on_history(res)
        self.assertEqual(len(emisiones), 1)

    def test_main_window_renombrar_y_borrar_actualizan_el_historial(self):
        conv = Conversation(id="server-chat", server_id="server-chat", title="Título anterior")
        self.window.conversations = [conv]
        self.window.current = conv
        self.window._refresh_list()

        renamed = Conversation(id="server-chat", server_id="server-chat", title="Título nuevo")
        self.window._on_history_action(
            ("rename", "server-chat", api.HistoryActionResult(True, conversation=renamed)))
        self.assertEqual(conv.title, "Título nuevo")
        self.assertEqual(self.window.title_label.text(), "Título nuevo")

        self.window._on_history_action(
            ("delete", "server-chat", api.HistoryActionResult(True)))
        self.assertNotIn(conv, self.window.conversations)
        self.assertIsNotNone(self.window.current)
        self.assertEqual(self.window.current.server_id, "")

    def test_main_window_solicita_confirmacion_y_lanza_acciones(self):
        conv = Conversation(id="server-chat", server_id="server-chat", title="Título")
        self.window.conversations = [conv]
        self.window.current = conv
        self.window._refresh_list()

        with patch("views.main_window.QInputDialog.getText", return_value=(" Nuevo ", True)):
            with patch.object(api.HistoryActionWorker, "start") as start:
                self.window._rename_conversation(conv.id)
                self.assertEqual(self.window._history_action_worker._action, "rename")
                self.assertEqual(self.window._history_action_worker._title, "Nuevo")
                start.assert_called_once()

        self.window._history_action_worker = None
        with patch("views.main_window.QMessageBox.question",
                   return_value=QMessageBox.No), patch.object(api.HistoryActionWorker, "start") as start:
            self.window._delete_conversation(conv.id)
            start.assert_not_called()
        with patch("views.main_window.QMessageBox.question",
                   return_value=QMessageBox.Yes), patch.object(api.HistoryActionWorker, "start") as start:
            self.window._delete_conversation(conv.id)
            self.assertEqual(self.window._history_action_worker._action, "delete")
            start.assert_called_once()
        self.window._history_action_worker = None

    def test_main_window_historial_en_curso_deshabilita_envio_y_bloquea_logout(self):
        """Mientras se descarga el historial, no se permite enviar consultas ni cerrar sesión."""
        emisiones_logout = []
        self.window.logged_out.connect(lambda: emisiones_logout.append(True))

        self.window._hist_worker = MagicMock()
        self.window.prompt.setPlainText("¿Pregunta mientras carga historial?")

        with patch("views.main_window.QMessageBox.information") as mock_info:
            self.window.send()
            self.assertIsNone(self.window._worker)

            self.window._logout()
            self.assertEqual(len(emisiones_logout), 0)
            mock_info.assert_called_once()
        self.window._hist_worker = None

    def test_main_window_historial_error_red_muestra_dialogo_reintentar_y_cancelar(self):
        """Un fallo de red al pedir el historial muestra diálogo con opción de reintentar o cancelar."""
        self.window._hist_worker = None
        res_error = api.HistoryResult(ok=False, error="Error de conexión al servidor", session_expired=False)

        # Caso Cancelar: muestra error y reactiva controles
        with patch("views.main_window.QMessageBox.warning", return_value=QMessageBox.Cancel):
            self.window._on_history(res_error)
            self.assertEqual(self.window.mode_label.text(), "No se ha podido cargar el historial.")
            self.assertTrue(self.window.btn_send.isEnabled())

        # Caso Reintentar: vuelve a invocar _load_history
        with patch("views.main_window.QMessageBox.warning", return_value=QMessageBox.Retry):
            with patch.object(self.window, "_load_history") as mock_reload:
                self.window._on_history(res_error)
                mock_reload.assert_called_once()

    def test_main_window_consulta_sesion_caducada_cierra_sesion(self):
        """Si la consulta responde con sesion_caducada, se avisa al usuario y se emite logged_out."""
        emisiones_logout = []
        self.window.logged_out.connect(lambda: emisiones_logout.append(True))

        conv = Conversation()
        self.window.conversations = [conv]
        self.window.current = conv

        resp_caducada = Response(
            texto="Tu sesión ha caducado. Cierra sesión y vuelve a entrar.",
            estado=STATUS_ERROR,
            codigo_error="sesion_caducada",
        )

        with patch("views.main_window.QMessageBox.information") as mock_info:
            self.window._on_response(conv, resp_caducada)
            mock_info.assert_called_once()
            self.assertEqual(len(emisiones_logout), 1)

    def test_main_window_multiturno_mantiene_server_id(self):
        """La primera consulta obtiene server_id del Backend y la siguiente consulta lo propaga."""
        conv = Conversation()
        self.window.conversations = [conv]
        self.window.current = conv

        # Primer turno
        resp_t1 = Response(
            texto="Respuesta primer turno",
            estado=STATUS_OK,
            conversacion_id="chat-servidor-42",
        )
        self.window._on_response(conv, resp_t1)
        self.assertEqual(conv.server_id, "chat-servidor-42")

        # Segundo turno
        self.window.prompt.setPlainText("Segunda pregunta en el mismo chat")
        with patch("services.api.ChatWorker.start"):
            self.window.send()
            self.assertIsNotNone(self.window._worker)
            self.assertEqual(self.window._worker._args[0], "chat-servidor-42")
            self.assertEqual(self.window._worker._args[1], "Segunda pregunta en el mismo chat")


# ==============================================================================
# 3. PRUEBAS DE COMPONENTES VISUALES (ChatMessage, SourceCard, ConversationItem)
# ==============================================================================
class TestComponentesVisuales(unittest.TestCase):
    """Comprueba el renderizado y formateo de los widgets modulares de la interfaz."""

    def test_message_from_response_con_respuesta_ok_y_fuente_citable(self):
        """Una respuesta CTR-001 válida se convierte en un mensaje sin perder texto ni cita."""
        fuente = Source(documento="Manual de mantenimiento", seccion="Nivel de aceite", pagina=1,
                        chunk_id="manual-mantenimiento-p1")
        respuesta = Response(texto="Comprueba el nivel en frío.", estado=STATUS_OK, fuentes=[fuente])

        mensaje = Message.from_response(respuesta)

        self.assertEqual(mensaje.text, "Comprueba el nivel en frío.")
        self.assertEqual(mensaje.status, STATUS_OK)
        self.assertEqual(mensaje.sources, [fuente])

    def test_chat_message_burbuja_usuario(self):
        """Un mensaje de usuario se renderiza en la burbuja 'bubbleUser' con texto exacto."""
        msg = Message(ROLE_USER, "Consulta técnica sobre el sensor de presión")
        w = ChatMessage(msg)

        self.assertEqual(w.bubble.objectName(), "bubbleUser")
        self.assertEqual(w.label.text(), "Consulta técnica sobre el sensor de presión")
        self.assertEqual(w.bubble.findChildren(SourceCard), [])

    def test_chat_message_burbuja_escribiendo(self):
        """Una fila sin mensaje representa el indicador de 'Buscando en la documentación…'."""
        w = ChatMessage(None)
        self.assertEqual(w.bubble.objectName(), "bubbleBot")
        self.assertIn("Buscando en la documentación", w.label.text())

    def test_chat_message_badges_estados_asistente(self):
        """Cada estado controlado del asistente muestra su correspondiente badge visual descriptivo."""
        estados_esperados = {
            STATUS_CLARIFY: "Necesito más datos",
            STATUS_NO_EVIDENCE: "Sin evidencia en la documentación",
            STATUS_OUT_OF_SCOPE: "Fuera de ámbito",
            STATUS_ERROR: "Error",
        }
        for estado, texto_badge in estados_esperados.items():
            with self.subTest(estado=estado):
                msg = Message(ROLE_BOT, "Texto de respuesta", status=estado)
                w = ChatMessage(msg)
                self.assertEqual(w.bubble.objectName(), "bubbleBot")
                self.assertEqual(w.bubble.property("status"), estado)

                # Comprobar que existe el badge con el texto esperado
                badges = [b for b in w.bubble.findChildren(None, "badge") if b.text() == texto_badge]
                self.assertEqual(len(badges), 1)
                self.assertEqual(badges[0].property("kind"), estado)

    def test_chat_message_renderizado_fuentes(self):
        """Si el mensaje contiene citas, se añade la sección de fuentes con sus tarjetas SourceCard."""
        fuentes = [
            Source("Manual_Taller", "4.2", 89, ["V1.1"], False, "c_89"),
            Source("Boletin_01", "Avisos", 2, ["V1.0"], True, "c_02"),
        ]
        msg = Message(ROLE_BOT, "Respuesta con citas", status=STATUS_OK, sources=fuentes)
        w = ChatMessage(msg)

        # Encabezado FUENTES presente
        titulos_fuentes = [lbl for lbl in w.bubble.findChildren(None, "sourcesTitle") if lbl.text() == "FUENTES"]
        self.assertEqual(len(titulos_fuentes), 1)

        # Se crearon dos tarjetas SourceCard
        cards = w.bubble.findChildren(SourceCard)
        self.assertEqual(len(cards), 2)

    def test_source_card_visualizacion_completa(self):
        """SourceCard muestra el documento y concatena sección, página y versiones."""
        s = Source("Manual_Transmision", "1.4", 42, ["V2.0", "V2.1"], False, "c_42")
        card = SourceCard(s)

        doc_lbl = card.findChild(None, "sourceDoc")
        self.assertIsNotNone(doc_lbl)
        self.assertEqual(doc_lbl.text(), "Manual_Transmision")

        meta_lbl = card.findChild(None, "sourceMeta")
        self.assertIsNotNone(meta_lbl)
        self.assertIn("sección 1.4", meta_lbl.text())
        self.assertIn("pág. 42", meta_lbl.text())
        self.assertIn("versiones V2.0, V2.1", meta_lbl.text())

    def test_source_card_marca_documento_obsoleto(self):
        """Si la fuente es obsoleta, muestra la etiqueta de documento sustituido."""
        s_vigente = Source("Manual_Vigente", obsoleto=False)
        self.assertIsNone(SourceCard(s_vigente).findChild(None, "sourceObsolete"))

        s_obsoleto = Source("Manual_Antiguo", obsoleto=True)
        card_obs = SourceCard(s_obsoleto)
        obs_lbl = card_obs.findChild(None, "sourceObsolete")
        self.assertIsNotNone(obs_lbl)
        self.assertIn("obsoleto", obs_lbl.text().lower())

    def test_chat_message_distincion_citas_vs_abstencion(self):
        """Distingue visualmente respuestas fundamentadas (con citas y valoración) de abstenciones/aclaraciones."""
        # 1. Respuesta fundamentada con citas y trace_id
        fuente = Source("Manual_Frenos", "3.1", 15, ["V1.0"], False, "c_15")
        msg_ok = Message(ROLE_BOT, "El par de apriete es 85 Nm.", status=STATUS_OK,
                         sources=[fuente], trace_id="trace-ok-1")
        w_ok = ChatMessage(msg_ok)
        self.assertIsNotNone(w_ok.btn_up)
        self.assertIsNotNone(w_ok.btn_down)
        self.assertEqual(len(w_ok.bubble.findChildren(SourceCard)), 1)
        self.assertEqual(len(w_ok.bubble.findChildren(None, "badge")), 0)

        # 2. Aclaración / Repregunta: sin citas ni botones de valorar
        msg_clarify = Message(ROLE_BOT, "¿De qué año es el modelo?", status=STATUS_CLARIFY, trace_id="trace-clarify")
        w_clarify = ChatMessage(msg_clarify)
        self.assertIsNone(w_clarify.btn_up)
        self.assertIsNone(w_clarify.btn_down)
        self.assertEqual(len(w_clarify.bubble.findChildren(SourceCard)), 0)
        badges_clarify = [b for b in w_clarify.bubble.findChildren(None, "badge") if b.text() == "Necesito más datos"]
        self.assertEqual(len(badges_clarify), 1)

        # 3. Sin evidencia: sin citas ni botones de valorar
        msg_no_evi = Message(ROLE_BOT, "No hay datos en los manuales.", status=STATUS_NO_EVIDENCE, trace_id="trace-noevi")
        w_no_evi = ChatMessage(msg_no_evi)
        self.assertIsNone(w_no_evi.btn_up)
        self.assertIsNone(w_no_evi.btn_down)
        self.assertEqual(len(w_no_evi.bubble.findChildren(SourceCard)), 0)
        badges_no_evi = [b for b in w_no_evi.bubble.findChildren(None, "badge") if b.text() == "Sin evidencia en la documentación"]
        self.assertEqual(len(badges_no_evi), 1)

        # 4. Fuera de ámbito: sin citas ni botones de valorar
        msg_out = Message(ROLE_BOT, "Solo respondo sobre mecánica.", status=STATUS_OUT_OF_SCOPE, trace_id="trace-out")
        w_out = ChatMessage(msg_out)
        self.assertIsNone(w_out.btn_up)
        self.assertIsNone(w_out.btn_down)
        self.assertEqual(len(w_out.bubble.findChildren(SourceCard)), 0)
        badges_out = [b for b in w_out.bubble.findChildren(None, "badge") if b.text() == "Fuera de ámbito"]
        self.assertEqual(len(badges_out), 1)

    def test_conversation_item_formato_fecha(self):
        """_fmt formatea como 'Hoy HH:MM' para fechas de hoy y 'DD/MM/AAAA' para fechas anteriores."""
        ahora = datetime.now()
        iso_hoy = ahora.isoformat()
        self.assertTrue(_fmt(iso_hoy).startswith("Hoy "))

        fecha_pasada = ahora - timedelta(days=5)
        iso_pasada = fecha_pasada.isoformat()
        self.assertEqual(_fmt(iso_pasada), fecha_pasada.strftime("%d/%m/%Y"))

        self.assertEqual(_fmt(""), "")
        self.assertEqual(_fmt("fecha_invalida"), "")

    def test_conversation_item_emite_acciones_para_chats_persistidos(self):
        conv = Conversation(id="server-chat", server_id="server-chat", title="Chat guardado")
        item = ConversationItem(conv)
        renames = []
        deletions = []
        item.rename_requested.connect(renames.append)
        item.delete_requested.connect(deletions.append)

        item.btn_rename.click()
        item.btn_delete.click()

        self.assertEqual(renames, ["server-chat"])
        self.assertEqual(deletions, ["server-chat"])

        local_item = ConversationItem(Conversation(), editable=False)
        self.assertTrue(local_item.btn_rename.isHidden())
        self.assertTrue(local_item.btn_delete.isHidden())


# ==============================================================================
# 4. PRUEBAS DEL COORDINADOR DE APLICACIÓN (App en main.py)
# ==============================================================================
class TestAppFlow(unittest.TestCase):
    """Comprueba el ciclo de vida login -> chat -> logout -> login en Frontend/main.py."""

    def setUp(self):
        self._sleep_patcher = patch("time.sleep", return_value=None)
        self._sleep_patcher.start()
        session.clear()

        import importlib.util
        frontend_main_path = FRONTEND_DIR / "main.py"
        spec = importlib.util.spec_from_file_location("frontend_main", str(frontend_main_path))
        frontend_main = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(frontend_main)
        self.app_flow = frontend_main.App(QApplication([]))

    def tearDown(self):
        self._sleep_patcher.stop()
        session.clear()

    def test_app_inicio_muestra_login(self):
        """Al iniciar la aplicación, se muestra la ventana de inicio de sesión."""
        self.app_flow.start()
        self.assertTrue(self.app_flow.login._visible)
        self.assertTrue(self.app_flow.login._maximizada)
        self.assertIsNone(self.app_flow.chat)

    def test_app_flujo_login_a_chat_y_logout(self):
        """Al autenticarse se crea MainWindow y se guarda la sesión; al cerrar sesión se restaura el login."""
        # 1. Login exitoso
        auth_res = auth.AuthResult(ok=True, user="mecanico_jefe", token="jwt-tok-123", user_id="u-42")
        self.app_flow._on_login(auth_res)

        # Sesión establecida en memoria
        self.assertEqual(session.user, "mecanico_jefe")
        self.assertEqual(session.token, "jwt-tok-123")
        self.assertEqual(session.user_id, "u-42")

        # Ventana de chat activa y login oculto
        self.assertIsNotNone(self.app_flow.chat)
        self.assertEqual(self.app_flow.chat.username, "mecanico_jefe")
        self.assertTrue(self.app_flow.chat._visible)
        self.assertTrue(self.app_flow.chat._maximizada)
        self.assertFalse(self.app_flow.login._visible)

        # 2. Cierre de sesión (logout)
        self.app_flow._on_logout()

        # Sesión vaciada
        self.assertIsNone(session.user)
        self.assertIsNone(session.token)
        self.assertEqual(session.user_id, "")

        # Chat destruido y login de nuevo visible
        self.assertIsNone(self.app_flow.chat)
        self.assertTrue(self.app_flow.login._visible)


if __name__ == "__main__":
    unittest.main()
