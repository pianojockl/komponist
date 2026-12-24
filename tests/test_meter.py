from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene, discover_voices
from komponist.core.ops.meter import plan_change_meter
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


def _probe(path: Path, text: str):
    result = probe_text(path, text)
    return result, build_scene(result, voices=discover_voices(text) or None)


def test_change_meter_at_start_and_restore_following_meter() -> None:
    text = SHEET.read_text(encoding="utf-8")
    before, before_scene = _probe(SHEET, text)
    plan = plan_change_meter(SHEET, 1, 2, 2, 2, text=text)
    assert plan.compile.ok
    assert (plan.old_numerator, plan.old_denominator) == (4, 4)
    after, scene = _probe(SHEET, plan.updated)
    assert [(b.numerator, b.denominator) for b in scene.bars] == [
        (2, 2), (2, 2), (4, 4), (4, 4)]
    assert [(b.start, b.duration) for b in scene.bars] == [
        (b.start, b.duration) for b in before_scene.bars]
    for field in ("notes", "lyrics", "marks"):
        if field == "notes":
            a = sorted((p.staff, e.moment, e.duration, e.pitch)
                       for p in before.parts for e in p.notes)
            b = sorted((p.staff, e.moment, e.duration, e.pitch)
                       for p in after.parts for e in p.notes)
        elif field == "lyrics":
            a = sorted((lyric.text, lyric.moment) for lyric in before.lyrics)
            b = sorted((lyric.text, lyric.moment) for lyric in after.lyrics)
        else:
            a = sorted((mark.label, mark.moment) for mark in before.marks)
            b = sorted((mark.label, mark.moment) for mark in after.marks)
        assert a == b
    assert SHEET.read_text(encoding="utf-8") == text


def test_change_meter_inside_score_and_same_duration_compound_meter() -> None:
    text = DELETE.read_text(encoding="utf-8")
    plan = plan_change_meter(DELETE, 2, 3, 2, 2, text=text)
    assert plan.compile.ok
    _, scene = _probe(DELETE, plan.updated)
    assert [(b.numerator, b.denominator) for b in scene.bars] == [
        (4, 4), (2, 2), (2, 2), (4, 4), (4, 4)]
    export_text = EXPORT.read_text(encoding="utf-8")
    export_plan = plan_change_meter(EXPORT, 4, 5, 6, 8, text=export_text)
    assert export_plan.compile.ok
    _, export_scene = _probe(EXPORT, export_plan.updated)
    assert [(b.numerator, b.denominator) for b in export_scene.bars] == [
        (4, 4), (4, 4), (4, 4), (6, 8), (6, 8), (3, 4)]
    assert export_plan.updated.count("\\time 6/8") >= 4


def test_change_meter_uses_a_voice_that_spans_the_range() -> None:
    text = SHIFT.read_text(encoding="utf-8")
    plan = plan_change_meter(SHIFT, 2, 3, 2, 2, text=text)
    assert plan.compile.ok
    _, scene = _probe(SHIFT, plan.updated)
    assert [(b.numerator, b.denominator) for b in scene.bars] == [
        (4, 4), (2, 2), (2, 2), (4, 4)]
    assert "alphaVoice" not in plan.changed_variables


def test_change_meter_rebars_when_range_duration_divides_evenly() -> None:
    text = DELETE.read_text(encoding="utf-8")
    before, before_scene = _probe(DELETE, text)
    plan = plan_change_meter(DELETE, 1, 3, 3, 4, text=text)
    assert plan.compile.ok
    after, scene = _probe(DELETE, plan.updated)
    # Three 4/4 bars (3 whole notes) become four 3/4 bars; the remaining two
    # original 4/4 bars keep their duration and shift one bar-number later.
    assert [(b.number, b.numerator, b.denominator)
            for b in scene.bars] == [
        (1, 3, 4), (2, 3, 4), (3, 3, 4), (4, 3, 4),
        (5, 4, 4), (6, 4, 4)]
    assert scene.bars[4].start == Fraction(3)
    assert scene.bars[5].start == Fraction(4)
    for field in ("notes", "lyrics", "marks"):
        if field == "notes":
            a = sorted((p.staff, e.moment, e.duration, e.pitch)
                       for p in before.parts for e in p.notes)
            b = sorted((p.staff, e.moment, e.duration, e.pitch)
                       for p in after.parts for e in p.notes)
        elif field == "lyrics":
            a = sorted((lyric.text, lyric.moment) for lyric in before.lyrics)
            b = sorted((lyric.text, lyric.moment) for lyric in after.lyrics)
        else:
            a = sorted((mark.label, mark.moment) for mark in before.marks)
            b = sorted((mark.label, mark.moment) for mark in after.marks)
        assert a == b
    assert after.lengths["betaVoice"] == before.lengths["betaVoice"]
    assert len(scene.bars) == len(before_scene.bars) - 3 + 4
    assert "\\time 4/4" in plan.updated


def test_change_meter_refuses_indivisible_length_and_bad_ranges() -> None:
    text = SHEET.read_text(encoding="utf-8")
    with pytest.raises(SourceError, match="cannot be divided into 3/4 bars"):
        plan_change_meter(SHEET, 1, 1, 3, 4, text=text)
    with pytest.raises(SourceError, match="already use 4/4"):
        plan_change_meter(SHEET, 1, 1, 4, 4, text=text)
    with pytest.raises(SourceError, match="outside the scene"):
        plan_change_meter(SHEET, 1, 99, 2, 2, text=text)
    export_text = EXPORT.read_text(encoding="utf-8")
    with pytest.raises(SourceError, match="more than one meter"):
        plan_change_meter(EXPORT, 3, 5, 2, 2, text=export_text)


def test_cli_change_meter_preview_and_apply(tmp_path: Path, capsys) -> None:
    from komponist.cli import main

    score = tmp_path / "meter.ly"
    score.write_text(SHEET.read_text(encoding="utf-8"), encoding="utf-8")
    original = score.read_text(encoding="utf-8")
    assert main(["--no-log", "change-meter", str(score),
                 "--first", "1", "--last", "2", "--time", "2/2"]) == 0
    assert score.read_text(encoding="utf-8") == original
    assert "--" in capsys.readouterr().out
    assert main(["--no-log", "change-meter", str(score),
                 "--first", "1", "--last", "2", "--time", "2/2",
                 "--apply"]) == 0
    assert score.read_text(encoding="utf-8") != original
    assert list((tmp_path / ".komponist" / "backups").glob("*-meter.ly"))
