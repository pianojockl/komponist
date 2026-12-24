from __future__ import annotations

from fractions import Fraction

from komponist.core.model import Bar
from komponist.core.ops.assign import _rest_for_bar, _rest_sequence
from komponist.core.ops.export import _spacer


def _bar(number: int, start: int, numerator: int, denominator: int) -> Bar:
    duration = Fraction(numerator, denominator)
    return Bar(number, Fraction(start), duration, numerator, denominator)


def test_rests_use_note_values() -> None:
    assert _rest_sequence(Fraction(1, 4)) == "r4"
    assert _rest_sequence(Fraction(1, 2)) == "r2"
    assert _rest_sequence(Fraction(3, 4)) == "r2."
    assert _rest_sequence(Fraction(3, 8)) == "r4."
    assert _rest_sequence(Fraction(5, 4)) == "r1 r4"
    assert _spacer(Fraction(1, 4)) == "s4"


def test_full_bar_rests_match_the_meter() -> None:
    assert _rest_for_bar(_bar(1, 0, 4, 4)) == "R1"
    assert _rest_for_bar(_bar(1, 0, 2, 4)) == "R2"
    assert _rest_for_bar(_bar(1, 0, 3, 4)) == "R2."
    assert _rest_for_bar(_bar(1, 0, 3, 8)) == "R4."
    assert _rest_for_bar(_bar(1, 0, 12, 8)) == "R1."
    assert _rest_for_bar(_bar(1, 0, 6, 8)) == "R2."
    # Irregular bars keep the exact `*` fraction.
    assert _rest_for_bar(_bar(1, 0, 5, 4)) == "R1*5/4"


def test_partial_bars_use_plain_rests() -> None:
    partial = Bar(9, Fraction(8), Fraction(1, 4), 4, 4, partial=True)
    assert _rest_for_bar(partial) == "r4"
