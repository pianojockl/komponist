from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.model import build_scene, scene_for_staff, score_end
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.probe import probe_text
from komponist.core.workspace import load_workspace

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
INCLUDE_MAIN = FIXTURES / "include_main.ly"
INCLUDE_VOICE = FIXTURES / "include_voice_main.ly"
AUDIT = FIXTURES / "audit.ly"
INLINE = FIXTURES / "inline_main.ly"
RAGGED = FIXTURES / "ragged.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_workspace_loads_includes_and_definitions() -> None:
    workspace = load_workspace(INCLUDE_MAIN, INCLUDE_MAIN.read_text(encoding="utf-8"))
    assert [unit.path.name for unit in workspace.units] == [
        "include_main.ly", "include_defs.ily"]
    assert {"global", "alphaVoice", "alphaLyrics", "pianoRight", "pianoLeft",
            "betaVoice"} <= set(workspace.definitions)
    assert workspace.definition("alphaVoice")[0].path.name == "include_defs.ily"
    assert workspace.warnings == []
    assert workspace.notes == []


def test_discovery_sees_voices_defined_in_includes() -> None:
    workspace = load_workspace(INCLUDE_MAIN, INCLUDE_MAIN.read_text(encoding="utf-8"))
    bindings = {binding.display: binding for binding in workspace.layout.bindings}
    assert bindings["Alpha"].voices == ("alphaVoice",)
    assert bindings["Alpha"].lyrics == ("alphaLyrics",)
    assert bindings["Piano"].voices == ("pianoRight", "pianoLeft")
    assert bindings["Beta"].voices == ("betaVoice",)


def test_export_inlines_included_music_and_definitions() -> None:
    plugin = plan_export(
        INCLUDE_MAIN, ExportSpec(vocal=("Alpha",), piano=True),
        text=INCLUDE_MAIN.read_text(encoding="utf-8"), timeout=120)
    assert plugin.compile.ok
    # The part is self-contained: no include directive survives.
    assert "\\include" not in plugin.text
    # Only the shared global definition is emitted; the piano is inlined.
    assert "\nglobal = {" in plugin.text
    assert "pianoRight" not in plugin.text and "alphaVoice" not in plugin.text
    assert "<c e g>" in plugin.text
    assert 'title = "Included definitions fixture"' in plugin.text


def test_export_can_slice_a_voice_defined_in_an_include() -> None:
    plan = plan_export(
        INCLUDE_VOICE, ExportSpec(vocal=("Beta",), piano=False),
        text=INCLUDE_VOICE.read_text(encoding="utf-8"), timeout=120)
    assert plan.compile.ok
    assert "\\include" not in plan.text
    assert 'subtitle = "Beta"' in plan.text
    # The notes came from the included voice, at the right pitches.
    assert "c4" in plan.text and "g2" in plan.text


def test_missing_include_is_reported(tmp_path: Path) -> None:
    score = tmp_path / "broken.ly"
    score.write_text(
        '\\version "2.26.0"\n'
        '\\include "not_there.ily"\n'
        'voice = { c\'4 d }\n'
        '\\score { \\new Staff { \\voice } \\layout { } }\n',
        encoding="utf-8")
    workspace = load_workspace(score)
    assert any("not_there.ily" in warning for warning in workspace.warnings)


def test_audit_notes_unmodelled_constructs() -> None:
    workspace = load_workspace(AUDIT)
    joined = "\n".join(workspace.notes)
    assert "\\midi" in joined
    assert "embedded Scheme" in joined
    assert "\\frobnicate" in joined
    # A top-level paper block is carried into exports, so it is not a note.
    assert "\\paper" not in joined


def test_trailing_addlyrics_belongs_to_the_part_before_it() -> None:
    path = FIXTURES / "addlyrics_main.ly"
    workspace = load_workspace(path, path.read_text(encoding="utf-8"))
    bindings = {binding.display: binding for binding in workspace.layout.bindings}
    assert bindings["Alpha"].voices == ("alphaVoice",)
    assert bindings["Alpha"].lyrics == ("alphaLyrics",)
    assert bindings["Beta"].lyrics == ("betaLyrics",)
    assert workspace.notes == []


def test_export_slices_lyrics_attached_after_the_part() -> None:
    path = FIXTURES / "addlyrics_main.ly"
    plan = plan_export(
        path, ExportSpec(vocal=("Alpha",), piano=False),
        text=path.read_text(encoding="utf-8"), timeout=120)
    assert plan.compile.ok
    assert '\\lyricmode { one two three four five }' in plan.text


def test_inline_score_parts_are_discovered() -> None:
    workspace = load_workspace(INLINE, INLINE.read_text(encoding="utf-8"))
    bindings = {binding.display: binding for binding in workspace.layout.bindings}
    assert bindings["Alpha"].inline
    assert bindings["Alpha"].voices == ("alphaVoice",)
    assert bindings["Alpha"].lyrics == ("alphaLyrics",)
    assert bindings["Alpha"].staff == "Alpha"
    assert bindings["Piano"].voices == ("pianoRight", "pianoLeft")
    assert bindings["Piano"].staff == "Piano"
    # An inline staff without an instrument name uses the probe's "-".
    assert bindings["Tacet"].staff == "-"
    assert bindings["Tacet"].voices == ("tacetVoice",)


def test_inline_part_exports_with_piano_and_lyrics() -> None:
    plan = plan_export(
        INLINE, ExportSpec(vocal=("Alpha",), piano=True),
        text=INLINE.read_text(encoding="utf-8"), timeout=120)
    assert plan.compile.ok
    assert "PianoStaff" in plan.text
    assert '\\lyricmode { one two three four five }' in plan.text
    source = probe_text(INLINE, INLINE.read_text(encoding="utf-8"), timeout=120)
    exported = probe_text(INLINE, plan.text, timeout=120)
    assert score_end(exported) == score_end(source)


def test_inline_staff_without_a_name_exports() -> None:
    plan = plan_export(
        INLINE, ExportSpec(vocal=("Tacet",), piano=False),
        text=INLINE.read_text(encoding="utf-8"), timeout=120)
    assert plan.compile.ok
    # No lyrics were written for this part.
    assert "\\new Lyrics" not in plan.text


def test_part_scene_fills_to_the_whole_score() -> None:
    text = RAGGED.read_text(encoding="utf-8")
    result = probe_text(RAGGED, text, timeout=120)
    full = build_scene(result)
    part = scene_for_staff(result, "A")
    assert part.end == full.end
    assert part.total_bars == full.total_bars
