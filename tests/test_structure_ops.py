from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene
from komponist.core.ops.assign import plan_assign_range
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.ops.insert import plan_insert_bars, plan_insert_scene
from komponist.core.probe import probe_text, run_probe
from komponist.core.source import SourceError

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "sheet.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _notes(result, staff: str) -> list[tuple]:
    part = next(part for part in result.parts if part.staff == staff)
    return [(event.moment, event.duration, event.pitch) for event in part.notes]


def test_insert_empty_bars_preserves_marks_lyrics_and_notes() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    original = probe_text(FIXTURE, text, timeout=120)
    plan = plan_insert_bars(FIXTURE, 2, count=1, timeout=120, text=text)
    assert plan.compile.ok
    candidate = probe_text(FIXTURE, plan.updated, timeout=120)
    before = build_scene(original)
    after = build_scene(candidate)
    assert len(after.bars) == len(before.bars) + 1
    assert (after.bars[2].numerator, after.bars[2].denominator) == (4, 4)
    assert [(m.label, m.moment) for m in candidate.marks] == [
        (m.label, m.moment) for m in original.marks
    ]
    # Two bars of 4/4 precede the insertion point; all later notes move one bar.
    for staff in ("Alpha", "Beta", "Piano", "Violin"):
        before_notes = _notes(original, staff)
        after_notes = _notes(candidate, staff)
        assert [n for n in before_notes if n[0] < 2] == [
            n for n in after_notes if n[0] < 2
        ]
        assert [n for n in before_notes if n[0] >= 2] == [
            (m - 1, d, p) for m, d, p in after_notes if m >= 3
        ]
    assert FIXTURE.read_text(encoding="utf-8") == text


def test_insert_empty_bars_with_a_different_meter() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    original = probe_text(FIXTURE, text, timeout=120)
    plan = plan_insert_bars(
        FIXTURE, 2, count=2, numerator=5, denominator=8, timeout=120, text=text)
    assert plan.compile.ok
    candidate = probe_text(FIXTURE, plan.updated, timeout=120)
    scene = build_scene(candidate)
    assert len(scene.bars) == len(build_scene(original).bars) + 2
    inserted = scene.bars[2:4]
    assert [(b.numerator, b.denominator) for b in inserted] == [(5, 8), (5, 8)]
    assert (scene.bars[4].numerator, scene.bars[4].denominator) == (4, 4)
    shift = Fraction(5, 8) * 2
    for staff in ("Alpha", "Beta", "Violin"):
        before_notes = _notes(original, staff)
        after_notes = _notes(candidate, staff)
        assert [n for n in before_notes if n[0] < 2] == [
            n for n in after_notes if n[0] < 2
        ]
        expected = [(m + shift, d, p) for m, d, p in before_notes if m >= 2]
        assert [n for n in after_notes if n[0] >= 2] == expected


def test_insert_bars_at_the_end_keeps_the_score_balanced() -> None:
    plan = plan_insert_bars(FIXTURE, 4, timeout=120)
    assert plan.compile.ok
    candidate = probe_text(FIXTURE, plan.updated, timeout=120)
    scene = build_scene(candidate)
    assert len(scene.bars) == 5
    assert (scene.bars[-1].numerator, scene.bars[-1].denominator) == (4, 4)


def test_insert_scene_copies_mapped_music_and_lyrics() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    original = probe_text(FIXTURE, text, timeout=120)
    plan = plan_insert_scene(
        FIXTURE, 2, FIXTURE, 1, 1,
        mapping={"Alpha": "Beta", "Beta": "Alpha"}, timeout=120, text=text)
    assert plan.compile.ok
    candidate = probe_text(FIXTURE, plan.updated, timeout=120)
    assert len(build_scene(candidate).bars) == len(build_scene(original).bars) + 1
    # Beta receives Alpha's four quarter notes at bar 3, matching the moved
    # lyric syllables; Beta's own music shifts one bar later.
    source_bar = [(m, d, p) for m, d, p in _notes(original, "Alpha")
                  if 0 <= m < 1]
    assert [(m, d, p) for m, d, p in _notes(candidate, "Beta")
            if 2 <= m < 3] == [(m + 2, d, p) for m, d, p in source_bar]
    text_out = plan.updated
    beta_block = text_out.split("betaLyrics = \\lyricmode {", 1)[1].split("}", 1)[0]
    assert "one two three four" in beta_block
    assert "nine" in beta_block


