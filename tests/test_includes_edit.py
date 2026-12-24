from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.compile import compile_text
from komponist.core.model import build_scene
from komponist.core.multifile import probe_with_updates
from komponist.core.ops.assign import plan_assign_range
from komponist.core.ops.delete import plan_delete_bars
from komponist.core.ops.duplicate import plan_duplicate_bars
from komponist.core.ops.insert import plan_insert_bars
from komponist.core.ops.meter import plan_change_meter
from komponist.core.ops.rename import DisplayChange, plan_rename
from komponist.core.probe import run_probe
from komponist.core.scene import analyse_scene
from komponist.core.source import SourceError

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
MAIN = FIXTURES / "include_voice_main.ly"
INCLUDE = FIXTURES / "include_voice.ily"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _copy_include_score(tmp_path: Path) -> tuple[Path, Path]:
    main = tmp_path / "main.ly"
    include = tmp_path / "include_voice.ily"
    main.write_text(MAIN.read_text(encoding="utf-8"), encoding="utf-8")
    include.write_text(INCLUDE.read_text(encoding="utf-8"), encoding="utf-8")
    return main, include


def test_operations_patch_included_voice_and_lyrics(tmp_path: Path) -> None:
    main, include = _copy_include_score(tmp_path)
    main_original = main.read_text(encoding="utf-8")
    plans = [
        ("delete", plan_delete_bars(main, 2, 2), "g2 a"),
        ("insert", plan_insert_bars(main, 1, count=1), "R1"),
        ("duplicate", plan_duplicate_bars(main, 1, 1, 2), "c4 d e f"),
        ("meter", plan_change_meter(main, 1, 2, 2, 2), "\\time 2/2"),
    ]
    seen: set[str] = set()
    for label, plan, expected in plans:
        assert plan.compile.ok, label
        updates = plan.file_updates
        assert include.resolve() in updates, label
        if label == "delete":
            assert expected not in updates[include.resolve()], label
        else:
            assert expected in updates[include.resolve()], label
        # Preview never writes anything.
        assert include.read_text(encoding="utf-8") == INCLUDE.read_text(
            encoding="utf-8"), label
        assert label not in seen
        seen.add(label)
    # Applying the insert writes the include (and leaves the main untouched).
    insert_plan = plans[1][1]
    backup = insert_plan.apply()
    assert backup is not None and backup.exists()
    assert main.read_text(encoding="utf-8") == main_original
    assert "R1" in include.read_text(encoding="utf-8")
    probe = run_probe(main)
    assert probe.lengths["betaVoice"] == Fraction(3)
    assert compile_text(main, main_original).ok


def test_rename_updates_included_identifiers_and_main_display_name(
    tmp_path: Path,
) -> None:
    main, include = _copy_include_score(tmp_path)
    plan = plan_rename(
        main, [("betaVoice", "newVoice")],
        [DisplayChange("instrumentName", "Beta", "NewBeta")])
    assert plan.compile.ok
    assert plan.changed
    assert include.resolve() in plan.file_updates
    assert main.resolve() in plan.file_updates
    assert "newVoice" in plan.file_updates[include.resolve()]
    assert "\\betaVoice" not in plan.file_updates[include.resolve()]
    assert "NewBeta" in plan.file_updates[main.resolve()]
    plan.apply()
    assert "newVoice" in include.read_text(encoding="utf-8")
    assert "NewBeta" in main.read_text(encoding="utf-8")
    assert run_probe(main).lengths["newVoice"] == Fraction(2)


def test_assign_between_voices_living_in_an_include(tmp_path: Path) -> None:
    main = tmp_path / "main.ly"
    include = tmp_path / "voices.ily"
    include.write_text(
        '\\version "2.26.0"\n'
        'alphaVoice = \\relative c\'\' { \\time 4/4 c4 d e f | g a b c | }\n'
        'alphaLyrics = \\lyricmode { one two three four five six seven eight }\n'
        "betaVoice = \\relative c' { \\time 4/4 R1 | R1 | }\n"
        'betaLyrics = \\lyricmode { }\n'
        'alphaPart = << \\new Staff \\with { instrumentName = "Alpha" } '
        '{ \\alphaVoice } \\addlyrics { \\alphaLyrics } >>\n'
        'betaPart = << \\new Staff \\with { instrumentName = "Beta" } '
        '{ \\betaVoice } \\addlyrics { \\betaLyrics } >>\n',
        encoding="utf-8")
    main.write_text(
        '\\version "2.26.0"\n\\include "voices.ily"\n'
        '\\score { << \\alphaPart \\betaPart >> \\layout { } }\n',
        encoding="utf-8")
    plan = plan_assign_range(
        main, "Alpha", "Beta", "alphaVoice", "betaVoice",
        "alphaLyrics", "betaLyrics", 1, 1)
    assert plan.compile.ok
    assert include.resolve() in plan.file_updates
    assert main.resolve() not in plan.file_updates
    plan.apply()
    result = run_probe(main)
    alpha = next(part for part in result.parts if part.staff == "Alpha")
    beta = next(part for part in result.parts if part.staff == "Beta")
    assert all(event.moment >= Fraction(1) for event in alpha.notes
               if event.moment < Fraction(2))
    assert any(event.moment == 0 for event in beta.notes)
    scene = build_scene(result)
    assert len(scene.bars) == 2


def test_apply_refuses_if_include_changed_after_preview(tmp_path: Path) -> None:
    main, include = _copy_include_score(tmp_path)
    plan = plan_delete_bars(main, 2, 2)
    include.write_text(include.read_text(encoding="utf-8") + "% edited\n",
                       encoding="utf-8")
    with pytest.raises(SourceError, match="changed after the preview"):
        plan.apply()


def test_in_memory_overlay_preview_reads_updated_include_without_writing(
    tmp_path: Path,
) -> None:
    main, include = _copy_include_score(tmp_path)
    plan = plan_delete_bars(main, 2, 2)
    updates = plan.file_updates
    assert include.resolve() in updates
    original_include = include.read_text(encoding="utf-8")
    candidate = probe_with_updates(main, main.read_text(encoding="utf-8"),
                                   updates)
    scene = analyse_scene(
        main, text=main.read_text(encoding="utf-8"), result=candidate,
        file_texts=updates)
    assert len(scene.bars) == 1
    # The preview uses the staged include text while the disk file is untouched.
    assert include.read_text(encoding="utf-8") == original_include
    beta = scene.by_name["Beta"]
    assert beta.blocks
    for event in beta.part.events:
        unit = scene.workspace.unit_for(event.file)
        assert unit is not None
        assert unit.text == updates[include.resolve()]
