from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene
from komponist.core.probe import run_probe

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"


@pytest.fixture(scope="module")
def clean_scene(tmp_path_factory):
    return build_scene(run_probe(FIXTURES / "rename.ly"))


@pytest.fixture(scope="module")
def ragged_scene(tmp_path_factory):
    return build_scene(run_probe(FIXTURES / "ragged.ly"))


def test_bars_are_exact(clean_scene) -> None:
    assert clean_scene.total_bars == 2
    assert [bar.number for bar in clean_scene.bars] == [1, 2]
    assert [bar.start for bar in clean_scene.bars] == [Fraction(0), Fraction(1)]
    assert [bar.duration for bar in clean_scene.bars] == [Fraction(1), Fraction(1)]
    assert clean_scene.end == Fraction(2)
    assert clean_scene.issues == []


def test_parts_and_lyrics(clean_scene) -> None:
    assert [part.staff for part in clean_scene.parts] == ["Old"]
    assert len(clean_scene.parts[0].notes) == 5
    assert len(clean_scene.lyrics) == 5


def test_ragged_ending_is_a_warning(ragged_scene) -> None:
    assert ragged_scene.total_bars == 3
    codes = [issue.code for issue in ragged_scene.issues]
    assert "ragged_ending" in codes
    issue = next(i for i in ragged_scene.issues if i.code == "ragged_ending")
    assert issue.severity == "warning"
    assert not ragged_scene.has_errors


def test_check_cli_strict_exit_code(capsys) -> None:
    from komponist.cli import main

    assert main(["check", str(FIXTURES / "ragged.ly")]) == 0
    capsys.readouterr()
    assert main(["check", str(FIXTURES / "ragged.ly"), "--strict"]) == 1
    out = capsys.readouterr().out
    assert "ragged_ending" in out
