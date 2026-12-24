from __future__ import annotations

import os
import shutil
from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core import cache, recovery
from komponist.core.lilypond import Diagnostic, diagnostics, new_diagnostics
from komponist.core.lyrics import syllables
from komponist.core.probe import (
    ProbeError,
    _fraction,
    probe_text,
    run_probe,
)
from komponist.core.save import prune_backups, write_text_atomic
from komponist.core.scene import analyse_scene
from komponist.core.source import SourceError
from komponist.core.validate import compile_checked

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
INCLUDE_MAIN = FIXTURES / "include_voice_main.ly"
SHIFT = FIXTURES / "shift.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def test_probe_events_and_lyrics_carry_their_include_file() -> None:
    result = run_probe(INCLUDE_MAIN)
    included = (FIXTURES / "include_voice.ily").resolve()
    assert INCLUDE_MAIN.resolve() in result.files
    assert included in result.files
    notes = next(part.notes for part in result.parts if part.staff == "Beta")
    assert notes and all(event.file == included for event in notes)
    assert result.lyrics and all(lyric.file == included for lyric in result.lyrics)
    assert result.lyrics[0].staff == "Beta"


def test_token_for_refuses_positions_from_another_file() -> None:
    analysis = analyse_scene(INCLUDE_MAIN)
    main = analysis.workspace.main.source
    included_unit, _start, _end = analysis.workspace.definition("betaVoice")
    note = included_unit.source.tokens
    events = next(row.part for row in analysis.rows
                  if row.name == "Beta").events
    note_event = next(event for event in events
                      if event.kind == "note" and event.file is not None)
    assert main.token_for(note_event) is None
    assert included_unit.source.token_for(note_event) is not None
    assert note


def test_probe_fraction_rejects_non_rational_values() -> None:
    assert _fraction("1.5") == Fraction(3, 2)
    with pytest.raises(ProbeError, match="non-rational"):
        _fraction("1.2.3")
    with pytest.raises(ProbeError, match="non-rational"):
        _fraction("not-a-number")


def test_probe_cache_hits_and_invalidates_on_include_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KOMPONIST_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.delenv("KOMPONIST_NO_CACHE", raising=False)
    score = tmp_path / "main.ly"
    include = tmp_path / "inc.ily"
    include.write_text(
        'incVoice = \\relative c\' { c4 d e f | }\n'
        'incLyrics = \\lyricmode { one two three four }\n', encoding="utf-8")
    score.write_text(
        '\\version "2.26.0"\n\\include "inc.ily"\n'
        'part = << \\new Staff \\with { instrumentName = "Inc" } '
        '{ \\incVoice } \\addlyrics { \\incLyrics } >>\n'
        '\\score { \\part \\layout { } }\n', encoding="utf-8")

    first = probe_text(score, score.read_text(encoding="utf-8"))
    assert cache.cache_dir().is_dir()
    calls = []
    original = probe_text.__globals__["_probe_uncached"]

    def counting(path, text, timeout):
        calls.append(str(path))
        return original(path, text, timeout)

    monkeypatch.setitem(probe_text.__globals__, "_probe_uncached", counting)
    second = probe_text(score, score.read_text(encoding="utf-8"))
    assert calls == []
    assert [e.pitch for e in second.parts[0].notes] == [
        e.pitch for e in first.parts[0].notes]

    include.write_text(
        'incVoice = \\relative c\' { d4 e f g | }\n'
        'incLyrics = \\lyricmode { one two three four }\n', encoding="utf-8")
    third = probe_text(score, score.read_text(encoding="utf-8"))
    assert len(calls) == 1
    assert third.parts[0].notes[0].pitch == first.parts[0].notes[0].pitch + 2


def test_compile_checked_rejects_new_warnings() -> None:
    original = SHIFT.read_text(encoding="utf-8")
    updated = original.replace("c4 d e f |", "c4 d e f g |", 1)
    with pytest.raises(SourceError, match="new warnings"):
        compile_checked(SHIFT, original, updated, timeout=120)


