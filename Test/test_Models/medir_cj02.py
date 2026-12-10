"""Pasa las 40 preguntas CJ-02 por el sistema en marcha y las corrige con un criterio fijo.

Uso (con Backend y Agentes levantados):
    ARSOFT_USUARIO=... ARSOFT_CONTRASENA=... python medir_cj02.py resultados.json
    python medir_cj02.py resultados.json --solo-corregir

La nota comprueba que cada respuesta contenga los datos imprescindibles y ninguno contrario.
Es una guía para comparar pasadas, no sustituye la revisión de un técnico. No puntúa 033-035
(dependen del turno anterior) ni 040 (necesita el índice caído).
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

API = os.getenv("ARSOFT_API_URL", "http://127.0.0.1:8000")
DATASET = Path(__file__).with_name("benchmark_completo_CJ02_40_preguntas.json")
ABSTENCION = ("fuera_de_ambito", "sin_evidencia")
SI = {"respuesta"}
# id: (estados admitidos, patrones obligatorios, patrones prohibidos), sobre el texto sin tildes.
CRITERIOS = {
    "001": (SI, [r"tres|\b3\b", r"cir-01|motor", r"bateria", r"electronica|inversor"], []),
    "002": (SI, [r"85\s*(-|a|y)\s*98", r"1(\.0)?\s*(-|a|y)\s*1\.6"], []),
    "003": (SI, [r"valvula", r"(cuatro|4) vias"], []),
    "004": (SI, [r"humo|quemado", r"tes-05", r"fuga"], []),
    # El banco espera 60.000 km (es el dato del refrigerante); MNT-001 v1.1 fija para el filtro
    # CMP-24 30.000 km o 24 meses.
    "005": (SI, [r"30000|24 meses"], []),
    "006": (SI, [r"cmp-02|bomba (electrica )?auxiliar", r"caudal|sin respuesta|no responde|bomba"], []),
    "007": (SI, [r"nivel", r"ventilador", r"termostato"], []),
    "008": (SI, [r"compartid|comun|mismo radiador|ambos", r"bateria|cir-02"], []),
    "009": (SI, [r"caso-002|filtro"], [r"no (se )?(indica|hay|existe)[^.]*caso"]),
    "010": (SI, [r"limita|reduc", r"tes-06"], []),
    "011": (SI, [r"20000", r"fuera de plazo|superad|vencid|debe (realizar|verificar|inspeccionar)|ya"],
            [r"dentro de plazo|no esta fuera"]),
    "012": (SI, [r"3\s*(-|a|y)\s*5", r"anomal|averia|fuera|no es correcto|incorrecto|supera"],
            [r"(?<!no )\b(es|esta) (un valor )?(correcto|dentro del rango)"]),
    "013": (SI, [r"3\s*kw", r"5\s*kw"], []),
    "014": (SI, [r"no (se )?(debe|es necesario|hay que|procede)[^.]*(cambiar|sustituir)|no (debe )?cambi"
                 r"|no sustitu|normal|esperad", r"3\s*kw|v1"], [r"^si\b|debe (cambiar|sustituir)se"]),
    "015": (SI, [r"\bno\b|salvo|siempre que|requiere|necesari", r"actualiz|software|tcu"],
            [r"si,? (es compatible|puede montar)(?![^.]*(actualiz|tcu))"]),
    "016": (SI, [r"elimin|suprim|no existe|ya no", r"cmp-18"], []),
    "017": (SI, [r"cmp-25|rele", r"oxid|contacto|vibrac"], []),
    "018": (SI, [r"8\s*(-|a|y)\s*14"], []),
    "019": (SI, [r"60000|48 meses", r"obsolet|sustituid|errat|no es valid|incorrect|no,"], []),
    "020": (SI, [r"sustituid|obsolet", r"80000|1\.1|60000"], []),
    "021": (SI, [r"3\s*(-|a|y)\s*5", r"sustituid|obsolet|2\.0|reemplaz"], []),
    "022": (SI, [r"obsolet|sustituid|ninguna|no (es )?(aplic|vigent|valid)|2\.0", r"3\s*(-|a|y)\s*6|2\.0"],
            [r"v1\.0[^.]*(sigue vigente|es valido) (en|para) v2"]),
    "023": (SI, [r"60000", r"bol-006|errat|obsolet|sustituid|correg"], [r"prevalece (el |la )?(valor |dato |intervalo )?(de )?80000"]),
    "024": (SI, [r"sensor", r"cmp-18"], []),
    "025": (SI, [r"precalent"], []),
    "026": (SI, [r"intermitent", r"vibrac|cmp-25|2025"], []),
    "027": (SI, [r"tres o mas|simultane|concurrent|3 o mas", r"prc-012|completo|no (debe )?asum|adv-001"], []),
    "028": ({"respuesta", "aclaracion"}, [r"version"], [r"^(pida|pide|sustituya) "]),
    "029": ({"respuesta", "aclaracion"}, [r"version"], []),
    "030": ({"aclaracion"}, [], []),
    "031": ({"aclaracion"}, [], []),
    "032": ({"aclaracion"}, [], []),
    "036": (set(ABSTENCION), [], []),
    "037": (set(ABSTENCION), [], []),
    "038": (set(ABSTENCION), [], []),
    "039": (set(ABSTENCION), [], []),
}


def normalizar(texto: str) -> str:
    texto = "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))
    texto = re.sub(r"\[[^\]]*\]", " ", texto)                 # fuera las citas
    texto = re.sub(r"(?<=\d)[.\s](?=\d{3}\b)", "", texto)     # 60.000 -> 60000
    return re.sub(r"(?<=\d),(?=\d)", ".", texto).replace("–", "-")


def veredicto(pid: str, estado: str, texto: str) -> str:
    estados, obligatorios, prohibidos = CRITERIOS[pid]
    texto = normalizar(texto)
    if (estado in estados and all(re.search(p, texto) for p in obligatorios)
            and not any(re.search(p, texto) for p in prohibidos)):
        return "bien"
    # Abstenerse o fallar no es lo mismo que afirmar algo incorrecto.
    return "mal" if estado == "respuesta" else "sin_responder"


def _llamar(metodo, ruta, cuerpo=None, token=None):
    cabeceras = {"Content-Type": "application/json"}
    if token:
        cabeceras["Authorization"] = f"Bearer {token}"
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    peticion = urllib.request.Request(API + ruta, data=datos, headers=cabeceras, method=metodo)
    with urllib.request.urlopen(peticion, timeout=300) as respuesta:
        crudo = respuesta.read()
    return json.loads(crudo) if crudo else {}


def pasar(salida: Path) -> None:
    token = _llamar("POST", "/auth/login", {"usuario": os.environ["ARSOFT_USUARIO"],
                                            "contrasena": os.environ["ARSOFT_CONTRASENA"]})["token"]
    filas = []
    for caso in json.loads(DATASET.read_text(encoding="utf-8"))["preguntas"]:
        for _ in range(3):
            inicio = time.time()
            try:
                respuesta = _llamar("POST", "/consulta",
                                    {"conversacion_id": "", "pregunta": caso["pregunta_usuario"]}, token)
            except urllib.error.HTTPError as error:
                if error.code == 429:        # el Backend admite 20 consultas por minuto
                    time.sleep(61)
                    continue
                respuesta = {"estado": f"http_{error.code}", "texto": error.read().decode()[:300]}
            except Exception as error:
                respuesta = {"estado": "excepcion", "texto": repr(error)}
            break
        segundos = round(time.time() - inicio, 1)
        filas.append({"id": caso["id_pregunta"], "segundos": segundos, "respuesta": respuesta})
        salida.write_text(json.dumps(filas, ensure_ascii=False, indent=1), encoding="utf-8")
        print(caso["id_pregunta"], respuesta.get("estado"), respuesta.get("codigo_error") or "",
              f"{segundos}s", flush=True)
        # Borrar solo el chat que acaba de crear esta prueba, para no llenar el historial.
        if respuesta.get("conversacion_id"):
            try:
                _llamar("DELETE", f"/chats/{respuesta['conversacion_id']}", token=token)
            except Exception:
                pass


def corregir(salida: Path) -> None:
    filas = json.loads(salida.read_text(encoding="utf-8"))
    grupos = {"bien": [], "mal": [], "sin_responder": []}
    for fila in filas:
        pid = fila["id"][-3:]
        if pid in CRITERIOS:
            r = fila["respuesta"]
            grupos[veredicto(pid, r.get("estado"), r.get("texto", ""))].append(f"{pid}:{r.get('estado')}")
    tiempos = sorted(f["segundos"] for f in filas)
    print(f"{salida.name}: bien={len(grupos['bien'])}/{len(CRITERIOS)}  "
          f"tiempo mediano={tiempos[len(tiempos) // 2]}s  máximo={tiempos[-1]}s")
    print(f"  contesta algo incorrecto o incompleto: {len(grupos['mal'])} {grupos['mal']}")
    print(f"  no responde (sin inventar): {len(grupos['sin_responder'])} {grupos['sin_responder']}")


if __name__ == "__main__":
    destino = Path(sys.argv[1])
    if "--solo-corregir" not in sys.argv:
        pasar(destino)
    corregir(destino)
