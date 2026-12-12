"""Modo guiado de procedimientos: reglas del parte, cliente del Backend e interfaz.

Las pruebas de interfaz necesitan Qt real; si otro módulo ha puesto el shim de PySide6 en este
proceso, se relanzan en uno aparte (como test_sesion_caducada_ui.py).
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "Frontend"))
QT_CON_SHIM = "PySide6.QtCore" in sys.modules and not hasattr(sys.modules["PySide6.QtCore"], "__file__")
if not QT_CON_SHIM:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from models import parte as modelo  # noqa: E402
from services import api, procedimientos  # noqa: E402

PROCEDIMIENTO = {
    "codigo": "HTM240-PRC-003", "titulo": "Verificación de la bomba auxiliar A", "version": "2.0",
    "fecha": "2025-09-15", "versiones_vehiculo": ["V1.1", "V2.0"], "indice": "v1",
    "secciones": {
        "Aplicabilidad": "V1.1 y V2.0.",
        "Perfil autorizado": "Técnico de mantenimiento nivel 2.",
        "Riesgos": "Riesgo eléctrico moderado.",
        "Equipos de protección individual": "Guantes dieléctricos.",
        "Herramientas necesarias": "Multímetro.",
        "Condiciones previas": "Vehículo en modo de mantenimiento.",
        "Valores esperados": "Caudal 8-14 l/min.",
        "Criterios de aceptación": "Caudal y corriente dentro de los rangos <indicados>.",
        "Acción si el resultado no es correcto": "Sustituir la bomba.",
        "Verificación final": "Repetir la medición.",
    },
    "pasos": [{"n": 1, "texto": "1. Verificar el modo de mantenimiento."},
              {"n": 2, "texto": "2. SI el caudal es < 8 l/min, ENTONCES medir la corriente."}],
    "boletines": [{"codigo": "HTM240-BOL-002", "versiones_vehiculo": ["V1.1", "V2.0"],
                   "texto": "HTM240-BOL-002\nLa corriente nominal es 3-6 A."}],
}
INICIO = datetime(2026, 12, 10, 9, 30)
FIN = datetime(2026, 12, 10, 10, 5)


def parte_nuevo(version="V2.0"):
    return modelo.Parte(PROCEDIMIENTO, "demo", version, INICIO)


class ReglasDelParte(unittest.TestCase):
    def test_no_se_puede_empezar_con_un_vehiculo_no_aplicable(self):
        with self.assertRaises(ValueError):
            parte_nuevo("V1.0")

    def test_conforme_exige_todos_los_pasos_y_los_criterios(self):
        p = parte_nuevo()
        p.pasos[0].estado = modelo.HECHO
        with self.assertRaises(ValueError):
            p.cerrar(modelo.CONFORME, True, "", FIN)
        p.pasos[1].estado = modelo.NO_APLICA
        with self.assertRaises(ValueError):
            p.cerrar(modelo.CONFORME, False, "", FIN)
        p.cerrar(modelo.CONFORME, True, "", FIN)
        self.assertEqual(p.resultado, modelo.CONFORME)

    def test_conforme_exige_algun_paso_hecho(self):
        p = parte_nuevo()
        for paso in p.pasos:
            paso.estado = modelo.NO_APLICA
        with self.assertRaises(ValueError):
            p.cerrar(modelo.CONFORME, True, "", FIN)

    def test_incompleto_y_no_conforme_admiten_pasos_pendientes(self):
        for resultado in (modelo.NO_CONFORME, modelo.INCOMPLETO):
            p = parte_nuevo()
            p.cerrar(resultado, False, "", FIN)
            self.assertEqual(p.resultado, resultado)
        with self.assertRaises(ValueError):
            parte_nuevo().cerrar("", False, "", FIN)

    def test_texto_del_parte(self):
        p = parte_nuevo()
        p.pasos[0].estado = modelo.HECHO
        p.pasos[0].medida = "11 l/min"
        p.pasos[1].observaciones = "sin acceso"
        p.cerrar(modelo.NO_CONFORME, False, "Pendiente de recambio", FIN)
        texto = p.texto()
        for esperado in ("10/12/2026 09:30", "10/12/2026 10:05", "demo", "V2.0", "HTM240-PRC-003",
                         "versión 2.0", "Índice de documentación: v1", "HTM240-BOL-002",
                         "La corriente nominal es 3-6 A.", "Riesgo eléctrico moderado.",
                         "[Hecho] 1. Verificar el modo de mantenimiento.", "Medida: 11 l/min",
                         "[Pendiente] 2. SI el caudal es < 8 l/min", "Observaciones: sin acceso",
                         "Caudal y corriente dentro de los rangos <indicados>.", "Resultado: No conforme",
                         "Criterios de aceptación cumplidos: No", "Pendiente de recambio",
                         "Sustituir la bomba.", "Repetir la medición."):
            self.assertIn(esperado, texto)

    def test_ficha_html_del_parte_sigue_la_guia_de_formato(self):
        p = parte_nuevo()
        p.pasos[0].estado, p.pasos[0].medida = modelo.HECHO, "<b>11</b> l/min"
        p.pasos[1].observaciones = "sin acceso"
        p.cerrar(modelo.NO_CONFORME, False, "Falta <recambio>", FIN)
        ficha = p.html()
        for esperado in ("PARTE DE INTERVENCIÓN", "HTM240-PRC-003", "10/12/2026 09:30", "demo", "V2.0",
                         "Índice de documentación", "Riesgo eléctrico moderado.", "HTM240-BOL-002",
                         "1. Verificar el modo de mantenimiento.", "Hecho", "Pendiente", "sin acceso",
                         "No conforme", "Firma del técnico", "Observaciones generales"):
            self.assertIn(esperado, ficha)
        for cabecera in ("Paso", "Estado", "Medida", "Observaciones"):
            self.assertIn(f">{cabecera}</th>", ficha)
        self.assertIn("Arial", ficha)
        # el texto del procedimiento y lo que escribe el técnico no se interpretan como HTML
        for peligro in ("<b>11</b>", "<recambio>", "<indicados>", "< 8 l/min"):
            self.assertNotIn(peligro, ficha)
        for escapado in ("&lt;b&gt;11&lt;/b&gt;", "Falta &lt;recambio&gt;", "&lt;indicados&gt;", "&lt; 8 l/min"):
            self.assertIn(escapado, ficha)
        # la guía prohíbe colores, fondos y rellenos
        for prohibido in ("bgcolor", "background"):
            self.assertNotIn(prohibido, ficha)
        self.assertNotRegex(ficha, r"(?<!border-)color:")

    def test_el_parte_incluye_objetivo_y_documentos_relacionados(self):
        pro = {**PROCEDIMIENTO, "secciones": {**PROCEDIMIENTO["secciones"], "Objetivo": "Comprobar la bomba.",
                                              "Documentos relacionados": "HTM240-PRC-004"}}
        texto = modelo.Parte(pro, "demo", "V2.0", INICIO).texto()
        self.assertIn("Comprobar la bomba.", texto)
        self.assertIn("HTM240-PRC-004", texto)

    def test_guardar_no_pisa_otro_parte(self):
        with tempfile.TemporaryDirectory() as carpeta:
            p = parte_nuevo()
            p.cerrar(modelo.INCOMPLETO, False, "", FIN)
            a = modelo.guardar(p, Path(carpeta) / "partes")
            b = modelo.guardar(p, Path(carpeta) / "partes")
            self.assertNotEqual(a, b)
            self.assertEqual(a.read_text(encoding="utf-8"), p.texto())
            self.assertIn("HTM240-PRC-003", a.name)


@patch.object(api, "is_mock", lambda: False)
class ClienteDelBackend(unittest.TestCase):
    def test_lista_y_detalle(self):
        lista = {"procedimientos": [{"codigo": "HTM240-PRC-003", "titulo": "t", "version": "2.0",
                                     "versiones_vehiculo": ["V2.0"]}]}
        with patch.object(api, "call", return_value=(200, lista)) as llamada:
            r = procedimientos.listar()
        llamada.assert_called_once_with("GET", "/procedimientos")
        self.assertTrue(r.ok)
        self.assertEqual(r.datos, lista["procedimientos"])
        with patch.object(api, "call", return_value=(200, PROCEDIMIENTO)) as llamada:
            r = procedimientos.obtener("HTM240-PRC-003")
        llamada.assert_called_once_with("GET", "/procedimientos/HTM240-PRC-003")
        self.assertEqual(r.datos, PROCEDIMIENTO)

    def test_errores(self):
        with patch.object(api, "call", return_value=(401, None)):
            self.assertTrue(procedimientos.listar().sesion_caducada)
        with patch.object(api, "call", return_value=(503, {"mensaje": "Procedimiento incompleto."})):
            r = procedimientos.obtener("HTM240-PRC-003")
        self.assertEqual((r.ok, r.error), (False, "Procedimiento incompleto."))
        with patch.object(api, "call", side_effect=api.ConnectionFailed("x")):
            self.assertFalse(procedimientos.listar().ok)

    def test_una_respuesta_sin_pasos_no_se_acepta(self):
        for cuerpo in (None, {}, {**PROCEDIMIENTO, "pasos": []}, {**PROCEDIMIENTO, "secciones": None}):
            with patch.object(api, "call", return_value=(200, cuerpo)):
                self.assertFalse(procedimientos.obtener("HTM240-PRC-003").ok, cuerpo)

    def test_modo_simulado_no_inventa_procedimientos(self):
        with patch.object(api, "is_mock", lambda: True), patch.object(api, "call") as llamada:
            r = procedimientos.listar()
        llamada.assert_not_called()
        self.assertFalse(r.ok)
        self.assertIn("modo simulado", r.error)


LISTA = procedimientos.Resultado(True, [{k: PROCEDIMIENTO[k] for k in
                                         ("codigo", "titulo", "version", "versiones_vehiculo")}])


@unittest.skipIf(QT_CON_SHIM, "Qt sustituido por el shim: se comprueba en un proceso aparte")
class Interfaz(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from views import procedure_window
        self.app = QApplication.instance() or QApplication([])
        self.vista, self.QMessageBox = procedure_window, QMessageBox
        temporal = tempfile.TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        self.carpeta = Path(temporal.name)
        for objetivo, nombre, valor in (
                (procedimientos, "listar", lambda: LISTA),
                (procedimientos, "obtener", lambda c: procedimientos.Resultado(True, PROCEDIMIENTO)),
                (procedimientos, "carpeta_partes", lambda: self.carpeta)):
            parche = patch.object(objetivo, nombre, valor)
            parche.start()
            self.addCleanup(parche.stop)
        self.win = procedure_window.ProcedureWindow("demo")
        self.addCleanup(self._cerrar)
        self._esperar()

    def _cerrar(self):
        self.win.parte = None
        self.win.close()

    def _esperar(self):
        if self.win._worker is not None:
            self.win._worker.wait(3000)
        for _ in range(3):
            self.app.processEvents()

    def _abrir(self):
        self.win.lista.itemActivated.emit(self.win.lista.item(0))
        self._esperar()

    def _empezar(self):
        self._abrir()
        self.win.vehiculo.setCurrentText("V2.0")
        self.win.confirmo.setChecked(True)
        self.win.btn_empezar.click()

    def _textos(self, widget):
        from PySide6.QtWidgets import QLabel
        return "\n".join(e.text() for e in widget.findChildren(QLabel))

    def test_antes_de_empezar_se_ve_todo_y_hay_que_confirmar(self):
        self.assertEqual(self.win.lista.count(), 1)
        self._abrir()
        texto = self._textos(self.win.pila.currentWidget())
        for esperado in ("Técnico de mantenimiento nivel 2.", "Riesgo eléctrico moderado.",
                         "Guantes dieléctricos.", "Multímetro.", "Vehículo en modo de mantenimiento.",
                         "La corriente nominal es 3-6 A."):
            self.assertIn(esperado, texto)
        self.assertFalse(self.win.btn_empezar.isEnabled())
        self.win.vehiculo.setCurrentText("V2.0")
        self.assertFalse(self.win.btn_empezar.isEnabled())
        self.win.confirmo.setChecked(True)
        self.assertTrue(self.win.btn_empezar.isEnabled())

    def test_vehiculo_no_aplicable_no_deja_empezar(self):
        self._abrir()
        self.win.vehiculo.setCurrentText("V1.0")
        self.win.confirmo.setChecked(True)
        self.assertFalse(self.win.btn_empezar.isEnabled())
        self.assertIn("no es aplicable", self.win.aviso_version.text())

    def test_pasos_literales_sin_interpretar_como_html(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        self._empezar()
        etiquetas = {e.text(): e for e in self.win.pila.currentWidget().findChildren(QLabel)}
        for paso in PROCEDIMIENTO["pasos"]:
            self.assertEqual(etiquetas[paso["texto"]].textFormat(), Qt.PlainText)

    def test_recorrido_completo_guarda_y_exporta(self):
        self._empezar()
        self.win.filas[0].estado.setCurrentText(modelo.HECHO)
        self.win.filas[0].medida.setText("11 l/min")
        self.win.resultado.setCurrentText(modelo.CONFORME)
        self.win.criterios.setChecked(True)
        with patch.object(self.QMessageBox, "warning") as aviso:
            self.win.btn_finalizar.click()          # queda un paso pendiente
        aviso.assert_called_once()
        self.assertEqual(list(self.carpeta.iterdir()), [])
        self.win.filas[1].estado.setCurrentText(modelo.NO_APLICA)
        self.win.filas[1].observaciones.setText("caudal correcto")
        self.win.observaciones.setPlainText("Todo bien")
        self.win.btn_finalizar.click()
        guardados = list(self.carpeta.iterdir())
        self.assertEqual(len(guardados), 1)
        texto = guardados[0].read_text(encoding="utf-8")
        for esperado in ("Medida: 11 l/min", "Observaciones: caudal correcto", "Todo bien",
                         "Resultado: Conforme"):
            self.assertIn(esperado, texto)
        self.assertEqual(self.win.vista_parte.toPlainText(), texto)

        self.win.exportar(str(self.carpeta / "informe.pdf"))
        self.assertTrue((self.carpeta / "informe.pdf").read_bytes().startswith(b"%PDF"))
        self.win.exportar(str(self.carpeta / "informe.txt"))
        self.assertEqual((self.carpeta / "informe.txt").read_text(encoding="utf-8"), texto)

    def test_exportar_donde_no_se_puede_avisa(self):
        self._empezar()
        self.win.resultado.setCurrentText(modelo.INCOMPLETO)
        self.win.btn_finalizar.click()
        for nombre in ("no/existe.pdf", "no/existe.txt"):
            with patch.object(self.QMessageBox, "warning") as aviso:
                self.win.exportar(str(self.carpeta / nombre))
            aviso.assert_called_once()

    def test_cerrar_a_medias_pregunta_y_guarda_incompleto(self):
        self._empezar()
        self.win.filas[0].estado.setCurrentText(modelo.HECHO)
        self.win.show()
        with patch.object(self.QMessageBox, "question", return_value=self.QMessageBox.No):
            self.win.close()
        self.assertTrue(self.win.isVisible())
        with patch.object(self.QMessageBox, "question", return_value=self.QMessageBox.Yes):
            self.win.reject()                       # tecla Esc
        self.assertFalse(self.win.isVisible())
        [guardado] = self.carpeta.iterdir()
        self.assertIn("Resultado: Incompleto", guardado.read_text(encoding="utf-8"))

    def test_si_el_parte_no_se_guardo_no_se_cierra_sin_preguntar(self):
        self._empezar()
        self.win.resultado.setCurrentText(modelo.INCOMPLETO)
        with patch.object(modelo, "guardar", side_effect=OSError("disco")), \
                patch.object(self.QMessageBox, "warning"):
            self.win.btn_finalizar.click()
        self.win.show()
        with patch.object(self.QMessageBox, "question", return_value=self.QMessageBox.No) as pregunta:
            self.win.close()
        pregunta.assert_called_once()
        self.assertTrue(self.win.isVisible())
        self.win.exportar(str(self.carpeta / "rescatado.txt"))
        with patch.object(self.QMessageBox, "question") as pregunta:
            self.win.close()
        pregunta.assert_not_called()

    def test_reabrir_mientras_carga_vuelve_a_mostrar_la_lista(self):
        self.win.lista.itemActivated.emit(self.win.lista.item(0))     # pide un procedimiento
        self.win.reiniciar()                                          # y se reabre antes de que llegue
        self._esperar()
        self._esperar()
        self.assertGreater(self.win.lista.count(), 0)
        self.assertIs(self.win.pila.currentIndex(), 0)

    def test_sesion_caducada_se_avisa(self):
        caducada = procedimientos.Resultado(False, error=api.SESSION_EXPIRED, sesion_caducada=True)
        senales = []
        self.win.sesion_caducada.connect(lambda: senales.append(True))
        with patch.object(self.QMessageBox, "information") as aviso:
            self.win._on_procedimiento(caducada)
        aviso.assert_called_once()
        self.assertEqual(senales, [True])


@unittest.skipIf(QT_CON_SHIM, "Qt sustituido por el shim: se comprueba en un proceso aparte")
class EntradaDesdeLaAplicacion(unittest.TestCase):
    def test_boton_en_la_barra_lateral_y_borrador_al_cerrar_sesion(self):
        from PySide6.QtWidgets import QApplication, QPushButton
        # Por ruta: en la raíz del repositorio hay otro main.py
        spec = importlib.util.spec_from_file_location("frontend_main", RAIZ / "Frontend" / "main.py")
        frontend_main = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(frontend_main)
        from services.auth import AuthResult
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as carpeta, \
                patch.object(api, "API_URL", ""), \
                patch.object(procedimientos, "carpeta_partes", lambda: Path(carpeta)):
            flujo = frontend_main.App(app)
            flujo._on_login(AuthResult(True, user="demo"))
            chat = flujo.chat
            chat._hist_worker and chat._hist_worker.wait(3000)
            app.processEvents()
            boton = chat.findChild(QPushButton, "btnGuiado")
            boton.click()
            ventana = chat._modo_guiado
            self.assertTrue(ventana.isVisible())
            boton.click()
            self.assertIs(chat._modo_guiado, ventana)   # no se abre dos veces
            ventana._worker.wait(3000)
            app.processEvents()
            ventana.parte = modelo.Parte(PROCEDIMIENTO, "demo", "V2.0", INICIO)
            chat.logged_out.emit()
            [guardado] = Path(carpeta).iterdir()
            self.assertIn("Resultado: Incompleto", guardado.read_text(encoding="utf-8"))
            self.assertFalse(ventana.isVisible())
            flujo.login.close()


@unittest.skipUnless(QT_CON_SHIM, "Qt real en este proceso: se ejecuta directamente")
class InterfazEnProcesoAparte(unittest.TestCase):
    def test_interfaz_con_qt_real(self):
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
        env["PYTHONPATH"] = os.pathsep.join(
            [str(RAIZ / "shared"), str(RAIZ), str(RAIZ / "Frontend"), env.get("PYTHONPATH", "")])
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(Path(__file__))],
                           cwd=RAIZ, env=env, capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stdout[-4000:] + r.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