def test_diagnostics_compare_multiset_by_message() -> None:
    stderr = (
        "-:10:1: warning: bar check failed at: 1/4\n"
        "-:20:1: warning: bar check failed at: 2/4\n"
        "warning: something else\n"
    )
    found = diagnostics(stderr)
    assert len(found) == 3
    assert new_diagnostics([], found) == found
    assert len(new_diagnostics(found, found)) == 0
    assert new_diagnostics(found, found + [Diagnostic("warning", "new")]) == [
        Diagnostic("warning", "new")]


def test_lyrics_tokenizer_handles_quotes_skips_and_set() -> None:
    snippet = (
        'one two "quo ted" Ver -- git __ tert % comment\n'
        '\\skip 4 _ _ \\set stanza = "1." la\n'
    )
    assert syllables(snippet) == [
        "one", "two", "quo ted", "Ver", "git", "tert", "la"]


def test_scene_lyrics_and_not_engraved_are_token_based() -> None:
    quoted = analyse_scene(FIXTURES / "quoted_lyrics.ly")
    singer = quoted.rows[0]
    assert [block.lyrics for block in singer.blocks.values()] == [
        ["Hello world!", "la", "la", "la"]]
    export = analyse_scene(FIXTURES / "export.ly")
    beta = next(row for row in export.rows if row.name == "Beta")
    assert beta.not_engraved == ["hö", "re"]


def test_recovery_roundtrip_and_clear(tmp_path: Path) -> None:
    score = tmp_path / "scene.ly"
    score.write_text("saved", encoding="utf-8")
    target = recovery.write_recovery(score, "unsaved")
    assert target.exists()
    assert recovery.read_recovery(score) == "unsaved"
    assert recovery.list_recoveries(tmp_path) == [target]
    info = recovery.recovery_info(score)
    assert info is not None and info["path"] == str(target)
    assert recovery.clear_recovery(score)
    assert recovery.read_recovery(score) is None


def test_backup_prune_keeps_newest_and_drops_old(tmp_path: Path) -> None:
    import time

    score = tmp_path / "scene.ly"
    score.write_text("one", encoding="utf-8")
    backup = write_text_atomic(score, "new", backup=True)
    assert backup is not None
    directory = backup.parent
    now = time.time()
    backups = [backup]
    for index in range(3):
        extra = directory / f"extra-{index}-scene.ly"
        extra.write_text(str(index), encoding="utf-8")
        os.utime(extra, (now - 30 * (index + 1), now - 30 * (index + 1)))
        backups.append(extra)
    os.utime(backup, (now, now))
    removed = prune_backups(directory, keep=2, max_age_days=30)
    assert len(list(directory.iterdir())) == 2
    assert removed == 2
    assert backup.exists()


def test_recovery_roundtrip_with_pending_include_edits(tmp_path: Path) -> None:
    score = tmp_path / "scene.ly"
    include = tmp_path / "shared.ily"
    score.write_text("main", encoding="utf-8")
    include.write_text("old include", encoding="utf-8")
    target = recovery.write_recovery(
        score, "unsaved main",
        extras={include: "new include"},
        saved_extras={include: "old include"})
    raw = target.read_text(encoding="utf-8")
    assert '"format": "komponist-recovery"' in raw
    assert '"path": "shared.ily"' in raw
    snapshot = recovery.read_recovery_snapshot(score)
    assert snapshot is not None
    assert snapshot.text == "unsaved main"
    assert snapshot.extras == {include.resolve(): "new include"}
    assert snapshot.saved_extras == {include.resolve(): "old include"}
    assert recovery.read_recovery(score) == "unsaved main"

    # Pending edits equal to the saved baseline stay in the plain-text format.
    recovery.write_recovery(
        score, "plain", extras={include: "old include"},
        saved_extras={include: "old include"})
    plain = recovery.read_recovery_snapshot(score)
    assert plain is not None and plain.text == "plain"
    assert plain.extras == {}
    assert recovery.clear_recovery(score)
