"""Resolve ``\\include`` files and index what a score file contains.

A LilyPond file is a sequence of top-level constructs: a version, a header,
includes, variable assignments, and a score (and possibly book/paper blocks).
This module loads a file plus its includes, indexes every top-level
definition, and records constructs it does not model so callers can report
them instead of silently guessing.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import ly.lex

from .parts import (
    PartBinding,
    PartLayout,
    _expression_end,
    _kind,
    _significant,
    discover,
)
from .source import SourceFile

logger = logging.getLogger(__name__)

_KNOWN_TOP_LEVEL = {
    "\\version", "\\header", "\\include", "\\score", "\\layout",
    "\\paper", "\\markup", "\\book", "\\bookpart", "\\midi",
    "\\addlyrics", "\\lyricsto", "\\lyricmode", "\\chordmode",
}
_NOT_REPRODUCED = {"\\book", "\\bookpart", "\\midi"}
_BUILTIN_COMMANDS = {
    "\\new", "\\context", "\\relative", "\\absolute", "\\fixed",
    "\\transpose", "\\clef", "\\key",
    "\\time", "\\partial", "\\tempo", "\\mark", "\\bar", "\\break",
    "\\pageBreak", "\\noBreak", "\\repeat", "\\tuplet", "\\grace",
    "\\teeny", "\\tiny", "\\small", "\\normalsize", "\\large", "\\huge",
    "\\voiceOne", "\\voiceTwo", "\\voiceThree", "\\voiceFour",
    "\\stemUp", "\\stemDown", "\\stemNeutral", "\\slurUp", "\\slurDown",
    "\\phrasingSlurUp", "\\phrasingSlurDown", "\\dynamicUp", "\\dynamicDown",
    "\\ottava", "\\startTrillSpan", "\\stopTrillSpan", "\\fermata",
    "\\p", "\\pp", "\\mp", "\\mf", "\\f", "\\ff", "\\sfz", "\\cresc",
    "\\dim", "\\decresc", "\\>", "\\<", "\\!", "\\accent", "\\staccato",
    "\\tenuto", "\\marcato", "\\upbow", "\\downbow", "\\flageolet",
    "\\harmonic", "\\arpeggio", "\\glissando", "\\startTextSpan",
    "\\stopTextSpan", "\\set", "\\unset", "\\override", "\\revert",
    "\\once", "\\hideNotes", "\\unHideNotes", "\\xNotesOn", "\\xNotesOff",
    "\\barNumberCheck", "\\noBeam", "\\autoBeamOff", "\\autoBeamOn",
    "\\acciaccatura", "\\appoggiatura", "\\afterGrace", "\\glide",
    "\\laissezVibrer", "\\sustainOn", "\\sustainOff", "\\sostenutoOn",
    "\\sostenutoOff", "\\unaCorda", "\\treCorde",
}


@dataclass
class SourceUnit:
    path: Path
    text: str
    source: SourceFile
    includes: list[SourceUnit] = field(default_factory=list)


@dataclass
class Workspace:
    main: SourceUnit
    units: list[SourceUnit]
    definitions: dict[str, tuple[SourceUnit, int, int]]
    layout: PartLayout
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def definition(self, name: str) -> tuple[SourceUnit, int, int] | None:
        return self.definitions.get(name)

    def definition_text(self, name: str) -> str | None:
        found = self.definition(name)
        if found is None:
            return None
        unit, start, end = found
        return unit.text[start:end]

    def units_defining(self, name: str) -> list[SourceUnit]:
        return [unit for unit in self.units
                if unit is self.main or self._defines(unit, name)]

    def _defines(self, unit: SourceUnit, name: str) -> bool:
        found = self.definitions.get(name)
        return found is not None and found[0] is unit

    def instance_units(self, name: str) -> list[SourceUnit]:
        """All units that define *name* (main first), in include order."""
        return [unit for unit in self.units
                if _defines_name(unit, name)]

    def header_value(self, key: str) -> str | None:
        for unit in self.units:
            value = source_header_value(unit.source, key)
            if value:
                return value
        return None

    def unit_for(self, path: Path | None) -> SourceUnit | None:
        """The unit for an absolute file path (as reported by the probe)."""
        if path is None:
            return None
        resolved = Path(path).resolve()
        return next((unit for unit in self.units
                     if unit.path.resolve() == resolved), None)

    def unit_of(self, item: Any) -> SourceUnit | None:
        """The unit a probe event or lyric was written in (main if unknown)."""
        file = getattr(item, "file", None)
        if file is None:
            return self.main
        return self.unit_for(file)

    def voice_unit(self, binding: PartBinding, name: str) -> SourceUnit | None:
        """The unit that holds a voice's music: the first unit whose
        definition of *name* is a real block. Unresolved references return
        None and callers fall back to the main unit.
        """
        for unit in self.instance_units(name):
            block = unit.source.block_span(name)
            if block is not None:
                return unit
        return None


@dataclass
class _Raw:
    unit: SourceUnit
    definitions: dict[str, tuple[int, int]]
    includes: list[Path]


def _at_line_start(text: str, position: int) -> bool:
    line_start = text.rfind("\n", 0, position) + 1
    return not text[line_start:position].strip()


def _definition_end(tokens: list, equals: int) -> int:
    start = _significant(tokens, equals + 1)
    if start is None:
        return int(tokens[equals].pos) + len(str(tokens[equals]))
    if _kind(tokens[start]) == "New":
        end = _expression_end(tokens, start)
        return int(tokens[end].pos) + len(str(tokens[end]))
    last = tokens[start]
    for cursor in range(start, len(tokens)):
        kind = _kind(tokens[cursor])
        if kind in ("SequentialStart", "OpenBracket", "SimultaneousStart"):
            end = _match_braces(tokens, cursor)
            return int(tokens[end].pos) + len(str(tokens[end]))
        if kind == "OpenBracketMarkup":
            depth = 1
            scan = cursor + 1
            while scan < len(tokens):
                inner = _kind(tokens[scan])
                if inner == "OpenBracketMarkup":
                    depth += 1
                elif inner == "CloseBracketMarkup":
                    depth -= 1
                    if depth == 0:
                        return int(tokens[scan].pos) + len(str(tokens[scan]))
                scan += 1
            return int(tokens[-1].pos) + len(str(tokens[-1]))
        if kind == "Newline" or (kind == "Space" and "\n" in str(tokens[cursor])):
            scan = cursor - 1
            while scan >= start and _kind(tokens[scan]) in ("Space", "Newline"):
                scan -= 1
            return int(tokens[scan].pos) + len(str(tokens[scan]))
        if kind not in ("Space", "LineComment"):
            last = tokens[cursor]
    return int(last.pos) + len(str(last))


def _match_braces(tokens: list, index: int) -> int:
    kind = _kind(tokens[index])
    if kind == "SimultaneousStart":
        opens, closes = {"SimultaneousStart"}, {"SimultaneousEnd"}
    else:
        opens, closes = ({"OpenBracket", "SequentialStart"},
                         {"CloseBracket", "SequentialEnd"})
    depth = 1
    for cursor in range(index + 1, len(tokens)):
        candidate = _kind(tokens[cursor])
        if candidate in opens:
            depth += 1
        elif candidate in closes:
            depth -= 1
            if depth == 0:
                return cursor
    return len(tokens) - 1


def top_definitions(source: SourceFile) -> dict[str, tuple[int, int]]:
    """`name -> (start, end)` for line-start assignments in one file."""
    definitions: dict[str, tuple[int, int]] = {}
    tokens = source.tokens
    for index, token in enumerate(tokens):
        if _kind(token) != "Name":
            continue
        if not _at_line_start(source.text, token.pos):
            continue
        equals = _significant(tokens, index + 1)
        if equals is None or _kind(tokens[equals]) != "EqualSign":
            continue
        definitions[str(token)] = (token.pos, _definition_end(tokens, equals))
    return definitions


def _markup_text(tokens: list, index: int) -> str | None:
    """Plain text of a `\\markup` value, ignoring commands without text."""
    opener = _significant(tokens, index + 1)
    if opener is None or _kind(tokens[opener]) not in (
            "OpenBracketMarkup", "OpenBracket"):
        return None
    if _kind(tokens[opener]) == "OpenBracketMarkup":
        depth = 1
        end = len(tokens)
        for scan in range(opener + 1, len(tokens)):
            inner = _kind(tokens[scan])
            if inner == "OpenBracketMarkup":
                depth += 1
            elif inner == "CloseBracketMarkup":
                depth -= 1
                if depth == 0:
                    end = scan
                    break
    else:
        end = _match_braces(tokens, opener)
    parts: list[str] = []
    scan = opener + 1
    while scan < end:
        kind = _kind(tokens[scan])
        if kind == "String":
            parts.append(str(tokens[scan]))
        elif kind == "StringQuotedStart":
            scan += 1
            while scan < end and _kind(tokens[scan]) != "StringQuotedEnd":
                if _kind(tokens[scan]) == "String":
                    parts.append(str(tokens[scan]))
                scan += 1
        elif kind in ("Word", "Name"):
            parts.append(str(tokens[scan]))
        scan += 1
    text = " ".join(part for part in parts if part).strip()
    return text or None


def source_header_value(source: SourceFile, key: str) -> str | None:
    tokens = source.tokens
    for index, token in enumerate(tokens):
        if str(token) != "\\header":
            continue
        body = _significant(tokens, index + 1)
        if body is None or _kind(tokens[body]) != "OpenBracket":
            continue
        end = _match_braces(tokens, body)
        cursor = body + 1
        while cursor < end:
            token = tokens[cursor]
            if _kind(token) in ("Name", "HeaderVariable") and str(token) == key:
                equals = _significant(tokens, cursor + 1)
                if equals is not None and _kind(tokens[equals]) == "EqualSign":
                    value = _significant(tokens, equals + 1)
                    if value is None:
                        return None
                    kind = _kind(tokens[value])
                    if kind == "String":
                        return str(tokens[value])
                    if kind == "StringQuotedStart":
                        parts: list[str] = []
                        scan = value + 1
                        while (scan < len(tokens)
                               and _kind(tokens[scan]) != "StringQuotedEnd"):
                            if _kind(tokens[scan]) == "String":
                                parts.append(str(tokens[scan]))
                            scan += 1
                        return "".join(parts)
                    if str(tokens[value]) == "\\markup":
                        return _markup_text(tokens, value)
                    # A variable or another command: no reliable plain text.
                    return None
            cursor += 1
    return None


def source_top_block(workspace: Workspace, command: str) -> str | None:
    """The first top-level ``command { … }`` block, copied verbatim.

    `\\paper` and `\\layout` describe page layout rather than music, but a part
    that silently dropped them would not match the score's page size or staff
    behaviour. Only the first occurrence is used.
    """
    for unit in workspace.units:
        tokens = unit.source.tokens
        depth = 0
        for index, token in enumerate(tokens):
            kind = _kind(token)
            if kind in ("SequentialStart", "OpenBracket", "SimultaneousStart",
                        "OpenBracketMarkup"):
                depth += 1
                continue
            if kind in ("SequentialEnd", "CloseBracket", "SimultaneousEnd",
                        "CloseBracketMarkup"):
                depth = max(0, depth - 1)
                continue
            if depth != 0 or str(token) != command:
                continue
            body = _significant(tokens, index + 1)
            if body is None or _kind(tokens[body]) != "OpenBracket":
                continue
            end = _match_braces(tokens, body)
            return unit.text[token.pos:tokens[end].pos + len(str(tokens[end]))]
    return None


def source_version(source: SourceFile) -> str:
    tokens = source.tokens
    for index, token in enumerate(tokens):
        if str(token) != "\\version":
            continue
        value = _significant(tokens, index + 1)
        if value is None:
            continue
        if _kind(tokens[value]) == "String":
            return f'\\version "{str(tokens[value])}"'
        if _kind(tokens[value]) == "StringQuotedStart":
            parts: list[str] = []
            scan = value + 1
            while scan < len(tokens) and _kind(tokens[scan]) != "StringQuotedEnd":
                if _kind(tokens[scan]) == "String":
                    parts.append(str(tokens[scan]))
                scan += 1
            return f'\\version "{"".join(parts)}"'
    return '\\version "2.26.0"'


def include_targets(source: SourceFile) -> list[str]:
    tokens = source.tokens
    targets: list[str] = []
    for index, token in enumerate(tokens):
        if str(token) != "\\include":
            continue
        value = _significant(tokens, index + 1)
        if value is None:
            continue
        kind = _kind(tokens[value])
        if kind == "String":
            targets.append(str(tokens[value]))
        elif kind == "StringQuotedStart":
            parts: list[str] = []
            scan = value + 1
            while scan < len(tokens) and _kind(tokens[scan]) != "StringQuotedEnd":
                if _kind(tokens[scan]) == "String":
                    parts.append(str(tokens[scan]))
                scan += 1
            targets.append("".join(parts))
    return targets


def _defines_name(unit: SourceUnit, name: str) -> bool:
    tokens = unit.source.tokens
    for index, token in enumerate(tokens):
        if _kind(token) != "Name" or str(token) != name:
            continue
        if not _at_line_start(unit.text, token.pos):
            continue
        equals = _significant(tokens, index + 1)
        if equals is not None and _kind(tokens[equals]) == "EqualSign":
            return True
    return False


def _audit_constructs(unit: SourceUnit, notes: list[str]) -> None:
    depth = 0
    for token in unit.source.tokens:
        kind = _kind(token)
        if kind in ("SequentialStart", "OpenBracket", "SimultaneousStart",
                    "OpenBracketMarkup"):
            depth += 1
            continue
        if kind in ("SequentialEnd", "CloseBracket", "SimultaneousEnd",
                    "CloseBracketMarkup"):
            depth = max(0, depth - 1)
            continue
        if depth != 0 or not _at_line_start(unit.text, token.pos):
            continue
        command = str(token)
        if command.startswith("#") or command.startswith("'#"):
            notes.append(
                f"{unit.path.name}:{unit.source.line_of(token.pos)}: "
                "embedded Scheme is not modelled by exports")
            continue
        if not command.startswith("\\"):
            continue
        if command in _NOT_REPRODUCED:
            notes.append(
                f"{unit.path.name}:{unit.source.line_of(token.pos)}: "
                f"{command} is understood but not reproduced in exports")
        elif (command not in _KNOWN_TOP_LEVEL
              and command not in _BUILTIN_COMMANDS):
            notes.append(
                f"{unit.path.name}:{unit.source.line_of(token.pos)}: "
                f"unrecognised top-level command {command}")

    _audit_source_slicing(unit, notes)


_SLICE_UNMODELLED = ("\\transpose", "\\tag", "\\keepWithTag",
                     "\\removeWithTag")


def _audit_source_slicing(unit: SourceUnit, notes: list[str]) -> None:
    """Constructs whose effect depends on code outside a copied fragment."""
    tokens = unit.source.tokens
    reported: set[str] = set()
    for token in tokens:
        command = str(token)
        if command not in _SLICE_UNMODELLED or command in reported:
            continue
        reported.add(command)
        notes.append(
            f"{unit.path.name}:{unit.source.line_of(token.pos)}: "
            f"{command} is not modelled when a part is sliced from the source")


def _piano_binding(binding: PartBinding) -> bool:
    text = f"{binding.part} {binding.display}".lower()
    return bool("piano" in text
                or (binding.voices
                    and set(binding.voices) <= {"right", "left", "dynamics"}))


def _audit_vocal_repeats(workspace: Workspace, notes: list[str]) -> None:
    """Repeats in a singer's voice can be lost when a passage is cut.

    A piano voice is inlined whole, so its repeats are safe; only voices that
    are sliced into a part are reported.
    """
    reported: set[tuple[str, str]] = set()
    for binding in workspace.layout.bindings:
        if _piano_binding(binding):
            continue
        for voice in binding.voices:
            for unit in workspace.instance_units(voice):
                block = unit.source.block_span(voice)
                if block is None:
                    continue
                tokens = unit.source.tokens
                for index, token in enumerate(tokens):
                    if not (block[0] <= token.pos < block[1]):
                        continue
                    command = str(token)
                    if command not in ("\\repeat", "\\alternative"):
                        continue
                    style = ""
                    if command == "\\repeat":
                        following = _significant(tokens, index + 1)
                        style = (str(tokens[following])
                                 if following is not None else "")
                        if style == "unfold":
                            continue
                    key = (unit.path.name, f"{command} {style}".strip())
                    if key in reported:
                        continue
                    reported.add(key)
                    label = f"{command} {style}".strip()
                    notes.append(
                        f"{unit.path.name}:{unit.source.line_of(token.pos)}: "
                        f"{label} in {binding.display}'s voice is not modelled "
                        "when a part is sliced from the source")


def load_workspace(path: Path, text: str | None = None,
                   max_depth: int = 16,
                   file_texts: Mapping[Path, str] | None = None) -> Workspace:
    path = path.resolve()
    overlay = {
        Path(item).resolve(): value for item, value in (file_texts or {}).items()
    }
    warnings: list[str] = []
    notes: list[str] = []
    raw_units: list[_Raw] = []
    by_path: dict[Path, _Raw] = {}

    def load(unit_path: Path, unit_text: str | None, depth: int,
             stack: tuple[Path, ...]) -> _Raw | None:
        if depth > max_depth:
            warnings.append(f"include nesting is deeper than {max_depth}")
            return None
        if unit_text is None:
            if unit_path in overlay:
                unit_text = overlay[unit_path]
            else:
                try:
                    unit_text = unit_path.read_text(encoding="utf-8")
                except OSError as exc:
                    warnings.append(f"include {unit_path}: {exc}")
                    return None
        source = SourceFile(unit_path, unit_text,
                            list(ly.lex.state("lilypond").tokens(unit_text)))
        unit = SourceUnit(unit_path, unit_text, source)
        raw = _Raw(unit=unit, definitions=top_definitions(source), includes=[])
        raw_units.append(raw)
        by_path[unit_path] = raw
        _audit_constructs(unit, notes)
        for target in include_targets(source):
            included = (unit_path.parent / target).resolve()
            if not included.exists():
                warnings.append(
                    f"{unit_path.name}: \\include \"{target}\" was not found")
                continue
            if included in stack:
                warnings.append(
                    f"include cycle: {unit_path.name} -> {included.name}")
                continue
            if included in by_path:
                unit.includes.append(by_path[included].unit)
                continue
            child = load(included, None, depth + 1,
                         stack + (unit_path,))
            if child is not None:
                unit.includes.append(child.unit)
                raw.includes.append(included)
        return raw

    load(path, text, 0, ())
    main = raw_units[0].unit if raw_units else None
    if main is None:
        raise ValueError(f"could not read {path}")

    definitions: dict[str, tuple[SourceUnit, int, int]] = {}
    for raw in raw_units:
        for name, (start, end) in raw.definitions.items():
            if name in definitions:
                warnings.append(
                    f"definition {name} appears more than once; using the "
                    "first")
                continue
            definitions[name] = (raw.unit, start, end)

    # Part bindings are read from the main score file; voice and lyric
    # variables may live in any include. Parts defined inside includes are
    # reported rather than half-understood, because their source offsets do
    # not belong to the main file.
    known_names = set(definitions)
    layout = discover(main.text, known_names=known_names)
    if layout.block is None:
        notes.append(
            f"{main.path.name}: no \\score block was found; there is no staff "
            "order to read")
    elif layout.unknown_entries:
        notes.append(
            f"{main.path.name}: the \\score contains entries that are not "
            "modelled as parts (groups, chord names, or other non-staff "
            "contexts)")
    for unit in [raw.unit for raw in raw_units[1:]]:
        for binding in discover(unit.text, known_names=known_names).bindings:
            notes.append(
                f"{unit.path.name}: part definition {binding.part} is in an "
                "included file; exports resolve parts defined in the main "
                "score file only")

    workspace = Workspace(
        main=main,
        units=[raw.unit for raw in raw_units],
        definitions=definitions,
        layout=layout,
        warnings=warnings,
        notes=notes,
    )
    _audit_vocal_repeats(workspace, notes)
    logger.info("workspace: %d file(s), %d definitions, %d include note(s)",
                len(workspace.units), len(definitions), len(warnings))
    return workspace
