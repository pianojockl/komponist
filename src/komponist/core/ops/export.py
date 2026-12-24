"""Build standalone part and piano-vocal scores from a source score."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, cast

import ly.lex

from ..bars import meter_at, span_rests
from ..compile import CompileResult, compile_text
from ..model import Bar, Scene, build_scene, scene_for_staff
from ..parts import (  # noqa: E402  (module has no side effects)
    PartBinding,
    _expression_end,
    _kind,
    _match,
    _new_music_index,
    _significant,
)
from ..probe import Event, Mark, ProbeError, ProbeResult, probe_text, run_probe
from ..probe import Part as ProbePart
from ..repeats import check_fragment_constructs, constructs, expand_tag_bounds
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    apply_patches,
    open_groups,
    trim_trailing_trivia,
)
from ..validate import reject_new_warnings
from ..workspace import (  # noqa: E402
    SourceUnit,
    Workspace,
    load_workspace,
    source_top_block,
    source_version,
)
from .assign import (
    _SIMPLE_DURATION,
    _duration_state,
    _event_end,
    _event_start,
    _events,
    _lyric_tokens,
    _pitch_anchor,
    _relative_argument,
    _rest_sequence,
    _wrap_fragment,
)
from .insert import _active_bindings


@dataclass(frozen=True)
class ExportSpec:
    vocal: tuple[str, ...] = ()
    cue: tuple[str, ...] = ()
    piano: bool = True
    global_line: bool = True
    title: str = ""
    # A general instrumental / band / pianist sheet: the named part keeps its
    # original staff expression (structure, marks, clefs, multi-voice parts),
    # extra_staves adds complete additional parts, and vocal_reduction puts
    # selected singers on one condensed staff (with lyrics) below/above them.
    instrument: str | None = None
    extra_staves: tuple[str, ...] = ()
    vocal_reduction: tuple[str, ...] = ()
    chords: bool = False
    transpose: str | None = None
    keep_tags: tuple[str, ...] = ()
    remove_tags: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        if self.instrument:
            base = self.instrument
        elif len(self.vocal) == 1:
            base = self.vocal[0]
        else:
            base = "piano-vocal"
        return f"{base}-transposed" if self.transpose else base


@dataclass(frozen=True)
class Overlap:
    bar: int
    primary: str
    others: tuple[str, ...]


@dataclass
class VocalLine:
    music: str
    lyrics: str
    second_music: str = ""
    second_lyrics: str = ""
    warnings: list[str] = field(default_factory=list)
    overlaps: list[Overlap] = field(default_factory=list)


@dataclass
class ExportPlan:
    source: SourceFile
    text: str
    compile: CompileResult
    spec: ExportSpec
    warnings: list[str] = field(default_factory=list)
    overlaps: list[Overlap] = field(default_factory=list)
    candidate: ProbeResult | None = None


# ---------------------------------------------------------------------------
# Token helpers


def _tempo_end(tokens: list, index: int) -> int:
    cursor = index + 1
    depth = 0
    last = tokens[index]
    while cursor < len(tokens):
        token = tokens[cursor]
        kind = _kind(token)
        if kind == "OpenBracket":
            depth += 1
        elif kind == "CloseBracket":
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and kind in (
                "Newline", "Note", "Rest", "Command", "PitchCommand", "Clef",
                "Tempo", "SequentialEnd", "SimultaneousEnd", "BarLine"):
            break
        last = token
        cursor += 1
    return int(last.pos) + len(str(last))


def _mark_end(tokens: list, index: int) -> int:
    """End of `\\mark` *plus its markup argument* — never the whole line.

    `\\mark \\markup \\rounded-box "A" c4` keeps the music that follows.
    """
    token = tokens[index]
    cursor = _significant(tokens, index + 1)
    if cursor is None:
        return int(token.pos) + len(str(token))
    head = tokens[cursor]
    if _kind(head) == "Command":  # \mark \default, \mark 3
        return int(head.pos) + len(str(head))
    if _kind(head) != "MarkupStart":
        return int(head.pos) + len(str(head))

    last = head
    following = _significant(tokens, cursor + 1)

    # \\markup \\command* followed by one argument (a quoted string or a
    # number). Anything else — a note, for instance — is not part of the mark.
    def bracket_end(start: int) -> int:
        depth = 1
        for cursor in range(start + 1, len(tokens)):
            name = _kind(tokens[cursor])
            if name == "OpenBracketMarkup":
                depth += 1
            elif name == "CloseBracketMarkup":
                depth -= 1
                if depth == 0:
                    return int(tokens[cursor].pos) + len(str(tokens[cursor]))
        return int(tokens[-1].pos) + len(str(tokens[-1]))

    scan = following
    while scan is not None:
        kind = _kind(tokens[scan])
        if kind == "OpenBracketMarkup":
            return bracket_end(scan)
        if kind == "MarkupCommand":
            last = tokens[scan]
            scan = _significant(tokens, scan + 1)
            continue
        if kind in ("StringQuotedStart", "String", "IntegerValue",
                    "DecimalValue", "Fraction"):
            last = tokens[scan]
            if kind == "StringQuotedStart":
                inner = _significant(tokens, scan + 1)
                while (inner is not None
                       and _kind(tokens[inner]) != "StringQuotedEnd"):
                    last = tokens[inner]
                    inner = _significant(tokens, inner + 1)
                if inner is not None:
                    last = tokens[inner]
            break
        break
    return int(last.pos) + len(str(last))


# ---------------------------------------------------------------------------
# Source inspection


def _bar_at(scene: Scene, moment: Fraction) -> Bar:
    result = scene.bars[0]
    for bar in scene.bars:
        if bar.start <= moment:
            result = bar
        else:
            break
    return result


def _part_for(result: ProbeResult, target: Any) -> ProbePart | None:
    """The probe part for a display name or a discovered binding.

    An inline part may report a staff name ("-" or the piano's instrument
    name) that differs from the friendly display name, so the binding's staff
    is tried first.
    """
    if isinstance(target, PartBinding):
        display, staff = target.display, target.staff
    else:
        display, staff = target, None
    if staff:
        found = next((part for part in result.parts if part.staff == staff), None)
        if found is not None:
            return found
    return next((part for part in result.parts if part.staff == display), None)


def _clef_between(source: SourceFile, start: int, end: int) -> str | None:
    for index, token in enumerate(source.tokens):
        if token.pos < start or token.pos >= end:
            continue
        if _kind(token) != "Clef":
            continue
        following = _significant(source.tokens, index + 1)
        if following is None:
            continue
        value = source.tokens[following]
        if _kind(value) == "String":
            return f'"{str(value)}"'
        if _kind(value) == "StringQuotedStart":
            inner = _significant(source.tokens, following + 1)
            if inner is not None and _kind(source.tokens[inner]) == "String":
                return f'"{str(source.tokens[inner])}"'
        return str(value)
    return None


def _part_clef(workspace: Workspace, binding: PartBinding) -> str:
    clef = _clef_between(workspace.main.source,
                         binding.define_start, binding.define_end)
    if clef:
        return clef
    if binding.voice:
        for unit in workspace.instance_units(binding.voice):
            block = unit.source.block_span(binding.voice)
            if block is not None:
                clef = _clef_between(unit.source, block[0], block[1])
                if clef:
                    return clef
    return "treble"


def _piano_voices(source: SourceFile, binding: PartBinding
                  ) -> tuple[str | None, str | None, str | None]:
    dynamics = None
    tokens = source.tokens
    for index, token in enumerate(tokens):
        if token.pos < binding.define_start or token.pos >= binding.define_end:
            continue
        if _kind(token) != "New":
            continue
        context = _significant(tokens, index + 1)
        if context is None or str(tokens[context]) != "Dynamics":
            continue
        command = _significant(tokens, context + 1)
        if command is not None and _kind(tokens[command]) == "UserCommand":
            dynamics = str(tokens[command])[1:]
            break
    right = binding.voices[0] if binding.voices else None
    left = binding.voices[1] if len(binding.voices) > 1 else None
    return right or None, left or None, dynamics


def _source_commands(source: SourceFile, block: tuple[int, int],
                     events: list[Event]) -> list[tuple[Fraction, str, str]]:
    """(moment, kind, source text) for \\key and \\tempo in a voice block."""
    tokens = source.tokens
    result: list[tuple[Fraction, str, str]] = []
    event_points = sorted(
        (event.line, event.column, event.moment)
        for event in events if source.contains(event))

    def moment_after(line: int, column: int) -> Fraction | None:
        for event_line, event_column, moment in event_points:
            if (event_line, event_column) > (line, column):
                return moment
        return None

    for index, token in enumerate(tokens):
        if token.pos < block[0] or token.pos >= block[1]:
            continue
        kind = _kind(token)
        if kind == "PitchCommand" and str(token) == "\\key":
            mode = None
            for cursor in range(index + 1, len(tokens)):
                candidate = _kind(tokens[cursor])
                if candidate == "KeySignatureMode":
                    mode = tokens[cursor]
                    break
                if candidate in ("Space", "Newline", "Note"):
                    continue
                break
            if mode is None:
                continue
            text = source.text[token.pos:mode.pos + len(str(mode))]
            moment = moment_after(source.line_of(token.pos),
                                  source.line_col(token.pos)[1] - 1)
            if moment is not None:
                result.append((moment, "key", text))
        elif kind == "Tempo":
            end = _tempo_end(tokens, index)
            text = source.text[token.pos:end].strip()
            moment = moment_after(source.line_of(token.pos),
                                  source.line_col(token.pos)[1] - 1)
            if moment is not None:
                result.append((moment, "tempo", text))
    return result


# ---------------------------------------------------------------------------
# Global line


def _metered_rests(bars: list[Bar], start: Fraction, end: Fraction) -> str:
    """Rests for a span, emitting \\time only when the meter changes."""
    return span_rests(bars, start, end, meters="changes")


def _spacer(duration: Fraction) -> str:
    return _rest_sequence(duration, "s")


_meter_at = meter_at


def _time_marker(meter: tuple[int, int]) -> str:
    return f"\\time {meter[0]}/{meter[1]}"


def _last_meter(text: str, fallback: tuple[int, int] | None
                ) -> tuple[int, int] | None:
    found = re.findall(r"\\time\s+(\d+)/(\d+)", text)
    if not found:
        return fallback
    return (int(found[-1][0]), int(found[-1][1]))


def _mark_music(scene: Scene, result: ProbeResult,
                commands: list[tuple[Fraction, str, str]],
                with_marks: bool = True) -> str:
    """Silent voice: keys always, tempo and marks when requested.

    It lives inside the singer's staff, so marks print above the part
    without adding an extra empty staff. Spacers carry absolute whole-note
    durations, so no meter commands are needed here.
    """
    events: dict[int, list[tuple[Fraction, str]]] = {}
    for moment, _command_kind, text in commands:
        bar = _bar_at(scene, moment)
        events.setdefault(bar.number, []).append((moment - bar.start, text))
    if with_marks:
        for mark in result.marks:
            bar = _bar_at(scene, mark.moment)
            label = mark.label.replace('"', '\\"')
            events.setdefault(bar.number, []).append(
                (mark.moment - bar.start,
                 f'\\mark \\markup \\rounded-box "{label}"'))
    pieces: list[str] = []
    for bar in scene.bars:
        cursor = Fraction(0)
        for offset, text in sorted(events.get(bar.number, []),
                                   key=lambda item: item[0]):
            if offset > cursor:
                pieces.append(_spacer(offset - cursor))
            cursor = offset
            pieces.append(text)
        if cursor < bar.duration:
            pieces.append(_spacer(bar.duration - cursor))
    return " ".join(pieces)


# ---------------------------------------------------------------------------
# Vocal line


@dataclass(frozen=True)
class _Segment:
    singer: str | None
    start: Fraction
    end: Fraction
    clef: str | None
    points: tuple[tuple[Fraction, str], ...] = ()
    meters: tuple[tuple[Fraction, tuple[int, int]], ...] = ()


_CLEF_RANK = {
    "bass": 0, "bass_8": 0,
    "treble_8": 1, "tenor": 1,
    "alto": 2,
    "treble": 3, "treble^8": 3, "treble_^8": 3,
}


def _bar_activity(result: ProbeResult, bindings: list[PartBinding],
                  scene: Scene) -> list[tuple[str, ...]]:
    """Singers sounding in each bar, earliest entrance first."""
    parts = {binding.display: _part_for(result, binding)
             for binding in bindings}
    activity: list[tuple[str, ...]] = []
    for bar in scene.bars:
        start = bar.start
        end = start + bar.duration
        active: list[tuple[Fraction, str]] = []
        for display, part in parts.items():
            if part is None:
                continue
            starts = [
                event.moment for event in part.events
                if event.kind == "note"
                and event.moment < end
                and event.moment + (event.duration or 0) > start
            ]
            if starts:
                active.append((min(starts), display))
        active.sort()
        activity.append(tuple(name for _, name in active))
    return activity


def _bar_primaries(activity: list[tuple[str, ...]],
                   scene: Scene) -> tuple[list[str | None], list[Overlap]]:
    primaries: list[str | None] = []
    overlaps: list[Overlap] = []
    previous: str | None = None
    for bar, names in zip(scene.bars, activity, strict=False):
        if not names:
            primary = None
        elif len(names) == 1:
            primary = names[0]
        elif previous is not None and previous in names:
            primary = previous
        else:
            primary = names[0]
        if len(names) > 1:
            assert primary is not None
            overlaps.append(Overlap(
                bar.number, primary,
                tuple(name for name in names if name != primary)))
        primaries.append(primary)
        previous = primary
    return primaries, overlaps


def _runs(primaries: list[str | None], scene: Scene
          ) -> list[tuple[str | None, Fraction, Fraction]]:
    runs: list[tuple[str | None, Fraction, Fraction]] = []
    index = 0
    while index < len(primaries):
        name = primaries[index]
        end = index + 1
        while end < len(primaries) and primaries[end] == name:
            end += 1
        runs.append((name, scene.bars[index].start,
                     scene.bars[end - 1].start + scene.bars[end - 1].duration))
        index = end
    return runs


def _normalize_clef(clef: str) -> str:
    return clef.strip().strip('"')


def _middle_clef(clefs: list[str]) -> str:
    """A compromise clef for two voices on one staff.

    Adjacent clefs (bass and treble_8, for example) keep the first one; when
    the voices are far apart, vocal tenor clef is the usual middle ground.
    """
    names = [_normalize_clef(clef) for clef in clefs]
    if len(set(names)) <= 1:
        return clefs[0]
    ranks = [_CLEF_RANK.get(name, 3) for name in names]
    if max(ranks) - min(ranks) <= 1:
        return clefs[0]
    if min(ranks) <= 1:
        return '"treble_8"'
    return '"treble"'


def _metered_spacers(bars: list[Bar], start: Fraction, end: Fraction) -> str:
    """Invisible skips for a secondary voice, with meter changes."""
    return span_rests(bars, start, end, symbol="s", meters="changes")


def _strip_controls(text: str, names: set[str]) -> str:
    """Remove simple commands (and their arguments) from copied music."""
    tokens = list(ly.lex.state("lilypond").tokens(text))
    patches: list[Patch] = []
    for index, token in enumerate(tokens):
        command = str(token)
        if command not in names:
            continue
        if command == "\\mark":
            end = _mark_end(tokens, index)
        elif command == "\\tempo":
            end = _tempo_end(tokens, index)
        elif command == "\\key":
            first = _significant(tokens, index + 1)
            if first is None:
                continue
            second = _significant(tokens, first + 1)
            last = tokens[second] if second is not None else tokens[first]
            end = last.pos + len(str(last))
        else:
            following = _significant(tokens, index + 1)
            if following is None:
                continue
            last = tokens[following]
            if _kind(last) == "StringQuotedStart":
                cursor = following + 1
                while (cursor < len(tokens)
                       and _kind(tokens[cursor]) != "StringQuotedEnd"):
                    last = tokens[cursor]
                    cursor += 1
                if cursor < len(tokens):
                    last = tokens[cursor]
            end = last.pos + len(str(last))
        patches.append(Patch(token.pos, end, "", "strip", 0))
    return apply_patches(text, patches)


def _duration_insertion(source: SourceFile, event: Event,
                        span_start: int) -> tuple[int, str] | None:
    text = event.duration_text
    if not text or not _SIMPLE_DURATION.match(text):
        return None
    explicit, insert_at = _duration_state(source, event)
    if explicit or not (span_start <= insert_at):
        return None
    return insert_at - span_start, text


def _name_insertion(source: SourceFile, note: Event, span_start: int,
                    display: str) -> tuple[int, str] | None:
    token = source.token_for(note)
    if token is None:
        return None
    tokens = source.tokens
    index = next((i for i, candidate in enumerate(tokens) if candidate is token), None)
    if index is None:
        return None
    cursor = index + 1
    while cursor < len(tokens) and _kind(tokens[cursor]) == "Octave":
        cursor += 1
    while cursor < len(tokens) and _kind(tokens[cursor]) in (
            "Length", "Dot", "Dots", "Scaling"):
        cursor += 1
    previous = tokens[cursor - 1]
    offset = previous.pos + len(str(previous))
    if offset < span_start:
        return None
    escaped = display.replace('"', '\\"')
    return offset - span_start, f'^\\markup \\italic "{escaped}"'


def _apply_insertions(text: str, insertions: list[tuple[int, str]]) -> str:
    for offset, value in sorted(insertions, key=lambda item: item[0], reverse=True):
        text = text[:offset] + value + text[offset:]
    return text


def _balance_fragment(text: str) -> str:
    """Close or drop slurs, ties and hairpins that the fragment boundary cut.

    A copied run may start inside a slur or hairpin from an earlier bar or end
    on one that continued in the source. In a standalone part those would print
    ``cannot end slur`` / ``unterminated tie`` / ``unterminated decrescendo``;
    balancing them keeps the cut clean without changing the copied notes.
    """
    tokens = list(ly.lex.state("lilypond").tokens(text))
    slurs = 0
    hairpin_open = False
    removals: list[tuple[int, int]] = []
    for token in tokens:
        kind = _kind(token)
        value = str(token)
        if kind == "SlurStart":
            slurs += 1
        elif kind == "SlurEnd":
            if slurs:
                slurs -= 1
            else:
                removals.append((token.pos, token.pos + len(value)))
        elif kind in ("Dynamic", "Unparsed") and value.startswith("\\"):
            if value in ("\\<", "\\>", "\\cresc", "\\decresc",
                         "\\dim", "\\cr"):
                hairpin_open = True
            elif value == "\\!":
                if hairpin_open:
                    hairpin_open = False
                else:
                    removals.append((token.pos, token.pos + len(value)))
        elif kind == "Unparsed":
            # python-ly can combine punctuation into one token, e.g. ``(~``.
            for offset, char in enumerate(value):
                if char == "(":
                    slurs += 1
                elif char == ")":
                    if slurs:
                        slurs -= 1
                    else:
                        removals.append((token.pos + offset,
                                         token.pos + offset + 1))
    significant = [token for token in tokens
                   if _kind(token) not in
                   ("Space", "Newline", "LineComment", "BlockComment")]
    if significant:
        last = significant[-1]
        last_text = str(last)
        if last_text.endswith("~") and _kind(last) in (
                "Unparsed", "Tie", "TiePost"):
            pos = last.pos + len(last_text) - 1
            removals.append((pos, pos + 1))
    for start_pos, end_pos in sorted(removals, reverse=True):
        text = text[:start_pos] + text[end_pos:]
    if slurs:
        text = text.rstrip() + " " + ")" * slurs
    if hairpin_open:
        text = text.rstrip() + " \\!"
    return text

def _transposition_controls(source: SourceFile, block: tuple[int, int] | None,
                           span_start: int) -> tuple[str | None, str | None]:
    """Return (``\\transposition`` argument, ``\\transpose`` arguments)."""
    if block is None:
        return None, None
    tokens = source.tokens
    transposition_arg = None
    for index, token in enumerate(tokens):
        if str(token) != "\\transposition":
            continue
        if not (block[0] <= token.pos < span_start):
            continue
        cursor = index + 1
        while cursor < len(tokens) and type(tokens[cursor]).__name__ in (
                "Space", "Newline"):
            cursor += 1
        if cursor < len(tokens):
            transposition_arg = str(tokens[cursor])
    transpose_args = None
    for index in range(len(tokens) - 1, -1, -1):
        token = tokens[index]
        if token.pos >= block[0]:
            continue
        if block[0] - token.pos > 300:
            break
        if str(token) != "\\transpose":
            continue
        opener = next(
            (i for i in range(index + 1, len(tokens))
             if tokens[i].pos + len(str(tokens[i])) == block[0]
             or tokens[i].pos == block[0] - 1),
            None,
        )
        if opener is not None:
            transpose_args = source.text[token.pos + len(str(token)):
                                          tokens[opener].pos].strip()
        break
    return transposition_arg, transpose_args


def _vocal_fragment(workspace: Workspace, result: ProbeResult, scene: Scene,
                    singer: str, binding: PartBinding, part: ProbePart,
                    start: Fraction, end: Fraction, *,
                    gaps: str = "rest", include_name: bool = True,
                    strip_controls: bool = False,
                    strip_marks: bool = False,
                    clef_points: list[tuple[Fraction, str]] | None = None,
                    meter_points: list[tuple[Fraction, tuple[int, int]]]
                    | None = None,
                    cursor: Fraction | None = None
                    ) -> tuple[str, str, list[str], Fraction]:
    """Copy one singer's source music for a span, with alignment gaps.

    *cursor* is the moment the voice has actually reached; a tied note kept
    in full may put it past *start*. Gaps are measured from the cursor, so
    the following bars keep their alignment. Returns the new cursor.
    """
    warnings: list[str] = []
    cursor = start if cursor is None else cursor
    filler = _metered_rests if gaps == "rest" else _metered_spacers
    if part is None:
        return (filler(scene.bars, cursor, end), "",
                [f"{singer}: no probe data; skipped"], end)
    events = _events(part)
    first = next((event for event in events if event.moment >= start), None)
    source = workspace.main.source
    chosen_block: tuple[int, int] | None = None
    if first is not None:
        for voice_name in binding.voices:
            for unit in workspace.instance_units(voice_name):
                block = unit.source.block_span(voice_name)
                token = unit.source.token_for(first)
                if (block is not None and token is not None
                        and block[0] <= token.pos < block[1]):
                    source = unit.source
                    chosen_block = block
                    break
            if chosen_block is not None:
                break
        if chosen_block is None and binding.voice:
            block = source.block_span(binding.voice)
            token = source.token_for(first)
            if (block is not None and token is not None
                    and block[0] <= token.pos < block[1]):
                chosen_block = block
    if first is None or first.moment >= end:
        return filler(scene.bars, cursor, end), "", [], end
    copy_start = max(start, cursor)
    if first.moment < copy_start:
        warnings.append(
            f"{singer}: a note from the previous passage still sounds at the "
            f"entrance in bar {_bar_at(scene, first.moment).number}; the "
            "phrase starts at that point")
    leading = (filler(scene.bars, copy_start, first.moment)
               if first.moment > copy_start else "")

    last = None
    for event in events:
        if event.moment < end:
            last = event
        else:
            break
    if last is None:
        return filler(scene.bars, start, end), "", [], cursor
    last_end = last.moment + (last.duration or 0)
    trailing = ""
    next_event = next((event for event in events if event.moment >= end), None)
    start_offset = _event_start(source, first)
    if start_offset is None:
        raise SourceError(f"could not locate an event at line {first.line}")
    span_start = start_offset
    if next_event is not None and next_event.moment == end:
        next_start = _event_start(source, next_event)
        span_end = (next_start if next_start is not None
                    else _event_end(source, last))
    else:
        span_end = _event_end(source, last)
        if last_end < end:
            trailing = filler(scene.bars, last_end, end)
        elif last_end > end:
            warnings.append(
                f"{singer}: bar {_bar_at(scene, start).number} ends on a tie; "
                "the note was kept in full, so the bars after it in this "
                "voice shift by the extra length")
    span_end = trim_trailing_trivia(source, span_start, span_end)
    if span_end <= span_start:
        return filler(scene.bars, cursor, end), "", warnings, end
    span_start, span_end = expand_tag_bounds(source, span_start, span_end)
    # Include complete \repeat unfold constructs when the whole repeat lies
    # inside the requested musical range; partial slices are refused below.
    changed = True
    while changed:
        changed = False
        for item in constructs(source):
            if item.kind != "repeat-unfold":
                continue
            if item.start >= span_end or item.end <= span_start:
                continue
            inside = []
            for event in events:
                token = source.token_for(event)
                if token is not None and item.start <= token.pos < item.end:
                    inside.append(event)
            if not inside:
                continue
            repeat_start = min(event.moment for event in inside)
            repeat_end = max(event.moment + (event.duration or 0)
                             for event in inside)
            if start <= repeat_start and repeat_end <= end:
                new_start = min(span_start, item.start)
                new_end = max(span_end, item.end)
                if new_start != span_start or new_end != span_end:
                    span_start, span_end = new_start, new_end
                    changed = True
    block_span = chosen_block
    open_at_start = (open_groups(source, block_span, span_start)
                     if block_span is not None else [])
    open_at_end = (open_groups(source, block_span, span_end)
                   if block_span is not None else [])

    check_fragment_constructs(source, span_start, span_end, singer)
    fragment = source.text[span_start:span_end]
    fragment = fragment.replace("\\rounded-box", "\\italic")
    insertions: list[tuple[int, str]] = []
    duration = _duration_insertion(source, first, span_start)
    if duration is not None:
        insertions.append(duration)
    first_note = next(
        (event for event in events
         if event.kind == "note" and start <= event.moment < end), None)
    if include_name and first_note is not None and '\\italic "' not in fragment:
        insertion = _name_insertion(source, first_note, span_start, singer)
        if insertion is not None:
            offset, value = insertion
            if duration is not None and duration[0] <= offset:
                offset += len(duration[1])
            insertions.append((offset, value))
    # Inline clef changes travel as a placeholder: the strip below removes
    # every \clef the *source* contained, ours must survive it.
    trailing_clefs: list[str] = []
    for moment, clef in (clef_points or []):
        next_event = next((item for item in events if item.moment >= moment), None)
        token = (None if next_event is None or next_event.moment >= end
                 else source.token_for(next_event))
        if token is None or token.pos < span_start:
            trailing_clefs.append(f"@KLEF@ {clef}")
            continue
        insertions.append((token.pos - span_start, f"@KLEF@ {clef} "))
    for moment, meter in (meter_points or []):
        next_event = next((item for item in events if item.moment >= moment), None)
        token = (None if next_event is None or next_event.moment >= end
                 else source.token_for(next_event))
        marker = f"@TIME@ {meter[0]}/{meter[1]} "
        if token is None or token.pos < span_start:
            trailing_clefs.append(marker)
            continue
        insertions.append((token.pos - span_start, marker))
    fragment = _apply_insertions(fragment, insertions)
    if open_at_start or open_at_end:
        fragment = _wrap_fragment(fragment, open_at_start, open_at_end)
    if trailing_clefs:
        fragment = fragment + "\n" + " ".join(trailing_clefs)
    if strip_controls:
        fragment = _strip_controls(
            fragment, {"\\clef", "\\time", "\\key", "\\tempo", "\\mark"})
    else:
        names = {"\\clef"}
        if strip_marks:
            names |= {"\\mark", "\\tempo"}
        fragment = _strip_controls(fragment, names)
    fragment = fragment.replace("@KLEF@", "\\clef")
    fragment = fragment.replace("@TIME@", "\\time")
    fragment = _balance_fragment(fragment)

    # The fragment was written against the singer's own last note before the
    # run, even if that note was dropped from an overlap.
    previous_notes = [event for event in events
                      if event.kind == "note" and event.moment < start]
    anchor_event = None
    if previous_notes:
        last_moment = max(event.moment for event in previous_notes)
        anchor_event = next(event for event in previous_notes
                            if event.moment == last_moment)
    if anchor_event is not None:
        anchor = _pitch_anchor(source, anchor_event)
    else:
        block = chosen_block
        anchor = _relative_argument(source, block) if block else None
    music = (f"\\relative {anchor} {{ {fragment}\n}}" if anchor
             else f"{{ {fragment}\n}}")
    transposition_arg, transpose_args = _transposition_controls(
        source, chosen_block, span_start)
    if transposition_arg:
        music = f"\\transposition {transposition_arg} {music}"
    if transpose_args:
        music = f"\\transpose {transpose_args} {{ {music}\n}}"

    lyric_source = source
    lyric_block = None
    if binding.lyric:
        for unit in workspace.instance_units(binding.lyric):
            block = unit.source.block_span(binding.lyric)
            if block is not None:
                lyric_source = unit.source
                lyric_block = block
                break
    selected = _lyric_tokens(
        lyric_source, lyric_block, result.lyrics, start, end)
    lyrics = ""
    if selected:
        lyric_start = selected[0].pos
        lyric_end = selected[-1].pos + len(str(selected[-1]))
        lyrics = lyric_source.text[lyric_start:lyric_end].strip()

    if first.moment < copy_start:
        # The fragment was appended at the cursor, so its own duration is
        # what advances the voice now.
        actual_end = copy_start + (last_end - first.moment)
        trailing = (filler(scene.bars, actual_end, end)
                    if actual_end < end else "")
        next_cursor = max(actual_end, end)
    else:
        next_cursor = max(last_end, end)
    pieces = [leading, music, trailing]
    return (" ".join(piece for piece in pieces if piece), lyrics, warnings,
            next_cursor)


def _primary_segments(activity: list[tuple[str, ...]],
                      primaries: list[str | None],
                      clef_map: dict[str, str],
                      scene: Scene) -> list[_Segment]:
    """One segment per primary run; clef changes are inline points.

    Splitting a run at every clef change would break ties that sound across
    the boundary. Instead each run stays one copied fragment and the staff
    clef changes are inserted right before the first note of the new passage.
    """
    desired: list[str | None] = []
    for names, _primary in zip(activity, primaries, strict=False):
        if not names:
            desired.append(None)
        elif len(names) == 1:
            desired.append(clef_map[names[0]])
        else:
            desired.append(_middle_clef([clef_map[name] for name in names]))
    effective: list[str | None] = []
    last = None
    for clef in desired:
        if clef is not None:
            last = clef
        effective.append(last)

    positions = {bar.start: index for index, bar in enumerate(scene.bars)}
    segments: list[_Segment] = []
    for singer, start, end in _runs(primaries, scene):
        first = positions[start]
        after = first
        while after < len(scene.bars) and scene.bars[after].start < end:
            after += 1
        points: list[tuple[Fraction, str]] = []
        meters: list[tuple[Fraction, tuple[int, int]]] = []
        for cursor in range(first + 1, after):
            current_clef = effective[cursor]
            if (current_clef is not None
                    and current_clef != effective[cursor - 1]):
                points.append((scene.bars[cursor].start, current_clef))
            bar = scene.bars[cursor]
            previous = scene.bars[cursor - 1]
            if (bar.numerator, bar.denominator) != (previous.numerator,
                                                    previous.denominator):
                meters.append(
                    (bar.start, (bar.numerator, bar.denominator)))
        segments.append(_Segment(
            singer, start, end, effective[first], tuple(points),
            tuple(meters)))
    return segments


def _secondary_runs(activity: list[tuple[str, ...]],
                    primaries: list[str | None],
                    scene: Scene
                    ) -> tuple[list[tuple[str, Fraction, Fraction]], list[str]]:
    """Bars where a second singer sounds, grouped by that singer."""
    runs: list[tuple[str, Fraction, Fraction]] = []
    warnings: list[str] = []
    trio: tuple[int, int, str, tuple[str, ...]] | None = None

    def flush() -> None:
        nonlocal trio
        if trio is None:
            return
        first, last, primary, others = trio
        span = f"bar {first}" if first == last else f"bars {first}–{last}"
        warnings.append(
            f"{span}: {', '.join((primary,) + others)} overlap; only "
            f"{primary} and {others[0]} are engraved")
        trio = None

    for bar, names, primary in zip(scene.bars, activity, primaries, strict=False):
        others = [name for name in names if name != primary]
        if not others:
            flush()
            continue
        if len(others) > 1:
            assert primary is not None
            key = (primary, tuple(others))
            if (trio is not None and trio[3] == key[1] and trio[2] == key[0]
                    and trio[1] == bar.number - 1):
                trio = (trio[0], bar.number, key[0], key[1])
            else:
                flush()
                trio = (bar.number, bar.number, key[0], key[1])
        else:
            flush()
        singer = others[0]
        if (runs and runs[-1][0] == singer
                and runs[-1][2] == bar.start):
            runs[-1] = (singer, runs[-1][1], bar.start + bar.duration)
        else:
            runs.append((singer, bar.start, bar.start + bar.duration))
    flush()
    return runs, warnings


def _merge_vocal(workspace: Workspace, result: ProbeResult, scene: Scene,
                 bindings: list[PartBinding], *,
                 with_second_voice: bool = True,
                 strip_marks: bool = False) -> VocalLine:
    displays = tuple(binding.display for binding in bindings)
    by_display = {binding.display: binding for binding in bindings}
    parts = {binding.display: _part_for(result, binding)
             for binding in bindings}
    clef_map = {display: _part_clef(workspace, by_display[display])
                for display in displays}

    activity = _bar_activity(result, bindings, scene)
    primaries, overlaps = _bar_primaries(activity, scene)
    segments = _primary_segments(activity, primaries, clef_map, scene)

    music: list[str] = ["\\global"] if _has_global(workspace) else []
    lyric_parts: list[str] = []
    warnings: list[str] = []
    current_clef = None

    # Start the merged staff in the clef of the first singer who actually
    # enters, rather than the Staff default (treble).
    initial = next((segment.clef for segment in segments if segment.clef), None)
    if initial is not None:
        music.append(f"\\clef {initial}")
        current_clef = initial

    cursor = scene.bars[0].start
    current_meter: tuple[int, int] | None = None
    for segment in segments:
        if segment.clef is not None and segment.clef != current_clef:
            music.append(f"\\clef {segment.clef}")
            current_clef = segment.clef
        if segment.singer is None:
            if cursor < segment.end:
                piece = _metered_rests(scene.bars, cursor, segment.end)
                music.append(piece)
                current_meter = _last_meter(piece, current_meter)
            cursor = max(cursor, segment.end)
            continue
        # A singer's run starts on a bar line. If the meter changed exactly
        # there, the copied fragment starts after the source's `\\time`, so
        # the new meter would otherwise be missing (and every bar check in
        # the fragment would fail).
        meter = _meter_at(scene.bars, segment.start)
        if meter is not None and meter != current_meter:
            music.append(_time_marker(meter))
            current_meter = meter
        binding = by_display[segment.singer]
        singer_part = parts[segment.singer]
        if singer_part is None:
            raise SourceError(
                f"{segment.singer}: the probe did not report this part")
        fragment, lyrics, fragment_warnings, cursor = _vocal_fragment(
            workspace, result, scene, segment.singer, binding,
            singer_part, segment.start, segment.end,
            clef_points=list(segment.points),
            meter_points=list(segment.meters), cursor=cursor,
            strip_marks=strip_marks)
        warnings.extend(fragment_warnings)
        music.append(fragment)
        current_meter = _last_meter(fragment, current_meter)
        if lyrics:
            lyric_parts.append(lyrics)

    second_music = ""
    second_lyrics = ""
    if with_second_voice:
        secondary, overlap_warnings = _secondary_runs(activity, primaries, scene)
        warnings.extend(overlap_warnings)
        if secondary:
            second_pieces: list[str] = []
            second_lyric_parts: list[str] = []
            cursor = scene.bars[0].start
            for singer, start, end in secondary:
                if start > cursor:
                    second_pieces.append(
                        _metered_spacers(scene.bars, cursor, start))
                    cursor = start
                binding = by_display[singer]
                second_part = parts[singer]
                if second_part is None:
                    raise SourceError(
                        f"{singer}: the probe did not report this part")
                fragment, lyrics, fragment_warnings, cursor = _vocal_fragment(
                    workspace, result, scene, singer, binding, second_part,
                    start, end, gaps="spacer", strip_controls=True,
                    cursor=cursor)
                warnings.extend(fragment_warnings)
                second_pieces.append(fragment)
                if lyrics:
                    second_lyric_parts.append(lyrics)
            score_end = scene.bars[-1].start + scene.bars[-1].duration
            if cursor < score_end:
                second_pieces.append(
                    _metered_spacers(scene.bars, cursor, score_end))
            second_music = " ".join(piece for piece in second_pieces if piece)
            second_lyrics = " ".join(
                part for part in second_lyric_parts if part)

    return VocalLine(
        music=" ".join(piece for piece in music if piece),
        lyrics=" ".join(part for part in lyric_parts if part),
        second_music=second_music,
        second_lyrics=second_lyrics,
        warnings=warnings,
        overlaps=overlaps,
    )


def _cue_parts(workspace: Workspace, result: ProbeResult, scene: Scene,
               solo_binding: PartBinding,
               cue_bindings: list[PartBinding],
               warnings: list[str],
               strip_marks: bool = False) -> tuple[str, str]:
    """One aligned cue line, with a separate call per cue passage."""
    cue = _merge_vocal(workspace, result, scene, cue_bindings,
                       with_second_voice=False, strip_marks=strip_marks)
    warnings.extend(cue.warnings)
    quote_music = _strip_controls(cue.music, {"\\clef"})
    quote = f'\\addQuote "cue" {{ {quote_music} }}\n'

    solo_activity = _bar_activity(result, [solo_binding], scene)
    cue_activity = _bar_activity(result, cue_bindings, scene)
    cue_primaries, _ = _bar_primaries(cue_activity, scene)

    segments: list[tuple[str, Fraction, Fraction]] = []
    for index, bar in enumerate(scene.bars):
        singer = cue_primaries[index]
        if singer is None or solo_activity[index]:
            continue
        if (segments and segments[-1][0] == singer
                and segments[-1][2] == bar.start):
            segments[-1] = (singer, segments[-1][1],
                            bar.start + bar.duration)
        else:
            segments.append((singer, bar.start, bar.start + bar.duration))
    if not segments:
        return "", ""

    solo_clef = _part_clef(workspace, solo_binding)
    cue_clefs = {binding.display: _part_clef(workspace, binding)
                 for binding in cue_bindings}
    pieces: list[str] = []
    cursor = scene.bars[0].start
    for singer, start, end in segments:
        if start > cursor:
            pieces.append(_metered_spacers(scene.bars, cursor, start))
        rests = _metered_rests(scene.bars, start, end)
        clef = cue_clefs[singer]
        call = f'\\cueDuring #"cue" #DOWN {{ {rests} }}'
        if _normalize_clef(clef) != _normalize_clef(solo_clef):
            quoted = clef if clef.startswith('"') else f'"{clef}"'
            call = (f'\\cueDuringWithClef #"cue" #DOWN #{quoted} '
                    f'{{ {rests} }}')
        pieces.append(call)
        cursor = end

    score_end = scene.bars[-1].start + scene.bars[-1].duration
    if cursor < score_end:
        pieces.append(_metered_spacers(scene.bars, cursor, score_end))
    voice = "\\new Voice { \\voiceTwo " + " ".join(pieces) + " }"
    return quote, voice


# ---------------------------------------------------------------------------
# Assembly


def _inline_voice(workspace: Workspace, name: str | None,
                  warnings: list[str], label: str,
                  strip: set[str] | None = None) -> str:
    if not name:
        return ""
    found = workspace.definition(name)
    if found is not None:
        unit, start, end = found
        # Copy the whole assignment right-hand side, not just the brace
        # content: `\relative c' { ... }` carries the octave reference that
        # the pitches were written against.
        assignment = unit.text[start:end]
        equals = assignment.find("=")
        text = assignment[equals + 1:].strip() if equals >= 0 else assignment
    else:
        block = workspace.main.source.block_span(name)
        if block is None:
            warnings.append(
                f"{label}: could not inline {name}; referencing it")
            return f"\\{name}"
        warnings.append(f"{label}: {name} was inlined without its definition")
        text = workspace.main.source.text[block[0]:block[1]].strip()
    if strip:
        text = _strip_controls(text, strip)
    return "{ " + text + " }"


def _piano_expression(workspace: Workspace, binding: PartBinding, display: str,
                      warnings: list[str], global_line: bool = True) -> str:
    strip = {"\\mark", "\\tempo"} if global_line else None
    source = workspace.main.source
    right, left, dynamics = _piano_voices(source, binding)
    if right is None:
        raise SourceError("the piano part has no right-hand voice")
    parts = [
        f"\\new Staff = \"right\" "
        f"{_inline_voice(workspace, right, warnings, display, strip)}"]
    if dynamics:
        parts.append(
            f"\\new Dynamics "
            f"{_inline_voice(workspace, dynamics, warnings, display, strip)}")
    if left:
        # The right staff prints the time signature; the left one still gets
        # the meter command inside its voice but hides the glyph.
        parts.append(
            f"\\new Staff = \"left\" \\with {{ "
            f"\\omit Staff.TimeSignature }} "
            f"{{ \\clef bass "
            f"{_inline_voice(workspace, left, warnings, display, strip)} }}")
    else:
        warnings.append("the piano part has no left-hand voice")
    body = " ".join(parts)
    return (f"\\new PianoStaff \\with {{ instrumentName = \"{display}\" }} "
            f"<< {body} >>")


def _include_definitions(workspace: Workspace, score: str) -> str:
    """The definitions the generated score references, dependencies first."""
    definitions = workspace.definitions
    used: set[str] = set()
    emitted: list[tuple[SourceUnit, int, int]] = []

    def referenced(text: str) -> list[str]:
        names: list[str] = []
        for token in ly.lex.state("lilypond").tokens(text):
            if _kind(token) != "UserCommand":
                continue
            name = str(token)[1:]
            if name and name not in names:
                names.append(name)
        return names

    def visit(name: str) -> None:
        if name in used or name not in definitions:
            return
        used.add(name)
        unit, start, end = definitions[name]
        for dependency in referenced(unit.text[start:end]):
            visit(dependency)
        emitted.append((unit, start, end))

    for name in referenced(score):
        visit(name)
    return "\n\n".join(
        unit.text[start:end].rstrip() for unit, start, end in emitted)


def _header_block(workspace: Workspace, spec: ExportSpec, cue: bool) -> str:
    title = workspace.header_value("title") or workspace.main.path.stem
    if spec.instrument:
        subtitle = spec.instrument + (" with cues" if cue else "")
        kind = "Instrumental part"
        if spec.vocal_reduction:
            kind = "Instrumental part with vocal reduction"
        elif spec.extra_staves:
            kind = "Band part"
    else:
        main = spec.vocal[0] if len(spec.vocal) == 1 else "Singers"
        subtitle = main + (" with cues" if cue else "")
        if spec.piano and len(spec.vocal) > 1:
            kind = "Piano-vocal score"
        elif spec.piano and cue:
            kind = "Solo part with piano and cue notes"
        elif spec.piano:
            kind = "Voice and piano"
        elif cue:
            kind = "Solo part with cue notes"
        else:
            kind = "Solo part"
    return (f'\\header {{ title = "{_escape(title)}" '
            f'subtitle = "{_escape(subtitle)}" '
            f'subsubtitle = "{_escape(kind)}" tagline = "" }}')


def _binding_expression(workspace: Workspace, binding: PartBinding) -> str:
    """The original right-hand side of a part definition, verbatim."""
    unit = workspace.main
    return unit.text[binding.define_start:binding.define_end].strip()


def _unique_binding(by_display: dict[str, PartBinding],
                    layout: Any, name: str,
                    workspace: Workspace | None = None) -> PartBinding | None:
    bindings = (_active_bindings(workspace) if workspace is not None
                else layout.bindings)
    matches: list[PartBinding] = [
        cast(PartBinding, binding) for binding in bindings
        if binding.display == name]
    if len(matches) > 1:
        raise SourceError(
            f"two parts are named {name!r}; this export cannot choose one")
    if matches:
        return matches[0]
    return by_display.get(name)


def _chord_names_expression(workspace: Workspace,
                            plan_warnings: list[str]) -> str:
    candidates: list[str] = []
    for name, (unit, start, end) in workspace.definitions.items():
        text = unit.text[start:end]
        if "\\chordmode" in text.split("=", 1)[-1][:80]:
            candidates.append(name)
    if not candidates:
        plan_warnings.append("chords were requested but no chordmode definition was found")
        return ""
    preferred = "chordNames" if "chordNames" in candidates else candidates[0]
    return f"\\new ChordNames \\{preferred}"


def _condensed_vocal_group(workspace: Workspace, result: ProbeResult,
                           scene: Scene, names: tuple[str, ...], layout: Any,
                           plan_warnings: list[str],
                           plan_overlaps: list[Overlap]) -> list[str]:
    by_display = layout.by_display()
    chosen: list[PartBinding] = []
    for name in names:
        binding = _unique_binding(by_display, layout, name, workspace)
        if binding is None:
            plan_warnings.append(
                f"{name}: no such part in the score; skipped")
        else:
            chosen.append(binding)
    if not chosen:
        raise SourceError("no vocal part was selected for the reduction")
    vocal = _merge_vocal(workspace, result, scene, chosen, strip_marks=True)
    plan_warnings.extend(vocal.warnings)
    plan_overlaps.extend(vocal.overlaps)
    label = chosen[0].display if len(chosen) == 1 else "Singers"
    voices: list[str] = []
    if vocal.second_music:
        voices.append(f'\\new Voice = "vocal" {{ \\voiceOne {vocal.music} }}')
        voices.append(
            f'\\new Voice = "second" {{ \\voiceTwo '
            f'\\override Rest.transparent = ##t '
            f'\\override MultiMeasureRest.transparent = ##t '
            f'\\override MultiMeasureRestNumber.transparent = ##t '
            f'{vocal.second_music} }}')
    else:
        voices.append(f'\\new Voice = "vocal" {{ {vocal.music} }}')
    staff_music = "<< " + " ".join(voices) + " >>"
    staff = (f'\\new Staff \\with {{ instrumentName = "{_escape(label)}" }} '
             f"{staff_music}")
    group = [staff]
    if vocal.lyrics.strip():
        group.append(
            f'\\new Lyrics \\lyricsto "vocal" '
            f'{{ \\lyricmode {{ {vocal.lyrics} }} }}')
    if vocal.second_music and vocal.second_lyrics:
        group.append(
            f'\\new Lyrics \\lyricsto "second" '
            f'{{ \\lyricmode {{ {vocal.second_lyrics} }} }}')
    return group


def _inject_first_staff_voice(expression: str, voice_text: str) -> str | None:
    """Add a parallel silent voice to the first Staff/DrumStaff in *expression*.

    Works for ``\new Staff \voice``, ``\new Staff << … >>``, PianoStaff
    child staves, and inline score expressions.
    """
    tokens = list(ly.lex.state("lilypond").tokens(expression))
    for index, token in enumerate(tokens):
        if _kind(token) != "New":
            continue
        context = _significant(tokens, index + 1)
        if context is None or str(tokens[context]) not in ("Staff", "DrumStaff"):
            continue
        music = _new_music_index(tokens, index)
        if music is None:
            continue
        end_index = _expression_end(tokens, index)
        if _kind(tokens[music]) == "SimultaneousStart":
            close = _match(tokens, music)
            insert_at = tokens[close].pos
            return (expression[:insert_at]
                    + f" \\new Voice {{ {voice_text} }} "
                    + expression[insert_at:])
        start = tokens[music].pos
        end = tokens[end_index].pos + len(str(tokens[end_index]))
        body = expression[start:end]
        return (expression[:start]
                + f" << {body} \\new Voice {{ {voice_text} }} >> "
                + expression[end:])
    return None


def _sheet_grid_voice(scene: Scene, marks: list[Mark]) -> str:
    """A silent voice with the scene's meter map and the given marks."""
    pieces: list[str] = []
    previous_meter: tuple[int, int] | None = None
    by_bar: dict[int, list[Mark]] = {}
    for mark in marks:
        bar = _bar_at(scene, mark.moment)
        by_bar.setdefault(bar.number, []).append(mark)
    for bar in scene.bars:
        meter = (bar.numerator, bar.denominator)
        if meter != previous_meter:
            pieces.append(f"\\time {bar.numerator}/{bar.denominator}")
            previous_meter = meter
        cursor = Fraction(0)
        for mark in sorted(by_bar.get(bar.number, []),
                           key=lambda item: item.moment):
            offset = mark.moment - bar.start
            if offset > cursor:
                pieces.append(_spacer(offset - cursor))
            cursor = offset
            label = mark.label.replace('"', '\\"')
            pieces.append(f'\\mark \\markup \\rounded-box "{label}"')
        if cursor < bar.duration:
            pieces.append(_spacer(bar.duration - cursor))
    return " ".join(piece for piece in pieces if piece)


