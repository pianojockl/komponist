"""Run the LilyPond probe and parse its exact event stream.

The probe (``ly/komponist_probe.ly``) is included before the score through
``-dinclude-settings`` and the score text is piped to LilyPond on stdin, so
nothing is ever written next to the user's file. Results are cached by
:mod:`komponist.core.cache`; ``KSRC`` records name every file LilyPond read so
the cache key covers included files too.

Every event carries the **file** it came from (``Event.file``), resolved to an
absolute path. Code that maps an event back to source text must look it up in
that file — see :meth:`komponist.core.source.SourceFile.token_for`.
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from .lilypond import LilyPondError, origin_path, run_lilypond
from .parts import PartBinding

logger = logging.getLogger(__name__)

# Must match the KVER record printed by komponist_probe.ly.
PROBE_VERSION = 3
PROBE_DIR = Path(__file__).resolve().parent.parent / "ly"
PROBE_FILE = PROBE_DIR / "komponist_probe.ly"


class ProbeError(Exception):
    """LilyPond could not parse the score, or the probe output is malformed."""


@dataclass(frozen=True)
class Bar:
    number: int
    moment: Fraction
    numerator: int
    denominator: int
    staff: str


@dataclass(frozen=True)
class Mark:
    label: str
    moment: Fraction
    line: int


@dataclass(frozen=True)
class Lyric:
    text: str
    moment: Fraction
    line: int
    column: int
    # Absolute path of the file the syllable was written in.
    file: Path | None = None
    # Display name of the staff whose voice this syllable follows
    # (\lyricsto / \addlyrics); "" for a free-standing Lyrics context.
    staff: str = ""


@dataclass(frozen=True)
class Event:
    kind: str
    moment: Fraction
    staff: str
    duration: Fraction | None = None
    duration_text: str | None = None
    pitch: int | None = None
    text: str | None = None
    direction: int | None = None
    line: int = 0
    column: int = 0
    # Absolute path of the file the event was written in (None if LilyPond
    # reported no origin, e.g. for generated music).
    file: Path | None = None

    @property
    def end(self) -> Fraction:
        return self.moment + (self.duration or 0)


@dataclass
class Part:
    staff: str
    events: list[Event] = field(default_factory=list)

    @property
    def notes(self) -> list[Event]:
        return [e for e in self.events if e.kind == "note"]


@dataclass
class ProbeResult:
    source: Path
    bars: list[Bar]
    parts: list[Part]
    marks: list[Mark]
    lyrics: list[Lyric]
    lengths: dict[str, Fraction]
    version: str | None
    stdout: str
    # Bars as each staff actually counts them. A score may give its staves
    # independent timing (a \layout that moves Timing_translator to Staff,
    # for example), so the merged list cannot describe every part.
    staff_bars: dict[str, list[Bar]] = field(default_factory=dict)
    aux_events: list[Event] = field(default_factory=list)
    # Every file LilyPond read for this score (main file first).
    files: list[Path] = field(default_factory=list)
    # LilyPond's warnings for the probed text (see core.lilypond.diagnostics).
    stderr: str = ""

    @property
    def end(self) -> Fraction:
        """The end of the music: the latest event end or variable length."""
        ends = [event.end for part in self.parts for event in part.events]
        if ends:
            return max(ends)
        return max((length for length in self.lengths.values() if length > 0),
                   default=Fraction(0))

    @property
    def total_bars(self) -> int:
        if not self.bars:
            return 0
        end = self.end
        if end > 0:
            counted = sum(1 for bar in self.bars if bar.moment < end)
            if counted:
                return counted
        return self.bars[-1].number


def _fraction(value: str) -> Fraction:
    """An exact rational from the probe. Never falls back to floats."""
    try:
        return Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ProbeError(f"probe produced a non-rational value {value!r}") from exc


def _decode(text: str) -> str:
    """Undo kp-escape: ``%hex;`` sequences become characters."""
    if "%" not in text:
        return text

    def replace_match(match: re.Match[str]) -> str:
        try:
            return chr(int(match.group(1), 16))
        except ValueError:
            return match.group(0)

    return re.sub(r"%([0-9a-fA-F]+);", replace_match, text)


_decode_staff = _decode


def _version_of(text: str) -> str | None:
    match = re.search(r'\\version\s+"([^"]+)"', text)
    return match.group(1) if match else None


def run_probe(score: Path, timeout: int = 120, *, use_cache: bool = True) -> ProbeResult:
    """Probe the file *score* as saved on disk."""
    score = score.resolve()
    return probe_text(score, score.read_text(encoding="utf-8"), timeout=timeout,
                      use_cache=use_cache)


def probe_text(path: Path, text: str, timeout: int = 120, *,
               use_cache: bool = True) -> ProbeResult:
    """Probe *text* as if it were saved at *path*.

    Relative ``\\include`` files resolve against *path*'s directory. Results
    are served from the probe cache when the text, every included file, the
    probe, and the LilyPond version are unchanged.
    """
    from . import cache

    path = path.resolve()
    if use_cache:
        cached = cache.load_probe(path, text)
        if cached is not None:
            logger.info("probe cache hit: %s", path)
            return cached
    result = _probe_uncached(path, text, timeout)
    if use_cache:
        cache.store_probe(path, text, result)
    return result


def _probe_uncached(path: Path, text: str, timeout: int) -> ProbeResult:
    started = time.monotonic()
    logger.info("probe start: %s", path)
    version = _version_of(text)
    try:
        run = run_lilypond(
            path,
            text + "\n#(kp-print-lengths)\n",
            args=["-dno-print-pages", f"-dinclude-settings={PROBE_FILE.name}"],
            include_dirs=[PROBE_DIR],
            timeout=timeout,
            label="probe",
        )
    except LilyPondError as exc:
        raise ProbeError(f"LilyPond probe failed: {exc}") from exc
    if not run.ok:
        detail = (run.stderr or run.stdout).strip()
        raise ProbeError("LilyPond rejected the score:\n" + detail)
    result = parse_probe(path, run.stdout, version)
    result = replace(result, stderr=run.stderr)
    result = _remap_anonymous_staves(result, path, text)
    logger.info("probe done in %.2fs: %d bars, %d parts, %d lyrics",
                time.monotonic() - started, result.total_bars,
                len(result.parts), len(result.lyrics))
    return result


def _ordered_bindings(layout: Any) -> list:
    """Bindings in the first score's order: named entries and inline parts."""
    by_part = layout.by_part()
    positioned: list[tuple[int, object]] = []
    seen: set[int] = set()
    for entry in layout.entries:
        binding = by_part.get(entry.part)
        if binding is not None and id(binding) not in seen:
            positioned.append((entry.pos, binding))
            seen.add(id(binding))
    for binding in layout.bindings:
        if binding.inline and id(binding) not in seen:
            positioned.append((binding.define_start, binding))
            seen.add(id(binding))
    positioned.sort(key=lambda item: item[0])
    ordered = [binding for _, binding in positioned]
    for binding in layout.bindings:
        if id(binding) not in seen:
            ordered.append(binding)
            seen.add(id(binding))
    return ordered


