"""Insert empty bars (with an optional meter change) into a score source."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import cast

from ..bars import rest_for_bar, span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, discover_voices, part_voices, score_end
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..parts import PartBinding
from ..plan import PlanMixin, copy_file_updates
from ..probe import Event, ProbeResult, probe_text, run_probe
from ..repeats import check_insertion_constructs
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    open_groups,
    trim_trailing_trivia,
    unified_diff,
)
from ..workspace import SourceUnit, Workspace, load_workspace
from .assign import (
    _SIMPLE_DURATION,
    _duration_state,
    _event_end,
    _insertion_offset,
)


@dataclass
class InsertScenePlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    after_bar: int
    count: int
    numerator: int
    denominator: int
    inserted_duration: Fraction
    changed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    source_first_bar: int = 1
    source_last_bar: int = 1
    mapping: dict[str, str] = field(default_factory=dict)


logger = logging.getLogger(__name__)


@dataclass
class InsertBarsPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    after_bar: int
    count: int
    numerator: int
    denominator: int
    inserted_duration: Fraction
    changed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Variable:
    name: str
    unit: SourceUnit
    start: int
    end: int
    rhs_start: int
    block: tuple[int, int] | None
    kind: str  # voice | chord | drum
    length: Fraction


_TRIVIA = {"Space", "Newline", "LineComment", "BlockComment"}


def _next_significant(tokens: list, index: int) -> int | None:
    cursor = index
    while cursor < len(tokens):
        if type(tokens[cursor]).__name__ not in _TRIVIA:
            return cursor
        cursor += 1
    return None


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for index, char in enumerate(text):
        if char == "\n":
            starts.append(index + 1)
    return starts


def _offset(line_starts: list[int], line: int, column: int) -> int | None:
    if line < 1 or line > len(line_starts):
        return None
    return line_starts[line - 1] + max(0, column)


def _active_names(workspace: Workspace) -> list[str]:
    main = workspace.main
    body = workspace.layout.score_body
    tokens = main.source.tokens
    if body is None:
        refs = list(workspace.definitions)
    else:
        refs = [
            str(token)[1:]
            for token in tokens
            if body[0] <= token.pos < body[1]
            and type(token).__name__ == "UserCommand"
        ]
    visited: set[str] = set()
    ordered: list[str] = []

    def visit(name: str) -> None:
        if name in visited or name not in workspace.definitions:
            return
        visited.add(name)
        ordered.append(name)
        found = workspace.definition(name)
        if found is None:
            return
        unit, start, end = found
        for token in unit.source.tokens:
            if not (start <= token.pos < end):
                continue
            if type(token).__name__ == "UserCommand":
                visit(str(token)[1:])

    for ref in refs:
        visit(ref)
    return ordered


def _variables(workspace: Workspace, result: ProbeResult) -> list[_Variable]:
    found: list[_Variable] = []
    for name in _active_names(workspace):
        found_definition = workspace.definition(name)
        if found_definition is None:
            continue
        unit, start, end = found_definition
        tokens = unit.source.tokens
        name_index = next((index for index, token in enumerate(tokens)
                           if token.pos == start), None)
        if name_index is None:
            continue
        equals_index = next(
            (index for index in range(name_index + 1, len(tokens))
             if type(tokens[index]).__name__ == "EqualSign"),
            None,
        )
        if equals_index is None:
            continue
        rhs_index = _next_significant(tokens, equals_index + 1)
        if rhs_index is None:
            continue
        rhs = tokens[rhs_index]
        rhs_text = str(rhs)
        rhs_kind = type(rhs).__name__
        if rhs_kind == "LyricMode" or rhs_text == "\\lyricmode":
            continue
        if rhs_text in ("\\context", "\\new"):
            continue
        part_wrappers = {binding.part for binding in workspace.layout.bindings}
        if name in part_wrappers:
            continue
        # Wrappers that only assemble other variables (\context Voice = { … })
        # have no note/rest/skip tokens of their own.
        if not any(type(token).__name__ in (
                "Note", "Rest", "MultiMeasureRest", "Spacer")
                   and rhs.pos <= token.pos < end for token in tokens):
            continue
        length = result.lengths.get(name)
        if length is None or length <= 0:
            continue
        if rhs_kind == "ChordMode" or rhs_text == "\\chordmode":
            kind = "chord"
        elif rhs_kind == "DrumMode" or rhs_text == "\\drummode":
            kind = "drum"
        else:
            kind = "voice"
        block = unit.source.block_span(name)
        found.append(_Variable(
            name=name, unit=unit, start=start, end=end,
            rhs_start=rhs.pos, block=block, kind=kind, length=length,
        ))
    found.sort(key=lambda variable: variable.start)
    return found


def _variable_events(variable: _Variable, result: ProbeResult
                     ) -> list[tuple[int, Event]]:
    text = variable.unit.text
    starts = _line_starts(text)
    candidates: list[Event] = []
    for part in result.parts:
        candidates.extend(part.events)
    candidates.extend(result.aux_events)
    seen: set[tuple] = set()
    events: list[tuple[int, Event]] = []
    unit_path = variable.unit.path.resolve()
    for event in candidates:
        if event.duration is None or event.line <= 0:
            continue
        if event.kind not in ("note", "rest", "skip", "chord"):
            continue
        if event.file is not None:
            try:
                if Path(event.file).resolve() != unit_path:
                    continue
            except OSError:
                continue
        offset = _offset(starts, event.line, event.column)
        if offset is None or not (variable.start <= offset < variable.end):
            continue
        key = (event.moment, event.duration, event.kind, event.line, event.column)
        if key in seen:
            continue
        seen.add(key)
        events.append((offset, event))
    events.sort(key=lambda item: (item[1].moment, item[0]))
    return events


def _symbol_for_bar(symbol: str, bar: Bar) -> str:
    return rest_for_bar(bar, symbol)


def _rest_text(bars: list[Bar], start: Fraction, end: Fraction,
               symbol: str) -> str:
    return span_rests(bars, start, end, symbol=symbol, meters="none")


def _inserted_rests(count: int, numerator: int, denominator: int,
                    symbol: str) -> str:
    duration = Fraction(numerator, denominator)
    bar = Bar(0, Fraction(0), duration, numerator, denominator)
    piece = _symbol_for_bar(symbol, bar)
    return " ".join(piece for _ in range(count))


def _insert_symbol(variable: _Variable, events: list[tuple[int, Event]]) -> str:
    if variable.kind == "chord":
        return "s"
    if variable.kind == "drum":
        return "r"
    if not any(event.kind in ("note", "rest") for _, event in events):
        # A shared structure or dynamics voice: invisible skips keep it from
        # printing a second whole-bar rest next to the real music voice.
        return "s"
    return "R"


def _find_crossing(events: list[tuple[int, Event]], moment: Fraction
                   ) -> tuple[int, Event] | None:
    for offset, event in events:
        if event.duration is None:
            continue
        if event.moment < moment < event.moment + event.duration:
            return offset, event
    return None


def _advance_over_closers(source: SourceFile, offset: int,
                          limit: int) -> int:
    """Move an insertion point past barlines and nested group closers.

    After a bar's last event the source often has a ``|`` bar check or closes
    a tuplet/simultaneous group before the next bar begins. Inserting before
    those tokens would move the bar check or change the group's duration.
    """
    tokens = source.tokens
    index = next((i for i, token in enumerate(tokens) if token.pos >= offset),
                 len(tokens))
    current = offset
    while index < len(tokens):
        token = tokens[index]
        kind = type(token).__name__
        if kind in ("Space", "Newline"):
            index += 1
            continue
        if kind in ("LineComment", "BlockComment"):
            break
        if kind in ("PipeSymbol", "SequentialEnd", "CloseBracket",
                    "SimultaneousEnd") and token.pos < limit:
            current = token.pos + len(str(token))
            index += 1
            continue
        break
    return max(offset, current)


def _find_previous(events: list[tuple[int, Event]], moment: Fraction
                   ) -> tuple[int, Event] | None:
    previous: tuple[int, Event] | None = None
    for offset, event in events:
        if event.moment >= moment:
            break
        if event.duration is None:
            continue
        if event.moment + event.duration <= moment:
            previous = (offset, event)
    return previous


def _find_next(events: list[tuple[int, Event]], moment: Fraction
               ) -> tuple[int, Event] | None:
    for offset, event in events:
        if event.moment >= moment:
            return offset, event
    return None


def _tie_after(source: SourceFile, event: Event) -> bool:
    token = source.token_for(event)
    if token is None:
        return False
    try:
        end = _event_end(source, event)
    except SourceError:
        return False
    return any(type(candidate).__name__ == "Tie"
               and token.pos <= candidate.pos < end
               for candidate in source.tokens)


def _duration_anchor_patch(source: SourceFile, variable: _Variable,
                           event: Event) -> Patch | None:
    """Make the first event after inserted rests state its old duration.

    Rests reset LilyPond's current default duration; an inherited note after
    the insertion would otherwise take the inserted rest's duration.
    """
    duration_text = event.duration_text
    if not duration_text or not _SIMPLE_DURATION.match(duration_text):
        return None
    if event.line <= 0:
        return None
    explicit, insert_at = _duration_state(source, event)
    if explicit:
        return None
    if not (variable.rhs_start <= insert_at <= variable.end):
        return None
    return Patch(insert_at, insert_at, duration_text, "duration-anchor",
                 source.line_of(insert_at))


def _note_signature(result: ProbeResult, moment: Fraction,
                    shift: Fraction) -> list[tuple]:
    signature: list[tuple] = []
    for part in result.parts:
        for event in part.notes:
            moved = event.moment
            if moved >= moment:
                moved += shift
            signature.append((part.staff, moved, event.duration, event.pitch))
    signature.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return signature


def _lyric_signature(result: ProbeResult, moment: Fraction,
                     shift: Fraction) -> list[tuple]:
    signature: list[tuple] = []
    for lyric in result.lyrics:
        moved = lyric.moment + shift if lyric.moment >= moment else lyric.moment
        signature.append((lyric.text, moved))
    signature.sort(key=lambda item: (item[1], item[0]))
    return signature


def _mark_signature(result: ProbeResult, moment: Fraction,
                    shift: Fraction) -> list[tuple]:
    signature: list[tuple] = []
    for mark in result.marks:
        moved = mark.moment + shift if mark.moment >= moment else mark.moment
        signature.append((mark.label, moved))
    signature.sort(key=lambda item: (item[1], item[0]))
    return signature


def _plan_insert(
    path: Path,
    after_bar: int,
    *,
    count: int = 1,
    numerator: int | None = None,
    denominator: int | None = None,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
    replacements: dict[str, str] | None = None,
    lyric_insertions: list[tuple[str, str]] | None = None,
    expected_extra_notes: list[tuple] | None = None,
    expected_extra_lyrics: list[tuple] | None = None,
) -> InsertBarsPlan:
    """Insert *count* empty bars after *after_bar* in the first score.

    The inserted bars use *numerator*/*denominator* when given, otherwise
    the meter of *after_bar*. Existing music and rehearsal marks after the
    insertion point move later by the inserted duration; meters after the
    inserted bars are restored. Notes crossing the insertion point refuse the
    edit, while long rests and structure skips are split around the new bars.
    """
    if count < 1:
        raise SourceError("count must be at least one bar")
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    scene = build_scene(result, voices=discover_voices(text) or None)
    if not (1 <= after_bar <= len(scene.bars)):
        raise SourceError("after_bar is outside the scene")
    bars = list(scene.bars)
    target_bar = bars[after_bar - 1]
    insertion_moment = target_bar.start + target_bar.duration
    current_meter = (target_bar.numerator, target_bar.denominator)
    if numerator is None:
        numerator = current_meter[0]
    if denominator is None:
        denominator = current_meter[1]
    if numerator <= 0 or denominator <= 0:
        raise SourceError("the time signature must be positive")
    insert_meter = (numerator, denominator)
    inserted_duration = Fraction(numerator, denominator) * count
    if after_bar < len(bars):
        next_bar = bars[after_bar]
        next_meter = (next_bar.numerator, next_bar.denominator)
    else:
        next_meter = current_meter

    workspace = load_workspace(path, text)
    variables = _variables(workspace, result)
    total_length = max(score_end(result),
                       bars[-1].start + bars[-1].duration if bars else Fraction(0))

    affected: list[tuple[_Variable, list[tuple[int, Event]], str,
                         list[tuple[int, Event]]]] = []
    for variable in variables:
        if not (insertion_moment < variable.length
                or (variable.length == total_length
                    and insertion_moment == variable.length)):
            continue
        events = _variable_events(variable, result)
        if not events:
            # An active timed variable with no probe events would shift out of
            # alignment silently; refuse rather than corrupt it.
            raise SourceError(
                f"cannot locate a bar boundary inside {variable.name}; "
                "this score uses a construct the insert operation does not model")
        affected.append((variable, events, _insert_symbol(variable, events), events))

    if not affected:
        raise SourceError("no active timed voice spans this insertion point")

    time_target = next(
        (variable.name for variable, _events, symbol, _ in affected
         if variable.kind == "voice" and symbol != "s"),
        None,
    )
    if time_target is None:
        time_target = affected[0][0].name

    needs_prefix = insert_meter != current_meter
    needs_suffix = after_bar < len(bars) and insert_meter != next_meter
    accumulator = PatchAccumulator(workspace, text)
    warnings: list[str] = []
    for variable, events, symbol, _ in affected:
        unit = variable.unit
        eval_source = unit.source
        prefix = ""
        suffix = ""
        if variable.name == time_target:
            if needs_prefix:
                prefix = f"\\time {insert_meter[0]}/{insert_meter[1]}"
            if needs_suffix:
                suffix = f"\\time {next_meter[0]}/{next_meter[1]}"
        if replacements and variable.name in replacements:
            inserted = replacements[variable.name]
        else:
            inserted = _inserted_rests(count, numerator, denominator, symbol)
        crossing = _find_crossing(events, insertion_moment)
        if crossing is not None:
            cross_offset, cross_event = crossing
            if cross_event.kind in ("note", "chord"):
                raise SourceError(
                    f"{variable.name}: a note crosses the boundary after bar "
                    f"{after_bar} (line {cross_event.line}); choose another bar")
            token = eval_source.token_for(cross_event)
            if token is None:
                raise SourceError(
                    f"{variable.name}: could not locate the rest at line "
                    f"{cross_event.line}")
            span_start = token.pos
            if cross_event.kind == "skip" or variable.kind == "chord":
                cross_symbol = "s"
            elif (type(token).__name__ == "MultiMeasureRest"
                  or str(token).startswith("R")):
                cross_symbol = "R"
            else:
                cross_symbol = "r"
            left = _rest_text(bars, cross_event.moment, insertion_moment,
                              cross_symbol)
            right_end = cross_event.moment + (cross_event.duration or 0)
            right = _rest_text(bars, insertion_moment, right_end, cross_symbol)
            replacement = " ".join(
                piece for piece in (left, prefix, inserted, suffix, right)
                if piece
            )
            if variable.block is not None and open_groups(
                    eval_source, variable.block, span_start):
                raise SourceError(
                    f"{variable.name}: the boundary after bar {after_bar} lies "
                    "inside a tuplet or simultaneous group; insert elsewhere")
            span_end = _event_end(eval_source, cross_event)
            accumulator.add(unit, Patch(
                span_start, span_end, f" {replacement} ", "insert-rests",
                eval_source.line_of(span_start),
            ))
            warnings.append(
                f"{variable.name}: split a rest crossing bar {after_bar}")
            following = next(
                ((offset, event) for offset, event in events
                 if event.moment >= cross_event.moment + (cross_event.duration or 0)),
                None,
            )
            if following is not None:
                anchor = _duration_anchor_patch(eval_source, variable, following[1])
                if anchor is not None:
                    accumulator.add(unit, anchor)
        else:
            previous = _find_previous(events, insertion_moment)
            if previous is not None:
                if previous[1].kind == "note" and _tie_after(eval_source, previous[1]):
                    raise SourceError(
                        f"{variable.name}: a tie crosses the boundary after bar "
                        f"{after_bar} (line {previous[1].line}); choose another bar")
                offset = _event_end(eval_source, previous[1])
                limit = (variable.block[1] if variable.block is not None
                         else variable.end)
                offset = _advance_over_closers(eval_source, offset, limit)
            else:
                following = _find_next(events, insertion_moment)
                if following is not None:
                    offset = following[0]
                elif variable.block is not None:
                    offset = trim_trailing_trivia(
                        eval_source, variable.block[0], variable.block[1])
                else:
                    offset = variable.end
            if variable.block is not None and open_groups(
                    eval_source, variable.block, offset):
                raise SourceError(
                    f"{variable.name}: the boundary after bar {after_bar} lies "
                    "inside a tuplet or simultaneous group; insert elsewhere")
            check_insertion_constructs(
                eval_source, offset,
                f"{variable.name} after bar {after_bar}")
            piece = " ".join(p for p in (prefix, inserted, suffix) if p)
            accumulator.add(unit, Patch(
                offset, offset, f" {piece} ", "insert-rests",
                eval_source.line_of(offset),
            ))
            following = _find_next(events, insertion_moment)
            if following is not None:
                anchor = _duration_anchor_patch(eval_source, variable, following[1])
                if anchor is not None:
                    accumulator.add(unit, anchor)

    if lyric_insertions:
        for lyric_name, lyric_text in lyric_insertions:
            if not lyric_text.strip():
                continue
            found = workspace.definition(lyric_name)
            if found is None:
                raise SourceError(
                    f"target lyric variable {lyric_name} was not found")
            lyric_unit = found[0]
            lyric_source = lyric_unit.source
            block = lyric_source.block_span(lyric_name)
            if block is None:
                raise SourceError(
                    f"target lyric variable {lyric_name} was not found")
            insertion = _insertion_offset(
                lyric_source, block, result.lyrics, insertion_moment)
            if insertion is None:
                raise SourceError(
                    f"could not find where to insert lyrics in {lyric_name}")
            accumulator.add(lyric_unit, Patch(
                insertion, insertion, f" {lyric_text.strip()} ", "insert-lyrics",
                lyric_source.line_of(insertion),
            ))

    updated = accumulator.updated_main()
    compiled, candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=result.stderr, timeout=timeout,
        label="the score after inserting bars")
    candidate_scene = build_scene(
        candidate, voices=part_voices(workspace.layout) or None)
    if len(candidate_scene.bars) != len(scene.bars) + count:
        raise SourceError(
            f"internal check: expected {len(scene.bars) + count} bars, "
            f"got {len(candidate_scene.bars)}")
    for offset in range(count):
        bar = candidate_scene.bars[after_bar + offset]
        if (bar.numerator, bar.denominator) != insert_meter:
            raise SourceError(
                f"internal check: inserted bar {offset + 1} has meter "
                f"{bar.numerator}/{bar.denominator}, expected "
                f"{insert_meter[0]}/{insert_meter[1]}")
    expected_notes = _note_signature(result, insertion_moment, inserted_duration)
    if expected_extra_notes:
        expected_notes = sorted(
            expected_notes + list(expected_extra_notes),
            key=lambda item: (item[0], item[1], item[2], item[3]),
        )
    actual_notes = _note_signature(candidate, insertion_moment, Fraction(0))
    # _note_signature with shift=0 leaves candidate notes unshifted; compare
    # against original shifted expectations.
    if actual_notes != expected_notes:
        raise SourceError(
            "internal check: notes after the insertion point did not shift "
            "by the inserted duration")
    expected_lyrics = _lyric_signature(
        result, insertion_moment, inserted_duration)
    if expected_extra_lyrics:
        expected_lyrics = sorted(
            expected_lyrics + list(expected_extra_lyrics),
            key=lambda item: (item[1], item[0]),
        )
    actual_lyrics = _lyric_signature(candidate, insertion_moment, Fraction(0))
    if actual_lyrics != expected_lyrics:
        raise SourceError("internal check: lyrics did not follow the music")
    if _mark_signature(candidate, insertion_moment, Fraction(0)) != \
            _mark_signature(result, insertion_moment, inserted_duration):
        raise SourceError("internal check: rehearsal marks did not shift correctly")

    logger.info("insert bars plan: after=%s count=%s meter=%s/%s vars=%s",
                after_bar, count, numerator, denominator,
                [variable.name for variable, _, _, _ in affected])
    source = workspace.main.source
    plan = InsertBarsPlan(
        source=source,
        updated=updated,
        diff=accumulator.diff() if accumulator.changed()
        else unified_diff(text, updated, str(path)),
        compile=compiled,
        after_bar=after_bar,
        count=count,
        numerator=numerator,
        denominator=denominator,
        inserted_duration=inserted_duration,
        changed_variables=[variable.name for variable, _, _, _ in affected],
        warnings=warnings,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan


def plan_insert_bars(
    path: Path,
    after_bar: int,
    *,
    count: int = 1,
    numerator: int | None = None,
    denominator: int | None = None,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> InsertBarsPlan:
    """Insert *count* empty bars after *after_bar* in the first score.

    The inserted bars use *numerator*/*denominator* when given, otherwise
    the meter of *after_bar*. Existing music and rehearsal marks after the
    insertion point move later by the inserted duration; meters after the
    inserted bars are restored. Notes crossing the insertion point refuse the
    edit, while long rests and structure skips are split around the new bars.
    """
    return _plan_insert(
        path, after_bar, count=count, numerator=numerator,
        denominator=denominator, timeout=timeout, text=text, result=result)


def _active_bindings(workspace: Workspace) -> list:
    layout = workspace.layout
    by_part = layout.by_part()
    ordered: list = []
    seen: set[int] = set()
    for entry in layout.entries:
        binding = by_part.get(entry.part)
        if binding is not None and id(binding) not in seen:
            ordered.append(binding)
            seen.add(id(binding))
    for binding in layout.bindings:
        if binding.inline and id(binding) not in seen:
            ordered.append(binding)
            seen.add(id(binding))
    if not ordered:
        ordered = list(layout.bindings)
    return ordered


def _find_binding(workspace: Workspace, name: str) -> PartBinding | None:
    matches = [binding for binding in _active_bindings(workspace)
               if binding.display == name]
    if not matches:
        return None
    if len(matches) > 1:
        raise SourceError(
            f"two parts are named {name!r}; this operation needs a unique name")
    return cast(PartBinding, matches[0])


def plan_insert_scene(
    target_path: Path,
    after_bar: int,
    source_path: Path,
    source_first_bar: int,
    source_last_bar: int | None = None,
    *,
    mapping: dict[str, str] | None = None,
    timeout: int = 120,
    text: str | None = None,
    source_text: str | None = None,
) -> InsertScenePlan:
    """Insert a bar range from *source_path* into *target_path* at *after_bar*.

    Source bars must share one full-bar meter. Target parts whose names match
    a source part receive the copied music, lyrics, and relative pitch anchor;
    other target voices receive empty bars. Parts that use \\transpose in the
    source are refused rather than copied at the wrong pitch.
    """
    from .export import _part_for, _vocal_fragment

    if source_last_bar is None:
        source_last_bar = source_first_bar
    target_text = (target_path.read_text(encoding="utf-8")
                   if text is None else text)
    source_content = (source_path.read_text(encoding="utf-8")
                      if source_text is None else source_text)
    target_result = probe_text(target_path, target_text, timeout=timeout)
    source_result = (probe_text(source_path, source_content, timeout=timeout)
                     if source_text is not None else run_probe(source_path, timeout=timeout))
    source_workspace = load_workspace(source_path, source_content)
    target_workspace = load_workspace(target_path, target_text)
    source_scene = build_scene(
        source_result, voices=discover_voices(source_content) or None)
    target_scene = build_scene(
        target_result, voices=discover_voices(target_text) or None)
    if not (1 <= source_first_bar <= source_last_bar <= len(source_scene.bars)):
        raise SourceError("source bar range is outside the source scene")
    if not (1 <= after_bar <= len(target_scene.bars)):
        raise SourceError("after_bar is outside the target scene")
    source_bars = source_scene.bars[source_first_bar - 1:source_last_bar]
    meters = {(bar.numerator, bar.denominator) for bar in source_bars}
    if len(meters) != 1:
        raise SourceError(
            "the source range spans more than one time signature; "
            "choose bars inside one meter")
    numerator, denominator = next(iter(meters))
    if any(bar.duration != Fraction(numerator, denominator)
           for bar in source_bars):
        raise SourceError(
            "the source range contains a partial bar; choose complete bars")
    count = len(source_bars)
    source_start = source_bars[0].start
    source_end = source_bars[-1].start + source_bars[-1].duration
    source_duration = source_end - source_start
    inserted_duration = Fraction(numerator, denominator) * count
    if source_duration != inserted_duration:
        raise SourceError("the source range does not fill whole bars")
    target_insertion = (target_scene.bars[after_bar - 1].start
                        + target_scene.bars[after_bar - 1].duration)
    target_variables = _variables(target_workspace, target_result)
    target_by_name = {variable.name: variable for variable in target_variables}

    explicit = mapping or {}
    resolved: dict[str, str] = {}
    warnings: list[str] = []
    for target_name in explicit:
        if _find_binding(target_workspace, target_name) is None:
            raise SourceError(f"target part {target_name!r} was not found")
    for binding in _active_bindings(target_workspace):
        target_name = binding.display
        if explicit:
            if target_name not in explicit:
                continue
            source_name = explicit[target_name]
        else:
            source_name = target_name
            if _find_binding(source_workspace, source_name) is None:
                continue
        if _find_binding(source_workspace, source_name) is None:
            raise SourceError(f"source part {source_name!r} was not found")
        resolved[target_name] = source_name

    replacements: dict[str, str] = {}
    lyric_insertions: list[tuple[str, str]] = []
    expected_notes: list[tuple] = []
    expected_lyrics: list[tuple] = []
    used_target_voices: set[str] = set()
    for target_name, source_name in resolved.items():
        target_binding = _find_binding(target_workspace, target_name)
        source_binding = _find_binding(source_workspace, source_name)
        assert target_binding is not None and source_binding is not None
        source_expr = source_workspace.main.text[
            source_binding.define_start:source_binding.define_end]
        if "\\transpose" in source_expr:
            raise SourceError(
                f"{source_name}: \\transpose is not modelled when copying "
                "bars from another score")
        # Choose the target music voice of this binding that is still active
        # at the insertion point.
        voice_candidates = []
        for voice_name in target_binding.voices:
            variable = target_by_name.get(voice_name)
            if variable is None or variable.kind not in ("voice", "drum"):
                continue
            events = _variable_events(variable, target_result)
            if not events:
                continue
            if _insert_symbol(variable, events) == "s":
                continue
            if not (target_insertion < variable.length
                    or (variable.length == (
                        max(score_end(target_result),
                            target_scene.bars[-1].start
                            + target_scene.bars[-1].duration))
                        and target_insertion == variable.length)):
                continue
            voice_candidates.append((voice_name, variable))
        if not voice_candidates:
            warnings.append(
                f"{target_name}: ends before the insertion point; "
                "source music was not copied into it")
            continue
        target_voice_name, _target_var = voice_candidates[0]
        if len(voice_candidates) > 1:
            warnings.append(
                f"{target_name}: multi-voice target; only {target_voice_name} "
                "received the copied music")
        if target_voice_name in used_target_voices:
            continue
        used_target_voices.add(target_voice_name)
        source_part = _part_for(source_result, source_binding)
        source_voice = source_binding.voice
        if source_voice is None or source_part is None:
            warnings.append(
                f"{source_name}: source part has no voice variable; skipped")
            continue
        fragment, lyrics, fragment_warnings, _ = _vocal_fragment(
            source_workspace, source_result, source_scene, source_name,
            source_binding, source_part, source_start, source_end,
            gaps="rest", include_name=False, strip_controls=True)
        warnings.extend(fragment_warnings)
        replacements[target_voice_name] = fragment
        copy_lyrics = bool(
            source_binding.lyric and target_binding.lyric and lyrics.strip())
        if copy_lyrics:
            assert target_binding.lyric is not None
            lyric_insertions.append((target_binding.lyric, lyrics))
        elif source_binding.lyric and lyrics.strip() and not target_binding.lyric:
            warnings.append(
                f"{target_name}: no lyric block; source lyrics were not copied")
        # Other verses (or a vocal target receiving instrumental bars) still
        # need one lyric placeholder per inserted note/chord so their later
        # syllables do not attach to the inserted music.
        source_part_for_slots = next(
            (p for p in source_result.parts if p.staff == source_name), None)
        lyric_slots = 0
        if source_part_for_slots is not None:
            lyric_slots = len({
                event.moment for event in source_part_for_slots.notes
                if source_start <= event.moment < source_end
            })
        for verse_name in target_binding.lyrics:
            if copy_lyrics and verse_name == target_binding.lyrics[0]:
                continue
            if lyric_slots:
                lyric_insertions.append(
                    (verse_name, " ".join(["_"] * lyric_slots)))
        # Expected notes: copied source notes, time-shifted to the insertion.
        source_part_data = next(
            (p for p in source_result.parts
             if p.staff == source_name), None)
        if source_part_data is not None:
            for event in source_part_data.notes:
                if source_start <= event.moment < source_end:
                    expected_notes.append((
                        target_binding.display,
                        target_insertion + (event.moment - source_start),
                        event.duration,
                        event.pitch,
                    ))
        # Expected lyrics from the source lyric block in this bar range.
        if copy_lyrics:
            assert source_binding.lyric is not None
            lyric_block = source_workspace.main.source.block_span(
                source_binding.lyric)
            seen_lyrics: set[tuple] = set()
            for lyric in source_result.lyrics:
                if not (source_start <= lyric.moment < source_end):
                    continue
                token = source_workspace.main.source.token_for(lyric)
                if (lyric_block is not None and token is not None
                        and lyric_block[0] <= token.pos < lyric_block[1]):
                    entry = (
                        lyric.text,
                        target_insertion + (lyric.moment - source_start),
                    )
                    if entry not in seen_lyrics:
                        seen_lyrics.add(entry)
                        expected_lyrics.append(entry)

    base = _plan_insert(
        target_path, after_bar, count=count, numerator=numerator,
        denominator=denominator, timeout=timeout, text=target_text,
        result=target_result, replacements=replacements,
        lyric_insertions=lyric_insertions,
        expected_extra_notes=expected_notes,
        expected_extra_lyrics=expected_lyrics,
    )
    plan = InsertScenePlan(
        source=base.source,
        updated=base.updated,
        diff=base.diff,
        compile=base.compile,
        after_bar=after_bar,
        count=count,
        numerator=numerator,
        denominator=denominator,
        inserted_duration=base.inserted_duration,
        changed_variables=base.changed_variables,
        warnings=warnings + base.warnings,
        source_first_bar=source_first_bar,
        source_last_bar=source_last_bar,
        mapping=resolved,
    )
    copy_file_updates(base, plan)
    return plan