def _sheet_needs_refresh(candidate: ProbeResult, source: ProbeResult,
                         source_scene: Scene) -> tuple[bool, list[Mark]]:
    candidate_scene = build_scene(candidate)
    source_grid = [(bar.numerator, bar.denominator, bar.duration)
                   for bar in source_scene.bars]
    candidate_grid = [(bar.numerator, bar.denominator, bar.duration)
                      for bar in candidate_scene.bars]
    present = {(mark.label, mark.moment) for mark in candidate.marks}
    missing_marks = [
        mark for mark in source.marks if (mark.label, mark.moment) not in present
    ]
    return source_grid != candidate_grid or bool(missing_marks), missing_marks


def _binding_closure_text(workspace: Workspace, binding: PartBinding) -> str:
    """Source text of a part expression and every definition it references."""
    first = _binding_expression(workspace, binding)
    pieces: list[str] = [first]
    visited: set[str] = set()

    def visit(name: str) -> None:
        if name in visited or name not in workspace.definitions:
            return
        visited.add(name)
        found = workspace.definition(name)
        if found is None:
            return
        unit, start, end = found
        snippet = unit.text[start:end]
        pieces.append(snippet)
        for token in ly.lex.state("lilypond").tokens(snippet):
            if _kind(token) == "UserCommand":
                visit(str(token)[1:])

    for token in ly.lex.state("lilypond").tokens(first):
        if _kind(token) == "UserCommand":
            visit(str(token)[1:])
    return "\n".join(pieces)


def _sheet_missing_features(workspace: Workspace, binding: PartBinding,
                            scene: Scene, result: ProbeResult
                            ) -> tuple[bool, list[Mark]]:
    closure = _binding_closure_text(workspace, binding)
    missing_meter = any(
        f"\\time {bar.numerator}/{bar.denominator}" not in closure
        for bar in scene.bars
    ) or "\\compressEmptyMeasures" in closure
    import re

    if "\\mark" not in closure:
        missing_marks = list(result.marks)
    else:
        labels = set(re.findall(
            r'\\mark\s+\\markup\s+\\rounded-box\s+"([^"]*)"', closure))
        missing_marks = [mark for mark in result.marks
                         if labels and mark.label not in labels]
    return missing_meter or bool(missing_marks), missing_marks


def _instrument_score_text(workspace: Workspace, spec: ExportSpec,
                           result: ProbeResult, scene: Scene,
                           plan_warnings: list[str],
                           plan_overlaps: list[Overlap],
                           primary_expression: str | None = None
                           ) -> tuple[str, str]:
    layout = workspace.layout
    by_display = layout.by_display()
    primary = _unique_binding(
        by_display, layout, spec.instrument or "", workspace)
    if primary is None:
        raise SourceError(f"no part named {spec.instrument!r} was found")
    staves = [primary_expression if primary_expression is not None
              else _binding_expression(workspace, primary)]
    for name in spec.extra_staves:
        binding = _unique_binding(by_display, layout, name, workspace)
        if binding is None:
            plan_warnings.append(f"{name}: no such part in the score; skipped")
            continue
        staves.append(_binding_expression(workspace, binding))
    if spec.vocal_reduction:
        staves.extend(_condensed_vocal_group(
            workspace, result, scene, spec.vocal_reduction, layout,
            plan_warnings, plan_overlaps))
    chord_expr = (_chord_names_expression(workspace, plan_warnings)
                  if spec.chords else "")
    inner = " ".join(staves)
    grouped = (f"\\new StaffGroup << {inner} >>" if len(staves) > 1
               else inner)
    body = f"<< {chord_expr} {grouped} >>" if chord_expr else grouped
    score = (f"\\score {{\n  {body}\n  \\layout {{ }}\n}}\n")
    header = _header_block(workspace, spec, cue=False)
    return score, header


