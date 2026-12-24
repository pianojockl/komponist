#!/usr/bin/env python3
"""Headless smoke test for the Qt desktop app.

    QT_QPA_PLATFORM=offscreen python3 -m komponist.qt.smoke \
        --score path/to/scene.ly [--insert-score path/to/insert-scene.ly] \
        [--include-score path/to/include-main.ly] \
        [--polymetric-score path/to/polymetric.ly]

It checks timeline selection/drop behavior, source strip pad/clip, structural
and export dialogs, project cast/library dialogs, staged include-file edits,
undo/redo/save, and optional polymetric row placement.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QApplication

from . import app as S
from . import data as D

MIME = S.MIME
RUN = 4


def free_range(scene: D.SceneData):
    """Find a source run of notes and a target part silent over the same bars."""
    for source in scene.parts:
        bars = sorted(b for b, block in source.blocks.items() if block.count > 0)
        for i in range(len(bars) - RUN + 1):
            start = bars[i]
            if bars[i + RUN - 1] - start + 1 != RUN:
                continue
            for target in scene.parts:
                if target is source:
                    continue
                if all(target.blocks.get(b) is None or target.blocks[b].count == 0
                       for b in range(start, start + RUN)):
                    return source, target, start
    return None


def occupied_bar(scene: D.SceneData, target: D.PartData, start: int):
    for bar in sorted(target.blocks):
        if target.blocks[bar].count and bar + RUN - 1 <= scene.total:
            return bar
    return None


def wait_for(predicate, timeout: float = 120.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def dialog_checks(scene: D.SceneData) -> None:
    """Exercise the structural-edit, export, cast and library dialogs."""
    add = S.AddPartDialog(None, scene)
    add.name.setText("SmokeFlute")
    add.preview()
    assert wait_for(lambda: add.plan is not None and add.worker is None), (
        f"add-part preview failed: {add.status.text()}")
    assert add.plan.compile.ok
    add.close()
    QApplication.processEvents()
    print("dialog: add-part preview OK")

    delete = S.DeleteBarsDialog(None, scene, 1, 1)
    assert wait_for(lambda: delete.plan is not None and delete.worker is None), (
        f"delete preview failed: {delete.status.text()}")
    assert delete.plan.compile.ok
    delete.close()
    QApplication.processEvents()
    print("dialog: delete-bars preview OK")

    duplicate = S.DuplicateBarsDialog(None, scene, 1, 1, 2)
    assert wait_for(
        lambda: duplicate.plan is not None and duplicate.worker is None), (
        f"duplicate preview failed: {duplicate.status.text()}")
    assert duplicate.plan.compile.ok
    duplicate.close()
    QApplication.processEvents()
    print("dialog: duplicate-bars preview OK")

    meter = S.ChangeMeterDialog(None, scene, 1, 1)
    meter.numerator_spin.setValue(2)
    meter.denominator_spin.setValue(2)
    assert wait_for(lambda: meter.plan is not None and meter.worker is None), (
        f"meter preview failed: {meter.status.text()}")
    assert meter.plan.compile.ok
    meter.close()
    QApplication.processEvents()
    print("dialog: change/rebar-meter preview OK")

    remove = S.RemovePartDialog(None, scene, "Target")
    assert wait_for(lambda: remove.plan is not None and remove.worker is None), (
        f"remove-part preview failed: {remove.status.text()}")
    assert remove.plan.compile.ok
    remove.close()
    QApplication.processEvents()
    print("dialog: remove-part preview OK")

    export = S.ExportDialog(None, scene)
    export._set_roles({"Source": "Vocal", "Target": "Omit"})
    export.piano.setChecked(False)
    export.transpose.setText("d")
    export.remove_tags.setText("unused")
    export.preview()
    assert wait_for(lambda: export.plan is not None and export.worker is None), (
        f"export preview failed: {export.status.text()}")
    assert export.plan.compile.ok
    assert "\\transpose c d" in export.plan.text
    assert "\\removeWithTag #'unused" in export.plan.text
    export.close()
    QApplication.processEvents()
    print("dialog: export transpose/tag preview OK")


def polymetric_checks(path: Path) -> None:
    scene = D.load_scene(path)
    assert scene.independent_timing, "polymetric fixture lost independent timing"
    view = S.TimelineView()
    view.set_data(scene)
    view.resize(1000, 320)
    view.show()
    QApplication.processEvents()
    triple_two = view.blocks[("Triple", 2)].pos().x()
    duple_two = view.blocks[("Duple", 2)].pos().x()
    assert abs(triple_two - 0.75 * view.bar_w) < 1.0, triple_two
    assert abs(duple_two - view.bar_w) < 1.0, duple_two
    assert view.ruler is not None
    assert abs(view.scene_.sceneRect().width()
               - 3.0 * view.bar_w) < 1.0
    view.blocks.clear()
    view.scene_.clear()
    view.ruler = None
    view.close()
    QApplication.processEvents()
    print("timeline: polymetric per-row moments OK")


def include_checks(main_path: Path) -> None:
    from komponist.core.ops.delete import plan_delete_bars

    with tempfile.TemporaryDirectory(prefix="komponist-smoke-include-") as tmp:
        folder = Path(tmp)
        main = folder / main_path.name
        include = folder / "include_voice.ily"
        shutil.copy2(main_path, main)
        source_include = main_path.parent / "include_voice.ily"
        shutil.copy2(source_include, include)
        window = S.MainWindow()
        window.resize(1100, 760)
        window.show()
        window.open_path(main)
        assert wait_for(lambda: window.document is not None), (
            "include score did not open")
        doc = window.document
        plan = plan_delete_bars(main, 2, 2, text=doc.text)
        assert include.resolve() in plan.file_updates
        staged = plan.file_updates[include.resolve()]
        window.apply_operation(plan, "smoke include edit")
        assert wait_for(
            lambda: doc.extras.get(include.resolve()) == staged
            and window.worker is None), "include edit was not staged"
        window.undo_stack.undo()
        assert wait_for(
            lambda: not doc.dirty and include.resolve() not in doc.extras
            and window.worker is None), "include undo failed"
        window.undo_stack.redo()
        assert wait_for(
            lambda: doc.extras.get(include.resolve()) == staged
            and window.worker is None), "include redo failed"
        assert window.save(), "saving staged include edit failed"
        assert include.read_text(encoding="utf-8") == staged
        assert not doc.dirty
        window.close()
        QApplication.processEvents()
    print("document: include-file staging, undo, redo, save OK")


def project_dialog_checks(score: Path) -> None:
    from komponist.core.project import (
        assign_role,
        load_project,
        register_scene,
    )

    with tempfile.TemporaryDirectory(prefix="komponist-smoke-project-") as tmp:
        target = Path(tmp) / score.name
        shutil.copy2(score, target)
        register_scene(target, target)
        assign_role(target, "Source", "Singer")
        scene = D.load_scene(target)
        cast = S.CastDialog(None, scene)
        assert cast.table.rowCount() >= 2
        for row in range(cast.table.rowCount()):
            if cast.table.item(row, 0).text() == "Source":
                cast.table.item(row, 1).setText("Lead")
        cast.save_cast()
        cast.close()
        assert load_project(target).member_for("Source").role == "Lead"
        library = S.SceneLibraryDialog(None, scene)
        assert library.scene_list.count() == 1
        library.close()
        QApplication.processEvents()
    print("dialog: cast editor and scene library OK")


def document_checks(score: Path) -> None:
    """Open through the window, apply an in-memory reorder, then undo it."""
    from komponist.core.ops.reorder import plan_reorder

    window = S.MainWindow()
    window.resize(1200, 800)
    window.show()
    window.open_path(score)
    assert wait_for(lambda: window.document is not None), "document did not open"
    doc = window.document
    assert not doc.dirty, "fresh document should be clean"
    assert doc.scene.total > 0
    layout = doc.scene.layout
    if layout is None or len(layout.entries) < 2:
        print("document: opened, reorder not available for this score")
        window.close()
        QApplication.processEvents()
        return

    by_part = layout.by_part()
    names = [by_part[e.part].display if e.part in by_part else e.part
             for e in layout.entries]
    plan = plan_reorder(score, list(reversed(names)), text=doc.text)
    window.apply_plan(plan.updated, "smoke reorder")
    assert wait_for(lambda: doc.dirty and window.worker is None), "reorder not applied"
    assert window.undo_stack.canUndo()
    window.undo_stack.undo()
    assert wait_for(lambda: not doc.dirty and window.worker is None), "undo failed"
    print("document: open, in-memory reorder, undo OK")
    window.close()
    QApplication.processEvents()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--score", type=Path,
                        default=os.environ.get("KOMPONIST_SCORE"))
    parser.add_argument("--insert-score", type=Path,
                        default=os.environ.get("KOMPONIST_INSERT_SCORE"))
    parser.add_argument("--include-score", type=Path,
                        default=os.environ.get("KOMPONIST_INCLUDE_SCORE"))
    parser.add_argument("--polymetric-score", type=Path,
                        default=os.environ.get("KOMPONIST_POLYMETRIC_SCORE"))
    args = parser.parse_args()
    if not args.score:
        print("Pass --score path/to/scene.ly", file=sys.stderr)
        return 2
    score = Path(args.score).expanduser()
    if not score.exists():
        print(f"Score not found: {score}", file=sys.stderr)
        return 2

    os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="komponist-smoke-"))
    app = QApplication(sys.argv[:1])
    scene = D.load_scene(score)
    view = S.TimelineView()
    view.set_data(scene)
    view.resize(1100, 420)
    view.show()
    app.processEvents()

    found = free_range(scene)
    assert found, "fixture has no source run with a silent target range"
    source, target, start = found
    end = start + RUN - 1
    view.select_range(source.name, start, end)
    selected = view.selected_range()
    assert selected == (source.name, start, end), selected
    print("selection:", selected)

    payload = {"part": source.name, "start": start, "end": end}
    mime = QMimeData()
    mime.setData(MIME, json.dumps(payload).encode())
    row = scene.parts.index(target)
    x = (start - 1) * view.bar_w + view.bar_w / 2
    y = view.ruler_h + row * view.row_h + view.row_h / 2
    pos = view.mapFromScene(QPointF(x, y))

    move = QDragMoveEvent(QPointF(pos), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    view.dragMoveEvent(move)
    assert move.isAccepted(), "drop on a silent target range should be accepted"
    print(f"drag over {target.name} {start}: accepted")

    got = []
    view.rangeDropped.connect(lambda *a: got.append(a))
    drop = QDropEvent(QPointF(pos), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
    view.dropEvent(drop)
    assert got == [(source.name, start, end, target.name, start)], got
    print("drop signal:", got[0])

    bad = occupied_bar(scene, target, start)
    if bad is not None:
        x = (bad - 1) * view.bar_w + view.bar_w / 2
        pos_bad = view.mapFromScene(QPointF(x, y))
        event = QDragMoveEvent(QPointF(pos_bad), Qt.MoveAction, mime, Qt.LeftButton, Qt.NoModifier)
        view.dragMoveEvent(event)
        assert not event.isAccepted(), "drop on an occupied range must be rejected"
        print(f"drag over occupied {target.name} {bad}: rejected")

    view.blocks.clear()
    view.scene_.clear()
    view.ruler = None
    view.close()

    if args.insert_score:
        strip = D.load_strip(Path(args.insert_score).expanduser())
        widget = S.StripWidget(strip)
        short = next((r for r in strip.rows if r.length < strip.total), None)
        if short:
            widget.pad()
            row = strip.rows.index(short)
            assert widget.table.item(row, strip.total - 1).text() == "·"
            print(f"strip pad: {short.name} got a bar-{strip.total} rest")
        widget.reset()
        widget.clip()
        widget.clip()  # confirm
        extra = widget.extra
        row = strip.rows.index(extra)
        assert widget.table.item(row, strip.extra_bar - 1).text() == ""
        print(f"strip clip: {extra.name} bar {strip.extra_bar} removed after confirmation")
        widget.close()

    dialog_checks(scene)
    project_dialog_checks(score)
    if args.include_score:
        include_checks(Path(args.include_score).expanduser())
    if args.polymetric_score:
        polymetric_checks(Path(args.polymetric_score).expanduser())

    document_checks(score)

    app.processEvents()
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
