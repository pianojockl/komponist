from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.qt import data as D

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "export.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_blocks_carry_notes_and_rests_for_the_mini_staff() -> None:
    scene = D.load_scene(
        FIXTURE, FIXTURE.with_suffix(".pdf"), text=FIXTURE.read_text())
    alpha = next(part for part in scene.parts if part.name == "Alpha")
    assert alpha.pitch_low <= alpha.pitch_high

    first = alpha.blocks[1]
    assert first.bar_duration == 1
    assert any(event.kind == "note" for event in first.mini)
    assert all(event.offset >= 0 for event in first.mini)

    silent = alpha.blocks[4]
    assert any(event.kind == "rest" for event in silent.mini)


def test_polymetric_scene_keeps_independent_row_grids() -> None:
    fixture = FIXTURE.parent / "polymetric.ly"
    scene = D.load_scene(fixture, fixture.with_suffix(".pdf"),
                         text=fixture.read_text())
    assert scene.independent_timing
    triple = scene.row_bars["Triple"]
    duple = scene.row_bars["Duple"]
    assert [(bar.number, bar.moment, bar.duration)
            for bar in triple] == [
        (1, 0, 3 / 4), (2, 3 / 4, 3 / 4),
        (3, 3 / 2, 3 / 4), (4, 9 / 4, 3 / 4)]
    assert [(bar.number, bar.moment, bar.duration)
            for bar in duple] == [
        (1, 0, 1), (2, 1, 1), (3, 2, 1)]
    assert scene.timeline_end == 3
    parts = {part.name: part for part in scene.parts}
    assert sorted(parts["Triple"].blocks) == [1, 2, 3, 4]
    assert sorted(parts["Duple"].blocks) == [1, 2, 3]