def _score_text(workspace: Workspace, spec: ExportSpec,
                result: ProbeResult, scene: Scene, plan_warnings: list[str],
                plan_overlaps: list[Overlap]) -> tuple[str, str]:
    layout = workspace.layout
    by_display = layout.by_display()
    plan_warnings.extend(
        f"{name}: no such part in the score; skipped"
        for name in spec.vocal if name not in by_display)
    vocal_bindings = [by_display[name] for name in spec.vocal
                      if name in by_display]
    if not vocal_bindings:
        raise SourceError("no vocal part was selected")
    vocal = _merge_vocal(workspace, result, scene, vocal_bindings,
                         strip_marks=spec.global_line)
    plan_warnings.extend(vocal.warnings)
    plan_overlaps.extend(vocal.overlaps)

    cue_bindings: list[PartBinding] = []
    if spec.cue:
        plan_warnings.extend(
            f"{name}: no such part in the score; skipped"
            for name in spec.cue if name not in by_display)
        found = [by_display[name] for name in spec.cue
                 if name in by_display]
        if found:
            if len(vocal_bindings) != 1:
                raise SourceError("cue voices need exactly one vocal part")
            cue_bindings = found

    piano_binding = by_display.get("Piano")
    if piano_binding is None:
        candidates = [b for b in layout.bindings
                      if b.instrument_token is None
                      and ("piano" in b.part.lower()
                           or "piano" in b.display.lower())]
        piano_binding = candidates[0] if candidates else None
    piano = None
    if spec.piano:
        if piano_binding is not None:
            piano = _piano_expression(
                workspace, piano_binding, "Piano", plan_warnings,
                spec.global_line)
        else:
            plan_warnings.append("no piano part was found")

    # Keys, meters and tempo are global; the piano carries them in this
    # repertoire, even when the piano itself is omitted from the export.
    global_binding = piano_binding or vocal_bindings[0]
    global_unit = workspace.voice_unit(
        global_binding, global_binding.voice or "") if global_binding.voice else None
    global_source = (global_unit or workspace.main).source
    block = (global_source.block_span(global_binding.voice)
             if global_binding.voice else None)
    part = _part_for(result, global_binding)
    if part is None and global_binding.instrument_token is None:
        part = next((p for p in result.parts if p.staff == "-"), None)
    global_commands: list[tuple[Fraction, str, str]] = []
    if block is not None:
        global_commands = _source_commands(
            global_source, block, _events(part) if part is not None else [])
    if piano_binding is None and not _has_global(workspace):
        plan_warnings.append(
            "keys and tempo were read from the first vocal part; check them "
            "against the score")
    deduped: dict[tuple[int, str], tuple[Fraction, str, str]] = {}
    for moment, kind, text in global_commands:
        bar = _bar_at(scene, moment)
        deduped.setdefault((bar.number, text), (moment, kind, text))
    mark_music = _mark_music(scene, result, list(deduped.values()),
                             with_marks=spec.global_line)
    if not _has_global(workspace):
        first = scene.bars[0]
        mark_music = (f"\\time {first.numerator}/{first.denominator} "
                      + mark_music)

    quote = ""
    cue_voice = ""
    if cue_bindings:
        quote, cue_voice = _cue_parts(
            workspace, result, scene, vocal_bindings[0], cue_bindings,
            plan_warnings, strip_marks=spec.global_line)

    instrument = spec.vocal[0] if len(spec.vocal) == 1 else "Singers"
    voices = []
    if mark_music.strip():
        voices.append(f"\\new Voice {{ {mark_music} }}")
    if vocal.second_music:
        voices.append(f"\\new Voice = \"vocal\" {{ \\voiceOne {vocal.music} }}")
        # The second voice only sounds inside overlaps; its own rests would
        # clutter the shared staff, so they are hidden rather than deleted
        # (they still hold the horizontal alignment).
        voices.append(
            f"\\new Voice = \"second\" {{ \\voiceTwo "
            f"\\override Rest.transparent = ##t "
            f"\\override MultiMeasureRest.transparent = ##t "
            f"\\override MultiMeasureRestNumber.transparent = ##t "
            f"{vocal.second_music} }}")
    else:
        voices.append(f"\\new Voice = \"vocal\" {{ {vocal.music} }}")
    if cue_voice:
        voices.append(cue_voice)
    staff_music = "<< " + " ".join(voices) + " >>"
    vocal_staff = (
        f"\\new Staff \\with {{ instrumentName = \"{_escape(instrument)}\" }} "
        f"{staff_music}")
    lyrics_parts: list[str] = []
    if vocal.lyrics.strip():
        lyrics_parts.append(
            f"\\new Lyrics \\lyricsto \"vocal\" "
            f"{{ \\lyricmode {{ {vocal.lyrics} }} }}")
    if vocal.second_music and vocal.second_lyrics:
        lyrics_parts.append(
            f"\\new Lyrics \\lyricsto \"second\" "
            f"{{ \\lyricmode {{ {vocal.second_lyrics} }} }}")
    group = [vocal_staff, *lyrics_parts]
    if piano:
        group.append(piano)
    score = (f"{quote}\\score {{\n  \\new StaffGroup << "
             f"{' '.join(group)} >>\n  \\layout {{ }}\n}}\n")
    header = _header_block(workspace, spec, cue=bool(cue_bindings))
    return score, header


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _has_global(workspace: Workspace) -> bool:
    return "global" in workspace.definitions


