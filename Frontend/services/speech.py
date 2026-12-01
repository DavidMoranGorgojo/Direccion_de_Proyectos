"""Transcripción local de grabaciones WAV."""
from __future__ import annotations

from functools import lru_cache
import tempfile
import wave
from pathlib import Path

from PySide6.QtCore import QThread, Signal

# ~10 min a 16 kHz / ~3,5 min a 48 kHz (PCM 16 bit mono): acota el tiempo de transcripción en CPU.
MAX_AUDIO_BYTES = 20_000_000


@lru_cache(maxsize=1)
def _load_model():
    # Import diferido: sin faster-whisper la ventana principal sigue arrancando.
    from faster_whisper import WhisperModel

    return WhisperModel("base", device="cpu", compute_type="int8")


class TranscriptionWorker(QThread):
    """Transcribe una grabación fuera del hilo de la interfaz."""

    done = Signal(str, str)

    def __init__(self, audio_data: bytes, sample_rate: int):
        super().__init__()
        self._audio_data = audio_data
        self._sample_rate = sample_rate

    def run(self) -> None:
        if not self._audio_data:
            self.done.emit("", "No se ha grabado audio.")
            return
        if len(self._audio_data) > MAX_AUDIO_BYTES:
            self.done.emit("", "La grabación es demasiado larga. Graba un audio más corto.")
            return

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                audio_path = Path(temp_dir) / "consulta.wav"
                with wave.open(str(audio_path), "wb") as audio_file:
                    audio_file.setnchannels(1)
                    audio_file.setsampwidth(2)
                    audio_file.setframerate(self._sample_rate)
                    audio_file.writeframes(self._audio_data)

                model = _load_model()
                segments, _ = model.transcribe(
                    str(audio_path),
                    language="es",
                    vad_filter=True,
                )
                text = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as error:  # noqa: BLE001 - todo fallo debe llegar a la UI; si no, el botón queda bloqueado
            self.done.emit("", f"No se pudo transcribir el audio: {error}")
            return

        if not text:
            self.done.emit("", "No se ha podido reconocer voz en la grabación.")
            return
        self.done.emit(text, "")
