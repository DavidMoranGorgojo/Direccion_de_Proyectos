"""Criticidad de una consulta (baja / media / alta / muy alta). Determinista, sin LLM.

Es información de seguridad: solo se clasifica con datos documentados y, si lo que dice el técnico
no basta para fijar el nivel (color sin indicar, testigo sin identificar, código desconocido), no se
devuelve nada. Solo se muestra un nivel con dudas si ya es el máximo. Ver docs/CRITICIDAD.md.

Datos: HTM240-DTC-001 v1.0, HTM240-ADV-001 v1.1 y HTM240-DIC-001. Si cambian los documentos,
hay que actualizar estas tablas.
"""
from __future__ import annotations
import re
import unicodedata
from dataclasses import dataclass

from models.message import Message
from models.response import STATUS_CLARIFY, STATUS_OUT_OF_SCOPE

BAJA, MEDIA, ALTA, MUY_ALTA = 1, 2, 3, 4
NOMBRES = {BAJA: "Baja", MEDIA: "Media", ALTA: "Alta", MUY_ALTA: "Muy alta"}

# HTM240-DTC-001: código -> (severidad, riesgo de continuar circulando tal y como está escrito).
# HTM-0090 (reservado, "N/A") no figura: no tiene nivel.
DTC = {
    "0101": (ALTA, "Alto"), "0102": (MEDIA, "Medio"), "0103": (ALTA, "Alto"),
    "0104": (MEDIA, "Medio a alto según velocidad de pérdida"), "0105": (ALTA, "Alto en tráfico urbano o parado"),
    "0106": (MEDIA, "Medio"), "0107": (ALTA, "Alto"), "0108": (MEDIA, "Medio a alto"),
    "0109": (ALTA, "Muy alto"), "0110": (MEDIA, "Medio"), "0142": (MEDIA, "Medio"),
    "0201": (ALTA, "Alto"), "0202": (ALTA, "Alto"), "0203": (MEDIA, "Medio"), "0204": (MEDIA, "Medio"),
    "0205": (MEDIA, "Medio"), "0206": (ALTA, "Alto"), "0207": (MUY_ALTA, "Muy alto"),
    "0208": (MEDIA, "Bajo a medio"), "0301": (ALTA, "Alto"), "0302": (ALTA, "Alto"),
    "0303": (MEDIA, "Medio"), "0304": (MEDIA, "Medio"), "0401": (ALTA, "Alto"),
    "0402": (ALTA, "Medio a alto según frecuencia"), "0403": (MEDIA, "Medio"), "0404": (BAJA, "Bajo"),
    "0405": (ALTA, "Alto: seguir criterios de HTM240-ADV-001"), "0406": (ALTA, "Alto"),
    "0407": (BAJA, "Bajo"), "0501": (MEDIA, "Medio"), "0502": (BAJA, "Bajo"), "0503": (BAJA, "Bajo"),
    "0504": (MEDIA, "Medio"), "0505": (MEDIA, "Medio"),
}
# Instrucciones propias que el catálogo añade al riesgo de algunos códigos.
INSTRUCCIONES_DTC = {
    "0101": "detener el vehículo en cuanto sea seguro",
    "0201": "limitar el uso de alta potencia y detener la carga rápida",
    "0207": "no manipular, requiere personal habilitado",
}

# HTM240-ADV-001, apartado 4.
_PRECAUCION = ("Se puede continuar circulando con precaución, reduciendo la exigencia y programando "
               "revisión en un plazo razonable.")
ACCIONES = {
    BAJA: _PRECAUCION,
    MEDIA: _PRECAUCION,
    ALTA: "Continuar solo hasta un punto seguro accesible, evitando trayectos largos, y contactar con un "
          "técnico especializado.",
    MUY_ALTA: "Detener el vehículo de forma segura cuanto antes, apagar el contacto si se puede hacer con "
              "seguridad y no continuar circulando hasta que intervenga personal cualificado.",
}
_ALTA_TENSION = " Contactar con personal habilitado en alta tensión."

