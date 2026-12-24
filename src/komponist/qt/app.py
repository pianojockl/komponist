#!/usr/bin/env python3
"""Komponist Qt desktop app: block timeline, previews, edits, and exports.

Run:
    komponist-gui path/to/scene.ly
    python3 -m komponist.qt path/to/scene.ly
"""
from __future__ import annotations

import difflib
import logging
import os
import sys
from pathlib import Path

from PySide6.QtCore import (
    QFileSystemWatcher,
    QSettings,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QFont,
    QKeySequence,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from komponist.core.logging import (  # noqa: E402
    install_qt_message_handler,
    log_environment,
    setup_logging,
)
from komponist.core.project import assign_role, remove_role  # noqa: E402
from komponist.core.recovery import (  # noqa: E402
    RecoverySnapshot,
    clear_recovery,
    read_recovery_snapshot,
    write_recovery,
)
from komponist.core.render import text_hash  # noqa: E402
from komponist.core.save import copy_file_atomic, write_text_atomic  # noqa: E402

from . import data as D
from .common import BAR_W, LABEL_W, MIME, ROW_H, RULER_H, color
from .dialogs import (
    AddPartDialog,
    CastDialog,
    ChangeMeterDialog,
    DeleteBarsDialog,
    DuplicateBarsDialog,
    ExportDialog,
    InsertBarsDialog,
    InsertSceneDialog,
    LogDialog,
    MoveRangeDialog,
    NormalizeDialog,
    PartManagerDialog,
    RemovePartDialog,
    ReorderDialog,
    SceneLibraryDialog,
)
from .document import Document, TextCommand
from .pdf import DummyPdf, PdfPageWidget, PdfPanel
from .timeline import (
    BlockItem,
    PartLabels,
    RulerItem,
    StripWidget,
    TimelinePanel,
    TimelineView,
)
from .widgets import EmptyPdf, EmptyState, Inspector
from .workers import TaskWorker

__all__ = [
    "BAR_W", "LABEL_W", "MIME", "ROW_H", "RULER_H", "color", "TaskWorker",
    "AddPartDialog", "ChangeMeterDialog", "DeleteBarsDialog",
    "DuplicateBarsDialog", "ExportDialog", "InsertBarsDialog",
    "InsertSceneDialog", "LogDialog", "MoveRangeDialog", "NormalizeDialog",
    "PartManagerDialog", "RemovePartDialog", "ReorderDialog", "CastDialog",
    "SceneLibraryDialog", "BlockItem", "PartLabels",
    "RulerItem", "StripWidget", "TimelinePanel", "TimelineView",
    "DummyPdf", "PdfPageWidget", "PdfPanel", "EmptyPdf", "EmptyState",
    "Inspector", "Document", "TextCommand", "MainWindow",
]


class MainWindow(QMainWindow):
    loaded = Signal()

    def __init__(self):
        super().__init__()
        self.document: Document | None = None
        self.content: QWidget | None = None
        self.timeline: TimelinePanel | None = None
        self.inspector: Inspector | None = None
        self.pdf_panel = None
        self.right_splitter: QSplitter | None = None
        self.strip_holder: QVBoxLayout | None = None
        self.strip_widget: StripWidget | None = None
        self.strip_data: D.StripData | None = None
        self.worker: TaskWorker | None = None
        self.generation = 0
        self.pending_refresh = False
        self.close_on_idle = False
        self.startup_fit = False
        self.startup_lyrics = False
        self.startup_insert: Path | None = None
        self.startup_no_pdf = False
        self.settings = QSettings("Komponist", "Komponist")
        self.recent: list[str] = []
        self.cache_dir = (
            Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
            / "komponist" / "render"
        )
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(100)
        self.watched_path: Path | None = None
        self.disk_watcher = QFileSystemWatcher(self)
        self.disk_watcher.fileChanged.connect(self._disk_file_changed)
        self.recovery_timer = QTimer(self)
        self.recovery_timer.setSingleShot(True)
        self.recovery_timer.setInterval(800)
        self.recovery_timer.timeout.connect(self._write_recovery)

        self.resize(1700, 1000)
        self.setWindowTitle("Komponist")
        self._build_actions()
        self._build_menus()
        self._build_toolbar()

        self.stack = QStackedWidget()
        self.empty = EmptyState()
        self.empty.openRequested.connect(self.open_dialog)
        self.stack.addWidget(self.empty)
        self.stack.setCurrentWidget(self.empty)
        self.setCentralWidget(self.stack)

        self.disk_banner = QLabel("")
        self.disk_banner.setStyleSheet(
            "color:#6b1f1a; background:#f2b8b2; padding:2px 8px; border-radius:3px;")
        self.disk_banner.hide()
        self.statusBar().addPermanentWidget(self.disk_banner)

        self._load_recent()
        self._enable_document(False)
        self.statusBar().showMessage(
            "Open a score with File → Open (Ctrl+O), or pass one on the command line.",
            8000)
        QTimer.singleShot(0, self._offer_startup_recoveries)

    # ---- actions, menus, toolbar ----

    def _action(self, text: str, shortcut: str | None, slot, checkable: bool = False):
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if checkable:
            action.setCheckable(True)
            action.toggled.connect(slot)
        else:
            action.triggered.connect(slot)
        return action

    def _build_actions(self):
        self.action_new = self._action("&New", "Ctrl+N", self.new_document)
        self.action_open = self._action("&Open…", "Ctrl+O", self.open_dialog)
        self.action_save = self._action("&Save", "Ctrl+S", self.save)
        self.action_save_as = self._action("Save &As…", "Ctrl+Shift+S", self.save_as)
        self.action_revert = self._action("&Revert", None, self.revert)
        self.action_close = self._action("&Close", "Ctrl+W", self.close_document)
        self.action_quit = self._action("&Quit", "Ctrl+Q", self.close)

        self.action_undo = self.undo_stack.createUndoAction(self, "&Undo")
        self.action_undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.action_redo = self.undo_stack.createRedoAction(self, "&Redo")
        self.action_redo.setShortcut(QKeySequence.StandardKey.Redo)
        self.action_insert = self._action(
            "Insert from &File…", "Ctrl+Shift+I", self.insert_from_file)
        self.action_insert_bars = self._action(
            "Insert &empty bars…", "Ctrl+Shift+B", self.insert_empty_bars)
        self.action_delete_bars = self._action(
            "&Delete bars…", "Ctrl+Shift+X", self.delete_selected_bars)
        self.action_duplicate_bars = self._action(
            "D&uplicate bars…", "Ctrl+Shift+U", self.duplicate_selected_bars)
        self.action_change_meter = self._action(
            "Change &meter…", "Ctrl+Shift+Y", self.change_meter_dialog)
        self.action_add_part = self._action(
            "&Add part…", "Ctrl+Shift+A", self.add_part_dialog)
        self.action_insert_scene = self._action(
            "Insert &scene from strip…", None, self.insert_scene_from_strip)
        self.action_move_bars = self._action(
            "&Move selected bars…", "Ctrl+Shift+M", self.move_selected_bars)

        self.action_fit = self._action("Fit all", "Ctrl+0", self.fit_all)
        self.action_detail = self._action("Detail", "Ctrl+1", self.detail)
        self.action_zoom_in = self._action("Zoom in", "Ctrl++", self.zoom_in)
        self.action_zoom_out = self._action("Zoom out", "Ctrl+-", self.zoom_out)
        self.action_lyrics = self._action("Show lyrics", "Ctrl+L",
                                          self.show_lyrics, checkable=True)
        self.action_music = self._action("Show music in bars", "Ctrl+M",
                                         self.show_music, checkable=True)
        self.action_regenerate = self._action(
            "&Regenerate score", "F5", self.regenerate)
        self.action_export = self._action("&Export sheet…", "Ctrl+E", self.export_part)
        self.action_log = self._action("&Log…", "Ctrl+Shift+L",
                                       lambda: LogDialog(self).exec())

        self.action_rename = self._action("Rename part…", "Ctrl+R", self.rename_part)
        self.action_reorder = self._action("Reorder parts…", None, self.reorder_parts)
        self.action_remove_part = self._action(
            "Remove part…", None, self.remove_part_dialog)
        self.action_cast = self._action(
            "Cast && roles…", "Ctrl+Shift+G", self.cast_dialog)
        self.action_library = self._action(
            "Scene &library…", "Ctrl+Shift+B", self.library_dialog)

    def _build_menus(self):
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addAction(self.action_new)
        file_menu.addAction(self.action_open)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        self.recent_menu.setEnabled(False)
        file_menu.addSeparator()
        file_menu.addAction(self.action_save)
        file_menu.addAction(self.action_save_as)
        file_menu.addAction(self.action_revert)
        file_menu.addSeparator()
        file_menu.addAction(self.action_close)
        file_menu.addAction(self.action_quit)

        edit_menu = bar.addMenu("&Edit")
        edit_menu.addAction(self.action_undo)
        edit_menu.addAction(self.action_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.action_insert)
        edit_menu.addSeparator()
        edit_menu.addAction(self.action_insert_bars)
        edit_menu.addAction(self.action_delete_bars)
        edit_menu.addAction(self.action_duplicate_bars)
        edit_menu.addAction(self.action_change_meter)
        edit_menu.addAction(self.action_add_part)
        edit_menu.addAction(self.action_remove_part)
        edit_menu.addAction(self.action_insert_scene)
        edit_menu.addAction(self.action_move_bars)

        view_menu = bar.addMenu("&View")
        view_menu.addAction(self.action_fit)
        view_menu.addAction(self.action_detail)
        view_menu.addAction(self.action_zoom_in)
        view_menu.addAction(self.action_zoom_out)
        view_menu.addSeparator()
        view_menu.addAction(self.action_lyrics)
        view_menu.addAction(self.action_music)
        view_menu.addSeparator()
        view_menu.addAction(self.action_regenerate)
        view_menu.addAction(self.action_log)

        score_menu = bar.addMenu("&Score")
        score_menu.addAction(self.action_rename)
        score_menu.addAction(self.action_reorder)
        score_menu.addSeparator()
        score_menu.addAction(self.action_export)

        project_menu = bar.addMenu("&Project")
        project_menu.addAction(self.action_cast)
        project_menu.addAction(self.action_library)

    def _build_toolbar(self):
        toolbar = QToolBar("Main")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        for action in (self.action_fit, self.action_detail, self.action_zoom_out,
                       self.action_zoom_in, self.action_lyrics,
                       self.action_music):
            toolbar.addAction(action)
        toolbar.addSeparator()
        for action in (self.action_insert_bars, self.action_move_bars,
                       self.action_rename, self.action_reorder,
                       self.action_export,
                       self.action_regenerate, self.action_log):
            toolbar.addAction(action)
        toolbar.addSeparator()
        self.info = QLabel("")
        self.info.setStyleSheet("color:#6d685c;")
        toolbar.addWidget(self.info)

    def _enable_document(self, enabled: bool):
        for action in (self.action_save, self.action_save_as, self.action_revert,
                       self.action_close, self.action_insert, self.action_fit,
                       self.action_detail, self.action_zoom_in, self.action_zoom_out,
                       self.action_lyrics, self.action_regenerate,
                       self.action_rename, self.action_export,
                       self.action_insert_bars, self.action_delete_bars,
                       self.action_duplicate_bars, self.action_change_meter,
                       self.action_add_part, self.action_remove_part,
                       self.action_cast, self.action_library,
                       self.action_move_bars, self.action_music):
            action.setEnabled(enabled)
        self.action_insert_scene.setEnabled(
            bool(enabled and self.strip_data and self.strip_data.source))
        layout = self.document.scene.layout if self.document else None
        self.action_reorder.setEnabled(
            bool(enabled and layout and layout.entries and not layout.unknown_entries))
        self.action_undo.setEnabled(enabled and self.undo_stack.canUndo())
        self.action_redo.setEnabled(enabled and self.undo_stack.canRedo())
        self.action_new.setEnabled(True)
        self.action_open.setEnabled(True)

    # ---- recent files ----

    def _load_recent(self):
        value = self.settings.value("recentFiles", [])
        if isinstance(value, str):
            value = [value]
        self.recent = [str(item) for item in value or [] if Path(str(item)).exists()]
        self._rebuild_recent_menu()

    def _remember_recent(self, path: Path):
        entry = str(path)
        self.recent = [p for p in self.recent if p != entry]
        self.recent.insert(0, entry)
        self.recent = self.recent[:10]
        self.settings.setValue("recentFiles", self.recent)
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self):
        self.recent_menu.clear()
        self.recent_menu.setEnabled(bool(self.recent))
        for entry in self.recent:
            action = self.recent_menu.addAction(Path(entry).name)
            action.setToolTip(entry)
            action.triggered.connect(lambda checked=False, p=entry: self.open_path(Path(p)))

    # ---- opening and documents ----

    def open_dialog(self):
        start = self.settings.value("lastDir", str(Path.home()))
        name, _ = QFileDialog.getOpenFileName(
            self, "Open LilyPond score", str(start),
            "LilyPond scores (*.ly);;All files (*)")
        if name:
            self.open_path(Path(name))

    def open_path(self, path: Path, pdf: Path | None = None,
                  recovery_choice: str | None = None):
        if not self.confirm_discard():
            return
        path = Path(path).expanduser().resolve()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Could not open", f"{path}\n\n{exc}")
            return
        saved_text = text
        extra_texts: dict[Path, str] = {}
        saved_extras: dict[Path, str] = {}
        recovered = read_recovery_snapshot(path)
        if recovered is not None:
            if not self._recovery_differs(path, text, recovered):
                clear_recovery(path)
                recovered = None
            else:
                choice = recovery_choice or self._ask_recovery(path, text, recovered)
                if choice == "restore":
                    text = recovered.text
                    extra_texts = dict(recovered.extras)
                    saved_extras = dict(recovered.saved_extras)
                elif choice == "discard":
                    clear_recovery(path)
                else:
                    return
        self.settings.setValue("lastDir", str(path.parent))
        target_pdf = Path(pdf).expanduser().resolve() if pdf else path.with_suffix(".pdf")
        self._start_load(
            path, text, target_pdf, saved_text=saved_text,
            extras=extra_texts, saved_extras=saved_extras)

    def _recovery_differs(self, path: Path, disk_text: str,
                          recovered: RecoverySnapshot) -> bool:
        if recovered.text != disk_text:
            return True
        for include, text in recovered.extras.items():
            try:
                if include.read_text(encoding="utf-8") != text:
                    return True
            except OSError:
                return True
        return False

    def _ask_recovery(self, path: Path, disk_text: str,
                      recovered: RecoverySnapshot) -> str:
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved recovery copy")
        box.setIcon(QMessageBox.Question)
        box.setText(
            f"{path.name} has an unsaved recovery copy from an earlier session.")
        extra_note = ""
        if recovered.extras:
            names = ", ".join(sorted(item.name for item in recovered.extras))
            extra_note = f" plus staged edits in {names}"
        box.setInformativeText(
            f"Restore the recovery text{extra_note}, discard it and use the "
            "files on disk, or cancel?")
        diff = "".join(difflib.unified_diff(
            disk_text.splitlines(keepends=True),
            recovered.text.splitlines(keepends=True),
            fromfile=f"{path.name} (on disk)",
            tofile=f"{path.name} (recovery)",
        ))
        for include, text in sorted(recovered.extras.items()):
            try:
                disk_include = include.read_text(encoding="utf-8")
            except OSError:
                disk_include = ""
            diff += "".join(difflib.unified_diff(
                disk_include.splitlines(keepends=True),
                text.splitlines(keepends=True),
                fromfile=f"{include.name} (on disk)",
                tofile=f"{include.name} (recovery)",
            ))
        if diff:
            box.setDetailedText(diff[:20000])
        restore = box.addButton("Restore recovery", QMessageBox.AcceptRole)
        discard = box.addButton("Discard recovery", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restore:
            return "restore"
        if clicked is discard:
            return "discard"
        return "cancel"

    def _offer_startup_recoveries(self):
        if self.document is not None or self.worker is not None:
            return
        if getattr(self, "startup_score_pending", False):
            return
        seen: set[Path] = set()
        for entry in list(self.recent):
            path = Path(entry)
            if path in seen or not path.exists():
                continue
            seen.add(path)
            recovered = read_recovery_snapshot(path)
            if recovered is None:
                continue
            try:
                disk_text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if not self._recovery_differs(path, disk_text, recovered):
                clear_recovery(path)
                continue
            choice = self._ask_recovery(path, disk_text, recovered)
            if choice == "cancel":
                continue
            if choice == "discard":
                clear_recovery(path)
                continue
            self.open_path(path, recovery_choice="restore")
            return

    def _start_load(self, path: Path, text: str, pdf: Path,
                    saved_text: str | None = None, *,
                    extras: dict[Path, str] | None = None,
                    saved_extras: dict[Path, str] | None = None):
        self.startup_score_pending = False
        gen = self._next_generation()
        self._set_busy(True, f"Probing {path.name}…")
        baseline = text if saved_text is None else saved_text
        extra_texts = dict(extras or {})
        extra_baselines = dict(saved_extras or {})

        def task():
            from komponist.core.multifile import probe_with_updates
            from komponist.core.probe import probe_text

            result = (probe_with_updates(path, text, extra_texts)
                      if extra_texts else probe_text(path, text))
            scene = D.load_scene(
                path, pdf, text=text, result=result, file_texts=extra_texts)
            hotspots, pages = None, 0
            if pdf.exists():
                try:
                    hotspots, pages = D.load_hotspots(pdf)
                except Exception:
                    logging.getLogger("komponist.qt").exception(
                        "could not read PDF annotations from %s", pdf)
            return (gen, scene, hotspots, pages, baseline,
                    extra_texts, extra_baselines)

        self._run(task, f"open {path.name}", self._opened, self._failure)

    def _opened(self, payload):
        (gen, scene, hotspots, pages, saved_text,
         extra_texts, extra_baselines) = payload
        if gen != self.generation:
            return
        if self.startup_no_pdf:
            hotspots, pages = None, 0
        doc = Document(
            path=scene.path,
            text=scene.text,
            saved_text=saved_text,
            scene=scene,
            pdf=scene.pdf,
            pdf_hash=text_hash(scene.text) if hotspots is not None else None,
            extras=extra_texts,
            saved_extras=extra_baselines,
        )
        self._install_document(doc, hotspots, pages)
        if doc.dirty:
            self._schedule_recovery()
            self._status(f"Opened {doc.path.name} with restored recovery text "
                         "— save or undo your changes")

    def _next_generation(self) -> int:
        self.generation += 1
        return self.generation

    def _set_busy(self, busy: bool, message: str = ""):
        if message:
            self._status(message)
        if busy:
            for action in (self.action_new, self.action_open, self.action_save,
                           self.action_save_as, self.action_revert, self.action_close,
                           self.action_insert, self.action_insert_bars,
                           self.action_delete_bars, self.action_duplicate_bars,
                           self.action_change_meter, self.action_add_part,
                           self.action_remove_part, self.action_cast,
                           self.action_library,
                           self.action_insert_scene, self.action_move_bars,
                           self.action_fit, self.action_detail,
                           self.action_zoom_in, self.action_zoom_out,
                           self.action_lyrics, self.action_regenerate,
                           self.action_rename, self.action_reorder,
                           self.action_export, self.action_music,
                           self.action_undo, self.action_redo):
                action.setEnabled(False)
        else:
            self._enable_document(self.document is not None)

    def _run(self, task, label: str, done, failed):
        if self.worker is not None and self.worker.isRunning():
            self._status("A LilyPond job is still running; please wait.")
            return
        worker = TaskWorker(task, label)
        worker.done.connect(done)
        worker.error.connect(failed)
        # Capture the worker: a done handler may start the next job before
        # this one's `finished` signal is delivered.
        worker.finished.connect(lambda w=worker: self._worker_finished(w))
        self.worker = worker
        worker.start()

    def _worker_finished(self, worker):
        worker.deleteLater()
        if self.worker is not worker:
            return
        self.worker = None
        if self.close_on_idle:
            self.close_on_idle = False
            self.pending_refresh = False
            QTimer.singleShot(0, self.close)
            return
        self._enable_document(self.document is not None)
        if self.pending_refresh:
            self.pending_refresh = False
            self._refresh_scene()

    def _failure(self, message: str):
        self._set_busy(False)
        QMessageBox.warning(self, "LilyPond", message)
        self._status("The operation failed; see View → Log for details.")

    def _status(self, message: str):
        self.statusBar().showMessage(message, 8000)

    # ---- UI construction ----

    def _release_ui(self):
        if self.timeline is not None:
            self.timeline.view.blocks.clear()
            self.timeline.view.scene_.clear()
            self.timeline.view.ruler = None
        if self.content is not None:
            self.stack.removeWidget(self.content)
            self.content.deleteLater()
        self.content = None
        self.timeline = None
        self.inspector = None
        self.pdf_panel = None
        self.right_splitter = None
        self.strip_holder = None
        self.strip_widget = None
        self.strip_data = None
        self.document = None
        if getattr(self, "info", None) is not None:
            self.info.setText("")
        if getattr(self, "disk_banner", None) is not None:
            self.disk_banner.hide()

    def _build_content(self, doc: Document, hotspots, pages) -> QWidget:
        self.timeline = TimelinePanel(doc.scene)
        self.timeline.view.selectionChanged.connect(self._selection_changed)
        self.timeline.view.rangeDropped.connect(self._dropped)
        self.timeline.view.blockClicked.connect(self._block_clicked)
        self.inspector = Inspector()
        self.pdf_panel = self._make_pdf(doc, hotspots, pages)

        left = QWidget()
        left_layout = QVBoxLayout()
        left_layout.setContentsMargins(8, 8, 8, 8)
        left_layout.setSpacing(8)
        title = QLabel("<b>Block timeline</b> · drag a range onto another row")
        title.setStyleSheet("color:#4a4437;")
        left_layout.addWidget(title)
        self.timeline.setFixedHeight(RULER_H + len(doc.scene.parts) * ROW_H + 26)
        left_layout.addWidget(self.timeline, 0)
        self.strip_holder = QVBoxLayout()
        left_layout.addLayout(self.strip_holder)
        left_layout.addStretch(1)
        left.setLayout(left_layout)

        right = QSplitter(Qt.Vertical)
        right.addWidget(self.pdf_panel)
        right.addWidget(self.inspector)
        right.setSizes([680, 280])
        self.right_splitter = right

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([1180, 520])
        return splitter

    def _make_pdf(self, doc: Document, hotspots, pages):
        if hotspots is not None:
            panel = PdfPanel(doc.scene, doc.scene.pdf, hotspots, pages)
            panel.sourceLineClicked.connect(self._pdf_line)
            return panel
        return EmptyPdf(
            "No PDF for this score yet.\n"
            "Press “Regenerate score” (F5) to render the current source.")

    def _replace_pdf(self, panel):
        if self.right_splitter is None:
            self.pdf_panel = panel
            return
        old = self.pdf_panel
        self.right_splitter.replaceWidget(0, panel)
        self.pdf_panel = panel
        if old is not None:
            old.setParent(None)
            old.deleteLater()

    def _install_document(self, doc: Document, hotspots, pages):
        self._release_ui()
        self.pending_refresh = False
        self.document = doc
        self.undo_stack.clear()
        self.content = self._build_content(doc, hotspots, pages)
        self.stack.addWidget(self.content)
        self.stack.setCurrentWidget(self.content)
        self._enable_document(True)
        self._update_title()
        self._update_pdf_state()
        self._update_info()
        self._remember_recent(doc.path)
        self._watch_document(doc.path)
        self._refresh_disk_banner()
        self.timeline.detail()
        self.timeline.show_lyrics(self.action_lyrics.isChecked())
        self.timeline.show_music(self.action_music.isChecked())
        parts = doc.scene.parts
        first_part = next((p for p in parts if p.blocks), parts[0] if parts else None)
        if first_part is not None:
            first_bar = min(first_part.blocks) if first_part.blocks else 1
            self.timeline.view.select_range(first_part.name, first_bar, first_bar)
            self.timeline.view.show_range(first_part.name, first_bar, first_bar)
        self._status(
            f"Opened {doc.path.name} · {doc.scene.total} bars · "
            f"probe {doc.scene.probe_seconds:.1f}s")
        if self.startup_fit:
            self.timeline.fit_all()
        if self.startup_lyrics:
            self.action_lyrics.setChecked(True)
        self.startup_fit = False
        self.startup_lyrics = False
        if self.startup_insert is not None:
            path = self.startup_insert
            self.startup_insert = None
            # Let the open worker finish before starting the insert probe.
            QTimer.singleShot(0, lambda: self.insert_path(path))
        self.loaded.emit()

    def _update_info(self):
        if self.document is None:
            self.info.setText("")
            return
        scene = self.document.scene
        self.info.setText(
            f"  {scene.total} bars · {scene.lyric_count} engraved syllables · "
            f"{len(scene.marks)} marks  ")

    def _update_title(self):
        if self.document is None:
            self.setWindowTitle("Komponist")
            return
        mark = " *" if self.document.dirty else ""
        self.setWindowTitle(f"Komponist — {self.document.path.name}{mark}")

    def _update_pdf_state(self):
        if self.document is None or self.pdf_panel is None:
            return
        stale = (self.document.pdf_hash is not None
                 and self.document.pdf_hash != text_hash(self.document.text))
        self.pdf_panel.set_stale(stale)

    # ---- editing ----

    def set_text(self, text: str, candidate=None, extras=None):
        doc = self.document
        if doc is None:
            return
        new_extras = dict(doc.extras) if extras is None else dict(extras)
        if text == doc.text and new_extras == doc.extras:
            return
        self._next_generation()
        doc.text = text
        doc.extras = new_extras
        if doc.dirty:
            self._schedule_recovery()
        else:
            self._cancel_recovery()
        self._update_title()
        self._update_pdf_state()
        self._refresh_disk_banner()
        if candidate is not None:
            scene = D.load_scene(
                doc.path, doc.pdf, text=text, result=candidate,
                file_texts=doc.extras)
            self._apply_scene(scene)
            self._update_pdf_state()
            self._status("Edit applied in memory · PDF stale — press Regenerate")
        else:
            self._refresh_scene()
        self._update_actions()

    def apply_plan(self, updated: str, label: str, candidate=None, *,
                   extra_updates: dict[Path, str] | None = None,
                   original_files: dict[Path, str] | None = None):
        doc = self.document
        if doc is None:
            return
        updates = dict(doc.extras)
        for path, text in (extra_updates or {}).items():
            resolved = Path(path).resolve()
            if resolved == doc.path.resolve():
                continue
            if resolved not in doc.saved_extras:
                baseline = (original_files or {}).get(resolved)
                if baseline is None:
                    try:
                        baseline = resolved.read_text(encoding="utf-8")
                    except OSError:
                        baseline = ""
                doc.saved_extras[resolved] = baseline
            if text == doc.saved_extras[resolved]:
                updates.pop(resolved, None)
            else:
                updates[resolved] = text
        self.undo_stack.push(TextCommand(
            self, doc.text, updated, label, candidate,
            before_extras=dict(doc.extras), after_extras=updates))

    def apply_operation(self, plan, label: str):
        self.apply_plan(
            plan.updated, label, getattr(plan, "candidate", None),
            extra_updates=getattr(plan, "file_updates", None),
            original_files=getattr(plan, "original_files", None))

    def _refresh_scene(self):
        doc = self.document
        if doc is None:
            return
        if self.worker is not None and self.worker.isRunning():
            self.pending_refresh = True
            return
        gen = self._next_generation()
        path, text, pdf = doc.path, doc.text, doc.pdf
        self._status("Re-probing the edited source…")

        extras = dict(doc.extras)

        def task():
            from komponist.core.multifile import probe_with_updates
            from komponist.core.probe import probe_text

            result = (probe_with_updates(path, text, extras)
                      if extras else probe_text(path, text))
            return gen, D.load_scene(
                path, pdf, text=text, result=result, file_texts=extras)

        self._run(task, "re-probe", self._refreshed, self._refresh_failed)

    def _refreshed(self, payload):
        gen, scene = payload
        if gen != self.generation or self.document is None:
            return
        self._apply_scene(scene)
        self._update_pdf_state()
        self._status("Source updated · PDF stale — press Regenerate")

    def _refresh_failed(self, message):
        self._set_busy(False)
        QMessageBox.warning(self, "Re-probe failed", message)

    def _apply_scene(self, scene: D.SceneData):
        doc = self.document
        if doc is None or self.timeline is None:
            return
        selected = self.timeline.view.selected_range()
        doc.scene = scene
        self.timeline.view.set_data(scene)
        self.timeline.labels.parts = scene.parts
        self.timeline.labels.setFixedHeight(RULER_H + len(scene.parts) * ROW_H)
        self.timeline.labels.update()
        self.timeline.setFixedHeight(RULER_H + len(scene.parts) * ROW_H + 26)
        self._update_info()
        self._update_actions()
        self.inspector.setHtml(
            "<p style='color:#8a8478'>Source updated. Select a block to inspect it.</p>")
        if selected:
            part, first, last = selected
            if any(p.name == part for p in scene.parts):
                self.timeline.view.select_range(part, first, min(last, scene.total))

    def _update_actions(self):
        self._enable_document(self.document is not None)
        self.action_undo.setEnabled(self.undo_stack.canUndo())
        self.action_redo.setEnabled(self.undo_stack.canRedo())

    # ---- external changes, file watching, recovery ----

    def _watch_document(self, path: Path | None):
        files = self.disk_watcher.files()
        if files:
            self.disk_watcher.removePaths(files)
        self.watched_path = Path(path).resolve() if path is not None else None
        if self.watched_path is not None and self.watched_path.exists():
            self.disk_watcher.addPath(str(self.watched_path))

    def _disk_file_changed(self, _path: str):
        if (self.watched_path is not None and self.watched_path.exists()
                and str(self.watched_path) not in self.disk_watcher.files()):
            self.disk_watcher.addPath(str(self.watched_path))
        self._refresh_disk_banner()

    def _refresh_disk_banner(self):
        doc = self.document
        if doc is None:
            self.disk_banner.hide()
            return
        try:
            disk_text = doc.path.read_text(encoding="utf-8")
        except OSError:
            self.disk_banner.setText("Score file is missing on disk")
            self.disk_banner.show()
            return
        if disk_text != doc.saved_text:
            self.disk_banner.setText(
                "Changed on disk — Save will ask before overwriting")
            self.disk_banner.show()
        else:
            self.disk_banner.hide()

    def _ask_external_change(self, doc: Document, disk_text: str) -> str:
        box = QMessageBox(self)
        box.setWindowTitle("Changed on disk")
        box.setIcon(QMessageBox.Warning)
        box.setText(
            f"{doc.path.name} changed on disk since it was opened or last saved.")
        box.setInformativeText(
            "Overwrite the disk file with your working text, reload the disk "
            "version, or cancel?")
        diff = "".join(difflib.unified_diff(
            doc.text.splitlines(keepends=True),
            disk_text.splitlines(keepends=True),
            fromfile="working text",
            tofile=f"{doc.path.name} (on disk)",
        ))
        if diff:
            box.setDetailedText(diff[:20000])
        overwrite = box.addButton("Overwrite disk", QMessageBox.DestructiveRole)
        reload_button = box.addButton("Reload from disk", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite:
            return "overwrite"
        if clicked is reload_button:
            return "reload"
        return "cancel"

    def _schedule_recovery(self):
        if self.document is not None and self.document.dirty:
            self.recovery_timer.start()

    def _cancel_recovery(self):
        self.recovery_timer.stop()

    def _write_recovery(self):
        doc = self.document
        if doc is None or not doc.dirty:
            return
        try:
            write_recovery(
                doc.path, doc.text,
                extras=doc.extras, saved_extras=doc.saved_extras)
        except OSError:
            logging.getLogger("komponist.qt").exception(
                "could not write recovery copy for %s", doc.path)

    # ---- saving ----

    def _copy_regenerated_pdf(self, doc: Document, target: Path) -> Path | None:
        """Copy a current regenerated PDF next to the score; return its backup."""
        if doc.regenerated is None or doc.pdf_hash != text_hash(doc.text):
            return None
        if doc.regenerated.resolve() == target.resolve():
            doc.pdf = target
            return None
        backup = copy_file_atomic(doc.regenerated, target, backup=True)
        doc.regenerated = target
        doc.pdf = target
        return backup

    def save(self) -> bool:
        doc = self.document
        if doc is None:
            return False
        try:
            disk_text = doc.path.read_text(encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Could not save", str(exc))
            return False
        if disk_text != doc.saved_text:
            choice = self._ask_external_change(doc, disk_text)
            if choice == "reload":
                clear_recovery(doc.path)
                self._cancel_recovery()
                self._start_load(doc.path, disk_text,
                                 doc.pdf or doc.path.with_suffix(".pdf"),
                                 saved_text=disk_text)
                self.undo_stack.clear()
                return False
            if choice != "overwrite":
                return False
        for extra_path, saved in doc.saved_extras.items():
            if doc.extras.get(extra_path) == saved:
                continue
            try:
                disk_extra = extra_path.read_text(encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "Could not save", str(exc))
                return False
            if disk_extra != saved:
                QMessageBox.warning(
                    self, "Included file changed on disk",
                    f"{extra_path.name} changed on disk since it was read; "
                    "reopen the score and re-run the edit before saving.")
                return False
        if not doc.dirty:
            if (doc.regenerated is not None
                    and doc.regenerated.resolve() != doc.path.with_suffix(".pdf").resolve()):
                try:
                    pdf_backup = self._copy_regenerated_pdf(
                        doc, doc.path.with_suffix(".pdf"))
                except OSError as exc:
                    QMessageBox.warning(self, "Could not save the PDF", str(exc))
                    return False
                self._status(
                    "PDF written next to the score"
                    + (f" · backup {pdf_backup.name}" if pdf_backup else ""))
            else:
                self._status("No changes to save.")
            return True
        extra_backups: list[Path] = []
        try:
            backup = write_text_atomic(doc.path, doc.text, backup=True)
            for extra_path, text in sorted(doc.extras.items()):
                saved = doc.saved_extras.get(extra_path)
                if saved == text:
                    continue
                made = write_text_atomic(extra_path, text, backup=True)
                if made is not None:
                    extra_backups.append(made)
                doc.saved_extras[extra_path] = text
            pdf_backup = self._copy_regenerated_pdf(
                doc, doc.path.with_suffix(".pdf"))
            doc.saved_text = doc.text
        except OSError as exc:
            QMessageBox.warning(self, "Could not save", str(exc))
            return False
        clear_recovery(doc.path)
        self._cancel_recovery()
        self._watch_document(doc.path)
        self._update_title()
        self._update_pdf_state()
        self._remember_recent(doc.path)
        self._refresh_disk_banner()
        message = f"Saved {doc.path.name}"
        if backup is not None:
            message += f" · backup {backup.name}"
        if extra_backups:
            message += f" · {len(extra_backups)} included file(s) saved"
        if pdf_backup is not None:
            message += f" · PDF backup {pdf_backup.name}"
        self._status(message)
        return True

    def save_as(self) -> bool:
        doc = self.document
        if doc is None:
            return False
        if any(text != doc.saved_extras.get(path)
               for path, text in doc.extras.items()):
            QMessageBox.information(
                self, "Save as",
                "Included-file edits are staged; save them to their files "
                "first, then use Save As for the main score.")
            return False
        start = str(doc.path)
        name, _ = QFileDialog.getSaveFileName(
            self, "Save score as", start,
            "LilyPond scores (*.ly);;All files (*)")
        if not name:
            return False
        target = Path(name).expanduser()
        if target.suffix.lower() != ".ly":
            target = target.with_suffix(".ly")
        pdf_target = target.with_suffix(".pdf")
        current_pdf = (doc.regenerated is not None
                       and doc.pdf_hash == text_hash(doc.text))
        old_path = doc.path
        try:
            backup = write_text_atomic(target, doc.text, backup=True)
            self._copy_regenerated_pdf(doc, pdf_target)
            doc.path = target
            doc.saved_text = doc.text
            doc.scene.path = target
            doc.scene.pdf = pdf_target
            doc.pdf = pdf_target
            if not current_pdf and doc.pdf_hash is not None:
                doc.pdf_hash = None
                self._replace_pdf(EmptyPdf(
                    "Saved. The displayed PDF belonged to the previous file.\n"
                    "Press “Regenerate score” (F5) to render this source."))
        except OSError as exc:
            QMessageBox.warning(self, "Could not save", str(exc))
            return False
        self.settings.setValue("lastDir", str(target.parent))
        self._remember_recent(target)
        clear_recovery(old_path)
        clear_recovery(target)
        self._cancel_recovery()
        self._watch_document(target)
        self._update_title()
        self._update_pdf_state()
        self._refresh_disk_banner()
        message = f"Saved as {target.name}"
        if backup is not None:
            message += f" · backup {backup.name}"
        self._status(message)
        return True

    def revert(self):
        doc = self.document
        if doc is None:
            return
        if not self.confirm_discard():
            return
        try:
            text = doc.path.read_text(encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Could not reload", str(exc))
            return
        clear_recovery(doc.path)
        self._cancel_recovery()
        self._start_load(doc.path, text, doc.pdf or doc.path.with_suffix(".pdf"),
                         saved_text=text)
        self.undo_stack.clear()

    # ---- document lifecycle ----

    def new_document(self):
        if not self.confirm_discard():
            return
        if self.document is not None:
            clear_recovery(self.document.path)
            self._cancel_recovery()
        self._watch_document(None)
        self._release_ui()
        self.undo_stack.clear()
        self.stack.setCurrentWidget(self.empty)
        self._update_title()
        self._enable_document(False)
        self._status("New workspace · open a score to begin.")

    def close_document(self):
        self.new_document()

    def confirm_discard(self) -> bool:
        doc = self.document
        if doc is None or not doc.dirty:
            return True
        choice = QMessageBox.warning(
            self, "Unsaved changes",
            f"{doc.path.name} has unsaved changes.\nSave before continuing?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
            QMessageBox.Save)
        if choice == QMessageBox.Save:
            return self.save()
        if choice == QMessageBox.Discard:
            clear_recovery(doc.path)
            self._cancel_recovery()
            return True
        return False

    # ---- regeneration ----

    def regenerate(self):
        doc = self.document
        if doc is None:
            return
        self._set_busy(True, "Rendering the current source with LilyPond…")
        path, text, cache = doc.path, doc.text, self.cache_dir

        def task():
            pdf = D.render_preview(path, text, cache)
            hotspots, pages = D.load_hotspots(pdf)
            return doc, pdf, hotspots, pages

        self._run(task, "regenerate PDF", self._regenerated, self._failure)

    def _regenerated(self, payload):
        doc, pdf, hotspots, pages = payload
        if doc is not self.document:
            return
        doc.regenerated = pdf
        doc.pdf_hash = text_hash(doc.text)
        panel = PdfPanel(doc.scene, pdf, hotspots, pages)
        panel.sourceLineClicked.connect(self._pdf_line)
        self._replace_pdf(panel)
        self._set_busy(False)
        self._update_pdf_state()
        state = "unsaved changes" if doc.dirty else "saved source"
        self._status(f"Regenerated PDF from {state} · {pdf.name}")

    # ---- insert panel ----

    def insert_from_file(self):
        if self.document is None:
            return
        start = self.settings.value("lastInsertDir", str(Path.home()))
        name, _ = QFileDialog.getOpenFileName(
            self, "Insert from file", str(start),
            "LilyPond scores (*.ly);;All files (*)")
        if not name:
            return
        path = Path(name).expanduser().resolve()
        self.settings.setValue("lastInsertDir", str(path.parent))
        self.insert_path(path)

    def insert_path(self, path: Path):
        self._set_busy(True, f"Loading insert source {path.name}…")

        def task():
            return D.load_strip(path)

        self._run(task, f"insert {path.name}", self._strip_loaded, self._insert_failed)

    def _strip_loaded(self, strip: D.StripData):
        self._set_busy(False)
        self.strip_data = strip
        self._show_strip(strip)
        if self.document is not None:
            self._update_actions()
        self._status(
            f"Insert source {strip.title}: {strip.total} bars, {len(strip.rows)} parts "
            "loaded; select bars and choose Insert into score")

    def _insert_failed(self, message):
        self._set_busy(False)
        QMessageBox.warning(self, "Could not load insert", message)

    def _show_strip(self, strip: D.StripData):
        if self.strip_holder is None:
            return
        while self.strip_holder.count():
            item = self.strip_holder.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 0)
        label = QLabel(
            f"<b>Insert source</b> · {strip.title} · {strip.total} bars · "
            f"{strip.meter} · select source bars to insert")
        label.setStyleSheet("color:#4a4437;")
        insert = QPushButton("Insert into score…")
        insert.setToolTip("Preview splicing the selected donor bars into the target score")
        insert.setEnabled(strip.source is not None)
        insert.clicked.connect(self.insert_scene_from_strip)
        normalize = QPushButton("Normalize…")
        if strip.source is not None:
            normalize.clicked.connect(
                lambda: NormalizeDialog(self, strip).exec())
        else:
            normalize.setEnabled(False)
        remove = QPushButton("Remove")
        remove.clicked.connect(self._clear_strip)
        row.addWidget(label)
        row.addStretch(1)
        row.addWidget(insert)
        row.addWidget(normalize)
        row.addWidget(remove)
        self.strip_holder.addWidget(header)
        self.strip_widget = StripWidget(strip)
        self.strip_holder.addWidget(self.strip_widget)
        if self.strip_widget.strip.total:
            self.strip_widget.select_bars(1, self.strip_widget.strip.total)

    def _clear_strip(self):
        if self.strip_holder is not None:
            while self.strip_holder.count():
                item = self.strip_holder.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.deleteLater()
        self.strip_widget = None
        self.strip_data = None
        if self.document is not None:
            self._update_actions()
        self._status("Insert source closed.")

    # ---- dialogs ----

    def rename_part(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range()
        part_name = selected[0] if selected else (
            self.document.scene.parts[0].name if self.document.scene.parts else None)
        part = next((p for p in self.document.scene.parts if p.name == part_name), None)
        if part is None:
            return
        dialog = PartManagerDialog(self, self.document.scene, part)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Rename part"))
        dialog.exec()

    def reorder_parts(self):
        if self.document is None:
            return
        dialog = ReorderDialog(self, self.document.scene)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Reorder parts"))
        dialog.exec()

    def export_part(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        selected_part = selected[0] if selected else None
        ExportDialog(self, self.document.scene, selected_part).exec()

    def insert_empty_bars(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        after = selected[2] if selected else self.document.scene.total
        dialog = InsertBarsDialog(self, self.document.scene, after_bar=after)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Insert empty bars"))
        dialog.exec()

    def delete_selected_bars(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        if selected is not None:
            _part, first, last = selected
        else:
            first, last = 1, max(1, self.document.scene.total)
        dialog = DeleteBarsDialog(self, self.document.scene, first, last)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Delete bars"))
        dialog.exec()

    def duplicate_selected_bars(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        if selected is not None:
            _part, first, last = selected
        else:
            first = last = 1
        after = last if first <= last <= self.document.scene.total else 1
        dialog = DuplicateBarsDialog(
            self, self.document.scene, first, last, after)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Duplicate bars"))
        dialog.exec()

    def change_meter_dialog(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        if selected is not None:
            _part, first, last = selected
        else:
            first, last = 1, 1
        dialog = ChangeMeterDialog(self, self.document.scene, first, last)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Change meter"))
        dialog.exec()

    def add_part_dialog(self):
        if self.document is None:
            return
        after_part = None
        selected = self.timeline.view.selected_range() if self.timeline else None
        if selected is not None:
            after_part = selected[0]
        dialog = AddPartDialog(self, self.document.scene, after_part)
        dialog.applied.connect(self._apply_add_part)
        dialog.exec()

    def _apply_add_part(self, plan):
        if self.document is None:
            return
        self.apply_operation(plan, f"Add part {plan.display_name}")
        if plan.role:
            try:
                assign_role(
                    self.document.path, plan.display_name, plan.role,
                    voice_type=plan.voice_type)
            except OSError as exc:
                self._status(f"Could not record cast role: {exc}")

    def remove_part_dialog(self):
        if self.document is None:
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        part_name = selected[0] if selected else None
        dialog = RemovePartDialog(self, self.document.scene, part_name)
        dialog.applied.connect(self._apply_remove_part)
        dialog.exec()

    def _apply_remove_part(self, plan):
        if self.document is None:
            return
        self.apply_operation(plan, f"Remove part {plan.part_name}")
        try:
            if remove_role(self.document.path, plan.part_name):
                self._status(
                    f"Removed part {plan.part_name} and its cast role")
        except OSError as exc:
            self._status(f"Could not update project cast: {exc}")

    def cast_dialog(self):
        if self.document is None:
            return
        dialog = CastDialog(self, self.document.scene)
        if dialog.exec() == QDialog.Accepted:
            self._status("Project cast and roles saved")
            self._update_info()

    def library_dialog(self):
        if self.document is None:
            return
        SceneLibraryDialog(self, self.document.scene).exec()

    def move_selected_bars(self):
        if self.document is None or self.timeline is None:
            return
        selected = self.timeline.view.selected_range()
        if selected is None:
            parts = self.document.scene.parts
            if not parts:
                return
            selected = (parts[0].name, 1, 1)
        source, first, last = selected
        total = max(1, self.document.scene.total)
        length = last - first + 1
        if last + length <= total:
            target_start = last + 1
        elif first - length >= 1:
            target_start = first - length
        else:
            target_start = 1
        dialog = MoveRangeDialog(
            self, self.document.scene, source, first, last, source, target_start)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Move bars"))
        dialog.exec()

    def insert_scene_from_strip(self):
        if self.document is None or self.strip_data is None:
            return
        if self.strip_data.source is None:
            QMessageBox.information(
                self, "Insert scene",
                "This strip was not loaded from a LilyPond file.")
            return
        selected = self.timeline.view.selected_range() if self.timeline else None
        after = selected[2] if selected else self.document.scene.total
        bars = (self.strip_widget.selected_bars()
                if self.strip_widget is not None else None)
        first, last = bars if bars else (1, self.strip_data.total)
        try:
            dialog = InsertSceneDialog(
                self, self.document.scene, self.strip_data,
                after_bar=after, source_first=first, source_last=last)
        except ValueError as exc:
            QMessageBox.warning(self, "Insert scene", str(exc))
            return
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Insert scene"))
        dialog.exec()

    # ---- view ----

    def fit_all(self):
        if self.timeline:
            self.timeline.fit_all()

    def detail(self):
        if self.timeline:
            self.timeline.detail()

    def zoom_in(self):
        if self.timeline:
            self.timeline.view.zoom_in()

    def zoom_out(self):
        if self.timeline:
            self.timeline.view.zoom_out()

    def show_lyrics(self, value: bool):
        if self.timeline:
            self.timeline.show_lyrics(value)

    def show_music(self, value: bool):
        if self.timeline:
            self.timeline.show_music(value)

    # ---- timeline / PDF events ----

    def _selection_changed(self):
        if self.document is None or self.timeline is None:
            return
        selected = self.timeline.view.selected_range()
        if not selected:
            return
        part, first, last = selected
        self.inspector.show_block(part, first, last, self.document.scene)
        part_data = next((p for p in self.document.scene.parts if p.name == part), None)
        block = part_data.blocks.get(first) if part_data else None
        if block is not None and self.pdf_panel is not None:
            if block.anchors:
                line, column = block.anchors[0]
                self.pdf_panel.show_source(line, column)
            elif block.lines:
                self.pdf_panel.show_source(block.lines[0])

    def _block_clicked(self, part: str, bar: int):
        if self.document:
            self.inspector.show_block(part, bar, bar, self.document.scene)

    def _dropped(self, source: str, start: int, end: int,
                 target: str, target_start: int):
        if self.document is None:
            return
        dialog = MoveRangeDialog(self, self.document.scene, source, start, end,
                                 target, target_start)
        dialog.applied.connect(
            lambda plan: self.apply_operation(plan, "Move bars"))
        dialog.exec()

    def _pdf_line(self, line: int, column: int | None = None):
        doc = self.document
        if doc is None:
            return
        if doc.pdf_hash is not None and doc.pdf_hash != text_hash(doc.text):
            self._status("The PDF is older than the source; press Regenerate first.")
            return
        hit = None
        if column is not None:
            hit = doc.scene.line_col_to_block.get((line, column))
        if hit is None:
            hit = doc.scene.line_to_block.get(line)
        if not hit:
            self._status(f"Source line {line} is not a note/lyric anchor")
            return
        part, bar = hit
        self.timeline.view.select_range(part, bar, bar)
        self.timeline.view.show_range(part, bar, bar)
        self.inspector.show_block(part, bar, bar, doc.scene)
        self.pdf_panel.show_source(line, column)

    # ---- shutdown ----

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.close_on_idle = True
            self._status("LilyPond is still running; closing when it finishes…")
            event.ignore()
            return
        if not self.confirm_discard():
            self.close_on_idle = False
            event.ignore()
            return
        if self.document is not None and not self.document.dirty:
            clear_recovery(self.document.path)
            self._cancel_recovery()
        self._watch_document(None)
        self._release_ui()
        super().closeEvent(event)


def screenshot(window: MainWindow, path: str):
    window.grab().save(path)
    window.close()
    app = QApplication.instance()

    def quit_when_idle():
        worker = getattr(window, "worker", None)
        if worker is not None and worker.isRunning():
            QTimer.singleShot(150, quit_when_idle)
            return
        app.quit()

    QTimer.singleShot(150, quit_when_idle)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--score", type=Path,
                        default=os.environ.get("KOMPONIST_SCORE"))
    parser.add_argument("--pdf", type=Path,
                        default=os.environ.get("KOMPONIST_PDF"))
    parser.add_argument("--insert-score", type=Path,
                        default=os.environ.get("KOMPONIST_INSERT_SCORE"))
    parser.add_argument("--screenshot", default=None)
    parser.add_argument("--no-pdf", action="store_true")
    parser.add_argument("--fit", action="store_true")
    parser.add_argument("--lyrics", action="store_true")
    parser.add_argument("--verbose", action="store_true",
                        help="mirror debug logs to stderr")
    parser.add_argument("--log-dir", type=Path, default=None,
                        help="write debug logs here instead of the default state directory")
    args = parser.parse_args()

    setup_logging(log_dir=args.log_dir, console=args.verbose, debug=args.verbose)
    install_qt_message_handler()
    log_environment(["komponist-qt", *sys.argv[1:]])

    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setFont(QFont("Sans", 9))
    window = MainWindow()
    window.startup_fit = args.fit
    window.startup_lyrics = args.lyrics
    window.startup_insert = (Path(args.insert_score).expanduser()
                             if args.insert_score else None)
    window.startup_no_pdf = args.no_pdf

    score = Path(args.score).expanduser() if args.score else None
    pdf = Path(args.pdf).expanduser() if args.pdf else None
    if score is not None and not score.exists():
        print(f"Score not found: {score}", file=sys.stderr)
        return 2

    if args.screenshot and score is not None:
        window.loaded.connect(
            lambda: QTimer.singleShot(1500, lambda: screenshot(window, args.screenshot)))
    elif args.screenshot:
        QTimer.singleShot(400, lambda: screenshot(window, args.screenshot))

    window.show()
    if score is not None:
        window.startup_score_pending = True
        QTimer.singleShot(0, lambda: window.open_path(score, pdf))
    sys.exit(app.exec())


if __name__ == "__main__":
    sys.exit(main())
