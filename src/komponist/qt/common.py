"""Shared constants and small helpers for the Qt desktop UI."""
from __future__ import annotations

from PySide6.QtGui import QColor

RULER_H = 58
ROW_H = 32
BAR_W = 34
LABEL_W = 168
MIME = "application/x-komponist-range"


def color(value: str) -> QColor:
    return QColor(value)
