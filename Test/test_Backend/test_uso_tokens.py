"""Tokens por consulta: se guardan en el registro sin llegar al técnico y el panel los resume (/metricas)."""
import unittest

import httpx

from Backend.api.app.links import connect
from Backend.api.app.main import RespuestaAgentes
from Test.test_Backend import test_incidencias as inc

USO = {"rapido": {"entrada": 100, "salida": 10}, "potente": {"entrada": 300, "salida": 40}}
RESPUESTA = {"trace_id": "t-1", "estado": "respuesta", "texto": "Purga.", "codigo_error": "",
             "fuentes": [{"chunk_id": "c45", "documento": "HTM240-PRC-003", "seccion": "2.1", "pagina": 2,
                          "versiones": ["V1.0"], "obsoleto": False}]}


class Contrato(unittest.TestCase):
    def test_un_uso_mal_formado_se_ignora_y_no_tumba_la_respuesta(self):
        for malo in ({"rapido": {"entrada": -1, "salida": 2}}, "mucho", {"rapido": "x"}, []):
            with self.subTest(malo=malo):
                self.assertIsNone(RespuestaAgentes.model_validate({**RESPUESTA, "uso_llm": malo}).uso_llm)
        ok = RespuestaAgentes.model_validate({**RESPUESTA, "uso_llm": USO})
        self.assertEqual(ok.uso_llm["potente"], {"entrada": 300, "salida": 40})


@unittest.skipUnless(inc.DB, "Requiere un PostgreSQL de pruebas (ARSOFT_TEST_DATABASE_URL)")
class ConBaseDeDatos(unittest.TestCase):
    setUp = inc.ConBaseDeDatos.setUp
    tearDown = inc.ConBaseDeDatos.tearDown
    login = inc.ConBaseDeDatos.login
    admin = inc.ConBaseDeDatos.admin
    uso = USO

    def _agentes(self, request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(204)
        n = next(self.contador)
        return httpx.Response(200, json={**RESPUESTA, "trace_id": f"t-{n}",
                                         **({"uso_llm": self.uso} if self.uso else {})})

    def preguntar(self, h, pregunta="refrigerante"):
        return self.client.post("/consulta", json={"conversacion_id": "", "pregunta": pregunta}, headers=h)

    def registro(self):
        with connect() as conn:
            return conn.execute("""SELECT tokens_rapido_entrada AS re, tokens_rapido_salida AS rs,
                                          tokens_potente_entrada AS pe, tokens_potente_salida AS ps
                                   FROM aplicacion.registro_consulta ORDER BY id""").fetchall()

    def test_se_guarda_y_no_llega_al_tecnico(self):
        r = self.preguntar(self.login())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("uso_llm", r.json())
        self.assertEqual(self.registro(), [{"re": 100, "rs": 10, "pe": 300, "ps": 40}])

    def test_sin_dato_queda_sin_dato_y_no_en_cero(self):
        self.uso = None
        self.preguntar(self.login())
        self.assertEqual(self.registro(), [{"re": None, "rs": None, "pe": None, "ps": None}])

    def test_el_panel_resume_por_modelo_y_por_dia(self):
        h = self.login()
        for _ in range(2):
            self.preguntar(h)
        self.uso = None
        self.preguntar(h)                                   # sin dato: no cuenta
        with connect() as conn:
            conn.execute("UPDATE aplicacion.registro_consulta SET creado_en='2026-12-01T10:00:00Z' WHERE id=1")
            conn.execute("UPDATE aplicacion.registro_consulta SET creado_en='2026-12-02T10:00:00Z' WHERE id>1")
        r = self.client.get("/metricas", headers=self.admin())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tokens"], {
            "consultas_con_dato": 2,
            "rapido": {"entrada": 200, "salida": 20}, "potente": {"entrada": 600, "salida": 80},
            "por_dia": [{"fecha": "2026-12-01", "rapido_entrada": 100, "rapido_salida": 10,
                         "potente_entrada": 300, "potente_salida": 40},
                        {"fecha": "2026-12-02", "rapido_entrada": 100, "rapido_salida": 10,
                         "potente_entrada": 300, "potente_salida": 40}]})

    def test_sin_datos_el_resumen_viene_a_cero(self):
        t = self.client.get("/metricas", headers=self.admin()).json()["tokens"]
        self.assertEqual((t["consultas_con_dato"], t["rapido"], t["potente"], t["por_dia"]),
                         (0, {"entrada": 0, "salida": 0}, {"entrada": 0, "salida": 0}, []))


if __name__ == "__main__":
    unittest.main()