_LUZ = r"(?:testigo|piloto|chivato|luz|indicador)"
_COLOR = r"(?:amarill\w+|ambar|roj\w+)"
_LUZ_COLOR = rf"{_LUZ}(?:\s+de color)?(?:\s+{_COLOR})?(?:\s+parpade\w+)?"
_DE = r"(?:de\s+(?:la\s+)?|del\s+)"
_NOMBRES_TESTIGO = {                       # el orden importa: «batería de alta tensión» es TES-02
    1: r"(?:temperatura\s+(?:de\s+|del\s+)?(?:el\s+)?)?motor\b",
    2: r"temperatura\s+(?:de\s+|del\s+)?(?:la\s+)?bateria(?:\s+de\s+alta\s+tension)?",
    3: r"(?:nivel\s+(?:bajo\s+)?(?:de\s+|del\s+)?refrigerante|refrigerante\s+bajo)",
    4: r"averia\s+general",
    5: r"(?:alta\s+tension|aislamiento)",
    6: r"(?:rendimiento\s+reducido|modo\s+(?:de\s+)?proteccion)",
    7: r"presion",
    8: r"(?:comunicacion(?:\s+can)?|can)\b",
}
_ACTIVO = r"encend|enciend|activ|\bsale|salido|aparec|tengo|parpade|saltad|\bmarca"
_NEGACION = r"\b(?:no|sin|ni)(?:\s+(?:tengo|hay|esta|se|ha|encendido|enciende|aparece|sale|el|la|ningun|ninguna))*\s*$"
_SIN_IDENTIFICAR = (rf"\b(?:un|una|el|la|otro|otra|dos|varios|varias)\s+(?:{_LUZ}s?|luces)\b"
                    rf"|\b{_LUZ}\s+(?:de|del|que|roj|amarill|ambar)|\by\s+(?:el|la)\s+(?:de|del)\b")


@dataclass(frozen=True)
class Criticidad:
    nivel: int
    accion: str
    motivo: str                            # qué dato documentado da ese nivel

    @property
    def nombre(self) -> str:
        return NOMBRES[self.nivel]


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto.lower())
    return re.sub(r"[‐-―]", "-", "".join(c for c in sin_tildes if not unicodedata.combining(c)))


def _negado(texto: str, inicio: int) -> bool:
    return re.search(_NEGACION, texto[:inicio]) is not None


def _nivel_riesgo(riesgo: str) -> int:
    """Nivel más alto que nombra el texto del riesgo («Medio a alto» -> alta)."""
    r = _normalizar(riesgo.split(":")[0])
    for patron, nivel in (("muy alto", MUY_ALTA), ("alto", ALTA), ("medio", MEDIA)):
        if patron in r:
            return nivel
    return BAJA


# --------------------------------------------------------------------- códigos DTC
def _codigos(texto: str) -> tuple[list[tuple[int, str, str]], bool]:
    """([(nivel, motivo, código)], hay_códigos_sin_dato)."""
    hallados, sin_dato = [], False
    # También sin «HTM» («código 0207»): los del catálogo empiezan por 0.
    for m in re.finditer(r"\b(?:htm[\s-]*(\d{4})|(?:codigo|dtc)\s*:?\s*(?:dtc\s*)?(0\d{3}))\b", texto):
        codigo = m.group(1) or m.group(2)
        if _negado(texto, m.start()):
            continue
        if codigo not in DTC:
            sin_dato = True
            continue
        severidad, riesgo = DTC[codigo]
        # El 0405 remite a ADV-001, donde tres o más testigos son urgencia muy alta.
        nivel = MUY_ALTA if codigo == "0405" else max(severidad, _nivel_riesgo(riesgo))
        motivo = (f"HTM240-DTC-001 · HTM-{codigo}: severidad {NOMBRES[severidad]}; "
                  f"riesgo de continuar: {riesgo}")
        hallados.append((nivel, motivo, codigo))
    return hallados, sin_dato


