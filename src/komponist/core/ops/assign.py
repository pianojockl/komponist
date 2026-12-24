"""Move a bar range from one voice to another, preserving pitch and lyrics."""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..bars import notated_value, rest_for_bar, rest_sequence, span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, part_voices
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..plan import PlanMixin
from ..probe import Event, ProbeResult, probe_text, run_probe
from ..repeats import check_fragment_constructs
from ..source import (
    Group,
    Patch,
    SourceError,
    SourceFile,
    open_groups,
    trim_trailing_trivia,
    unified_diff,
)
from ..workspace import load_workspace

logger = logging.getLogger(__name__)


@dataclass
class AssignPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    patches: list[Patch]
    source_part: str
    target_part: str
    first_bar: int
    last_bar: int
    moved_events: int = 0
    moved_notes: int = 0
    candidate: ProbeResult | None = None
    warnings: list[str] = field(default_factory=list)
    target_first_bar: int | None = None
    target_last_bar: int | None = None


def _structurally_balanced(text: str) -> bool:
    import re

    text = re.sub(r"%[^\n]*", "", text)
    text = re.sub(r'"(?:[^"\\]|\\.)*"', "", text)
    return text.count("{") == text.count("}") and text.count("<<") == text.count(">>")


def _events(part: Any) -> list[Event]:
    return [e for e in part.events if e.kind in ("note", "rest")]


def _boundary_error(events: list[Event], moment: Fraction, label: str,
                    kinds: tuple[str, ...] = ("note", "rest")) -> str | None:
    for event in events:
        if event.kind not in kinds:
            continue
        end = event.moment + (event.duration or 0)
        if event.moment < moment < end:
            return f"{label} event crosses the boundary at {moment}: line {event.line}"
    return None


# Rest spelling lives in core.bars. These names remain for the other
# operation modules and the tests that import them.
_notated_value = notated_value
_rest_sequence = rest_sequence


def _rest_for_bar(bar: Bar) -> str:
    """A whole-measure rest spelled for this bar, e.g. R1, R2, R2., R4."""
    return rest_for_bar(bar, "R")


def _partial_rest(duration: Fraction) -> str:
    return rest_sequence(duration)


def _rests_between(bars: list[Bar], start: Fraction, end: Fraction) -> str:
    """Rests covering [start, end), with a meter command per bar segment."""
    return span_rests(bars, start, end, meters="every")


def _rest_block(bars: list[Bar]) -> str:
    if not bars:
        return ""
    return span_rests(bars, bars[0].start, bars[-1].start + bars[-1].duration,
                      meters="every")


def _meter(bar: Bar) -> str:
    return f"{bar.numerator}/{bar.denominator}"


_SIMPLE_DURATION = re.compile(r"^\d+\.*$")


def _chord_bounds(tokens: list, index: int) -> tuple[int, int] | None:
    """Token indices of the chord containing *index*, if any."""
    depth = 0
    chord_start = None
    for cursor in range(index, -1, -1):
        kind = type(tokens[cursor]).__name__
        if kind == "ChordEnd":
            depth += 1
        elif kind == "ChordStart":
            if depth == 0:
                chord_start = cursor
                break
            depth -= 1
    if chord_start is None:
        return None
    depth = 0
    for cursor in range(chord_start, len(tokens)):
        kind = type(tokens[cursor]).__name__
        if kind == "ChordStart":
            depth += 1
        elif kind == "ChordEnd":
            depth -= 1
            if depth == 0:
                return chord_start, cursor
    return chord_start, len(tokens) - 1


def _event_start(source: SourceFile, event: Event) -> int | None:
    """Source offset where *event* begins, including a chord's ``<``."""
    token = source.token_for(event)
    if token is None:
        return None
    tokens = source.tokens
    index = next((i for i, candidate in enumerate(tokens)
                  if candidate is token), None)
    if index is None:
        return int(token.pos)
    bounds = _chord_bounds(tokens, index)
    if bounds is not None:
        return int(tokens[bounds[0]].pos)
    return int(token.pos)


