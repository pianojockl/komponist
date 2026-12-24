from __future__ import annotations

import json
import math

from PySide6.QtCore import (
    QByteArray,
    QMimeData,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QFontMetrics,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import data as D
from .common import BAR_W, LABEL_W, MIME, ROW_H, RULER_H, color


class BlockItem(QGraphicsItem):
    def __init__(self, block: D.BlockData, row: int, bar_w: int, row_h: int,
                 part_color: str, show_lyrics: bool = False,
                 show_music: bool = False,
                 pitch_low: int = 60, pitch_high: int = 72):
        super().__init__()
        self.block = block
        self.row = row
        self.bar_w = bar_w
        self.row_h = row_h
        self.part_color = part_color
        self.show_lyrics = show_lyrics
        self.show_music = show_music
        self.pitch_low = pitch_low
        self.pitch_high = pitch_high
        self.drop_state: str | None = None
        self._hover = False
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.NoButton)
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setToolTip(self._tooltip())

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, max(1, self.bar_w - 1), self.row_h - 1)

    def _tooltip(self) -> str:
        b = self.block
        bits = [f"Bar {b.bar} · {b.part} · {b.count} notes"]
        if b.lines:
            bits.append("source line " + ", ".join(map(str, b.lines)))
        if b.lyrics:
            bits.append("lyrics: " + " ".join(b.lyrics))
        return "\n".join(bits)

    def set_geometry(self, x: float, y: float, bar_w: int) -> None:
        self.prepareGeometryChange()
        self.bar_w = bar_w
        self.setPos(x, y)
        self.setToolTip(self._tooltip())
        self.update()

    def set_show_lyrics(self, value: bool) -> None:
        self.show_lyrics = value
        self.update()

    def set_show_music(self, value: bool) -> None:
        self.show_music = value
        self.update()

    def set_row_height(self, row_h: int) -> None:
        if self.row_h == row_h:
            return
        self.prepareGeometryChange()
        self.row_h = row_h
        self.update()

    # How many diatonic steps a pitch class sits above C. Sharps and flats
    # share a step with their neighbour: the sketch shows position, not
    # spelling.
    _STEPS = {0: 0, 1: 0, 2: 1, 3: 1, 4: 2, 5: 3, 6: 3, 7: 4,
              8: 4, 9: 5, 10: 5, 11: 6}

    @classmethod
    def _diatonic(cls, pitch: int) -> int:
        octave, within = divmod(pitch, 12)
        return octave * 7 + cls._STEPS[within]

    def _paint_music(self, painter: QPainter, r: QRectF, base: QColor) -> None:
        """A compact staff-like sketch of this bar's notes and rests."""
        left = r.left() + 2.5
        right = r.right() - 2.5
        if right <= left:
            return
        top = r.top() + 6
        bottom = r.bottom() - 5
        middle = (top + bottom) / 2
        gap = max(1.8, min(3.0, (bottom - top) / 8))
        painter.setPen(QPen(QColor("#9a9488"), 0.6))
        for line in range(-2, 3):
            y = middle + line * gap
            painter.drawLine(QPointF(left, y), QPointF(right, y))

        low = self._diatonic(min(self.pitch_low, self.pitch_high - 1))
        high = self._diatonic(max(self.pitch_high, self.pitch_low + 1))
        span = max(1, high - low)
        duration = self.block.bar_duration or 4
        width = right - left
        ink = base.darker(140)
        painter.setPen(QPen(ink, 0.7))
        for event in self.block.mini:
            x = left + float(event.offset / duration) * width
            if x > right + 1:
                continue
            if event.kind == "rest" or event.pitch is None:
                painter.setBrush(Qt.NoBrush)
                painter.drawLine(QPointF(x - 1.5, middle), QPointF(x + 1.5, middle))
                continue
            step = self._diatonic(event.pitch)
            y = bottom - (step - low) / span * (bottom - top)
            painter.setBrush(QBrush(ink))
            painter.drawEllipse(QPointF(x, y), 1.8, 1.3)
            if event.duration is not None and event.duration < duration:
                painter.drawLine(QPointF(x + 1.8, y - 0.5),
                                 QPointF(x + 1.8, y - 4.5))
        painter.setBrush(Qt.NoBrush)

    def set_drop(self, state: str | None) -> None:
        if self.drop_state != state:
            self.drop_state = state
            self.update()

    def hoverEnterEvent(self, event):
        self._hover = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self._hover = False
        self.update()
        super().hoverLeaveEvent(event)

    def paint(self, painter: QPainter, option, widget=None):
        r = self.boundingRect()
        painter.setRenderHint(QPainter.Antialiasing, True)
        base = color(self.part_color)
        if self.block.count == 0:
            fill = QColor("#f4f2ec")
            text_color = QColor("#c3bdb0")
        else:
            fill = base.lighter(175)
            text_color = QColor("#24231f")

        painter.setPen(Qt.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)

        if self.block.count:
            painter.setPen(QPen(base.darker(115), 1))
            painter.drawLine(r.left() + 3, r.bottom() - 3,
                             r.right() - 3, r.bottom() - 3)

        if self.show_music and self.bar_w >= 10 and self.block.mini:
            self._paint_music(painter, r, base)
        elif self.bar_w >= 14:
            text = "·"
            if self.block.count:
                text = (self.block.first_lyric
                        if (self.show_lyrics and self.block.first_lyric)
                        else str(self.block.count))
            font = QFont("Sans", 7)
            painter.setFont(font)
            painter.setPen(text_color)
            metrics = QFontMetrics(font)
            text = metrics.elidedText(text, Qt.ElideRight, int(r.width()) - 4)
            painter.drawText(r, Qt.AlignCenter, text)

        if self._hover:
            painter.setPen(QPen(QColor("#8a8478"), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)

        if self.isSelected():
            if self.bar_w >= 10:
                painter.setPen(QPen(QColor("#1d1d1b"), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(r.adjusted(1, 1, -1, -1), 2, 2)
            else:
                painter.fillRect(r, QColor(29, 29, 27, 90))

        if self.drop_state == "ok":
            painter.fillRect(r, QColor(46, 125, 50, 70))
            painter.setPen(QPen(QColor("#2e7d32"), 2))
            painter.drawRect(r.adjusted(1, 1, -1, -1))
        elif self.drop_state == "bad":
            painter.fillRect(r, QColor(179, 38, 30, 70))
            painter.setPen(QPen(QColor("#b3261e"), 2))
            painter.drawRect(r.adjusted(1, 1, -1, -1))


class RulerItem(QGraphicsItem):
    def __init__(self, total: int, bar_w: int, marks: list[tuple[int, str]],
                 meters: list[tuple[int, int, str]],
                 bars: list[D.BarInfo] | None = None,
                 timeline_end: object | None = None):
        super().__init__()
        self.total = total
        self.bar_w = bar_w
        self.marks = marks
        self.meters = meters
        self.bars = bars
        self.timeline_end = timeline_end
        self.setZValue(10)

    def _end(self) -> float:
        if self.bars is not None and self.timeline_end is not None:
            return float(self.timeline_end)
        return float(self.total)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, max(1.0, self._end() * self.bar_w), RULER_H)

    def set_zoom(self, bar_w: int) -> None:
        self.prepareGeometryChange()
        self.bar_w = bar_w
        self.update()

    def _range_span(self, start: int, end: int) -> tuple[float, float]:
        assert self.bars is not None
        matched = [bar for bar in self.bars if start <= bar.number <= end]
        if not matched:
            first = next((bar for bar in self.bars
                          if bar.number >= start), None)
            if first is None:
                return self._end() * self.bar_w, 0.0
            x = float(first.moment) * self.bar_w
            return x, 0.0
        left = min(bar.moment for bar in matched)
        right = max(bar.moment + bar.duration for bar in matched)
        return float(left) * self.bar_w, float(right - left) * self.bar_w

    def paint(self, painter: QPainter, option, widget=None):
        w = self._end() * self.bar_w
        painter.fillRect(QRectF(0, 0, w, RULER_H), QColor("#faf8f3"))
        lane = RULER_H / 3.0
        painter.setFont(QFont("Sans", 7))
        painter.setPen(QColor("#6d685c"))

        # Marks
        for index, (start, label) in enumerate(self.marks):
            if self.bars is not None:
                next_start = (self.marks[index + 1][0]
                              if index + 1 < len(self.marks) else None)
                if next_start is not None:
                    end = next_start - 1
                    x, width = self._range_span(start, end)
                else:
                    matched = [bar for bar in self.bars
                               if bar.number >= start]
                    if matched:
                        begin = min(bar.moment for bar in matched)
                        x = float(begin) * self.bar_w
                        width = (self._end() - float(begin)) * self.bar_w
                    else:
                        x, width = 0.0, 0.0
            else:
                end = self.total
                for other_start, _ in self.marks:
                    if other_start > start:
                        end = other_start - 1
                        break
                x = (start - 1) * self.bar_w
                width = (end - start + 1) * self.bar_w
            painter.fillRect(QRectF(x, 0, width, lane), QColor("#e8e2d3"))
            painter.setPen(QColor("#4a4437"))
            painter.setFont(QFont("Sans", 7, QFont.Bold))
            if width > 10:
                painter.drawText(QRectF(x + 4, 0, width - 6, lane),
                                 Qt.AlignVCenter | Qt.AlignLeft, label)
            painter.setPen(QColor("#6d685c"))

        # Meter
        for start, end, label in self.meters:
            if self.bars is not None:
                x, width = self._range_span(start, end)
            else:
                x = (start - 1) * self.bar_w
                width = (end - start + 1) * self.bar_w
            painter.fillRect(QRectF(x, lane, width, lane), QColor("#f3efe5"))
            if width > 24:
                painter.drawText(QRectF(x + 4, lane, width - 6, lane),
                                 Qt.AlignVCenter | Qt.AlignLeft, label)

        # Bar numbers
        if self.bars is not None:
            spans = [(bar.number, float(bar.moment) * self.bar_w,
                      float(bar.duration) * self.bar_w)
                     for bar in self.bars]
        else:
            spans = [(bar, (bar - 1) * self.bar_w, float(self.bar_w))
                     for bar in range(1, self.total + 1)]
        for bar, x, cell_w in spans:
            if self.bar_w >= 24 or bar == 1 or bar % 5 == 0:
                painter.drawText(QRectF(x, lane * 2, max(cell_w, 10.0), lane),
                                 Qt.AlignCenter, str(bar))
            if self.bar_w >= 12:
                painter.setPen(QColor(0, 0, 0, 18))
                painter.drawLine(QPointF(x, 0), QPointF(x, RULER_H))
                painter.setPen(QColor("#6d685c"))

        painter.setPen(QColor("#d9d5cc"))
        painter.drawLine(QPointF(0, RULER_H - 1), QPointF(w, RULER_H - 1))


class PartLabels(QWidget):
    def __init__(self, parts: list[D.PartData], row_h: int = ROW_H, ruler_h: int = RULER_H):
        super().__init__()
        self.parts = parts
        self.row_h = row_h
        self.ruler_h = ruler_h
        self.setFixedWidth(LABEL_W)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(LABEL_W, self.ruler_h + len(self.parts) * self.row_h)

    def set_row_height(self, row_h: int) -> None:
        self.row_h = row_h
        self.setFixedHeight(self.ruler_h + len(self.parts) * row_h)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#fffdf8"))
        p.setFont(QFont("Sans", 7))
        p.setPen(QColor("#8a8478"))
        for i, label in enumerate(("MARKS", "METER", "BAR")):
            p.drawText(QRectF(10, i * self.ruler_h / 3, LABEL_W - 12, self.ruler_h / 3),
                       Qt.AlignVCenter | Qt.AlignLeft, label)
        p.setPen(QColor("#d9d5cc"))
        p.drawLine(0, self.ruler_h, LABEL_W, self.ruler_h)
        p.end()

        p = QPainter(self)
        for i, part in enumerate(self.parts):
            y = self.ruler_h + i * self.row_h
            p.fillRect(QRectF(0, y, LABEL_W, self.row_h), QColor("#fffdf8"))
            p.setPen(QColor("#d9d5cc"))
            p.drawLine(0, y + self.row_h - 1, LABEL_W, y + self.row_h - 1)
            p.setBrush(color(part.color))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(11, y + self.row_h / 2), 4, 4)
            p.setPen(QColor("#24231f"))
            p.setFont(QFont("Sans", 8))
            p.drawText(QRectF(21, y, 80, self.row_h), Qt.AlignVCenter | Qt.AlignLeft, part.name)
            p.setFont(QFont("Sans", 7))
            p.setPen(QColor("#8a8478"))
            p.drawText(QRectF(100, y, 28, self.row_h), Qt.AlignVCenter | Qt.AlignLeft,
                       part.voice_type)
            if part.not_engraved:
                badge = f"{len(part.not_engraved)} extra"
                p.setBrush(QColor("#f4e4cf"))
                p.setPen(Qt.NoPen)
                tw = QFontMetrics(p.font()).horizontalAdvance(badge) + 8
                p.drawRoundedRect(QRectF(LABEL_W - tw - 6, y + 8, tw, 15), 7, 7)
                p.setPen(QColor("#8c5a2a"))
                p.drawText(QRectF(LABEL_W - tw - 6, y + 8, tw, 15), Qt.AlignCenter, badge)
        p.end()


class TimelineView(QGraphicsView):
    selectionChanged = Signal()
    rangeDropped = Signal(str, int, int, str, int)
    blockClicked = Signal(str, int)
    zoomChanged = Signal(int)

    MIN_BAR_W = 2
    MAX_BAR_W = 180
    MUSIC_ROW_H = 46

    def __init__(self):
        super().__init__()
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setRenderHint(QPainter.Antialiasing, True)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self.bar_w = BAR_W
        self.row_h = ROW_H
        self.ruler_h = RULER_H
        self.scene_data: D.SceneData | None = None
        self.blocks: dict[tuple[str, int], BlockItem] = {}
        self._bar_info: dict[str, dict[int, D.BarInfo]] = {}
        self._row_by_part: dict[str, int] = {}
        self.ruler: RulerItem | None = None
        self.show_lyrics = False
        self.show_music = False
        self._press_item: BlockItem | None = None
        self._press_pos: QPointF | None = None
        self._drag_candidate = False
        self._anchor_part: str | None = None
        self._anchor_bar: int | None = None
        self._mode: str | None = None
        self._range_origin: int | None = None

        self.scene_.selectionChanged.connect(self.selectionChanged.emit)

    # ---- data / geometry ----

    def _polymetric(self) -> bool:
        return bool(self.scene_data and self.scene_data.independent_timing)

    def _row_parts(self, part: D.PartData) -> list[D.BarInfo]:
        assert self.scene_data is not None
        return (self.scene_data.row_bars.get(part.name)
                or self.scene_data.bars)

    def _geometry(self, part: str, bar: int) -> tuple[float, int]:
        if self._polymetric():
            info = self._bar_info.get(part, {}).get(bar)
            if info is not None:
                x = float(info.moment) * self.bar_w
                width = max(1, int(round(float(info.duration) * self.bar_w)))
                return x, width
        return float((bar - 1) * self.bar_w), self.bar_w

    def _content_width(self) -> float:
        assert self.scene_data is not None
        if self._polymetric():
            return max(1.0, float(self.scene_data.timeline_end) * self.bar_w)
        return float(self.scene_data.total * self.bar_w)

    def set_data(self, scene_data: D.SceneData) -> None:
        scroll = self.horizontalScrollBar().value() if self.scene_data else 0
        self.scene_data = scene_data
        self.scene_.clear()
        self.blocks.clear()
        self._bar_info = {
            name: {bar.number: bar for bar in bars}
            for name, bars in scene_data.row_bars.items()
        }
        self._row_by_part = {
            part.name: row for row, part in enumerate(scene_data.parts)
        }
        self.ruler = RulerItem(
            scene_data.total, self.bar_w, scene_data.marks,
            self._meter_runs(scene_data),
            bars=scene_data.bars if scene_data.independent_timing else None,
            timeline_end=scene_data.timeline_end
            if scene_data.independent_timing else None)
        self.scene_.addItem(self.ruler)
        self.ruler.setPos(0, 0)

        for row, part in enumerate(scene_data.parts):
            for bar_info in self._row_parts(part):
                bar = bar_info.number
                block = part.blocks.get(bar) or D.BlockData(part.name, bar)
                x, width = self._geometry(part.name, bar)
                item = BlockItem(block, row, width, self.row_h, part.color,
                                 self.show_lyrics, self.show_music,
                                 part.pitch_low, part.pitch_high)
                item.setPos(x, self.ruler_h + row * self.row_h)
                self.scene_.addItem(item)
                self.blocks[(part.name, bar)] = item

        self.scene_.setSceneRect(
            0, 0, self._content_width(),
            self.ruler_h + len(scene_data.parts) * self.row_h)
        self.horizontalScrollBar().setValue(scroll)

    def _meter_runs(self, scene_data: D.SceneData) -> list[tuple[int, int, str]]:
        runs: list[tuple[int, int, str]] = []
        current = None
        start = 1
        for bar in scene_data.bars:
            value = (bar.numerator, bar.denominator)
            if value != current:
                if current is not None:
                    runs.append((start, bar.number - 1, f"{current[0]}/{current[1]}"))
                start, current = bar.number, value
        if current is not None:
            runs.append((start, scene_data.total, f"{current[0]}/{current[1]}"))
        return runs

    def set_zoom(self, bar_w: int, anchor: QPoint | None = None) -> None:
        if not self.scene_data:
            return
        bar_w = max(self.MIN_BAR_W, min(self.MAX_BAR_W, int(bar_w)))
        if bar_w == self.bar_w:
            return
        ratio = None
        if anchor is not None:
            scene_x = self.mapToScene(anchor).x()
            ratio = scene_x / max(1, self.bar_w)
        self.bar_w = bar_w
        for (part, bar), item in self.blocks.items():
            row = self._row_by_part.get(part, 0)
            x, width = self._geometry(part, bar)
            item.set_geometry(x, self.ruler_h + row * self.row_h, width)
        if self.ruler:
            self.ruler.set_zoom(bar_w)
        self.scene_.setSceneRect(
            0, 0, self._content_width(),
            self.ruler_h + len(self.scene_data.parts) * self.row_h)
        if ratio is not None and anchor is not None:
            self.horizontalScrollBar().setValue(int(ratio * bar_w - anchor.x()))
        self.viewport().update()
        self.zoomChanged.emit(bar_w)

    def zoom_in(self) -> None:
        center = self.viewport().rect().center()
        self.set_zoom(self._zoom_step(1.25), center)

    def zoom_out(self) -> None:
        center = self.viewport().rect().center()
        self.set_zoom(self._zoom_step(0.8), center)

    def _zoom_step(self, factor: float) -> int:
        value = self.bar_w * factor
        if factor > 1:
            target = max(self.bar_w + 1, math.ceil(value))
        else:
            target = min(self.bar_w - 1, math.floor(value))
        return max(self.MIN_BAR_W, min(self.MAX_BAR_W, target))

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.ShiftModifier:
            delta = event.angleDelta().y() or event.angleDelta().x()
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
            return
        delta = event.angleDelta().y()
        if delta:
            factor = 1.25 if delta > 0 else 0.8
            self.set_zoom(self._zoom_step(factor), event.position().toPoint())
            event.accept()
            return
        super().wheelEvent(event)

    def fit_all(self) -> None:
        if not self.scene_data:
            return
        available = max(1, self.viewport().width() - 8)
        span = (max(1.0, float(self.scene_data.timeline_end))
                if self._polymetric() else float(self.scene_data.total))
        bar_w = max(2, int(available // span))
        self.set_zoom(bar_w)
        self.resetTransform()
        self.horizontalScrollBar().setValue(0)

    def detail(self) -> None:
        self.set_zoom(BAR_W)
        self.resetTransform()

    def set_show_lyrics(self, value: bool) -> None:
        self.show_lyrics = value
        for item in self.blocks.values():
            item.set_show_lyrics(value)

    def set_show_music(self, value: bool) -> None:
        self.show_music = value
        self.row_h = self.MUSIC_ROW_H if value else ROW_H
        for (part, bar), item in self.blocks.items():
            item.set_show_music(value)
            if self.scene_data is None:
                continue
            row = self._row_by_part.get(part, 0)
            item.set_row_height(self.row_h)
            x, width = self._geometry(part, bar)
            item.set_geometry(x, self.ruler_h + row * self.row_h, width)
        if self.scene_data is not None:
            self.scene_.setSceneRect(
                0, 0, self._content_width(),
                self.ruler_h + len(self.scene_data.parts) * self.row_h)

    # ---- selection ----

    def clear_selection(self) -> None:
        self.scene_.clearSelection()

    def select_range(self, part: str, first: int, last: int) -> None:
        self.scene_.clearSelection()
        a, b = sorted((first, last))
        for bar in range(a, b + 1):
            item = self.blocks.get((part, bar))
            if item:
                item.setSelected(True)
        self.selectionChanged.emit()

    def selected_range(self) -> tuple[str, int, int] | None:
        items = [i for i in self.scene_.selectedItems() if isinstance(i, BlockItem)]
        if not items:
            return None
        part = items[0].block.part
        if any(i.block.part != part for i in items):
            return None
        bars = sorted(i.block.bar for i in items)
        return part, bars[0], bars[-1]

    def ensure_bar(self, part: str, bar: int) -> None:
        item = self.blocks.get((part, bar))
        if item:
            self.ensureVisible(item, 80, 0)

    def show_range(self, part: str, first: int, last: int) -> None:
        if not self.scene_data:
            return
        first_item = self.blocks.get((part, first))
        x = first_item.pos().x() if first_item is not None else (first - 1) * self.bar_w
        if self.bar_w >= 10:
            self.horizontalScrollBar().setValue(max(0, int(x - 2 * self.bar_w)))
        else:
            last_item = self.blocks.get((part, last))
            right = (last_item.pos().x() + last_item.bar_w
                     if last_item is not None else x + self.bar_w)
            row = self._row_by_part.get(part, 0)
            y = self.ruler_h + row * self.row_h + self.row_h / 2
            self.centerOn((x + right) / 2, y)

    # ---- mouse / drag ----

    def _item_at(self, pos) -> BlockItem | None:
        item = self.itemAt(pos)
        return item if isinstance(item, BlockItem) else None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            item = self._item_at(event.position().toPoint())
            if item:
                self.setFocus()
                block = item.block
                if event.modifiers() & Qt.ShiftModifier and self._anchor_part == block.part:
                    self.select_range(block.part, self._anchor_bar or block.bar, block.bar)
                elif item.isSelected():
                    self._press_item = item
                    self._press_pos = event.position()
                    self._drag_candidate = True
                    self._anchor_part = block.part
                    self._anchor_bar = block.bar
                else:
                    self.clear_selection()
                    item.setSelected(True)
                    self._anchor_part = block.part
                    self._anchor_bar = block.bar
                    self._range_origin = block.bar
                    self._mode = "range"
                    self.blockClicked.emit(block.part, block.bar)
                event.accept()
                return
            self.clear_selection()
            self._anchor_part = None
            self._anchor_bar = None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._mode == "range" and event.buttons() & Qt.LeftButton
                and self._anchor_part):
            item = self._item_at(event.position().toPoint())
            if item and item.block.part == self._anchor_part:
                self.select_range(self._anchor_part,
                                  self._anchor_bar or item.block.bar,
                                  item.block.bar)
                event.accept()
                return
        if (self._drag_candidate and self._press_pos is not None
                and event.buttons() & Qt.LeftButton):
            distance = (event.position() - self._press_pos).manhattanLength()
            if distance > QApplication.startDragDistance():
                self._drag_candidate = False
                self._start_drag()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._mode = None
        self._drag_candidate = False
        self._press_item = None
        super().mouseReleaseEvent(event)

    def _start_drag(self):
        selected = self.selected_range()
        if not selected:
            return
        part, start, end = selected
        if not self.scene_data:
            return
        blocks = [self.blocks[(part, b)].block for b in range(start, end + 1)
                  if (part, b) in self.blocks]
        n_lyrics = sum(len(b.lyrics) for b in blocks)
        payload = {"part": part, "start": start, "end": end}
        mime = QMimeData()
        mime.setData(MIME, QByteArray(json.dumps(payload).encode("utf-8")))

        pixmap = QPixmap(260, 44)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(QColor("#1d1d1b"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(1, 1, 258, 42), 5, 5)
        p.setPen(QColor("#f6f4ef"))
        p.setFont(QFont("Sans", 9, QFont.Bold))
        p.drawText(QRectF(12, 5, 236, 16), Qt.AlignVCenter | Qt.AlignLeft,
                   f"{end - start + 1} bars · {part}")
        p.setFont(QFont("Sans", 8))
        p.setPen(QColor("#cfc9bb"))
        p.drawText(QRectF(12, 22, 236, 16), Qt.AlignVCenter | Qt.AlignLeft,
                   f"{n_lyrics} syllables travel with the music")
        p.end()

        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(12, 20))
        drag.exec(Qt.MoveAction)
        self._clear_drop()
        self._mode = None

    def _clear_drop(self):
        for item in self.blocks.values():
            item.set_drop(None)

    def _range_is_silent(self, part: str, first: int, last: int) -> bool:
        if first < 1 or last > (self.scene_data.total if self.scene_data else 0):
            return False
        for bar in range(first, last + 1):
            item = self.blocks.get((part, bar))
            if item is None or item.block.count != 0:
                return False
        return True

    def _target(self, pos) -> tuple[str, int] | None:
        if not self.scene_data:
            return None
        p = self.mapToScene(pos)
        if p.y() < self.ruler_h:
            return None
        row = int((p.y() - self.ruler_h) // self.row_h)
        if not (0 <= row < len(self.scene_data.parts)):
            return None
        part = self.scene_data.parts[row]
        if self._polymetric():
            for info in self._row_parts(part):
                x = float(info.moment) * self.bar_w
                right = float(info.moment + info.duration) * self.bar_w
                if x <= p.x() < right:
                    return part.name, info.number
            return None
        bar = int(p.x() // self.bar_w) + 1
        if not (1 <= bar <= self.scene_data.total):
            return None
        return part.name, bar

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if not event.mimeData().hasFormat(MIME):
            super().dragMoveEvent(event)
            return
        try:
            payload = json.loads(bytes(event.mimeData().data(MIME)).decode("utf-8"))
        except Exception:
            return
        target = self._target(event.position().toPoint())
        self._clear_drop()
        if not target:
            event.ignore()
            return
        target_part, target_bar = target
        start, end = payload["start"], payload["end"]
        delta = target_bar - start
        a, b = start + delta, end + delta
        if a < 1 or b > self.scene_data.total:
            event.ignore()
            return
        if target_part == payload["part"] and not (a > end or b < start):
            event.ignore()
            return
        ok = self._range_is_silent(target_part, a, b)
        for bar in range(a, b + 1):
            item = self.blocks.get((target_part, bar))
            if item is not None:
                item.set_drop("ok" if ok else "bad")
        event.setDropAction(Qt.MoveAction if ok else Qt.IgnoreAction)
        event.setAccepted(ok)
        self.setCursor(Qt.DragCopyCursor if ok else Qt.ForbiddenCursor)

    def dropEvent(self, event):
        if not event.mimeData().hasFormat(MIME):
            super().dropEvent(event)
            return
        payload = json.loads(bytes(event.mimeData().data(MIME)).decode("utf-8"))
        target = self._target(event.position().toPoint())
        if not target:
            event.ignore()
            self._clear_drop()
            return
        target_part, target_bar = target
        delta = target_bar - payload["start"]
        a, b = payload["start"] + delta, payload["end"] + delta
        same_part_overlap = (
            target_part == payload["part"]
            and not (a > payload["end"] or b < payload["start"]))
        ok = (not same_part_overlap
              and self._range_is_silent(target_part, a, b))
        if ok:
            event.acceptProposedAction()
            self.rangeDropped.emit(payload["part"], payload["start"],
                                   payload["end"], target_part, a)
        else:
            event.setAccepted(False)
            event.ignore()
        self._clear_drop()
        self.unsetCursor()

    def dragLeaveEvent(self, event):
        self._clear_drop()
        self.unsetCursor()
        super().dragLeaveEvent(event)

    def keyPressEvent(self, event):
        if not self.scene_data:
            return super().keyPressEvent(event)
        selected = self.selected_range()
        if selected:
            part, first, last = selected
        else:
            part, first, last = self.scene_data.parts[0].name, 1, 1
        part_index = next(i for i, p in enumerate(self.scene_data.parts) if p.name == part)
        if event.key() in (Qt.Key_Left, Qt.Key_Right):
            delta = -1 if event.key() == Qt.Key_Left else 1
            new_first = max(1, min(self.scene_data.total, first + delta))
            new_last = new_first
            if event.modifiers() & Qt.ShiftModifier:
                new_last = max(first, min(self.scene_data.total, last + delta))
                new_first = first if event.key() == Qt.Key_Right else new_first
            self.select_range(part, new_first, new_last)
            self.ensure_bar(part, new_last)
            event.accept()
            return
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            delta = -1 if event.key() == Qt.Key_Up else 1
            new_index = max(0, min(len(self.scene_data.parts) - 1, part_index + delta))
            new_part = self.scene_data.parts[new_index].name
            self.select_range(new_part, first, last)
            self.ensure_bar(new_part, first)
            event.accept()
            return
        super().keyPressEvent(event)


class TimelinePanel(QWidget):
    def __init__(self, scene_data: D.SceneData):
        super().__init__()
        self.scene_data = scene_data
        self.view = TimelineView()
        self.labels = PartLabels(scene_data.parts)
        self.view.set_data(scene_data)
        self.labels.setFixedHeight(RULER_H + len(scene_data.parts) * ROW_H)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.labels, 0, Qt.AlignTop)
        row.addWidget(self.view, 1)
        self.setLayout(row)

    def fit_all(self):
        self.view.fit_all()

    def detail(self):
        self.view.detail()

    def show_lyrics(self, value: bool):
        self.view.set_show_lyrics(value)

    def show_music(self, value: bool):
        self.view.set_show_music(value)
        self.labels.set_row_height(self.view.row_h)
        self.setFixedHeight(
            RULER_H + len(self.scene_data.parts) * self.view.row_h + 26)


# ---------------------------------------------------------------------------
# Source strip


class StripWidget(QWidget):
    selectionChanged = Signal()

    def __init__(self, strip: D.StripData):
        super().__init__()
        self.strip = strip
        self.mode = "raw"
        self.pending_clip = False
        self.extra = max(strip.rows, key=lambda r: r.length)
        self.short = max((r.length for r in strip.rows if r is not self.extra),
                         default=self.extra.length)
        self.setFixedHeight(270)

        self.table = QTableWidget(len(strip.rows), strip.total)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectColumns)
        self.table.setFocusPolicy(Qt.ClickFocus)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setMinimumSectionSize(14)
        self.table.horizontalHeader().setDefaultSectionSize(24)
        self.table.horizontalHeader().setFixedHeight(20)
        self.table.verticalHeader().setFixedWidth(140)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        for c in range(strip.total):
            self.table.setHorizontalHeaderItem(c, QTableWidgetItem(
                str(c + 1) if (c + 1) == 1 or (c + 1) % 5 == 0 else ""))
            self.table.setColumnWidth(c, 24)
        self.table.setVerticalHeaderLabels([f"{r.name} · {r.length}" for r in strip.rows])

        self.pad_button = QPushButton(f"Pad to {strip.total} (safe)")
        self.clip_button = QPushButton(f"Clip to {self.short} (destructive)")
        self.reset_button = QPushButton("Reset")
        self.pad_button.clicked.connect(self.pad)
        self.clip_button.clicked.connect(self.clip)
        self.reset_button.clicked.connect(self.reset)
        self.warning = QLabel("")
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet("color:#8c2f2a;")
        self.status = QLabel("")
        self.status.setStyleSheet("color:#4a4437;")
        self.selection_label = QLabel("")
        self.selection_label.setStyleSheet("color:#4a4437;")

        buttons = QHBoxLayout()
        buttons.addWidget(self.pad_button)
        buttons.addWidget(self.clip_button)
        buttons.addWidget(self.reset_button)
        buttons.addWidget(self.status, 1)
        buttons.addWidget(self.selection_label)

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(self.warning)
        self.setLayout(layout)
        self.render()
        self._update_selection_label()

    def _selection_changed(self):
        self._update_selection_label()
        self.selectionChanged.emit()

    def _update_selection_label(self):
        bars = self.selected_bars()
        self.selection_label.setText(
            f"Selected source bars {bars[0]}–{bars[1]}" if bars else "No source bars selected")

    def selected_bars(self) -> tuple[int, int] | None:
        columns = sorted({index.column() for index in self.table.selectedIndexes()})
        if not columns:
            return None
        return columns[0] + 1, columns[-1] + 1

    def select_bars(self, first: int, last: int) -> None:
        from PySide6.QtWidgets import QTableWidgetSelectionRange

        if not self.strip.rows or self.strip.total <= 0:
            return
        first = max(1, min(self.strip.total, first))
        last = max(first, min(self.strip.total, last))
        self.table.clearSelection()
        self.table.setRangeSelected(
            QTableWidgetSelectionRange(
                0, first - 1, len(self.strip.rows) - 1, last - 1),
            True,
        )
        self._update_selection_label()

    def _cell(self, row: int, col: int, text: str, bg: str, fg: str = "#24231f"):
        item = QTableWidgetItem(text)
        item.setTextAlignment(Qt.AlignCenter)
        item.setBackground(QColor(bg))
        item.setForeground(QColor(fg))
        self.table.setItem(row, col, item)

    def render(self):
        extra_bar = self.strip.extra_bar
        for r, row in enumerate(self.strip.rows):
            for c in range(self.strip.total):
                bar = c + 1
                if row is self.extra and bar == extra_bar and self.mode == "clip":
                    self._cell(r, c, "", "#faf8f3", "#c3bdb0")
                    continue
                if bar > row.length and not (
                        row is not self.extra and bar == extra_bar
                        and self.mode == "pad"):
                    self._cell(r, c, "—", "#f0ede6", "#bdb6a8")
                    continue
                if row is self.extra and bar == extra_bar:
                    self._cell(r, c, str(row.counts.get(extra_bar, 0)), "#f2b8b2", "#6b1f1a")
                    continue
                n = row.counts.get(bar, 0)
                base = color(row.color)
                self._cell(r, c, str(n) if n else "·", base.lighter(185).name(),
                           "#24231f" if n else "#b8b2a5")
        self.table.setVerticalHeaderLabels([f"{r.name} · {r.length}" for r in self.strip.rows])

        if self.mode == "raw":
            lengths = " · ".join(f"{r.name} {r.length}" for r in self.strip.rows)
            self.status.setText(f"Ragged: {lengths} bars")
            self.warning.setText("")
        elif self.mode == "pad":
            self.status.setText(
                f"Padded: all rows {self.strip.total} bars · "
                "rests added to short rows")
            self.warning.setText("")
        else:
            self.status.setText(
                f"Clipped: all rows {self.short} bars · "
                f"{self.extra.name} bar {self.strip.extra_bar} removed")
            source = f", source line {self.strip.extra_line}" if self.strip.extra_line else ""
            self.warning.setText(
                f"{self.extra.name} bar {self.strip.extra_bar} contained "
                f"{self.strip.extra_notes} sounding notes{source}. "
                "This is a destructive choice, not a rest.")
        self.clip_button.setEnabled(self.mode != "clip")

    def pad(self):
        self.mode = "pad"
        self.pending_clip = False
        self.render()

    def clip(self):
        if not self.pending_clip:
            self.pending_clip = True
            source = f", source line {self.strip.extra_line}" if self.strip.extra_line else ""
            self.warning.setText(
                f"{self.extra.name} bar {self.strip.extra_bar} has "
                f"{self.strip.extra_notes} sounding notes{source}. "
                f"Click “Clip to {self.short}” again to confirm.")
            return
        self.mode = "clip"
        self.pending_clip = False
        self.render()

    def reset(self):
        self.mode = "raw"
        self.pending_clip = False
        self.render()


# ---------------------------------------------------------------------------
# PDF


