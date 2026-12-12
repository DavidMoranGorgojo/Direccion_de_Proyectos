"""Localiza en el PDF las frases del fragmento citado que respaldan una respuesta.

No usa la base de datos: la sección de la fuente se busca en el propio PDF y sus frases (o filas
de tabla) se comparan por palabras con las frases de la respuesta que citan esa fuente. Si no hay
una coincidencia clara no se marca ninguna frase suelta: se devuelve el fragmento citado entero
y, si tampoco se puede delimitar, solo la página.
"""
from __future__ import annotations
import math
import re
import unicodedata
from dataclasses import dataclass, field

import pymupdf

TAM_ENCABEZADO = 11.5
_DOCUMENTO_ENTERO = ("documento completo", "procedimiento completo")
_VACIAS = frozenset("""a al algo ante antes aqui asi aun cada como con contra cual cuando de del desde
donde dos durante e el ella ellas ellos en entre era es esa ese eso esta estan este esto fue ha han
hasta hay la las le les lo los mas me mi muy no nos o para pero por porque que se segun ser si sin
sobre son su sus tambien te tiene tienen un una uno unos unas y ya debe deben puede pueden documento
fuente indica""".split())
_RE_TOKEN = re.compile(r"[a-z0-9]+(?:[.,\-][a-z0-9]+)*")
_RE_CITA = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_RE_INICIO = re.compile(r"^(?:[•▪–-]|\d+\.|[a-z]\))$")
_RE_CELDA = re.compile(r"^[A-ZÁÉÍÓÚÑ0-9¿“\"]")
_RE_DTC = re.compile(r"^HTM-\d{4}\s+[—–-]")
_RE_VERSION = re.compile(r"Versi[oó]n(?: del procedimiento)?:\s*(\d+\.\d+)")


@dataclass
class Marca:
    pagina: int                                 # desde 0
    rects: list[tuple[float, float, float, float]]
    texto: str


@dataclass
class Resaltado:
    modo: str                                   # "frases" | "fragmento" | "pagina"
    pagina: int                                 # página a la que ir si no hay marcas (desde 0)
    marcas: list[Marca] = field(default_factory=list)


@dataclass
class _Unidad:
    tipo: str                                   # "texto" | "fila" | "encabezado"
    palabras: list                              # (pagina, línea, x0, y0, x1, y1, texto)

    @property
    def texto(self) -> str:
        texto = " ".join(p[6] for p in self.palabras)
        texto = re.sub(r"(?<=[A-Z0-9])- (?=\d)", "-", texto)        # «CIR- 03»: el guion es del código
        return re.sub(r"(?<=[a-záéíóúñ])- (?=[a-záéíóúñ])", "", texto)   # palabra partida de línea

    @property
    def pagina(self) -> int:
        return self.palabras[0][0]

    def marca(self) -> Marca:
        """Un rectángulo por línea de la frase (los de su primera página)."""
        lineas: dict = {}
        for pag, linea, x0, y0, x1, y1, _ in self.palabras:
            a = lineas.get((pag, linea))
            lineas[(pag, linea)] = (x0, y0, x1, y1) if a is None else (
                min(a[0], x0), min(a[1], y0), max(a[2], x1), max(a[3], y1))
        return Marca(self.pagina, [r for (pag, _), r in lineas.items() if pag == self.pagina], self.texto)


def version_pdf(doc) -> str:
    if not doc.page_count:
        return ""
    m = _RE_VERSION.search(unicodedata.normalize("NFC", doc[0].get_text()))
    return m.group(1) if m else ""


# ------------------------------------------------------------------ texto del PDF
def _unidades(doc) -> list[_Unidad]:
    """Frases, filas de tabla y encabezados en orden de lectura (sin cabecera, aviso ni número)."""
    unidades: list[_Unidad] = []
    for num, pagina in enumerate(doc):
        alto = pagina.rect.height
        tp = pagina.get_textpage()
        palabras: dict = {}
        for x0, y0, x1, y1, texto, bloque, linea, _ in pagina.get_text("words", textpage=tp):
            palabras.setdefault((bloque, linea), []).append((num, (bloque, linea), x0, y0, x1, y1, texto))

        tablas = [(t.bbox, sorted(c[0] for c in t.rows[0].cells if c), [])
                  for t in pagina.find_tables().tables]
        en_texto: dict = {}
        for clave, ws in palabras.items():
            for w in ws:
                cx, cy = (w[2] + w[4]) / 2, (w[3] + w[5]) / 2
                dentro = next((t for (a, b, c, d), _, t in tablas if a <= cx <= c and b <= cy <= d), None)
                if dentro is None:
                    en_texto.setdefault(clave, []).append(w)
                else:
                    dentro.append(w)
        pendientes = sorted(((fila.palabras[0][3], fila) for _, columnas, ws in tablas if ws
                             for fila in _filas(ws, columnas)), key=lambda f: f[0])

        for bloque in pagina.get_text("dict", textpage=tp)["blocks"]:
            lineas = [(linea, en_texto[(bloque["number"], i)])
                      for i, linea in enumerate(bloque.get("lines", []))
                      if (bloque["number"], i) in en_texto]
            if not lineas:
                continue
            span = lineas[0][0]["spans"][0]
            primera = " ".join(w[6] for w in lineas[0][1])
            y = lineas[0][0]["bbox"][1]
            mayus = _normal(primera)
            if (span["size"] < 9.5 and primera.startswith("ThermoDrive")) or (
                    primera.isdigit() and y > 0.9 * alto) or (
                    mayus.startswith("documentaci") and "sint" in mayus):
                continue
            while pendientes and pendientes[0][0] <= y:
                unidades.append(pendientes.pop(0)[1])
            if span["flags"] & 16 and span["size"] >= TAM_ENCABEZADO:
                unidades.append(_Unidad("encabezado", [w for _, ws in lineas for w in ws]))
            else:
                _anadir_frases(unidades, lineas)
        unidades.extend(u for _, u in pendientes)
    return unidades