def _duration_state(source: SourceFile, event: Event) -> tuple[bool, int]:
    """Whether *event* states its duration, and where to insert one."""
    token = source.token_for(event)
    if token is None:
        return True, 0
    tokens = source.tokens
    index = next((i for i, candidate in enumerate(tokens) if candidate is token), None)
    if index is None:
        return True, 0

    # A chord states its duration after the closing >, not on a chord note.
    bounds = _chord_bounds(tokens, index)
    if bounds is not None:
        cursor = bounds[1] + 1
    else:
        cursor = index + 1
        while cursor < len(tokens) and type(tokens[cursor]).__name__ == "Octave":
            cursor += 1
    if cursor < len(tokens) and type(tokens[cursor]).__name__ in (
            "Length", "Dots", "Dot", "Scaling"):
        return True, 0
    previous = tokens[cursor - 1]
    return False, previous.pos + len(str(previous))


def _pitch_of_anchor(text: str) -> int | None:
    """MIDI pitch of a simple LilyPond pitch such as ``c'`` or ``bes,``."""
    if not text:
        return None
    stripped = text.strip()
    marks = stripped.count("'") - stripped.count(",")
    core = stripped.replace("'", "").replace(",", "")
    if not core:
        return None
    letter = core[0].lower()
    steps = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
    if letter not in steps:
        return None
    accidental = core[1:]
    alters = {"": 0, "is": 1, "isis": 2, "es": -1, "eses": -2}
    if accidental not in alters:
        return None
    return (4 + marks) * 12 + steps[letter] + alters[accidental]


def _relative_note_text(name: str, pitch: int,
                        reference_pitch: int) -> str | None:
    absolute = _absolute_pitch(name, pitch)
    if not absolute:
        return None
    core = absolute.replace("'", "").replace(",", "")
    best_shift = 0
    best_key: tuple[int, int] | None = None
    for shift in range(-10, 11):
        candidate = pitch + shift * 12
        key = (abs(candidate - reference_pitch), -candidate)
        if best_key is None or key < best_key:
            best_key = key
            best_shift = shift
    marks = -best_shift
    return core + (("'" * marks) if marks >= 0 else ("," * (-marks)))


def _source_pitch_anchor_patch(source: SourceFile, event: Event,
                               reference_pitch: int) -> Patch | None:
    if event.kind != "note" or event.pitch is None or event.line <= 0:
        return None
    token = source.token_for(event)
    if token is None:
        return None
    tokens = source.tokens
    index = next((i for i, candidate in enumerate(tokens) if candidate is token), None)
    if index is None or _chord_bounds(tokens, index) is not None:
        return None
    end = token.pos + len(str(token))
    for following in tokens[index + 1:]:
        if type(following).__name__ == "Octave":
            end = following.pos + len(str(following))
        else:
            break
    replacement = _relative_note_text(str(token), event.pitch, reference_pitch)
    if not replacement or source.text[token.pos:end] == replacement:
        return None
    return Patch(token.pos, end, replacement, "pitch-anchor",
                 source.line_of(token.pos))


def _event_end(source: SourceFile, event: Event) -> int:
    token = source.token_for(event)
    if token is None:
        raise SourceError(f"could not locate event at line {event.line}")
    index = next((i for i, candidate in enumerate(source.tokens)
                  if candidate is token), None)
    if index is None:
        raise SourceError("event token is not in the source token stream")
    tokens = source.tokens
    bounds = _chord_bounds(tokens, index)
    if bounds is not None:
        index = bounds[1]
        token = tokens[index]
    end = token.pos + len(str(token))
    continuation = {
        "Octave", "Length", "Dots", "Dot", "Multiplier", "Scaling", "Tie",
        "Articulation", "Slur", "Beam", "ChordStart", "ChordEnd", "Note",
        "Rest", "MultiMeasureRest", "Spacer", "Command", "UserCommand",
        "ChordSeparator", "ChordStepNumber", "ChordModifier", "DotChord",
    }
    pending_space = False
    for following in source.tokens[index + 1 :]:
        kind = type(following).__name__
        if kind in ("Space", "Newline"):
            pending_space = True
            continue
        # R1 * 12 lexes the multiplier as one spaced Scaling token.
        if kind in continuation and (not pending_space or kind == "Scaling"):
            end = following.pos + len(str(following))
            pending_space = False
            continue
        break
    return int(end)


