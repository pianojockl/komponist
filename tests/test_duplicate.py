from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene, discover_voices
from komponist.core.ops.duplicate import plan_duplicate_bars
from komponist.core.probe import probe_text
from komponist.core.source import SourceError

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
DELETE = FIXTURES / "delete.ly"
EXPORT = FIXTURES / "export.ly"
SHEET = FIXTURES / "sheet.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _probe(path: Path, text: str):
    result = probe_text(path, text)
    return result, build_scene(result, voices=discover_voices(text) or None)


def test_duplicate_bars_copies_all_voices_and_lyrics_at_end() -> None:
    text = DELETE.read_text(encoding="utf-8")
    before, _ = _probe(DELETE, text)
    plan = plan_duplicate_bars(DELETE, 2, 3, 5, text=text)
    assert plan.compile.ok
    assert plan.count == 2
    assert plan.copied_duration == Fraction(2)
    after, scene = _probe(DELETE, plan.updated)
    assert len(scene.bars) == 7
    assert [(b.numerator, b.denominator) for b in scene.bars] == [(4, 4)] * 7
    assert after.lengths["alphaVoice"] == before.lengths["alphaVoice"] + 2
    assert after.lengths["betaVoice"] == before.lengths["betaVoice"] + 2
    assert [(m.label, m.moment) for m in after.marks] == [
        (m.label, m.moment) for m in before.marks]
    alpha_lyrics = [lyric.text for lyric in after.lyrics]
    assert alpha_lyrics[:17] == [lyric.text for lyric in before.lyrics]
    assert len(alpha_lyrics) == 17 + 8
    assert alpha_lyrics[-8:] == [
        "five", "six", "seven", "eight",
        "nine", "ten", "eleven", "twelve"]
    assert DELETE.read_text(encoding="utf-8") == text


def test_duplicate_bars_copies_piano_hands_chords_and_aligns_lyrics() -> None:
    text = SHEET.read_text(encoding="utf-8")
    before, before_scene = _probe(SHEET, text)
    plan = plan_duplicate_bars(SHEET, 1, 2, 4, text=text)
    assert plan.compile.ok
    after, scene = _probe(SHEET, plan.updated)
    assert len(scene.bars) == len(before_scene.bars) + 2
    assert set(plan.changed_variables) >= {"alphaVoice", "right", "left"}
    # Both piano hands are duplicated with the original sounding octaves.
    piano_before = next(part for part in before.parts if part.staff == "Piano")
    piano_after = next(part for part in after.parts if part.staff == "Piano")
    copied = [note for note in piano_after.notes if note.moment >= Fraction(4)]
    source_notes = [note for note in piano_before.notes
                    if note.moment < Fraction(2)]
    assert copied
    assert sorted((note.pitch, note.duration) for note in copied) == sorted(
        (note.pitch, note.duration) for note in source_notes)
    assert min(note.pitch or 0 for note in copied) <= 48
    # Copied alpha lyrics align with the copied notes after the original
    # bar-4 note (the placeholder keeps "one" out of that bar).
    copied_lyrics = [lyric for lyric in after.lyrics if lyric.moment >= 4]
    assert [(lyric.text, lyric.moment) for lyric in copied_lyrics] == [
        (name, Fraction(4) + Fraction(index, 4))
        for index, name in enumerate(
            ["one", "two", "three", "four",
             "five", "six", "seven", "eight"])
        for _part in range(2)
    ]


def test_duplicate_bars_shifts_marks_and_reanchors_after_overlapping_source() -> None:
    text = DELETE.read_text(encoding="utf-8")
    plan = plan_duplicate_bars(DELETE, 2, 3, 1, text=text)
    assert plan.compile.ok
    after, scene = _probe(DELETE, plan.updated)
    assert len(scene.bars) == 7
    # Original marks after the insertion point moved two bars later; the
    # copied bars do not duplicate rehearsal marks.
    assert [(m.label, m.moment) for m in after.marks] == [
        ("A", Fraction(0)), ("B", Fraction(4)), ("C", Fraction(5))]
    assert any("split a rest" in warning for warning in plan.warnings)


def test_duplicate_bars_refuses_multi_meter_and_bad_indexes() -> None:
    export_text = EXPORT.read_text(encoding="utf-8")
    with pytest.raises(SourceError, match="more than one time signature"):
        plan_duplicate_bars(EXPORT, 3, 4, 1, text=export_text)
    delete_text = DELETE.read_text(encoding="utf-8")
    with pytest.raises(SourceError, match="outside the scene"):
        plan_duplicate_bars(DELETE, 1, 99, 1, text=delete_text)
    with pytest.raises(SourceError, match="outside the scene"):
        plan_duplicate_bars(DELETE, 1, 2, 99, text=delete_text)


def test_cli_duplicate_bars_preview_and_apply(tmp_path: Path, capsys) -> None:
    from komponist.cli import main

    score = tmp_path / "duplicate.ly"
    score.write_text(DELETE.read_text(encoding="utf-8"), encoding="utf-8")
    original = score.read_text(encoding="utf-8")
    assert main(["--no-log", "duplicate-bars", str(score),
                 "--from-first", "2", "--from-last", "3", "--after", "5"]) == 0
    assert score.read_text(encoding="utf-8") == original
    assert "--" in capsys.readouterr().out
    assert main(["--no-log", "duplicate-bars", str(score),
                 "--from-first", "2", "--from-last", "3", "--after", "5",
                 "--apply"]) == 0
    assert score.read_text(encoding="utf-8") != original
    assert list((tmp_path / ".komponist" / "backups").glob("*-duplicate.ly"))
