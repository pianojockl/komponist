from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.ops.reorder import plan_reorder
from komponist.core.parts import discover
from komponist.core.probe import run_probe
from komponist.core.save import write_text_atomic
from komponist.core.source import SourceError

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_reorder_rewrites_the_score_and_probes_in_the_new_order(tmp_path: Path) -> None:
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    reference = run_probe(score)
    assert [part.staff for part in reference.parts] == ["Source", "Target"]

    plan = plan_reorder(score, ["Target", "Source"])
    assert plan.compile.ok
    assert "    \\targetPart\n    \\sourcePart" in plan.updated

    assert [entry.part for entry in discover(plan.updated).entries] == [
        "targetPart", "sourcePart"
    ]
    write_text_atomic(score, plan.updated, backup=False)
    result = run_probe(score)
    assert [part.staff for part in result.parts] == ["Source", "Target"]
    assert [entry.part for entry in discover(score.read_text()).entries] == [
        "targetPart", "sourcePart"
    ]


def test_reorder_uses_the_working_text_without_writing(tmp_path: Path) -> None:
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    original = score.read_text(encoding="utf-8")
    changed = original.replace("five", "FIVE")
    plan = plan_reorder(score, ["Target", "Source"], text=changed)
    assert "FIVE" in plan.updated
    assert score.read_text(encoding="utf-8") == original


def test_reorder_rejects_a_partial_order(tmp_path: Path) -> None:
    score = tmp_path / "assign.ly"
    shutil.copy(FIXTURE, score)
    with pytest.raises(SourceError):
        plan_reorder(score, ["Source"])
