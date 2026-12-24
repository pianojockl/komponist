from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.ops.rename import DisplayChange, apply_rename, plan_rename
from komponist.core.source import SourceError

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "rename.ly"


@pytest.fixture()
def score(tmp_path: Path) -> Path:
    path = tmp_path / "rename.ly"
    shutil.copy(FIXTURE, path)
    return path


def test_preview_renames_identifiers_and_display_names(score: Path) -> None:
    plan = plan_rename(
        score,
        [("oldVoice", "newVoice"), ("oldLyrics", "newLyrics")],
        [
            DisplayChange("instrumentName", "Old", "New"),
            DisplayChange("shortInstrumentName", "O", "N"),
        ],
    )
    assert "newVoice" in plan.updated
    assert "newLyrics" in plan.updated
    assert 'instrumentName = "New"' in plan.updated
    assert 'shortInstrumentName = "N"' in plan.updated
    assert "\\oldVoice" not in plan.updated
    assert "\\oldLyrics" not in plan.updated
    assert plan.compile.ok
    assert score.read_text(encoding="utf-8") == plan.source.text


def test_apply_is_atomic_and_makes_a_backup(score: Path) -> None:
    original = score.read_text(encoding="utf-8")
    plan = plan_rename(score, [("oldVoice", "newVoice")])
    backup = apply_rename(plan)
    assert backup is not None and backup.exists()
    assert backup.read_text(encoding="utf-8") == original
    updated = score.read_text(encoding="utf-8")
    assert "newVoice" in updated
    assert "oldVoice" not in updated
    assert ".komponist/backups" in str(backup)


def test_collision_is_refused(score: Path) -> None:
    score.write_text(
        score.read_text(encoding="utf-8") + "\nnewVoice = { c1 }\n",
        encoding="utf-8",
    )
    with pytest.raises(SourceError, match="already exists"):
        plan_rename(score, [("oldVoice", "newVoice")])


def test_invalid_identifier_is_refused(score: Path) -> None:
    with pytest.raises(SourceError, match="invalid LilyPond identifier"):
        plan_rename(score, [("oldVoice", "1bad")])


def test_missing_identifier_is_refused(score: Path) -> None:
    with pytest.raises(SourceError, match="was not found"):
        plan_rename(score, [("doesNotExist", "whatever")])


def test_nothing_to_change_is_refused(score: Path) -> None:
    with pytest.raises(SourceError, match="nothing to change"):
        plan_rename(score)


def test_display_name_missing_warns_but_still_renames(score: Path) -> None:
    plan = plan_rename(
        score,
        [("oldVoice", "newVoice")],
        [DisplayChange("instrumentName", "NotThere", "New")],
    )
    assert any("was not found" in warning for warning in plan.warnings)
    assert "newVoice" in plan.updated


def test_cli_preview_and_apply(score: Path, capsys) -> None:
    from komponist.cli import main

    assert main(["rename-part", str(score), "--rename", "oldVoice=newVoice"]) == 0
    out = capsys.readouterr().out
    assert "Preview only" in out
    assert "oldVoice" in score.read_text(encoding="utf-8")

    assert main(
        ["rename-part", str(score), "--rename", "oldVoice=newVoice", "--apply"]
    ) == 0
    assert "newVoice" in score.read_text(encoding="utf-8")
    assert "oldVoice" not in score.read_text(encoding="utf-8")
