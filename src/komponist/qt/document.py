"""Document state and undo snapshots for the desktop app."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtGui import QUndoCommand

from . import data as D

if TYPE_CHECKING:
    from .app import MainWindow


@dataclass
class Document:
    path: Path
    text: str
    saved_text: str
    scene: D.SceneData
    pdf: Path | None = None
    pdf_hash: str | None = None
    regenerated: Path | None = None
    extras: dict[Path, str] = field(default_factory=dict)
    saved_extras: dict[Path, str] = field(default_factory=dict)

    @property
    def dirty(self) -> bool:
        if self.text != self.saved_text:
            return True
        return any(
            text != self.saved_extras.get(path)
            for path, text in self.extras.items()
        )


class TextCommand(QUndoCommand):
    """One operation-sized snapshot of the score and staged include files."""

    def __init__(self, window: MainWindow, before: str, after: str,
                 label: str, candidate=None, *,
                 before_extras: dict[Path, str] | None = None,
                 after_extras: dict[Path, str] | None = None):
        super().__init__(label)
        self.window = window
        self.before = before
        self.after = after
        self.candidate = candidate
        self.before_extras = dict(before_extras or {})
        self.after_extras = dict(after_extras or {})
        self._first = True

    def redo(self):
        if self._first:
            self._first = False
            self.window.set_text(self.after, self.candidate,
                                 extras=self.after_extras)
        else:
            self.window.set_text(self.after, extras=self.after_extras)

    def undo(self):
        self.window.set_text(self.before, extras=self.before_extras)