def _remap_anonymous_staves(result: ProbeResult, source_path: Path,
                            text: str | None = None) -> ProbeResult:
    """Give unnamed Staff contexts their discovered part display names.

    A LilyPond Staff without instrumentName has no printable identity. The
    probe labels such staves @staffN in creation order; match those labels to
    discovered parts by source spans (the voice definitions that produced the
    events, in whichever file they live), with score order as a fallback for
    still-unmatched staves.
    """
    labels = sorted(
        (part.staff for part in result.parts if part.staff.startswith("@staff")),
        key=lambda label: int(label.removeprefix("@staff")),
    )
    if not labels:
        return result
    try:
        from .workspace import load_workspace
        workspace = load_workspace(source_path, text)
    except Exception:  # noqa: BLE001 - remapping is best effort
        logger.debug("anonymous staff remap skipped", exc_info=True)
        return result

    bindings = _ordered_bindings(workspace.layout)
    if not bindings:
        return result
    main = workspace.main
    units = {unit.path.resolve(): unit for unit in workspace.units}

    # Spans are (file, start, end) so an offset in an include can never be
    # confused with the same offset in the main file.
    span_cache: dict[str, list[tuple[Path, int, int]]] = {}

    def spans_for_name(name: str, visiting: set[str]) -> list[tuple[Path, int, int]]:
        if name in span_cache:
            return span_cache[name]
        if name in visiting:
            return []
        visiting.add(name)
        found = workspace.definition(name)
        if found is None:
            visiting.discard(name)
            span_cache[name] = []
            return []
        unit, start, end = found
        spans = [(unit.path.resolve(), start, end)]
        for token in ly_tokens(unit.text, start, end):
            child = str(token)[1:]
            if child in workspace.definitions:
                spans.extend(spans_for_name(child, visiting))
        visiting.discard(name)
        merged = sorted(set(spans))
        span_cache[name] = merged
        return merged

    def binding_spans(binding: Any) -> list[tuple[Path, int, int]]:
        spans = [(main.path.resolve(), binding.define_start, binding.define_end)]
        for name in (*binding.voices, *binding.lyrics):
            spans.extend(spans_for_name(name, set()))
        return sorted(set(spans))

    binding_spans_map = {id(binding): binding_spans(binding) for binding in bindings}
    part_by_staff = {part.staff: part for part in result.parts}
    mapping: dict[str, str] = {}
    used_display: set[str] = set()
    for label in labels:
        part = part_by_staff[label]
        offsets: list[tuple[Path, int]] = []
        for event in part.events:
            unit = units.get(event.file) if event.file is not None else None
            if unit is None or event.line <= 0:
                continue
            offset = unit.source.offset_of(event.line, event.column)
            if offset is not None:
                offsets.append((unit.path.resolve(), offset))
        scored: list[tuple[int, int, PartBinding]] = []
        for order, binding in enumerate(bindings):
            spans = binding_spans_map[id(binding)]
            hits = sum(1 for file, offset in offsets
                       if any(file == span_file and start <= offset < end
                              for span_file, start, end in spans))
            if hits:
                scored.append((hits, -order, binding))
        if scored:
            scored.sort(reverse=True, key=lambda item: (item[0], item[1]))
            best = scored[0]
            if len(scored) == 1 or scored[0][0] > scored[1][0]:
                mapping[label] = best[2].display
                used_display.add(best[2].display)
                continue
        # Ambiguous or no origin hits: fall back to creation/score order.
        available = [binding for binding in bindings
                     if binding.display not in used_display]
        if available:
            choice = available[0]
            mapping[label] = choice.display
            used_display.add(choice.display)
    if not mapping:
        return result

    merged: dict[str, Part] = {}
    for part in result.parts:
        staff = mapping.get(part.staff, part.staff)
        target_part = merged.get(staff)
        if target_part is None:
            target_part = Part(staff)
            merged[staff] = target_part
        target_part.events.extend(replace(event, staff=staff) for event in part.events)
    for part in merged.values():
        part.events.sort(key=lambda event: (event.moment, event.kind))
    parts = sorted(merged.values(), key=lambda part: part.staff)
    staff_bars: dict[str, dict[tuple[int, Fraction], Bar]] = {}
    for staff, entries in result.staff_bars.items():
        new_staff = mapping.get(staff, staff)
        bucket = staff_bars.setdefault(new_staff, {})
        for bar in entries:
            bucket.setdefault((bar.number, bar.moment), replace(bar, staff=new_staff))
    final_staff_bars = {
        staff: sorted(bucket.values(), key=lambda bar: (bar.moment, bar.number))
        for staff, bucket in staff_bars.items()
    }
    bars = [replace(bar, staff=mapping.get(bar.staff, bar.staff))
            for bar in result.bars]
    lyrics = [replace(lyric, staff=mapping.get(lyric.staff, lyric.staff))
              for lyric in result.lyrics]
    return replace(result, bars=bars, parts=parts, staff_bars=final_staff_bars,
                   lyrics=lyrics)