_TRANSPOSE_PITCH = re.compile(r"^[a-g](?:isis|eses|is|es)?[,']*$")


def _transformed_score(score_text: str, spec: ExportSpec) -> str:
    """Apply transpose/tag filters to the score's music expression."""
    prefixes: list[str] = []
    if spec.transpose:
        interval = spec.transpose.strip()
        if not _TRANSPOSE_PITCH.match(interval):
            raise SourceError(
                f"invalid transpose interval {interval!r}; use a LilyPond pitch "
                "like d, bes or fis")
        prefixes.append(f"\\transpose c {interval}")
    tag_pattern = re.compile(r"^[A-Za-z0-9_+-]+$")
    for tag in spec.keep_tags:
        tag = tag.strip()
        if not tag_pattern.match(tag):
            raise SourceError(f"invalid tag name {tag!r}")
        prefixes.append(f"\\keepWithTag #'{tag}")
    for tag in spec.remove_tags:
        tag = tag.strip()
        if not tag_pattern.match(tag):
            raise SourceError(f"invalid tag name {tag!r}")
        prefixes.append(f"\\removeWithTag #'{tag}")
    if not prefixes:
        return score_text
    score_index = score_text.find("\\score")
    brace = score_text.find("{", score_index)
    if score_index < 0 or brace < 0:
        raise SourceError("generated export has no \\score block")
    return (score_text[:brace + 1] + "\n  " + " ".join(prefixes)
            + score_text[brace + 1:])


