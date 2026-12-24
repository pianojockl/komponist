"""Repeat and tag construct checks for copied/edited source ranges."""
from __future__ import annotations

from dataclasses import dataclass

from .source import SourceError, SourceFile

_OPEN = {"SequentialStart", "OpenBracket"}
_CLOSE = {"SequentialEnd", "CloseBracket"}
_TAG_COMMANDS = {"\\tag", "\\keepWithTag", "\\removeWithTag"}


@dataclass(frozen=True)
class Construct:
    kind: str
    start: int
    end: int
    line: int


def _next_significant(tokens: list, index: int) -> int | None:
    cursor = index
    while cursor < len(tokens):
        if type(tokens[cursor]).__name__ not in (
                "Space", "Newline", "LineComment", "BlockComment"):
            return cursor
        cursor += 1
    return None


def _brace_end(tokens: list, opener_index: int) -> int | None:
    depth = 0
    for token in tokens[opener_index:]:
        kind = type(token).__name__
        if kind in _OPEN:
            depth += 1
        elif kind in _CLOSE:
            depth -= 1
            if depth == 0:
                return int(token.pos) + len(str(token))
    return None


def constructs(source: SourceFile) -> list[Construct]:
    tokens = source.tokens
    found: list[Construct] = []
    for index, token in enumerate(tokens):
        kind = type(token).__name__
        text = str(token)
        if kind == "Repeat" and text == "\\repeat":
            spec_index = _next_significant(tokens, index + 1)
            if spec_index is None:
                continue
            spec = str(tokens[spec_index])
            cursor = _next_significant(tokens, spec_index + 1)
            if cursor is not None and type(tokens[cursor]).__name__ == "RepeatCount":
                cursor = _next_significant(tokens, cursor + 1)
            if cursor is None or type(tokens[cursor]).__name__ not in _OPEN:
                continue
            end = _brace_end(tokens, cursor)
            if end is not None:
                found.append(Construct(
                    f"repeat-{spec}", token.pos, end,
                    source.line_of(token.pos)))
            continue
        if text == "\\alternative":
            cursor = _next_significant(tokens, index + 1)
            if cursor is not None and type(tokens[cursor]).__name__ in _OPEN:
                end = _brace_end(tokens, cursor)
                if end is not None:
                    found.append(Construct(
                        "alternative", token.pos, end,
                        source.line_of(token.pos)))
            continue
        if text in _TAG_COMMANDS:
            cursor = _next_significant(tokens, index + 1)
            # Skip the tag argument (# 'name) until the music brace opens.
            while cursor is not None and type(tokens[cursor]).__name__ not in _OPEN:
                cursor = _next_significant(tokens, cursor + 1)
            if cursor is not None:
                end = _brace_end(tokens, cursor)
                if end is not None:
                    found.append(Construct(
                        text[1:], token.pos, end, source.line_of(token.pos)))
    found.sort(key=lambda item: (item.start, item.end))
    return found


def check_fragment_constructs(source: SourceFile, start: int, end: int,
                              label: str = "the copied range") -> None:
    """Refuse slicing through repeat/alternative/tag constructs."""
    for item in constructs(source):
        if item.start >= end or item.end <= start:
            continue
        fully_inside = start <= item.start and item.end <= end
        if item.kind == "repeat-unfold" and fully_inside:
            continue
        if item.kind in ("tag", "keepWithTag", "removeWithTag") and fully_inside:
            continue
        raise SourceError(
            f"{label}: {item.kind} at line {item.line} crosses the edited "
            "range; sliced repeat/tag constructs are not modelled. Choose "
            "whole constructs or export the full part.")


def check_insertion_constructs(source: SourceFile, offset: int,
                               label: str = "insertion point") -> None:
    """Refuse editing inside a repeat/alternative/tag construct."""
    for item in constructs(source):
        if item.start < offset < item.end:
            raise SourceError(
                f"{label}: line {source.line_of(offset)} lies inside "
                f"{item.kind} (line {item.line}); choose a boundary outside "
                "the construct")


def expand_tag_bounds(source: SourceFile, start: int, end: int
                      ) -> tuple[int, int]:
    """Widen a fragment to include whole surrounding tag/keep blocks."""
    changed = True
    while changed:
        changed = False
        for item in constructs(source):
            if item.kind not in ("tag", "keepWithTag", "removeWithTag"):
                continue
            if item.start < end and item.end > start:
                if item.start < start:
                    start = item.start
                    changed = True
                if item.end > end:
                    end = item.end
                    changed = True
    return start, end