def ly_tokens(text: str, start: int, end: int) -> Iterator[Any]:
    """UserCommand tokens inside [start, end) of *text*."""
    import ly.lex

    for token in ly.lex.state("lilypond").tokens(text[start:end]):
        if type(token).__name__ == "UserCommand":
            yield token


_SCHEMA = {
    # kind: field names after the kind column
    "KN": ["moment", "staff", "pitch", "durtext", "duration", "file", "line", "col"],
    "KR": ["moment", "staff", "durtext", "duration", "file", "line", "col"],
    "KSKIP": ["moment", "staff", "durtext", "duration", "file", "line", "col"],
    "KCH": ["moment", "durtext", "duration", "file", "line", "col"],
    "LSYL": ["text", "moment", "file", "line", "col", "staff"],
}


def parse_probe(source: Path, stdout: str, version: str | None = None) -> ProbeResult:
    """Parse the probe's line protocol (see komponist_probe.ly)."""
    source = source.resolve()
    bars_by_key: dict[tuple[int, Fraction], Bar] = {}
    per_staff: dict[str, dict[tuple[int, Fraction], Bar]] = {}
    marks_by_key: dict[tuple[Fraction, str], Mark] = {}
    parts: dict[str, Part] = {}
    lyrics: list[Lyric] = []
    lengths: dict[str, Fraction] = {}
    aux_events: list[Event] = []
    files: list[Path] = [source]
    probe_version: int | None = None
    path_cache: dict[str, Path | None] = {}

    def part(name: str) -> Part:
        return parts.setdefault(name, Part(name))

    def where(data: dict[str, str]) -> tuple[Path | None, int, int]:
        line, column = int(data["line"]), int(data["col"])
        if line <= 0:
            return None, 0, 0
        raw = _decode(data["file"])
        if raw not in path_cache:
            path_cache[raw] = origin_path(raw, source)
        return path_cache[raw], line, column

    for raw in stdout.splitlines():
        if not raw or "\t" not in raw:
            continue
        fields = raw.split("\t")
        kind = fields[0]
        names = _SCHEMA.get(kind)
        if names is not None:
            if len(fields) - 1 < len(names):
                raise ProbeError(f"malformed probe record: {raw!r}")
            data = dict(zip(names, fields[1:], strict=False))
            file, line, column = where(data)
            if kind == "KCH":
                aux_events.append(Event(
                    "chord", _fraction(data["moment"]), "",
                    _fraction(data["duration"]), data["durtext"],
                    line=line, column=column, file=file))
            elif kind == "LSYL":
                lyrics.append(Lyric(_decode(data["text"]), _fraction(data["moment"]),
                                    line, column, file, _decode(data["staff"])))
            else:
                event_kind = {"KN": "note", "KR": "rest", "KSKIP": "skip"}[kind]
                staff = _decode(data["staff"])
                part(staff).events.append(Event(
                    event_kind, _fraction(data["moment"]), staff,
                    _fraction(data["duration"]), data["durtext"],
                    int(data["pitch"]) if kind == "KN" else None,
                    line=line, column=column, file=file))
        elif kind == "KD" and len(fields) >= 4:
            event = Event("dynamic", _fraction(fields[1]), _decode(fields[2]), text=fields[3])
            part(event.staff).events.append(event)
        elif kind == "KA" and len(fields) >= 4:
            event = Event("articulation", _fraction(fields[1]), _decode(fields[2]),
                          text=fields[3])
            part(event.staff).events.append(event)
        elif kind == "KX" and len(fields) >= 4:
            event = Event("text", _fraction(fields[1]), _decode(fields[2]), text=fields[3])
            part(event.staff).events.append(event)
        elif kind in ("KS", "KT") and len(fields) >= 4:
            direction = (int(fields[3]) if fields[3] not in ("()", "")
                         else None)
            event = Event("slur" if kind == "KS" else "tie",
                          _fraction(fields[1]), _decode(fields[2]),
                          direction=direction)
            part(event.staff).events.append(event)
        elif kind == "KBAR" and len(fields) >= 6:
            moment = _fraction(fields[1])
            number = int(fields[2])
            bar = Bar(number, moment, int(fields[3]), int(fields[4]),
                      _decode(fields[5]))
            bars_by_key.setdefault((number, moment), bar)
            per_staff.setdefault(bar.staff, {}).setdefault((number, moment), bar)
        elif kind == "KMARK" and len(fields) >= 4:
            label = fields[2].strip("[]")
            mark = Mark(label, _fraction(fields[1]), int(fields[3]))
            marks_by_key.setdefault((mark.moment, mark.label), mark)
        elif kind == "KLEN" and len(fields) >= 3:
            lengths[fields[1]] = _fraction(fields[2])
        elif kind == "KSRC" and len(fields) >= 2:
            found = origin_path(_decode(fields[1]), source)
            if found is not None and found not in files:
                files.append(found)
        elif kind == "KVER" and len(fields) >= 2:
            probe_version = int(fields[1])

    if probe_version is not None and probe_version != PROBE_VERSION:
        raise ProbeError(
            f"probe protocol {probe_version} does not match the parser "
            f"({PROBE_VERSION}); the installation is inconsistent")

    bars = sorted(bars_by_key.values(), key=lambda b: (b.moment, b.number))
    staff_bars = {
        staff: sorted(entries.values(), key=lambda b: (b.moment, b.number))
        for staff, entries in per_staff.items()
    }
    marks = sorted(marks_by_key.values(), key=lambda m: m.moment)
    ordered_parts = sorted(parts.values(), key=lambda p: p.staff)
    for p in ordered_parts:
        p.events.sort(key=lambda e: (e.moment, e.kind))
    return ProbeResult(source, bars, ordered_parts, marks, lyrics, lengths,
                       version, stdout, staff_bars, aux_events, files)
