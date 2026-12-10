"""Criticidad de cada consulta: determinista, sin LLM y solo con datos documentados.

Fuentes: HTM240-DTC-001 v1.0, HTM240-ADV-001 v1.1 y HTM240-DIC-001. Ver docs/CRITICIDAD.md.
"""
import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
for path_dir in (str(ROOT_DIR / "Frontend"), str(ROOT_DIR)):
    if path_dir not in sys.path:
        sys.path.insert(0, path_dir)

from Test.test_Frontend import qt_test_harness  # noqa: E402

qt_test_harness.setup_qt_harness()

from components.chat_message import ChatMessage  # noqa: E402
from models.criticality import ALTA, BAJA, MEDIA, MUY_ALTA, DTC, clasificar, de_conversacion  # noqa: E402
from models.message import Message, ROLE_BOT, ROLE_USER  # noqa: E402
from models.response import STATUS_CLARIFY, STATUS_ERROR, STATUS_OUT_OF_SCOPE  # noqa: E402


def nivel(texto):
    c = clasificar(texto)
    return c and c.nivel


class CodigosDTC(unittest.TestCase):
    def test_catalogo_completo_sin_el_codigo_reservado(self):
        self.assertEqual(len(DTC), 35)                      # 36 del catálogo menos HTM-0090 (N/A)
        self.assertIsNone(nivel("¿Qué es HTM-0090?"))

    def test_severidad_y_riesgo_documentados(self):
        for codigo, esperado in (("HTM-0503", BAJA), ("HTM-0502", BAJA), ("HTM-0102", MEDIA),
                                 ("HTM-0208", MEDIA), ("HTM-0101", ALTA), ("HTM-0104", ALTA),
                                 ("HTM-0402", ALTA), ("HTM-0207", MUY_ALTA)):
            self.assertEqual(nivel(f"Tengo el código {codigo}"), esperado, codigo)

    def test_manda_el_mayor_entre_severidad_y_riesgo(self):
        self.assertEqual(nivel("HTM-0109"), MUY_ALTA)       # severidad Alta, riesgo Muy alto

    def test_multiples_testigos_remite_a_ADV(self):
        self.assertEqual(nivel("Sale el HTM-0405"), MUY_ALTA)

    def test_varios_codigos_manda_el_mas_critico(self):
        self.assertEqual(nivel("htm 0503 y HTM‑0207"), MUY_ALTA)

    def test_codigo_desconocido_no_se_clasifica(self):
        self.assertIsNone(nivel("Código HTM-0999"))
        self.assertIsNone(nivel("HTM-0503 y HTM-0999"))     # el desconocido podría ser peor
        self.assertEqual(nivel("HTM-0207 y HTM-0999"), MUY_ALTA)

    def test_codigo_escrito_sin_htm(self):
        self.assertEqual(nivel("Me sale el código 0207 en el cuadro"), MUY_ALTA)
        self.assertEqual(nivel("Tengo el HTM-0101 y tambien el codigo DTC 0207"), MUY_ALTA)
        self.assertIsNone(nivel("Código 0999"))
        self.assertIsNone(nivel("El código postal es 28040 y lleva 2000 km"))

    def test_hay_tres_testigos_es_muy_alta(self):
        self.assertEqual(nivel("Hay tres testigos de avería en el cuadro, ¿qué hago?"), MUY_ALTA)

    def test_el_nombre_del_sistema_no_es_un_codigo(self):
        self.assertIsNone(nivel("¿Cómo funciona el ThermoDrive HTM-240?"))

    def test_la_accion_y_el_motivo_citan_el_documento(self):
        c = clasificar("HTM-0101")
        self.assertIn("detener el vehículo en cuanto sea seguro", c.accion)
        self.assertIn("HTM240-DTC-001", c.motivo)
        self.assertIn("HTM-0101", c.motivo)


