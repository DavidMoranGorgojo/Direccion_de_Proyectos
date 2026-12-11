"""GET /metricas: agregados del registro de consultas y de las valoraciones, solo para administradores.

Las pruebas con base de datos necesitan un PostgreSQL de pruebas vacío con pgvector en ARSOFT_TEST_DATABASE_URL
(cada prueba recrea los esquemas «aplicacion» y «conocimiento»). Sin él se omiten.
"""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from Backend.api.app import sesiones
from Backend.api.app.links import connect
from Backend.api.app.main import app

RAIZ = Path(__file__).resolve().parents[2]
SQL = (RAIZ / "Backend" / "db" / "init" / "01_conocimiento.sql").read_text(encoding="utf-8")
TOKEN_SERVICIO = "arsoft-test"
DB = os.getenv("ARSOFT_TEST_DATABASE_URL")


class SinBaseDeDatos(unittest.TestCase):
    def test_sin_sesion_da_401(self):
        with TestClient(app) as client:
            for ruta in ("/metricas", "/metricas?desde=no-es-fecha"):
                r = client.get(ruta)
                self.assertEqual((r.status_code, r.json()["codigo_error"]), (401, "sesion_caducada"), ruta)

    def test_el_token_de_servicio_no_es_una_sesion(self):
        with patch.dict(os.environ, {"ARSOFT_SERVICE_TOKEN": TOKEN_SERVICIO}), TestClient(app) as client:
            r = client.get("/metricas", headers={"Authorization": f"Bearer {TOKEN_SERVICIO}"})
        self.assertEqual(r.status_code, 401)


