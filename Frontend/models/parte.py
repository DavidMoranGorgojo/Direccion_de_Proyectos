"""Parte de intervención del modo guiado: reglas, texto y guardado local. Sin Qt."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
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
