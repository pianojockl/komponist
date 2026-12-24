from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene, discover_voices
from komponist.core.ops.delete import plan_delete_bars
from komponist.core.probe import probe_text
from komponist.core.source import SourceError

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
DELETE = FIXTURES / "delete.ly"
EXPORT = FIXTURES / "export.ly"
SHEET = FIXTURES / "sheet.ly"
SHIFT = FIXTURES / "shift.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _scene(path: Path, text: str):
    result = probe_text(path, text)
    return result, build_scene(result, voices=discover_voices(text) or None)


def test_delete_bars_shifts_notes_lyrics_and_marks_and_splits_long_rest() -> None:
    text = DELETE.read_text(encoding="utf-8")
    before, _ = _scene(DELETE, text)
    plan = plan_delete_bars(DELETE, 2, 3, text=text)
    assert plan.compile.ok
    assert plan.deleted_duration == Fraction(2)
    assert set(plan.changed_variables) >= {"structure", "alphaVoice", "betaVoice"}
    assert any("shortened a rest" in warning for warning in plan.warnings)
    after, scene = _scene(DELETE, plan.updated)
    assert len(scene.bars) == 3
    assert [(b.numerator, b.denominator) for b in scene.bars] == [(4, 4)] * 3
    # Bars 1, 4 and 5 remain; bar 2's mark B is deleted, mark C moves into bar 2.
    assert [(m.label, m.moment) for m in after.marks] == [
        ("A", Fraction(0)), ("C", Fraction(1))]
    alpha = next(part for part in after.parts if part.staff == "Alpha")
    assert [note.moment for note in alpha.notes] == sorted(
        note.moment for note in alpha.notes)
    assert max(note.moment for note in alpha.notes) < Fraction(3)
    assert [lyric.text for lyric in after.lyrics] == [
        "one", "two", "three", "four",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen"]
    assert [lyric.moment for lyric in after.lyrics][-5:] == [
        Fraction(1), Fraction(1, 4) + 1, Fraction(1, 2) + 1,
        Fraction(3, 4) + 1, Fraction(2)]
    beta_length = after.lengths["betaVoice"]
    assert beta_length == Fraction(3)
    assert plan.candidate is not None
    assert plan.updated != text
    assert DELETE.read_text(encoding="utf-8") == text


def test_delete_bars_restores_meter_after_deleted_meter_change() -> None:
    text = EXPORT.read_text(encoding="utf-8")
    before_result, before_scene = _scene(EXPORT, text)
    plan = plan_delete_bars(EXPORT, 3, 4, text=text)
    assert plan.compile.ok
    after_result, scene = _scene(EXPORT, plan.updated)
    assert len(scene.bars) == len(before_scene.bars) - 2
    # Bars 5-6 were 3/4 and the 3/4 command lived inside the deleted range.
    assert [(b.numerator, b.denominator) for b in scene.bars] == [
        (4, 4), (4, 4), (3, 4), (3, 4)]
    assert '\\time 3/4' in plan.updated
    assert after_result.lengths["pianoRight"] == \
        before_result.lengths["pianoRight"] - Fraction(7, 4)


def test_delete_bars_keeps_chord_octaves_and_leading_or_trailing_range() -> None:
    text = SHEET.read_text(encoding="utf-8")
    plan = plan_delete_bars(SHEET, 2, 2, text=text)
    assert plan.compile.ok
    after, scene = _scene(SHEET, plan.updated)
    assert len(scene.bars) == 3
    # The piano's chords after the deleted bar keep their sounding octave.
    piano = next(part for part in after.parts if part.staff == "Piano")
    assert max(note.pitch or 0 for note in piano.notes) >= 79
    shift_text = SHIFT.read_text(encoding="utf-8")
    for first, last, expected_bars in ((1, 1, 3), (4, 4, 3)):
        local = plan_delete_bars(SHIFT, first, last, text=shift_text)
        assert local.compile.ok
        _, local_scene = _scene(SHIFT, local.updated)
        assert len(local_scene.bars) == expected_bars


def test_delete_bars_refuses_crossing_note_and_bad_range() -> None:
    crossing = (
        '\\version "2.26.0"\n'
        "melodyOne = \\relative c' { c2 c2. | c2 }\n"
        'spacer = { s1 | s1 }\n'
        'part = <<\\new Staff \\with { instrumentName = "V" } { \\melodyOne } '
        '\\new Staff { \\spacer }>>\n'
        '\\score { << \\part >> \\layout { } }\n'
    )
    with pytest.raises(SourceError, match="crosses the deletion"):
        plan_delete_bars(DELETE, 2, 2, text=crossing)
    with pytest.raises(SourceError, match="outside the scene"):
        plan_delete_bars(DELETE, 1, 99, text=DELETE.read_text(encoding="utf-8"))
    with pytest.raises(SourceError, match="outside the scene"):
        plan_delete_bars(DELETE, 0, 1, text=DELETE.read_text(encoding="utf-8"))


def test_cli_delete_bars_preview_and_apply(tmp_path: Path, capsys) -> None:
    from komponist.cli import main

    score = tmp_path / "delete.ly"
    score.write_text(DELETE.read_text(encoding="utf-8"), encoding="utf-8")
    original = score.read_text(encoding="utf-8")
    assert main(["--no-log", "delete-bars", str(score),
                 "--first", "2", "--last", "3"]) == 0
    assert score.read_text(encoding="utf-8") == original
    assert "--" in capsys.readouterr().out
    assert main(["--no-log", "delete-bars", str(score),
                 "--first", "2", "--last", "3", "--apply"]) == 0
    assert score.read_text(encoding="utf-8") != original
    assert list((tmp_path / ".komponist" / "backups").glob("*-delete.ly"))
