from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import data as D


class PdfPageWidget(QWidget):
    sourceLineClicked = Signal(int, int)

    def __init__(self, pdf_path: Path, hotspots: dict[int, list[D.Hotspot]], pages: int):
        super().__init__()
        self.pdf_path = pdf_path
        self.hotspots = hotspots
        self.pages = pages
        self.page = 0
        self.document = QPdfDocument(self)
        self.document.statusChanged.connect(self._status_changed)
        self.document.load(str(pdf_path))
        self.image = QImage()
        self._image_rect = QRectF()
        self._hover: D.Hotspot | None = None
        self._highlight_line: int | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(320, 300)
        self.render_page()

    def _status_changed(self, status) -> None:
        if status == QPdfDocument.Status.Ready:
            self.render_page()

    def load_pdf(self, pdf_path: Path, hotspots: dict[int, list[D.Hotspot]], pages: int):
        self.pdf_path = pdf_path
        self.hotspots = hotspots
        self.pages = pages
        self.page = 0
        self._hover = None
        self._highlight_line = None
        self.document = QPdfDocument(self)
        self.document.statusChanged.connect(self._status_changed)
        self.document.load(str(pdf_path))
        self.render_page()

    def render_page(self):
        if self.document.status() != QPdfDocument.Status.Ready:
            self.image = QImage()
            return
        size = self.document.pagePointSize(self.page)
        if size.width() <= 0:
            self.image = QImage()
            return
        width = 1400
        height = max(1, int(width * size.height() / size.width()))
        self.image = self.document.render(self.page, QSize(width, height))
        self.update()

    def set_page(self, page: int):
        self.page = max(0, min(self.pages - 1, page))
        self.render_page()

    def set_highlight_line(self, line: int | None):
        self._highlight_line = line
        self.update()

    def _page_rect(self) -> QRectF:
        if self.image.isNull():
            return QRectF()
        area = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        scale = min(area.width() / self.image.width(), area.height() / self.image.height())
        w = self.image.width() * scale
        h = self.image.height() * scale
        return QRectF(area.center().x() - w / 2, area.top(), w, h)

    def _hotspot_rect(self, hs: D.Hotspot) -> QRectF:
        pr = self._page_rect()
        if self.image.isNull():
            return QRectF()
        page_size = self.document.pagePointSize(self.page)
        sx = pr.width() / page_size.width()
        sy = pr.height() / page_size.height()
        x1, y1, x2, y2 = hs.rect
        return QRectF(pr.left() + x1 * sx, pr.top() + (page_size.height() - y2) * sy,
                      (x2 - x1) * sx, (y2 - y1) * sy)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#2b2b28"))
        if self.image.isNull():
            p.setPen(QColor("#cfc9bb"))
            p.drawText(self.rect(), Qt.AlignCenter, "PDF unavailable")
            p.end()
            return
        pr = self._page_rect()
        self._image_rect = pr
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.fillRect(pr, QColor("#ffffff"))
        p.drawImage(pr, self.image)
        # Highlight the line clicked/selected, and the hovered hotspot.
        for hs in self.hotspots.get(self.page, []):
            if hs.line == self._highlight_line:
                r = self._hotspot_rect(hs)
                p.fillRect(r, QColor(230, 104, 90, 90))
                p.setPen(QPen(QColor("#e6685a"), 1))
                p.drawRect(r)
            elif self._hover and hs is self._hover:
                r = self._hotspot_rect(hs)
                p.fillRect(r, QColor(255, 214, 102, 110))
                p.setPen(QPen(QColor("#e9a23b"), 1))
                p.drawRect(r)
        p.end()

    def mouseMoveEvent(self, event):
        self._hover = None
        for hs in self.hotspots.get(self.page, []):
            if self._hotspot_rect(hs).contains(event.position()):
                self._hover = hs
                break
        self.setCursor(Qt.PointingHandCursor if self._hover else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            for hs in self.hotspots.get(self.page, []):
                if self._hotspot_rect(hs).contains(event.position()):
                    self.sourceLineClicked.emit(hs.line, hs.column)
                    return
        super().mousePressEvent(event)


class PdfPanel(QWidget):
    sourceLineClicked = Signal(int, int)

    def __init__(self, scene_data: D.SceneData, pdf_path: Path,
                 hotspots: dict[int, list[D.Hotspot]], pages: int):
        super().__init__()
        self.scene_data = scene_data
        self.pdf_path = pdf_path
        self.hotspots = hotspots
        self.pages = pages
        self.widget = PdfPageWidget(pdf_path, hotspots, pages)
        self.prev = QPushButton("‹")
        self.next = QPushButton("›")
        self.label = QLabel("page 1 / 18")
        self.prev.clicked.connect(lambda: self.go(-1))
        self.next.clicked.connect(lambda: self.go(1))
        self.widget.sourceLineClicked.connect(self._clicked)

        header = QHBoxLayout()
        header.addWidget(self.prev)
        header.addWidget(self.next)
        header.addWidget(self.label)
        header.addWidget(QLabel("click a note → source"), 1)
        self.badge = QLabel("")
        self.badge.setStyleSheet("color:#a4552a;")
        header.addWidget(self.badge)

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(header)
        layout.addWidget(self.widget, 1)
        self.setLayout(layout)
        self._index_hotspots()
        self.update_label()

    def _index_hotspots(self):
        self.line_to_page: dict[int, int] = {}
        self.line_pages: dict[int, dict[int, int]] = {}
        self.position_pages: dict[tuple[int, int], list[int]] = {}
        for page, items in self.hotspots.items():
            for hotspot in items:
                self.line_to_page.setdefault(hotspot.line, page)
                counts = self.line_pages.setdefault(hotspot.line, {})
                counts[page] = counts.get(page, 0) + 1
                self.position_pages.setdefault(
                    (hotspot.line, hotspot.column), []).append(page)

    def update_label(self):
        self.label.setText(f"page {self.widget.page + 1} / {self.pages}")

    def set_stale(self, stale: bool) -> None:
        self.badge.setText(
            "· PDF is older than the source — press Regenerate" if stale else "")

    def go(self, delta: int):
        self.widget.set_page(self.widget.page + delta)
        self.update_label()

    def _page_for(self, line: int, column: int | None) -> int | None:
        pages = self.position_pages.get((line, column), []) if column is not None else []
        if not pages:
            pages = [page for page, items in self.hotspots.items()
                     if any(hotspot.line == line for hotspot in items)]
        if not pages:
            return None
        counts = self.line_pages.get(line, {})
        current = self.widget.page
        # A source position can be engraved twice (an instrument name on the
        # first page links to the staff's first note). Prefer the page that
        # carries most of this line.
        return max(set(pages),
                   key=lambda page: (counts.get(page, 0), -abs(page - current)))

    def show_source(self, line: int | None, column: int | None = None):
        if line is None:
            return
        self.widget.set_highlight_line(line)
        page = self._page_for(line, column)
        if page is not None and page != self.widget.page:
            self.widget.set_page(page)
            self.update_label()

    def set_pdf(self, pdf_path: Path, hotspots: dict[int, list[D.Hotspot]], pages: int):
        self.pdf_path = pdf_path
        self.hotspots = hotspots
        self.pages = pages
        self.widget.load_pdf(pdf_path, hotspots, pages)
        self._index_hotspots()
        self.update_label()

    def _clicked(self, line: int, column: int):
        self.widget.set_highlight_line(line)
        self.sourceLineClicked.emit(line, column)


# ---------------------------------------------------------------------------
# Inspector and window


class DummyPdf(QWidget):
    sourceLineClicked = Signal(int, int)

    def show_source(self, line, column=None):
        pass


