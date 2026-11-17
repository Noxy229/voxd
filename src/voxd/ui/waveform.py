"""Shared, logical-pixel waveform; QPainter handles the target's device ratio."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen


class Waveform:
    def __init__(self, bars=25):
        self.bars = bars
        self.target = self.level = self.phase = 0.0
        self.updated = time.monotonic()

    def push(self, rms):
        rms = float(rms)
        if not math.isfinite(rms):
            rms = 0.0
        self.target = max(0.0, min(1.0, (20 * math.log10(max(1e-5, rms)) + 60) / 60))
        self.updated = time.monotonic()

    def step(self, dt=1 / 60):
        self.phase += dt * 2.6
        target = self.target if time.monotonic() - self.updated < 0.18 else 0.0
        tau = 0.045 if target > self.level else 0.23
        self.level += (target - self.level) * (1 - math.exp(-dt / tau))

    def paint(self, qp, rect, palette, state="listening"):
        color = QColor(palette.warn if state == "problem" else palette.accent)
        qp.setPen(Qt.NoPen)
        qp.setBrush(color)
        mid = rect.center()
        if state == "done":
            qp.setBrush(Qt.NoBrush)
            qp.setPen(QPen(color, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            path = QPainterPath(QPointF(mid.x() - 7, mid.y()))
            path.lineTo(mid.x() - 2, mid.y() + 5)
            path.lineTo(mid.x() + 8, mid.y() - 6)
            qp.drawPath(path)
            return
        if state == "problem":
            qp.drawRoundedRect(QRectF(mid.x() - 1.5, mid.y() - 8, 3, 10), 1.5, 1.5)
            qp.drawEllipse(QRectF(mid.x() - 1.5, mid.y() + 5, 3, 3))
            return
        pitch = rect.width() / self.bars
        for i in range(self.bars):
            x = i / (self.bars - 1)
            envelope = math.sin(math.pi * x) ** 0.7
            if state in ("thinking", "loading"):
                amplitude = 0.16 + 0.32 * (0.5 + 0.5 * math.sin(x * 8 - self.phase))
            else:
                ripple = 0.52 + 0.48 * math.sin(x * 15 + self.phase) ** 2
                amplitude = self.level * ripple
            h = 2.5 + (rect.height() - 3) * envelope * amplitude
            color.setAlphaF(0.35 + 0.65 * envelope)
            qp.setBrush(color)
            width = max(1.5, pitch * 0.55)
            qp.drawRoundedRect(QRectF(rect.left() + (i + 0.5) * pitch - width / 2,
                                      mid.y() - h / 2, width, h), width / 2, width / 2)