def test_move_within_same_part_forward_and_backward() -> None:
    # Bar 1 has notes, bar 3 is a rest -> move the melody forward.
    forward = plan_assign_range(
        FIXTURE, "Alpha", "Alpha", "alphaVoice", "alphaVoice",
        "alphaLyrics", "alphaLyrics", 1, 1,
        target_first_bar=3, timeout=120,
    )
    assert forward.compile.ok
    candidate = probe_text(FIXTURE, forward.updated, timeout=120)
    original = run_probe(FIXTURE)
    source_bar = [(m, d, p) for m, d, p in _notes(original, "Alpha")
                  if 0 <= m < 1]
    assert [(m, d, p) for m, d, p in _notes(candidate, "Alpha")
            if 2 <= m < 3] == [(m + 2, d, p) for m, d, p in source_bar]
    assert not [m for m, d, p in _notes(candidate, "Alpha") if 0 <= m < 1]

    # And move bar 4 (notes) backward into the rest at bar 3.
    bar4 = [(m, d, p) for m, d, p in _notes(original, "Alpha")
            if 3 <= m < 4]
    backward = plan_assign_range(
        FIXTURE, "Alpha", "Alpha", "alphaVoice", "alphaVoice",
        "alphaLyrics", "alphaLyrics", 4, 4,
        target_first_bar=3, timeout=120,
    )
    assert backward.compile.ok
    restored = probe_text(FIXTURE, backward.updated, timeout=120)
    assert [(m, d, p) for m, d, p in _notes(restored, "Alpha")
            if 2 <= m < 3] == [(m - 1, d, p) for m, d, p in bar4]
    assert not [m for m, d, p in _notes(restored, "Alpha") if 3 <= m < 4]


def test_move_between_parts_keeps_pitch_and_lyrics() -> None:
    original = run_probe(FIXTURE)
    plan = plan_assign_range(
        FIXTURE, "Alpha", "Beta", "alphaVoice", "betaVoice",
        "alphaLyrics", "betaLyrics", 1, 1, timeout=120,
    )
    assert plan.compile.ok
    candidate = probe_text(FIXTURE, plan.updated, timeout=120)
    assert [(m, d, p) for m, d, p in _notes(candidate, "Beta") if m < 1] == [
        (m, d, p) for m, d, p in _notes(original, "Alpha") if m < 1
    ]
    assert not [m for m, d, p in _notes(candidate, "Alpha") if m < 1]


def test_sheet_exports_cover_instrument_piano_and_vocal_reduction() -> None:
    text = FIXTURE.read_text(encoding="utf-8")
    solo = plan_export(FIXTURE, ExportSpec(instrument="Violin"), text=text, timeout=120)
    assert solo.compile.ok
    assert 'subtitle = "Violin"' in solo.text
    assert '\\mark \\markup \\rounded-box "A"' in solo.text
    assert "\\time 4/4" in solo.text
    assert solo.text.count("\\score") == 1

    violin = plan_export(
        FIXTURE,
        ExportSpec(instrument="Violin", vocal_reduction=("Alpha", "Beta")),
        text=text, timeout=120,
    )
    assert violin.compile.ok
    assert "vocal reduction" in violin.text
    assert "one" in violin.text and "nine" in violin.text
    assert "\\new Lyrics" in violin.text

    pianist = plan_export(
        FIXTURE,
        ExportSpec(instrument="Piano",
                   vocal_reduction=("Alpha", "Beta"), chords=True),
        text=text, timeout=120,
    )
    assert pianist.compile.ok
    assert "PianoStaff" in pianist.text
    assert "\\new ChordNames \\chordNames" in pianist.text
    assert "hyphen" not in pianist.text  # plain lyric text survives

    band = plan_export(
        FIXTURE,
        ExportSpec(instrument="Violin", extra_staves=("Piano",), chords=True),
        text=text, timeout=120,
    )
    assert band.compile.ok
    assert "PianoStaff" in band.text
    assert "\\new ChordNames" in band.text
    assert "Band part" in band.text


def test_insert_scene_refuses_unknown_parts() -> None:
    with pytest.raises(SourceError):
        plan_insert_scene(
            FIXTURE, 2, FIXTURE, 1, 1, mapping={"Nope": "Beta"},
            timeout=120,
        )


def test_cli_insert_bars_preview_and_export(tmp_path: Path, capsys) -> None:
    from komponist.cli import main

    score = tmp_path / "sheet.ly"
    shutil.copy(FIXTURE, score)
    original = score.read_text(encoding="utf-8")
    assert main(["--no-log", "insert-bars", str(score), "--after", "2"]) == 0
    out = capsys.readouterr().out
    assert "Preview only" in out
    assert score.read_text(encoding="utf-8") == original
    assert main([
        "--no-log", "insert-bars", str(score), "--after", "2",
        "--time", "5/8", "--apply",
    ]) == 0
    assert "\\time 5/8" in score.read_text(encoding="utf-8")
    exported = tmp_path / "violin.ly"
    assert main([
        "--no-log", "export", str(FIXTURE), "--instrument", "Violin",
        "--vocal-reduction", "Alpha", "--output", str(exported),
    ]) == 0
    assert exported.exists()
    assert "vocal reduction" in exported.read_text(encoding="utf-8")


