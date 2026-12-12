"""Barras con el volumen del micrófono, que ocupan la barra de escritura mientras se graba."""
from collections import deque

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

_GANANCIA = 3.0          # la voz normal queda muy por debajo del máximo del micrófono


def nivel_audio(pcm: bytes) -> float:
    """Volumen de un trozo PCM de 16 bits, de 0 (silencio) a 1."""
    if len(pcm) < 2:
        return 0.0
    muestras = memoryview(pcm[:len(pcm) // 2 * 2]).cast("h")[::8]       # basta con una de cada ocho
    return min(1.0, max(map(abs, muestras)) / 32767 * _GANANCIA)


class OndasVoz(QWidget):
    BARRAS = 64

    def __init__(self, nivel_actual, parent=None):
        super().__init__(parent)
        self._nivel_actual = nivel_actual
        self.niveles = deque([0.0] * self.BARRAS, maxlen=self.BARRAS)
        self.setMinimumHeight(40)
        self.setAccessibleName("Nivel del micrófono")
        self.reloj = QTimer(self)
        self.reloj.setInterval(60)
        self.reloj.timeout.connect(self.avanzar)

    def empezar(self) -> None:
        self.niveles.extend([0.0] * self.BARRAS)
        self.show()
        self.reloj.start()

    def parar(self) -> None:
        self.reloj.stop()
        self.hide()

    def avanzar(self) -> None:
        self.niveles.append(self._nivel_actual())
        self.update()

    def paintEvent(self, _evento) -> None:
        pintor = QPainter(self)
        pintor.setRenderHint(QPainter.Antialiasing)
        pintor.setPen(Qt.NoPen)
        paso = self.width() / self.BARRAS
        for n, nivel in enumerate(self.niveles):
            alto = max(3.0, nivel * (self.height() - 6))               # en silencio, un punto
            pintor.setBrush(QColor("#0893fa" if nivel > 0.04 else "#5f6a7d"))
            pintor.drawRoundedRect(QRectF(n * paso, (self.height() - alto) / 2, paso * 0.55, alto), 2, 2)
