"""Discover part, voice, and lyric bindings and the score's staff order.

The discovered model replaces per-project metadata: a part definition such as

    alphaPart = <<
      \\new Staff \\with { instrumentName = "Alpha" } { \\alphaVoice }
      \\addlyrics { \\alphaLyrics }
    >>

yields a :class:`PartBinding`; the entries inside the first ``\\score { << … >> }``
give the staff order and the spans a reorder operation rewrites.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import ly.lex

STAFF_CONTEXTS = {
    "Staff", "PianoStaff", "StaffGroup", "ChoirStaff", "GrandStaff", "DrumStaff",
}
INLINE_CONTEXTS = {"Staff", "PianoStaff", "DrumStaff"}
GROUP_CONTAINERS = {"ChoirStaff", "StaffGroup", "GrandStaff", "Score"}
BRACE_OPEN = {"OpenBracket", "SequentialStart"}
BRACE_CLOSE = {"CloseBracket", "SequentialEnd"}
OPENERS = {
    "SimultaneousStart": "SimultaneousEnd",
    "SequentialStart": "SequentialEnd",
    "OpenBracket": "CloseBracket",
}
DEPTH_OPEN = BRACE_OPEN | {"SimultaneousStart"}
DEPTH_CLOSE = BRACE_CLOSE | {"SimultaneousEnd"}
TRIVIA = {"Space", "Newline", "LineComment", "BlockComment"}


@dataclass(frozen=True)
class PartBinding:
    display: str
    part: str
    voices: tuple[str, ...] = ()
    lyrics: tuple[str, ...] = ()
    instrument_token: int | None = None
    define_start: int = 0
    define_end: int = 0
    # An inline part lives directly in the \score instead of a named
    # assignment; `staff` is the name the probe reports for it.
    staff: str | None = None
    inline: bool = False

    @property
    def voice(self) -> str | None:
        return self.voices[0] if self.voices else None

    @property
    def lyric(self) -> str | None:
        return self.lyrics[0] if self.lyrics else None


@dataclass(frozen=True)
class ScoreEntry:
    part: str
    pos: int
    end: int
    prefix: str


@dataclass
class PartLayout:
    bindings: list[PartBinding] = field(default_factory=list)
    entries: list[ScoreEntry] = field(default_factory=list)
    block: tuple[int, int] | None = None
    unknown_entries: bool = False
    score_body: tuple[int, int] | None = None

    def by_display(self) -> dict[str, PartBinding]:
        return {binding.display: binding for binding in self.bindings}

    def by_part(self) -> dict[str, PartBinding]:
        return {binding.part: binding for binding in self.bindings}


def tokens_for(text: str) -> list:
    return list(ly.lex.state("lilypond").tokens(text))


def _kind(token: Any) -> str:
    return type(token).__name__


def _significant(tokens: list, index: int) -> int | None:
    while index < len(tokens):
        if type(tokens[index]).__name__ not in ("Space", "Newline"):
            return index
        index += 1
    return None


def _match(tokens: list, index: int) -> int:
    """Index of the closing token that matches the opener at *index*.

    python-ly sometimes opens a command brace as ``OpenBracket`` but closes it
    as ``SequentialEnd`` (``\\chordmode`` does this), so braces and ``<< >>``
    are matched as separate families rather than by exact token type.
    """
    kind = type(tokens[index]).__name__
    if kind == "SimultaneousStart":
        open_kinds, close_kinds = {"SimultaneousStart"}, {"SimultaneousEnd"}
    elif kind in BRACE_OPEN:
        open_kinds, close_kinds = BRACE_OPEN, BRACE_CLOSE
    else:
        return index
    depth = 1
    for cursor in range(index + 1, len(tokens)):
        candidate = type(tokens[cursor]).__name__
        if candidate in open_kinds:
            depth += 1
        elif candidate in close_kinds:
            depth -= 1
            if depth == 0:
                return cursor
    return len(tokens) - 1


def _is_line_start(text: str, position: int) -> bool:
    line_start = text.rfind("\n", 0, position) + 1
    return not text[line_start:position].strip()


def _expression_end(tokens: list, index: int) -> int:
    """Last token index of the expression that starts at *index*."""
    kind = type(tokens[index]).__name__
    if kind in OPENERS:
        return _match(tokens, index)
    cursor = index
    if kind == "New":
        # \new Context [= "id"] [\with { … }] <music>
        music = _new_music_index(tokens, index)
        if music is None:
            return index
        if _kind(tokens[music]) in OPENERS:
            return _match(tokens, music)
        if str(tokens[music]) == "\\lyricsto":
            # \lyricsto "voice" \lyrics — the lyrics variable ends it.
            following = _significant(tokens, music + 1)
            if following is not None and _kind(tokens[following]) in (
                    "String", "StringQuotedStart"):
                following = _significant(tokens, following + 1)
            return following if following is not None else music
        if _kind(tokens[music]) == "UserCommand":
            # \new DrumStaff \drum, \new Staff \voice: the variable is the
            # whole music expression; do not scan into the next definition.
            return music
        # A command may be followed by its music: \relative c' { … }.
        for probe in range(music, min(len(tokens), music + 14)):
            if _kind(tokens[probe]) in OPENERS:
                return _match(tokens, probe)
        return music
    # A command may be followed by its music: \relative c' { … }.
    for probe in range(cursor, min(len(tokens), cursor + 14)):
        if type(tokens[probe]).__name__ in OPENERS:
            return _match(tokens, probe)
    return cursor


def _assignments(text: str, tokens: list) -> dict[str, tuple[int, int]]:
    """Top-level ``name = expression`` spans, name -> (start, end)."""
    found: dict[str, tuple[int, int]] = {}
    for index, token in enumerate(tokens):
        if type(token).__name__ != "Name" or not _is_line_start(text, token.pos):
            continue
        equals = _significant(tokens, index + 1)
        if equals is None or type(tokens[equals]).__name__ != "EqualSign":
            continue
        value = _significant(tokens, equals + 1)
        if value is None:
            continue
        start = tokens[value].pos
        end_index = _expression_end(tokens, value)
        end = tokens[end_index].pos + len(str(tokens[end_index]))
        found.setdefault(str(token), (start, end))
    return found


def _inside(tokens: list, start: int, end: int) -> list[int]:
    return [i for i, token in enumerate(tokens) if start <= token.pos < end]


def _display_name(tokens: list, indices: list[int], text: str) -> tuple[str | None, int | None]:
    for index in indices:
        token = tokens[index]
        if type(token).__name__ != "ContextProperty" or str(token) != "instrumentName":
            continue
        for following in indices:
            if tokens[following].pos <= token.pos:
                continue
            kind = type(tokens[following]).__name__
            if kind == "String":
                start = tokens[following].pos
                return text[start : start + len(str(tokens[following]))], start
            if kind in ("EqualSign", "Space", "Newline",
                        "StringQuotedStart", "StringQuotedEnd"):
                continue
            break
    return None, None


def _assignment_mode(tokens: list, assignments: dict[str, tuple[int, int]],
                     mode: str) -> set[str]:
    """Top-level assignments whose right-hand side starts with *mode*."""
    by_pos = {tokens[index].pos: tokens[index]
              for index in range(len(tokens))}
    found: set[str] = set()
    for name, (start, _end) in assignments.items():
        token = by_pos.get(start)
        if token is not None and str(token) == mode:
            found.add(name)
    return found


def _referenced_commands(tokens: list, indices: list[int],
                         names: set[str],
                         lyric_names: set[str] | None = None,
                         chord_names: set[str] | None = None
                         ) -> tuple[list[str], list[str]]:
    """Voices and lyrics referenced inside a part definition.

    A part may combine a shared structure/control voice with its own music
    inside ``\\new Staff << \\structure \\music >>``, or put several
    ``\\new Voice`` contexts in one staff. Collect every music variable in
    each Staff-family expression, and classify lyric-mode assignments as
    lyrics rather than voices.
    """
    lyric_names = lyric_names or set()
    chord_names = chord_names or set()
    voices: list[str] = []
    lyrics: list[str] = []

    def add_list(target: list[str], name: str) -> None:
        if name and name not in target:
            target.append(name)

    def scan_expression(start: int, end: int) -> tuple[list[str], list[str]]:
        expr_voices: list[str] = []
        expr_lyrics: list[str] = []
        for position in indices:
            token = tokens[position]
            if not (start <= token.pos <= end):
                continue
            if type(token).__name__ != "UserCommand":
                continue
            name = str(token)[1:]
            if name not in names or name in chord_names:
                continue
            if name in lyric_names:
                add_list(expr_lyrics, name)
            else:
                add_list(expr_voices, name)
        return expr_voices, expr_lyrics

    for position, index in enumerate(indices):
        token = tokens[index]
        if type(token).__name__ != "New":
            continue
        context = _significant(tokens, index + 1)
        if context is None:
            continue
        context_name = str(tokens[context])
        if context_name in STAFF_CONTEXTS:
            end_index = _expression_end(tokens, index)
            end_pos = tokens[end_index].pos + len(str(tokens[end_index]))
            found_voices, found_lyrics = scan_expression(token.pos, end_pos)
            for name in found_voices:
                add_list(voices, name)
            for name in found_lyrics:
                add_list(lyrics, name)
        elif context_name == "Lyrics":
            end_index = _expression_end(tokens, index)
            end_pos = tokens[end_index].pos + len(str(tokens[end_index]))
            _voices, found_lyrics = scan_expression(token.pos, end_pos)
            for name in found_lyrics:
                add_list(lyrics, name)
            # \lyricsto "voice" \someLyrics may reference a literal block or
            # a variable not classified as a lyric assignment above.
            for cursor in indices[position + 1:]:
                following = tokens[cursor]
                if following.pos > end_pos:
                    break
                if type(following).__name__ == "UserCommand":
                    name = str(following)[1:]
                    if name in names and name in lyric_names:
                        add_list(lyrics, name)
    # \addlyrics { \lyrics } is tokenized as a LyricMode command too, not a
    # \new Lyrics context. Scan its brace block for the lyric variable.
    for position, index in enumerate(indices):
        token = tokens[index]
        if _kind(token) != "LyricMode":
            continue
        opener = _significant(tokens, index + 1)
        if opener is None or _kind(tokens[opener]) not in OPENERS:
            continue
        closer = _match(tokens, opener)
        for cursor in indices[position + 1:]:
            if tokens[cursor].pos > tokens[closer].pos:
                break
            if _kind(tokens[cursor]) != "UserCommand":
                continue
            name = str(tokens[cursor])[1:]
            if name in names:
                add_list(lyrics, name)
    return voices, lyrics

def _voice_display(voice: str) -> str:
    name = voice[:-5] if voice.endswith("Voice") else voice
    return name[:1].upper() + name[1:] if name else name


def _new_music_index(tokens: list, index: int) -> int | None:
    """Token index of the music expression following a \\new command."""
    context = _significant(tokens, index + 1)
    if context is None:
        return None
    cursor = _significant(tokens, context + 1)
    if cursor is None:
        return None
    if _kind(tokens[cursor]) == "EqualSign":
        cursor = _significant(tokens, cursor + 1)
        if cursor is None:
            return None
        if _kind(tokens[cursor]) == "StringQuotedStart":
            cursor = _significant(tokens, cursor + 1)
            while cursor is not None and _kind(tokens[cursor]) != "StringQuotedEnd":
                cursor = _significant(tokens, cursor + 1)
            if cursor is None:
                return None
        cursor = _significant(tokens, cursor + 1)
        if cursor is None:
            return None
    if _kind(tokens[cursor]) == "With":
        cursor = _significant(tokens, cursor + 1)
        if cursor is None:
            return None
        if _kind(tokens[cursor]) in OPENERS:
            cursor = _match(tokens, cursor)
        cursor = _significant(tokens, cursor + 1)
    return cursor


def _inline_bindings(text: str, tokens: list, names: set[str],
                     block: tuple[int, int], lyric_names: set[str] | None = None,
                     chord_names: set[str] | None = None) -> list[PartBinding]:
    """Parts written directly in the score as ``\\new Staff { … }``.

    Walks the first score's music expression (including inside ChoirStaff /
    StaffGroup containers) and treats each leaf Staff / PianoStaff / DrumStaff
    context as a part. Nested Staffs inside a PianoStaff remain part of it.
    """
    bindings: list[PartBinding] = []
    span_indices = [i for i, token in enumerate(tokens)
                    if block[0] <= token.pos < block[1]]
    if not span_indices:
        return bindings
    lo, hi = span_indices[0], span_indices[-1]
    seen_positions: set[int] = set()

    def record_new(index: int, context_name: str) -> None:
        start = tokens[index].pos
        if start in seen_positions:
            return
        end_index = _expression_end(tokens, index)
        end = tokens[end_index].pos + len(str(tokens[end_index]))
        indices = _inside(tokens, start, end)
        display, instrument = _display_name(tokens, indices, text)
        voices, lyrics = _referenced_commands(
            tokens, indices, names, lyric_names, chord_names)
        if display is None:
            if context_name in ("PianoStaff", "GrandStaff"):
                display = "Piano"
            elif voices:
                display = _voice_display(voices[0])
            else:
                display = context_name
        staff = display if instrument is not None else (
            "-" if context_name in ("Staff", "DrumStaff") else None)
        seen_positions.add(start)
        bindings.append(PartBinding(
            display=display, part=f"@inline:{start}", voices=tuple(voices),
            lyrics=tuple(lyrics), instrument_token=instrument,
            define_start=start, define_end=end, staff=staff, inline=True,
        ))

    def walk(start: int, stop: int) -> None:
        i = start
        while i < stop:
            token = tokens[i]
            kind = _kind(token)
            if kind == "New":
                context = _significant(tokens, i + 1)
                if context is not None:
                    context_name = str(tokens[context])
                    if context_name in INLINE_CONTEXTS:
                        record_new(i, context_name)
                        end_index = _expression_end(tokens, i)
                        i = max(i + 1, end_index + 1)
                        continue
                    if context_name in GROUP_CONTAINERS:
                        music = _new_music_index(tokens, i)
                        end_index = _expression_end(tokens, i)
                        if music is not None and _kind(tokens[music]) in OPENERS:
                            close = _match(tokens, music)
                            walk(music + 1, min(close, stop))
                        i = max(i + 1, end_index + 1)
                        continue
                    # ChordNames, Lyrics, FretBoards and other non-part
                    # contexts are not parts; skip their complete expression.
                    end_index = _expression_end(tokens, i)
                    i = max(i + 1, end_index + 1)
                    continue
                i += 1
                continue
            if kind == "SimultaneousStart":
                close = _match(tokens, i)
                walk(i + 1, min(close, stop))
                i = close + 1
                continue
            if kind in ("Command", "PitchCommand") and str(token) in (
                    "\\layout", "\\midi", "\\paper"):
                nxt = _significant(tokens, i + 1)
                if nxt is not None and _kind(tokens[nxt]) in OPENERS:
                    i = _match(tokens, nxt) + 1
                    continue
            i += 1

    walk(lo, hi + 1)
    bindings.sort(key=lambda binding: binding.define_start)
    return bindings

def discover(text: str, known_names: set[str] | None = None) -> PartLayout:
    """Find part definitions and the staff order used by the score.

    *known_names* may list variables defined in included files; references to
    them are then recognised as voices and lyrics.
    """
    tokens = tokens_for(text)
    assignments = _assignments(text, tokens)
    names = set(assignments) | set(known_names or ())
    lyric_names = _assignment_mode(tokens, assignments, "\\lyricmode")
    chord_names = _assignment_mode(tokens, assignments, "\\chordmode")

    bindings: list[PartBinding] = []
    for name, (start, end) in assignments.items():
        indices = _inside(tokens, start, end)
        is_part = any(
            type(tokens[i]).__name__ == "New"
            and (next_index := _significant(tokens, i + 1)) is not None
            and str(tokens[next_index]) in STAFF_CONTEXTS
            for i in indices
        )
        if not is_part:
            continue
        display, instrument = _display_name(tokens, indices, text)
        voices, lyrics = _referenced_commands(
            tokens, indices, names, lyric_names, chord_names)
        if display is None:
            if "PianoStaff" in text[start:end]:
                display = "Piano"
            else:
                display = name[:-4] if name.endswith("Part") else name
        bindings.append(PartBinding(
            display=display, part=name, voices=tuple(voices), lyrics=tuple(lyrics),
            instrument_token=instrument, define_start=start, define_end=end,
        ))

    entries, block, unknown, score_body = _score_entries(text, tokens, names)
    if score_body is not None:
        bindings.extend(_inline_bindings(
            text, tokens, names, score_body, lyric_names, chord_names))
    bindings = _attach_trailing_lyrics(tokens, bindings, names)
    return PartLayout(bindings=bindings, entries=entries, block=block,
                      unknown_entries=unknown, score_body=score_body)


def _attach_trailing_lyrics(tokens: list, bindings: list[PartBinding],
                            names: set[str]) -> list[PartBinding]:
    """Attach ``\\addlyrics``/``\\lyricsto`` lines that follow a part.

    LilyPond attaches such a lyric block to the music expression just before
    it, so a part written as::

        wallaPart = \\new Staff \\with { … } { \\wallaVoice }
        \\addlyrics { \\wallaLyrics }

    keeps its lyrics outside the assignment that defines the part.
    """
    if not bindings:
        return bindings
    lyrics = {index: list(binding.lyrics)
              for index, binding in enumerate(bindings)}

    def lyric_names(opener: int) -> list[str]:
        closer = _match(tokens, opener)
        found: list[str] = []
        for cursor in range(opener + 1, closer):
            if _kind(tokens[cursor]) != "UserCommand":
                continue
            name = str(tokens[cursor])[1:]
            if name in names and name not in found:
                found.append(name)
        return found

    for index, token in enumerate(tokens):
        command = str(token)
        if command not in ("\\addlyrics", "\\lyricsto"):
            continue
        if any(binding.define_start <= token.pos < binding.define_end
               for binding in bindings):
            # Inside a part block; _referenced_commands already saw it.
            continue
        # The preceding part definition owns this lyric block.
        owner = max(
            (cursor for cursor, binding in enumerate(bindings)
             if binding.define_end <= token.pos),
            key=lambda cursor: bindings[cursor].define_end, default=None)
        if owner is None:
            continue
        opener = _significant(tokens, index + 1)
        if opener is None:
            continue
        if _kind(tokens[opener]) == "String":
            # \lyricsto "voice" — find the part whose staff uses that name.
            name = str(tokens[opener])
            for cursor, binding in enumerate(bindings):
                if name in binding.voices or name == binding.part:
                    owner = cursor
                    break
            opener = _significant(tokens, opener + 1)
            if opener is None:
                continue
        if _kind(tokens[opener]) not in OPENERS:
            continue
        voices = set(bindings[owner].voices)
        for name in lyric_names(opener):
            if name in voices or name in lyrics[owner]:
                continue
            lyrics[owner].append(name)

    return [
        binding if lyrics[index] == list(binding.lyrics)
        else PartBinding(
            display=binding.display, part=binding.part, voices=binding.voices,
            lyrics=tuple(lyrics[index]),
            instrument_token=binding.instrument_token,
            define_start=binding.define_start, define_end=binding.define_end,
            staff=binding.staff, inline=binding.inline,
        )
        for index, binding in enumerate(bindings)
    ]


def _score_entries(text: str, tokens: list,
                   names: set[str]
                   ) -> tuple[list[ScoreEntry], tuple[int, int] | None, bool,
                              tuple[int, int] | None]:
    """Find the first score's top-level ``<< part … >>`` entries and body.

    Returns (entries, chord_block, unknown_entries, score_body_span).
    The chord block is the inside of the outer ``<< >>`` when the score starts
    with one; score_body_span covers the whole brace body for inline part
    discovery.
    """
    for index, token in enumerate(tokens):
        if type(token).__name__ != "Score":
            continue
        body = _significant(tokens, index + 1)
        if body is None or type(tokens[body]).__name__ != "OpenBracket":
            continue
        body_end = _match(tokens, body)
        score_body = (tokens[body].pos + 1, tokens[body_end].pos)
        first = _significant(tokens, body + 1)
        if first is None or first >= body_end:
            return [], None, False, score_body
        if type(tokens[first]).__name__ != "SimultaneousStart":
            return [], None, False, score_body
        chord = first
        chord_end = _match(tokens, chord)
        block = (tokens[chord].pos + 2, tokens[chord_end].pos)
        entries: list[ScoreEntry] = []
        unknown = False
        depth = 0
        previous_end = block[0]
        skip_until = -1
        for cursor in range(chord + 1, chord_end):
            if tokens[cursor].pos < skip_until:
                continue
            kind = type(tokens[cursor]).__name__
            if kind in DEPTH_OPEN:
                depth += 1
                continue
            if kind in DEPTH_CLOSE:
                depth -= 1
                continue
            if depth != 0 or kind in TRIVIA:
                continue
            token_text = str(tokens[cursor])
            if kind == "UserCommand" and token_text[1:] in names:
                end = tokens[cursor].pos + len(token_text)
                entries.append(ScoreEntry(
                    part=token_text[1:], pos=tokens[cursor].pos, end=end,
                    prefix=text[previous_end:tokens[cursor].pos],
                ))
                previous_end = end
                continue
            # Any other top-level entry makes a reference-only reorder unsafe.
            if kind == "New":
                context = _significant(tokens, cursor + 1)
                if (context is not None
                        and str(tokens[context]) in INLINE_CONTEXTS):
                    end_index = _expression_end(tokens, cursor)
                    skip_until = (tokens[end_index].pos
                                  + len(str(tokens[end_index])))
                    continue
            unknown = True
        return entries, block, unknown, score_body
    return [], None, False, None
