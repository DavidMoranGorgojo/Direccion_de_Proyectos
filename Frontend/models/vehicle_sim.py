"""Vehículo simulado del ThermoDrive HTM-240: lecturas, códigos y testigos de varios escenarios.

Los rangos, códigos y testigos salen del corpus (el documento se indica en cada uno); donde un
boletín (BOL) corrige a otro documento, manda el boletín. Las lecturas son INVENTADAS para simular
cada caso: no proceden de ningún vehículo. Decisiones en docs/VEHICULO_SIMULADO.md.
"""
from __future__ import annotations

from dataclasses import dataclass

VERSIONS = ("V1.0", "V1.1", "V2.0")
LEVEL_OK = "Entre MIN y MAX"
LEVEL_LOW = "Por debajo de MIN"

SCENARIOS = (
    ("normal", "Funcionamiento normal"),
    ("filter", "Caudal bajo en batería"),
    ("pump_a", "Bomba auxiliar A parada"),
    ("pump_a_current", "Corriente alta en bomba A"),
    ("pump_b", "Sobretemperatura del inversor"),
    ("fan", "Electroventilador sin respuesta"),
    ("leak", "Fuga en circuito motor"),
    ("htm0142", "Código HTM-0142"),
)


@dataclass(frozen=True)
class Sensor:
    key: str
    name: str
    unit: str
    low: float | None
    high: float | None
    source: str

    @property
    def range_text(self) -> str:
        if self.low is None:
            return LEVEL_OK if self.high is None else f"máx. {self.high:g} {self.unit}"
        return f"{self.low:g}–{self.high:g} {self.unit}"

    def is_out(self, value: float | str) -> bool:
        if isinstance(value, str):
            return value != LEVEL_OK
        return ((self.low is not None and value < self.low)
                or (self.high is not None and value > self.high))


@dataclass(frozen=True)
class Reading:
    sensor: Sensor
    value: float | str

    @property
    def out(self) -> bool:
        return self.sensor.is_out(self.value)

    @property
    def value_text(self) -> str:
        if isinstance(self.value, str):
            return self.value
        return f"{self.value:g} {self.sensor.unit}"


@dataclass(frozen=True)
class Dtc:
    code: str
    title: str
    telltales: tuple[str, ...]
    source: str = "HTM240-DTC-001"


@dataclass(frozen=True)
class Snapshot:
    version: str
    scenario: str
    readings: tuple[Reading, ...]
    codes: tuple[Dtc, ...]
    telltales: tuple[tuple[str, str], ...]          # (identificador, nombre) de HTM240-ADV-001
    notes: tuple[str, ...]


def _sensors(version: str) -> tuple[Sensor, ...]:
    man = "HTM240-MAN-001 §5"
    battery_ref = "ST-B200" if version == "V2.0" else "ST-B100"
    flow = "caudal-presión CMP-18" if version == "V2.0" else "CMP-18"
    # BOL-002: 3-6 A desde V1.1; V1.0 mantiene 3-5 A.
    pump_a_max = 5 if version == "V1.0" else 6
    return (
        Sensor("motor_temp", "Temperatura de salida de culata (CMP-14)", "°C", 85, 98, man),
        Sensor("motor_pressure", "Presión del circuito motor (CMP-17)", "bar", 1.0, 1.6, man),
        Sensor("coolant_level", "Nivel de refrigerante (CMP-19)", "", None, None, man),
        Sensor("battery_temp", f"Temperatura media de batería (CMP-15 {battery_ref})", "°C",
               15, 35, man),
        Sensor("battery_delta", "Diferencia entre módulos de batería", "°C", None, 8,
               "HTM240-DTC-001 HTM-0205"),
        Sensor("battery_flow", f"Caudal del circuito de batería ({flow})", "l/min", 8, 14, man),
        Sensor("pump_a_current", "Corriente de la bomba auxiliar A (CMP-02)", "A", 3, pump_a_max,
               "HTM240-BOL-002, HTM240-PRC-003"),
        Sensor("inverter_temp", "Temperatura del inversor (CMP-16)", "°C", 20, 55, man),
        Sensor("inverter_flow", "Caudal de electrónica de potencia", "l/min", 6, 10, man),
        Sensor("pump_b_current", "Corriente de la bomba auxiliar B (CMP-03)", "A", 2, 5,
               "HTM240-CAT-001 CMP-03"),
    )


_NORMAL = {
    "motor_temp": 91, "motor_pressure": 1.3, "coolant_level": LEVEL_OK, "battery_temp": 26,
    "battery_delta": 3, "battery_flow": 11, "pump_a_current": 4, "inverter_temp": 38,
    "inverter_flow": 8, "pump_b_current": 3.5,
}

