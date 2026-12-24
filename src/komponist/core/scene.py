"""Scene analysis shared by the desktop app and other front ends.

The model in :mod:`komponist.core.model` is a command-line/probe model. This
module adds the presentation-oriented analysis the app needs: discovered part
rows in score order, per-bar blocks with note/rest events, lyric fragments,
click-to-source maps, and ragged/strip information. It contains no Qt import
and never parses LilyPond itself: all musical facts come from the probe, while
:mod:`komponist.core.lyrics` extracts source-only lyric text with tokens.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from .bars import bar_at, bars_covered
from .lyrics import not_engraved_words, owner_by_location
from .model import Bar, build_scene, has_independent_timing, part_voices, scene_for_staff
from .parts import PartBinding, PartLayout
from .probe import Part as ProbePart
from .probe import ProbeResult, probe_text, run_probe
from .workspace import Workspace, load_workspace


@dataclass
class SceneEvent:
    """A note/rest event projected into a bar for compact UI painting."""

    kind: str
    pitch: int | None
    offset: Fraction
    duration: Fraction | None


@dataclass
class SceneBlock:
    part: str
    bar: int
    events: list = field(default_factory=list)
    lyrics: list[str] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)
    anchors: list[tuple[int, int]] = field(default_factory=list)
    mini: list[SceneEvent] = field(default_factory=list)
    bar_start: Fraction = Fraction(0)
    bar_duration: Fraction = Fraction(1)
    numerator: int = 4
    denominator: int = 4

    @property
    def count(self) -> int:
        return sum(1 for event in self.events if event.kind == "note")


@dataclass
class SceneRow:
    name: str
    raw_staff: str
    binding: PartBinding | None
    part: ProbePart
    length: Fraction
    bars: list[Bar]
    bar_count: int
    blocks: dict[int, SceneBlock] = field(default_factory=dict)
    not_engraved: list[str] = field(default_factory=list)
    pitch_low: int = 60
    pitch_high: int = 72

    @property
    def notes(self) -> list:
        return [event for event in self.part.events
                if event.kind == "note" and event.pitch is not None]


@dataclass
class SceneAnalysis:
    title: str
    path: Path
    bars: list[Bar]
    rows: list[SceneRow]
    total: int
    marks: list[tuple[int, str]]
    line_to_block: dict[int, tuple[str, int]]
    line_col_to_block: dict[tuple[int, int], tuple[str, int]]
    lyric_count: int
    layout: PartLayout
    scene: object
    workspace: Workspace
    result: ProbeResult
    independent_timing: bool = False

    @property
    def by_name(self) -> dict[str, SceneRow]:
        return {row.name: row for row in self.rows}


@dataclass
class StripRowAnalysis:
    name: str
    raw_staff: str
    length: int
    counts: dict[int, int]
    voice: str | None
    binding: PartBinding | None


@dataclass
class StripAnalysis:
    rows: list[StripRowAnalysis]
    total: int
    meter: str
    extra_bar: int
    extra_notes: int
    extra_line: int | None
    source: Path
    title: str
    bars: list[Bar]
    result: ProbeResult
    layout: PartLayout


def _display_for(raw: ProbePart, layout: PartLayout) -> tuple[str, PartBinding | None]:
    by_display = layout.by_display()
    binding = by_display.get(raw.staff)
    if raw.staff != "-":
        return raw.staff, binding
    unnamed = [binding for binding in layout.bindings
               if binding.instrument_token is None]
    piano = [binding for binding in unnamed if "piano" in binding.part.lower()]
    candidates = piano or (unnamed if len(unnamed) == 1 else [])
    if candidates:
        binding = candidates[0]
        display = binding.display
        if display.lower() in ("piano", "pianostaff"):
            display = "Piano"
        return display, binding
    return "Piano", binding


def ordered_rows(result: ProbeResult, layout: PartLayout
                 ) -> list[tuple[ProbePart, str, PartBinding | None, str]]:
    """Probe parts in score order, with unique display names.

    Returns ``(probe_part, display_name, binding, deduplicated_name)``.
    """
    raw_parts = list(result.parts)
    resolved = {id(raw): (*_display_for(raw, layout), raw) for raw in raw_parts}
    used: set[int] = set()
    rows: list[tuple[ProbePart, str, PartBinding | None, str]] = []
    by_part = layout.by_part()
    for entry in layout.entries:
        binding = by_part.get(entry.part)
        if binding is None:
            continue
        match = next(
            (raw for raw in raw_parts
             if id(raw) not in used and resolved[id(raw)][1] is binding),
            None,
        )
        if match is None:
            continue
        used.add(id(match))
        display, resolved_binding, raw = resolved[id(match)]
        rows.append((raw, display, resolved_binding, raw.staff))
    for raw in raw_parts:
        if id(raw) in used:
            continue
        display, binding, _ = resolved[id(raw)]
        rows.append((raw, display, binding, raw.staff))

    unique: list[tuple[ProbePart, str, PartBinding | None, str]] = []
    seen: set[str] = set()
    for raw, display, binding, raw_staff in rows:
        name = display
        suffix = 2
        while name in seen:
            name = f"{display} ({suffix})"
            suffix += 1
        seen.add(name)
        unique.append((raw, name, binding, raw_staff))
    return unique


def _bar_for_moment(bars: list[Bar], moment: Fraction) -> Bar | None:
    found = bar_at(bars, moment)
    if found is not None:
        return found
    return bars[-1] if bars else None


def analyse_scene(
    score: Path,
    *,
    text: str | None = None,
    result: ProbeResult | None = None,
    file_texts: dict[Path, str] | None = None,
) -> SceneAnalysis:
    """Analyse a score from a probe result plus source discovery."""
    score = score.resolve()
    source_text = text if text is not None else score.read_text(encoding="utf-8")
    if result is None:
        result = (probe_text(score, source_text) if text is not None
                  else run_probe(score))
    workspace = load_workspace(score, source_text, file_texts=file_texts)
    layout = workspace.layout
    voices = part_voices(layout)
    scene = build_scene(result, voices=voices or None)
    bars = list(scene.bars)
    total = scene.total_bars
    independent = has_independent_timing(result)

    rows: list[SceneRow] = []
    blocks: dict[tuple[str, int], SceneBlock] = {}
    staff_to_row: dict[str, SceneRow] = {}
    for raw, name, binding, raw_staff in ordered_rows(result, layout):
        if result.staff_bars.get(raw.staff):
            row_bars = list(scene_for_staff(
                result, raw.staff, voices=voices or None).bars)
        else:
            row_bars = bars
        if not row_bars:
            row_bars = bars
        voice = binding.voices[0] if binding and binding.voices else None
        length = result.lengths.get(voice) if voice else None
        if length is None:
            length = max((e.moment + (e.duration or 0) for e in raw.events),
                         default=Fraction(0))
        row = SceneRow(
            name=name,
            raw_staff=raw_staff,
            binding=binding,
            part=raw,
            length=length,
            bars=list(row_bars),
            bar_count=bars_covered(row_bars, length),
        )
        pitches = [event.pitch for event in raw.events
                   if event.kind == "note" and event.pitch is not None]
        if pitches:
            row.pitch_low = min(pitches)
            row.pitch_high = max(pitches)

        per_bar: dict[int, list] = {}
        mini: dict[int, list[SceneEvent]] = {}
        info_by_bar: dict[int, Bar] = {}
        for event in raw.events:
            info = _bar_for_moment(row_bars, event.moment)
            if info is None:
                continue
            bar = info.number
            info_by_bar[bar] = info
            if event.kind in ("note", "rest"):
                mini.setdefault(bar, []).append(SceneEvent(
                    event.kind, event.pitch, event.moment - info.start,
                    event.duration))
            if event.kind == "note":
                per_bar.setdefault(bar, []).append(event)
        for bar in set(per_bar) | set(mini):
            events = per_bar.get(bar, [])
            info = info_by_bar.get(bar)
            if info is None:
                continue
            anchors = sorted({(e.line, e.column) for e in events if e.line})
            block = SceneBlock(
                part=name,
                bar=bar,
                events=list(events),
                lines=sorted({e.line for e in events if e.line}),
                anchors=anchors,
                mini=sorted(mini.get(bar, []), key=lambda item: item.offset),
                bar_start=info.start,
                bar_duration=info.duration,
                numerator=info.numerator,
                denominator=info.denominator,
            )
            row.blocks[bar] = block
            blocks[(name, bar)] = block
        rows.append(row)
        staff_to_row[raw_staff] = row

    # Lyric ownership comes from LilyPond's associated voice context. Fall
    # back to source-location discovery only for free-standing Lyrics contexts.
    for lyric in result.lyrics:
        lyric_row = staff_to_row.get(lyric.staff)
        if lyric_row is None:
            owner = owner_by_location(workspace, layout, lyric.file,
                                      lyric.line, lyric.column)
            if owner is not None:
                lyric_row = next((item for item in rows if item.name == owner),
                                 None)
        if lyric_row is None:
            continue
        lyric_info = _bar_for_moment(lyric_row.bars, lyric.moment)
        if lyric_info is None:
            continue
        lyric_bar = lyric_info.number
        lyric_block = lyric_row.blocks.get(lyric_bar)
        if lyric_block is None:
            lyric_block = SceneBlock(
                part=lyric_row.name, bar=lyric_bar,
                bar_start=lyric_info.start,
                bar_duration=lyric_info.duration,
                numerator=lyric_info.numerator,
                denominator=lyric_info.denominator,
            )
            lyric_row.blocks[lyric_bar] = lyric_block
            blocks[(lyric_row.name, lyric_bar)] = lyric_block
        lyric_block.lyrics.append(lyric.text)

    for row in rows:
        if row.binding is None or not row.binding.lyrics:
            continue
        engraved = sum(len(block.lyrics) for block in row.blocks.values())
        row.not_engraved = not_engraved_words(
            workspace, row.binding, engraved)

    line_to_block: dict[int, tuple[str, int]] = {}
    line_col_to_block: dict[tuple[int, int], tuple[str, int]] = {}
    for (part_name, bar), block in blocks.items():
        for line in block.lines:
            line_to_block.setdefault(line, (part_name, bar))
        for anchor in block.anchors:
            line_col_to_block.setdefault(anchor, (part_name, bar))

    # Map lyrics to their blocks for PDF click-to-source as well.
    for lyric in result.lyrics:
        lyric_row = staff_to_row.get(lyric.staff)
        if lyric_row is None:
            continue
        lyric_info = _bar_for_moment(lyric_row.bars, lyric.moment)
        if lyric_info is None:
            continue
        line_to_block.setdefault(lyric.line,
                                 (lyric_row.name, lyric_info.number))
        line_col_to_block.setdefault((lyric.line, lyric.column),
                                     (lyric_row.name, lyric_info.number))

    mark_pairs: list[tuple[int, str]] = []
    for mark in result.marks:
        mark_bar = _bar_for_moment(bars, mark.moment)
        mark_pairs.append((mark_bar.number if mark_bar else 1, mark.label))
    marks = sorted(mark_pairs, key=lambda item: item[0])

    return SceneAnalysis(
        title=score.stem,
        path=score,
        bars=bars,
        rows=rows,
        total=total,
        marks=marks,
        line_to_block=line_to_block,
        line_col_to_block=line_col_to_block,
        lyric_count=len(result.lyrics),
        layout=layout,
        scene=scene,
        workspace=workspace,
        result=result,
        independent_timing=independent,
    )


def analyse_strip(
    score: Path,
    *,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> StripAnalysis:
    """Analysis for the insert-source strip (ragged rows and extra bar)."""
    score = score.resolve()
    source_text = text if text is not None else score.read_text(encoding="utf-8")
    if result is None:
        result = (probe_text(score, source_text) if text is not None
                  else run_probe(score))
    workspace = load_workspace(score, source_text)
    layout = workspace.layout
    scene = build_scene(result, voices=part_voices(layout) or None)
    if not scene.bars:
        raise ValueError("no bars in strip source")
    bars = list(scene.bars)
    meter = bars[-1]
    bar_len = meter.duration
    rows: list[StripRowAnalysis] = []
    for raw, display, binding, raw_staff in ordered_rows(result, layout):
        counts: dict[int, int] = {}
        for event in raw.events:
            if event.kind != "note":
                continue
            info = _bar_for_moment(bars, event.moment)
            if info is not None:
                counts[info.number] = counts.get(info.number, 0) + 1
        voices = list(binding.voices) if binding else []
        lengths: list[Fraction] = []
        for voice in voices:
            if voice and result.lengths.get(voice) is not None:
                length_value = result.lengths.get(voice)
                if length_value is not None:
                    lengths.append(length_value)
        if lengths and bar_len:
            length = bars_covered(bars, max(lengths))
        else:
            length = bars[-1].number if bars else 1
        rows.append(StripRowAnalysis(
            name=display, raw_staff=raw_staff, length=length, counts=counts,
            voice=voices[0] if voices else None, binding=binding))
    total = max((row.length for row in rows),
                default=bars[-1].number if bars else 1)
    extra_row = max(rows, key=lambda row: row.length, default=None)
    extra_notes = extra_row.counts.get(total, 0) if extra_row else 0
    extra_line = None
    if extra_row is not None and extra_row.raw_staff:
        extra_part = next((part for part in result.parts
                           if part.staff == extra_row.raw_staff), None)
        if extra_part is not None:
            for event in extra_part.events:
                if event.kind != "note":
                    continue
                event_bar = _bar_for_moment(bars, event.moment)
                if event_bar is not None and event_bar.number == total:
                    extra_line = event.line
                    break
    return StripAnalysis(
        rows=rows,
        total=total,
        meter=f"{meter.numerator}/{meter.denominator}",
        extra_bar=total,
        extra_notes=extra_notes,
        extra_line=extra_line,
        source=score,
        title=score.stem,
        bars=bars,
        result=result,
        layout=layout,
    )
