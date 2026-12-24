"""Normalize a source scene's rows: pad, clip, or shift to a bar grid.

Input is a scene text (usually the strip being prepared for insertion).
Output is a plan like every other operation: the updated text, a diff, a
compile gate, and per-row bookkeeping. Nothing is written to disk here.

Semantics follow docs/PLAN.md 5.7:

- pad   — append rests from the row's end to bar ``T``, following the meter
          map (segments per meter change; bars beyond the scene's grid
          continue the last meter). Sounding content never changes.
- clip  — remove bars ``T+1…`` from a row. A note that sounds across the cut
          is refused (shrink the range instead); notes that start after it
          make the clip destructive and require ``allow_note_loss=True``.
          Engraved syllables in the removed span go with their notes.
- shift — remove or add leading rests so the row's first note lands on a
          target bar. Sounding content never changes; the row's total span
          grows or shrinks by the shift (pad afterwards to a common length).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

import ly.lex

from ..bars import bars_covered, extend_grid, span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, discover_voices
from ..parts import PartBinding, discover
from ..plan import PlanMixin
from ..probe import Part as ProbePart
from ..probe import ProbeResult, probe_text, run_probe
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    apply_patches,
    trim_trailing_trivia,
    unified_diff,
)
from ..validate import probe_checked
from .assign import (
    _event_end,
    _events,
    _lyric_tokens,
    _partial_rest,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RowChange:
    part: str
    voice: str
    old_bars: int
    new_bars: int
    action: str            # pad | clip | shift | none
    added_bars: int = 0
    removed_bars: int = 0
    old_first_content: int = 0   # 0 when the row has no notes
    new_first_content: int = 0
    removed_notes: list[str] = field(default_factory=list)
    removed_syllables: list[str] = field(default_factory=list)


@dataclass
class NormalizePlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    target_bars: int
    rows: list[RowChange]
    warnings: list[str] = field(default_factory=list)


_bars_covered = bars_covered
_extend_grid = extend_grid


def _rest_span(bars: list[Bar], start: Fraction, end: Fraction) -> str:
    """Rests covering [start, end), one command per meter change."""
    return span_rests(bars, start, end, meters="changes-anywhere")


@dataclass
class _Row:
    binding: PartBinding
    voice: str
    part: object
    length: Fraction
    old_bars: int
    first_content: int
    events: list


def _rows(source: SourceFile, result: ProbeResult, scene: Any) -> tuple[list[_Row], list[str]]:
    layout = discover(source.text)
    warnings: list[str] = []
    multi = False
    rows: list[_Row] = []
    for binding in layout.bindings:
        if not binding.voices:
            continue
        multi = multi or len(binding.voices) > 1
        voice = binding.voices[0]
        probe = next(
            (p for p in result.parts if p.staff == binding.display), None)
        events = _events(probe) if probe is not None else []
        length = result.lengths.get(voice)
        if length is None:
            length = max((e.moment + (e.duration or 0) for e in events),
                         default=Fraction(0))
        first_content = 0
        for bar in scene.bars:
            bar_end = bar.start + bar.duration
            if any(e.kind == "note" and e.moment < bar_end
                   and e.moment + (e.duration or 0) > bar.start
                   for e in events):
                first_content = bar.number
                break
        rows.append(_Row(
            binding=binding, voice=voice, part=probe, length=length,
            old_bars=_bars_covered(scene.bars, length),
            first_content=first_content, events=events,
        ))
    if multi:
        warnings.append(
            "multi-voice parts are normalized on their first voice only; "
            "the others are left untouched")
    return rows, warnings


def _pad_patch(source: SourceFile, row: _Row, bars: list[Bar],
               target_end: Fraction) -> Patch:
    block = source.block_span(row.voice)
    if block is None:
        raise SourceError(f"could not find the voice variable {row.voice}")
    last = next((e for e in reversed(row.events)
                 if e.moment + (e.duration or 0) <= row.length), None)
    if last is None:
        # A reserved, still-empty staff: the rests go inside its block,
        # before the closing brace.
        insert_at = trim_trailing_trivia(source, block[0], block[1])
    else:
        insert_at = trim_trailing_trivia(source, block[0],
                                         _event_end(source, last))
    rests = _rest_span(bars, row.length, target_end)
    return Patch(insert_at, insert_at, f" {rests} ", "pad-rests",
                 source.line_of(insert_at))


def _clip_patches(source: SourceFile, row: _Row, cut: Fraction,
                  removed_notes: list[str]) -> list[Patch]:
    """Patches removing [cut, row end), splitting a rest that crosses."""
    block = source.block_span(row.voice)
    if block is None:
        raise SourceError(f"could not find the voice variable {row.voice}")
    crossing = next(
        (e for e in row.events
         if e.moment < cut < e.moment + (e.duration or 0)), None)
    if crossing is not None and crossing.kind == "note":
        raise SourceError(
            f"{row.binding.display}: a note that starts in a kept bar sounds "
            f"across the cut at bar (line {crossing.line}); shift the cut or "
            "clip further out")
    inside = [e for e in row.events if e.moment >= cut]
    removed_notes.extend(
        f"line {e.line}" for e in inside if e.kind == "note")
    if crossing is None and not inside:
        return []
    first = crossing or inside[0]
    token = source.token_for(first)
    if token is None:
        raise SourceError(
            f"{row.binding.display}: could not locate the clip boundary")
    last_removed = inside[-1] if inside else crossing
    assert last_removed is not None
    span_end = trim_trailing_trivia(
        source, block[0], _event_end(source, last_removed))
    replacement = ""
    if crossing is not None:
        # Keep the head of the crossing rest: the rest that stays is exactly
        # as long as the bars it still covers.
        replacement = _partial_rest(cut - crossing.moment)
    return [Patch(token.pos, span_end, replacement, "clip-events",
                  source.line_of(token.pos))]


def _check_lengths(result: ProbeResult, candidate: ProbeResult, voice: str,
                   expected: Fraction, label: str) -> None:
    after = candidate.lengths.get(voice)
    before = result.lengths.get(voice)
    if after is None:
        if before is not None:
            raise SourceError(
                f"internal check: {label} voice {voice} disappeared")
        return
    if after != expected:
        raise SourceError(
            f"internal check: {label} spans {after} instead of {expected} "
            "whole notes")


def _probe_row(result_or_candidate: ProbeResult,
               display: str) -> ProbePart | None:
    return next((p for p in result_or_candidate.parts
                 if p.staff == display), None)


def plan_normalize(path: Path, target_bars: int | None = None, *,
                   allow_note_loss: bool = False, text: str | None = None,
                   timeout: int = 120) -> NormalizePlan:
    """Pad and clip every row to *target_bars* (default: the longest row)."""
    logger.info("normalize plan: %s target=%s allow_loss=%s",
                path, target_bars, allow_note_loss)
    if text is None:
        result = run_probe(path, timeout=timeout)
    else:
        result = probe_text(path, text, timeout=timeout)
    source = (SourceFile.load(path) if text is None
              else SourceFile(path, text,
                              list(ly.lex.state("lilypond").tokens(text))))
    scene = build_scene(result, voices=discover_voices(source.text) or None)
    rows, warnings = _rows(source, result, scene)
    if not rows:
        raise SourceError("no parts with voices were found")
    total = target_bars or max(row.old_bars for row in rows)
    if total < 1:
        raise SourceError("the target must be at least one bar")

    grid = _extend_grid(scene.bars, total)
    if len(grid) > len(scene.bars):
        last = scene.bars[-1]
        warnings.append(
            f"the scene grid ends at bar {len(scene.bars)}; bars beyond it "
            f"continue the last meter ({last.numerator}/{last.denominator})")
    target_end = grid[total - 1].start + grid[total - 1].duration
    cut = grid[total].start if total < len(grid) else target_end

    patches: list[Patch] = []
    changes: list[RowChange] = []
    for row in rows:
        label = row.binding.display
        if row.old_bars <= total:
            if row.old_bars < total:
                patches.append(_pad_patch(source, row, grid, target_end))
                changes.append(RowChange(
                    part=label, voice=row.voice, old_bars=row.old_bars,
                    new_bars=total, action="pad",
                    added_bars=total - row.old_bars,
                    old_first_content=row.first_content,
                    new_first_content=row.first_content))
            else:
                changes.append(RowChange(
                    part=label, voice=row.voice, old_bars=row.old_bars,
                    new_bars=total, action="none",
                    old_first_content=row.first_content,
                    new_first_content=row.first_content))
            continue

        removed_notes: list[str] = []
        removed_syllables: list[str] = []
        row_patches = _clip_patches(source, row, cut, removed_notes)
        if row.binding.lyric:
            block = source.block_span(row.binding.lyric)
            if block is not None and removed_notes:
                selected = _lyric_tokens(
                    source, block, result.lyrics, cut, row.length)
                if selected:
                    removed_syllables.extend(
                        getattr(item, "text", str(item)) for item in selected)
                    start = selected[0].pos
                    end = selected[-1].pos + len(str(selected[-1]))
                    row_patches.append(Patch(
                        start, end, "", "clip-lyrics",
                        source.line_of(start)))
        if removed_notes or removed_syllables:
            summary = (
                f"{label}: clipping to {total} bars removes "
                f"{len(removed_notes)} note event(s)"
                + (f" and {len(removed_syllables)} syllable(s)"
                   if removed_syllables else "")
                + " (source " + ", ".join(sorted(set(removed_notes))) + ")")
            if not allow_note_loss:
                raise SourceError(summary)
            warnings.append(summary)
        patches.extend(row_patches)
        changes.append(RowChange(
            part=label, voice=row.voice, old_bars=row.old_bars,
            new_bars=total, action="clip",
            removed_bars=row.old_bars - total,
            old_first_content=row.first_content,
            new_first_content=row.first_content,
            removed_notes=removed_notes,
            removed_syllables=removed_syllables))

    updated = apply_patches(source.text, patches) if patches else source.text
    if patches:
        compiled, candidate = probe_checked(
            path, source.text, updated, timeout=timeout,
            baseline_stderr=result.stderr, label="the normalized score")
    else:
        from ..compile import compile_text
        compiled = compile_text(path, updated, timeout=timeout)
        candidate = result
        for row in rows:
            change = next((c for c in changes if c.voice == row.voice), None)
            if change is None or change.action in ("none", "shift"):
                expected = row.length
            else:
                expected = target_end
            _check_lengths(result, candidate, row.voice, expected,
                           row.binding.display)
            probe_row = _probe_row(candidate, row.binding.display)
            after_notes = (sum(1 for e in probe_row.events
                               if e.kind == "note")
                           if probe_row is not None else 0)
            budget = sum(1 for e in row.events if e.kind == "note")
            if change is not None and change.action == "clip":
                budget -= len(change.removed_notes)
            if after_notes != budget:
                raise SourceError(
                    f"internal check: {row.binding.display} kept "
                    f"{after_notes} notes, expected {budget}")

    logger.info("normalize plan ok: %d patches", len(patches))
    return NormalizePlan(
        source=source,
        updated=updated,
        diff=unified_diff(source.text, updated, str(path)),
        compile=compiled,
        target_bars=total,
        rows=changes,
        warnings=warnings,
    )


def plan_shift_start(path: Path, part: str, first_content_bar: int, *,
                     text: str | None = None,
                     timeout: int = 120) -> NormalizePlan:
    """Move a row's first note to *first_content_bar* using leading rests."""
    logger.info("shift plan: %s %s -> bar %s", path, part, first_content_bar)
    if text is None:
        result = run_probe(path, timeout=timeout)
    else:
        result = probe_text(path, text, timeout=timeout)
    source = (SourceFile.load(path) if text is None
              else SourceFile(path, text,
                              list(ly.lex.state("lilypond").tokens(text))))
    scene = build_scene(result, voices=discover_voices(source.text) or None)
    rows, warnings = _rows(source, result, scene)
    row = next((r for r in rows if r.binding.display == part), None)
    if row is None or row.part is None:
        raise SourceError(f"no part called “{part}” was found")
    if not row.events or row.first_content == 0:
        raise SourceError(f"{part}: the part has no notes to shift")
    target_start = scene.bars[first_content_bar - 1].start
    first_note = next(e for e in row.events if e.kind == "note")
    delta = target_start - first_note.moment
    if delta == 0:
        raise SourceError(
            f"{part} already starts at bar {first_content_bar}")

    if delta > 0:
        # Shift later: rest of length *delta* in front of the row's first
        # event. The row's own notes are untouched.
        first_event = row.events[0]
        token = source.token_for(first_event)
        if token is None:
            raise SourceError("could not locate the row's first event")
        rests = _rest_span(scene.bars, Fraction(0), delta)
        patches = [Patch(token.pos, token.pos, f"{rests} ", "shift-pad",
                         source.line_of(token.pos))]
    else:
        # Shift earlier: remove [0, cut) from the row's front. Everything
        # removed must be rests; a crossing rest keeps only its tail.
        cut = -delta
        removed = [e for e in row.events if e.moment < cut]
        # delta < 0 guarantees cut < first_note.moment, so notes are never
        # inside the removed span; the guard keeps that invariant explicit.
        if any(e.kind == "note" and e.moment < cut for e in removed):
            raise SourceError(
                f"{part}: cannot shift to bar {first_content_bar} without "
                "removing notes")
        token = source.token_for(removed[0])
        if token is None:
            raise SourceError("could not locate the row's leading rests")
        crossing = next(
            (e for e in removed
             if e.moment + (e.duration or 0) > cut), None)
        block = source.block_span(row.voice)
        if block is None:
            raise SourceError(f"could not find the voice variable {row.voice}")
        # The trim removes the \time commands inside the rests, so the kept
        # boundary restates its own meter.
        boundary_bar = scene.bars[first_content_bar - 1]
        meter = f"\\time {boundary_bar.numerator}/{boundary_bar.denominator} "
        if crossing is not None:
            tail = next((e for e in row.events if e.moment >= cut), None)
            span_end = (source.token_for(tail).pos
                        if tail is not None else _event_end(source, crossing))
            replacement = meter + _partial_rest(
                crossing.moment + (crossing.duration or 0) - cut)
            patches = [Patch(token.pos, span_end, replacement, "shift-split",
                             source.line_of(token.pos))]
        else:
            boundary = next((e for e in row.events if e.moment >= cut), None)
            if boundary is None:
                raise SourceError("nothing to remove before the target bar")
            end_token = source.token_for(boundary)
            span_end = trim_trailing_trivia(source, block[0], end_token.pos)
            patches = [Patch(token.pos, span_end, meter, "shift-trim",
                             source.line_of(token.pos))]

    updated = apply_patches(source.text, patches)
    compiled, candidate = probe_checked(
        path, source.text, updated, timeout=timeout,
        baseline_stderr=result.stderr, label="the shifted score")
    _check_lengths(result, candidate, row.voice, row.length + delta, part)
    probe_row = _probe_row(candidate, part)
    after_notes = (sum(1 for e in probe_row.events if e.kind == "note")
                   if probe_row is not None else 0)
    before_notes = sum(1 for e in row.events if e.kind == "note")
    if after_notes != before_notes:
        raise SourceError(
            f"internal check: {part} note count went from {before_notes} "
            f"to {after_notes}")

    new_length = row.length + delta
    change = RowChange(
        part=part, voice=row.voice, old_bars=row.old_bars,
        new_bars=_bars_covered(scene.bars, new_length), action="shift",
        old_first_content=row.first_content,
        new_first_content=first_content_bar)
    logger.info("shift plan ok")
    return NormalizePlan(
        source=source, updated=updated,
        diff=unified_diff(source.text, updated, str(path)),
        compile=compiled, target_bars=row.old_bars,
        rows=[change], warnings=warnings,
    )
