"""Public-fixture stress checks (the private corpus adds the real scores)."""
from __future__ import annotations

import random
import shutil
from pathlib import Path

import pytest

from komponist.core.model import build_scene, discover_voices, part_voices
from komponist.core.ops.delete import plan_delete_bars
from komponist.core.ops.duplicate import plan_duplicate_bars
from komponist.core.ops.insert import plan_insert_bars
from komponist.core.ops.meter import plan_change_meter
from komponist.core.probe import probe_text
from komponist.core.scene import analyse_scene
from komponist.core.source import SourceError
from komponist.core.workspace import load_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
PUBLIC_SCORES = [
    FIXTURES / "assign.ly",
    FIXTURES / "delete.ly",
    FIXTURES / "export.ly",
    FIXTURES / "sheet.ly",
    FIXTURES / "shift.ly",
    FIXTURES / "transposing.ly",
    FIXTURES / "include_voice_main.ly",
]

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


@pytest.mark.parametrize("score", PUBLIC_SCORES, ids=lambda p: p.stem)
def test_public_score_probes_and_analyses(score: Path) -> None:
    text = score.read_text(encoding="utf-8")
    result = probe_text(score, text)
    workspace = load_workspace(score, text)
    scene = build_scene(result, voices=part_voices(workspace.layout) or None)
    assert scene.bars
    assert scene.total_bars == len(scene.bars)
    analysis = analyse_scene(score, result=result)
    assert analysis.rows
    assert sum(len(row.blocks) for row in analysis.rows) > 0
    # File-aware source lookup must resolve every note's origin.
    for row in analysis.rows:
        for event in row.notes[:2]:
            unit = workspace.unit_of(event)
            assert unit is not None
            assert unit.source.token_for(event) is not None


def test_public_fixture_random_edit_refusals_never_touch_source() -> None:
    rng = random.Random(20261223)
    successes = 0
    for score in PUBLIC_SCORES:
        text = score.read_text(encoding="utf-8")
        result = probe_text(score, text)
        scene = build_scene(result, voices=discover_voices(text) or None)
        if len(scene.bars) < 2:
            continue
        first = rng.randint(1, len(scene.bars))
        after = rng.randint(1, len(scene.bars))
        operations = [
            lambda score=score, first=first, text=text:
                plan_delete_bars(score, first, first, text=text),
            lambda score=score, after=after, text=text:
                plan_insert_bars(score, after, count=1, text=text),
            lambda score=score, first=first, after=after, text=text:
                plan_duplicate_bars(score, first, first, after, text=text),
        ]
        if (scene.bars[first - 1].numerator,
                scene.bars[first - 1].denominator) == (4, 4):
            operations.append(
                lambda score=score, first=first, text=text:
                    plan_change_meter(score, first, first, 2, 2, text=text))
        for operation in operations:
            try:
                plan = operation()
            except SourceError:
                # Refusals are a valid result; the source must stay unchanged.
                assert score.read_text(encoding="utf-8") == text
                continue
            assert plan.compile.ok
            assert score.read_text(encoding="utf-8") == text
            successes += 1
    assert successes >= 3
