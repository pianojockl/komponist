"""Delete a complete bar range from every active voice and lyric block."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..bars import span_rests
from ..compile import CompileResult
from ..model import build_scene, discover_voices, part_voices
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..plan import PlanMixin
from ..probe import Event, ProbeResult, probe_text
from ..repeats import check_fragment_constructs
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    open_groups,
    trim_trailing_trivia,
    unified_diff,
)
from ..workspace import load_workspace
from .assign import (
    _chord_bounds,
    _event_end,
    _event_start,
    _lyric_tokens,
    _pitch_of_anchor,
    _relative_argument,
    _relative_note_text,
    _source_pitch_anchor_patch,
    _structurally_balanced,
)
from .insert import (
    _advance_over_closers,
    _duration_anchor_patch,
    _insert_symbol,
    _tie_after,
    _Variable,
    _variable_events,
    _variables,
)

logger = logging.getLogger(__name__)

_TRIVIA = {"Space", "Newline", "LineComment", "BlockComment"}


@dataclass
class DeleteBarsPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    first_bar: int
    last_bar: int
    deleted_duration: Fraction
    changed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidate: ProbeResult | None = None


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


def _note_list(result: ProbeResult, start: Fraction, end: Fraction,
               shift: Fraction) -> list[tuple]:
    found: list[tuple] = []
    for part in result.parts:
        for event in part.notes:
            if start <= event.moment < end:
                continue
            moved = event.moment + shift if event.moment >= end else event.moment
            found.append((part.staff, moved, event.duration, event.pitch))
    found.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return found


def _lyric_list(result: ProbeResult, start: Fraction, end: Fraction,
                shift: Fraction) -> list[tuple[str, Fraction]]:
    found: list[tuple[str, Fraction]] = []
    for lyric in result.lyrics:
        if start <= lyric.moment < end:
            continue
        moved = lyric.moment + shift if lyric.moment >= end else lyric.moment
        found.append((lyric.text, moved))
    found.sort(key=lambda item: (item[1], item[0]))
    return found


def _mark_list(result: ProbeResult, start: Fraction, end: Fraction,
               shift: Fraction) -> list[tuple[str, Fraction]]:
    found: list[tuple[str, Fraction]] = []
    for mark in result.marks:
        if start <= mark.moment < end:
            continue
        moved = mark.moment + shift if mark.moment >= end else mark.moment
        found.append((mark.label, moved))
    found.sort(key=lambda item: (item[1], item[0]))
    return found


def _expand_lyric_span(source: SourceFile, selected: list) -> tuple[int, int]:
    """Span covering selected lyric tokens plus neighbouring hyphen/extender."""
    tokens = source.tokens
    first_pos = min(token.pos for token in selected)
    last_end = max(token.pos + len(str(token)) for token in selected)
    first_index = next((i for i, token in enumerate(tokens)
                        if token.pos == first_pos), None)
    last_index = next((i for i, token in enumerate(tokens)
                       if token.pos + len(str(token)) == last_end), None)
    start, end = first_pos, last_end
    if first_index is not None:
        cursor = first_index - 1
        while cursor >= 0 and type(tokens[cursor]).__name__ in _TRIVIA:
            cursor -= 1
        if (cursor >= 0
                and type(tokens[cursor]).__name__ in
                ("LyricHyphen", "LyricExtender")):
            start = tokens[cursor].pos
    if last_index is not None:
        cursor = last_index + 1
        while cursor < len(tokens) and type(tokens[cursor]).__name__ in _TRIVIA:
            cursor += 1
        if (cursor < len(tokens)
                and type(tokens[cursor]).__name__ in
                ("LyricHyphen", "LyricExtender")):
            end = tokens[cursor].pos + len(str(tokens[cursor]))
    return start, end


def _pitch_anchor_patches(
    source: SourceFile,
    result: ProbeResult,
    variable: _Variable,
    right_note: Event,
    previous_note: Event | None,
) -> list[Patch]:
    """Re-spell the first kept note/chord after a deleted range.

    Deleting notes changes LilyPond's ``\\relative`` reference; without this
    the next kept note would silently sound in another octave.
    """
    token = source.token_for(right_note)
    if token is None or right_note.kind != "note" or right_note.pitch is None:
        return []
    reference = (previous_note.pitch
                 if previous_note is not None and previous_note.pitch is not None
                 else None)
    if reference is None and variable.block is not None:
        argument = _relative_argument(source, variable.block)
        reference = _pitch_of_anchor(argument) if argument else None
    if reference is None:
        return []
    tokens = source.tokens
    index = next((i for i, candidate in enumerate(tokens)
                  if candidate is token), None)
    if index is None:
        return []
    bounds = _chord_bounds(tokens, index)
    if bounds is None:
        patch = _source_pitch_anchor_patch(source, right_note, reference)
        return [patch] if patch is not None else []
    chord_start, chord_end = bounds
    part = next((item for item in result.parts
                 if item.staff == right_note.staff), None)
    pitch_by_pos: dict[int, int] = {}
    if part is not None:
        for event in part.events:
            if (event.kind == "note" and event.pitch is not None
                    and event.moment == right_note.moment):
                event_token = source.token_for(event)
                if event_token is not None:
                    pitch_by_pos[event_token.pos] = event.pitch
    patches: list[Patch] = []
    running = reference
    for candidate in tokens[chord_start:chord_end + 1]:
        if type(candidate).__name__ != "Note":
            continue
        pitch = pitch_by_pos.get(candidate.pos)
        if pitch is None:
            continue
        replacement = _relative_note_text(str(candidate), pitch, running)
        if replacement and replacement != str(candidate):
            end = candidate.pos + len(str(candidate))
            patches.append(Patch(
                candidate.pos, end, replacement, "pitch-anchor",
                source.line_of(candidate.pos)))
        running = pitch
    return patches


def plan_delete_bars(
    path: Path,
    first_bar: int,
    last_bar: int,
    *,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> DeleteBarsPlan:
    """Delete bars *first_bar*…*last_bar* from every active voice and lyric.

    Notes/ties/chords crossing either boundary and tuplet/simultaneous groups
    crossing a boundary are refused. Rest and skip events crossing a boundary
    are split and shortened. Later notes, lyrics and rehearsal marks shift
    earlier by exactly the deleted duration; the meter after the deleted range
    is restored when the range contained a meter change.
    """
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    scene = build_scene(result, voices=discover_voices(text) or None)
    if not (1 <= first_bar <= last_bar <= len(scene.bars)):
        raise SourceError("bar range is outside the scene")
    bars = list(scene.bars)
    deleted_bars = bars[first_bar - 1:last_bar]
    deletion_start = deleted_bars[0].start
    deletion_end = deleted_bars[-1].start + deleted_bars[-1].duration
    deleted_duration = deletion_end - deletion_start

    workspace = load_workspace(path, text)
    variables = _variables(workspace, result)

    next_bar = bars[last_bar] if last_bar < len(bars) else None
    prev_meter = ((bars[first_bar - 2].numerator,
                   bars[first_bar - 2].denominator)
                  if first_bar > 1
                  else (bars[0].numerator, bars[0].denominator))
    next_meter = ((next_bar.numerator, next_bar.denominator)
                  if next_bar is not None else None)
    needs_meter = (next_meter is not None and next_meter != prev_meter)

    affected: list[tuple[_Variable, list[tuple[int, Event]]]] = []
    for variable in variables:
        if variable.length <= deletion_start:
            continue
        events = _variable_events(variable, result)
        if not events:
            raise SourceError(
                f"cannot locate a bar boundary inside {variable.name}; "
                "this score uses a construct the delete operation does not model")
        affected.append((variable, events))
    if not affected:
        raise SourceError("no active timed voice spans this bar range")

    time_target = next(
        (variable.name for variable, events in affected
         if variable.kind == "voice" and _insert_symbol(variable, events) != "s"),
        None,
    )
    if time_target is None:
        time_target = affected[0][0].name

    accumulator = PatchAccumulator(workspace, text)
    warnings: list[str] = []
    for variable, events in affected:
        eval_source = variable.unit.source
        unit_path = variable.unit.path.resolve()
        touched: list[tuple[int, Event]] = []
        crossing_start: tuple[int, Event] | None = None
        crossing_end: tuple[int, Event] | None = None
        for offset, event in events:
            if event.file is not None:
                try:
                    if Path(event.file).resolve() != unit_path:
                        continue
                except OSError:
                    continue
            event_end = event.moment + (event.duration or 0)
            if event.moment >= deletion_end or event_end <= deletion_start:
                continue
            crosses_start = event.moment < deletion_start < event_end
            crosses_end = event.moment < deletion_end < event_end
            if event.kind in ("note", "chord") and (crosses_start or crosses_end):
                raise SourceError(
                    f"{variable.name}: a note crosses the deletion boundary "
                    f"(line {event.line}); choose another bar range")
            if crosses_start and event.kind not in ("note", "chord"):
                crossing_start = (offset, event)
            if crosses_end and event.kind not in ("note", "chord"):
                crossing_end = (offset, event)
            touched.append((offset, event))
        if not touched:
            raise SourceError(
                f"{variable.name}: no events found in bars "
                f"{first_bar}–{last_bar}; cannot delete safely")
        touched.sort(key=lambda item: (item[1].moment, item[0]))
        first_touched = touched[0][1]
        last_touched = touched[-1][1]
        block = variable.block
        limit = block[1] if block is not None else variable.end

        # The kept event before and after the deleted bar range.
        previous_kept: Event | None = None
        for _offset, event in events:
            if (event.moment + (event.duration or 0) <= deletion_start
                    and (crossing_start is None
                         or event is not crossing_start[1])):
                previous_kept = event
        if (previous_kept is not None and previous_kept.kind == "note"
                and _tie_after(eval_source, previous_kept)):
            raise SourceError(
                f"{variable.name}: a tie crosses the deletion start "
                f"(line {previous_kept.line}); choose another bar range")
        if last_touched.kind == "note" and _tie_after(eval_source, last_touched):
            raise SourceError(
                f"{variable.name}: a tie crosses the deletion end "
                f"(line {last_touched.line}); choose another bar range")

        right_event = next(
            (event for _offset, event in events
             if event.moment >= deletion_end
             and not (crossing_end is not None
                      and event is crossing_end[1])),
            None,
        )

        if crossing_start is not None:
            token = eval_source.token_for(crossing_start[1])
            if token is None:
                raise SourceError(
                    f"{variable.name}: could not locate the rest at line "
                    f"{crossing_start[1].line}")
            span_start = token.pos
        elif previous_kept is not None:
            offset = _event_end(eval_source, previous_kept)
            span_start = _advance_over_closers(eval_source, offset, limit)
        else:
            position = _event_start(eval_source, first_touched)
            if position is None:
                raise SourceError(
                    f"{variable.name}: could not locate the first deleted event "
                    f"at line {first_touched.line}")
            span_start = position

        if right_event is None:
            span_end = trim_trailing_trivia(eval_source, span_start, limit)
        else:
            offset = _event_end(eval_source, last_touched)
            if crossing_end is not None and last_touched is crossing_end[1]:
                span_end = offset
            else:
                span_end = _advance_over_closers(eval_source, offset, limit)
        if span_end <= span_start:
            raise SourceError(
                f"{variable.name}: empty source region for the deleted bars")
        check_fragment_constructs(
            eval_source, span_start, span_end, variable.name)
        if block is not None and open_groups(eval_source, block, span_start):
            raise SourceError(
                f"{variable.name}: the deletion starts inside a tuplet or "
                "simultaneous group; choose another bar range")
        if block is not None and open_groups(eval_source, block, span_end):
            raise SourceError(
                f"{variable.name}: the deletion ends inside a tuplet or "
                "simultaneous group; choose another bar range")

        pieces: list[str] = []
        if crossing_start is not None:
            cross_event = crossing_start[1]
            token = eval_source.token_for(cross_event)
            if token is None:
                raise SourceError(
                    f"{variable.name}: could not locate the crossing rest")
            symbol = _rest_symbol(variable, cross_event, token)
            pieces.append(span_rests(
                bars, cross_event.moment, deletion_start,
                symbol=symbol, meters="none"))
        if variable.name == time_target and needs_meter and next_meter is not None:
            pieces.append(f"\\time {next_meter[0]}/{next_meter[1]}")
        if crossing_end is not None:
            cross_event = crossing_end[1]
            token = eval_source.token_for(cross_event)
            if token is None:
                raise SourceError(
                    f"{variable.name}: could not locate the crossing rest")
            symbol = _rest_symbol(variable, cross_event, token)
            pieces.append(span_rests(
                bars, deletion_end, cross_event.moment + (cross_event.duration or 0),
                symbol=symbol, meters="none"))
        replacement_text = " ".join(piece for piece in pieces if piece)
        replacement = f" {replacement_text} " if replacement_text else ""
        accumulator.add(variable.unit, Patch(
            span_start, span_end, replacement, "delete-bars",
            eval_source.line_of(span_start),
        ))
        if crossing_start is not None or crossing_end is not None:
            warnings.append(f"{variable.name}: shortened a rest crossing the deleted range")
        if right_event is not None:
            anchor = _duration_anchor_patch(eval_source, variable, right_event)
            if anchor is not None:
                accumulator.add(variable.unit, anchor)
        previous_note = None
        previous_moment: Fraction | None = None
        previous_offset = 0
        for offset, event in events:
            if event.moment >= deletion_start or event.kind != "note":
                continue
            if crossing_start is not None and event is crossing_start[1]:
                continue
            if (previous_moment is None or event.moment > previous_moment
                    or (event.moment == previous_moment
                        and offset < previous_offset)):
                previous_note = event
                previous_moment = event.moment
                previous_offset = offset
        right_note = next(
            (event for _offset, event in events
             if event.moment >= deletion_end and event.kind == "note"
             and not (crossing_end is not None
                      and event is crossing_end[1])),
            None,
        )
        if right_note is not None:
            accumulator.extend(variable.unit, _pitch_anchor_patches(
                eval_source, result, variable, right_note, previous_note))

    # Lyric verses: remove syllables whose engraved moment lies in the range
    # and clean up adjacent hyphen/extender tokens.
    seen_lyrics: set[str] = set()
    for binding in workspace.layout.bindings:
        for lyric_name in binding.lyrics:
            if lyric_name in seen_lyrics:
                continue
            seen_lyrics.add(lyric_name)
            found = workspace.definition(lyric_name)
            if found is None:
                continue
            lyric_unit = found[0]
            lyric_source = lyric_unit.source
            block = lyric_source.block_span(lyric_name)
            if block is None:
                continue
            selected = _lyric_tokens(
                lyric_source, block, result.lyrics,
                deletion_start, deletion_end)
            if not selected:
                continue
            lyric_start, lyric_end = _expand_lyric_span(
                lyric_source, selected)
            accumulator.add(lyric_unit, Patch(
                lyric_start, lyric_end, "", "delete-lyrics",
                lyric_source.line_of(lyric_start)))

    updated = accumulator.updated_main()
    if not _structurally_balanced(updated):
        raise SourceError(
            "the selected range would leave unbalanced braces after the deletion")
    compiled, candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=result.stderr, timeout=timeout,
        label="the score after deleting bars")
    candidate_scene = build_scene(
        candidate, voices=part_voices(workspace.layout) or None)
    expected_bar_count = len(scene.bars) - (last_bar - first_bar + 1)
    if len(candidate_scene.bars) != expected_bar_count:
        raise SourceError(
            f"internal check: expected {expected_bar_count} bars after deletion, "
            f"got {len(candidate_scene.bars)}")
    expected_grid = [
        (bar.numerator, bar.denominator, bar.duration)
        for bar in (scene.bars[:first_bar - 1] + scene.bars[last_bar:])
    ]
    actual_grid = [
        (bar.numerator, bar.denominator, bar.duration)
        for bar in candidate_scene.bars
    ]
    if actual_grid != expected_grid:
        raise SourceError(
            "internal check: bar grid or meters changed after deleting bars")
    no_filter = (Fraction(-1), Fraction(-1))
    if _note_list(candidate, *no_filter, Fraction(0)) != \
            _note_list(result, deletion_start, deletion_end, -deleted_duration):
        raise SourceError(
            "internal check: notes after the deleted range did not shift correctly")
    if _lyric_list(candidate, *no_filter, Fraction(0)) != \
            _lyric_list(result, deletion_start, deletion_end, -deleted_duration):
        raise SourceError(
            "internal check: lyrics after the deleted range did not shift correctly")
    if _mark_list(candidate, *no_filter, Fraction(0)) != \
            _mark_list(result, deletion_start, deletion_end, -deleted_duration):
        raise SourceError(
            "internal check: rehearsal marks after the deleted range did not shift correctly")
    for variable in variables:
        old_length = result.lengths.get(variable.name)
        if old_length is None:
            continue
        overlap = (min(old_length, deletion_end) - deletion_start
                   if old_length > deletion_start else Fraction(0))
        if overlap < 0:
            overlap = Fraction(0)
        expected_length = old_length - overlap
        actual_length = candidate.lengths.get(variable.name)
        if actual_length != expected_length:
            raise SourceError(
                f"internal check: {variable.name} length changed from "
                f"{old_length} to {actual_length}; expected {expected_length}")

    logger.info("delete bars plan: %s-%s duration=%s vars=%s",
                first_bar, last_bar, deleted_duration,
                [variable.name for variable, _ in affected])
    plan = DeleteBarsPlan(
        source=workspace.main.source,
        updated=updated,
        diff=accumulator.diff() if accumulator.changed()
        else unified_diff(text, updated, str(path)),
        compile=compiled,
        first_bar=first_bar,
        last_bar=last_bar,
        deleted_duration=deleted_duration,
        changed_variables=[variable.name for variable, _ in affected],
        warnings=warnings,
        candidate=candidate,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan
