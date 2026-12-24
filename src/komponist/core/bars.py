"""Bar grid, meter map, and rest spelling — the one implementation.

Everything that turns a span of musical time into LilyPond text lives here:
whole-bar rests (``R1``, ``R2.``, ``R1*5/4``), plain rests (``r4 r8``),
spacers (``s2.``), and spans that cross bar lines and meter changes. The
operations (assign, insert, normalize, export) use these functions, so a fix
to rest spelling lands everywhere at once.

All times are exact :class:`fractions.Fraction` whole notes.
"""
from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

from .model import Bar

__all__ = [
    "bar_at",
    "bar_index_at",
    "bars_covered",
    "extend_grid",
    "meter_at",
    "meter_command",
    "notated_value",
    "rest_for_bar",
    "rest_sequence",
    "span_rests",
]

_NOTE_BASE = (
    (Fraction(1), "1"),
    (Fraction(1, 2), "2"),
    (Fraction(1, 4), "4"),
    (Fraction(1, 8), "8"),
    (Fraction(1, 16), "16"),
    (Fraction(1, 32), "32"),
    (Fraction(1, 64), "64"),
)
_DOT_FACTORS = ((0, Fraction(1)), (1, Fraction(3, 2)), (2, Fraction(7, 4)))
# Largest notated value first; dotted values beat a string of smaller ones.
_NOTE_VALUES = tuple(sorted(
    ((base * factor, f"{name}{'.' * dots}")
     for base, name in _NOTE_BASE
     for dots, factor in _DOT_FACTORS
     if base * factor <= 2),
    key=lambda item: (item[0], len(item[1])), reverse=True))


def notated_value(duration: Fraction) -> str | None:
    """``4``, ``2.``, ``1..`` … or None when no single note value fits."""
    for base, name in _NOTE_BASE:
        for dots, factor in _DOT_FACTORS:
            if base * factor == duration:
                return f"{name}{'.' * dots}"
    return None


def rest_sequence(duration: Fraction, symbol: str = "r") -> str:
    """Rests (or spacers, ``symbol="s"``) summing to *duration*.

    Uses a single (dotted) note value when one fits, otherwise the largest
    values first. Exotic lengths (tuplet remainders) end in an exact
    ``r1*n/d`` so the total is always exact.
    """
    if duration <= 0:
        return ""
    value = notated_value(duration)
    if value is not None:
        return symbol + value
    remaining = duration
    pieces: list[str] = []
    while remaining > 0:
        for note_value, name in _NOTE_VALUES:
            if note_value <= remaining:
                pieces.append(symbol + name)
                remaining -= note_value
                break
        else:
            pieces.append(f"{symbol}1*{remaining.numerator}/{remaining.denominator}")
            break
    return " ".join(pieces)


def rest_for_bar(bar: Bar, symbol: str = "R") -> str:
    """A rest filling exactly one bar.

    ``R`` (default) gives a whole-measure rest whose value equals the bar's
    length (``R1``, ``R2``, ``R2.``, ``R4.``; irregular bars ``R1*5/4``).
    ``s`` gives the matching spacer; ``r`` plain rests. A partial bar (whose
    duration differs from its meter) never gets a multi-measure rest.
    """
    if symbol not in ("R", "s"):
        return rest_sequence(bar.duration, symbol)
    meter = Fraction(bar.numerator, bar.denominator)
    if bar.duration != meter:
        return rest_sequence(bar.duration, "s" if symbol == "s" else "r")
    value = notated_value(bar.duration)
    text = ("R" + value if value is not None
            else f"R1*{bar.duration.numerator}/{bar.duration.denominator}")
    return "s" + text[1:] if symbol == "s" else text


def meter_command(bar: Bar) -> str:
    return f"\\time {bar.numerator}/{bar.denominator}"


def span_rests(
    bars: Sequence[Bar],
    start: Fraction,
    end: Fraction,
    *,
    symbol: str = "R",
    meters: str = "changes",
) -> str:
    """Rest text covering ``[start, end)`` on the bar grid *bars*.

    Complete bars get :func:`rest_for_bar` with *symbol* (``R``, ``r`` or
    ``s``); partial segments get plain rests, or spacers when *symbol* is
    ``s``. Time beyond the last bar is filled with plain rests/spacers.

    *meters* controls ``\\time`` commands:

    - ``"none"``: never emit them;
    - ``"changes"``: before a segment whose meter differs from the previous
      one, but only where the segment starts on a bar line (a mid-bar meter
      change is a LilyPond warning). Used for generated parts;
    - ``"changes-anywhere"``: like ``changes``, also mid-bar. Used where the
      rests replace a region whose meter must be restated (normalize);
    - ``"every"``: before every segment. Used by the assign operation, whose
      rest block must not drift when a meter changes inside the range.
    """
    if meters not in ("none", "changes", "changes-anywhere", "every"):
        raise ValueError(f"unknown meters mode {meters!r}")
    partial_symbol = "s" if symbol == "s" else "r"
    pieces: list[str] = []
    previous: tuple[int, int] | None = None
    for bar in bars:
        segment_start = max(start, bar.start)
        segment_end = min(end, bar.start + bar.duration)
        if segment_end <= segment_start:
            continue
        meter = (bar.numerator, bar.denominator)
        if meters == "every" or (
                meters != "none" and meter != previous
                and (meters == "changes-anywhere" or segment_start == bar.start)):
            pieces.append(meter_command(bar))
            previous = meter
        duration = segment_end - segment_start
        if duration == bar.duration:
            pieces.append(rest_for_bar(bar, symbol))
        else:
            pieces.append(rest_sequence(duration, partial_symbol))
    grid_end = bars[-1].start + bars[-1].duration if bars else Fraction(0)
    if end > grid_end:
        pieces.append(rest_sequence(end - max(start, grid_end), partial_symbol))
    return " ".join(piece for piece in pieces if piece)


def bar_index_at(bars: Sequence[Bar], moment: Fraction) -> int | None:
    """Index of the bar containing *moment* (the last bar starting at or
    before it), or None before the first bar."""
    found = None
    for index, bar in enumerate(bars):
        if bar.start <= moment:
            found = index
        else:
            break
    return found


def bar_at(bars: Sequence[Bar], moment: Fraction) -> Bar | None:
    """The bar containing *moment*, or None before the first bar."""
    index = bar_index_at(bars, moment)
    return bars[index] if index is not None else None


def meter_at(bars: Sequence[Bar], moment: Fraction) -> tuple[int, int] | None:
    """The meter of the bar strictly containing *moment*."""
    for bar in bars:
        if bar.start <= moment < bar.start + bar.duration:
            return (bar.numerator, bar.denominator)
    return None


def bars_covered(bars: Sequence[Bar], length: Fraction) -> int:
    """How many bars a row of *length* whole notes occupies.

    Beyond the grid, the last bar's duration is repeated.
    """
    if length <= 0 or not bars:
        return 0
    covered = 0
    for bar in bars:
        covered += 1
        if bar.start + bar.duration >= length:
            return covered
    last = bars[-1]
    unit = last.duration
    remaining = length - (last.start + last.duration)
    if unit and remaining > 0:
        covered += int(-(-remaining // unit))
    return covered


def extend_grid(bars: Sequence[Bar], needed: int) -> list[Bar]:
    """The grid extended with the last meter until *needed* bars exist."""
    if len(bars) >= needed or not bars:
        return list(bars)
    extended = list(bars)
    while len(extended) < needed:
        previous = extended[-1]
        extended.append(Bar(
            previous.number + 1,
            previous.start + previous.duration,
            previous.duration,
            previous.numerator,
            previous.denominator,
        ))
    return extended
