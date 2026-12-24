from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.compile import compile_text
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.probe import probe_text, run_probe
from komponist.core.source import SourceError

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
TRANSPOSING = FIXTURES / "transposing.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _bar_notes(path: Path, text: str, staff: str) -> list[tuple]:
    result = probe_text(path, text)
    part = next(part for part in result.parts if part.staff == staff)
    return [(event.moment, event.duration, event.pitch) for event in part.notes]


def test_transposing_instrument_sheet_keeps_transposition_and_compiles(
    tmp_path: Path,
) -> None:
    plan = plan_export(TRANSPOSING, ExportSpec(instrument="Clarinet"))
    assert plan.compile.ok
    assert "\\transposition bes" in plan.text
    assert "\\clef treble \\clarinetVoice" in plan.text
    exported = tmp_path / "clarinet.ly"
    exported.write_text(plan.text, encoding="utf-8")
    assert compile_text(exported, plan.text).ok
    before = _bar_notes(TRANSPOSING, TRANSPOSING.read_text(), "Clarinet")
    after_result = probe_text(exported, plan.text)
    clarinet = next(p for p in after_result.parts if p.staff == "Clarinet")
    assert [(e.moment, e.duration, e.pitch) for e in clarinet.notes] == before


def test_transposed_instrument_sheet_preserves_transposed_expression() -> None:
    plan = plan_export(TRANSPOSING, ExportSpec(instrument="Shifted"))
    assert plan.compile.ok
    assert "\\transpose bes c" in plan.text
    assert "\\clef treble \\shiftedVoice" in plan.text


def test_export_transpose_option_wraps_score_and_shifts_pitches(tmp_path: Path) -> None:
    transposed = plan_export(
        TRANSPOSING, ExportSpec(instrument="Horn", transpose="d"))
    assert transposed.compile.ok
    assert "\\transpose c d" in transposed.text
    exported = tmp_path / "horn.ly"
    exported.write_text(transposed.text, encoding="utf-8")
    horn_before = next(
        p for p in probe_text(TRANSPOSING, TRANSPOSING.read_text()).parts
        if p.staff == "Horn")
    horn_after = next(
        p for p in probe_text(exported, transposed.text).parts
        if p.staff == "Horn")
    assert [e.pitch for e in horn_after.notes] == [
        (e.pitch or 0) + 2 for e in horn_before.notes]
    assert transposed.spec.label == "Horn-transposed"


def test_export_transpose_rejects_invalid_interval() -> None:
    with pytest.raises(SourceError, match="invalid transpose interval"):
        plan_export(TRANSPOSING, ExportSpec(instrument="Horn", transpose="H"))


def test_cli_export_transpose_writes_compiling_sheet(tmp_path: Path) -> None:
    from komponist.cli import main

    output = tmp_path / "horn.ly"
    assert main(["--no-log", "export", str(TRANSPOSING),
                 "--instrument", "Horn", "--transpose", "d",
                 "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    assert "\\transpose c d" in text
    assert compile_text(output, text).ok


def test_probe_reports_transposed_and_transposition_parts() -> None:
    result = run_probe(TRANSPOSING)
    by_staff = {part.staff: part for part in result.parts}
    assert by_staff["Clarinet"].notes
    assert by_staff["Horn"].notes
    assert by_staff["Shifted"].notes
    # Every transposing staff is probed and exported independently.
    assert len(by_staff["Clarinet"].notes) == len(by_staff["Horn"].notes) == 8
    assert [e.pitch for e in by_staff["Shifted"].notes] != [
        e.pitch for e in by_staff["Horn"].notes]