def test_unicode_staff_names_are_probed_and_exported(tmp_path: Path) -> None:
    path = tmp_path / "unicode.ly"
    path.write_text(
        '\\version "2.26.0"\n'
        '\\header { title = "Unicode fixture" tagline = "" }\n'
        'global = { \\key c \\major \\time 4/4 }\n'
        'alphaVoice = \\relative c\'\' { \\global c1 }\n'
        'alphaLyrics = \\lyricmode { la }\n'
        'betaVoice = \\relative c\' { \\global c1 }\n'
        'betaLyrics = \\lyricmode { rest }\n'
        'alphaPart = <<\n'
        '  \\new Staff \\with { instrumentName = "↗" } { \\alphaVoice }\n'
        '  \\addlyrics { \\alphaLyrics }\n'
        '>>\n'
        'betaPart = <<\n'
        '  \\new Staff \\with { instrumentName = "➘" } { \\betaVoice }\n'
        '  \\addlyrics { \\betaLyrics }\n'
        '>>\n'
        '\\score { << \\alphaPart \\betaPart >> \\layout { } }\n',
        encoding="utf-8",
    )
    result = run_probe(path, timeout=120)
    assert sorted(part.staff for part in result.parts) == ["↗", "➘"]
    plan = plan_export(
        path, ExportSpec(vocal=("↗", "➘"), piano=False), timeout=120)
    assert plan.compile.ok
    assert "\\new Lyrics" in plan.text
    assert "la" in plan.text and "rest" in plan.text


def test_single_line_command_assignments_keep_their_own_span(tmp_path: Path) -> None:
    from komponist.core.workspace import load_workspace

    path = tmp_path / "single_line.ly"
    path.write_text(
        '\\version "2.26.0"\n'
        '\\header { title = "Single line defs" tagline = "" }\n'
        'TimeSig = \\time 3/4\n'
        'KeySig = \\key c \\major\n'
        'Clef = \\clef treble\n'
        'Prolog = { \\TimeSig \\KeySig \\Clef }\n'
        'tune = \\relative c\'\' { \\Prolog c2. }\n'
        'soloPart = \\new Staff \\with { instrumentName = "Solo" } \\tune\n'
        '\\score { \\soloPart \\layout { } }\n',
        encoding="utf-8",
    )
    workspace = load_workspace(path)
    assert workspace.definition_text("TimeSig") == "TimeSig = \\time 3/4"
    assert workspace.definition_text("KeySig") == "KeySig = \\key c \\major"
    assert workspace.definition_text("Clef") == "Clef = \\clef treble"
    plan = plan_export(
        path, ExportSpec(instrument="Solo"), timeout=120)
    assert plan.compile.ok
    assert "TimeSig = \\time 3/4" in plan.text
    assert "Clef = \\clef treble" in plan.text


def test_part_sheet_gets_missing_meter_map_and_rehearsal_marks(
        tmp_path: Path) -> None:
    from komponist.core.probe import probe_text

    path = tmp_path / "missing_marks.ly"
    path.write_text(
        '\\version "2.26.0"\n'
        '\\header { title = "Sheet marks fixture" tagline = "" }\n'
        'global = { \\key c \\major \\time 4/4 }\n'
        'structure = {\n'
        '  \\mark \\markup \\rounded-box "One" s1\n'
        '  \\time 3/4 \\mark \\markup \\rounded-box "Two" s2.\n'
        '  \\time 4/4 s1\n'
        '}\n'
        'tune = { \\global c1 d2. e1 }\n'
        'soloPart = \\new Staff \\with { instrumentName = "Solo" } \\tune\n'
        '\\score {\n'
        '  <<\n'
        '    \\new Staff << \\structure \\tune >>\n'
        '    \\soloPart\n'
        '  >>\n'
        '  \\layout { }\n'
        '}\n',
        encoding="utf-8",
    )
    source = run_probe(path, timeout=120)
    plan = plan_export(
        path, ExportSpec(instrument="Solo"), timeout=120)
    assert plan.compile.ok
    made = probe_text(path, plan.text, timeout=120)
    assert [(bar.numerator, bar.denominator, bar.duration)
            for bar in build_scene(made).bars] == [
        (bar.numerator, bar.denominator, bar.duration)
        for bar in build_scene(source).bars
    ]
    assert [(mark.label, mark.moment) for mark in made.marks] == [
        (mark.label, mark.moment) for mark in source.marks
    ]
    assert '\\mark \\markup \\rounded-box "One"' in plan.text
    assert '\\mark \\markup \\rounded-box "Two"' in plan.text
