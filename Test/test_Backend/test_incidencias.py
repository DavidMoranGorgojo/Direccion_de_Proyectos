"""Incidencias: escalado de una conversación a un especialista e histórico (/incidencias).

Las pruebas con base de datos necesitan un PostgreSQL de pruebas vacío con pgvector en ARSOFT_TEST_DATABASE_URL
(cada prueba recrea los esquemas con Backend/db/init/01_conocimiento.sql). Sin él se omiten.
"""

import itertools
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from Backend.api.app import limite_consultas, sesiones
from Backend.api.app.links import connect
from Backend.api.app.main import app

RAIZ = Path(__file__).resolve().parents[2]
SQL = (RAIZ / "Backend" / "db" / "init" / "01_conocimiento.sql").read_text(encoding="utf-8")
TOKEN_SERVICIO = "arsoft-test"
DB = os.getenv("ARSOFT_TEST_DATABASE_URL")
NO_ENCONTRADA = {"codigo_error": "incidencia_no_encontrada", "mensaje": "La incidencia no existe."}


class SinBaseDeDatos(unittest.TestCase):
    def test_todas_las_rutas_exigen_sesion(self):
        with TestClient(app) as client:
            for r in (client.post("/incidencias", json={"conversacion_id": "c"}),
                      client.get("/incidencias"),
                      client.get("/incidencias/referencias"),
                      client.get("/incidencias/1"),
                      client.patch("/incidencias/1", json={"estado": "en_curso"})):
                self.assertEqual(r.status_code, 401, str(r.request.url))
                self.assertEqual(r.json()["codigo_error"], "sesion_caducada")


@unittest.skipUnless(DB, "Requiere un PostgreSQL de pruebas (ARSOFT_TEST_DATABASE_URL)")
class ConBaseDeDatos(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DATABASE_URL": DB, "ARSOFT_SERVICE_TOKEN": TOKEN_SERVICIO,
                                           "AGENTES_URL": "http://agentes.test"})
        self.env.start()
        with connect() as conn:
            conn.execute("DROP SCHEMA IF EXISTS aplicacion CASCADE")
            conn.execute("DROP SCHEMA IF EXISTS conocimiento CASCADE")
            conn.execute(SQL)
            from Backend.api.app.usuarios_prueba import crear_usuarios_prueba
            crear_usuarios_prueba(conn)
        sesiones._fallos.clear()
        limite_consultas.reiniciar()
        self.contador = itertools.count(1)
        self.client = TestClient(app)
        self.client.__enter__()
        app.state.agents_client = httpx.AsyncClient(transport=httpx.MockTransport(self._agentes))

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.env.stop()

    def _agentes(self, request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(204)
        pregunta = json.loads(request.content)["pregunta"]
        trace = f"t-{next(self.contador)}"
        if "sin datos" in pregunta:
            return httpx.Response(200, json={"trace_id": trace, "estado": "sin_evidencia",
                                             "texto": "No hay evidencia suficiente.", "fuentes": [],
                                             "codigo_error": ""})
        if "falla" in pregunta:
            return httpx.Response(500)
        return httpx.Response(200, json={
            "trace_id": trace, "estado": "respuesta", "texto": "Purga el circuito.", "codigo_error": "",
            "fuentes": [{"chunk_id": "c45", "documento": "HTM240-PRC-003", "seccion": "2.1", "pagina": 2,
                         "versiones": ["V1.0"], "obsoleto": False}]})

    # ------------------------------------------------------------ ayudas
    def login(self, usuario="usuario1", contrasena="usuario123"):
        r = self.client.post("/auth/login", json={"usuario": usuario, "contrasena": contrasena})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def admin(self):
        return self.login("admin", "admin123")

    def preguntar(self, h, pregunta="¿Cómo purgo el circuito?", cid=""):
        r = self.client.post("/consulta", json={"conversacion_id": cid, "pregunta": pregunta}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["conversacion_id"]

    def escalar(self, h, cid, **extra):
        return self.client.post("/incidencias", json={"conversacion_id": cid, **extra}, headers=h)

    def cambiar(self, h, iid, **datos):
        return self.client.patch(f"/incidencias/{iid}", json=datos, headers=h)

    def lista(self, h, **params):
        r = self.client.get("/incidencias", params=params, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ------------------------------------------------------------ escalado
    def test_escalar_copia_la_conversacion_y_resume(self):
        h = self.login()
        cid = self.preguntar(h)
        self.preguntar(h, "y sin datos de la bomba", cid)
        r = self.escalar(h, cid, comentario="  Ya he revisado el nivel.  ")
        self.assertEqual(r.status_code, 201, r.text)
        i = r.json()
        self.assertEqual((i["estado"], i["conversacion_id"], i["usuario"]), ("abierta", cid, "usuario1"))
        self.assertEqual((i["causa"], i["solucion"], i["resuelta_por"], i["resuelta_en"]), ("", "", "", ""))
        self.assertEqual([m["role"] for m in i["conversacion"]], ["user", "assistant", "user", "assistant"])
        self.assertEqual(i["conversacion"][1]["fuentes"][0]["documento"], "HTM240-PRC-003")
        for trozo in ("¿Cómo purgo el circuito?", "y sin datos de la bomba", "sin evidencia",
                      "HTM240-PRC-003", "Ya he revisado el nivel."):
            self.assertIn(trozo, i["resumen"])
        self.assertTrue(i["creada_en"].endswith("Z"))

    def test_se_puede_escalar_un_error(self):
        h = self.login()
        cid = self.preguntar(h, "esto falla")
        r = self.escalar(h, cid)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIn("error", r.json()["resumen"])
        self.assertEqual(r.json()["conversacion"][-1]["codigo_error"], "servicio_no_disponible")

    def test_escalar_dos_veces_no_duplica_y_actualiza_la_conversacion(self):
        h = self.login()
        cid = self.preguntar(h)
        primera = self.escalar(h, cid, comentario="Primera nota").json()
        self.preguntar(h, "sin datos otra cosa", cid)
        r = self.escalar(h, cid, comentario="Segunda nota")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["id"], primera["id"])
        self.assertEqual(len(r.json()["conversacion"]), 4)
        self.assertIn("Primera nota", r.json()["resumen"])
        self.assertIn("Segunda nota", r.json()["resumen"])
        self.assertEqual(self.lista(h)["total"], 1)

    def test_tras_resolver_se_puede_escalar_de_nuevo(self):
        h = self.login()
        cid = self.preguntar(h)
        iid = self.escalar(h, cid).json()["id"]
        self.assertEqual(self.cambiar(h, iid, estado="resuelta", causa="Aire", solucion="Purga").status_code, 200)
        r = self.escalar(h, cid)
        self.assertEqual(r.status_code, 201)
        self.assertNotEqual(r.json()["id"], iid)

    def test_no_se_escala_un_chat_ajeno_ni_inexistente(self):
        cid = self.preguntar(self.login())
        h2 = self.login("usuario2")
        for objetivo in (cid, "no-existe"):
            r = self.escalar(h2, objetivo)
            self.assertEqual(r.status_code, 404)
            self.assertEqual(r.json()["codigo_error"], "conversacion_no_encontrada")
        self.assertEqual(self.lista(self.admin())["total"], 0)

    def test_entrada_invalida(self):
        h = self.login()
        cid = self.preguntar(h)
        for cuerpo in ({}, {"conversacion_id": ""}, {"conversacion_id": cid, "comentario": "x" * 2001}):
            r = self.client.post("/incidencias", json=cuerpo, headers=h)
            self.assertEqual(r.status_code, 422, cuerpo)
            self.assertEqual(r.json()["codigo_error"], "entrada_invalida")

    def test_la_incidencia_sobrevive_al_borrado_del_chat(self):
        h = self.login()
        cid = self.preguntar(h)
        iid = self.escalar(h, cid).json()["id"]
        self.assertEqual(self.client.delete(f"/chats/{cid}", headers=h).status_code, 204)
        r = self.client.get(f"/incidencias/{iid}", headers=h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()["conversacion"]), 2)

    # ------------------------------------------------------------ visibilidad
    def test_cada_usuario_ve_las_suyas_y_admin_todas(self):
        h1, h2, adm = self.login(), self.login("usuario2"), self.admin()
        i1 = self.escalar(h1, self.preguntar(h1)).json()["id"]
        i2 = self.escalar(h2, self.preguntar(h2)).json()["id"]
        self.assertEqual([i["id"] for i in self.lista(h1)["incidencias"]], [i1])
        self.assertEqual([i["id"] for i in self.lista(h2)["incidencias"]], [i2])
        self.assertEqual({i["id"] for i in self.lista(adm)["incidencias"]}, {i1, i2})
        self.assertNotIn("conversacion", self.lista(adm)["incidencias"][0])  # la lista va sin la conversación
        for r in (self.client.get(f"/incidencias/{i2}", headers=h1), self.cambiar(h1, i2, estado="en_curso"),
                  self.client.get("/incidencias/9999", headers=h1)):
            self.assertEqual((r.status_code, r.json()), (404, NO_ENCONTRADA))
        self.assertEqual(self.client.get(f"/incidencias/{i2}", headers=adm).json()["estado"], "abierta")

    # ------------------------------------------------------------ estados
    def test_flujo_de_estados_y_cierre_con_causa_y_solucion(self):
        h, adm = self.login(), self.admin()
        iid = self.escalar(h, self.preguntar(h)).json()["id"]
        self.assertEqual(self.cambiar(adm, iid, estado="en_curso").json()["estado"], "en_curso")
        self.assertEqual(self.cambiar(adm, iid, estado="abierta").json()["estado"], "abierta")
        self.assertFalse(self.client.get(f"/incidencias/{iid}", headers=adm).json()["puede_resolver"])
        r = self.cambiar(adm, iid, estado="resuelta", causa="Aire", solucion="Purgar")
        self.assertEqual((r.status_code, r.json()["codigo_error"]), (403, "solo_autor"), r.text)
        self.assertTrue(self.client.get(f"/incidencias/{iid}", headers=h).json()["puede_resolver"])
        r = self.cambiar(h, iid, estado="resuelta", causa=" Aire en el circuito ", solucion="Purgar")
        self.assertEqual(r.status_code, 200, r.text)
        i = r.json()
        self.assertEqual((i["estado"], i["causa"], i["solucion"], i["resuelta_por"], i["usuario"]),
                         ("resuelta", "Aire en el circuito", "Purgar", "usuario1", "usuario1"))
        self.assertTrue(i["resuelta_en"].endswith("Z"))

    def test_si_se_borra_al_autor_la_cierra_el_admin(self):
        h, adm = self.login(), self.admin()
        iid = self.escalar(h, self.preguntar(h)).json()["id"]
        with connect() as conn:
            conn.execute("UPDATE aplicacion.incidencia SET usuario_id = NULL WHERE id = %s", (iid,))
        self.assertTrue(self.client.get(f"/incidencias/{iid}", headers=adm).json()["puede_resolver"])
        r = self.cambiar(adm, iid, estado="resuelta", causa="Aire", solucion="Purga")
        self.assertEqual((r.status_code, r.json()["resuelta_por"]), (200, "admin"), r.text)

    def test_no_se_cierra_sin_causa_y_solucion(self):
        h = self.login()
        iid = self.escalar(h, self.preguntar(h)).json()["id"]
        for datos in ({}, {"causa": "Aire"}, {"solucion": "Purga"}, {"causa": "  ", "solucion": "Purga"}):
            r = self.cambiar(h, iid, estado="resuelta", **datos)
            self.assertEqual((r.status_code, r.json()["codigo_error"]), (422, "faltan_causa_y_solucion"), datos)
        self.assertEqual(self.cambiar(h, iid, estado="cerrada").status_code, 422)
        self.assertEqual(self.client.get(f"/incidencias/{iid}", headers=h).json()["estado"], "abierta")

    def test_una_resuelta_ya_no_cambia(self):
        h = self.login()
        iid = self.escalar(h, self.preguntar(h)).json()["id"]
        self.cambiar(h, iid, estado="resuelta", causa="Aire", solucion="Purga")
        for datos in ({"estado": "abierta"}, {"estado": "resuelta", "causa": "Otra", "solucion": "Otra"}):
            r = self.cambiar(h, iid, **datos)
            self.assertEqual((r.status_code, r.json()["codigo_error"]), (409, "incidencia_resuelta"), datos)
        self.assertEqual(self.client.get(f"/incidencias/{iid}", headers=h).json()["causa"], "Aire")

    # ------------------------------------------------------------ histórico
    def test_busqueda_y_filtro_por_estado(self):
        h = self.login()
        i1 = self.escalar(h, self.preguntar(h, "ruido en la bomba")).json()["id"]
        i2 = self.escalar(h, self.preguntar(h, "fuga en el radiador")).json()["id"]
        self.cambiar(h, i2, estado="resuelta", causa="Abrazadera floja en la válvula", solucion="Apretar al 100%")

        def ids(**params):
            return [i["id"] for i in self.lista(h, **params)["incidencias"]]

        self.assertEqual(ids(), [i2, i1])  # la más reciente primero
        self.assertEqual(ids(estado="abierta"), [i1])
        self.assertEqual(ids(estado="resuelta"), [i2])
        self.assertEqual(ids(estado="en_curso"), [])
        self.assertEqual(ids(q="BOMBA"), [i1])                    # en el resumen, sin mayúsculas
        self.assertEqual(ids(q="abrazadera"), [i2])               # en la causa
        self.assertEqual(ids(q="valvula"), [i2])                  # sin tildes también
        self.assertEqual(ids(q="Purga el circuito"), [i2, i1])    # en la conversación
        self.assertEqual(ids(q="radiador", estado="abierta"), [])
        self.assertEqual(ids(q="100%"), [i2])                     # % es texto, no comodín
        self.assertEqual(ids(q="%"), [i2])
        self.assertEqual(ids(q="_"), [])
        self.assertEqual(ids(q="role"), [])                       # no se busca en las claves del JSON
        pagina = self.lista(h, limit=1, offset=1)
        self.assertEqual((pagina["total"], [i["id"] for i in pagina["incidencias"]]), (2, [i1]))
        self.assertEqual(self.client.get("/incidencias", params={"estado": "x"}, headers=h).status_code, 422)

    # ------------------------------------------------------------ referencias del corpus
    def test_referencias_muestra_los_casos_del_indice_activo(self):
        h = self.login()
        self.assertEqual(self.client.get("/incidencias/referencias", headers=h).json(), {"casos": []})
        cero = "[" + ",".join(["0"] * 1024) + "]"
        with connect() as conn:
            for version, activo in (("v1", False), ("v2", True)):
                conn.execute("""INSERT INTO conocimiento.indice_version (version, modelo_embeddings, dimensiones,
                                activo) VALUES (%s, 'bge', 1024, %s)""", (version, activo))
            for codigo in ("HTM240-HIS-001", "HTM240-MNT-001"):
                conn.execute("""INSERT INTO conocimiento.documento (doc_id, codigo, tipo_documento, titulo,
                                version_documento, obsoleto, versiones_vehiculo)
                                VALUES (%s, %s, 'x', 'x', '1.0', false, '{}')""", (codigo + "@1.0", codigo))
            for version, codigo, chunk, orden, texto in (
                    ("v1", "HTM240-HIS-001", "viejo", 1, "caso viejo"),
                    ("v2", "HTM240-HIS-001", "h2", 2, "Caso 2: fuga"),
                    ("v2", "HTM240-HIS-001", "h1", 1, "Caso 1: ruido"),
                    ("v2", "HTM240-MNT-001", "m1", 1, "mantenimiento")):
                conn.execute("""INSERT INTO conocimiento.chunk (indice_version, chunk_id, doc_id, documento, texto,
                                seccion, pagina, orden_en_seccion, versiones, componente, tipo_documento, obsoleto,
                                version_documento, embedding)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, '{}', '', 'x', false, '1.0', %s)""",
                             (version, chunk, codigo + "@1.0", codigo, texto, "s", orden, orden, cero))
        r = self.client.get("/incidencias/referencias", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([c["texto"] for c in r.json()["casos"]], ["Caso 1: ruido", "Caso 2: fuga"])

    # ------------------------------------------------------------ esquema
    def test_el_sql_es_idempotente_y_conserva_las_incidencias(self):
        h = self.login()
        self.escalar(h, self.preguntar(h))
        with connect() as conn:
            conn.execute(SQL)
            conn.execute(SQL)
        self.assertEqual(self.lista(h)["total"], 1)

    def test_el_sql_anade_la_tabla_a_una_instalacion_existente(self):
        with connect() as conn:
            conn.execute("DROP TABLE aplicacion.incidencia")
            conn.execute(SQL)
        self.assertEqual(self.lista(self.login())["total"], 0)


if __name__ == "__main__":
    unittest.main()
