"""Optional CI-downloaded public-domain score from Mutopia (CC0)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from komponist.core.library import check_scene
from komponist.core.probe import probe_text
from komponist.core.scene import analyse_scene

CORPUS = os.environ.get("KOMPONIST_PUBLIC_CORPUS")
pytestmark = [
    pytest.mark.skipif(not CORPUS, reason="KOMPONIST_PUBLIC_CORPUS is not set"),
    pytest.mark.skipif(
        shutil.which("lilypond") is None, reason="LilyPond is not installed"),
]


def test_mutopia_cc0_score_probes_analyses_and_checks() -> None:
    assert CORPUS is not None
    score = Path(CORPUS).resolve()
    text = score.read_text(encoding="utf-8")
    assert 'license = "CC0-1.0"' in text
    result = probe_text(score, text, timeout=120)
    assert result.total_bars == 32
    assert result.parts
    assert sum(len(part.notes) for part in result.parts) == 110

    analysis = analyse_scene(score, text=text, result=result)
    assert len(analysis.bars) == 32
    assert analysis.rows
    assert sum(len(row.blocks) for row in analysis.rows) == 32
    assert analysis.rows[0].notes

    checked = check_scene(score)
    assert checked.ok, checked.error
    assert checked.total_bars == 32
    assert checked.notes == 110
    assert checked.issues == []
