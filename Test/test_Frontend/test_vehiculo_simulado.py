"""Vehículo simulado: rangos y códigos del corpus HTM-240, panel y envío del caso al chat."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR / "Frontend"))
sys.path.insert(1, str(ROOT_DIR))

from Test.test_Frontend import qt_test_harness  # noqa: E402

qt_test_harness.setup_qt_harness()

from models import vehicle_sim as sim  # noqa: E402
from views.main_window import MainWindow  # noqa: E402


def lectura(snapshot, key):
    return next(r for r in snapshot.readings if r.sensor.key == key)


def codigos(snapshot):
    return {c.code for c in snapshot.codes}


class RangosDocumentados(unittest.TestCase):
    def test_rangos_del_manual_general(self):
        s = sim.build("normal", "V1.1")
        esperados = {
            "motor_temp": (85, 98, "°C"), "motor_pressure": (1.0, 1.6, "bar"),
            "battery_temp": (15, 35, "°C"), "battery_flow": (8, 14, "l/min"),
            "inverter_temp": (20, 55, "°C"), "inverter_flow": (6, 10, "l/min"),
            "pump_b_current": (2, 5, "A"),
        }
        for key, (low, high, unit) in esperados.items():
            sensor = lectura(s, key).sensor
            self.assertEqual((sensor.low, sensor.high, sensor.unit), (low, high, unit), key)
            self.assertIn("HTM240-", sensor.source)

    def test_corriente_de_la_bomba_a_segun_version_prevalece_el_boletin(self):
        for version, high in (("V1.0", 5), ("V1.1", 6), ("V2.0", 6)):
            sensor = lectura(sim.build("normal", version), "pump_a_current").sensor
            self.assertEqual((sensor.low, sensor.high), (3, high), version)
            self.assertIn("HTM240-BOL-002", sensor.source)

    def test_la_misma_corriente_solo_esta_fuera_de_rango_en_v10(self):
        self.assertTrue(lectura(sim.build("pump_a_current", "V1.0"), "pump_a_current").out)
        self.assertFalse(lectura(sim.build("pump_a_current", "V1.1"), "pump_a_current").out)
        self.assertFalse(lectura(sim.build("pump_a_current", "V2.0"), "pump_a_current").out)

    def test_referencia_del_sensor_de_bateria_segun_version(self):
        self.assertIn("ST-B100", lectura(sim.build("normal", "V1.0"), "battery_temp").sensor.name)
        self.assertIn("ST-B200", lectura(sim.build("normal", "V2.0"), "battery_temp").sensor.name)


class Escenarios(unittest.TestCase):
    def test_el_normal_no_tiene_nada_fuera_de_rango(self):
        for version in sim.VERSIONS:
            s = sim.build("normal", version)
            self.assertFalse([r for r in s.readings if r.out], version)
            self.assertEqual((s.codes, s.telltales), ((), ()))

    def test_todas_las_averias_se_notan(self):
        self.assertGreaterEqual(len(sim.SCENARIOS), 5)
        for key, _ in sim.SCENARIOS:
            if key == "normal":
                continue
            s = sim.build(key, "V1.0")
            self.assertTrue([r for r in s.readings if r.out] or s.codes, key)

    def test_cada_codigo_cumple_su_condicion_de_activacion(self):
        def v(s, key):
            return lectura(s, key).value

        condiciones = {
            "HTM-0101": lambda s: v(s, "motor_temp") > 118,
            "HTM-0104": lambda s: lectura(s, "coolant_level").out,
            "HTM-0106": lambda s: v(s, "motor_pressure") < 0.6 and v(s, "motor_temp") > 80,
            "HTM-0201": lambda s: v(s, "battery_temp") > 52,
            "HTM-0202": lambda s: v(s, "battery_flow") < 2,
            "HTM-0203": lambda s: 2 <= v(s, "battery_flow") <= 6,
            "HTM-0301": lambda s: v(s, "inverter_temp") > 95,
            "HTM-0302": lambda s: v(s, "inverter_flow") == 0,
        }
        vistos = set()
        for version in sim.VERSIONS:
            for key, _ in sim.SCENARIOS:
                s = sim.build(key, version)
                for code, cumple in condiciones.items():
                    if code in codigos(s):
                        vistos.add(code)
                        self.assertTrue(cumple(s), f"{key} {version} {code}")
                if len(s.telltales) >= 3:
                    self.assertIn("HTM-0405", codigos(s))
        self.assertEqual(vistos, set(condiciones))

    def test_testigos_los_del_catalogo_dtc(self):
        s = sim.build("fan", "V1.1")
        self.assertEqual(codigos(s), {"HTM-0101", "HTM-0105"})
        self.assertEqual([t for t, _ in s.telltales], ["TES-01", "TES-06"])

    def test_htm_0142_cambia_de_significado_en_v20(self):
        v1, v2 = sim.build("htm0142", "V1.1"), sim.build("htm0142", "V2.0")
        self.assertIn("precalentamiento", v1.codes[0].title.lower())
        self.assertIn("CMP-18", v2.codes[0].title)
        self.assertIn("HTM240-BOL-003", v2.codes[0].source)
        self.assertTrue(lectura(v1, "battery_temp").out)
        self.assertTrue(lectura(v2, "battery_flow").out)

    def test_version_o_escenario_desconocidos(self):
        with self.assertRaises(ValueError):
            sim.build("normal", "V3.0")
        with self.assertRaises(ValueError):
            sim.build("no-existe", "V1.0")


class PreguntaAlChat(unittest.TestCase):
    def test_la_version_cabe_en_el_titulo_del_historial(self):
        # El título de la conversación son los primeros 40 caracteres de la pregunta.
        self.assertIn("V2.0", sim.compose_question(sim.build("fan", "V2.0"))[:20])

    def test_lleva_version_codigos_testigos_y_lecturas_fuera_de_rango(self):
        texto = sim.compose_question(sim.build("filter", "V1.1"))
        for parte in ("Simulación", "V1.1", "HTM-0203", "HTM-0201", "TES-02", "TES-06",
                      "4 l/min", "55 °C", "?"):
            self.assertIn(parte, texto)
        self.assertNotIn("inversor", texto.lower())

    def test_caso_sin_averias(self):
        texto = sim.compose_question(sim.build("normal", "V2.0"))
        self.assertIn("no hay códigos", texto.lower())
        self.assertIn("V2.0", texto)


class PanelEnLaVentana(unittest.TestCase):
    def setUp(self):
        sleep = patch("time.sleep", return_value=None)
        sleep.start()
        self.addCleanup(sleep.stop)
        self.window = MainWindow("tecnico")
        self.panel = self.window.vehicle_panel

    def test_oculto_hasta_pulsar_el_boton(self):
        self.assertTrue(self.panel.isHidden())
        self.panel.btn_toggle.click()
        self.assertFalse(self.panel.isHidden())
        self.panel.btn_toggle.click()
        self.assertTrue(self.panel.isHidden())

    def test_deja_claro_que_los_datos_son_simulados(self):
        self.assertIn("SIMULADOS", self.panel.banner.text())

    def test_muestra_rangos_y_marca_lo_que_esta_fuera(self):
        self.panel.set_version("V1.0")
        self.panel.set_scenario("pump_a_current")
        fila = self.panel.reading_labels["pump_a_current"].text()
        self.assertIn("3–5 A", fila)
        self.assertIn("FUERA DE RANGO", fila)
        self.assertNotIn("FUERA DE RANGO", self.panel.reading_labels["motor_temp"].text())
        self.panel.set_version("V1.1")
        fila = self.panel.reading_labels["pump_a_current"].text()
        self.assertIn("3–6 A", fila)
        self.assertNotIn("FUERA DE RANGO", fila)

    def test_los_botones_eligen_version_y_escenario(self):
        self.panel.version_buttons["V2.0"].click()
        self.panel.scenario_buttons["fan"].click()
        self.assertEqual((self.panel.snapshot.version, self.panel.snapshot.scenario), ("V2.0", "fan"))
        self.assertIn("HTM-0105", self.panel.codes_label.text())
        self.assertIn("TES-01", self.panel.telltales_label.text())
        self.assertTrue(self.panel.version_buttons["V2.0"].isChecked())
        self.assertFalse(self.panel.version_buttons["V1.1"].isChecked())
        self.panel.version_buttons["V2.0"].click()            # volver a pulsar no lo desmarca
        self.assertTrue(self.panel.version_buttons["V2.0"].isChecked())

    def test_enviar_el_caso_abre_un_chat_nuevo_y_conserva_el_borrador(self):
        self.window.prompt.setPlainText("pregunta previa")
        self.window.send()
        anterior = self.window.current
        self.window.prompt.setPlainText("borrador a medias")
        self.panel.set_scenario("filter")
        self.panel.btn_send_case.click()
        self.assertIsNot(self.window.current, anterior)
        self.assertEqual(self.window.current.messages[0].text,
                         sim.compose_question(self.panel.snapshot))
        self.assertEqual(self.window.prompt.toPlainText(), "borrador a medias")

    def test_con_una_consulta_en_curso_no_envia_y_avisa(self):
        antes = self.window.current
        mensajes = list(antes.messages)
        self.window.btn_send.setEnabled(False)
        self.panel.btn_send_case.click()
        self.assertIs(self.window.current, antes)
        self.assertEqual(antes.messages, mensajes)
        self.assertIn("Espera", self.panel.status_label.text())


if __name__ == "__main__":
    unittest.main()
