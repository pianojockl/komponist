"""Adapter from the core scene analysis to the Qt app's display records.

All musical analysis lives in :mod:`komponist.core.scene` and
:mod:`komponist.core.lyrics`; this module only maps those core objects to the
lightweight dataclasses painted by the widgets. No LilyPond parsing or source
guessing belongs here.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from komponist.core.parts import PartBinding, PartLayout
from komponist.core.probe import ProbeResult
from komponist.core.render import render_text
from komponist.core.scene import analyse_scene, analyse_strip

COLORS: dict[str, str] = {}
VOICE_TYPE: dict[str, str] = {}

PALETTE = [
    "#e6685a", "#2a9d8f", "#5b6ee1", "#e9a23b", "#4caf50",
    "#9b59b6", "#8e7cc3", "#6c8ebf", "#8a8f98",
]


@dataclass
class BarInfo:
    number: int
    moment: Fraction
    numerator: int
    denominator: int

    @property
    def duration(self) -> Fraction:
        return Fraction(self.numerator, self.denominator)


@dataclass
class MiniEvent:
    kind: str
    pitch: int | None
    offset: Fraction
    duration: Fraction | None


@dataclass
class BlockData:
    part: str
    bar: int
    count: int = 0
    lines: list[int] = field(default_factory=list)
    lyrics: list[str] = field(default_factory=list)
    anchors: list[tuple[int, int]] = field(default_factory=list)
    mini: list[MiniEvent] = field(default_factory=list)
    bar_duration: Fraction = Fraction(1)

    @property
    def first_lyric(self) -> str:
        return self.lyrics[0] if self.lyrics else ""


@dataclass
class PartData:
    name: str
    color: str
    voice_type: str
    blocks: dict[int, BlockData] = field(default_factory=dict)
    not_engraved: list[str] = field(default_factory=list)
    binding: PartBinding | None = None
    pitch_low: int = 60
    pitch_high: int = 72


@dataclass
class SceneData:
    title: str
    path: Path
    pdf: Path
    bars: list[BarInfo]
    parts: list[PartData]
    marks: list[tuple[int, str]]
    total: int
    line_to_block: dict[int, tuple[str, int]]
    line_col_to_block: dict[tuple[int, int], tuple[str, int]]
    lyric_count: int
    probe_seconds: float
    text: str = ""
    layout: PartLayout | None = None
    independent_timing: bool = False
    row_bars: dict[str, list[BarInfo]] = field(default_factory=dict)

    @property
    def timeline_end(self) -> Fraction:
        """Latest musical time covered by the merged or any per-row grid."""
        ends = [Fraction(0)]
        for bar in self.bars:
            ends.append(bar.moment + bar.duration)
        for bars in self.row_bars.values():
            for bar in bars:
                ends.append(bar.moment + bar.duration)
        return max(ends)


@dataclass
class StripRow:
    name: str
    color: str
    length: int
    counts: dict[int, int] = field(default_factory=dict)
    voice: str | None = None


@dataclass
class StripData:
    rows: list[StripRow]
    total: int
    meter: str
    extra_bar: int = 31
    extra_notes: int = 0
    extra_line: int | None = None
    source: Path | None = None
    title: str = ""


@dataclass
class Hotspot:
    page: int
    rect: tuple[float, float, float, float]
    line: int
    column: int


def load_scene(
    score: Path,
    pdf: Path | None = None,
    *,
    text: str | None = None,
    result: ProbeResult | None = None,
    file_texts: dict[Path, str] | None = None,
) -> SceneData:
    pdf = pdf or score.with_suffix(".pdf")
    source = text if text is not None else score.read_text(encoding="utf-8")
    started = time.monotonic()
    analysis = analyse_scene(score, text=source, result=result,
                             file_texts=file_texts)
    seconds = time.monotonic() - started if result is None else 0.0

    bars = [
        BarInfo(bar.number, bar.start, bar.numerator, bar.denominator)
        for bar in analysis.bars
    ]
    bar_by_number = {bar.number: bar for bar in analysis.bars}
    row_bars = {
        row.name: [
            BarInfo(bar.number, bar.start, bar.numerator, bar.denominator)
            for bar in row.bars
        ]
        for row in analysis.rows
    }

    parts: list[PartData] = []
    for index, row in enumerate(analysis.rows):
        color = COLORS.get(row.name, PALETTE[index % len(PALETTE)])
        part = PartData(
            row.name, color, VOICE_TYPE.get(row.name, ""),
            binding=row.binding, not_engraved=list(row.not_engraved),
            pitch_low=row.pitch_low, pitch_high=row.pitch_high,
        )
        for bar_number, core_block in row.blocks.items():
            info = bar_by_number.get(bar_number)
            if info is None:
                info = BarInfo(
                    bar_number, core_block.bar_start,
                    core_block.numerator, core_block.denominator)
            block = BlockData(
                part=row.name,
                bar=bar_number,
                count=core_block.count,
                lines=list(core_block.lines),
                lyrics=list(core_block.lyrics),
                anchors=list(core_block.anchors),
                mini=[
                    MiniEvent(event.kind, event.pitch, event.offset,
                              event.duration)
                    for event in core_block.mini
                ],
                bar_duration=Fraction(
                    core_block.numerator, core_block.denominator),
            )
            part.blocks[bar_number] = block
        parts.append(part)

    total = max(
        [analysis.total]
        + [max((bar.number for bar in row_bars_), default=0)
           for row_bars_ in row_bars.values()]
    )
    return SceneData(
        title=score.stem,
        path=score,
        pdf=pdf,
        bars=bars,
        parts=parts,
        marks=list(analysis.marks),
        total=total,
        line_to_block=dict(analysis.line_to_block),
        line_col_to_block=dict(analysis.line_col_to_block),
        lyric_count=analysis.lyric_count,
        probe_seconds=seconds,
        text=source,
        layout=analysis.layout,
        independent_timing=analysis.independent_timing,
        row_bars=row_bars,
    )


def load_strip(score: Path) -> StripData:
    analysis = analyse_strip(score)
    rows = [
        StripRow(
            name=row.name,
            color=COLORS.get(row.name, PALETTE[index % len(PALETTE)]),
            length=row.length,
            counts=dict(row.counts),
            voice=row.voice,
        )
        for index, row in enumerate(analysis.rows)
    ]
    return StripData(
        rows=rows,
        total=analysis.total,
        meter=analysis.meter,
        extra_bar=analysis.extra_bar,
        extra_notes=analysis.extra_notes,
        extra_line=analysis.extra_line,
        source=score,
        title=analysis.title,
    )


def load_hotspots(pdf: Path) -> tuple[dict[int, list[Hotspot]], int]:
    from pypdf import PdfReader

    reader = PdfReader(str(pdf))
    result: dict[int, list[Hotspot]] = {}
    pattern = re.compile(r"textedit://.*:(\d+):(\d+):(\d+)$")
    for page_index, page in enumerate(reader.pages):
        for ref in page.get("/Annots") or []:
            obj = ref.get_object()
            uri = (obj.get("/A") or {}).get("/URI")
            if not uri:
                continue
            match = pattern.match(str(uri))
            if not match:
                continue
            rect = obj.get("/Rect")
            if not rect:
                continue
            x1, y1, x2, y2 = (float(v) for v in rect)
            result.setdefault(page_index, []).append(
                Hotspot(page_index, (x1, y1, x2, y2),
                        int(match.group(1)), int(match.group(2)))
            )
    return result, len(reader.pages)


def render_preview(score: Path, text: str, output_dir: Path) -> Path:
    return render_text(score, text, output_dir=output_dir)