_PITCH_STEPS = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
_ALTER_SUFFIX = {0: "", 1: "is", 2: "isis", -1: "es", -2: "eses"}


def _absolute_pitch(name: str, pitch: int) -> str | None:
    """Write *name* with octave marks that make ``\\relative`` refer to *pitch*.

    ``\\relative bes`` refers to B-flat below middle C, so an anchor taken
    from the source text alone loses the octave of the note it came from.
    """
    letter = name[:1].lower()
    if letter not in _PITCH_STEPS:
        return None
    octave = None
    for candidate in range(0, 10):
        natural = (candidate + 1) * 12 + _PITCH_STEPS[letter]
        alter = pitch - natural
        if -2 <= alter <= 2:
            octave = candidate
            break
    if octave is None:
        return None
    measured = (octave + 1) * 12 + _PITCH_STEPS[letter]
    suffix = _ALTER_SUFFIX.get(pitch - measured)
    if suffix is None:
        return None
    marks = "'" * (octave - 3) if octave >= 3 else "," * (3 - octave)
    return letter + suffix + marks


def _relative_argument(source: SourceFile, block: tuple[int, int]) -> str | None:
    """The ``\\relative`` reference of the voice definition, if any."""
    tokens = source.tokens
    for index in range(len(tokens) - 1, -1, -1):
        token = tokens[index]
        if token.pos >= block[0]:
            continue
        if block[0] - token.pos > 200:
            break
        if type(token).__name__ not in ("PitchCommand", "Command"):
            continue
        if str(token) != "\\relative":
            continue
        cursor = index + 1
        while cursor < len(tokens) and type(tokens[cursor]).__name__ in ("Space", "Newline"):
            cursor += 1
        if cursor >= len(tokens):
            return None
        if type(tokens[cursor]).__name__ in ("SequentialStart", "OpenBracket"):
            return "c'"  # LilyPond's default relative reference
        if type(tokens[cursor]).__name__ != "Note":
            return None
        text = str(tokens[cursor])
        cursor += 1
        while cursor < len(tokens) and type(tokens[cursor]).__name__ == "Octave":
            text += str(tokens[cursor])
            cursor += 1
        return text
    return None


def _pitch_anchor(source: SourceFile, event: Event) -> str | None:
    if event.pitch is None:
        return None
    token = source.token_for(event)
    if token is None:
        return None
    anchor = _absolute_pitch(str(token), event.pitch)
    return anchor or str(token)


def _openers(groups: list[Group]) -> str:
    return " ".join(group.opener for group in groups)


def _closers(groups: list[Group]) -> str:
    return " ".join(group.closer for group in reversed(groups))


def _replace_around(body: str, open_at_start: list[Group],
                    open_at_end: list[Group]) -> str:
    """Text that stands in for a range whose ends fell inside groups."""
    pieces = []
    if open_at_start:
        pieces.append(_closers(open_at_start))
    pieces.append(body)
    if open_at_end:
        pieces.append(_openers(open_at_end))
    return " ".join(pieces)


def _absorbed(source: SourceFile, previous: Event | None,
              groups: list[Group]) -> list[Group]:
    """Groups that begin after the last event before the range."""
    if previous is None or not groups:
        return []
    end = _event_end(source, previous)
    return [group for group in groups if group.start >= end]


def _comments_in(source: SourceFile, start: int, end: int) -> int:
    return sum(
        1
        for token in source.tokens
        if start <= token.pos < end
        and type(token).__name__ in ("LineComment", "BlockComment")
    )


def _wrap_fragment(body: str, open_at_start: list[Group],
                   open_at_end: list[Group]) -> str:
    """Make a fragment cut out of groups a complete music expression."""
    pieces = []
    if open_at_start:
        pieces.append(_openers(open_at_start))
    pieces.append(body)
    if open_at_end:
        pieces.append(_closers(open_at_end))
    return " ".join(pieces)