def _filas(palabras: list, columnas: list[float]) -> list[_Unidad]:
    """Filas de una tabla. Las líneas entre filas no siempre están dibujadas: como en la ingesta,
    una fila empieza cuando casi todas las columnas arrancan una celda (mayúscula, cifra…)."""
    def columna(w) -> int:
        return max((i for i, x in enumerate(columnas) if x <= w[2] + 1), default=0)

    bandas: list[list] = []                     # palabras a la misma altura
    for w in sorted(palabras, key=lambda w: (w[3], w[2])):
        if bandas and abs(w[3] - bandas[-1][0][3]) <= 2.5:
            bandas[-1].append(w)
        else:
            bandas.append([w])
    filas: list[list] = []
    for banda in bandas:
        primeras: dict = {}                     # primera palabra de cada columna en esta altura
        for w in sorted(banda, key=lambda w: w[2]):
            primeras.setdefault(columna(w), w)
        arrancan = sum(1 for w in primeras.values() if _RE_CELDA.match(w[6]))
        if not filas or arrancan >= max(2, len(columnas) - 1):
            filas.append([])
        filas[-1] += banda
    return [_Unidad("fila", sorted(f, key=lambda w: (columna(w), w[3], w[2]))) for f in filas]


def _anadir_frases(unidades: list[_Unidad], lineas: list) -> None:
    """Parte un bloque en frases (puntuación, viñetas, pasos numerados y códigos DTC)."""
    actual: list = []
    # Continuación de la frase del bloque o la página anterior (empieza en minúscula).
    if unidades and unidades[-1].tipo == "texto" and lineas[0][1][0][6][:1].islower() \
            and not unidades[-1].palabras[-1][6].endswith((".", "?", "!")):
        actual = unidades.pop().palabras

    def cerrar():
        nonlocal actual
        if actual:
            unidades.append(_Unidad("texto", actual))
        actual = []

    for _, ws in lineas:
        inicio = " ".join(w[6] for w in ws)
        if _RE_DTC.match(inicio):               # cada código de avería abre su propio fragmento
            cerrar()
            unidades.append(_Unidad("encabezado", list(ws)))
            continue
        if _RE_INICIO.match(ws[0][6]):
            cerrar()
        for w in ws:
            if actual and actual[-1][6].endswith((".", "?", "!")) and not _RE_INICIO.match(actual[-1][6]) \
                    and (w[6][:1].isupper() or w[6][:1] in "¿¡"):
                cerrar()
            actual.append(w)
    cerrar()


# ------------------------------------------------------------------ fragmento citado
def _compacto(texto: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _normal(texto))


def _fragmento(unidades: list[_Unidad], seccion: str, pagina: int) -> tuple[list[_Unidad], bool]:
    """(unidades de la sección citada, es_el_documento_entero). Lista vacía si no se encuentra."""
    if _normal(seccion).strip() in _DOCUMENTO_ENTERO:
        return unidades, True
    cabeceras = [i for i, u in enumerate(unidades) if u.tipo == "encabezado"]

    def buscar(nombre: str):
        clave = _compacto(nombre)
        hallados = [i for i in cabeceras if len(clave) >= 4 and (
            _compacto(unidades[i].texto) == clave
            or (len(clave) >= 12 and _compacto(unidades[i].texto).startswith(clave)))]
        return min(hallados, key=lambda i: abs(unidades[i].pagina - pagina), default=None)

    def fin(i: int) -> int:
        return next((j for j in cabeceras if j > i), len(unidades))

    ini = buscar(seccion)
    if ini is not None:
        # El primer encabezado es el título: su «sección» es la introducción del documento.
        return unidades[ini:fin(ini)], False
    partes = seccion.split(" a ")               # «Objetivo a Condiciones previas»
    for k in range(1, len(partes)):
        i, j = buscar(" a ".join(partes[:k])), buscar(" a ".join(partes[k:]))
        if i is not None and j is not None and i <= j:
            return unidades[i:fin(j)], False
    return [], False


