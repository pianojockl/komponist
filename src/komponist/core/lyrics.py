"""Lyric source analysis (token-based, include-aware).

LilyPond decides which syllable is engraved where; the probe reports those as
``Lyric`` records with their file and associated staff. This module answers
the complementary source question: which syllables are written in a lyric
block but are *not* engraved (for example because the melody ran out first).
It uses python-ly tokens inside the real definition, so comments, quoted
lyrics, ``\\addlyrics``/``\\lyricsto``, and lyrics in ``\\include`` files are
handled without regular-expression guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import ly.lex

from .source import SourceFile
from .workspace import Workspace


@dataclass(frozen=True)
class LyricWord:
    text: str
    file: Path
    line: int
    column: int
    pos: int


_NON_TEXT = {"Space", "Newline", "LineComment", "BlockComment",
             "StringQuotedStart", "StringQuotedEnd"}


def _words_in_block(source: SourceFile, block: tuple[int, int]) -> list[LyricWord]:
    tokens = [token for token in source.tokens
              if block[0] <= token.pos < block[1]]
    previous_kind = ""
    found: list[LyricWord] = []
    for token in tokens:
        kind = type(token).__name__
        if kind in _NON_TEXT:
            continue
        if kind == "LyricText" or kind == "String" and previous_kind not in (
                "EqualSign", "ContextProperty", "Set"):
            text = str(token)
        else:
            previous_kind = kind
            continue
        line, column = source.line_col(token.pos)
        found.append(LyricWord(text, source.path.resolve(), line, column - 1,
                               token.pos))
        previous_kind = kind
    return found


def lyric_words(workspace: Workspace, name: str) -> list[LyricWord]:
    """All source syllables in the lyric variable *name* (any included file)."""
    found = workspace.definition(name)
    if found is None:
        return []
    unit, _start, _end = found
    block = unit.source.block_span(name)
    if block is None:
        return []
    words = _words_in_block(unit.source, block)
    if words:
        return words
    # A single-line or mode-less assignment can still contain LyricText tokens
    # in its definition span.
    text = unit.text[block[0]:block[1]]
    synthetic = SourceFile(unit.path, text,
                           list(ly.lex.state("lilypond").tokens(text)))
    return [LyricWord(word.text, unit.path.resolve(), word.line, word.column,
                      block[0] + word.pos)
            for word in _words_in_block(synthetic, (0, len(text)))]


def binding_lyric_words(workspace: Workspace, binding: Any) -> list[LyricWord]:
    """Source syllables of a binding's first verse (falling back to all)."""
    names = [binding.lyrics[0]] if binding.lyrics else []
    words: list[LyricWord] = []
    for name in names:
        words.extend(lyric_words(workspace, name))
    return words


def not_engraved_words(
    workspace: Workspace,
    binding: Any,
    engraved_count: int,
) -> list[str]:
    """Source syllables that LilyPond did not engrave for this part."""
    if binding is None or not binding.lyrics:
        return []
    words = [word.text for word in binding_lyric_words(workspace, binding)]
    surplus = max(0, len(words) - engraved_count)
    return words[-surplus:] if surplus else []


def owner_by_location(
    workspace: Workspace,
    layout: Any,
    file: Path | None,
    line: int,
    column: int,
) -> str | None:
    """Find the part whose lyric variable contains a probe source position.

    Fallback for a free-standing ``Lyrics`` context whose associated voice is
    unknown; the probe normally supplies ``Lyric.staff`` directly.
    """
    for unit in workspace.units:
        if file is not None:
            try:
                if unit.path.resolve() != Path(file).resolve():
                    continue
            except OSError:
                continue
        offset = unit.source.offset_of(line, column)
        if offset is None:
            continue
        for binding in layout.bindings:
            for name in binding.lyrics:
                found = workspace.definition(name)
                if found is None or found[0] is not unit:
                    continue
                block = unit.source.block_span(name)
                if block is not None and block[0] <= offset <= block[1]:
                    return str(binding.display)
    return None


def syllables(text: str) -> list[str]:
    """Tokenize a standalone lyric snippet (used by legacy callers/tests)."""
    # A bare snippet is tokenized in music mode; wrap it as a lyric block so
    # python-ly classifies words, skips, and comments the same way as a file.
    synthetic = SourceFile(
        Path("<snippet>"), "\\lyricmode { " + text + " }",
        list(ly.lex.state("lilypond").tokens("\\lyricmode { " + text + " }")))
    return [word.text for word in _words_in_block(synthetic, (0, len(synthetic.text)))]
