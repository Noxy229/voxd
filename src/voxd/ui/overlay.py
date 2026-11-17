"""The overlay shown while dictating.

A flat capsule at the bottom of the screen: a level meter on the left, the text
on the right. No labels, no status words, no progress bar - state is carried by
what the meter is doing and by the brightness of the text.

Critical: this window must never take focus, or the injection step would type
into the overlay instead of the target field.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import QWidget

from .theme import DARK, FONT_MD, S3, S4, Palette
from .waveform import Waveform

BARS = 25              # bars in the level meter
BAR_W = 2
BAR_GAP = 2
CAPSULE_H = 48
MAX_W = 760
MIN_W = 220


class Overlay(QWidget):
    """States: idle (hidden), listening, thinking, done, problem."""

    def __init__(self, palette: Palette = DARK):
        super().__init__(None)
        self.p = palette
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        # KWin activates an ordinary xdg_toplevel even with Qt's no-focus hint.
        # Never sacrifice the dictation target to a cosmetic status surface.
        self.tray_only = (QGuiApplication.platformName() == "wayland"
                          and any(d in desktop for d in ("kde", "plasma")))
        self.state = "idle"
        self.text = ""
        self.wave = Waveform(BARS)
        self._fade = 0.18
        self._leaving = False

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool                       # no taskbar entry
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)

        self._font = QFont()
        self._font.setPixelSize(FONT_MD)
        self._fm = QFontMetrics(self._font)

        # One clock, active only while visible and moving.
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._animate)
        self._tick.setInterval(16)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.dismiss)

        self.resize(MIN_W, CAPSULE_H)

    # ------------------------------------------------------------ API

    def show_listening(self, text: str = ""):
        self.state = "listening"
        self.text = text
        self._hide_timer.stop()
        self._appear()

    def show_thinking(self, text: str = ""):
        self.state = "thinking"
        self._hide_timer.stop()
        if text:
            self.text = text
        self._appear()

    def show_done(self, text: str, hold_ms: int = 650):
        self.state = "done"
        self.text = text
        self._hide_timer.stop()
        self._appear()
        self._hide_timer.start(hold_ms)

    def show_problem(self, text: str, hold_ms: int = 2600):
        self.state = "problem"
        from ..problems import resolve
        problem = resolve(text)
        self.text = problem.title + " · " + problem.hint
        self._hide_timer.stop()
        self._appear()
        self._hide_timer.start(hold_ms)

    def push_level(self, level: float):
        self.wave.push(level)

    def set_text(self, text: str):
        if text != self.text:
            self.text = text
            self._relayout()

    def dismiss(self):
        self._hide_timer.stop()
        if not self.isVisible():
            self._tick.stop()
            self.state = "idle"
            return
        self._leaving = True
        self._tick.start()

    def hideEvent(self, event):
        self._tick.stop()
        self._hide_timer.stop()
        super().hideEvent(event)

    # ---------------------------------------------------------- Internals

    def _appear(self):
        if self.tray_only:
            return
        self._leaving = False
        self._relayout()
        if not self.isVisible():
            self._fade = 0.18
            self.show()
        if not self._tick.isActive():
            self._tick.start()

    def _relayout(self):
        meter_w = BARS * (BAR_W + BAR_GAP)
        # +2 px slack: at exactly equal widths Qt elides anyway.
        text_w = (self._fm.horizontalAdvance(self.text) + 2) if self.text else 0
        w = S4 + meter_w + S3 + text_w + S4
        w = max(MIN_W, min(MAX_W, w))

        from PySide6.QtGui import QCursor
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        w = min(w, max(1, geo.width() - 24))
        self.resize(w, CAPSULE_H)
        self.move(geo.center().x() - w // 2, geo.bottom() - CAPSULE_H - 96)

    def _animate(self):
        if self._leaving:
            self._fade = max(0, self._fade - 0.12)
            if self._fade == 0:
                self.state = "idle"
                self.hide()
                return
        else:
            self._fade = min(1.0, self._fade + 0.12)
        self.wave.step()
        self.update()
        if self.state in ("done", "problem") and self._fade == 1 and not self._leaving:
            self._tick.stop()

    # ------------------------------------------------------------ Painting

    def paintEvent(self, _e):
        p = self.p
        qp = QPainter(self)
        qp.setOpacity(self._fade)
        qp.setRenderHint(QPainter.Antialiasing, True)
        qp.setRenderHint(QPainter.TextAntialiasing, True)

        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(r, CAPSULE_H / 2, CAPSULE_H / 2)

        bg = QColor(p.bg)
        bg.setAlphaF(0.97)
        qp.fillPath(path, bg)

        border = QColor(p.line)
        border.setAlphaF(0.9)
        qp.strokePath(path, border)

        self._paint_meter(qp)
        self._paint_text(qp)
        qp.end()

    def _paint_meter(self, qp: QPainter):
        self.wave.paint(qp, QRectF(S4, 7, BARS * (BAR_W + BAR_GAP),
                                  self.height() - 14), self.p, self.state)

    def _paint_text(self, qp: QPainter):
        if not self.text:
            return
        p = self.p
        x = S4 + BARS * (BAR_W + BAR_GAP) + S3
        avail = self.width() - x - S4
        # Elide from the left: the most recent words are the ones that matter.
        shown = self._fm.elidedText(self.text, Qt.ElideRight if self.state == "problem" else Qt.ElideLeft, int(avail))

        col = QColor(p.text_dim if self.state == "listening"
                     else p.warn if self.state == "problem" else p.text)
        qp.setFont(self._font)
        qp.setPen(col)
        qp.drawText(QRectF(x, 0, avail, self.height()),
                    Qt.AlignVCenter | Qt.AlignLeft, shown)


def attach_layer_shell(win: QWidget) -> bool:
    """Register the overlay as a layer surface on wlroots compositors.

    Only there can we guarantee it stays above everything and never touches
    focus. Elsewhere Qt.Tool carries the normal case.
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        from ctypes import CDLL
        lib = CDLL("libgtk4-layer-shell.so")   # availability probe only
        _ = lib
    except OSError:
        return False
    return False  # binding to follow; Qt.Tool covers the normal case