@unittest.skipUnless(DB, "Requiere un PostgreSQL de pruebas (ARSOFT_TEST_DATABASE_URL)")
class ConBaseDeDatos(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DATABASE_URL": DB, "ARSOFT_SERVICE_TOKEN": TOKEN_SERVICIO})
        self.env.start()
        os.environ.pop("ARSOFT_ZONA_HORARIA", None)  # patch.dict la restaura al parar
        with connect() as conn:
            conn.execute("DROP SCHEMA IF EXISTS aplicacion CASCADE")
            conn.execute("DROP SCHEMA IF EXISTS conocimiento CASCADE")
            conn.execute(SQL)
            from Backend.api.app.usuarios_prueba import crear_usuarios_prueba
            crear_usuarios_prueba(conn)
        sesiones._fallos.clear()
        self.client = TestClient(app)
        self.client.__enter__()
        self.admin = self.login("admin", "admin123")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env.stop()

    def login(self, usuario, contrasena):
        r = self.client.post("/auth/login", json={"usuario": usuario, "contrasena": contrasena})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    # ------------------------------------------------------------ datos de prueba
    def consulta(self, trace, estado="respuesta", fecha="2026-12-01T10:00:00Z", latencia=1000.0,
                 chunks=(), pregunta="refrigerante", usuario="usuario1", tipo="consulta", codigo=""):
        with connect() as conn:
            conn.execute("""
                INSERT INTO aplicacion.registro_consulta
                    (trace_id, usuario_id, tipo, pregunta, estado, codigo_error, num_fuentes, chunk_ids,
                     latencia_ms, creado_en)
                SELECT %s, id, %s, %s, %s, %s, %s, %s, %s, %s FROM aplicacion.usuario WHERE nombre_usuario=%s
            """, (trace, tipo, pregunta, estado, codigo, len(chunks), list(chunks), latencia, fecha, usuario))

    def valoracion(self, trace, util, usuario="usuario1"):
        with connect() as conn:
            conn.execute("""
                INSERT INTO aplicacion.valoracion (trace_id, usuario_id, util)
                SELECT %s, id, %s FROM aplicacion.usuario WHERE nombre_usuario=%s
            """, (trace, util, usuario))

    def indice(self, version, chunks, activo=False):
        """chunks = {chunk_id: (documento, version_documento)}"""
        vector = "[" + ",".join(["0"] * 1024) + "]"
        with connect() as conn:
            conn.execute("""INSERT INTO conocimiento.indice_version (version, modelo_embeddings, dimensiones, activo)
                            VALUES (%s, 'BAAI/bge-m3', 1024, %s)""", (version, activo))
            for chunk_id, (documento, v) in chunks.items():
                conn.execute("""INSERT INTO conocimiento.documento
                    (doc_id, codigo, tipo_documento, titulo, version_documento, obsoleto, versiones_vehiculo)
                    VALUES (%s, %s, 'MNT', 't', %s, false, '{V1.0}') ON CONFLICT DO NOTHING""",
                             (f"{documento}@{v}", documento, v))
                conn.execute("""INSERT INTO conocimiento.chunk
                    (indice_version, chunk_id, doc_id, documento, texto, seccion, pagina, orden_en_seccion,
                     versiones, componente, tipo_documento, obsoleto, version_documento, embedding)
                    VALUES (%s, %s, %s, %s, 'x', '1', 1, 1, '{V1.0}', 'c', 'MNT', false, %s, %s)""",
                             (version, chunk_id, f"{documento}@{v}", documento, v, vector))

    def metricas(self, query=""):
        r = self.client.get(f"/metricas{query}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ------------------------------------------------------------ pruebas
    def test_solo_admin(self):
        r = self.client.get("/metricas", headers=self.login("usuario1", "usuario123"))
        self.assertEqual((r.status_code, r.json()["codigo_error"]), (403, "acceso_denegado"))

    def test_sin_datos(self):
        m = self.metricas()
        self.assertEqual(m["total"], 0)
        self.assertEqual(m["por_estado"], {"respuesta": 0, "sin_evidencia": 0, "aclaracion": 0,
                                           "fuera_de_ambito": 0, "error": 0})
        self.assertEqual(m["latencia_ms"], {"mediana": None, "p95": None})
        self.assertEqual(m["valoraciones"], {"total": 0, "utiles": 0, "porcentaje_utiles": None})
        self.assertEqual((m["por_dia"], m["documentos"], m["sin_respuesta"]), ([], [], []))

    def test_recuento_por_estado_sin_las_busquedas_internas(self):
        for i, estado in enumerate(("respuesta", "respuesta", "sin_evidencia", "aclaracion",
                                    "fuera_de_ambito", "error")):
            self.consulta(f"t{i}", estado)
        self.consulta("v1", tipo="vectorial")
        self.consulta("l1", tipo="lexica")
        m = self.metricas()
        self.assertEqual(m["total"], 6)
        self.assertEqual(m["por_estado"], {"respuesta": 2, "sin_evidencia": 1, "aclaracion": 1,
                                           "fuera_de_ambito": 1, "error": 1})

    def test_latencia_mediana_y_p95_ignorando_las_vacias(self):
        for i in range(1, 21):
            self.consulta(f"t{i}", latencia=i * 100.0)
        self.consulta("sin-latencia", latencia=None)
        self.assertEqual(self.metricas()["latencia_ms"], {"mediana": 1050.0, "p95": 1905.0})

    def test_las_valoraciones_negativas_traen_pregunta_respuesta_y_motivo_sin_el_usuario(self):
        self.consulta("t0", pregunta="¿Par de apriete?")
        self.consulta("t1", pregunta="otra")
        self.valoracion("t1", True)
        with connect() as conn:
            conn.execute("""
                INSERT INTO aplicacion.valoracion (trace_id, usuario_id, util, motivo, respuesta, creado_en)
                SELECT 't0', id, false, 'incompleta', 'Aprieta.', '2026-12-01T11:00:00Z'
                FROM aplicacion.usuario WHERE nombre_usuario='usuario1'""")
        self.assertEqual(self.metricas()["negativas"], [
            {"creado_en": "2026-12-01T11:00:00Z", "pregunta": "¿Par de apriete?",
             "respuesta": "Aprieta.", "motivo": "incompleta"}])
        self.assertEqual(self.metricas("?desde=2026-12-02")["negativas"], [])

    def test_porcentaje_de_valoraciones_utiles(self):
        for i, util in enumerate((True, True, False)):
            self.consulta(f"t{i}")
            self.valoracion(f"t{i}", util)
        self.consulta("t0")  # trace_id repetido: la valoración cuenta una sola vez
        self.assertEqual(self.metricas()["valoraciones"],
                         {"total": 3, "utiles": 2, "porcentaje_utiles": 66.7})

    def test_filtro_de_fechas_con_ambos_dias_incluidos_en_hora_local(self):
        self.consulta("antes", fecha="2026-11-30T22:59:59Z")   # 30/11 23:59 en Madrid
        self.consulta("inicio", fecha="2026-11-30T23:00:00Z")  # 01/12 00:00
        self.consulta("fin", fecha="2026-12-02T22:59:59Z")     # 02/12 23:59
        self.consulta("despues", fecha="2026-12-02T23:00:00Z")
        self.valoracion("antes", False)
        self.valoracion("fin", True)
        m = self.metricas("?desde=2026-12-01&hasta=2026-12-02")
        self.assertEqual((m["total"], m["desde"], m["hasta"]), (2, "2026-12-01", "2026-12-02"))
        self.assertEqual(m["valoraciones"], {"total": 1, "utiles": 1, "porcentaje_utiles": 100.0})
        self.assertEqual([d["fecha"] for d in m["por_dia"]], ["2026-12-01", "2026-12-02"])
        self.assertEqual(self.metricas("?desde=2026-12-02")["total"], 2)
        self.assertEqual(self.metricas("?hasta=2026-11-30")["total"], 1)

    def test_zona_horaria_configurable(self):
        self.consulta("t", fecha="2026-11-30T23:30:00Z")
        with patch.dict(os.environ, {"ARSOFT_ZONA_HORARIA": "UTC"}):
            m = self.metricas()
        self.assertEqual((m["zona"], m["por_dia"][0]["fecha"]), ("UTC", "2026-11-30"))

    def test_evolucion_por_dia(self):
        self.consulta("a", fecha="2026-12-01T09:00:00Z")
        self.consulta("b", "sin_evidencia", fecha="2026-12-01T10:00:00Z")
        self.consulta("c", fecha="2026-12-03T09:00:00Z")
        self.assertEqual(self.metricas()["por_dia"], [
            {"fecha": "2026-12-01", "total": 2, "respondidas": 1},
            {"fecha": "2026-12-03", "total": 1, "respondidas": 1}])

    def test_documentos_mas_citados_cuentan_consultas_y_no_fragmentos(self):
        self.indice("v1", {"c1": ("HTM240-MNT-001", "1.1"), "c2": ("HTM240-MNT-001", "1.1"),
                           "c3": ("HTM240-PRC-003", "2.0"), "viejo": ("HTM240-BOL-005", "1.0")})
        self.indice("v2", {"c1": ("HTM240-MNT-001", "1.1"), "c3": ("HTM240-PRC-003", "2.0")}, activo=True)
        self.consulta("a", chunks=["c1", "c2", "c3"])  # dos fragmentos del mismo documento: una cita
        self.consulta("b", chunks=["c1"])
        self.consulta("c", chunks=["viejo", "no-existe"])  # solo en el índice anterior / en ninguno
        self.assertEqual(self.metricas()["documentos"], [
            {"documento": "HTM240-MNT-001", "version": "1.1", "citas": 2},
            {"documento": "HTM240-BOL-005", "version": "1.0", "citas": 1},
            {"documento": "HTM240-PRC-003", "version": "2.0", "citas": 1}])

    def test_preguntas_recientes_sin_respuesta(self):
        self.consulta("a", "respuesta", fecha="2026-12-05T10:00:00Z")
        self.consulta("b", "aclaracion", fecha="2026-12-05T10:00:00Z")
        self.consulta("c", "sin_evidencia", fecha="2026-12-01T10:00:00Z", pregunta="vieja")
        self.consulta("d", "fuera_de_ambito", fecha="2026-12-02T10:00:00Z", pregunta="tarta")
        self.consulta("e", "error", fecha="2026-12-03T10:00:00Z", pregunta="nueva", codigo="tiempo_agotado")
        sin = self.metricas()["sin_respuesta"]
        self.assertEqual([s["pregunta"] for s in sin], ["nueva", "tarta", "vieja"])
        self.assertEqual(sin[0], {"creado_en": "2026-12-03T10:00:00Z", "pregunta": "nueva", "estado": "error",
                                  "codigo_error": "tiempo_agotado"})  # sin identificar al usuario
        for i in range(25):
            self.consulta(f"x{i}", "sin_evidencia")
        self.assertEqual(len(self.metricas()["sin_respuesta"]), 20)

    def test_rango_o_fecha_invalidos_dan_422(self):
        for query in ("?desde=ayer", "?hasta=2026-13-01", "?desde=2026-12-02&hasta=2026-12-01"):
            r = self.client.get(f"/metricas{query}", headers=self.admin)
            self.assertEqual((r.status_code, r.json()["codigo_error"]), (422, "entrada_invalida"), query)


if __name__ == "__main__":
    unittest.main()