class Testigos(unittest.TestCase):
    def test_testigo_aislado(self):
        for texto, esperado in (("TES-03", MEDIA), ("TES-04", MEDIA), ("TES-05", MUY_ALTA),
                                ("TES-06", ALTA), ("TES-07", MEDIA), ("TES-08", ALTA),
                                ("TES-01 amarillo", MEDIA), ("TES-01 rojo parpadeando", MUY_ALTA),
                                ("TES-02 ámbar", MEDIA), ("TES-02 en rojo", ALTA)):
            self.assertEqual(nivel(f"Se ha encendido {texto}"), esperado, texto)

    def test_sin_color_no_se_inventa_el_nivel(self):
        for texto in ("Se ha encendido TES-01", "Tengo el testigo de temperatura de batería",
                      "TES-01 amarillo o rojo, ¿qué diferencia hay?", "TES-01 y TES-03"):
            self.assertIsNone(nivel(texto), texto)

    def test_nombres_de_los_testigos(self):
        self.assertEqual(nivel("Tengo el testigo rojo de temperatura del motor"), MUY_ALTA)
        self.assertEqual(nivel("La luz de temperatura de la batería de alta tensión en rojo"), ALTA)
        self.assertEqual(nivel("Se enciende el testigo de alta tensión"), MUY_ALTA)
        self.assertEqual(nivel("Sale el testigo de nivel de refrigerante bajo"), MEDIA)
        self.assertEqual(nivel("Tengo encendido el piloto de avería general"), MEDIA)

    def test_una_pareja_es_alta(self):
        self.assertEqual(nivel("Se han encendido TES-03 y TES-04"), ALTA)
        self.assertEqual(nivel("TES-01 amarillo y TES-07"), ALTA)
        self.assertEqual(nivel("Testigo de avería general y el de presión"), ALTA)

    def test_rojo_de_motor_o_alta_tension_en_combinacion_es_muy_alta(self):
        self.assertEqual(nivel("TES-01 rojo y TES-03"), MUY_ALTA)
        self.assertEqual(nivel("TES-05 junto con TES-07"), MUY_ALTA)

    def test_tres_o_mas_es_muy_alta(self):
        self.assertEqual(nivel("Tengo TES-03, TES-04 y TES-07"), MUY_ALTA)
        self.assertEqual(nivel("Se me han encendido tres testigos a la vez"), MUY_ALTA)

    def test_un_testigo_sin_identificar_impide_bajar_el_nivel(self):
        self.assertIsNone(nivel("Se me ha encendido el testigo de temperatura y el de nivel de refrigerante"))
        self.assertIsNone(nivel("Tengo TES-03 y otro testigo encendido"))
        self.assertEqual(nivel("Tengo TES-05 y otro testigo encendido"), MUY_ALTA)

    def test_tes01_sin_color_no_oculta_un_nivel_alto_documentado(self):
        c = clasificar("Códigos HTM-0105 y HTM-0101. Testigos: TES-01 (Temperatura de motor)")
        self.assertEqual(c.nivel, ALTA)
        self.assertIn("TES-01", c.accion)
        self.assertIn("rojo", c.accion)
        self.assertIsNone(nivel("HTM-0503 y el testigo TES-01 encendido"))   # nivel bajo: no se asegura nada

    def test_luz_roja_parpadeando_sin_identificar(self):
        self.assertEqual(nivel("Hay una luz roja parpadeando, ¿qué hago?"), MUY_ALTA)   # DIC-001

    def test_testigo_negado_no_cuenta(self):
        self.assertEqual(nivel("Tengo TES-03 encendido, no TES-05"), MEDIA)
        self.assertIsNone(nivel("Va todo bien, sin TES-05"))

    def test_comparar_testigos_no_es_una_combinacion(self):
        self.assertIsNone(nivel("¿Qué diferencia hay entre TES-03 y TES-04?"))

    def test_consultas_sin_datos(self):
        for texto in ("¿Cada cuánto se cambia el filtro?", "¿Qué presión tiene el circuito?",
                      "El calentador PTC es de alta tensión, ¿dónde está?", "Cambiar la luz de cruce", ""):
            self.assertIsNone(nivel(texto), texto)

    def test_preguntar_que_testigos_activa_un_codigo_no_oculta_el_nivel(self):
        self.assertEqual(nivel("¿Qué testigos activa el HTM-0101?"), ALTA)

    def test_accion_de_muy_alta(self):
        c = clasificar("TES-05")
        self.assertIn("Detener el vehículo", c.accion)
        self.assertIn("alta tensión", c.accion)
        self.assertIn("HTM240-ADV-001", c.motivo)


class Conversacion(unittest.TestCase):
    def test_se_usa_la_pregunta_y_no_la_respuesta(self):
        msgs = [Message(ROLE_USER, "¿Cada cuánto se revisa?"),
                Message(ROLE_BOT, "Si aparece TES-05 o HTM-0207, detén el vehículo.")]
        self.assertIsNone(de_conversacion(msgs, msgs[1]))

    def test_la_aclaracion_arrastra_la_pregunta_anterior(self):
        msgs = [Message(ROLE_USER, "Tengo el testigo de temperatura del motor encendido"),
                Message(ROLE_BOT, "¿De qué color?", STATUS_CLARIFY),
                Message(ROLE_USER, "Rojo"),
                Message(ROLE_BOT, "Detén el vehículo.")]
        self.assertEqual(de_conversacion(msgs, msgs[3]).nivel, MUY_ALTA)

    def test_una_pregunta_nueva_no_arrastra_la_anterior(self):
        msgs = [Message(ROLE_USER, "HTM-0207"), Message(ROLE_BOT, "..."),
                Message(ROLE_USER, "¿Y el filtro?"), Message(ROLE_BOT, "...")]
        self.assertIsNone(de_conversacion(msgs, msgs[3]))

    def test_con_error_se_mantiene_y_fuera_de_ambito_no(self):
        pregunta = Message(ROLE_USER, "TES-05")
        error = Message(ROLE_BOT, "No disponible", STATUS_ERROR)
        fuera = Message(ROLE_BOT, "Fuera de ámbito", STATUS_OUT_OF_SCOPE)
        self.assertEqual(de_conversacion([pregunta, error], error).nivel, MUY_ALTA)
        self.assertIsNone(de_conversacion([pregunta, fuera], fuera))
        self.assertIsNone(de_conversacion([pregunta], pregunta))


class Distintivo(unittest.TestCase):
    def test_la_burbuja_muestra_nivel_accion_y_origen(self):
        fila = ChatMessage(Message(ROLE_BOT, "Respuesta", STATUS_ERROR), criticidad=clasificar("TES-05"))
        self.assertIn("MUY ALTA", fila.criticality.title.text())
        self.assertIn("Detener el vehículo", fila.criticality.action.text())
        self.assertIn("HTM240-ADV-001", fila.criticality.reason.text())

    def test_sin_dato_no_hay_distintivo(self):
        self.assertIsNone(ChatMessage(Message(ROLE_BOT, "Respuesta", STATUS_ERROR)).criticality)

    def test_la_ventana_principal_pinta_el_distintivo(self):
        from views.main_window import MainWindow
        from models.conversation import Conversation
        pregunta, respuesta = Message(ROLE_USER, "TES-05"), Message(ROLE_BOT, "x", STATUS_ERROR)
        ventana = MainWindow("demo")
        ventana.current = Conversation(messages=[pregunta, respuesta])
        self.assertIsNotNone(ventana._add_bubble(respuesta).criticality)


if __name__ == "__main__":
    unittest.main()