def _lyric_tokens(
    source: SourceFile,
    lyric_block: tuple[int, int] | None,
    lyrics: list,
    start: Fraction,
    end: Fraction,
) -> list:
    if not lyric_block:
        return []
    block_start, block_end = lyric_block
    selected = []
    for lyric in lyrics:
        if not (start <= lyric.moment < end):
            continue
        token = source.token_for(lyric)
        if token is not None and block_start <= token.pos < block_end:
            selected.append(token)
    selected.sort(key=lambda token: token.pos)
    if not selected:
        return selected

    # LilyPond reports a quoted lyric at its closing quote. Copying from that
    # token would open a string that is never closed, so widen the span to the
    # quoted string's own boundaries.
    tokens = source.tokens
    first_index = next((i for i, token in enumerate(tokens)
                        if token.pos == selected[0].pos), None)
    if (first_index is not None
            and type(tokens[first_index]).__name__ == "StringQuotedEnd"):
        for back in range(first_index - 1, -1, -1):
            if type(tokens[back]).__name__ == "StringQuotedStart":
                if len(selected) == 1:
                    selected = [tokens[back], selected[0]]
                else:
                    selected[0] = tokens[back]
                break
            if type(tokens[back]).__name__ in ("Newline", "SequentialStart"):
                break
    last = selected[-1]
    if type(last).__name__ in ("StringQuotedStart", "String"):
        last_index = next((i for i, token in enumerate(tokens)
                           if token.pos == last.pos), None)
        if last_index is not None:
            for forward in range(last_index + 1, len(tokens)):
                kind = type(tokens[forward]).__name__
                if kind == "StringQuotedEnd":
                    selected[-1] = tokens[forward]
                    break
                if kind in ("Newline", "SequentialEnd"):
                    break
    return selected


def _insertion_offset(
    source: SourceFile,
    lyric_block: tuple[int, int] | None,
    lyrics: list,
    moment: Fraction,
) -> int | None:
    if lyric_block is None:
        return None
    block_start, block_end = lyric_block
    candidates = []
    tokens = source.tokens
    for lyric in lyrics:
        if lyric.moment < moment:
            continue
        token = source.token_for(lyric)
        if token is None or not (block_start <= token.pos < block_end):
            continue
        position = token.pos
        if type(token).__name__ == "StringQuotedEnd":
            index = next((i for i, candidate in enumerate(tokens)
                          if candidate is token), None)
            if index is not None:
                for back in range(index - 1, -1, -1):
                    kind = type(tokens[back]).__name__
                    if kind == "StringQuotedStart":
                        position = tokens[back].pos
                        break
                    if kind in ("Newline", "SequentialStart"):
                        break
        candidates.append(position)
    return min(candidates) if candidates else block_end


