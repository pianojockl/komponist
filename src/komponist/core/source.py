"""Source text, python-ly tokens, and surgical patches."""
from __future__ import annotations

import bisect
import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ly.lex


class SourceError(Exception):
    """A source change cannot be planned safely."""


@dataclass(frozen=True)
class Group:
    """A brace or simultaneous ``<< >>`` group that straddles a cut."""

    start: int
    end: int
    opener: str
    closer: str


# Commands whose brace group is replayed verbatim when a cut splits it. They
# either scale durations (tuplets) or bracket grace notes, so replaying the
# command preserves the moved notes exactly. Other commands, such as
# ``\new Voice``, are dropped: the cut stays inside the current context.
BRACE_COMMANDS = {
    "\\tuplet",
    "\\times",
    "\\grace",
    "\\slashGrace",
    "\\slashedGrace",
    "\\acciaccatura",
    "\\appoggiatura",
    "\\afterGrace",
    "\\scaleDurations",
}

_GROUP_OPENERS = {"SequentialStart": "}", "SimultaneousStart": ">>"}
_GROUP_CLOSERS = {"SequentialEnd", "SimultaneousEnd"}
_TRIVIA = {"Space", "Newline", "LineComment", "BlockComment"}


def open_groups(source: SourceFile, span: tuple[int, int], position: int) -> list[Group]:
    """Groups opened inside *span* that are still open at *position*.

    The list is outermost first, so closing it means reversing it.
    """
    stack: list[Group] = []
    for index, token in enumerate(source.tokens):
        if token.pos < span[0]:
            continue
        if token.pos >= position:
            break
        kind = type(token).__name__
        if kind in _GROUP_OPENERS:
            group = _group_at(source, index)
            if group is not None:
                stack.append(group)
        elif kind in _GROUP_CLOSERS and stack:
            stack.pop()
    return stack


def _group_at(source: SourceFile, index: int) -> Group | None:
    token = source.tokens[index]
    kind = type(token).__name__
    text = str(token)
    if kind == "SimultaneousStart":
        return Group(token.pos, token.pos + len(text), "<<", ">>")
    if kind != "SequentialStart":
        return None

    head = token.pos
    cursor = index - 1
    while cursor >= 0:
        previous = source.tokens[cursor]
        previous_kind = type(previous).__name__
        if previous_kind in ("Space", "Newline"):
            cursor -= 1
            continue
        if previous_kind in ("Fraction", "Number", "Length", "Dots", "Dot"):
            cursor -= 1
            continue
        if previous_kind == "Command" and str(previous) in BRACE_COMMANDS:
            head = previous.pos
        break
    return Group(head, token.pos + 1, source.text[head : token.pos + 1], "}")


def trim_trailing_trivia(source: SourceFile, start: int, end: int) -> int:
    """Move *end* back over trailing whitespace and comments.

    A comment left inside a moved fragment would comment out the closing
    brace that the move wraps around it; section markers also belong to the
    source, not to the moved music.
    """
    cut = end
    for token in reversed(source.tokens):
        if token.pos >= end:
            continue
        if token.pos < start:
            break
        if type(token).__name__ in _TRIVIA:
            cut = token.pos
        else:
            break
    return cut


@dataclass(frozen=True)
class Patch:
    start: int
    end: int
    replacement: str
    kind: str
    line: int

    def apply(self, text: str) -> str:
        return text[: self.start] + self.replacement + text[self.end :]


