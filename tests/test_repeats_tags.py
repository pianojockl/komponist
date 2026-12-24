from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.ops.delete import plan_delete_bars
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.probe import probe_text
from komponist.core.source import SourceError

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)

TAG_SCORE = '''\\version "2.26.0"
\\header { title = "Tags" }
global = { \\key c \\major \\time 4/4 }
alphaVoice = \\relative c'' { \\global \\tag #'a { c4 d e f } | \\tag #'b { g a b c } | c1 }
alphaPart = \\new Staff \\with { instrumentName = "Alpha" } { \\alphaVoice }
\\score { \\alphaPart \\layout { } }
'''

UNFOLD_SCORE = '''\\version "2.26.0"
\\header { title = "Unfold" }
global = { \\key c \\major \\time 4/4 }
alphaVoice = \\relative c'' { \\global \\repeat unfold 2 { c4 d e f } | g1 }
alphaLyrics = \\lyricmode { one two three four five six seven eight nine }
alphaPart = << \\new Staff \\with {
   instrumentName = "Alpha" }
{ \\alphaVoice } \\addlyrics { \\alphaLyrics } >>
\\score { << \\alphaPart >> \\layout { } }
'''

VOLTA_SCORE = '''\\version "2.26.0"
\\header { title = "Volta" }
global = { \\key c \\major \\time 4/4 }
alphaVoice = \\relative c'' { \\global \\repeat volta 2 { c4 d e f } | g1 }
alphaLyrics = \\lyricmode { one two three four five }
alphaPart = << \\new Staff \\with {
   instrumentName = "Alpha" }
{ \\alphaVoice } \\addlyrics { \\alphaLyrics } >>
\\score { << \\alphaPart >> \\layout { } }
'''


def _notes(path: Path, text: str) -> list[int]:
    result = probe_text(path, text)
    alpha = next(part for part in result.parts if part.staff == "Alpha")
    return [event.pitch or 0 for event in alpha.notes]


def test_export_tag_selection_keeps_or_removes_tagged_music(tmp_path: Path) -> None:
    score = tmp_path / "tags.ly"
    score.write_text(TAG_SCORE, encoding="utf-8")
    keep = plan_export(
        score, ExportSpec(vocal=("Alpha",), piano=False, keep_tags=("a",)))
    assert keep.compile.ok
    assert "\\keepWithTag #'a" in keep.text
    keep_out = tmp_path / "keep.ly"
    keep_out.write_text(keep.text, encoding="utf-8")
    assert _notes(keep_out, keep.text) == [72, 74, 76, 77, 84]

    remove = plan_export(
        score, ExportSpec(vocal=("Alpha",), piano=False, remove_tags=("a",)))
    assert remove.compile.ok
    assert "\\removeWithTag #'a" in remove.text
    remove_out = tmp_path / "remove.ly"
    remove_out.write_text(remove.text, encoding="utf-8")
    assert _notes(remove_out, remove.text) == [79, 81, 83, 84, 84]

    with pytest.raises(SourceError, match="invalid tag name"):
        plan_export(score, ExportSpec(vocal=("Alpha",), keep_tags=("bad tag",)))


def test_export_repeat_unfold_keeps_the_whole_repeat(tmp_path: Path) -> None:
    score = tmp_path / "unfold.ly"
    score.write_text(UNFOLD_SCORE, encoding="utf-8")
    plan = plan_export(score, ExportSpec(vocal=("Alpha",), piano=False))
    assert plan.compile.ok
    assert "\\repeat unfold 2" in plan.text
    assert "one two three four five six seven eight nine" in plan.text
    out = tmp_path / "unfold-out.ly"
    out.write_text(plan.text, encoding="utf-8")
    assert _notes(out, plan.text) == [72, 74, 76, 77, 72, 74, 76, 77, 79]
    with pytest.raises(SourceError, match="repeat-unfold.*crosses"):
        plan_delete_bars(score, 1, 1)


def test_export_refuses_slicing_a_volta_repeat(tmp_path: Path) -> None:
    score = tmp_path / "volta.ly"
    score.write_text(VOLTA_SCORE, encoding="utf-8")
    with pytest.raises(SourceError, match="repeat-volta.*crosses"):
        plan_export(score, ExportSpec(vocal=("Alpha",), piano=False))