# ------------------------------------------------------------------ comparación
def _normal(texto: str) -> str:
    texto = re.sub("[‐‑‒–—−]", "-", texto)
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower()) if not unicodedata.combining(c))


def _tokens(texto: str) -> set[str]:
    texto = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", _normal(texto))     # 30.000 = 30000
    salida = set()
    for t in _RE_TOKEN.findall(texto):
        if t in _VACIAS or (len(t) < 2 and not t.isdigit()):
            continue
        if t.isalpha():                           # raíz aproximada: sustituye/sustitución
            if len(t) > 3 and t.endswith("s"):
                t = t[:-1]
            t = t[:5]
        salida.add(t)
    return salida


def _cifras(tokens: set[str]) -> set[str]:
    """Valores sueltos (no los de códigos como CMP-24 o HTM240-PRC-011)."""
    return {t for t in tokens if t[0].isdigit()}


def frases_citadas(respuesta: str, numero: int) -> list[str]:
    """Frases de la respuesta que citan la fuente `numero`; sin ninguna cita, todas."""
    frases = []
    for linea in respuesta.splitlines():
        linea = re.sub(r"[*_`#>|]+", " ", linea).strip()
        linea = re.sub(r"\.\s*((?:\[[\d,\s]+\]\s*)+)", r" \1. ", linea)   # «Dato. [1]»
        frases += [f.strip() for f in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])", linea) if f.strip(" .-•")]
    citan = [f for f in frases
             if any(str(numero) in [n.strip() for n in c.split(",")] for c in _RE_CITA.findall(f))]
    if not citan and not _RE_CITA.search(respuesta):
        citan = frases
    return [_RE_CITA.sub(" ", f) for f in citan]


def _respaldo(frases: list[str], candidatas: list[_Unidad], todas: list[_Unidad]) -> list[_Unidad]:
    """Unidades candidatas que respaldan con claridad alguna de las frases."""
    docs = [(u, _tokens(u.texto)) for u in candidatas if u.tipo != "encabezado"]
    frecuencia: dict[str, int] = {}
    for u in todas:
        for t in _tokens(u.texto):
            frecuencia[t] = frecuencia.get(t, 0) + 1

    def peso(tokens: set[str]) -> float:          # las palabras raras en el documento pesan más
        return sum(math.log(1 + len(todas) / frecuencia.get(t, 1)) for t in tokens)

    vocabulario = set().union(*(d for _, d in docs)) if docs else set()
    elegidas: set[int] = set()
    for frase in frases:
        a = _tokens(frase)
        utiles = a & vocabulario
        posibles = []
        for i, (_, d) in enumerate(docs):
            comunes = a & d
            if len(comunes) < 3 and not (len(comunes) == 2 and len(d) <= 3):
                continue
            if _cifras(a) and _cifras(d) and not _cifras(a) & _cifras(d):
                continue                            # habla de otro valor
            precision, cobertura = peso(comunes) / peso(d), peso(comunes) / peso(utiles)
            # La frase del documento está casi entera en la respuesta, o recoge buena parte de ella
            # (a una frase larga se le pide menos si contiene casi todo lo que dice la respuesta).
            if precision >= 0.6 or (cobertura >= 0.5 and precision >= 0.35) \
                    or (cobertura >= 0.7 and precision >= 0.2 and len(comunes) >= 5):
                posibles.append((2 * precision * cobertura / (precision + cobertura), i, comunes))
        cubiertos: set[str] = set()
        for _, i, comunes in sorted(posibles, key=lambda p: -p[0]):
            nuevos = comunes - cubiertos
            if not cubiertos or (len(nuevos) >= 2 and peso(nuevos) >= 0.4 * peso(comunes)):
                elegidas.add(i)
                cubiertos |= comunes
    return [docs[i][0] for i in sorted(elegidas)]


def localizar(doc: pymupdf.Document, respuesta: str, numero: int, seccion: str, pagina: int) -> Resaltado:
    """`numero`: posición de la fuente en la lista; `pagina`: la de la fuente (desde 1)."""
    indice = max(0, min(pagina - 1, doc.page_count - 1))
    unidades = _unidades(doc)
    fragmento, entero = _fragmento(unidades, seccion, indice)
    candidatas = fragmento or [u for u in unidades if u.pagina == indice]
    frases = _respaldo(frases_citadas(respuesta, numero), candidatas, unidades)
    if frases:
        return Resaltado("frases", frases[0].pagina, [u.marca() for u in frases])
    cuerpo = [u for u in fragmento if u.tipo != "encabezado"]
    if cuerpo and not entero:
        return Resaltado("fragmento", cuerpo[0].pagina, [u.marca() for u in cuerpo])
    return Resaltado("pagina", indice)
