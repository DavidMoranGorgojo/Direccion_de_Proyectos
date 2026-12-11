"""Modo guiado: GET /procedimientos y GET /procedimientos/{codigo}.

Las filas imitan lo que escribe la ingesta (ingesta/troceado.py): un procedimiento corto es un
único fragmento; uno largo son preparación, pasos (que repiten riesgos, EPI y condiciones) y cierre.
No se usa base de datos.
"""

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient

from Backend.api.app import procedimientos
from Backend.api.app.main import app
from Backend.api.app.sesiones import usuario_actual

TITULO = "HTM240-PRC-003 — Verificación de la bomba eléctrica auxiliar A (circuito de batería)"

PREVIAS = f"""{TITULO}
Código: HTM240-PRC-003 | Versión del procedimiento: 2.0 | Fecha: 2025-09-15 | Estado: Vigente
Objetivo
Comprobar el correcto funcionamiento de la bomba CMP-02.
Aplicabilidad
V1.1 y V2.0. Para V1.0 consultar la versión previa del procedimiento.
Perfil autorizado
Técnico de mantenimiento nivel 2.
Riesgos
Riesgo eléctrico moderado.
Equipos de protección individual
Guantes dieléctricos, gafas de protección.
Herramientas necesarias
Multímetro, HTM-SCAN.
Condiciones previas
Vehículo en modo de mantenimiento."""

PASOS = f"""{TITULO}
Riesgos
Riesgo eléctrico moderado.
Equipos de protección individual
Guantes dieléctricos, gafas de protección.
Condiciones previas
Vehículo en modo de mantenimiento.
Pasos
1. Verificar el modo de mantenimiento.
2. SI el caudal es 0 l/min, ENTONCES medir la corriente."""

PASOS_2 = f"""{TITULO}
Riesgos
Riesgo eléctrico moderado.
Equipos de protección individual
Guantes dieléctricos, gafas de protección.
Condiciones previas
Vehículo en modo de mantenimiento.
Pasos
Registrar si el rotor está bloqueado.
3. Registrar el caudal y la corriente."""

CIERRE = f"""{TITULO}
Valores esperados
Caudal 8-14 l/min, corriente 3-6 A a 12V (V1.1).
Criterios de aceptación
Caudal y corriente dentro de los rangos indicados.
Acción si el resultado no es correcto
Sustituir la bomba.
Verificación final
Repetir la medición.
Documentos relacionados
HTM240-PRC-011, HTM240-BOL-002"""


def fila(seccion, texto, orden=1, codigo="HTM240-PRC-003", version="2.0", boletines=("BOL-002",)):
    return {"documento": codigo, "version_documento": version, "versiones": ["V1.1", "V2.0"],
            "seccion": seccion, "orden_en_seccion": orden, "pagina": 1, "texto": texto,
            "afectado_por": list(boletines)}


FILAS = [
    fila("Valores esperados a Documentos relacionados", CIERRE),   # desordenadas a propósito
    fila("Pasos", PASOS_2, orden=2),
    fila("Objetivo a Condiciones previas", PREVIAS),
    fila("Pasos", PASOS, orden=1),
]


class Ensamblado(unittest.TestCase):
    def test_secciones_y_pasos_literales_aunque_este_troceado(self):
        p = procedimientos.ensamblar(FILAS)
        self.assertEqual(p["codigo"], "HTM240-PRC-003")
        self.assertEqual(p["version"], "2.0")
        self.assertEqual(p["titulo"], "Verificación de la bomba eléctrica auxiliar A (circuito de batería)")
        self.assertEqual(p["versiones_vehiculo"], ["V1.1", "V2.0"])
        self.assertEqual(p["secciones"]["Riesgos"], "Riesgo eléctrico moderado.")  # no se repite
        self.assertEqual(p["secciones"]["Condiciones previas"], "Vehículo en modo de mantenimiento.")
        self.assertEqual(p["secciones"]["Criterios de aceptación"],
                         "Caudal y corriente dentro de los rangos indicados.")
        self.assertEqual(p["pasos"], [
            {"n": 1, "texto": "1. Verificar el modo de mantenimiento."},
            {"n": 2, "texto": "2. SI el caudal es 0 l/min, ENTONCES medir la corriente. "
                              "Registrar si el rotor está bloqueado."},
            {"n": 3, "texto": "3. Registrar el caudal y la corriente."},
        ])

    def test_procedimiento_en_un_solo_fragmento(self):
        pasos = PASOS.split("\nPasos\n")[1] + "\n3. Registrar."
        entero = f"{PREVIAS}\nPasos\n{pasos}\n{CIERRE.split(chr(10), 1)[1]}"
        p = procedimientos.ensamblar([fila("Procedimiento completo", entero)])
        self.assertEqual([x["n"] for x in p["pasos"]], [1, 2, 3])
        self.assertEqual(p["secciones"]["Documentos relacionados"], "HTM240-PRC-011, HTM240-BOL-002")

    def test_si_falta_un_paso_o_una_seccion_de_seguridad_no_se_entrega_a_medias(self):
        sin_pasos_1 = [f for f in FILAS if not (f["seccion"] == "Pasos" and f["orden_en_seccion"] == 1)]
        sin_previas = [f for f in FILAS if f["seccion"] != "Objetivo a Condiciones previas"]
        sin_cierre = [f for f in FILAS if not f["seccion"].startswith("Valores")]
        for filas in (sin_pasos_1, sin_previas, sin_cierre, []):
            with self.assertRaises(procedimientos.ProcedimientoIncompleto):
                procedimientos.ensamblar(filas)

    def test_dos_pasos_fundidos_en_uno_es_un_error(self):
        """Si la ingesta parte una línea justo tras «3.», el paso 3 quedaría dentro del 2."""
        partido = PASOS + " Esperar. 3."
        filas = [f for f in FILAS if f["seccion"] != "Pasos"]
        with self.assertRaises(procedimientos.ProcedimientoIncompleto):
            procedimientos.ensamblar(filas + [fila("Pasos", partido), fila("Pasos", f"{TITULO}\nPasos\nRegistrar.", orden=2)])

    def test_una_referencia_a_un_apartado_no_es_otro_paso(self):
        cita = PASOS.replace("mantenimiento.\n2.", "mantenimiento según HTM240-MAN-001 > 2.\n2.")
        filas = [f for f in FILAS if f["seccion"] != "Pasos"]
        p = procedimientos.ensamblar(filas + [fila("Pasos", cita), fila("Pasos", PASOS_2, orden=2)])
        self.assertTrue(p["pasos"][0]["texto"].endswith("HTM240-MAN-001 > 2."))

    def test_dos_versiones_vigentes_a_la_vez_es_un_error(self):
        with self.assertRaises(procedimientos.ProcedimientoIncompleto):
            procedimientos.ensamblar(FILAS + [fila("Pasos", PASOS, version="1.0")])


