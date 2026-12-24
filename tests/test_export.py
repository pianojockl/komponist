from __future__ import annotations

import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.ops.export import ExportSpec, plan_export

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "export.ly"
TRIO = Path(__file__).parent / "fixtures" / "synthetic" / "export_trio.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_solo_export_is_standalone() -> None:
    plan = plan_export(FIXTURE, ExportSpec(vocal=("Beta",)), timeout=120)
    assert plan.compile.ok
    assert plan.text.count("\\score") == 1
    assert '\\italic "Beta"' in plan.text
    assert '\\new Lyrics \\lyricsto "vocal"' in plan.text
    assert '\\clef bass' in plan.text
    assert '\\new Voice = "second"' not in plan.text
    # No extra "global" staff, and no source part wrappers: the file is
    # rebuilt from the singer's music, the piano voices, and \\global.
    assert "\\omit Staff.Clef" not in plan.text
    assert "alphaPart" not in plan.text and "betaPart" not in plan.text
    assert "pianoPart" not in plan.text
    assert plan.text.startswith('\\version "2.26.0"')
    assert ('\\header { title = "Export fixture" subtitle = "Beta" '
            'subsubtitle = "Voice and piano" tagline = "" }') in plan.text


def test_piano_vocal_merges_singers_and_reports_overlap() -> None:
    plan = plan_export(
        FIXTURE, ExportSpec(vocal=("Alpha", "Beta")), timeout=120)
    assert plan.compile.ok
    assert '\\italic "Alpha"' in plan.text
    assert '\\italic "Beta"' in plan.text
    assert '\\new Voice = "second"' in plan.text
    assert "\\voiceOne" in plan.text and "\\voiceTwo" in plan.text
    assert '\\new Lyrics \\lyricsto "second"' in plan.text
    assert '\\clef "treble_8"' in plan.text
    assert [(overlap.bar, overlap.primary, overlap.others)
            for overlap in plan.overlaps] == [(3, "Alpha", ("Beta",))]


def test_global_line_carries_tempo_marks_and_key_changes() -> None:
    plan = plan_export(
        FIXTURE, ExportSpec(vocal=("Beta",), piano=False), timeout=120)
    assert plan.compile.ok
    assert '\\tempo "Andante" 4 = 80' in plan.text
    assert '\\mark \\markup \\rounded-box "A"' in plan.text
    assert "\\key d \\major" in plan.text
    assert "\\time 3/4" in plan.text


def test_cue_export_quotes_the_other_singer(tmp_path: Path) -> None:
    before = FIXTURE.read_text(encoding="utf-8")
    plan = plan_export(
        FIXTURE, ExportSpec(vocal=("Beta",), cue=("Alpha",)), timeout=120)
    assert plan.compile.ok
    assert '\\addQuote "cue"' in plan.text
    assert '\\cueDuringWithClef #"cue" #DOWN #"treble"' in plan.text
    assert "\\new Voice { \\voiceTwo" in plan.text
    assert FIXTURE.read_text(encoding="utf-8") == before


def test_export_needs_a_vocal_part() -> None:
    with pytest.raises(ValueError):
        plan_export(FIXTURE, ExportSpec(vocal=()), timeout=120)


def test_partial_bar_segments_render_explicit_rests() -> None:
    # A segment that starts or ends mid-bar cannot use a whole-bar R1.
    from komponist.core.model import build_scene
    from komponist.core.ops.export import _metered_rests
    from komponist.core.probe import probe_text

    result = probe_text(FIXTURE, FIXTURE.read_text(encoding="utf-8"))
    scene = build_scene(result)
    rests = _metered_rests(scene.bars, Fraction(1, 2), Fraction(3, 2))
    # Mid-bar segments must be plain rests: a multi-measure rest there is
    # rejected by LilyPond ("Multi measure rest seems misplaced").
    assert rests.count("r2") == 2
    assert "R1" not in rests


