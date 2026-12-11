"""Parte de intervención del modo guiado: reglas, texto y guardado local. Sin Qt."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from pathlib import Path

PENDIENTE, HECHO, NO_APLICA = "Pendiente", "Hecho", "No aplica"
ESTADOS = (PENDIENTE, HECHO, NO_APLICA)
CONFORME, NO_CONFORME, INCOMPLETO = "Conforme", "No conforme", "Incompleto"
RESULTADOS = (CONFORME, NO_CONFORME, INCOMPLETO)
VERSIONES_VEHICULO = ("V1.0", "V1.1", "V2.0")

SECCIONES_ANTES = ("Objetivo", "Aplicabilidad", "Perfil autorizado", "Riesgos", "Equipos de protección individual",
                   "Herramientas necesarias", "Condiciones previas")
SECCIONES_DESPUES = ("Valores esperados", "Criterios de aceptación", "Acción si el resultado no es correcto",
                     "Verificación final", "Documentos relacionados")


@dataclass
class Paso:
    n: int
    texto: str                    # literal del documento
    estado: str = PENDIENTE
    medida: str = ""
    observaciones: str = ""


@dataclass
class Parte:
    procedimiento: dict           # respuesta de GET /procedimientos/{codigo}
    usuario: str
    version_vehiculo: str
    inicio: datetime
    pasos: list[Paso] = field(init=False)
    resultado: str = ""
    criterios_cumplidos: bool = False
    observaciones: str = ""
    fin: datetime | None = None

    def __post_init__(self):
        if self.version_vehiculo not in self.procedimiento["versiones_vehiculo"]:
            raise ValueError(f"El procedimiento no es aplicable a {self.version_vehiculo}.")
        self.pasos = [Paso(p["n"], p["texto"]) for p in self.procedimiento["pasos"]]

    def cerrar(self, resultado: str, criterios_cumplidos: bool, observaciones: str, ahora: datetime) -> None:
        if resultado not in RESULTADOS:
            raise ValueError("Elige el resultado de la intervención.")
        if resultado == CONFORME:
            if any(p.estado == PENDIENTE for p in self.pasos) or not any(p.estado == HECHO for p in self.pasos):
                raise ValueError("Para dar el resultado Conforme marca todos los pasos como Hecho o No aplica.")
            if not criterios_cumplidos:
                raise ValueError("Para dar el resultado Conforme confirma los criterios de aceptación.")
        self.resultado, self.criterios_cumplidos = resultado, criterios_cumplidos
        self.observaciones, self.fin = observaciones.strip(), ahora

    def html(self) -> str:
        """Ficha para el PDF. Todo el texto, del procedimiento o escrito por el técnico, va escapado."""
        return _html_parte(self)

    def texto(self) -> str:
        pro, secciones = self.procedimiento, self.procedimiento["secciones"]
        fecha = "%d/%m/%Y %H:%M"
        lineas = [
            "PARTE DE INTERVENCIÓN",
            "",
            f"Procedimiento: {pro['codigo']} — {pro['titulo']} (versión {pro['version']})",
            f"Índice de documentación: {pro.get('indice', '')}",
            f"Usuario: {self.usuario}",
            f"Versión del vehículo: {self.version_vehiculo}",
            f"Inicio: {self.inicio.strftime(fecha)}",
            f"Fin: {self.fin.strftime(fecha) if self.fin else ''}",
        ]

        def seccion(nombre: str) -> None:
            if secciones.get(nombre):
                lineas.extend(["", nombre, secciones[nombre]])

        for nombre in SECCIONES_ANTES:
            seccion(nombre)
        for boletin in pro.get("boletines", []):
            lineas.extend(["", f"Boletín que afecta al procedimiento: {boletin['codigo']}",
                           boletin["texto"] or "(texto no disponible en el índice)"])
        lineas.extend(["", "Pasos"])
        for paso in self.pasos:
            lineas.append(f"[{paso.estado}] {paso.texto}")
            if paso.medida.strip():
                lineas.append(f"    Medida: {paso.medida.strip()}")
            if paso.observaciones.strip():
                lineas.append(f"    Observaciones: {paso.observaciones.strip()}")
        for nombre in SECCIONES_DESPUES:
            seccion(nombre)
        lineas.extend(["", f"Criterios de aceptación cumplidos: {'Sí' if self.criterios_cumplidos else 'No'}",
                       f"Resultado: {self.resultado}"])
        if self.observaciones:
            lineas.extend(["", "Observaciones generales", self.observaciones])
        return "\n".join(lineas) + "\n"


# Ficha del parte para el PDF, según la Guía de Formato Unificado del proyecto: Arial, cuerpo de 11 pt con
# interlineado 1,15 y 6 pt tras cada párrafo, títulos de 16/14/12 pt en negrita sin colores, tablas de
# línea negra fina de 0,75 pt con el texto a 9 pt y la cabecera en negrita con una línea inferior más gruesa.
_TABLA = '<table width="100%" border="1" cellspacing="0" cellpadding="4" style="font-size:9pt; line-height:100%;">'
_CABECERA = "font-weight:bold;"       # la línea gruesa bajo la cabecera la pone views/procedure_window.py
_TITULOS = {1: (16, 0, 14), 2: (14, 20, 8), 3: (12, 10, 4)}    # tamaño, espacio antes y después (pt)
# Qt no respeta el margen inferior de una tabla: tras cada una va una línea en blanco.
_ESPACIO = '<p style="margin-top:0; margin-bottom:0;">&nbsp;</p>'


def _titulo(nivel: int, texto: str, pagina_nueva: bool = False) -> str:
    tam, antes, despues = _TITULOS[nivel]
    salto = " page-break-before:always;" if pagina_nueva else ""
    return (f'<h{nivel} style="font-size:{tam}pt; font-weight:bold; margin-top:{antes}pt; '
            f'margin-bottom:{despues}pt; text-align:left;{salto}">{escape(texto)}</h{nivel}>')


def _parrafo(texto: str) -> str:
    cuerpo = "<br>".join(escape(linea) for linea in texto.splitlines()) or "&nbsp;"
    return f'<p style="margin-top:0; margin-bottom:6pt; text-align:left;">{cuerpo}</p>'


def _celda(texto: str, centrada: bool = False, cabecera: bool = False) -> str:
    etiqueta, estilo = ("th", _CABECERA) if cabecera else ("td", "")
    alinear = "center" if centrada else "left"
    cuerpo = "<br>".join(escape(linea) for linea in texto.splitlines()) or "&nbsp;"
    return f'<{etiqueta} align="{alinear}" valign="top" style="{estilo}">{cuerpo}</{etiqueta}>'


def _html_parte(parte: "Parte") -> str:
    pro, secciones = parte.procedimiento, parte.procedimiento["secciones"]
    fecha = "%d/%m/%Y %H:%M"
    datos = (("Procedimiento", f"{pro['codigo']} — {pro['titulo']} (versión {pro['version']})"),
             ("Índice de documentación", pro.get("indice", "")), ("Usuario", parte.usuario),
             ("Versión del vehículo", parte.version_vehiculo), ("Inicio", parte.inicio.strftime(fecha)),
             ("Fin", parte.fin.strftime(fecha) if parte.fin else ""), ("Resultado", parte.resultado),
             ("Criterios de aceptación cumplidos", "Sí" if parte.criterios_cumplidos else "No"))
    trozos = [_titulo(1, "PARTE DE INTERVENCIÓN"), _titulo(2, "Datos de la intervención"), _TABLA]
    trozos += [f"<tr>{_celda(k)}{_celda(v)}</tr>" for k, v in datos]
    trozos.extend(["</table>", _ESPACIO])

    def seccion(nombre: str) -> None:
        if secciones.get(nombre):
            trozos.extend([_titulo(3, nombre), _parrafo(secciones[nombre])])

    trozos.append(_titulo(2, "Antes de empezar"))
    for nombre in SECCIONES_ANTES:
        seccion(nombre)
    for boletin in pro.get("boletines", []):
        trozos.extend([_titulo(3, f"Boletín que afecta al procedimiento: {boletin['codigo']}"),
                       _parrafo(boletin["texto"] or "(texto no disponible en el índice)")])
    trozos.extend([_titulo(2, "Pasos", pagina_nueva=True), _TABLA,     # la tabla no empieza al pie de una página
                   "<tr>" + "".join(_celda(c, cabecera=True) for c in ("Paso", "Estado", "Medida", "Observaciones"))
                   + "</tr>"])
    for paso in parte.pasos:
        trozos.append("<tr>" + _celda(paso.texto) + _celda(paso.estado) + _celda(paso.medida.strip(), centrada=True)
                      + _celda(paso.observaciones.strip()) + "</tr>")
    trozos.extend(["</table>", _ESPACIO])
    trozos.append(_titulo(2, "Verificación y cierre"))
    for nombre in SECCIONES_DESPUES:
        seccion(nombre)
    if parte.observaciones:
        trozos.extend([_titulo(3, "Observaciones generales"), _parrafo(parte.observaciones)])
    trozos.extend([_titulo(2, "Firma"), _TABLA,
                   f"<tr>{_celda('Firma del técnico', cabecera=True)}{_celda('Fecha', cabecera=True)}</tr>",
                   f"<tr>{_celda(chr(10).join(['', '', '', parte.usuario]))}{_celda(chr(10).join(['', '', '']))}</tr>",
                   "</table>"])
    return ('<html><body style="font-family:Arial; font-size:11pt; line-height:115%;">'
            + "".join(trozos) + "</body></html>")


def guardar(parte: Parte, carpeta: Path) -> Path:
    """Escribe el parte en un fichero nuevo de la carpeta (nunca pisa uno anterior)."""
    carpeta.mkdir(parents=True, exist_ok=True)
    base = f"parte_{parte.procedimiento['codigo']}_{parte.inicio:%Y%m%d-%H%M%S}"
    numero = 1
    while True:
        ruta = carpeta / (f"{base}.txt" if numero == 1 else f"{base}_{numero}.txt")
        try:
            with ruta.open("x", encoding="utf-8") as fichero:
                fichero.write(parte.texto())
            return ruta
        except FileExistsError:
            numero += 1
