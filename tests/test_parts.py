from __future__ import annotations

from pathlib import Path

from komponist.core.parts import discover

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "assign.ly"


def test_discovers_parts_voices_and_score_order() -> None:
    layout = discover(FIXTURE.read_text(encoding="utf-8"))
    assert [(b.display, b.part, b.voice, b.lyric) for b in layout.bindings] == [
        ("Source", "sourcePart", "sourceVoice", "sourceLyrics"),
        ("Target", "targetPart", "targetVoice", "targetLyrics"),
    ]
    assert [entry.part for entry in layout.entries] == ["sourcePart", "targetPart"]
    assert layout.block is not None
    assert layout.unknown_entries is False


def test_chordmode_braces_do_not_swallow_following_parts() -> None:
    """python-ly closes a \\chordmode brace as SequentialEnd, not CloseBracket."""
    text = (
        '\\version "2.26.0"\n'
        "chords = \\chordmode {\n  \\global\n}\n"
        "singer = \\relative c' {\n  c1\n}\n"
        "singerLyrics = \\lyricmode { la }\n"
        "singerPart = <<\n"
        '  \\new Staff \\with { instrumentName = "Singer" } { \\singer }\n'
        "  \\addlyrics { \\singerLyrics }\n"
        ">>\n"
        "\\score { << \\singerPart >> }\n"
    )
    layout = discover(text)
    assert [(b.display, b.part, b.voice, b.lyric) for b in layout.bindings] == [
        ("Singer", "singerPart", "singer", "singerLyrics"),
    ]
    assert [entry.part for entry in layout.entries] == ["singerPart"]


def test_part_without_instrument_name_uses_its_variable() -> None:
    text = (
        '\\version "2.26.0"\n'
        "piano = \\relative c' { c1 }\n"
        "pianoPart = \\new PianoStaff <<\n"
        '  \\new Staff = "right" \\piano\n'
        '  \\new Staff = "left" { \\clef bass \\piano }\n'
        ">>\n"
        "\\score { << \\pianoPart >> }\n"
    )
    layout = discover(text)
    assert len(layout.bindings) == 1
    binding = layout.bindings[0]
    assert binding.part == "pianoPart"
    assert binding.display == "Piano"
    assert binding.voices == ("piano",)
    assert binding.instrument_token is None