@dataclass
class SourceFile:
    path: Path
    text: str
    tokens: list
    _line_starts: list[int] = field(default_factory=list, init=False, repr=False)
    _token_index: dict[tuple[int, int], object] = field(
        default_factory=dict, init=False, repr=False
    )

    def __post_init__(self) -> None:
        self._line_starts = [0]
        for index, char in enumerate(self.text):
            if char == "\n":
                self._line_starts.append(index + 1)
        self._token_index = {}
        for token in self.tokens:
            if type(token).__name__ in ("Space", "Newline"):
                continue
            self._token_index.setdefault(self.line_col(token.pos), token)

    @classmethod
    def load(cls, path: Path) -> SourceFile:
        text = path.read_text(encoding="utf-8")
        tokens = list(ly.lex.state("lilypond").tokens(text))
        return cls(path, text, tokens)

    def line_of(self, position: int) -> int:
        return self.text.count("\n", 0, position) + 1

    def line_col(self, position: int) -> tuple[int, int]:
        line = bisect.bisect_right(self._line_starts, position) - 1
        return line + 1, position - self._line_starts[line] + 1

    def token_at(self, line: int, column: int) -> Any:
        """The token at a probe position, **without checking the file**.

        Prefer :meth:`token_for`, which refuses events from another file.
        The probe reports a zero-based character column.
        """
        return self._token_index.get((line, column + 1))

    def contains(self, item: Any) -> bool:
        """Whether a probe event/lyric was written in this file.

        Items without a known file (``file is None``) are accepted, so
        hand-built events in tests and generated music keep working.
        """
        file = getattr(item, "file", None)
        if file is None:
            return True
        try:
            return Path(file).resolve() == self.path.resolve()
        except OSError:
            return False

    def token_for(self, item: Any) -> Any:
        """The token where a probe event or lyric starts, if it is in this file.

        This is the safe way to map probe output to source text: a voice
        defined in an ``\\include`` reports positions in that file, and the
        same line/column in the main file is unrelated text.
        """
        if not self.contains(item):
            return None
        return self.token_at(item.line, item.column)

    def offset_of(self, line: int, column: int) -> int | None:
        """Character offset of a probe position (1-based line, 0-based column)."""
        if line < 1 or line > len(self._line_starts):
            return None
        return self._line_starts[line - 1] + max(0, column)

    def block_span(self, name: str) -> tuple[int, int] | None:
        """Return the content offsets inside NAME = \relative ... { ... }."""
        start_token = None
        for index, token in enumerate(self.tokens):
            if type(token).__name__ == "Name" and str(token) == name:
                start_token = index
                break
        if start_token is None:
            return None
        for index, token in enumerate(self.tokens[start_token:], start=start_token):
            kind = type(token).__name__
            if kind in ("SequentialStart", "OpenBracket"):
                open_kinds = {"SequentialStart", "OpenBracket"}
                close_kinds = {"SequentialEnd", "CloseBracket"}
                depth = 1
                content_start = token.pos + len(str(token))
                for following in self.tokens[index + 1 :]:
                    fkind = type(following).__name__
                    if fkind in open_kinds:
                        depth += 1
                    elif fkind in close_kinds:
                        depth -= 1
                        if depth == 0:
                            return content_start, following.pos
                return None
        return None

    def identifiers(self) -> dict[str, list]:
        """Map bare identifier name -> Name/UserCommand tokens."""
        result: dict[str, list] = {}
        for token in self.tokens:
            name = _identifier_name(token)
            if name:
                result.setdefault(name, []).append(token)
        return result

    def display_name_tokens(self, property_name: str) -> list:
        """String tokens that are the value of a context property."""
        found = []
        for index, token in enumerate(self.tokens):
            if type(token).__name__ == "ContextProperty" and str(token) == property_name:
                for following in self.tokens[index + 1 : index + 6]:
                    if type(following).__name__ == "String":
                        found.append(following)
                        break
                    if type(following).__name__ in (
                        "EqualSign", "Space", "Newline", "StringQuotedStart",
                        "StringQuotedEnd",
                    ):
                        continue
                    break
        return found


def _identifier_name(token: Any) -> str | None:
    kind = type(token).__name__
    text = str(token)
    if kind == "Name":
        return text
    if kind == "UserCommand" and text.startswith("\\"):
        return text[1:]
    return None


def _is_identifier_token(token: Any) -> bool:
    return type(token).__name__ in ("Name", "UserCommand") and _identifier_name(token) is not None


def plan_identifier_patches(
    source: SourceFile,
    renames: list[tuple[str, str]],
) -> list[Patch]:
    used = source.identifiers()
    patches: list[Patch] = []
    seen_new: set[str] = set()

    for old, new in renames:
        old = old.lstrip("\\")
        new = new.lstrip("\\")
        if not old or not new:
            raise SourceError("identifier names must not be empty")
        if old == new:
            raise SourceError(f"identifier {old!r} is already named {new!r}")
        if not new[0].isalpha() or not all(c.isalnum() or c == "_" for c in new):
            raise SourceError(
                f"invalid LilyPond identifier {new!r}; use letters, digits, underscore"
            )
        if new in seen_new:
            raise SourceError(f"duplicate target identifier {new!r}")
        seen_new.add(new)
        if new in used and new != old:
            raise SourceError(f"identifier {new!r} already exists in the score")

        tokens = [t for t in used.get(old, [])]
        if not tokens:
            raise SourceError(f"identifier {old!r} was not found")
        for token in tokens:
            text = str(token)
            replacement = "\\" + new if text.startswith("\\") else new
            patches.append(
                Patch(token.pos, token.pos + len(text), replacement, "identifier",
                      source.line_of(token.pos))
            )
    return patches


def plan_display_name_patches(
    source: SourceFile,
    changes: list[tuple[str, str, str]],
) -> tuple[list[Patch], list[str]]:
    """changes: (property, old string, new string)."""
    patches: list[Patch] = []
    warnings: list[str] = []
    for prop, old, new in changes:
        if not old or not new:
            raise SourceError("display names must not be empty")
        tokens = [t for t in source.display_name_tokens(prop) if str(t) == old]
        if not tokens:
            warnings.append(f"{prop} value {old!r} was not found")
            continue
        escaped = new.replace("\\", "\\\\").replace('"', '\\"')
        for token in tokens:
            patches.append(
                Patch(token.pos, token.pos + len(str(token)), escaped, "display-name",
                      source.line_of(token.pos))
            )
    return patches, warnings


def apply_patches(text: str, patches: list[Patch]) -> str:
    ordered = sorted(patches, key=lambda p: p.start, reverse=True)
    previous_start = len(text) + 1
    for patch in ordered:
        if patch.start < 0 or patch.end < patch.start or patch.end > len(text):
            raise SourceError("patch outside source bounds")
        if patch.end > previous_start:
            raise SourceError("overlapping patches")
        text = patch.apply(text)
        previous_start = patch.start
    return text


def unified_diff(old: str, new: str, path: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=path,
            tofile=path,
        )
    )


def assert_identifiers_absent(source: SourceFile, names: set[str]) -> None:
    used = source.identifiers()
    for name in names:
        if name in used:
            raise SourceError(f"identifier {name!r} is still present after the rename")
