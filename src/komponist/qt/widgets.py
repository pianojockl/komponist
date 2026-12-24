from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import data as D


class Inspector(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.setOpenExternalLinks(False)
        self.setHtml("<p style='color:#8a8478'>Click a block or drag a range. "
                     "Drag a selected range onto another row to preview a move; "
                     "the edit stays in memory until you save.</p>")

    def show_block(self, part_name: str, first: int, last: int, scene_data: D.SceneData):
        part = next(p for p in scene_data.parts if p.name == part_name)
        blocks = [part.blocks.get(b) or D.BlockData(part_name, b) for b in range(first, last + 1)]
        count = sum(b.count for b in blocks)
        lyrics = [w for b in blocks for w in b.lyrics]
        lines = sorted({n for b in blocks for n in b.lines})
        title = f"{part_name} · bar {first}" + ("" if first == last else f"–{last}")
        html = [f"<h3 style='margin:4px 0'>{title}</h3>",
                f"<p><b>{count}</b> notes · <b>{len(lyrics)}</b> engraved syllables</p>"]
        if lines:
            html.append("<p style='color:#6d685c'>source line " +
                        ", ".join(map(str, lines[:12])) + ("…" if len(lines) > 12 else "") + "</p>")
        if lyrics:
            html.append("<p style='line-height:1.3'>" + " · ".join(lyrics[:60]) +
                        (" …" if len(lyrics) > 60 else "") + "</p>")
        if part.not_engraved:
            tail = " ".join(part.not_engraved[:18])
            html.append(f"<hr><p style='color:#8c5a2a'><b>{len(part.not_engraved)} source "
                        f"syllables are not engraved in this voice.</b><br>{tail} …</p>")
        html.append("<hr><p style='color:#8a8478'>Edits are in memory · "
                    "Save writes the source · Regenerate rebuilds the PDF.</p>")
        self.setHtml("".join(html))


class EmptyState(QWidget):
    openRequested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        title = QLabel("Komponist")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size:26px; color:#3b372e;")
        hint = QLabel("Open a LilyPond score to begin.\n"
                      "Edits stay in memory until you save; the PDF is rebuilt on demand.")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color:#6d685c; line-height:1.4")
        open_button = QPushButton("Open score…")
        open_button.setMinimumWidth(160)
        open_button.clicked.connect(self.openRequested.emit)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(open_button)
        row.addStretch(1)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addSpacing(12)
        layout.addLayout(row)
        layout.addStretch(2)


class EmptyPdf(QWidget):
    sourceLineClicked = Signal(int, int)

    def __init__(self, message: str):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        label = QLabel(message)
        label.setAlignment(Qt.AlignCenter)
        label.setWordWrap(True)
        label.setStyleSheet("color:#8a8478;")
        layout.addWidget(label)
        layout.addStretch(2)

    def show_source(self, line: int, column: int | None = None) -> None:
        pass

    def set_stale(self, stale: bool) -> None:
        pass

