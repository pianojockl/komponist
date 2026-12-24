"""A read-only, bar-accurate scene model built from the LilyPond probe."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from .probe import Bar as ProbeBar
from .probe import Event as ProbeEvent
from .probe import Lyric, Mark, ProbeResult


@dataclass(frozen=True)
class Bar:
    number: int
    start: Fraction
    duration: Fraction
    numerator: int
    denominator: int
    partial: bool = False

    @property
    def meter(self) -> Fraction:
        return Fraction(self.numerator, self.denominator)


@dataclass
class Part:
    staff: str
    events: list[ProbeEvent] = field(default_factory=list)

    @property
    def end(self) -> Fraction:
        return max(
            (event.moment + (event.duration or 0) for event in self.events),
            default=Fraction(0),
        )

    @property
    def notes(self) -> list[ProbeEvent]:
        return [event for event in self.events if event.kind == "note"]


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str  # warning | error
    message: str
    part: str | None = None
    bar: int | None = None


@dataclass
class Scene:
    source: Path
    bars: list[Bar]
    parts: list[Part]
    marks: list[Mark]
    lyrics: list[Lyric]
    lengths: dict[str, Fraction]
    issues: list[Issue] = field(default_factory=list)

    @property
    def total_bars(self) -> int:
        return len(self.bars)

    @property
    def end(self) -> Fraction:
        return self.bars[-1].start + self.bars[-1].duration if self.bars else Fraction(0)

    @property
    def has_errors(self) -> bool:
        return any(issue.severity == "error" for issue in self.issues)


def musical_lengths(
    result: ProbeResult,
    voices: Iterable[str] | None = None,
) -> dict[str, Fraction]:
    """Lengths of the variables that carry a part's music.

    *voices* are the voice variables found by part discovery
    (:func:`part_voices`); pass them whenever a workspace is at hand. Without
    them, the old naming convention is used as a fallback: variables ending
    in ``Voice``, else those ending in ``Part``.
    """
    if voices is not None:
        wanted = set(voices)
        return {name: length for name, length in result.lengths.items()
                if name in wanted and length > 0}
    by_suffix = {
        name: length
        for name, length in result.lengths.items()
        if name.endswith("Voice") and length > 0
    }
    if by_suffix:
        return by_suffix
    return {
        name: length
        for name, length in result.lengths.items()
        if name.endswith("Part") and length > 0
    }


def part_voices(layout: Any) -> list[str]:
    """The first voice variable of every discovered part binding.

    The first voice is the part's own music; further voices in a binding are
    shared structure/control voices (``\\global``) that need not end with it.
    """
    names: list[str] = []
    for binding in getattr(layout, "bindings", []):
        if binding.voices and binding.voices[0] not in names:
            names.append(binding.voices[0])
    return names


def discover_voices(text: str) -> list[str]:
    """Part voice variables discovered from source *text*."""
    from .parts import discover

    return part_voices(discover(text))


def score_end(result: ProbeResult) -> Fraction:
    """The end of the whole score: the latest event end or variable length."""
    return result.end


def build_scene(
    result: ProbeResult,
    end: Fraction | None = None,
    *,
    voices: Iterable[str] | None = None,
) -> Scene:
    """The bar grid, parts, and issues of a probed score.

    Pass *voices* (see :func:`part_voices`) so length checks use the
    discovered voice variables instead of the ``…Voice`` naming fallback.
    """
    musical = musical_lengths(result, voices)
    if end is None:
        end = score_end(result)
    if end <= 0:
        end = max((bar.moment for bar in result.bars), default=Fraction(0))

    boundaries = sorted(
        {bar.moment for bar in result.bars if bar.moment < end},
        key=lambda moment: moment,
    )
    by_moment = {bar.moment: bar for bar in result.bars}
    bars: list[Bar] = []
    issues: list[Issue] = []
    for index, start in enumerate(boundaries):
        stop = boundaries[index + 1] if index + 1 < len(boundaries) else end
        if stop <= start:
            continue
        raw = by_moment[start]
        duration = stop - start
        meter = Fraction(raw.numerator, raw.denominator)
        bars.append(
            Bar(raw.number, start, duration, raw.numerator, raw.denominator,
                partial=(index == len(boundaries) - 1 and duration != meter))
        )

    # Bar-number continuity is a hard grid issue.
    for previous, current in zip(bars, bars[1:], strict=False):
        if current.number != previous.number + 1:
            issues.append(Issue(
                "bar_number_gap", "error",
                f"bar {previous.number} is followed by bar {current.number}",
                bar=current.number,
            ))

    parts = [Part(part.staff, list(part.events)) for part in result.parts]

    # Ragged endings are surfaced, not treated as failures.
    if len(musical) > 1:
        values = set(musical.values())
        if len(values) > 1:
            names = ", ".join(f"{name}={length}" for name, length in musical.items())
            issues.append(Issue(
                "ragged_ending", "warning",
                f"music variables end at different moments: {names}",
            ))
    else:
        ends = {part.staff: part.end for part in parts if part.events}
        if len(set(ends.values())) > 1:
            names = ", ".join(f"{name}={length}" for name, length in ends.items())
            issues.append(Issue(
                "ragged_ending", "warning",
                f"parts end at different moments: {names}",
            ))

    for part in parts:
        if part.end > end:
            issues.append(Issue(
                "part_beyond_end", "error",
                f"{part.staff} extends past the scene end", part=part.staff,
            ))

    return Scene(
        source=result.source,
        bars=bars,
        parts=parts,
        marks=list(result.marks),
        lyrics=list(result.lyrics),
        lengths=result.lengths,
        issues=issues,
    )


def has_independent_timing(result: ProbeResult) -> bool:
    """Whether staves report different bar grids (per-staff Timing).

    For such scores the merged grid of :func:`build_scene` is only an
    approximation; use :func:`scene_for_staff` for a part's own bars.
    """
    grids = {
        tuple((bar.number, bar.moment, bar.numerator, bar.denominator)
              for bar in bars)
        for bars in result.staff_bars.values() if bars
    }
    return len(grids) > 1


def scene_for_staff(result: ProbeResult, staff: str, *,
                    voices: Iterable[str] | None = None) -> Scene:
    """A scene on one staff's own bar grid.

    Most scores synchronise every staff, so the merged bar list is right. A
    score may instead give each staff its own timing; then a part has to be
    read against that staff's bars and its own ending.
    """
    bars = result.staff_bars.get(staff)
    if not bars:
        return build_scene(result, voices=voices)

    # Keep the singer's own bars, but carry the part through to the end of the
    # whole score so every part has the same length and bar count. The tail
    # keeps the staff's last meter and fills regular bars.
    end = score_end(result)
    extended = list(bars)
    last = bars[-1]
    meter = Fraction(last.numerator, last.denominator)
    cursor = min(last.moment + meter, end)
    number = last.number + 1
    while cursor < end and meter > 0:
        duration = min(meter, end - cursor)
        extended.append(ProbeBar(number, cursor, last.numerator,
                                 last.denominator, last.staff))
        cursor += duration
        number += 1
    return build_scene(replace(result, bars=extended), end=end)


def bar_at(scene: Scene, moment: Fraction) -> Bar | None:
    for bar in reversed(scene.bars):
        if bar.start <= moment:
            return bar
    return None