# ------------------------------------------------------------------------ testigos
def _menciones(texto: str) -> tuple[list[tuple[int, int, int]], str]:
    """Testigos identificados [(número, inicio, fin)] y el texto que queda al quitarlos."""
    patrones = []
    for numero, nombre in _NOMBRES_TESTIGO.items():
        patrones.append((numero, rf"\b{_LUZ_COLOR}\s+(?:{_DE})?{nombre}"))
        if re.search(rf"\b{_LUZ}", texto):                # «... y el de nivel de refrigerante»
            patrones.append((numero, rf"\by\s+(?:el|la)\s+(?:{_COLOR}\s+)?{_DE}{nombre}"))
    # Sin decir «testigo»: «el rojo del motor está parpadeando». Algo que parpadea o se enciende es
    # una luz; el líquido rojo bajo el motor, no.
    if re.search(r"parpade|encend|encien", texto):
        patrones.append((1, rf"\bel\s+{_COLOR}\s+{_DE}motor\b"))
    halladas, resto = [], texto
    for numero, patron in [*patrones, (0, rf"(?:\b{_LUZ}\s+(?:de\s+)?)?\btes[\s-]*0?(\d{{1,2}})\b")]:
        for m in re.finditer(patron, resto):
            n = numero or int(m.group(1))
            if not _negado(texto, m.start()):
                halladas.append((n, m.start(), m.end()))
            resto = resto[:m.start()] + "#" * len(m.group()) + resto[m.end():]
    return halladas, resto


def _color(fragmento: str) -> str:
    """«rojo», «amarillo» o "" si no consta o se nombran los dos."""
    amarillo = re.search(r"amarill|ambar", fragmento) is not None
    rojo = re.search(r"\broj", fragmento) is not None or (not amarillo and "parpade" in fragmento)
    return "" if rojo == amarillo else ("rojo" if rojo else "amarillo")


def _fragmento(texto: str, inicio: int, fin: int) -> str:
    """Trozo de frase alrededor de una mención, para no tomar el color de otro testigo."""
    separador = r"[,.;?!+]|\by\b|\bjunto\b|\bcon\b"
    antes = [m.end() for m in re.finditer(separador, texto) if m.end() <= inicio]
    despues = re.compile(separador).search(texto, fin)
    return texto[antes[-1] if antes else 0:despues.start() if despues else len(texto)]


def _testigos(texto: str) -> tuple[list[tuple[int, str]], bool]:
    """([(nivel, motivo)], el_nivel_puede_ser_mayor)."""
    menciones, resto = _menciones(texto)
    activo = re.search(_ACTIVO, texto) is not None
    sin_identificar = activo and re.search(_SIN_IDENTIFICAR, resto) is not None
    numeros = sorted({n for n, _, _ in menciones if 1 <= n <= 8})
    dudoso = sin_identificar or any(not 1 <= n <= 8 for n, _, _ in menciones)

    colores = {}
    for n in numeros:
        vistos = {_color(_fragmento(texto, i, f)) for m, i, f in menciones if m == n} - {""}
        if not vistos and len(numeros) == 1 and not sin_identificar:
            vistos = {_color(texto)} - {""}
        colores[n] = vistos.pop() if len(vistos) == 1 else ""

    adv = "HTM240-ADV-001 · "
    tes = ", ".join(f"TES-{n:02d}" for n in numeros)
    hallados = []
    if 5 in numeros:
        hallados.append((MUY_ALTA, adv + "TES-05 (alta tensión) exige detención en cualquier combinación"))
    if colores.get(1) == "rojo":
        hallados.append((MUY_ALTA, adv + "TES-01 en rojo (temperatura de motor)"))
    varios = re.search(r"\b(?:tres|cuatro|cinco|seis|[3-8])(?:\s+o\s+mas)?\s+"
                       r"(?:testigos|luces|pilotos|chivatos)", texto)
    if len(numeros) >= 3 or (varios and (activo or "a la vez" in texto or re.search(r"\bhay\b", texto))):
        hallados.append((MUY_ALTA, adv + "tres o más testigos a la vez"))
    roja = rf"\b{_LUZ}\s+(?:roj\w+\s+(?:y\s+)?parpade|parpade\w+\s+(?:en\s+)?roj)"
    m = re.search(roja, resto)
    if m and not _negado(resto, m.start()):
        hallados.append((MUY_ALTA, "HTM240-DIC-001 · luz roja parpadeando"))
    if hallados:
        return hallados, False

    comparacion = re.search(r"diferencia|compar|distingu", texto) is not None
    if len(numeros) == 2 and not comparacion:
        if 1 in numeros and not colores[1]:
            return [], True
        hallados.append((ALTA, adv + f"combinación de dos testigos ({tes})"))
    elif len(numeros) == 1:
        n, color = numeros[0], colores[numeros[0]]
        if n in (1, 2):
            if not color:
                return [], True
            nivel = MEDIA if color == "amarillo" else ALTA
            hallados.append((nivel, adv + f"{tes} en {color}"))
        else:
            hallados.append((ALTA if n in (6, 8) else MEDIA, adv + tes))
    elif numeros:
        return [], True
    return hallados, dudoso


