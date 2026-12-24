"""Duplicate a complete bar range within a score.

The donor bars are read from the original text and inserted after a chosen
target bar by the same insertion machinery as ``insert_bars``. Every active
voice gets its own copied fragment (including both hands of a piano), lyrics
are copied per lyric block, and relative-pitch anchors are re-established for
the inserted fragments.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..bars import span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, discover_voices, score_end
from ..plan import PlanMixin, copy_file_updates
from ..probe import Event, ProbeResult, probe_text
from ..repeats import check_fragment_constructs
from ..source import (
    SourceError,
    SourceFile,
    open_groups,
)
from ..workspace import load_workspace
from .assign import (
    _event_end,
    _event_start,
    _lyric_tokens,
    _pitch_anchor,
    _relative_argument,
    _wrap_fragment,
)
from .export import (
    _apply_insertions,
    _balance_fragment,
    _duration_insertion,
    _strip_controls,
)
from .insert import (
    _insert_symbol,
    _plan_insert,
    _Variable,
    _variable_events,
    _variables,
)

logger = logging.getLogger(__name__)


@dataclass
class DuplicateBarsPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    source_first_bar: int
    source_last_bar: int
    after_bar: int
    count: int
    numerator: int
    denominator: int
    copied_duration: Fraction
    changed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _rest_symbol(variable: _Variable, event: Event, token: Any) -> str:
    if event.kind == "skip" or variable.kind == "chord":
        return "s"
    if variable.kind == "drum":
        return "r"
    if event.kind == "rest" and (
            type(token).__name__ == "MultiMeasureRest"
            or str(token).startswith("R")):
        return "R"
    return "r"


def _gap_symbol(variable: _Variable, events: list[tuple[int, Event]],
                moment: Fraction, source: SourceFile) -> str:
    for _offset, event in events:
        if (event.moment <= moment < event.moment + (event.duration or 0)
                and event.kind in ("rest", "skip")):
            token = variable.unit.source.token_for(event)
            if token is not None:
                return _rest_symbol(variable, event, token)
    overlapping = [
        event for _offset, event in events
        if event.moment < moment and event.moment + (event.duration or 0) > moment
    ]
    if overlapping:
        event = overlapping[0]
        if event.kind in ("rest", "skip"):
            token = variable.unit.source.token_for(event)
            if token is not None:
                return _rest_symbol(variable, event, token)
    return _insert_symbol(variable, events)


def _copy_fragment(
    source: SourceFile,
    variable: _Variable,
    events: list[tuple[int, Event]],
    bars: list[Bar],
    source_start: Fraction,
    source_end: Fraction,
) -> tuple[str, list[Event], list[str]]:
    """Return ``(fragment_text, copied_notes, warnings)`` for one variable."""
    warnings: list[str] = []
    full: list[tuple[int, Event]] = []
    for offset, event in events:
        event_end = event.moment + (event.duration or 0)
        if event.moment >= source_end or event_end <= source_start:
            continue
        crosses_start = event.moment < source_start < event_end
        crosses_end = event.moment < source_end < event_end
        if (event.kind in ("note", "chord")
                and (crosses_start or crosses_end)):
            raise SourceError(
                f"{variable.name}: a note crosses the copied range "
                f"(line {event.line}); choose clean bar boundaries")
        if source_start <= event.moment and event_end <= source_end:
            full.append((offset, event))
    full.sort(key=lambda item: (item[1].moment, item[0]))
    symbol = _gap_symbol(variable, events, source_start, source)

    if not full:
        return (span_rests(bars, source_start, source_end, symbol=symbol,
                           meters="none"), [], warnings)

    first_event = full[0][1]
    last_event = full[-1][1]
    first_pos = _event_start(source, first_event)
    last_pos = _event_end(source, last_event)
    if first_pos is None:
        raise SourceError(
            f"{variable.name}: could not locate the copied events")
    check_fragment_constructs(source, first_pos, last_pos, variable.name)
    raw = source.text[first_pos:last_pos]
    duration = _duration_insertion(source, first_event, first_pos)
    if duration is not None:
        offset, value = duration
        raw = _apply_insertions(raw, [(offset, value)])
    raw = _strip_controls(
        raw, {"\\clef", "\\time", "\\key", "\\tempo", "\\mark"})
    block = variable.block
    if block is not None:
        open_at_start = open_groups(source, block, first_pos)
        open_at_end = open_groups(source, block, last_pos)
        if open_at_start or open_at_end:
            raw = _wrap_fragment(raw, open_at_start, open_at_end)
    raw = _balance_fragment(raw)

    previous_note = None
    # Events are already sorted by moment/offset; the first note at the latest
    # moment before the range is the relative reference (the first note of a
    # chord is the reference for following notes).
    previous_notes = [event for _offset, event in events
                      if event.moment < source_start and event.kind == "note"]
    if previous_notes:
        last_moment = max(event.moment for event in previous_notes)
        previous_note = next(event for event in previous_notes
                             if event.moment == last_moment)
    anchor = _pitch_anchor(source, previous_note) if previous_note else None
    if anchor is None and block is not None:
        anchor = _relative_argument(source, block)
    if anchor:
        raw = f"\\relative {anchor} {{ {raw}\n}}"

    pieces: list[str] = []
    if first_event.moment > source_start:
        leading_symbol = _gap_symbol(variable, events, source_start, source)
        leading = span_rests(bars, source_start, first_event.moment,
                             symbol=leading_symbol, meters="none")
        if leading:
            pieces.append(leading)
    pieces.append(raw)
    last_end = last_event.moment + (last_event.duration or 0)
    if last_end < source_end:
        trailing_symbol = _gap_symbol(variable, events, last_end, source)
        trailing = span_rests(bars, last_end, source_end,
                              symbol=trailing_symbol, meters="none")
        if trailing:
            pieces.append(trailing)
    copied_notes = [event for _offset, event in full
                    if event.kind == "note" and event.pitch is not None]
    return " ".join(piece for piece in pieces if piece), copied_notes, warnings


def plan_duplicate_bars(
    path: Path,
    source_first_bar: int,
    source_last_bar: int,
    after_bar: int,
    *,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> DuplicateBarsPlan:
    """Copy bars *source_first_bar*…*source_last_bar* after *after_bar*."""
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    scene = build_scene(result, voices=discover_voices(text) or None)
    if not (1 <= source_first_bar <= source_last_bar <= len(scene.bars)):
        raise SourceError("source bar range is outside the scene")
    if not (1 <= after_bar <= len(scene.bars)):
        raise SourceError("after_bar is outside the scene")
    bars = list(scene.bars)
    source_bars = bars[source_first_bar - 1:source_last_bar]
    meters = {(bar.numerator, bar.denominator) for bar in source_bars}
    if len(meters) != 1:
        raise SourceError(
            "the copied range spans more than one time signature; "
            "choose bars inside one meter")
    numerator, denominator = next(iter(meters))
    if any(bar.duration != Fraction(numerator, denominator)
           for bar in source_bars):
        raise SourceError(
            "the copied range contains a partial bar; choose complete bars")
    count = len(source_bars)
    copied_duration = Fraction(numerator, denominator) * count
    source_start = source_bars[0].start
    source_end = source_bars[-1].start + source_bars[-1].duration
    insertion_moment = bars[after_bar - 1].start + bars[after_bar - 1].duration
    total_length = max(score_end(result),
                       bars[-1].start + bars[-1].duration if bars else Fraction(0))

    workspace = load_workspace(path, text)
    variables = _variables(workspace, result)
    events_by_name: dict[str, list[tuple[int, Event]]] = {}
    for variable in variables:
        events_by_name[variable.name] = _variable_events(variable, result)

    replacements: dict[str, str] = {}
    expected_notes: list[tuple] = []
    warnings: list[str] = []
    active_names: list[str] = []
    for variable in variables:
        events = events_by_name[variable.name]
        if not events:
            continue
        active = (insertion_moment < variable.length
                  or (variable.length == total_length
                      and insertion_moment == variable.length))
        if not active:
            continue
        active_names.append(variable.name)
        fragment, copied_notes, local_warnings = _copy_fragment(
            variable.unit.source, variable, events, bars,
            source_start, source_end)
        warnings.extend(local_warnings)
        if fragment.strip():
            replacements[variable.name] = fragment
            # A voice variable can be shared by several probe parts (for
            # example a Lead sheet and an Alpha part using alphaVoice): the
            # copied fragment produces notes in every such part.
            for part in result.parts:
                for event in part.notes:
                    if not (source_start <= event.moment < source_end):
                        continue
                    token = variable.unit.source.token_for(event)
                    if (token is not None
                            and variable.start <= token.pos < variable.end):
                        expected_notes.append((
                            part.staff,
                            insertion_moment + (event.moment - source_start),
                            event.duration,
                            event.pitch,
                        ))
        del copied_notes

    bindings_by_lyric: dict[str, list] = {}
    for binding in workspace.layout.bindings:
        for lyric_name in binding.lyrics:
            bindings_by_lyric.setdefault(lyric_name, []).append(binding)

    lyric_insertions: list[tuple[str, str]] = []
    expected_lyrics: list[tuple[str, Fraction]] = []
    seen_lyrics: set[str] = set()
    for binding in workspace.layout.bindings:
        for lyric_name in binding.lyrics:
            if lyric_name in seen_lyrics:
                continue
            seen_lyrics.add(lyric_name)
            found = workspace.definition(lyric_name)
            if found is None:
                continue
            lyric_source = found[0].source
            block = lyric_source.block_span(lyric_name)
            if block is None:
                continue
            selected = _lyric_tokens(
                lyric_source, block, result.lyrics, source_start, source_end)
            if not selected:
                continue
            lyric_start = selected[0].pos
            lyric_end = selected[-1].pos + len(str(selected[-1]))
            lyric_text = lyric_source.text[lyric_start:lyric_end].strip()
            if lyric_text:
                # LilyPond attaches lyric words sequentially to notes. If the
                # target has notes after the last existing syllable and before
                # the insertion point, placeholders keep the copied syllables
                # aligned with the copied notes rather than those earlier notes.
                note_moments: set[Fraction] = set()
                for owner in bindings_by_lyric.get(lyric_name, []):
                    for voice_name in owner.voices:
                        for _offset, event in events_by_name.get(voice_name, []):
                            if event.kind == "note" and event.moment < insertion_moment:
                                note_moments.add(event.moment)
                previous_lyrics = [
                    lyric.moment for lyric in result.lyrics
                    if lyric.moment < insertion_moment
                    and (token := lyric_source.token_for(lyric)) is not None
                    and block[0] <= token.pos < block[1]
                ]
                last_lyric = max(previous_lyrics) if previous_lyrics else None
                missed = [
                    moment for moment in sorted(note_moments)
                    if last_lyric is None or moment > last_lyric
                ]
                if missed:
                    lyric_text = " ".join(["_"] * len(missed)) + " " + lyric_text
                lyric_insertions.append((lyric_name, lyric_text))
            for lyric in result.lyrics:
                if not (source_start <= lyric.moment < source_end):
                    continue
                token = lyric_source.token_for(lyric)
                if (token is not None and block[0] <= token.pos < block[1]):
                    expected_lyrics.append((
                        lyric.text,
                        insertion_moment + (lyric.moment - source_start),
                    ))

    base = _plan_insert(
        path, after_bar, count=count, numerator=numerator,
        denominator=denominator, timeout=timeout, text=text, result=result,
        replacements=replacements, lyric_insertions=lyric_insertions,
        expected_extra_notes=expected_notes,
        expected_extra_lyrics=expected_lyrics,
    )
    logger.info(
        "duplicate bars plan: copy %s-%s after %s vars=%s",
        source_first_bar, source_last_bar, after_bar, active_names,
    )
    plan = DuplicateBarsPlan(
        source=base.source,
        updated=base.updated,
        diff=base.diff,
        compile=base.compile,
        source_first_bar=source_first_bar,
        source_last_bar=source_last_bar,
        after_bar=after_bar,
        count=count,
        numerator=numerator,
        denominator=denominator,
        copied_duration=copied_duration,
        changed_variables=base.changed_variables,
        warnings=warnings + base.warnings,
    )
    copy_file_updates(base, plan)
    return plan
