"""En una conversación, el redactor tiene que saber a qué se refiere «¿y eso cómo se arregla?»."""
import json
import unittest
from pathlib import Path

from Agents.agente1 import core
from Test.test_Agents.test_precision import Guion, APROBADO, ev

ID = "HTM240-DTC-001@1.0_a"
RAIZ = Path(__file__).resolve().parents[2]


class Seguimiento(unittest.TestCase):
    def redactar(self, pregunta, historial, borrador=f"Fallo del sensor CMP-18 [{ID}]."):
        guion = Guion([], [APROBADO])
        vistos = []
        guion.obj._consultar_llm = lambda m, *a, **k: vistos.append(m[-1]["content"]) or borrador
        guion.obj.historial = historial
        res = core.redactar_respuesta_con_verificacion(pregunta, [ev()], guion.obj)
        return res, vistos[0], guion

    def test_el_redactor_y_el_juez_ven_la_conversacion(self):
        historial = [{"role": "user", "content": "Tengo el HTM-0142 en un V1.1"},
                     {"role": "assistant", "content": "Indica precalentamiento no completado."}]
        _, redactor, guion = self.redactar("¿Qué compruebo primero?", historial)
        for visto in (redactor, guion.al_juez[0][1]):
            self.assertIn("Tengo el HTM-0142 en un V1.1", visto)
            self.assertIn("¿Qué compruebo primero?", visto)

    def test_sin_conversacion_no_se_anade_nada(self):
        _, redactor, _ = self.redactar("¿Qué indica HTM-0142?", [])
        self.assertNotIn("CONVERSACIÓN PREVIA", redactor)

    def test_se_puede_repetir_un_dato_que_el_tecnico_dio_antes(self):
        historial = [{"role": "user", "content": "El caudal es de 4 l/min"},
                     {"role": "assistant", "content": "Está bajo."}]
        res, _, _ = self.redactar("¿Qué hago?", historial, f"Con 4 l/min, es un fallo del sensor CMP-18 [{ID}].")
        self.assertEqual(res["estado"], "respuesta")

    def test_una_cifra_que_solo_dijo_el_asistente_no_cuenta_como_dato(self):
        historial = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "Son 90 bar."}]
        guion = Guion([], [APROBADO, APROBADO])
        guion.obj._consultar_llm = lambda *a, **k: f"El sensor CMP-18 trabaja a 90 bar [{ID}]."
        guion.obj.historial = historial
        res = core.redactar_respuesta_con_verificacion("¿Presión?", [ev()], guion.obj)
        self.assertEqual(res["estado"], "error_verificacion")

    def test_el_contexto_no_lleva_identificadores_de_citas_anteriores(self):
        historial = [{"role": "user", "content": "¿Rango?"},
                     {"role": "assistant", "content": f"3-5 A [{ID}, HTM240-BOL-002@1.0_b]."}]
        _, redactor, _ = self.redactar("¿Y en V2.0?", historial)
        self.assertIn("Asistente: 3-5 A.", redactor)


class ArranqueConSustituidos(unittest.TestCase):
    def test_la_ingesta_del_arranque_incluye_los_documentos_sustituidos(self):
        arranque = (RAIZ / "apptainer/start-all.sh").read_text(encoding="utf-8")
        self.assertIn('run-ingesta.sh" --cargar --incluir-sustituidos', arranque)
        self.assertIn("incluir-sustituidos-v1", arranque)


if __name__ == "__main__":
    unittest.main()