# ------------------------------------------------------------------- clasificación
def clasificar(pregunta: str) -> Criticidad | None:
    """Nivel documentado de lo que describe la pregunta, o None si no hay dato suficiente."""
    texto = _normalizar(pregunta)
    codigos, codigo_sin_dato = _codigos(texto)
    testigos, testigo_dudoso = _testigos(texto)
    hallados = [(nivel, motivo) for nivel, motivo, _ in codigos] + testigos
    if not hallados:
        return None
    nivel = max(n for n, _ in hallados)
    # Único dato que falta: el color de TES-01. Un nivel alto documentado no se oculta; se avisa.
    solo_falta_color = (testigo_dudoso and not testigos and nivel >= ALTA
                        and re.search(r"\btes[\s-]*0?1\b|temperatura\s+(?:de\s+|del\s+)?(?:el\s+)?motor", texto))
    if nivel < MUY_ALTA and (codigo_sin_dato or (testigo_dudoso and not solo_falta_color)):
        return None                       # lo que no se conoce podría ser más grave
    accion = ACCIONES[nivel]
    if solo_falta_color and nivel < MUY_ALTA:
        accion += " Comprueba el color de TES-01: si está en rojo la criticidad es muy alta y hay que detener el vehículo."
    if any("TES-05" in motivo for _, motivo in testigos) or any(c == "0207" for _, _, c in codigos):
        accion += _ALTA_TENSION
    propias = [f"HTM-{c}: {INSTRUCCIONES_DTC[c]}." for _, _, c in codigos if c in INSTRUCCIONES_DTC]
    if propias:
        accion = " ".join([*dict.fromkeys(propias), accion])
    motivos = dict.fromkeys(motivo for n, motivo in hallados if n == nivel)
    return Criticidad(nivel, accion, "; ".join(motivos))


def de_conversacion(mensajes: list[Message], respuesta: Message) -> Criticidad | None:
    """Criticidad de la consulta que contesta `respuesta`.

    Se usa lo que escribió el técnico, no el texto del asistente (que menciona testigos y códigos
    en condicional). Si hubo repreguntas, se juntan las preguntas de la misma consulta."""
    if respuesta.is_user or respuesta.status == STATUS_OUT_OF_SCOPE:
        return None
    posicion = next((i for i, m in enumerate(mensajes) if m is respuesta), 0)
    preguntas = []
    for m in reversed(mensajes[:posicion]):
        if m.is_user:
            preguntas.append(m.text)
        elif m.status != STATUS_CLARIFY:
            break
    return clasificar(" . ".join(reversed(preguntas)))
