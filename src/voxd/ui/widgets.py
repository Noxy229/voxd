"""Small reusable building blocks.

Everything here defers to theme.py. No widget carries its own colours or radii -
that is how a design system falls apart.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .theme import S1, S2, S3, S4, Palette


def label(text: str, role: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setTextFormat(Qt.PlainText)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    if wrap:
        # Let layouts use heightForWidth without expanding paragraphs into
        # the spare vertical space reserved for the page spacer.
        lb.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        lb.setMinimumWidth(0)
    lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lb


def rule() -> QFrame:
    f = QFrame()
    f.setProperty("role", "rule")
    f.setFixedHeight(1)
    return f


def spacer(h: int = 0) -> QWidget:
    w = QWidget()
    if h:
        w.setFixedHeight(h)
    else:
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
    return w


class Card(QFrame):
    """A surface. Optionally clickable, in which case it emits `clicked`."""

    clicked = Signal()

    def __init__(self, selectable: bool = False):
        super().__init__()
        self.setProperty("role", "card")
        self.setProperty("selected", "false")
        self._selectable = selectable
        if selectable:
            self.setCursor(Qt.PointingHandCursor)
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(S4, S3, S4, S3)
        self.box.setSpacing(S1)

    def set_selected(self, on: bool):
        self.setProperty("selected", "true" if on else "false")
        # Qt does not re-evaluate stylesheet property selectors on its own.
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, e):
        if self._selectable and e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class KeyValue(QWidget):
    """Two columns with a fixed left column, so values line up vertically."""

    def __init__(self, key_width: int = 150):
        super().__init__()
        self.kw = key_width
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(S2)

    def add(self, key: str, value: str, value_role: str = ""):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(S3)
        k = label(key, "caption", wrap=True)
        k.setFixedWidth(self.kw)
        k.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v = label(value, value_role, wrap=True)
        h.addWidget(k)
        h.addWidget(v, 1)
        self.box.addWidget(row)
        return row


class LevelMeter(QWidget):
    """The overlay waveform, also used by the microphone test."""

    def __init__(self, palette: Palette, bars: int = 40):
        super().__init__()
        from .waveform import Waveform
        self.p = palette
        self.wave = Waveform(bars)
        self.setFixedHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._tick = QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._animate)

    def push(self, level: float):
        self.wave.push(level)
        if self.isVisible():
            self._tick.start()

    def _animate(self):
        self.wave.step()
        self.update()
        if self.wave.level < 0.001 and self.wave.target == 0:
            self._tick.stop()
        # Stale microphone feeds decay to silence, then stop completely.
        import time
        if time.monotonic() - self.wave.updated > 2:
            self._tick.stop()

    def reset(self):
        self.wave.level = self.wave.target = 0
        self._tick.stop()
        self.update()

    def hideEvent(self, event):
        self._tick.stop()
        super().hideEvent(event)

    def paintEvent(self, _e):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.Antialiasing)
        self.wave.paint(qp, QRectF(0, 2, self.width(), self.height() - 4), self.p)
        qp.end()


class Badge(QLabel):
    """A small tag, e.g. "measured" or "estimated"."""

    def __init__(self, text: str, palette: Palette, strong: bool = False):
        super().__init__(text)
        col = palette.accent if strong else palette.text_faint
        self.setStyleSheet(
            f"color: {col}; font-size: 11px; border: 1px solid {col};"
            f"border-radius: 3px; padding: 1px 5px;")
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Maximum)
