from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.render import render_pdf, render_text

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "rename.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_render_pdf_is_cached(tmp_path: Path) -> None:
    first = render_pdf(FIXTURE, tmp_path)
    assert first.exists()
    assert first.suffix == ".pdf"
    assert first.stat().st_size > 1000
    second = render_pdf(FIXTURE, tmp_path)
    assert second == first


def test_render_text_reads_unsaved_text(tmp_path: Path) -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    first = render_text(FIXTURE, text, tmp_path)
    assert first.exists() and first.stat().st_size > 1000
    assert render_text(FIXTURE, text, tmp_path) == first
    changed = render_text(FIXTURE, text.replace("Old", "Older"), tmp_path)
    assert changed != first
