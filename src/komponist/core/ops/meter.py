"""Change the time signature of existing bars without altering their length.

The first supported policy is a same-duration meter change (for example
``4/4 -> 2/2`` or ``3/4 -> 6/8``): the bar grid, notes, rests, lyrics and
marks keep their exact moments while the written beat grouping changes. The
meter is restored after the range when the following bars use another meter.
Changing to a meter with a different bar length (which requires rebarring or
resizing rests) is refused explicitly for now.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..bars import span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, discover_voices, part_voices
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..plan import PlanMixin
from ..probe import Event, ProbeResult, probe_text
from ..repeats import check_insertion_constructs
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    trim_trailing_trivia,
    unified_diff,
)
from ..workspace import Workspace, load_workspace
from .assign import _event_start
from .insert import _event_end, _variable_events, _variables

logger = logging.getLogger(__name__)


@dataclass
class ChangeMeterPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    first_bar: int
    last_bar: int
    numerator: int
    denominator: int
    old_numerator: int
    old_denominator: int
    changed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidate: ProbeResult | None = None


@dataclass
class _MeterToken:
    name: str
    moment: Fraction
    command_pos: int
    pos: int
    end: int
    numerator: int
    denominator: int
    path: Path
    source: SourceFile


def _time_tokens(workspace: Workspace,
                 events_by_name: dict[str, list[tuple[int, Event]]],
                 lengths: dict[str, Fraction]) -> list[_MeterToken]:
    found: list[_MeterToken] = []
    seen_positions: set[tuple[Path, int]] = set()
    for name, (unit, start, end) in workspace.definitions.items():
        unit_source = unit.source
        tokens = unit_source.tokens
        for token in tokens:
            if not (start <= token.pos < end):
                continue
            if type(token).__name__ != "Command" or str(token) != "\\time":
                continue
            index = next(i for i, item in enumerate(tokens) if item is token)
            cursor = index + 1
            while cursor < len(tokens) and type(tokens[cursor]).__name__ in (
                    "Space", "Newline"):
                cursor += 1
            if cursor >= len(tokens):
                continue
            fraction = tokens[cursor]
            if type(fraction).__name__ != "Fraction":
                raise SourceError(
                    f"unsupported \\time syntax at line "
                    f"{unit_source.line_of(token.pos)}")
            try:
                numerator_text, denominator_text = str(fraction).split("/", 1)
                numerator = int(numerator_text)
                denominator = int(denominator_text)
            except ValueError as exc:
                raise SourceError(
                    f"unsupported \\time value {str(fraction)!r} at line "
                    f"{unit_source.line_of(token.pos)}") from exc
            events = events_by_name.get(name)
            if events:
                following = next(
                    (event for offset, event in events if offset >= token.pos),
                    None,
                )
                if following is not None:
                    moment = following.moment
                else:
                    last_event = events[-1][1]
                    moment = last_event.moment + (last_event.duration or 0)
            else:
                # Command-only wrappers (typically \global) are expanded at
                # the start of each part; their meter commands occur at time 0.
                moment = Fraction(0)
            key = (unit.path.resolve(), token.pos)
            if key not in seen_positions:
                seen_positions.add(key)
                found.append(_MeterToken(
                    name=name, moment=moment, command_pos=token.pos,
                    pos=fraction.pos,
                    end=fraction.pos + len(str(fraction)),
                    numerator=numerator, denominator=denominator,
                    path=unit.path.resolve(), source=unit_source,
                ))
    found.sort(key=lambda item: (item.moment, item.pos))
    return found

def _insertion_position(source: SourceFile, variable: Any,
                        events: list[tuple[int, Event]],
                        moment: Fraction) -> int:
    crossing = next(
        ((_offset, event) for _offset, event in events
         if event.moment < moment < event.moment + (event.duration or 0)),
        None,
    )
    if crossing is not None:
        event = crossing[1]
        if event.kind in ("note", "chord"):
            raise SourceError(
                f"{variable.name}: a note crosses the meter boundary at bar "
                f"boundary; choose clean bar boundaries")
        raise SourceError(
            f"{variable.name}: a rest crosses the meter boundary at the "
            "selected bar; choose clean bar boundaries")
    following = next(
        ((_offset, event) for _offset, event in events
         if event.moment >= moment),
        None,
    )
    if following is not None:
        if following[1].moment != moment:
            raise SourceError(
                f"{variable.name}: could not place a meter command at the "
                "selected bar boundary")
        position = _event_start(source, following[1])
        if position is None:
            raise SourceError(
                f"{variable.name}: could not locate the event at the meter "
                "boundary")
        return position
    block = variable.block
    limit = block[1] if block is not None else variable.end
    if block is not None:
        return trim_trailing_trivia(source, block[0], limit)
    return int(variable.end)


def _rest_symbol(variable: Any, event: Event, token: Any) -> str:
    if event.kind == "skip" or variable.kind == "chord":
        return "s"
    if variable.kind == "drum":
        return "r"
    if event.kind == "rest" and (
            type(token).__name__ == "MultiMeasureRest"
            or str(token).startswith("R")):
        return "R"
    return "r"


def _token_time(events: list[tuple[int, Event]], token_pos: int) -> Fraction:
    """Approximate musical moment of a source token from its voice events."""
    previous: tuple[int, Event] | None = None
    for offset, event in sorted(events, key=lambda item: item[0]):
        if offset <= token_pos:
            previous = (offset, event)
        else:
            break
    if previous is None:
        return Fraction(0)
    event = previous[1]
    return event.moment + (event.duration or 0)


def _rebar_patches(
    workspace: Workspace,
    accumulator: PatchAccumulator,
    variables: Any,
    events_by_name: dict[str, list[tuple[int, Event]]],
    bars: list[Bar],
    range_start: Fraction,
    range_end: Fraction,
    numerator: int,
    denominator: int,
    next_meter: tuple[int, int] | None,
) -> tuple[set[str], int]:
    """Patch a meter change that moves bar lines inside the range."""
    new_duration = Fraction(numerator, denominator)
    total = range_end - range_start
    if new_duration <= 0 or total % new_duration != 0:
        raise SourceError(
            f"the selected range lasts {total} whole notes, which cannot be "
            f"divided into {numerator}/{denominator} bars")
    new_count = int(total / new_duration)
    new_bars = [
        Bar(0, range_start + index * new_duration, new_duration,
            numerator, denominator)
        for index in range(new_count)
    ]
    changed: set[str] = set()

    # Remove old interior bar checks; the range ends on a bar line in both
    # old and new grids, so boundary bar checks stay valid.
    for name, events in events_by_name.items():
        if not events:
            continue
        definition = workspace.definition(name)
        if definition is None:
            continue
        unit, start, end = definition
        for token in unit.source.tokens:
            if not (start <= token.pos < end):
                continue
            if type(token).__name__ != "PipeSymbol":
                continue
            moment = _token_time(events, token.pos)
            if range_start < moment < range_end:
                accumulator.add(unit, Patch(
                    token.pos, token.pos + len(str(token)), "",
                    "remove-barcheck", unit.source.line_of(token.pos),
                ))
                changed.add(name)

    # Re-express rests/skips in the range against the new bar grid.
    for variable in variables:
        events = events_by_name.get(variable.name, [])
        unit = variable.unit
        for _offset, event in events:
            if event.kind not in ("rest", "skip"):
                continue
            event_end = event.moment + (event.duration or 0)
            if event_end <= range_start or event.moment >= range_end:
                continue
            if event.kind == "skip" and (event.moment < range_start
                                         or event_end > range_end):
                continue
            token = unit.source.token_for(event)
            if token is None:
                continue
            symbol = _rest_symbol(variable, event, token)
            if event.moment < range_start or event_end > range_end:
                pieces: list[str] = []
                if event.moment < range_start:
                    pieces.append(span_rests(
                        bars, event.moment,
                        min(event_end, range_start),
                        symbol=symbol, meters="none"))
                middle_start = max(event.moment, range_start)
                middle_end = min(event_end, range_end)
                if middle_end > middle_start:
                    pieces.append(span_rests(
                        new_bars, middle_start, middle_end,
                        symbol=symbol, meters="none"))
                if event_end > range_end:
                    pieces.append(span_rests(
                        bars, max(event.moment, range_end), event_end,
                        symbol=symbol, meters="none"))
                replacement = " ".join(piece for piece in pieces if piece)
            else:
                replacement = span_rests(
                    new_bars, event.moment, event_end,
                    symbol=symbol, meters="none")
            if replacement and replacement != str(token):
                start_pos = token.pos
                end_pos = _event_end(unit.source, event)
                accumulator.add(unit, Patch(
                    start_pos, end_pos, f" {replacement} ",
                    "rebar-rest", unit.source.line_of(start_pos),
                ))
                changed.add(variable.name)
    return changed, new_count

def plan_change_meter(
    path: Path,
    first_bar: int,
    last_bar: int,
    numerator: int,
    denominator: int,
    *,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> ChangeMeterPlan:
    """Change the written meter of bars *first_bar*…*last_bar*.

    Only complete bars whose duration already equals the new meter duration
    are accepted (for example 4/4 -> 2/2 or 3/4 -> 6/8), so the bar grid and
    every note/rest/lyric stay at their exact moments. Other meter changes
    need rebarring or resizing rests and are refused explicitly.
    """
    if numerator <= 0 or denominator <= 0:
        raise SourceError("the time signature must be positive")
    new_meter = (numerator, denominator)
    new_duration = Fraction(numerator, denominator)
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    scene = build_scene(result, voices=discover_voices(text) or None)
    if not (1 <= first_bar <= last_bar <= len(scene.bars)):
        raise SourceError("bar range is outside the scene")
    bars = list(scene.bars)
    range_bars = bars[first_bar - 1:last_bar]
    old_meters = {(bar.numerator, bar.denominator) for bar in range_bars}
    if len(old_meters) != 1:
        raise SourceError(
            "the selected range spans more than one meter; choose bars in one meter")
    old_meter = next(iter(old_meters))
    if old_meter == new_meter:
        raise SourceError(
            f"bars {first_bar}–{last_bar} already use {numerator}/{denominator}")
    if any(bar.partial or bar.duration != Fraction(bar.numerator, bar.denominator)
           for bar in range_bars):
        raise SourceError(
            "the selected range contains a partial bar; choose complete bars")
    same_duration = new_duration == Fraction(old_meter[0], old_meter[1])
    range_start = range_bars[0].start
    range_end = range_bars[-1].start + range_bars[-1].duration
    next_bar = bars[last_bar] if last_bar < len(bars) else None
    next_meter = ((next_bar.numerator, next_bar.denominator)
                  if next_bar is not None else None)

    workspace = load_workspace(path, text)
    variables = _variables(workspace, result)
    events_by_name = {variable.name: _variable_events(variable, result)
                      for variable in variables}
    time_tokens = _time_tokens(workspace, events_by_name, result.lengths)

    needed_length = range_end if next_bar is None else next_bar.start + next_bar.duration
    time_target = next(
        (variable for variable in variables
         if variable.kind == "voice" and events_by_name.get(variable.name)
         and variable.length >= needed_length
         and any(event.kind in ("note", "rest")
                 for _offset, event in events_by_name[variable.name])),
        None,
    )
    if time_target is None:
        raise SourceError("no active timed voice found for the meter change")

    accumulator = PatchAccumulator(workspace, text)
    changed_variables: set[str] = set()
    warnings: list[str] = []
    start_established = False
    end_established = False
    rebar_count: int | None = None

    for token in time_tokens:
        inside = range_start <= token.moment < range_end
        at_end = token.moment == range_end
        if inside:
            start_established = start_established or token.moment == range_start
            if same_duration:
                if (token.numerator, token.denominator) != new_meter:
                    accumulator.add(token.path, Patch(
                        token.pos, token.end,
                        f"{numerator}/{denominator}", "change-meter",
                        token.source.line_of(token.pos),
                    ))
                    changed_variables.add(token.name)
            elif token.moment > range_start:
                # Interior meter commands are obsolete when the range is
                # rebarred to one new meter.
                accumulator.add(token.path, Patch(
                    token.command_pos, token.end, "", "remove-old-meter",
                    token.source.line_of(token.command_pos),
                ))
                changed_variables.add(token.name)
            elif (token.numerator, token.denominator) != new_meter:
                accumulator.add(token.path, Patch(
                    token.pos, token.end,
                    f"{numerator}/{denominator}", "change-meter",
                    token.source.line_of(token.pos),
                ))
                changed_variables.add(token.name)
        elif (at_end and next_meter is not None
              and next_meter != new_meter):
            end_established = True
            if (token.numerator, token.denominator) != next_meter:
                accumulator.add(token.path, Patch(
                    token.pos, token.end,
                    f"{next_meter[0]}/{next_meter[1]}", "restore-meter",
                    token.source.line_of(token.pos),
                ))
                changed_variables.add(token.name)

    target_events = events_by_name.get(time_target.name, [])
    target_source = time_target.unit.source
    if not start_established:
        position = _insertion_position(
            target_source, time_target, target_events, range_start)
        check_insertion_constructs(target_source, position, time_target.name)
        accumulator.add(time_target.unit, Patch(
            position, position,
            f"\\time {numerator}/{denominator} ", "change-meter",
            target_source.line_of(position),
        ))
        changed_variables.add(time_target.name)
    if (next_meter is not None and next_meter != new_meter
            and not end_established):
        position = _insertion_position(
            target_source, time_target, target_events, range_end)
        check_insertion_constructs(target_source, position, time_target.name)
        accumulator.add(time_target.unit, Patch(
            position, position,
            f"\\time {next_meter[0]}/{next_meter[1]} ", "restore-meter",
            target_source.line_of(position),
        ))
        changed_variables.add(time_target.name)

    if not same_duration:
        rebar_changed, rebar_count = _rebar_patches(
            workspace, accumulator, variables, events_by_name, bars,
            range_start, range_end, numerator, denominator, next_meter)
        changed_variables |= rebar_changed

    if not accumulator.changed():
        raise SourceError("the requested meter produces no source change")

    # Refuse a note/chord that crosses either meter-change boundary in the
    # chosen command voice (the insertion helper already checks the target).
    for variable in variables:
        for _offset, event in events_by_name.get(variable.name, []):
            event_end = event.moment + (event.duration or 0)
            if event.kind in ("note", "chord") and (
                    event.moment < range_start < event_end
                    or event.moment < range_end < event_end):
                raise SourceError(
                    f"{variable.name}: a note crosses the meter-change "
                    f"boundary (line {event.line}); choose another range")

    updated = accumulator.updated_main()
    compiled, candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=result.stderr, timeout=timeout,
        label="the score after changing the meter")
    candidate_scene = build_scene(
        candidate, voices=part_voices(workspace.layout) or None)
    expected_bars = [
        (bar.number, bar.start, bar.duration, bar.numerator, bar.denominator)
        for bar in bars[:first_bar - 1]
    ]
    if same_duration:
        for bar in bars[first_bar - 1:last_bar]:
            expected_bars.append(
                (bar.number, bar.start, bar.duration, numerator, denominator))
    else:
        assert rebar_count is not None
        for index in range(rebar_count):
            expected_bars.append((
                first_bar + index, range_start + index * new_duration,
                new_duration, numerator, denominator))
    delta = (rebar_count - (last_bar - first_bar + 1)
             if rebar_count is not None else 0)
    for bar in bars[last_bar:]:
        expected_bars.append(
            (bar.number + delta, bar.start, bar.duration,
             bar.numerator, bar.denominator))
    actual_bars = [
        (bar.number, bar.start, bar.duration, bar.numerator, bar.denominator)
        for bar in candidate_scene.bars
    ]
    if actual_bars != expected_bars:
        raise SourceError(
            "internal check: bar grid or meters changed unexpectedly")
    before_notes = sorted(
        (part.staff, event.moment, event.duration, event.pitch)
        for part in result.parts for event in part.notes)
    after_notes = sorted(
        (part.staff, event.moment, event.duration, event.pitch)
        for part in candidate.parts for event in part.notes)
    if before_notes != after_notes:
        raise SourceError("internal check: notes changed during meter change")
    before_lyrics = sorted((lyric.text, lyric.moment) for lyric in result.lyrics)
    after_lyrics = sorted((lyric.text, lyric.moment) for lyric in candidate.lyrics)
    if before_lyrics != after_lyrics:
        raise SourceError("internal check: lyrics changed during meter change")
    before_marks = sorted((mark.label, mark.moment) for mark in result.marks)
    after_marks = sorted((mark.label, mark.moment) for mark in candidate.marks)
    if before_marks != after_marks:
        raise SourceError(
            "internal check: rehearsal marks changed during meter change")
    for variable in variables:
        before_length = result.lengths.get(variable.name)
        after_length = candidate.lengths.get(variable.name)
        if before_length is not None and before_length != after_length:
            raise SourceError(
                f"internal check: {variable.name} length changed during meter change")

    logger.info("change meter plan: bars %s-%s %s/%s -> %s/%s",
                first_bar, last_bar, old_meter[0], old_meter[1],
                numerator, denominator)
    plan = ChangeMeterPlan(
        source=workspace.main.source,
        updated=updated,
        diff=accumulator.diff() if accumulator.changed()
        else unified_diff(text, updated, str(path)),
        compile=compiled,
        first_bar=first_bar,
        last_bar=last_bar,
        numerator=numerator,
        denominator=denominator,
        old_numerator=old_meter[0],
        old_denominator=old_meter[1],
        changed_variables=sorted(changed_variables),
        warnings=warnings,
        candidate=candidate,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan
