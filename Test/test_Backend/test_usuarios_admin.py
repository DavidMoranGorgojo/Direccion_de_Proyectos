"""Alta y baja de usuarios por el administrador (/usuarios). La baja desactiva: no se borra nada.

Las pruebas con base de datos usan las mismas ayudas y el mismo ARSOFT_TEST_DATABASE_URL que las incidencias.
"""

import unittest

from fastapi.testclient import TestClient

from Backend.api.app.main import app
from Test.test_Backend import test_incidencias as inc

NUEVO = {"nombre_usuario": "  Marta.G ", "nombre": " Marta García ", "contrasena": "clave-segura-1", "rol": "usuario"}


class SinBaseDeDatos(unittest.TestCase):
    def test_todas_las_rutas_exigen_sesion(self):
        with TestClient(app) as client:
            for r in (client.get("/usuarios"), client.post("/usuarios", json=NUEVO),
                      client.post("/usuarios/1/baja", json={})):
                self.assertEqual(r.status_code, 401, str(r.request.url))


@unittest.skipUnless(inc.DB, "Requiere un PostgreSQL de pruebas (ARSOFT_TEST_DATABASE_URL)")
class ConBaseDeDatos(unittest.TestCase):
    setUp = inc.ConBaseDeDatos.setUp
    tearDown = inc.ConBaseDeDatos.tearDown
    _agentes = inc.ConBaseDeDatos._agentes
    login = inc.ConBaseDeDatos.login
    admin = inc.ConBaseDeDatos.admin
    preguntar = inc.ConBaseDeDatos.preguntar
    escalar = inc.ConBaseDeDatos.escalar
    cambiar = inc.ConBaseDeDatos.cambiar
    lista = inc.ConBaseDeDatos.lista

    def usuarios(self):
        r = self.client.get("/usuarios", headers=self.admin())
        self.assertEqual(r.status_code, 200, r.text)
        return {u["nombre_usuario"]: u for u in r.json()["usuarios"]}

    def baja(self, nombre, reasignar_a=None, h=None):
        usuarios = self.usuarios()
        cuerpo = {"reasignar_a": usuarios[reasignar_a]["id"]} if reasignar_a else {}
        return self.client.post(f"/usuarios/{usuarios[nombre]['id']}/baja", json=cuerpo, headers=h or self.admin())

    def incidencia(self, usuario="usuario1"):
        h = self.login(usuario)
        r = self.escalar(h, self.preguntar(h))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def test_un_tecnico_no_puede_gestionar_usuarios(self):
        h = self.login()
        for r in (self.client.get("/usuarios", headers=h), self.client.post("/usuarios", json=NUEVO, headers=h),
                  self.client.post("/usuarios/1/baja", json={}, headers=h)):
            self.assertEqual(r.status_code, 403, r.text)

    def test_alta_normaliza_el_nombre_y_permite_entrar(self):
        r = self.client.post("/usuarios", json=NUEVO, headers=self.admin())
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()["nombre_usuario"], r.json()["nombre"], r.json()["activo"]),
                         ("marta.g", "Marta García", True))
        self.assertNotIn("password_hash", r.text)
        self.login("marta.g", "clave-segura-1")
        otra = self.client.post("/usuarios", json=NUEVO, headers=self.admin())
        self.assertEqual((otra.status_code, otra.json()["codigo_error"]), (409, "usuario_existente"))

    def test_alta_rechaza_datos_no_validos(self):
        for cambio in ({"contrasena": "corta"}, {"contrasena": "ñ" * 40}, {"nombre_usuario": "con espacio"},
                       {"nombre": "   "}, {"rol": "jefe"}):
            with self.subTest(cambio=cambio):
                r = self.client.post("/usuarios", json={**NUEVO, **cambio}, headers=self.admin())
                self.assertEqual(r.status_code, 422, r.text)

    def test_baja_sin_incidencias_desactiva_y_corta_la_sesion_abierta(self):
        h = self.login()
        r = self.baja("usuario1")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self.usuarios()["usuario1"]["activo"])
        self.assertEqual(self.client.get("/incidencias", headers=h).status_code, 403)
        self.assertEqual(self.client.post("/auth/login", json={"usuario": "usuario1",
                                                               "contrasena": "usuario123"}).status_code, 401)
        self.assertEqual(self.baja("usuario1").json()["codigo_error"], "usuario_ya_de_baja")

    def test_no_puede_darse_de_baja_a_si_mismo(self):
        r = self.baja("admin")
        self.assertEqual((r.status_code, r.json()["codigo_error"]), (409, "baja_propia"))

    def test_con_incidencias_pendientes_exige_un_responsable_activo(self):
        self.incidencia()
        self.assertEqual(self.usuarios()["usuario1"]["incidencias_pendientes"], 1)
        r = self.baja("usuario1")
        self.assertEqual((r.status_code, r.json()["codigo_error"]), (409, "falta_responsable"))
        for malo in ("inactivo", "usuario1"):
            r = self.baja("usuario1", reasignar_a=malo)
            self.assertEqual((r.status_code, r.json()["codigo_error"]), (422, "responsable_no_valido"), malo)
        self.assertTrue(self.usuarios()["usuario1"]["activo"])

    def test_la_incidencia_pasa_al_responsable_y_conserva_a_su_autor(self):
        iid = self.incidencia()
        self.assertEqual(self.baja("usuario1", reasignar_a="usuario2").status_code, 200)
        h2 = self.login("usuario2")
        self.assertEqual(self.lista(h2)["total"], 1)
        detalle = self.client.get(f"/incidencias/{iid}", headers=h2).json()
        self.assertEqual((detalle["usuario"], detalle["responsable"], detalle["puede_resolver"]),
                         ("usuario1 (usuario eliminado)", "usuario2", True))
        self.assertFalse(self.client.get(f"/incidencias/{iid}", headers=self.admin()).json()["puede_resolver"])
        r = self.cambiar(h2, iid, estado="resuelta", causa="Aire", solucion="Purgado")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["resuelta_por"], "usuario2")

    def test_las_traspasadas_se_vuelven_a_traspasar_y_las_resueltas_no(self):
        abierta, cerrada = self.incidencia(), self.incidencia()
        h = self.login()
        self.assertEqual(self.cambiar(h, cerrada, estado="resuelta", causa="a", solucion="b").status_code, 200)
        self.assertEqual(self.baja("usuario1", reasignar_a="usuario2").status_code, 200)
        self.assertEqual(self.usuarios()["usuario2"]["incidencias_pendientes"], 1)
        self.assertEqual(self.baja("usuario2", reasignar_a="admin").status_code, 200)
        a = self.client.get(f"/incidencias/{abierta}", headers=self.admin()).json()
        self.assertEqual((a["responsable"], a["puede_resolver"]), ("admin", True))
        c = self.client.get(f"/incidencias/{cerrada}", headers=self.admin()).json()
        self.assertEqual((c["responsable"], c["resuelta_por"]), ("", "usuario1 (usuario eliminado)"))


if __name__ == "__main__":
    unittest.main()