class Conexion:
    """Responde a las consultas del router con las filas dadas y guarda el SQL ejecutado."""

    def __init__(self, filas, boletines=()):
        self.filas, self.boletines, self.sql = filas, list(boletines), []

    def execute(self, sql, params=()):
        self.sql.append((sql, params))
        if "indice_version WHERE activo" in sql:
            datos = [{"version": "v1"}]
        elif "tipo_documento='procedimiento'" in sql:
            datos = [f for f in self.filas if len(params) < 2 or f["documento"] == params[1]]
        elif "tipo_documento='boletin'" in sql:
            datos = [b for b in self.boletines if b["documento"] == params[1]]
        else:
            datos = []

        class Resultado:
            def fetchall(self):
                return datos

            def fetchone(self):
                return datos[0] if datos else None

        return Resultado()


class Rutas(unittest.TestCase):
    def setUp(self):
        boletin = {"documento": "HTM240-BOL-002", "versiones": ["V1.1", "V2.0"], "orden_en_seccion": 1,
                   "texto": "HTM240-BOL-002\nLa corriente nominal es 3-6 A."}
        self.conn = Conexion(FILAS, [boletin])

        @contextmanager
        def conectar():
            yield self.conn

        parche = patch.object(procedimientos, "connect", conectar)
        parche.start()
        self.addCleanup(parche.stop)
        app.dependency_overrides[usuario_actual] = lambda: {"id": 1, "nombre_usuario": "demo"}
        self.addCleanup(app.dependency_overrides.pop, usuario_actual, None)
        self.client = TestClient(app)

    def test_lista(self):
        r = self.client.get("/procedimientos")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["procedimientos"], [{
            "codigo": "HTM240-PRC-003", "version": "2.0", "versiones_vehiculo": ["V1.1", "V2.0"],
            "titulo": "Verificación de la bomba eléctrica auxiliar A (circuito de batería)"}])

    def test_detalle_con_boletin_que_le_afecta(self):
        r = self.client.get("/procedimientos/HTM240-PRC-003")
        self.assertEqual(r.status_code, 200)
        cuerpo = r.json()
        self.assertEqual(cuerpo["indice"], "v1")
        self.assertEqual(len(cuerpo["pasos"]), 3)
        self.assertEqual(cuerpo["boletines"], [{
            "codigo": "HTM240-BOL-002", "versiones_vehiculo": ["V1.1", "V2.0"],
            "texto": "HTM240-BOL-002\nLa corriente nominal es 3-6 A."}])

    def test_solo_se_consultan_documentos_vigentes(self):
        self.client.get("/procedimientos")
        self.client.get("/procedimientos/HTM240-PRC-003")
        de_chunks = [sql for sql, _ in self.conn.sql if "conocimiento.chunk" in sql]
        self.assertTrue(de_chunks)
        for sql in de_chunks:
            self.assertIn("NOT obsoleto", sql)
            self.assertIn("sustituido_por IS NULL", sql)

    def test_no_existe_404_y_codigo_raro_422(self):
        self.assertEqual(self.client.get("/procedimientos/HTM240-PRC-099").status_code, 404)
        self.assertEqual(self.client.get("/procedimientos/HTM240-BOL-002").status_code, 422)

    def test_incompleto_da_503_sin_texto_parcial(self):
        self.conn.filas = [f for f in FILAS if f["seccion"] == "Pasos"]
        r = self.client.get("/procedimientos/HTM240-PRC-003")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["codigo_error"], "procedimiento_incompleto")
        self.assertNotIn("pasos", r.json())

    def test_sin_sesion_401(self):
        app.dependency_overrides.pop(usuario_actual)
        self.assertEqual(self.client.get("/procedimientos").status_code, 401)
        self.assertEqual(self.client.get("/procedimientos/HTM240-PRC-003").status_code, 401)


if __name__ == "__main__":
    unittest.main()
