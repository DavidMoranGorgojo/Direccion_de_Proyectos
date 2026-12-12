"""Qué frases del PDF se subrayan en el visor de fuentes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Frontend"))

try:
    import pymupdf
except ImportError:                     # dependencia de Frontend/requirements.txt
    pymupdf = None

if pymupdf:
    from services.resaltado import localizar, version_pdf

AVISO = "DOCUMENTACION SINTETICA: filtro circuito bateria cada 30.000 km o 24 meses."


def pdf():
    """Dos páginas: cabecera repetida, aviso, tres secciones y una tabla con filas parecidas."""
    doc = pymupdf.open()
    p = doc.new_page()

    def linea(y, texto, size=10, negrita=False, x=71, pagina=None):
        (pagina or p).insert_text((x, y), texto, fontsize=size, fontname="hebo" if negrita else "helv")

    linea(36, "ThermoDrive HTM-240 - Documentacion sintetica", 9)
    linea(60, AVISO, 10, True)
    linea(100, "HTM240-MNT-001 - Plan de mantenimiento", 14, True)
    linea(115, "Documento: HTM240-MNT-001 | Versión: 1.1 | Estado: Vigente", 10, True)
    linea(150, "1. Intervalos de inspección", 12, True)
    filas = [("Intervalo", "Elemento", "Acción"),
             ("Cada 30.000 km o 24 meses", "Bomba auxiliar de batería", "Verificación de caudal"),
             ("Cada 30.000 km o 24 meses", "Filtro circuito de batería", "Sustitución preventiva"),
             ("Cada 60.000 km o 48 meses", "Refrigerante", "Sustitución completa")]
    columnas = (71, 230, 400, 540)
    for i, fila in enumerate(filas):
        for x, celda in zip(columnas, fila):
            linea(176 + 20 * i, celda, 9, x=x + 3)
    for i in range(len(filas) + 1):
        p.draw_line((71, 163 + 20 * i), (540, 163 + 20 * i))
    for x in columnas:
        p.draw_line((x, 163), (x, 163 + 20 * len(filas)))
    linea(290, "2. Verificación de niveles de refrigerante con el", 12, True)
    linea(304, "motor detenido", 12, True)
    linea(325, "Se realiza siempre con el motor frío, siguiendo el procedimiento")
    linea(337, "HTM240-PRC-001. Un nivel bajo persistente debe investigarse antes de continuar.")
    q = doc.new_page()
    linea(73, "3. Comprobaciones eléctricas", 12, True, pagina=q)
    linea(95, "Incluyen la continuidad de las bombas auxiliares y el relé de alimentación.", pagina=q)
    linea(107, "Con el motor frío se revisa el conector CAN.", pagina=q)
    return doc


def pdf_celdas_partidas():
    """Tabla como las del corpus: celdas de dos líneas y sin líneas entre filas."""
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((71, 150), "1. Intervalos", fontsize=12, fontname="hebo")
    filas = [[("Intervalo",), ("Elemento",), ("Acción",)],
             [("Cada 10.000 km o 12", "meses"), ("Nivel de refrigerante",), ("Inspección visual",)],
             [("Cada 20.000 km o 24", "meses"), ("Presión del circuito", "motor"), ("Comprobación de", "presión")],
             [("Cada 30.000 km o 24", "meses"), ("Filtro circuito de", "batería"), ("Sustitución", "preventiva")]]
    y = 175
    for fila in filas:
        for x, celda in zip((71, 230, 400), fila):
            for n, texto in enumerate(celda):
                p.insert_text((x + 3, y + 12 * n), texto, fontsize=10)
        y += 12 * max(len(c) for c in fila)
    for limite in (162, 180, y - 6):
        p.draw_line((71, limite), (540, limite))
    for x in (71, 230, 400, 540):
        p.draw_line((x, 162), (x, y - 6))
    return doc


def textos(res):
    return [m.texto for m in res.marcas]


@unittest.skipUnless(pymupdf, "falta pymupdf")
class Resaltado(unittest.TestCase):
    def test_marca_la_frase_que_respalda_y_solo_en_la_seccion_citada(self):
        res = localizar(pdf(), "El nivel se comprueba siempre con el motor frío [1].", 1,
                        "2. Verificación de niveles de refrigerante con el motor detenido", 1)
        self.assertEqual(res.modo, "frases")
        self.assertEqual(len(res.marcas), 1, textos(res))
        self.assertIn("motor frío", textos(res)[0])
        self.assertNotIn("conector CAN", textos(res)[0])
        self.assertEqual(res.marcas[0].pagina, 0)
        self.assertTrue(res.marcas[0].rects)

    def test_en_una_tabla_elige_la_fila_correcta(self):
        res = localizar(pdf(), "El filtro del circuito de batería se sustituye cada 30.000 km o 24 meses [1].",
                        1, "1. Intervalos de inspección", 1)
        self.assertEqual(res.modo, "frases")
        self.assertEqual(len(res.marcas), 1, textos(res))
        self.assertIn("Filtro", textos(res)[0])

    def test_filas_de_varias_lineas_no_se_mezclan(self):
        res = localizar(pdf_celdas_partidas(), "La presión del circuito motor se comprueba cada 20.000 km "
                        "o 24 meses [1].", 1, "1. Intervalos", 1)
        self.assertEqual(res.modo, "frases")
        self.assertEqual(textos(res), ["Cada 20.000 km o 24 meses Presión del circuito motor "
                                       "Comprobación de presión"])
        self.assertEqual(len(res.marcas[0].rects), 6)

    def test_frase_larga_con_palabras_partidas_al_final_de_linea(self):
        doc = pymupdf.open()
        p = doc.new_page()
        for n, linea in enumerate((
                "La sustitución completa del refrigerante de los tres circuitos térmicos (CIR-01, CIR-",
                "02, CIR-03) mediante la herramienta de purgado y el electroven-",
                "tilador parado debe realizarse cada 80.000 km o 60 meses, lo que ocurra primero.",
                "El nivel se revisa con el motor frío.")):
            p.insert_text((71, 100 + 12 * n), linea, fontsize=10)
        res = localizar(doc, "Con el electroventilador parado, la versión antigua pedía sustituir el "
                        "refrigerante cada 80.000 km o 60 meses [1].", 1, "Documento completo", 1)
        self.assertEqual(res.modo, "frases", textos(res))
        self.assertEqual(len(res.marcas), 1)
        self.assertIn("electroventilador", textos(res)[0])
        self.assertIn("CIR-02", textos(res)[0])

    def test_cifras_distintas_no_se_subrayan(self):
        res = localizar(pdf(), "El filtro del circuito de batería se sustituye cada 15.000 km [1].",
                        1, "1. Intervalos de inspección", 1)
        self.assertFalse(any("30.000" in t for t in textos(res)) and res.modo == "frases", textos(res))

    def test_solo_cuentan_las_frases_que_citan_esa_fuente(self):
        texto = ("Se realiza siempre con el motor frío [2].\n"
                 "- Un nivel bajo persistente debe investigarse antes de continuar. [1]")
        res = localizar(pdf(), texto, 1,
                        "2. Verificación de niveles de refrigerante con el motor detenido", 1)
        self.assertEqual(len(res.marcas), 1, textos(res))
        self.assertIn("persistente", textos(res)[0])

    def test_sin_coincidencia_segura_se_marca_el_fragmento_citado(self):
        res = localizar(pdf(), "Conviene avisar al jefe de taller [1].", 1, "3. Comprobaciones eléctricas", 2)
        self.assertEqual(res.modo, "fragmento")
        self.assertEqual(res.pagina, 1)
        self.assertEqual({m.pagina for m in res.marcas}, {1})
        self.assertEqual(len(res.marcas), 2, textos(res))

    def test_sin_seccion_ni_coincidencia_solo_se_va_a_la_pagina(self):
        for seccion in ("Sección que no existe", "Documento completo"):
            res = localizar(pdf(), "Conviene avisar al jefe de taller [1].", 1, seccion, 2)
            self.assertEqual((res.modo, res.marcas, res.pagina), ("pagina", [], 1), seccion)

    def test_nunca_se_marca_la_cabecera_ni_el_aviso(self):
        res = localizar(pdf(), "Documentación sintética: filtro circuito batería cada 30.000 km o 24 meses [1].",
                        1, "Documento completo", 1)
        self.assertTrue(res.marcas)
        self.assertFalse(any("SINTETICA" in t.upper() for t in textos(res)), textos(res))

    def test_pagina_fuera_de_rango_se_ajusta(self):
        self.assertEqual(localizar(pdf(), "x", 1, "nada", 99).pagina, 1)

    def test_version_del_pdf(self):
        self.assertEqual(version_pdf(pdf()), "1.1")


if __name__ == "__main__":
    unittest.main()
