from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from komponist.core.model import build_scene
from komponist.core.ops.normalize import plan_normalize, plan_shift_start
from komponist.core.probe import probe_text

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "normalize.ly"
SHIFT_FIXTURE = Path(__file__).parent / "fixtures" / "synthetic" / "shift.ly"

pytestmark = pytest.mark.skipif(
    shutil.which("lilypond") is None, reason="LilyPond is not installed"
)


def _text() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def _row(plan, part: str):
    return next(row for row in plan.rows if row.part == part)


def test_rows_report_their_extents() -> None:
    plan = plan_normalize(FIXTURE, 6, text=_text(), allow_note_loss=True)
    assert {row.part: row.old_bars for row in plan.rows} == {
        "Alpha": 2, "Berta": 7, "Carla": 7, "Dora": 6, "Eva": 0,
    }
    assert all(row.old_first_content == 1 for row in plan.rows
               if row.part not in ("Dora", "Eva"))
    assert _row(plan, "Dora").old_first_content == 6


def test_pad_follows_the_meter_map() -> None:
    text = _text()
    plan = plan_normalize(FIXTURE, 6, text=text, allow_note_loss=True)
    alpha = _row(plan, "Alpha")
    assert alpha.action == "pad"
    assert alpha.added_bars == 4
    # Bars 3-6 are 3/4: one rest per bar after a single meter change.
    assert "\\time 3/4 R2. R2. R2. R2." in plan.updated
    # Planning never touches the file.
    assert FIXTURE.read_text(encoding="utf-8") == text


def test_pad_beyond_the_grid_continues_the_last_meter() -> None:
    plan = plan_normalize(FIXTURE, 8, text=_text(), allow_note_loss=True)
    assert any("continue the last meter (3/4)" in warning
               for warning in plan.warnings)
    assert _row(plan, "Alpha").new_bars == 8
    assert _row(plan, "Dora").new_bars == 8


def test_clip_of_a_rest_only_bar_is_safe() -> None:
    plan = plan_normalize(FIXTURE, 6, text=_text(), allow_note_loss=True)
    berta = _row(plan, "Berta")
    assert berta.action == "clip"
    assert berta.removed_bars == 1
    assert berta.removed_notes == []
    assert berta.removed_syllables == []


def test_clip_of_notes_is_refused_without_confirmation() -> None:
    from komponist.core.source import SourceError

    with pytest.raises(SourceError) as refused:
        plan_normalize(FIXTURE, 6, text=_text(), allow_note_loss=False)
    assert "Carla: clipping to 6 bars removes 3 note event(s)" in str(refused.value)


def test_clip_of_notes_proceeds_with_confirmation() -> None:
    plan = plan_normalize(FIXTURE, 6, text=_text(), allow_note_loss=True)
    carla = _row(plan, "Carla")
    block = plan.source.block_span("carlaVoice")
    body = plan.source.text[block[0]:block[1]]
    bar7 = next(line for line in body.splitlines() if "b4 c d" in line)
    lost_line = f"line {plan.source.line_of(block[0] + body.index(bar7))}"
    assert carla.action == "clip"
    # Three notes on one source line: one entry per event.
    assert carla.removed_notes == [lost_line] * 3
    # Three engraved syllables of the removed bar go with the notes.
    assert len(carla.removed_syllables) == 3
    assert all(row.new_bars == 6 for row in plan.rows)


def test_default_target_is_the_longest_row() -> None:
    plan = plan_normalize(FIXTURE, text=_text(), allow_note_loss=True)
    assert plan.target_bars == 7
    actions = {row.part: row.action for row in plan.rows}
    assert actions == {"Alpha": "pad", "Berta": "none", "Carla": "none",
                       "Dora": "pad", "Eva": "pad"}


def test_shift_left_trims_leading_rests_only() -> None:
    text = SHIFT_FIXTURE.read_text(encoding="utf-8")
    plan = plan_shift_start(SHIFT_FIXTURE, "Beta", 1, text=text)
    change = plan.rows[0]
    assert change.action == "shift"
    assert change.old_first_content == 3
    assert change.new_first_content == 1
    assert change.new_bars == 2
    scene = build_scene(probe_text(SHIFT_FIXTURE, plan.updated))
    beta = next(part for part in scene.parts if part.staff == "Beta")
    notes = [event for event in beta.events if event.kind == "note"]
    assert len(notes) == 5          # e f g a, c moved, nothing lost
    assert notes[0].moment == 0     # the row now starts at bar 1
    assert SHIFT_FIXTURE.read_text(encoding="utf-8") == text


def test_shift_left_restores_the_boundary_meter() -> None:
    text = SHIFT_FIXTURE.read_text(encoding="utf-8")
    plan = plan_shift_start(SHIFT_FIXTURE, "Beta", 1, text=text)
    block = plan.source.block_span("betaVoice")
    head = plan.updated[block[0]:block[0] + 160]
    assert "R1 |" not in head
    assert "e4 f g a" in head
    assert "\\time 4/4" in head


def test_shift_right_pads_and_shift_back_trims() -> None:
    text = SHIFT_FIXTURE.read_text(encoding="utf-8")
    right = plan_shift_start(SHIFT_FIXTURE, "Alpha", 3, text=text)
    assert "\\time 4/4 R1 R1 " in right.updated
    # Beta roundtrip: pull the entrance forward, then push it back.
    early = plan_shift_start(SHIFT_FIXTURE, "Beta", 1, text=text)
    head = early.updated[early.updated.find("betaVoice"):
                         early.updated.find("betaLyrics")]
    assert "R1" not in head
    assert "e4 f g a" in head
    late = plan_shift_start(SHIFT_FIXTURE, "Beta", 2, text=early.updated)
    assert late.source.text == early.updated
    head = late.updated[late.updated.find("betaVoice"):
                        late.updated.find("betaLyrics")]
    assert "\\time 4/4 R1 " in head


def test_shift_never_touches_sounding_content() -> None:
    text = SHIFT_FIXTURE.read_text(encoding="utf-8")
    for part, target in (("Beta", 1), ("Alpha", 3), ("Beta", 4)):
        plan = plan_shift_start(SHIFT_FIXTURE, part, target, text=text)
        scene = build_scene(probe_text(SHIFT_FIXTURE, plan.updated))
        row = next(p for p in scene.parts if p.staff == part)
        before = next(p for p in build_scene(probe_text(SHIFT_FIXTURE, text)).parts
                      if p.staff == part)
        after_notes = [e for e in row.events if e.kind == "note"]
        before_notes = [e for e in before.events if e.kind == "note"]
        assert len(after_notes) == len(before_notes)
        assert [e.pitch for e in after_notes] == [e.pitch for e in before_notes]


def test_shift_across_a_meter_change_is_refused() -> None:
    from komponist.core.source import SourceError

    with pytest.raises(SourceError, match="new warnings"):
        plan_shift_start(FIXTURE, "Alpha", 3, text=_text())


def test_empty_reserved_staff_gets_the_right_rests() -> None:
    plan = plan_normalize(FIXTURE, 6, text=_text(), allow_note_loss=True)
    eva = _row(plan, "Eva")
    assert eva.old_bars == 0
    assert eva.action == "pad"
    assert eva.new_bars == 6
    start = plan.updated.find("evaVoice")
    body = plan.updated[start:plan.updated.find("evaPart")]
    assert "\\time 4/4 R1 R1" in body
    assert "\\time 3/4 R2. R2. R2. R2." in body