def plan_assign_range(
    path: Path,
    source_part: str,
    target_part: str,
    source_voice: str,
    target_voice: str,
    source_lyrics: str | None,
    target_lyrics: str | None,
    first_bar: int,
    last_bar: int,
    timeout: int = 120,
    text: str | None = None,
    target_first_bar: int | None = None,
    target_last_bar: int | None = None,
) -> AssignPlan:
    logger.info("assign plan: %s %s->%s bars %d-%d",
                path, source_part, target_part, first_bar, last_bar)
    if text is None:
        result = run_probe(path, timeout=timeout)
        text = path.read_text(encoding="utf-8")
    else:
        result = probe_text(path, text, timeout=timeout)
    workspace = load_workspace(path, text)
    scene = build_scene(result, voices=part_voices(workspace.layout) or None)
    if not (1 <= first_bar <= last_bar <= len(scene.bars)):
        raise SourceError("bar range is outside the scene")
    bars = scene.bars[first_bar - 1 : last_bar]
    start = bars[0].start
    end = bars[-1].start + bars[-1].duration
    after_source = scene.bars[last_bar] if last_bar < len(scene.bars) else bars[-1]
    if target_first_bar is None:
        target_first_bar = first_bar
        target_last_bar = last_bar
    elif target_last_bar is None:
        target_last_bar = target_first_bar + (last_bar - first_bar)
    if not (1 <= target_first_bar <= target_last_bar <= len(scene.bars)):
        raise SourceError("target bar range is outside the scene")
    target_bars = scene.bars[target_first_bar - 1 : target_last_bar]
    target_start = target_bars[0].start
    target_end = target_bars[-1].start + target_bars[-1].duration
    if target_end - target_start != end - start:
        raise SourceError(
            "source and target ranges must have the same total duration")
    if [(b.numerator, b.denominator) for b in bars] != [
            (b.numerator, b.denominator) for b in target_bars]:
        raise SourceError(
            "moving across a different time signature is not supported; "
            "choose ranges with the same meters")
    if source_part == target_part and not (
            end <= target_start or target_end <= start):
        raise SourceError("source and target ranges overlap in the same part")
    after_target = (scene.bars[target_last_bar]
                    if target_last_bar < len(scene.bars) else target_bars[-1])

    source_part_data = next((p for p in scene.parts if p.staff == source_part), None)
    target_part_data = next((p for p in scene.parts if p.staff == target_part), None)
    if source_part_data is None or target_part_data is None:
        raise SourceError("source or target part was not found")
    source_events = _events(source_part_data)
    target_events = _events(target_part_data)

    problem = (_boundary_error(source_events, start, "source")
               or _boundary_error(source_events, end, "source"))
    if problem:
        raise SourceError(problem)
    # Rests may cross a target boundary: they are split around the moved
    # music below. Notes may not.
    problem = (_boundary_error(target_events, target_start, "target", kinds=("note",))
               or _boundary_error(target_events, target_end, "target", kinds=("note",)))
    if problem:
        raise SourceError(problem)

    source_inside = [e for e in source_events if start <= e.moment < end]
    target_inside = [e for e in target_events
                     if target_start <= e.moment < target_end]
    if not any(e.kind == "note" for e in source_inside):
        raise SourceError("the source range has no notes")
    if any(e.kind == "note" for e in target_inside):
        raise SourceError("the target range is not silent")
    if not source_inside:
        raise SourceError("the range does not begin on a clean event boundary")
    if source_inside[0].moment != start:
        raise SourceError("the range does not begin on a clean bar boundary")
    target_start_event = next(
        (event for event in target_events
         if event.kind == "rest"
         and event.moment <= target_start < event.moment + (event.duration or 0)),
        None,
    )
    if target_start_event is None:
        raise SourceError("the target range does not begin on a rest")

    def voice_source(name: str) -> Any:
        found = workspace.definition(name)
        if found is None:
            raise SourceError(f"could not find the voice variable {name}")
        unit = found[0]
        block = unit.source.block_span(name)
        if block is None:
            raise SourceError(f"could not find the voice definition {name}")
        return unit.source, block, unit

    source_src, source_block, source_unit = voice_source(source_voice)
    target_src, target_block, target_unit = voice_source(target_voice)

    source_lyric_src = source_lyric_block = source_lyric_unit = None
    if source_lyrics:
        found_lyric = workspace.definition(source_lyrics)
        if found_lyric is not None:
            source_lyric_unit = found_lyric[0]
            source_lyric_src = source_lyric_unit.source
            source_lyric_block = source_lyric_src.block_span(source_lyrics)
    target_lyric_src = target_lyric_block = target_lyric_unit = None
    if target_lyrics:
        found_lyric = workspace.definition(target_lyrics)
        if found_lyric is not None:
            target_lyric_unit = found_lyric[0]
            target_lyric_src = target_lyric_unit.source
            target_lyric_block = target_lyric_src.block_span(target_lyrics)

    source_start_event = source_inside[0]
    source_next = next((e for e in source_events if e.moment >= end), None)
    source_start_token = source_src.token_for(source_start_event)
    source_end_offset = (_event_start(source_src, source_next)
                         if source_next else None)
    if source_start_token is None:
        raise SourceError("could not locate the first source event in the text")
    source_span_start = source_start_token.pos
    if source_next is not None and source_next.moment == end and source_end_offset is not None:
        source_span_end = trim_trailing_trivia(
            source_src, source_span_start, source_end_offset)
    else:
        source_span_end = _event_end(source_src, source_inside[-1])
    if source_span_end <= source_span_start:
        raise SourceError("empty source range")

    target_next = next(
        (e for e in target_events if e.moment >= target_end), None)
    target_end_event = next(
        (e for e in reversed(target_events)
         if e.moment < target_end <= e.moment + (e.duration or 0)),
        None,
    )
    if target_end_event is not None and target_end_event.kind != "rest":
        raise SourceError("a note extends into the end of the target range")
    before_duration = target_start - target_start_event.moment
    after_duration = (target_end_event.moment + (target_end_event.duration or 0)
                      - target_end if target_end_event is not None else Fraction(0))
    target_start_token = target_src.token_for(target_start_event)
    if target_start_token is None:
        raise SourceError("could not locate the first target rest in the text")
    target_span_start = target_start_token.pos
    # End at the last rest expression, not at the next event: commands after
    # the rest (\time, \key, \bar) belong to the continuation and must stay.
    last_target_event = target_end_event
    if last_target_event is None and target_inside:
        last_target_event = target_inside[-1]
    target_span_end = _event_end(
        target_src, last_target_event or target_start_event)
    target_span_end = trim_trailing_trivia(
        target_src, target_span_start, target_span_end)
    if target_span_end <= target_span_start:
        raise SourceError("empty target range")

    source_open = open_groups(source_src, source_block, source_span_start)
    source_open_end = open_groups(source_src, source_block, source_span_end)
    target_open = open_groups(target_src, target_block, target_span_start)
    target_open_end = open_groups(target_src, target_block, target_span_end)

    # A group that starts after the last event before the range belongs to
    # the range: drop its opening syntax with the music instead of leaving an
    # empty tuplet or << >> behind. The moved fragment replays it.
    source_previous = next(
        (e for e in reversed(source_events) if e.moment < start), None)
    target_previous = next(
        (e for e in reversed(target_events) if e.moment < target_start), None)
    absorbed_source = _absorbed(source_src, source_previous, source_open)
    absorbed_target = _absorbed(target_src, target_previous, target_open)
    content_start = source_span_start
    if absorbed_source:
        source_span_start = min(
            [source_span_start] + [group.start for group in absorbed_source])
    if absorbed_target:
        target_span_start = min(
            [target_span_start] + [group.start for group in absorbed_target])
    source_prefix = [g for g in source_open if g not in absorbed_source]
    target_prefix = [g for g in target_open if g not in absorbed_target]

    previous_notes = [event for event in source_events
                      if event.kind == "note" and event.moment < start]
    previous_note = None
    if previous_notes:
        last_moment = max(event.moment for event in previous_notes)
        previous_note = next(event for event in previous_notes
                             if event.moment == last_moment)
    if previous_note is not None:
        anchor = _pitch_anchor(source_src, previous_note)
    else:
        anchor = _relative_argument(source_src, source_block)

    raw_fragment = source_src.text[content_start:source_span_end]
    if source_inside:
        duration_text = source_inside[0].duration_text
        if duration_text and _SIMPLE_DURATION.match(duration_text):
            explicit, insert_at = _duration_state(source_src, source_inside[0])
            if not explicit and content_start <= insert_at <= source_span_end:
                offset = insert_at - content_start
                raw_fragment = (
                    raw_fragment[:offset] + duration_text + raw_fragment[offset:])
    fragment = raw_fragment.strip()
    source_meter = _meter(bars[0])
    target_meter = _meter(target_bars[0])
    source_after_meter = _meter(after_source)
    target_after_meter = _meter(after_target)
    moved_body = _wrap_fragment(fragment, source_open, source_open_end)
    relative = f"\\relative {anchor} " if anchor else ""
    moved = (f"\\time {target_meter} {relative}{{ {moved_body}\n}} "
             f"\\time {target_after_meter} ")
    rest_body = _rest_block(bars) + f" \\time {source_after_meter}"
    source_replacement = _replace_around(rest_body, source_prefix, source_open_end)
    target_pieces: list[str] = []
    if before_duration > 0:
        target_pieces.append(_rests_between(
            scene.bars, target_start_event.moment, target_start))
    target_pieces.append(moved)
    if after_duration > 0 and target_end_event is not None:
        target_pieces.append(_rests_between(
            scene.bars, target_end,
            target_end_event.moment + (target_end_event.duration or 0)))
    target_replacement = _replace_around(
        " ".join(target_pieces), target_prefix, target_open_end)
    check_fragment_constructs(
        source_src, source_span_start, source_span_end, "assign range")

    accumulator = PatchAccumulator(workspace, text)
    patches: list[Patch] = []
    source_patches: list[Patch] = []
    target_patches: list[Patch] = []

    def add_patch(unit: Any, patch: Patch, bucket: list[Patch]) -> None:
        accumulator.add(unit, patch)
        patches.append(patch)
        bucket.append(patch)

    add_patch(source_unit, Patch(
        source_span_start, source_span_end, source_replacement, "source-music",
        source_src.line_of(source_span_start)), source_patches)
    add_patch(target_unit, Patch(
        target_span_start, target_span_end, target_replacement, "target-music",
        target_src.line_of(target_span_start)), target_patches)
    logger.info(
        "assign cuts: source=%s..%s target=%s..%s before=%s after=%s meters=%s/%s",
        source_span_start, source_span_end, target_span_start, target_span_end,
        before_duration, after_duration, source_meter, target_meter,
    )
    logger.debug("source patch: %r -> %r",
                 source_src.text[source_span_start:source_span_end],
                 source_replacement)
    # A note that relied on the duration carried from before the range would
    # inherit the rest block's duration after the edit. Make it explicit.
    if source_next is not None and source_inside:
        duration_text = source_inside[-1].duration_text
        if duration_text and _SIMPLE_DURATION.match(duration_text):
            explicit, insert_at = _duration_state(source_src, source_next)
            if not explicit:
                add_patch(source_unit, Patch(
                    insert_at, insert_at, duration_text, "duration-anchor",
                    source_src.line_of(insert_at)), source_patches)
    if target_next is not None and target_next.duration_text:
        duration_text = target_next.duration_text
        if _SIMPLE_DURATION.match(duration_text):
            explicit, insert_at = _duration_state(target_src, target_next)
            if not explicit and not any(
                    p.start == insert_at for p in target_patches):
                add_patch(target_unit, Patch(
                    insert_at, insert_at, duration_text,
                    "target-duration-anchor",
                    target_src.line_of(insert_at)), target_patches)

    warnings: list[str] = []
    if source_prefix or source_open_end or target_prefix or target_open_end:
        warnings.append(
            "the range crossed a tuplet or << >> boundary; the group was split "
            "and re-opened")
    if before_duration > 0 or after_duration > 0:
        warnings.append(
            "the target rest crossed the range boundary and was split around "
            "the moved music")
    removed_comments = _comments_in(target_src, target_span_start, target_span_end)
    if removed_comments:
        warnings.append(
            f"{removed_comments} comment(s) inside the target range were replaced "
            "by the moved music")

    if source_lyrics:
        if source_lyric_block and source_lyric_src and source_lyric_unit:
            selected = _lyric_tokens(
                source_lyric_src, source_lyric_block, result.lyrics, start, end)
            if selected:
                lyric_start = selected[0].pos
                lyric_end = selected[-1].pos + len(str(selected[-1]))
                lyric_text = source_lyric_src.text[lyric_start:lyric_end].strip()
                add_patch(source_lyric_unit, Patch(
                    lyric_start, lyric_end, "", "source-lyrics",
                    source_lyric_src.line_of(lyric_start)), source_patches)
                if target_lyrics:
                    if target_lyric_block and target_lyric_src and target_lyric_unit:
                        insertion = _insertion_offset(
                            target_lyric_src, target_lyric_block,
                            result.lyrics, target_end)
                        if insertion is not None:
                            add_patch(target_lyric_unit, Patch(
                                insertion, insertion, f" {lyric_text} ",
                                "target-lyrics",
                                target_lyric_src.line_of(insertion)),
                                target_patches)
                    else:
                        warnings.append(
                            "target lyric block was not found; lyrics were not inserted")
                else:
                    warnings.append(
                        "target lyric variable was not supplied; sung syllables "
                        "were not moved")
        elif source_lyrics:
            warnings.append("source lyric block was not found")

    if source_next is not None and source_next.kind == "note":
        previous_pitch = None
        previous_notes = [
            event for event in source_events
            if event.kind == "note" and event.moment < start
        ]
        if previous_notes:
            last_moment = max(event.moment for event in previous_notes)
            previous_pitch = next(
                event.pitch for event in previous_notes
                if event.moment == last_moment)
        if previous_pitch is None:
            argument = _relative_argument(source_src, source_block)
            previous_pitch = _pitch_of_anchor(argument) if argument else None
        if previous_pitch is not None:
            anchor_patch = _source_pitch_anchor_patch(
                source_src, source_next, previous_pitch)
            if anchor_patch is not None and not any(
                    p.start == anchor_patch.start
                    and p.end == anchor_patch.end for p in source_patches):
                add_patch(source_unit, anchor_patch, source_patches)

    updated = accumulator.updated_main()
    for updated_file in accumulator.updated().values():
        if not _structurally_balanced(updated_file):
            raise SourceError(
                "the selected range would leave unbalanced braces after the "
                "edit; this usually means it starts or ends inside a tuplet, "
                "grace group, or << >> block")

    if os.environ.get("KOMPONIST_DEBUG_ASSIGN"):
        Path(os.environ["KOMPONIST_DEBUG_ASSIGN"]).write_text(updated, encoding="utf-8")
    compiled, candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=result.stderr, timeout=timeout,
        label="the moved range")
    before = result.lengths.get(source_voice)
    after = candidate.lengths.get(source_voice)
    if before is not None and after != before:
        raise SourceError(
            f"internal check: source voice length changed from {before} to {after}")
    before = result.lengths.get(target_voice)
    after = candidate.lengths.get(target_voice)
    if before is not None and after != before:
        raise SourceError(
            f"internal check: target voice length changed from {before} to {after}")

    def notes_of(probe_result: ProbeResult, staff: str) -> list[tuple]:
        part = next((p for p in probe_result.parts if p.staff == staff), None)
        if part is None:
            return []
        return sorted((e.moment, e.duration, e.pitch) for e in part.notes)

    moved_notes = [
        (e.moment, e.duration, e.pitch)
        for e in source_events
        if e.kind == "note" and start <= e.moment < end
    ]
    delta = target_start - start
    expected_source = [
        note for note in notes_of(result, source_part)
        if not (start <= note[0] < end)
    ]
    if source_part == target_part:
        expected_source = [
            note for note in expected_source
            if not (target_start <= note[0] < target_end)
        ]
    expected_target = sorted([
        note for note in notes_of(result, target_part)
        if not (target_start <= note[0] < target_end)
        and not (source_part == target_part and start <= note[0] < end)
    ] + [(m + delta, d, p) for m, d, p in moved_notes])
    if source_part == target_part:
        if notes_of(candidate, source_part) != sorted(expected_target):
            raise SourceError(
                "internal check: moved notes do not keep their original "
                "pitches, durations, and positions")
    else:
        if notes_of(candidate, source_part) != sorted(expected_source):
            raise SourceError(
                "internal check: notes outside the moved source range changed")
        if notes_of(candidate, target_part) != sorted(expected_target):
            raise SourceError(
                "internal check: moved notes do not keep their original "
                "pitches, durations, and positions")

    logger.info("assign plan ok: %d patches", len(patches))
    plan = AssignPlan(
        source=workspace.main.source,
        updated=updated,
        diff=accumulator.diff() if accumulator.changed()
        else unified_diff(text, updated, str(path)),
        compile=compiled,
        patches=sorted(patches, key=lambda patch: patch.start),
        source_part=source_part,
        target_part=target_part,
        first_bar=first_bar,
        last_bar=last_bar,
        moved_events=len(source_inside),
        moved_notes=sum(1 for e in source_inside if e.kind == "note"),
        candidate=candidate,
        warnings=warnings,
        target_first_bar=target_first_bar,
        target_last_bar=target_last_bar,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan

def apply_assign(plan: AssignPlan, backup: bool = True) -> Path | None:
    logger.info("assign apply: %s %s->%s bars %d-%d",
                plan.source.path, plan.source_part, plan.target_part,
                plan.first_bar, plan.last_bar)
    return plan.apply(backup=backup)