# Código -> (título, testigos), tal como figuran en HTM240-DTC-001.
_DTC = {
    "HTM-0101": ("Sobretemperatura motor circuito CIR-01", ("TES-01", "TES-06")),
    "HTM-0104": ("Pérdida de refrigerante circuito motor", ("TES-03",)),
    "HTM-0105": ("Electroventilador sin respuesta (circuito motor)", ("TES-01", "TES-06")),
    "HTM-0106": ("Presión de circuito motor fuera de rango baja", ("TES-07",)),
    "HTM-0201": ("Sobretemperatura batería alta tensión", ("TES-02", "TES-06")),
    "HTM-0202": ("Bomba auxiliar A sin respuesta", ("TES-02",)),
    "HTM-0203": ("Caudal bajo circuito batería", ("TES-02",)),
    "HTM-0301": ("Sobretemperatura electrónica de potencia (inversor)", ("TES-06",)),
    "HTM-0302": ("Bomba auxiliar B sin respuesta", ("TES-06",)),
}

_TELLTALES = {
    "TES-01": "Temperatura de motor",
    "TES-02": "Temperatura de batería de alta tensión",
    "TES-03": "Nivel de refrigerante bajo",
    "TES-06": "Rendimiento reducido (modo Protección)",
    "TES-07": "Presión de circuito",
}

# Escenario -> (lecturas que cambian, códigos, observaciones)
_CASES = {
    "normal": ({}, (), ()),
    "filter": ({"battery_temp": 55, "battery_flow": 4}, ("HTM-0203", "HTM-0201"), ()),
    "pump_a": ({"battery_temp": 54, "battery_flow": 0, "pump_a_current": 0},
               ("HTM-0202", "HTM-0201"), ("La bomba auxiliar A tiene orden de activación.",)),
    "pump_a_current": ({"pump_a_current": 5.5}, (), ()),
    "pump_b": ({"inverter_temp": 101, "inverter_flow": 0, "pump_b_current": 0},
               ("HTM-0302", "HTM-0301"), ("La bomba auxiliar B tiene orden de activación.",)),
    "fan": ({"motor_temp": 121}, ("HTM-0105", "HTM-0101"),
            ("El electroventilador no arranca aunque la TCU lo ordena.",)),
    "leak": ({"motor_temp": 101, "motor_pressure": 0.5, "coolant_level": LEVEL_LOW},
             ("HTM-0104", "HTM-0106"), ()),
}


def _htm0142(version: str):
    """El significado de HTM-0142 cambia con la versión (HTM240-BOL-003)."""
    if version == "V2.0":
        changes = {"battery_flow": 22}
        title = "Fallo del sensor combinado de caudal-presión CMP-18"
        note = "La lectura del sensor combinado CMP-18 está fuera de rango."
    else:
        changes = {"battery_temp": 8}
        title = "Estrategia de precalentamiento de batería no completada"
        note = "El precalentamiento de batería no alcanzó el objetivo en el tiempo asignado."
    return changes, (Dtc("HTM-0142", title, ("TES-06",), "HTM240-DTC-001, HTM240-BOL-003"),), (note,)


def build(scenario: str, version: str) -> Snapshot:
    if version not in VERSIONS:
        raise ValueError(f"Versión desconocida: {version}")
    if scenario == "htm0142":
        changes, codes, notes = _htm0142(version)
    elif scenario in _CASES:
        changes, names, notes = _CASES[scenario]
        codes = tuple(Dtc(c, *_DTC[c]) for c in names)
    else:
        raise ValueError(f"Escenario desconocido: {scenario}")
    values = {**_NORMAL, **changes}
    lit = sorted({t for c in codes for t in c.telltales})
    return Snapshot(
        version=version, scenario=scenario,
        readings=tuple(Reading(s, values[s.key]) for s in _sensors(version)),
        codes=codes, telltales=tuple((t, _TELLTALES[t]) for t in lit), notes=notes,
    )


def compose_question(snapshot: Snapshot) -> str:
    """El caso escrito como lo preguntaría un técnico, en una sola consulta de texto."""
    parts = [f"Simulación {snapshot.version} de diagnosis del HTM-240."]
    if snapshot.codes:
        parts.append("Códigos activos: " + ", ".join(c.code for c in snapshot.codes) + ".")
    else:
        parts.append("No hay códigos de avería activos.")
    if snapshot.telltales:
        parts.append("Testigos encendidos: " + ", ".join(f"{i} ({n})" for i, n in snapshot.telltales) + ".")
    out = [f"{r.sensor.name}: {r.value_text}" for r in snapshot.readings if r.out]
    parts.append(("Lecturas fuera de rango: " + "; ".join(out) + ".") if out
                 else "Todas las lecturas están dentro de rango.")
    parts.extend(snapshot.notes)
    if snapshot.codes or out:
        parts.append("¿Qué puede estar pasando y qué compruebo primero?")
    else:
        parts.append("¿Hay algo que deba revisar?")
    return " ".join(parts)
