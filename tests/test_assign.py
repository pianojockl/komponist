from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.ops.assign import apply_assign, plan_assign_range
from komponist.core.probe import ProbeResult, run_probe

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign.ly"
COMMENT_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign_comment.ly"
TUPLET_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign_tuplet.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _notes(result: ProbeResult, staff: str) -> list:
    for part in result.parts:
        if part.staff == staff:
            return [event for event in part.events if event.kind == "note"]
    return []


def _signature(result: ProbeResult, staff: str, start, end) -> list[tuple]:
    return [
        (event.moment, event.duration, event.pitch)
        for event in _notes(result, staff)
        if start <= event.moment < end
    ]


def _probe_candidate(score: Path, text: str) -> ProbeResult:
    candidate = score.with_name(f".{score.stem}-candidate.ly")
    candidate.write_text(text, encoding="utf-8")
    try:
        return run_probe(candidate)
    finally:
        candidate.unlink(missing_ok=True)


def _range(result: ProbeResult, first: int, last: int):
    from komponist.core.model import build_scene

    bars = build_scene(result).bars
    return bars[first - 1].start, bars[last - 1].start + bars[last - 1].duration


def test_move_bars_moves_notes_and_lyrics(tmp_path: Path) -> None:
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 3,
    )
    assert plan.compile.ok
    assert "\\relative f'" in plan.updated
    assert "five six" in plan.updated

    backup = apply_assign(plan)
    assert backup is not None and backup.exists()

    result = run_probe(score)
    counts = {part.staff: len(part.notes) for part in result.parts}
    assert counts == {"Source": 5, "Target": 2}
    lengths = {
        part.staff: max(
            (event.moment + (event.duration or 0) for event in part.events),
            default=0,
        )
        for part in result.parts
    }
    assert lengths["Source"] == lengths["Target"] == 4

    start, end = _range(reference, 2, 3)
    assert _signature(result, "Target", start, end) == _signature(
        reference, "Source", start, end
    )

    text = score.read_text(encoding="utf-8")
    source_block = text.split("sourceLyrics = \\lyricmode {", 1)[1].split("}", 1)[0]
    target_block = text.split("targetLyrics = \\lyricmode {", 1)[1].split("}", 1)[0]
    assert "seven" in source_block
    assert "five" not in source_block
    assert "five six" in target_block


def test_move_keeps_pitches_and_octave(tmp_path: Path) -> None:
    """``\relative`` anchors must reproduce the original absolute pitches."""
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 3,
    )
    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 2, 3)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )


def test_comment_after_the_range_stays_in_the_source(tmp_path: Path) -> None:
    """A section comment must not be swallowed by the wrapped fragment."""
    score = tmp_path / "assign_comment.ly"
    shutil.copy(COMMENT_FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 3,
    )
    assert plan.compile.ok
    assert "% Section marker" in plan.updated
    assert any("comment" in warning for warning in plan.warnings)

    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 2, 3)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )


def test_tuplet_range_is_removed_and_replayed(tmp_path: Path) -> None:
    """Bars that begin inside a tuplet move as a complete tuplet."""
    score = tmp_path / "assign_tuplet.ly"
    shutil.copy(TUPLET_FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 3,
    )
    assert plan.compile.ok
    assert plan.updated.count("\\tuplet") == 1

    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 2, 3)
    moved = _signature(candidate, "Target", start, end)
    assert len(moved) == 24
    assert moved == _signature(reference, "Source", start, end)
    moved_block = [
        event for event in _notes(candidate, "Target") if start <= event.moment < end
    ]
    assert all(event.kind == "note" for event in moved_block)
    source_after = [
        event for event in _notes(candidate, "Source") if start <= event.moment < end
    ]
    assert source_after == []


def test_range_that_crosses_a_tuplet_end_is_split(tmp_path: Path) -> None:
    """A range that ends inside a tuplet closes it before the rests."""
    score = tmp_path / "assign_tuplet.ly"
    shutil.copy(TUPLET_FIXTURE, score)
    # Bars 3-4: bar 3 is the second half of the tuplet, bar 4 is plain music.
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        3, 4,
    )
    assert plan.compile.ok
    assert any("split" in warning for warning in plan.warnings)
    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 3, 4)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )


def test_plan_uses_the_working_text_without_writing(tmp_path: Path) -> None:
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    original = score.read_text(encoding="utf-8")
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 3, text=original,
    )
    assert plan.updated != original
    assert plan.candidate is not None
    assert score.read_text(encoding="utf-8") == original


REST_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign_rest.ly"
START_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign_start.ly"


def test_target_long_rest_is_split_around_the_move(tmp_path: Path) -> None:
    """A long R1 * N in the target is split, not crossed."""
    score = tmp_path / "assign_rest.ly"
    shutil.copy(REST_FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        2, 2,
    )
    assert plan.compile.ok
    assert any("split" in warning for warning in plan.warnings)
    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 2, 2)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )
    assert candidate.lengths["sourceVoice"] == reference.lengths["sourceVoice"]
    assert candidate.lengths["targetVoice"] == reference.lengths["targetVoice"]
    # The source continuation after the moved bar kept its eighth-note
    # duration context (the notes are written without explicit lengths).
    source_notes = [
        event for event in _notes(candidate, "Source")
        if end <= event.moment < end + 2
    ]
    assert source_notes
    assert all(event.duration == Fraction(1, 8) for event in source_notes)


def test_part_with_no_earlier_note_uses_the_relative_reference(tmp_path: Path) -> None:
    """A move at the start of a part anchors on its \\relative argument."""
    score = tmp_path / "assign_start.ly"
    shutil.copy(START_FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        1, 1,
    )
    assert plan.compile.ok
    assert "\\relative c''" in plan.updated
    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 1, 1)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )
    assert candidate.lengths["sourceVoice"] == reference.lengths["sourceVoice"]
    assert candidate.lengths["targetVoice"] == reference.lengths["targetVoice"]


DOTTED_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign_dotted.ly"


def test_dotted_rest_span_includes_its_dot(tmp_path: Path) -> None:
    """A span that ends on a dotted rest must take the dot with it."""
    score = tmp_path / "assign_dotted.ly"
    shutil.copy(DOTTED_FIXTURE, score)
    reference = run_probe(score)
    plan = plan_assign_range(
        score, "Source", "Target",
        "sourceVoice", "targetVoice",
        "sourceLyrics", "targetLyrics",
        1, 1,
    )
    assert plan.compile.ok
    candidate = _probe_candidate(score, plan.updated)
    start, end = _range(reference, 1, 1)
    assert _signature(candidate, "Target", start, end) == _signature(
        reference, "Source", start, end
    )
    assert candidate.lengths["sourceVoice"] == reference.lengths["sourceVoice"]
    assert candidate.lengths["targetVoice"] == reference.lengths["targetVoice"]
