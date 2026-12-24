"""Property tests over the private score corpus.

The corpus lives in tests/fixtures/private/testscores (gitignored); this file
discovers scores dynamically so no private names appear in the public tree.
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import pytest

from komponist.core.model import build_scene
from komponist.core.ops.assign import plan_assign_range
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.ops.insert import (
    _active_bindings,
    plan_insert_bars,
    plan_insert_scene,
)
from komponist.core.probe import probe_text, run_probe
from komponist.core.source import SourceError
from komponist.core.workspace import load_workspace

CORPUS = Path(__file__).parent / "fixtures" / "private" / "testscores"
SCORES = sorted(CORPUS.glob("*.ly")) if CORPUS.is_dir() else []

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not SCORES, reason="private score corpus is absent"),
    pytest.mark.skipif(
        not __import__("shutil").which("lilypond"),
        reason="LilyPond is not installed",
    ),
]


def _notes(result, staff: str) -> list[tuple]:
    part = next((part for part in result.parts if part.staff == staff), None)
    if part is None:
        return []
    return sorted((event.moment, event.duration, event.pitch)
                  for event in part.notes)


def _in_range(entries: list[tuple], start: Fraction, end: Fraction) -> list[tuple]:
    return sorted(entry for entry in entries if start <= entry[0] < end)


def _shifted(entries: list[tuple], moment: Fraction, shift: Fraction) -> list[tuple]:
    return sorted(
        (m + shift if m >= moment else m, d, p) for m, d, p in entries
    )


@pytest.fixture(scope="module")
def corpus_data():
    data = []
    for score in SCORES:
        try:
            probe = run_probe(score, timeout=120)
        except Exception as exc:  # pragma: no cover - surfaced by the test below
            pytest.fail(f"{score.name}: probe failed: {exc}")
        data.append((score, probe, build_scene(probe), load_workspace(score)))
    return data


def test_every_corpus_score_probes_to_a_scene(corpus_data) -> None:
    assert len(corpus_data) >= 1
    for score, probe, scene, workspace in corpus_data:
        assert probe.bars, score.name
        assert scene.bars, score.name
        assert not scene.has_errors, f"{score.name}: {scene.issues}"
        assert workspace.layout.bindings, score.name


def test_random_empty_bar_insertions_preserve_music(corpus_data) -> None:
    successes = 0
    trials = 0
    for score, probe, scene, _workspace in corpus_data:
        if len(scene.bars) > 50:
            continue
        text = score.read_text(encoding="utf-8")
        n = len(scene.bars)
        for attempt in range(2):
            after = max(1, min(n, 1 + (attempt * n) // 3))
            numerator, denominator = ((5, 8) if attempt == 1 else (None, None))
            trials += 1
            try:
                plan = plan_insert_bars(
                    score, after, count=1, numerator=numerator,
                    denominator=denominator, timeout=120, text=text,
                    result=probe,
                )
            except SourceError:
                # Ties, tuplet interiors, partial bars and repeated passages
                # are refused instead of corrupting the score.
                assert score.read_text(encoding="utf-8") == text
                continue
            successes += 1
            assert plan.compile.ok
            candidate = probe_text(score, plan.updated, timeout=120)
            candidate_scene = build_scene(candidate)
            assert len(candidate_scene.bars) == n + 1
            inserted_bar = candidate_scene.bars[after]
            expected_meter = (
                (numerator, denominator)
                if numerator is not None
                else (scene.bars[after - 1].numerator,
                      scene.bars[after - 1].denominator)
            )
            assert (inserted_bar.numerator, inserted_bar.denominator) == expected_meter
            insertion_moment = (
                scene.bars[after - 1].start + scene.bars[after - 1].duration)
            shift = plan.inserted_duration
            for part in probe.parts:
                before = _notes(probe, part.staff)
                after_notes = _notes(candidate, part.staff)
                assert after_notes == _shifted(before, insertion_moment, shift), (
                    score.name, part.staff, after)
            before_marks = [(m.label, m.moment) for m in probe.marks]
            after_marks = [(m.label, m.moment) for m in candidate.marks]
            expected_marks = sorted(
                (label, m + shift if m >= insertion_moment else m)
                for label, m in before_marks
            )
            assert sorted(after_marks) == expected_marks, score.name
            assert score.read_text(encoding="utf-8") == text
    assert trials > 0
    assert successes >= 5, f"only {successes} insertions succeeded out of {trials}"


def test_random_assign_between_parts(corpus_data) -> None:
    successes = 0
    for score, probe, scene, workspace in corpus_data:
        if successes >= 2:
            break
        if len(scene.bars) > 60:
            continue
        bindings = [
            binding for binding in _active_bindings(workspace)
            if len(binding.voices) == 1 and binding.voice
        ]
        found = False
        for source in bindings:
            for target in bindings:
                if source.display == target.display:
                    continue
                for bar_index in range(1, min(4, len(scene.bars)) + 1):
                    bar = scene.bars[bar_index - 1]
                    start, end = bar.start, bar.start + bar.duration
                    source_notes = _in_range(_notes(probe, source.display), start, end)
                    target_notes = _in_range(_notes(probe, target.display), start, end)
                    if not source_notes or target_notes:
                        continue
                    target_part_events = next(
                        (p.events for p in probe.parts
                         if p.staff == target.display), [])
                    if not any(
                        e.kind == "rest" and e.moment <= start < e.moment + (e.duration or 0)
                        for e in target_part_events
                    ):
                        continue
                    try:
                        plan = plan_assign_range(
                            score, source.display, target.display,
                            source.voice, target.voice,
                            source.lyric, target.lyric,
                            bar_index, bar_index, timeout=120,
                        )
                    except SourceError:
                        continue
                    assert plan.compile.ok
                    candidate = probe_text(score, plan.updated, timeout=120)
                    assert _in_range(_notes(candidate, source.display), start, end) == []
                    assert _in_range(_notes(candidate, target.display), start, end) == sorted(
                        source_notes)
                    assert plan.candidate is not None
                    assert plan.candidate.lengths.get(source.voice) == \
                        probe.lengths.get(source.voice)
                    assert plan.candidate.lengths.get(target.voice) == \
                        probe.lengths.get(target.voice)
                    successes += 1
                    found = True
                    break
                if found:
                    break
            if found:
                break
    assert successes >= 1


def test_moving_a_range_forward_or_backward_within_one_part(corpus_data) -> None:
    successes = 0
    for score, probe, scene, workspace in corpus_data:
        if successes >= 1:
            break
        if len(scene.bars) > 60:
            continue
        bindings = [
            binding for binding in _active_bindings(workspace)
            if len(binding.voices) == 1 and binding.voice
        ]
        found = False
        for binding in bindings:
            notes = _notes(probe, binding.display)
            for src_index in range(len(scene.bars)):
                for dst_index in range(len(scene.bars)):
                    if src_index == dst_index:
                        continue
                    src = scene.bars[src_index]
                    dst = scene.bars[dst_index]
                    if (src.duration != dst.duration
                            or (src.numerator, src.denominator)
                            != (dst.numerator, dst.denominator)):
                        continue
                    src_notes = _in_range(
                        notes, src.start, src.start + src.duration)
                    dst_notes = _in_range(
                        notes, dst.start, dst.start + dst.duration)
                    if not src_notes or dst_notes:
                        continue
                    part_events = next(
                        (p.events for p in probe.parts
                         if p.staff == binding.display), [])
                    if not any(
                        e.kind == "rest" and e.moment <= dst.start < e.moment + (e.duration or 0)
                        for e in part_events
                    ):
                        continue
                    try:
                        plan = plan_assign_range(
                            score, binding.display, binding.display,
                            binding.voice, binding.voice,
                            binding.lyric, binding.lyric,
                            src_index + 1, src_index + 1,
                            target_first_bar=dst_index + 1, timeout=120,
                        )
                    except SourceError:
                        continue
                    assert plan.compile.ok
                    candidate = probe_text(score, plan.updated, timeout=120)
                    assert _in_range(
                        _notes(candidate, binding.display),
                        src.start, src.start + src.duration) == []
                    delta = dst.start - src.start
                    assert _in_range(
                        _notes(candidate, binding.display),
                        dst.start, dst.start + dst.duration) == sorted(
                        (m + delta, d, p) for m, d, p in src_notes)
                    assert plan.candidate.lengths.get(binding.voice) == \
                        probe.lengths.get(binding.voice)
                    successes += 1
                    found = True
                    break
                if found:
                    break
            if found:
                break
    assert successes >= 1


def test_export_sheets_for_corpus_parts(corpus_data) -> None:
    exported = 0
    for score, probe, scene, workspace in corpus_data:
        active = _active_bindings(workspace)
        by_display: dict[str, int] = {}
        for binding in active:
            by_display[binding.display] = by_display.get(binding.display, 0) + 1
        for binding in active:
            if by_display[binding.display] != 1:
                continue
            plan = plan_export(
                score, ExportSpec(instrument=binding.display), timeout=120,
                result=probe)
            assert plan.compile.ok
            assert plan.text.startswith('\\version "2.')
            assert '\\header { title =' in plan.text
            assert plan.text.count("\\score {") == 1
            # The generated sheet carries the source score's bar grid and
            # rehearsal marks even when the part expression did not include
            # the shared structure voice itself.
            assert plan.candidate is not None
            made = build_scene(plan.candidate)
            assert [(b.numerator, b.denominator, b.duration)
                    for b in made.bars] == [
                (b.numerator, b.denominator, b.duration) for b in scene.bars
            ], f"{score.name}: {binding.display} bar grid changed"
            assert {(m.label, m.moment) for m in probe.marks} <= {
                (m.label, m.moment) for m in plan.candidate.marks
            }, f"{score.name}: {binding.display} lost a rehearsal mark"
            exported += 1
    assert exported >= 10

def test_condensed_piano_vocal_sheet_on_multi_singer_score(corpus_data) -> None:
    vocal_sheets = 0
    combined_sheets = 0
    for score, probe, _scene, workspace in corpus_data:
        active = _active_bindings(workspace)
        by_display: dict[str, int] = {}
        for binding in active:
            by_display[binding.display] = by_display.get(binding.display, 0) + 1
        singers = [
            binding for binding in active
            if binding.lyrics and by_display[binding.display] == 1
        ]
        if len(singers) < 2:
            continue
        names = tuple(binding.display for binding in singers)
        try:
            vocal_only = plan_export(
                score, ExportSpec(vocal=names, piano=False), timeout=120,
                result=probe)
        except SourceError as exc:
            # Scores with irregular multi-voice overlaps can produce bar-check
            # or mid-measure warnings; the A6 gate refuses them instead of
            # emitting an unverified sheet.
            assert "new warnings" in str(exc)
        else:
            assert vocal_only.compile.ok
            assert "\\new Lyrics" in vocal_only.text, score.name
            assert "\\time" in vocal_only.text
            vocal_sheets += 1
        others = [
            binding for binding in active
            if not binding.lyrics and by_display[binding.display] == 1
        ]
        if not others:
            continue
        try:
            plan = plan_export(
                score,
                ExportSpec(
                    instrument=others[0].display,
                    vocal_reduction=names,
                    chords=True,
                ),
                timeout=120,
                result=probe,
            )
        except SourceError as exc:
            assert "new warnings" in str(exc)
            continue
        assert plan.compile.ok
        assert "\\new Lyrics" in plan.text, score.name
        assert "\\new StaffGroup" in plan.text
        combined_sheets += 1
    assert vocal_sheets >= 1
    assert combined_sheets >= 1

def test_insert_scene_between_matching_corpus_parts(corpus_data) -> None:
    successes = 0
    attempts = 0
    for target_score, _target_probe, target_scene, target_ws in corpus_data:
        target_active = _active_bindings(target_ws)
        for source_score, _source_probe, source_scene, source_ws in corpus_data:
            if attempts >= 6:
                break
            if source_score == target_score:
                continue
            source_active = _active_bindings(source_ws)
            target_names = {b.display for b in target_active
                            if b.voice and not b.lyrics}
            source_names = [b for b in source_active
                            if b.voice and not b.lyrics]
            mapping = {}
            for binding in source_names:
                if binding.display in target_names:
                    mapping[binding.display] = binding.display
            if not mapping:
                continue
            if len(target_scene.bars) < 2 or len(source_scene.bars) < 2:
                continue
            # Need a full 4/4 source bar after the first; try converging bars.
            source_bar = next((
                i for i in range(1, min(4, len(source_scene.bars))) if (
                    (source_scene.bars[i].numerator, source_scene.bars[i].denominator)
                    == (4, 4)
                    and source_scene.bars[i].duration == Fraction(1))
            ), None)
            if source_bar is None:
                continue
            target_after = next((
                i for i in range(1, min(3, len(target_scene.bars))) if (
                    target_scene.bars[i - 1].duration == 1)
            ), None)
            if target_after is None:
                continue
            attempts += 1
            try:
                plan = plan_insert_scene(
                    target_score, target_after, source_score,
                    source_bar + 1, source_bar + 1,
                    mapping=mapping, timeout=120,
                )
            except SourceError:
                continue
            assert plan.compile.ok
            candidate = probe_text(target_score, plan.updated, timeout=120)
            assert len(build_scene(candidate).bars) == \
                len(target_scene.bars) + 1
            successes += 1
            break
        if successes >= 1:
            break
    assert successes >= 1


def test_failed_operations_never_modify_the_source(tmp_path: Path) -> None:
    score = SCORES[0]
    original = score.read_bytes()
    with pytest.raises(SourceError):
        plan_insert_bars(score, 0, timeout=120)
    with pytest.raises(SourceError):
        plan_insert_scene(
            score, 1, score, 1, 1, mapping={"NoSuchPart": "NoSuchPart"},
            timeout=120,
        )
    assert score.read_bytes() == original
