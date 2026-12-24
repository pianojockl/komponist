from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.probe import probe_text, run_probe

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "rename.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


@pytest.fixture(scope="module")
def result():
    return run_probe(FIXTURE)


def test_bar_grid_and_lengths(result) -> None:
    assert result.total_bars == 2
    assert result.bars[0].number == 1
    assert result.bars[0].numerator == 4
    assert result.bars[0].denominator == 4
    assert result.lengths["oldVoice"] == Fraction(2)


def test_parts_and_exact_note_times(result) -> None:
    assert [p.staff for p in result.parts] == ["Old"]
    part = result.parts[0]
    assert [e.moment for e in part.notes] == [
        Fraction(0), Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(1)
    ]
    assert part.notes[0].duration == Fraction(1, 4)
    assert part.notes[0].pitch == 60
    assert part.notes[0].line == 15


def test_lyrics_are_engraved_with_exact_moments(result) -> None:
    assert [lyric.text for lyric in result.lyrics] == [
        "one", "two", "three", "four", "five"
    ]
    assert result.lyrics[0].moment == Fraction(0)
    assert result.lyrics[-1].moment == Fraction(1)
    assert result.marks == []


def test_probe_text_reads_unsaved_text() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    on_disk = run_probe(FIXTURE)
    unsaved = probe_text(FIXTURE, text)
    assert unsaved.source == FIXTURE.resolve()
    assert unsaved.total_bars == on_disk.total_bars
    assert [p.staff for p in unsaved.parts] == [p.staff for p in on_disk.parts]
    assert [e.line for e in unsaved.parts[0].events] == [
        e.line for e in on_disk.parts[0].events
    ]