def plan_export(path: Path, spec: ExportSpec, timeout: int = 120,
                text: str | None = None,
                result: ProbeResult | None = None) -> ExportPlan:
    """Generate a standalone export score; the source file is not written."""
    if not spec.vocal and not spec.instrument:
        raise ValueError("an export needs at least one vocal part or an instrument")
    doubled = sorted(set(spec.vocal) & set(spec.cue))
    if doubled:
        raise ValueError(
            "a singer cannot be both vocal and cue: " + ", ".join(doubled))
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout) if text is not None else run_probe(path)
    workspace = load_workspace(path, text)
    source = workspace.main.source
    by_display = workspace.layout.by_display()
    primary: PartBinding | None = None
    if spec.instrument:
        scene = build_scene(result)
    else:
        primary = next((by_display[name] for name in spec.vocal
                        if name in by_display), None)
        scene = (scene_for_staff(result, primary.display)
                 if primary is not None else build_scene(result))

    base_warnings = list(workspace.warnings) + list(workspace.notes)
    warnings: list[str] = list(base_warnings)
    overlaps: list[Overlap] = []
    if spec.instrument:
        primary = next((
            binding for binding in _active_bindings(workspace)
            if binding.display == spec.instrument), None)
        injected_primary = None
        if primary is not None:
            needs_injection, missing_marks = _sheet_missing_features(
                workspace, primary, scene, result)
            if needs_injection:
                injected_primary = _inject_first_staff_voice(
                    _binding_expression(workspace, primary),
                    _sheet_grid_voice(scene, missing_marks),
                )
        score, header = _instrument_score_text(
            workspace, spec, result, scene, warnings, overlaps,
            primary_expression=injected_primary)
    else:
        score, header = _score_text(
            workspace, spec, result, scene, warnings, overlaps)

    def assemble(generated_score: str) -> str:
        paper_text = source_top_block(workspace, "\\paper")
        layout_text = source_top_block(workspace, "\\layout")
        definitions_text = _include_definitions(
            workspace, "\n".join(part for part in (
                generated_score, paper_text, layout_text) if part))
        return "\n\n".join(
            part for part in (source_version(source), paper_text, header,
                              definitions_text, layout_text, generated_score)
            if part and part.strip()) + "\n"

    # Build a fresh, standalone file: version, a part header, only the
    # definitions the generated score still references, and the score.
    generated = assemble(_transformed_score(score, spec))
    compiled = compile_text(path, generated, timeout=timeout)
    if not compiled.ok and spec.instrument:
        # An instrument part can still lack the shared structure voice that
        # carries rehearsal marks / meter changes in the source. Retry after
        # injecting a silent grid+mark voice into the primary staff.
        primary = next((binding for binding in _active_bindings(workspace)
                        if binding.display == spec.instrument), None)
        if primary is not None:
            injected = _inject_first_staff_voice(
                _binding_expression(workspace, primary),
                _sheet_grid_voice(scene, result.marks),
            )
            if injected is not None:
                warnings[:] = base_warnings
                overlaps.clear()
                score, header = _instrument_score_text(
                    workspace, spec, result, scene, warnings, overlaps,
                    primary_expression=injected)
                generated = assemble(_transformed_score(score, spec))
                compiled = compile_text(path, generated, timeout=timeout)
    if not compiled.ok:
        detail = (compiled.stderr or compiled.stdout).strip()
        raise SourceError("LilyPond rejected the export:\n" + detail)
    reject_new_warnings(result.stderr, compiled, label="the exported sheet")

    candidate: ProbeResult | None = None
    if spec.instrument and compiled.ok:
        try:
            candidate = probe_text(path, generated, timeout=timeout)
            refresh, missing_marks = _sheet_needs_refresh(candidate, result, scene)
            if refresh and primary is not None:
                injected = _inject_first_staff_voice(
                    _binding_expression(workspace, primary),
                    _sheet_grid_voice(scene, missing_marks),
                )
                if injected is not None:
                    warnings[:] = base_warnings
                    overlaps.clear()
                    refreshed_score, _ = _instrument_score_text(
                        workspace, spec, result, scene, warnings, overlaps,
                        primary_expression=injected)
                    refreshed = assemble(
                        _transformed_score(refreshed_score, spec))
                    refreshed_compiled = compile_text(
                        path, refreshed, timeout=timeout)
                    if refreshed_compiled.ok:
                        score = refreshed_score
                        generated = refreshed
                        compiled = refreshed_compiled
                        candidate = probe_text(
                            path, generated, timeout=timeout)
        except ProbeError as exc:
            warnings.append(f"could not verify the exported sheet: {exc}")
    return ExportPlan(
        source=source,
        text=generated,
        compile=compiled,
        spec=spec,
        warnings=warnings,
        overlaps=overlaps,
        candidate=candidate,
    )
