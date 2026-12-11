from __future__ import annotations
import re
from dataclasses import dataclass, field
from datetime import datetime

from models.source import Source
from models.response import Response, STATUS_ERROR, STATUS_OK, UNVERIFIED_SOURCE

ROLE_USER = "user"
ROLE_BOT = "assistant"

_RE_CITAS = re.compile(r"\[([^\[\]]+)\](?:\s*\[([^\[\]]+)\])*")


def numerar_citas(texto: str, fuentes: list[Source]) -> str:
    """Cambia los identificadores de fragmento por el número de su fuente en la lista de abajo."""
    numero = {s.chunk_id: n for n, s in enumerate(fuentes, 1) if s.chunk_id}

    def sustituir(m: re.Match) -> str:
        ids = [i.strip() for grupo in re.findall(r"\[([^\[\]]+)\]", m.group(0)) for i in grupo.split(",")]
        if any(i not in numero for i in ids):
            return m.group(0)
        return "[" + ", ".join(str(n) for n in sorted({numero[i] for i in ids})) + "]"

    return _RE_CITAS.sub(sustituir, texto)


@dataclass
class Message:
    role: str
    text: str
    status: str = STATUS_OK                       # solo mensajes del asistente
    trace_id: str = ""                            # mismo en la pregunta y en su respuesta
    sources: list[Source] = field(default_factory=list)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    message_id: str = ""
    rating: bool | None = None                    # valoración del usuario (solo en memoria)

    @property
    def is_user(self) -> bool:
        return self.role == ROLE_USER

    @classmethod
    def from_response(cls, r: Response) -> "Message":
        if r.estado == STATUS_OK and (
            not r.texto.strip() or not r.fuentes or any(not source.citable for source in r.fuentes)
        ):
            return cls(ROLE_BOT, UNVERIFIED_SOURCE, STATUS_ERROR, r.trace_id, [])
        return cls(ROLE_BOT, numerar_citas(r.texto, r.fuentes), r.estado, r.trace_id, list(r.fuentes))

    @classmethod
    def from_dict(cls, d: dict) -> "Message":
        """Lee un mensaje de CTR-006 (contenido/estado/fuentes)."""
        role = d["role"]
        status = d.get("estado") or STATUS_OK
        sources = [Source.from_dict(s) for s in d.get("fuentes") or []]
        text = d.get("contenido", "")
        if role == ROLE_BOT and status == STATUS_OK and (
            not isinstance(text, str) or not text.strip()
            or not sources or any(not source.citable for source in sources)
        ):
            status, text, sources = STATUS_ERROR, UNVERIFIED_SOURCE, []
        sources = [source for source in sources if source.citable]
        return cls(
            role=role, text=numerar_citas(text, sources) if role == ROLE_BOT else text,
            status=status, trace_id=d.get("trace_id", ""),
            sources=sources,
            timestamp=d.get("timestamp", ""), message_id=d.get("message_id", ""),
        )