def test_third_simultaneous_singer_is_reported() -> None:
    plan = plan_export(
        TRIO, ExportSpec(vocal=("Alpha", "Berta", "Carla")), timeout=120)
    assert plan.compile.ok
    assert '\\new Voice = "second"' in plan.text
    assert ("bar 2: Alpha, Berta, Carla overlap; only Alpha and Berta are engraved"
            in plan.warnings)


def test_a_cue_singer_may_not_double_the_vocal_part() -> None:
    with pytest.raises(ValueError):
        plan_export(
            FIXTURE, ExportSpec(vocal=("Alpha",), cue=("Alpha",)
                                ), timeout=120)


def test_unknown_singers_are_reported() -> None:
    plan = plan_export(
        FIXTURE,
        ExportSpec(vocal=("Alpha", "Nemo"), cue=("Nobody",)),
        timeout=120)
    assert "Nemo: no such part in the score; skipped" in plan.warnings
    assert "Nobody: no such part in the score; skipped" in plan.warnings


def test_music_after_an_inline_mark_survives_exports() -> None:
    plan = plan_export(FIXTURE, ExportSpec(vocal=("Beta",)), timeout=120)
    assert plan.compile.ok
    # The piano's chord after the inline \mark stays in the exported base.
    assert "<g b d>" in plan.text
    # The mark itself lives once, on the global line.
    assert plan.text.count('\\rounded-box "B"') == 1


def test_export_rebuilds_a_minimal_file_with_a_part_header() -> None:
    plan = plan_export(FIXTURE, ExportSpec(vocal=("Beta",)), timeout=120)
    assert plan.compile.ok
    # The source's title is read from its header, not from the file name.
    assert 'title = "Export fixture"' in plan.text
    assert 'subtitle = "Beta"' in plan.text
    assert 'subsubtitle = "Voice and piano"' in plan.text
    # Only definitions the generated score references survive.
    import re
    prelude = plan.text.split("\\score", 1)[0]
    definitions = [line.split(" =")[0] for line in prelude.splitlines()
                   if re.match(r"^[A-Za-z_]\w* = ", line)]
    assert definitions == ["global"]
    # No leftover source wrappers.
    for wrapper in ("alphaPart", "betaPart", "pianoPart", "pianoRight"):
        assert wrapper not in plan.text


def test_mark_voice_carries_marks_on_the_singer_staff() -> None:
    plan = plan_export(FIXTURE, ExportSpec(vocal=("Beta",)), timeout=120)
    staff = plan.text[plan.text.index('instrumentName = "Beta"'):
                      plan.text.index("new PianoStaff")]
    assert '\\mark \\markup \\rounded-box "A"' in staff
    assert '\\tempo "Andante"' in staff
    # The global line is a voice in this staff, not a staff of its own.
    assert "\\new Staff \\with { \\omit Staff.Clef" not in plan.text


def test_partial_final_bars_use_plain_rests() -> None:
    from fractions import Fraction

    from komponist.core.model import Bar
    from komponist.core.ops.assign import _rest_for_bar

    partial = Bar(9, Fraction(8), Fraction(1, 4), 4, 4, partial=True)
    assert _rest_for_bar(partial).startswith("r")


def test_fragments_are_balanced_at_their_edges() -> None:
    from komponist.core.ops.export import _balance_fragment

    opened = _balance_fragment("c4( d e f~")
    assert opened.count("(") == opened.count(")")
    assert not opened.rstrip().endswith("~")
    closed = _balance_fragment("f4) g a")
    assert ")" not in closed


def test_second_voice_rests_are_hidden() -> None:
    plan = plan_export(
        FIXTURE, ExportSpec(vocal=("Alpha", "Beta")), timeout=120)
    assert "\\override Rest.transparent = ##t" in plan.text
    assert "\\override MultiMeasureRest.transparent = ##t" in plan.text


def test_quoted_lyrics_keep_their_quotes() -> None:
    quoted = FIXTURE.parent / "quoted_lyrics.ly"
    plan = plan_export(
        quoted, ExportSpec(vocal=("Singer",)), text=quoted.read_text(),
        timeout=120)
    assert plan.compile.ok
    assert '"Hello world!"' in plan.text
    assert plan.text.count('"Hello world!"') == 1
