from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.model import build_scene, discover_voices
from komponist.core.ops.add_part import plan_add_part
from komponist.core.probe import probe_text
from komponist.core.project import assign_role, load_project
from komponist.core.source import SourceError
from komponist.core.workspace import load_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
SHEET = FIXTURES / "sheet.ly"
DELETE = FIXTURES / "delete.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _probe(path: Path, text: str):
    result = probe_text(path, text)
    return result, build_scene(result, voices=discover_voices(text) or None)


def test_add_part_creates_a_full_length_silent_staff() -> None:
    text = SHEET.read_text(encoding="utf-8")
    before, before_scene = _probe(SHEET, text)
    plan = plan_add_part(SHEET, "Flute", text=text)
    assert plan.compile.ok
    assert plan.part_name == "flutePart"
    assert plan.voice_name == "fluteVoice"
    assert plan.clef == "treble"
    assert plan.short_name == "Fl."
    after, scene = _probe(SHEET, plan.updated)
    assert [(b.number, b.start, b.duration, b.numerator, b.denominator)
            for b in scene.bars] == [
        (b.number, b.start, b.duration, b.numerator, b.denominator)
        for b in before_scene.bars]
    assert len(after.parts) == len(before.parts) + 1
    flute = next(part for part in after.parts if part.staff == "Flute")
    assert flute.notes == []
    assert after.lengths["fluteVoice"] == before_scene.end
    assert "\\clef treble \\fluteVoice" in plan.updated
    assert "instrumentName = \"Flute\"" in plan.updated
    # Existing music, marks and lyrics are untouched.
    assert [(p.staff, e.moment, e.duration, e.pitch)
            for p in before.parts for e in p.notes] == [
        (p.staff, e.moment, e.duration, e.pitch)
        for p in after.parts if p.staff != "Flute" for e in p.notes]
    assert [(lyric.text, lyric.moment) for lyric in before.lyrics] == [
        (lyric.text, lyric.moment) for lyric in after.lyrics]
    assert [(m.label, m.moment) for m in before.marks] == [
        (m.label, m.moment) for m in after.marks]
    assert SHEET.read_text(encoding="utf-8") == text


def test_add_part_can_be_ordered_after_a_named_part_and_use_template() -> None:
    text = SHEET.read_text(encoding="utf-8")
    plan = plan_add_part(
        SHEET, "Bassoon", after_part="Alpha", with_lyrics=True, text=text)
    assert plan.compile.ok
    assert plan.clef == "bass"
    assert plan.short_name == "Bsn."
    assert "bassoonLyrics = \\lyricmode { }" in plan.updated
    layout = load_workspace(SHEET, plan.updated).layout
    by_part = layout.by_part()
    order = [by_part[entry.part].display for entry in layout.entries]
    assert order.index("Bassoon") == order.index("Alpha") + 1


def test_add_part_refuses_duplicates_and_unknown_anchor() -> None:
    text = SHEET.read_text(encoding="utf-8")
    with pytest.raises(SourceError, match="already exists"):
        plan_add_part(SHEET, "Alpha", text=text)
    with pytest.raises(SourceError, match="was not found"):
        plan_add_part(SHEET, "Flute", after_part="Nope", text=text)


def test_project_cast_roundtrip(tmp_path: Path) -> None:
    score = tmp_path / "scene.ly"
    score.write_text("dummy", encoding="utf-8")
    assign_role(score, "Flute", "Bird", voice_type="soprano", color="#123456")
    assign_role(score, "Horn", "Hunter")
    project = load_project(score)
    member = project.member_for("Flute")
    assert member is not None
    assert member.role == "Bird"
    assert member.voice_type == "soprano"
    assert project.member_for("Horn").role == "Hunter"
    path = tmp_path / ".komponist" / "project.json"
    assert path.exists()
    assert (score.parent / ".komponist").is_dir()


def test_cli_add_part_apply_records_cast_role(tmp_path: Path, capsys) -> None:
    from komponist.cli import main

    score = tmp_path / "sheet.ly"
    score.write_text(SHEET.read_text(encoding="utf-8"), encoding="utf-8")
    original = score.read_text(encoding="utf-8")
    assert main(["--no-log", "add-part", str(score), "--name", "Flute",
                 "--after", "Alpha", "--role", "Bird"]) == 0
    assert score.read_text(encoding="utf-8") == original
    assert list((tmp_path / ".komponist").glob("*")) == []
    assert main(["--no-log", "add-part", str(score), "--name", "Flute",
                 "--after", "Alpha", "--role", "Bird", "--apply"]) == 0
    assert "flutePart" in score.read_text(encoding="utf-8")
    project = load_project(score)
    assert project.member_for("Flute").role == "Bird"
    assert list((tmp_path / ".komponist" / "backups").glob("*-sheet.ly"))
    assert "Applied" in capsys.readouterr().out
