from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import (
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from komponist.core.logging import current_log_path, latest_log, tail
from komponist.core.ops.export import ExportSpec, plan_export
from komponist.core.ops.normalize import plan_normalize
from komponist.core.render import render_text
from komponist.core.save import copy_file_atomic, write_text_atomic

from . import data as D
from .workers import TaskWorker


class PartManagerDialog(QDialog):
    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData, part: D.PartData):
        super().__init__(parent)
        self.scene_data = scene_data
        self.part = part
        self.plan = None
        self.worker = None
        binding = part.binding
        self.old_voice = binding.voice if binding and binding.voice else ""
        self.old_lyrics = binding.lyric if binding and binding.lyric else ""
        self.old_name = part.name

        self.setWindowTitle(f"Rename part · {part.name}")
        self.voice = QLineEdit(self.old_voice)
        self.voice.setEnabled(bool(self.old_voice))
        self.voice.setPlaceholderText("voice identifier (not discovered)")
        self.lyrics = QLineEdit(self.old_lyrics)
        self.lyrics.setEnabled(bool(self.old_lyrics))
        self.lyrics.setPlaceholderText("lyrics identifier (not discovered)")
        self.name = QLineEdit(self.old_name)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(620, 280)

        form = QFormLayout()
        form.addRow("Voice identifier", self.voice)
        form.addRow("Lyrics identifier", self.lyrics)
        form.addRow("Staff display name", self.name)

        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(760, 520)

    def preview(self):
        from komponist.core.ops.rename import DisplayChange, plan_rename

        renames = []
        voice = self.voice.text().strip()
        if self.old_voice and voice and voice != self.old_voice:
            renames.append((self.old_voice, voice))
        lyrics = self.lyrics.text().strip()
        if self.old_lyrics and lyrics and lyrics != self.old_lyrics:
            renames.append((self.old_lyrics, lyrics))
        display = []
        name = self.name.text().strip()
        if name and name != self.old_name:
            display.append(DisplayChange("instrumentName", self.old_name, name))
        if not renames and not display:
            self.status.setText("Nothing to change.")
            self.apply_button.setEnabled(False)
            return
        if self.worker is not None and self.worker.isRunning():
            return
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.status.setText("Compiling the rename…")

        def task():
            return plan_rename(self.scene_data.path, renames, display,
                               text=self.scene_data.text)

        self.worker = TaskWorker(task, f"rename {self.old_name}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, plan):
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = "\n".join(plan.warnings)
        self.status.setText("Preview ready. LilyPond accepted the result." +
                            (f"\n{warnings}" if warnings else ""))
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.apply_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText(message)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still compiling; please wait a moment.")
            event.ignore()
            return
        super().closeEvent(event)


class MoveRangeDialog(QDialog):
    """Preview moving a selected bar range between parts or within one part."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 source: str, first: int, last: int,
                 target: str, target_start: int):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        names = [part.name for part in scene_data.parts]
        total = max(1, scene_data.total)
        self.setWindowTitle(f"Move bars · {source} {first}–{last}")

        self.source_combo = QComboBox()
        self.source_combo.addItems(names)
        if source in names:
            self.source_combo.setCurrentText(source)
        self.target_combo = QComboBox()
        self.target_combo.addItems(names)
        if target in names:
            self.target_combo.setCurrentText(target)
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, total)
        self.first_spin.setValue(max(1, min(total, first)))
        self.last_spin = QSpinBox()
        self.last_spin.setRange(1, total)
        self.last_spin.setValue(max(1, min(total, last)))
        self.target_spin = QSpinBox()
        self.target_spin.setRange(1, total)
        self.target_spin.setValue(max(1, min(total, target_start)))

        form = QFormLayout()
        form.addRow("Source part", self.source_combo)
        form.addRow("Source bars", self._pair(self.first_spin, self.last_spin))
        form.addRow("Target part", self.target_combo)
        form.addRow("Target first bar", self.target_spin)

        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)

        buttons = QDialogButtonBox()
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.start_preview)
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(900, 600)

        for combo in (self.source_combo, self.target_combo):
            combo.currentTextChanged.connect(self._changed)
        for spin in (self.first_spin, self.last_spin, self.target_spin):
            spin.valueChanged.connect(self._changed)
        QTimer.singleShot(0, self.start_preview)

    @staticmethod
    def _pair(first: QSpinBox, last: QSpinBox) -> QWidget:
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(first)
        row.addWidget(QLabel("to"))
        row.addWidget(last)
        row.addStretch(1)
        return widget

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def start_preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.assign import plan_assign_range

        source = self.source_combo.currentText()
        target = self.target_combo.currentText()
        first = self.first_spin.value()
        last = self.last_spin.value()
        target_start = self.target_spin.value()
        if first > last:
            self.status.setText("The source range must end after it begins.")
            return
        target_end = target_start + (last - first)
        if target_end > self.scene_data.total:
            self.status.setText(
                f"Moving {last - first + 1} bars to bar {target_start} would "
                f"end at bar {target_end}, beyond the score's "
                f"{self.scene_data.total} bars.")
            return
        source_part = next(
            (p for p in self.scene_data.parts if p.name == source), None)
        target_part = next(
            (p for p in self.scene_data.parts if p.name == target), None)
        if source_part is None or target_part is None:
            self.status.setText("The source or target part is no longer in the score.")
            return
        source_voice = source_part.binding.voice if source_part.binding else None
        source_lyrics = source_part.binding.lyric if source_part.binding else None
        target_voice = target_part.binding.voice if target_part.binding else None
        target_lyrics = target_part.binding.lyric if target_part.binding else None
        if not source_voice or not target_voice:
            self.status.setText(
                "No voice binding was discovered for one of these parts. "
                "Open a score whose parts reference voice variables, or use the CLI.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the move and running the LilyPond gate…")

        def task():
            plan = plan_assign_range(
                self.scene_data.path, source, target,
                source_voice, target_voice,
                source_lyrics, target_lyrics,
                first, last, timeout=180, text=self.scene_data.text,
                target_first_bar=target_start, target_last_bar=target_end,
            )
            return revision, (source, first, last, target, target_start, plan)

        self.worker = TaskWorker(
            task, f"move bars {first}-{last} {source}->{target}",
        )
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, payload = result
        if revision != self.revision:
            return
        source, first, last, target, target_start, plan = payload
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = "\n".join(plan.warnings)
        bars = last - first + 1
        target_last = plan.target_last_bar or target_start + bars - 1
        if source == target:
            self.status.setText(
                f"Preview ready. {plan.moved_events} events "
                f"({plan.moved_notes} notes) move from bars {first}–{last} "
                f"to bars {target_start}–{target_last}; the old bars become "
                "rests. LilyPond accepted the result."
                + (f"\n{warnings}" if warnings else "")
            )
        else:
            self.status.setText(
                f"Preview ready. {plan.moved_events} events "
                f"({plan.moved_notes} notes) leave {source} bars {first}–{last}; "
                f"they become rests and {target} carries the music at bars "
                f"{target_start}–{target_last}. LilyPond accepted the result."
                + (f"\n{warnings}" if warnings else "")
            )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class InsertBarsDialog(QDialog):
    """Preview inserting empty bars, optionally with a new meter."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 after_bar: int | None = None):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Insert empty bars")
        total = max(1, scene_data.total)
        after_bar = after_bar if after_bar is not None else total
        after_bar = max(1, min(total, after_bar))
        bar = (scene_data.bars[after_bar - 1] if scene_data.bars
               else D.BarInfo(after_bar, 0, 4, 4))

        self.after_spin = QSpinBox()
        self.after_spin.setRange(1, total)
        self.after_spin.setValue(after_bar)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 256)
        self.count_spin.setValue(1)
        self.new_meter = QCheckBox("Use a different time signature")
        self.numerator_spin = QSpinBox()
        self.numerator_spin.setRange(1, 64)
        self.numerator_spin.setValue(bar.numerator)
        self.denominator_spin = QSpinBox()
        self.denominator_spin.setRange(1, 64)
        self.denominator_spin.setValue(bar.denominator)
        self.numerator_spin.setEnabled(False)
        self.denominator_spin.setEnabled(False)
        self.new_meter.toggled.connect(self.numerator_spin.setEnabled)
        self.new_meter.toggled.connect(self.denominator_spin.setEnabled)
        self.new_meter.toggled.connect(self._changed)

        meter = QWidget()
        meter_row = QHBoxLayout(meter)
        meter_row.setContentsMargins(0, 0, 0, 0)
        meter_row.addWidget(self.numerator_spin)
        meter_row.addWidget(QLabel("/"))
        meter_row.addWidget(self.denominator_spin)
        meter_row.addStretch(1)

        form = QFormLayout()
        form.addRow("Insert after bar", self.after_spin)
        form.addRow("Number of bars", self.count_spin)
        form.addRow("", self.new_meter)
        form.addRow("New meter", meter)

        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(880, 620)

        for spin in (self.after_spin, self.count_spin,
                     self.numerator_spin, self.denominator_spin):
            spin.valueChanged.connect(self._changed)
        QTimer.singleShot(0, self.preview)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.insert import plan_insert_bars

        self.revision += 1
        revision = self.revision
        after = self.after_spin.value()
        count = self.count_spin.value()
        numerator = self.numerator_spin.value() if self.new_meter.isChecked() else None
        denominator = self.denominator_spin.value() if self.new_meter.isChecked() else None
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the insertion and running the LilyPond gate…")

        def task():
            plan = plan_insert_bars(
                self.scene_data.path, after, count=count,
                numerator=numerator, denominator=denominator,
                timeout=300, text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"insert {count} empty bar(s)")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        self.status.setText(
            f"Preview ready. {plan.count} empty bar(s) "
            f"({plan.numerator}/{plan.denominator}) after bar {plan.after_bar}; "
            f"{len(plan.changed_variables)} voice(s) updated. "
            "LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class DeleteBarsDialog(QDialog):
    """Preview deleting a complete bar range from every active voice."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 first_bar: int, last_bar: int):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Delete bars")
        total = max(1, scene_data.total)
        first_bar = max(1, min(total, first_bar))
        last_bar = max(first_bar, min(total, last_bar))
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, total)
        self.first_spin.setValue(first_bar)
        self.last_spin = QSpinBox()
        self.last_spin.setRange(1, total)
        self.last_spin.setValue(last_bar)
        form = QFormLayout()
        form.addRow("Delete source bars",
                    MoveRangeDialog._pair(self.first_spin, self.last_spin))
        form.addRow("", QLabel(
            "Removes the bars from every active voice and lyric block, "
            "shifts later music earlier, and restores the following meter."))
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(880, 620)
        for spin in (self.first_spin, self.last_spin):
            spin.valueChanged.connect(self._changed)
        QTimer.singleShot(0, self.preview)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.delete import plan_delete_bars

        first = self.first_spin.value()
        last = self.last_spin.value()
        if first > last:
            self.status.setText("The range must end after it begins.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the deletion and running the LilyPond gate…")

        def task():
            plan = plan_delete_bars(
                self.scene_data.path, first, last,
                timeout=300, text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"delete bars {first}-{last}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        self.status.setText(
            f"Preview ready. Bars {plan.first_bar}–{plan.last_bar} deleted; "
            f"{len(plan.changed_variables)} voice(s) updated. "
            "LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class DuplicateBarsDialog(QDialog):
    """Preview copying a complete bar range within the current score."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 first_bar: int, last_bar: int, after_bar: int):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Duplicate bars")
        total = max(1, scene_data.total)
        first_bar = max(1, min(total, first_bar))
        last_bar = max(first_bar, min(total, last_bar))
        after_bar = max(1, min(total, after_bar))
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, total)
        self.first_spin.setValue(first_bar)
        self.last_spin = QSpinBox()
        self.last_spin.setRange(1, total)
        self.last_spin.setValue(last_bar)
        self.after_spin = QSpinBox()
        self.after_spin.setRange(1, total)
        self.after_spin.setValue(after_bar)
        form = QFormLayout()
        form.addRow("Copy source bars",
                    MoveRangeDialog._pair(self.first_spin, self.last_spin))
        form.addRow("Insert copy after bar", self.after_spin)
        form.addRow("", QLabel(
            "Copies notes, rests, chord symbols and lyrics from all active "
            "voices (including both piano hands); rehearsal marks are not "
            "duplicated."))
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(880, 640)
        for spin in (self.first_spin, self.last_spin, self.after_spin):
            spin.valueChanged.connect(self._changed)
        QTimer.singleShot(0, self.preview)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.duplicate import plan_duplicate_bars

        first = self.first_spin.value()
        last = self.last_spin.value()
        after = self.after_spin.value()
        if first > last:
            self.status.setText("The copied range must end after it begins.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the copy and running the LilyPond gate…")

        def task():
            plan = plan_duplicate_bars(
                self.scene_data.path, first, last, after,
                timeout=300, text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"duplicate bars {first}-{last}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        self.status.setText(
            f"Preview ready. Copied bars {plan.source_first_bar}–"
            f"{plan.source_last_bar} after bar {plan.after_bar}; "
            f"{len(plan.changed_variables)} voice(s) updated. "
            "LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class ChangeMeterDialog(QDialog):
    """Preview changing the written meter of existing bars."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 first_bar: int, last_bar: int):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Change meter")
        total = max(1, scene_data.total)
        first_bar = max(1, min(total, first_bar))
        last_bar = max(first_bar, min(total, last_bar))
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, total)
        self.first_spin.setValue(first_bar)
        self.last_spin = QSpinBox()
        self.last_spin.setRange(1, total)
        self.last_spin.setValue(last_bar)
        bar = (scene_data.bars[first_bar - 1] if scene_data.bars
               else D.BarInfo(first_bar, 0, 4, 4))
        self.numerator_spin = QSpinBox()
        self.numerator_spin.setRange(1, 64)
        self.numerator_spin.setValue(bar.numerator)
        self.denominator_spin = QSpinBox()
        self.denominator_spin.setRange(1, 64)
        self.denominator_spin.setValue(bar.denominator)
        meter = QWidget()
        meter_row = QHBoxLayout(meter)
        meter_row.setContentsMargins(0, 0, 0, 0)
        meter_row.addWidget(self.numerator_spin)
        meter_row.addWidget(QLabel("/"))
        meter_row.addWidget(self.denominator_spin)
        meter_row.addStretch(1)
        form = QFormLayout()
        form.addRow("Change bars",
                    MoveRangeDialog._pair(self.first_spin, self.last_spin))
        form.addRow("New meter", meter)
        form.addRow("", QLabel(
            "Currently supports same-duration meter changes (for example "
            "4/4 ↔ 2/2 or 3/4 ↔ 6/8); notes keep their exact moments and the "
            "following meter is restored."))
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(880, 620)
        for spin in (self.first_spin, self.last_spin,
                     self.numerator_spin, self.denominator_spin):
            spin.valueChanged.connect(self._changed)
        QTimer.singleShot(0, self.preview)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.meter import plan_change_meter

        first = self.first_spin.value()
        last = self.last_spin.value()
        if first > last:
            self.status.setText("The range must end after it begins.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the meter change and running the LilyPond gate…")

        def task():
            plan = plan_change_meter(
                self.scene_data.path, first, last,
                self.numerator_spin.value(), self.denominator_spin.value(),
                timeout=300, text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"change meter bars {first}-{last}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        self.status.setText(
            f"Preview ready. Bars {plan.first_bar}–{plan.last_bar}: "
            f"{plan.old_numerator}/{plan.old_denominator} → "
            f"{plan.numerator}/{plan.denominator}; "
            f"{len(plan.changed_variables)} definition(s) updated. "
            "LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class AddPartDialog(QDialog):
    """Preview adding a new empty staff with the score's meter map."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 after_part: str | None = None):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Add part")
        self.name = QLineEdit()
        self.name.setPlaceholderText("e.g. Flute, Viola, Horn")
        self.short = QLineEdit()
        self.short.setPlaceholderText("short instrument name (optional)")
        self.clef = QComboBox()
        self.clef.addItems(["treble", "bass", "alto", "tenor", "treble_8",
                            "percussion", "treble_^8", "bass_^8"])
        self.clef.setCurrentText("treble")
        self.voice_type = QLineEdit()
        self.voice_type.setPlaceholderText("optional voice/role type")
        self.role = QLineEdit()
        self.role.setPlaceholderText("optional cast/role name")
        self.after = QComboBox()
        self.after.addItem("End of score", None)
        for part in scene_data.parts:
            self.after.addItem(f"After {part.name}", part.name)
        if after_part:
            index = self.after.findData(after_part)
            if index >= 0:
                self.after.setCurrentIndex(index)
        self.lyrics = QCheckBox("Create an empty lyric-mode block")
        form = QFormLayout()
        form.addRow("Part name", self.name)
        form.addRow("Short name", self.short)
        form.addRow("Clef", self.clef)
        form.addRow("Voice type", self.voice_type)
        form.addRow("Cast role", self.role)
        form.addRow("Placement", self.after)
        form.addRow("", self.lyrics)
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel(
            "Choose a part name, then Preview; LilyPond fills it with the "
            "scene's exact meter map.")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(860, 620)
        for widget in (self.name, self.short, self.voice_type, self.role):
            widget.textChanged.connect(self._changed)
        for combo in (self.clef, self.after):
            combo.currentTextChanged.connect(self._changed)
        self.lyrics.toggled.connect(self._changed)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.add_part import plan_add_part

        name = self.name.text().strip()
        if not name:
            self.status.setText("Enter a part name first.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the new part and running the LilyPond gate…")
        after = self.after.currentData()
        short = self.short.text().strip() or None
        voice_type = self.voice_type.text().strip() or None
        role = self.role.text().strip()
        lyrics = self.lyrics.isChecked()
        clef = self.clef.currentText()

        def task():
            plan = plan_add_part(
                self.scene_data.path, name, short_name=short, clef=clef,
                voice_type=voice_type, after_part=after,
                with_lyrics=lyrics, role=role, timeout=300,
                text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"add part {name}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        self.status.setText(
            f"Preview ready. Added {plan.display_name} ({plan.part_name}, "
            f"{plan.clef} clef). LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class RemovePartDialog(QDialog):
    """Preview removing one named part and its unused definitions."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData,
                 part_name: str | None = None):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle("Remove part")
        self.part_combo = QComboBox()
        names = [part.name for part in scene_data.parts]
        self.part_combo.addItems(names)
        if part_name in names:
            self.part_combo.setCurrentText(part_name)
        form = QFormLayout()
        form.addRow("Part", self.part_combo)
        form.addRow("", QLabel(
            "Removes the part reference from the first \\score and deletes "
            "its part/voice/lyric definitions when no other part uses them. "
            "Cast roles for the part are removed after apply."))
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(720, 340)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(900, 640)
        self.part_combo.currentTextChanged.connect(self._changed)
        QTimer.singleShot(0, self.preview)

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.remove_part import plan_remove_part

        part_name = self.part_combo.currentText()
        if not part_name:
            self.status.setText("Choose a part first.")
            return
        self.revision += 1
        revision = self.revision
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the removal and running the LilyPond gate…")

        def task():
            plan = plan_remove_part(
                self.scene_data.path, part_name, timeout=300,
                text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"remove part {part_name}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        removed = ", ".join(plan.removed_variables) or "no definitions"
        self.status.setText(
            f"Preview ready. Part {plan.part_name} removed; definitions: "
            f"{removed}. LilyPond accepted the result."
            + ("\n" + "\n".join(plan.warnings) if plan.warnings else ""))
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class CastDialog(QDialog):
    """Edit the project sidecar cast/role table (metadata only)."""

    def __init__(self, parent, scene_data: D.SceneData):
        super().__init__(parent)
        self.scene_data = scene_data
        self.setWindowTitle("Cast and roles")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["Part", "Role", "Voice type", "Colour", "Notes"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumSize(760, 300)
        self.status = QLabel(
            "Roles live in .komponist/project.json; the score source is untouched.")
        self.status.setWordWrap(True)
        from komponist.core.project import load_project

        project = load_project(scene_data.path)
        scene_names = [part.name for part in scene_data.parts]
        cast_parts = [member.part for member in project.cast]
        names = list(scene_names)
        for name in cast_parts:
            if name not in names:
                names.append(name)
        self.scene_names = set(scene_names)
        for name in names:
            member = project.member_for(name)
            row = self.table.rowCount()
            self.table.insertRow(row)
            part_item = QTableWidgetItem(name)
            if name in self.scene_names:
                part_item.setFlags(part_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, part_item)
            self.table.setItem(row, 1, QTableWidgetItem(
                member.role if member else ""))
            self.table.setItem(row, 2, QTableWidgetItem(
                member.voice_type if member else ""))
            self.table.setItem(row, 3, QTableWidgetItem(
                member.color if member else ""))
            self.table.setItem(row, 4, QTableWidgetItem(
                member.notes if member else ""))
        add = QPushButton("Add row")
        add.clicked.connect(self._add_row)
        remove = QPushButton("Remove selected row")
        remove.clicked.connect(self._remove_row)
        save = QPushButton("Save cast")
        save.setDefault(True)
        save.clicked.connect(self.save_cast)
        buttons = QDialogButtonBox()
        buttons.addButton(add, QDialogButtonBox.ActionRole)
        buttons.addButton(remove, QDialogButtonBox.ActionRole)
        buttons.addButton(save, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout()
        layout.addWidget(self.table)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(900, 520)

    def _add_row(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column in range(self.table.columnCount()):
            self.table.setItem(row, column, QTableWidgetItem(""))
        self.table.setCurrentCell(row, 0)

    def _remove_row(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def save_cast(self) -> None:
        from komponist.core.project import CastMember, replace_cast

        members: list[CastMember] = []

        def value(row: int, column: int) -> str:
            item = self.table.item(row, column)
            return item.text().strip() if item is not None else ""

        for row in range(self.table.rowCount()):
            part = value(row, 0)
            role = value(row, 1)
            if not part or not role:
                continue
            members.append(CastMember(
                role=role, part=part, voice_type=value(row, 2),
                color=value(row, 3), notes=value(row, 4)))
        try:
            replace_cast(self.scene_data.path, members)
        except OSError as exc:
            self.status.setText(f"Could not save cast: {exc}")
            return
        self.status.setText(f"Saved {len(members)} cast role(s).")
        self.accept()


class SceneLibraryDialog(QDialog):
    """Manage registered project scenes, view cast/roles, and batch check."""

    def __init__(self, parent, scene_data: D.SceneData):
        super().__init__(parent)
        self.scene_data = scene_data
        self.anchor = scene_data.path
        self.worker = None
        self.setWindowTitle("Project scene library")
        self.scene_list = QListWidget()
        self.scene_list.setMinimumHeight(130)
        self.cast_table = QTableWidget(0, 5)
        self.cast_table.setHorizontalHeaderLabels(
            ["Part", "Role", "Voice type", "Colour", "Notes"])
        self.cast_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.cast_table.horizontalHeader().setStretchLastSection(True)
        self.cast_table.setMaximumHeight(150)
        self.preset_list = QListWidget()
        self.preset_list.setMaximumHeight(100)
        self.strict = QCheckBox("Strict check (structural warnings fail)")
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText(
            "Run Check selected or Check all to probe the registered scenes.")
        self.status = QLabel("")
        self.status.setWordWrap(True)

        add_current = QPushButton("Add current score")
        add_current.clicked.connect(lambda: self._add_scene(self.scene_data.path))
        add_file = QPushButton("Add scene file…")
        add_file.clicked.connect(self._add_scene_file)
        remove = QPushButton("Remove selected")
        remove.clicked.connect(self._remove_scene)
        check_selected = QPushButton("Check selected")
        check_selected.clicked.connect(lambda: self._check(selected_only=True))
        check_all = QPushButton("Check all")
        check_all.clicked.connect(lambda: self._check(selected_only=False))
        edit_cast = QPushButton("Edit cast…")
        edit_cast.clicked.connect(self._edit_cast)
        self.action_buttons = [
            add_current, add_file, remove, check_selected, check_all, edit_cast]

        scene_buttons = QHBoxLayout()
        for button in (add_current, add_file, remove):
            scene_buttons.addWidget(button)
        scene_buttons.addStretch(1)
        check_buttons = QHBoxLayout()
        for widget in (check_selected, check_all, self.strict, edit_cast):
            check_buttons.addWidget(widget)
        check_buttons.addStretch(1)

        layout = QVBoxLayout()
        layout.addWidget(QLabel("Scenes"))
        layout.addWidget(self.scene_list)
        layout.addLayout(scene_buttons)
        layout.addWidget(QLabel("Cast and roles"))
        layout.addWidget(self.cast_table)
        layout.addWidget(QLabel("Saved export presets"))
        layout.addWidget(self.preset_list)
        layout.addLayout(check_buttons)
        layout.addWidget(self.result, 1)
        layout.addWidget(self.status)
        layout.addWidget(QDialogButtonBox(QDialogButtonBox.Close))
        self.layout_ = layout
        buttons = layout.itemAt(layout.count() - 1).widget()
        buttons.rejected.connect(self.reject)
        self.setLayout(layout)
        self.resize(920, 760)
        self._refresh()

    def _refresh(self) -> None:
        from komponist.core.project import export_presets, load_project, project_scene_paths

        self.scene_list.clear()
        try:
            project = load_project(self.anchor)
            paths = project_scene_paths(self.anchor)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not read project: {exc}")
            return
        for path in paths:
            item = QListWidgetItem(str(path))
            item.setData(Qt.UserRole, str(path))
            self.scene_list.addItem(item)
        self.cast_table.setRowCount(0)
        for member in sorted(project.cast, key=lambda item: item.part):
            row = self.cast_table.rowCount()
            self.cast_table.insertRow(row)
            for column, value in enumerate((
                    member.part, member.role, member.voice_type,
                    member.color, member.notes)):
                self.cast_table.setItem(row, column, QTableWidgetItem(value))
        self.preset_list.clear()
        try:
            presets = export_presets(self.anchor) if project.export_presets else {}
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not read export presets: {exc}")
            return
        for name, spec in presets.items():
            self.preset_list.addItem(f"{name} — {spec.label}")
        self.status.setText(
            f"{len(paths)} scene(s), {len(project.cast)} cast role(s), "
            f"{len(presets)} preset(s).")

    def _add_scene(self, path: Path) -> None:
        from komponist.core.project import register_scene

        try:
            register_scene(self.anchor, Path(path))
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not register scene: {exc}")
            return
        self._refresh()

    def _add_scene_file(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Add scene to project", str(self.anchor.parent),
            "LilyPond scores (*.ly);;All files (*)")
        if filename:
            self._add_scene(Path(filename))

    def _remove_scene(self) -> None:
        from komponist.core.project import unregister_scene

        item = self.scene_list.currentItem()
        if item is None:
            self.status.setText("Select a scene to remove.")
            return
        try:
            unregister_scene(self.anchor, Path(item.data(Qt.UserRole)))
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not remove scene: {exc}")
            return
        self._refresh()

    def _edit_cast(self) -> None:
        CastDialog(self, self.scene_data).exec()
        self._refresh()

    def _check(self, selected_only: bool) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.library import check_scene

        paths: list[Path] = []
        if selected_only:
            for item in self.scene_list.selectedItems():
                paths.append(Path(item.data(Qt.UserRole)))
        else:
            for row in range(self.scene_list.count()):
                paths.append(Path(self.scene_list.item(row).data(Qt.UserRole)))
        if not paths:
            self.status.setText("No scenes selected or registered.")
            return
        strict = self.strict.isChecked()
        for button in self.action_buttons:
            button.setEnabled(False)
        self.result.setPlainText(f"Checking {len(paths)} scene(s)…")
        self.status.setText("Probing and checking with LilyPond…")

        def task():
            return [check_scene(path, strict=strict) for path in paths]

        self.worker = TaskWorker(task, "check project library")
        self.worker.done.connect(self._checked)
        self.worker.error.connect(self._check_failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _checked(self, results) -> None:
        lines: list[str] = []
        for item in results:
            if item.error:
                lines.append(f"FAIL {item.path}: {item.error}")
                continue
            state = "OK  " if item.ok else "FAIL"
            lines.append(
                f"{state} {item.path}: {item.total_bars} bar(s), "
                f"{item.notes} note(s), {len(item.issues)} issue(s)")
            for issue in item.issues:
                lines.append(
                    f"  {issue.severity}: {issue.code}: {issue.message}")
            for warning in item.warnings:
                lines.append(f"  warning: {warning}")
        self.result.setPlainText("\n".join(lines))
        passed = sum(1 for item in results if item.ok)
        self.status.setText(f"{passed}/{len(results)} scene(s) checked OK.")

    def _check_failed(self, message: str) -> None:
        self.result.setPlainText(f"Check failed: {message}")
        self.status.setText("Check failed; see details above.")

    def _finished(self) -> None:
        for button in self.action_buttons:
            button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still checking; LilyPond must finish first.")
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still checking; LilyPond must finish first.")
            event.ignore()
            return
        super().closeEvent(event)


class InsertSceneDialog(QDialog):
    """Preview splicing a donor bar range from the loaded strip."""

    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData, strip: D.StripData,
                 after_bar: int | None = None,
                 source_first: int = 1, source_last: int | None = None):
        super().__init__(parent)
        self.scene_data = scene_data
        self.strip = strip
        self.plan = None
        self.worker = None
        self.revision = 0
        self.setWindowTitle(f"Insert scene · {strip.title}")
        if strip.source is None:
            raise ValueError("the insert strip has no source file")

        target_total = max(1, scene_data.total)
        source_total = max(1, strip.total)
        after_bar = after_bar if after_bar is not None else target_total
        after_bar = max(1, min(target_total, after_bar))
        source_first = max(1, min(source_total, source_first))
        source_last = (source_last if source_last is not None else source_first)
        source_last = max(source_first, min(source_total, source_last))
        self.after_spin = QSpinBox()
        self.after_spin.setRange(1, target_total)
        self.after_spin.setValue(after_bar)
        self.first_spin = QSpinBox()
        self.first_spin.setRange(1, source_total)
        self.first_spin.setValue(source_first)
        self.last_spin = QSpinBox()
        self.last_spin.setRange(1, source_total)
        self.last_spin.setValue(source_last)

        form = QFormLayout()
        form.addRow("Insert after target bar", self.after_spin)
        form.addRow("Source bars", MoveRangeDialog._pair(self.first_spin, self.last_spin))

        source_names = [row.name for row in strip.rows]
        self.combos: list[tuple[str, QComboBox]] = []
        self.mapping_table = QTableWidget(len(scene_data.parts), 2)
        self.mapping_table.setHorizontalHeaderLabels(
            ["Target part", "Source material"])
        self.mapping_table.horizontalHeader().setStretchLastSection(True)
        self.mapping_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents)
        self.mapping_table.verticalHeader().setVisible(False)
        self.mapping_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.mapping_table.setSelectionMode(QTableWidget.NoSelection)
        for row, part in enumerate(scene_data.parts):
            self.mapping_table.setItem(row, 0, QTableWidgetItem(part.name))
            combo = QComboBox()
            combo.addItem("— empty bars", None)
            for name in source_names:
                combo.addItem(name, name)
            matching = combo.findData(part.name)
            if matching >= 0:
                combo.setCurrentIndex(matching)
            combo.currentIndexChanged.connect(self._changed)
            self.mapping_table.setCellWidget(row, 1, combo)
            self.combos.append((part.name, combo))
        self.mapping_table.setMinimumHeight(80 + 28 * len(scene_data.parts))

        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(740, 320)
        self.status = QLabel(
            "Choose the donor bar range and how its parts map onto the target score.")
        self.status.setWordWrap(True)
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.apply_button, QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(QLabel("Part mapping"))
        layout.addWidget(self.mapping_table)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(920, 700)

        for spin in (self.after_spin, self.first_spin, self.last_spin):
            spin.valueChanged.connect(self._changed)

    def _mapping(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for target, combo in self.combos:
            source = combo.currentData()
            if source:
                mapping[target] = source
        return mapping

    def _changed(self, *_):
        self.revision += 1
        if self.plan is not None:
            self.plan = None
            self.diff.setPlainText("")
            self.apply_button.setEnabled(False)
            self.status.setText("Settings changed; preview again.")

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.insert import plan_insert_scene

        if self.first_spin.value() > self.last_spin.value():
            self.status.setText("The source range must end after it begins.")
            return
        mapping = self._mapping()
        if not mapping:
            self.status.setText("Choose at least one source part to copy.")
            return
        self.revision += 1
        revision = self.revision
        after = self.after_spin.value()
        first = self.first_spin.value()
        last = self.last_spin.value()
        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Planning the insertion and running the LilyPond gate…")

        def task():
            plan = plan_insert_scene(
                self.scene_data.path, after, self.strip.source,
                first, last, mapping=mapping, timeout=300,
                text=self.scene_data.text)
            return revision, plan

        self.worker = TaskWorker(task, f"insert scene {self.strip.title}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, result):
        revision, plan = result
        if revision != self.revision:
            return
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        warnings = list(plan.warnings)
        mapped = ", ".join(
            f"{target} ← {source}" for target, source in plan.mapping.items())
        self.status.setText(
            f"Preview ready. {plan.count} bar(s) from {self.strip.title} "
            f"inserted after bar {plan.after_bar} in {plan.numerator}/"
            f"{plan.denominator}."
            + (f" Mapped: {mapped}." if mapped else "")
            + " LilyPond accepted the result."
            + ("\n" + "\n".join(warnings) if warnings else "")
        )
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.status.setText(message)
        self.apply_button.setEnabled(False)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still planning; LilyPond must finish before this closes.")
            event.ignore()
            return
        super().closeEvent(event)

    def apply(self):
        if not self.plan:
            return
        self.applied.emit(self.plan)
        self.accept()


class ReorderDialog(QDialog):
    applied = Signal(object)

    def __init__(self, parent, scene_data: D.SceneData):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self.setWindowTitle("Reorder parts")

        self.list = QListWidget()
        self.list.setMinimumHeight(220)
        for name in self._names():
            self.list.addItem(QListWidgetItem(name))
        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumHeight(160)
        self.status = QLabel("")
        self.status.setWordWrap(True)

        up = QPushButton("Move up")
        up.clicked.connect(lambda: self.move(-1))
        down = QPushButton("Move down")
        down.clicked.connect(lambda: self.move(1))
        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply)
        buttons = QDialogButtonBox()
        for button in (up, down, self.preview_button, self.apply_button):
            buttons.addButton(button, QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addWidget(QLabel("Order of staff entries in <b>\\score</b>:"))
        layout.addWidget(self.list)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(640, 560)

        layout_data = scene_data.layout
        if layout_data is None or not layout_data.entries:
            self.status.setText("Could not find part references inside a \\score block.")
            self.preview_button.setEnabled(False)
        elif layout_data.unknown_entries:
            self.status.setText(
                "The \\score block contains inline music as well as part references; "
                "reordering is not available for this file.")
            self.preview_button.setEnabled(False)

    def _names(self) -> list[str]:
        layout = self.scene_data.layout
        if layout is None:
            return []
        by_part = layout.by_part()
        names = []
        for entry in layout.entries:
            binding = by_part.get(entry.part)
            names.append(binding.display if binding else entry.part)
        return names

    def _order(self) -> list[str]:
        return [self.list.item(index).text() for index in range(self.list.count())]

    def move(self, delta: int):
        row = self.list.currentRow()
        target = row + delta
        if row < 0 or not (0 <= target < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self.apply_button.setEnabled(False)

    def preview(self):
        if self.worker is not None and self.worker.isRunning():
            return
        from komponist.core.ops.reorder import plan_reorder

        self.plan = None
        self.apply_button.setEnabled(False)
        self.preview_button.setEnabled(False)
        self.diff.setPlainText("")
        self.status.setText("Compiling the new order…")
        order = self._order()

        def task():
            return plan_reorder(self.scene_data.path, order,
                                text=self.scene_data.text)

        self.worker = TaskWorker(task, "reorder parts")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, plan):
        self.plan = plan
        self.diff.setPlainText(plan.diff)
        self.status.setText("Preview ready. LilyPond accepted the new order.")
        self.apply_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.apply_button.setEnabled(False)
        self.status.setText(message)

    def _finished(self):
        self.preview_button.setEnabled(True)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def apply(self):
        if self.plan:
            self.applied.emit(self.plan)
            self.accept()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still compiling; please wait a moment.")
            event.ignore()
            return
        super().closeEvent(event)


class ExportDialog(QDialog):
    """Build a vocal part or a general instrumental/combination sheet."""

    ROLES = ("Vocal", "Cue", "Omit")

    def __init__(self, parent, scene_data: D.SceneData,
                 selected_part: str | None = None):
        super().__init__(parent)
        self.scene_data = scene_data
        self.plan = None
        self.worker = None
        self._updating = False
        self.setWindowTitle("Export sheet")
        self.part_names = [part.name for part in scene_data.parts]
        self.singer_names = [
            part.name for part in scene_data.parts
            if part.binding is not None and part.binding.lyrics
        ]

        self.tabs = QTabWidget()
        self.vocal_tab = self._build_vocal_tab()
        self.sheet_tab = self._build_sheet_tab(selected_part)
        self.tabs.addTab(self.vocal_tab, "Vocal part")
        self.tabs.addTab(self.sheet_tab, "Instrumental / combination sheet")
        self.tabs.currentChanged.connect(self._invalidate)

        self.pdf = QCheckBox("Also render PDF")
        self.pdf.setChecked(True)
        self.transpose = QLineEdit()
        self.transpose.setPlaceholderText("optional interval, e.g. d, bes, fis")
        self.keep_tags = QLineEdit()
        self.keep_tags.setPlaceholderText("comma-separated tags to keep")
        self.remove_tags = QLineEdit()
        self.remove_tags.setPlaceholderText("comma-separated tags to remove")
        self.preset_combo = QComboBox()
        self.preset_combo.setMinimumWidth(190)
        self.load_preset_button = QPushButton("Load preset")
        self.load_preset_button.clicked.connect(self._load_preset)
        self.save_preset_button = QPushButton("Save preset…")
        self.save_preset_button.clicked.connect(self._save_preset)
        self.delete_preset_button = QPushButton("Delete preset")
        self.delete_preset_button.clicked.connect(self._delete_preset)
        self.preset_buttons = [
            self.load_preset_button, self.save_preset_button,
            self.delete_preset_button]

        self.preview_area = QPlainTextEdit()
        self.preview_area.setReadOnly(True)
        self.preview_area.setMinimumSize(760, 300)
        self.preview_area.setPlaceholderText(
            "Use Preview to generate the standalone score.")

        self.status = QLabel("Choose the sheet contents, then Preview and Save as…")
        self.status.setWordWrap(True)

        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        self.save_button = QPushButton("Save as…")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self.save_as)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(self.save_button, QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.addWidget(self.tabs, 0)
        options = QHBoxLayout()
        options.addWidget(self.pdf)
        options.addWidget(QLabel("Transpose"))
        options.addWidget(self.transpose)
        options.addStretch(1)
        layout.addLayout(options)
        tag_options = QHBoxLayout()
        tag_options.addWidget(QLabel("Keep tags"))
        tag_options.addWidget(self.keep_tags)
        tag_options.addWidget(QLabel("Remove tags"))
        tag_options.addWidget(self.remove_tags)
        layout.addLayout(tag_options)
        preset_options = QHBoxLayout()
        preset_options.addWidget(QLabel("Project preset"))
        preset_options.addWidget(self.preset_combo)
        for button in self.preset_buttons:
            preset_options.addWidget(button)
        preset_options.addStretch(1)
        layout.addLayout(preset_options)
        layout.addWidget(self.preview_area, 1)
        layout.addWidget(self.status)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(940, 810)
        self._reload_presets()

    def _reload_presets(self, select: str | None = None) -> None:
        from komponist.core.project import export_presets

        self.preset_combo.clear()
        try:
            presets = export_presets(self.scene_data.path)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not read project presets: {exc}")
            presets = {}
        for name in presets:
            self.preset_combo.addItem(name)
        if select:
            index = self.preset_combo.findText(select)
            if index >= 0:
                self.preset_combo.setCurrentIndex(index)

    def _load_preset(self) -> None:
        from komponist.core.project import export_preset

        name = self.preset_combo.currentText()
        if not name:
            self.status.setText("No saved project preset to load.")
            return
        try:
            spec = export_preset(self.scene_data.path, name)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not load preset: {exc}")
            return
        self._apply_spec(spec)
        self.status.setText(f"Loaded project preset “{name}”; Preview to compile.")

    def _apply_spec(self, spec) -> None:
        self._updating = True
        sheet = bool(
            spec.instrument or spec.extra_staves or spec.vocal_reduction
            or spec.chords)
        self.tabs.setCurrentWidget(self.sheet_tab if sheet else self.vocal_tab)
        self.pdf.setChecked(True)
        self.transpose.setText(spec.transpose or "")
        self.keep_tags.setText(", ".join(spec.keep_tags))
        self.remove_tags.setText(", ".join(spec.remove_tags))
        self.piano.setChecked(spec.piano)
        self.global_line.setChecked(spec.global_line)
        if sheet:
            if spec.instrument in self.part_names:
                self.instrument.setCurrentText(spec.instrument)
            primary = self.instrument.currentText()
            for widget, values in (
                    (self.extra_list, spec.extra_staves),
                    (self.reduction_list, spec.vocal_reduction)):
                for index in range(widget.count()):
                    item = widget.item(index)
                    selected = item.text() in values and item.text() != primary
                    item.setCheckState(Qt.Checked if selected else Qt.Unchecked)
                    if item.text() == primary:
                        item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                    else:
                        item.setFlags(item.flags() | Qt.ItemIsEnabled)
            self.chords.setChecked(spec.chords)
        else:
            roles = {name: "Omit" for name in self.names}
            for name in spec.vocal:
                if name in roles:
                    roles[name] = "Vocal"
            for name in spec.cue:
                if name in roles:
                    roles[name] = "Cue"
            for row, name in enumerate(self.names):
                for column, label in enumerate(self.ROLES):
                    self.grid.item(row, column).setCheckState(
                        Qt.Checked if roles[name] == label else Qt.Unchecked)
        self._updating = False
        self.plan = None
        self.save_button.setEnabled(False)
        self.preview_area.clear()

    def _save_preset(self) -> None:
        from komponist.core.project import save_export_preset

        spec = self.spec()
        if not spec.vocal and not spec.instrument:
            self.status.setText(
                "Choose a singer or instrumental part before saving a preset.")
            return
        name, accepted = QInputDialog.getText(
            self, "Save export preset", "Preset name:",
            text=self.preset_combo.currentText())
        if not accepted:
            return
        try:
            save_export_preset(self.scene_data.path, name, spec)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not save preset: {exc}")
            return
        clean = name.strip()
        self._reload_presets(select=clean)
        self.status.setText(f"Saved export preset “{clean}”.")

    def _delete_preset(self) -> None:
        from komponist.core.project import delete_export_preset

        name = self.preset_combo.currentText()
        if not name:
            self.status.setText("No saved project preset to delete.")
            return
        answer = QMessageBox.question(
            self, "Delete export preset",
            f"Delete saved export preset “{name}”?")
        if answer != QMessageBox.Yes:
            return
        try:
            removed = delete_export_preset(self.scene_data.path, name)
        except OSError as exc:
            self.status.setText(f"Could not delete preset: {exc}")
            return
        if not removed:
            self.status.setText(f"Preset “{name}” was not found.")
            return
        self._reload_presets()
        self.status.setText(f"Deleted export preset “{name}”.")

    def _build_vocal_tab(self) -> QWidget:
        tab = QWidget()
        self.names = self.singer_names or [
            name for name in self.part_names if name.lower() != "piano"]

        self.grid = QTableWidget(len(self.names), len(self.ROLES))
        self.grid.setHorizontalHeaderLabels(list(self.ROLES))
        self.grid.setVerticalHeaderLabels(self.names)
        self.grid.setSelectionMode(QTableWidget.NoSelection)
        self.grid.setEditTriggers(QTableWidget.NoEditTriggers)
        self.grid.horizontalHeader().setStretchLastSection(True)
        for row in range(len(self.names)):
            for column in range(len(self.ROLES)):
                item = QTableWidgetItem()
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if column == 0 else Qt.Unchecked)
                item.setTextAlignment(Qt.AlignCenter | Qt.AlignVCenter)
                self.grid.setItem(row, column, item)
        self.grid.itemChanged.connect(self._cell_changed)
        self.grid.resizeColumnsToContents()
        for column in range(len(self.ROLES)):
            self.grid.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.Stretch)
        self.grid.setMinimumHeight(60 + 26 * len(self.names))

        preset_row = QHBoxLayout()
        for label, slot in (
            ("Piano-vocal", lambda: self._set_roles(
                {name: "Vocal" for name in self.names})),
            ("Solo", lambda: self._set_solo(cue=False)),
            ("Solo + cues", lambda: self._set_solo(cue=True)),
        ):
            button = QPushButton(label)
            button.clicked.connect(slot)
            preset_row.addWidget(button)
        preset_row.addStretch(1)

        self.piano = QCheckBox("Piano")
        self.piano.setChecked(True)
        self.global_line = QCheckBox("Global line (tempo, metre, keys, marks)")
        self.global_line.setChecked(True)
        for box in (self.piano, self.global_line):
            box.toggled.connect(lambda *_: self._invalidate())
        options = QHBoxLayout()
        options.addWidget(self.piano)
        options.addWidget(self.global_line)
        options.addStretch(1)

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.grid)
        layout.addLayout(preset_row)
        layout.addLayout(options)
        layout.addStretch(1)
        tab.setLayout(layout)
        return tab

    def _build_sheet_tab(self, selected_part: str | None) -> QWidget:
        tab = QWidget()
        self.instrument = QComboBox()
        self.instrument.addItems(self.part_names)
        if selected_part in self.part_names:
            self.instrument.setCurrentText(selected_part)

        def check_list(names: list[str]) -> QListWidget:
            widget = QListWidget()
            widget.setMaximumHeight(126)
            for name in names:
                item = QListWidgetItem(name)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                widget.addItem(item)
            widget.itemChanged.connect(lambda *_: self._invalidate())
            return widget

        self.extra_list = check_list(self.part_names)
        self.reduction_list = check_list(self.singer_names)
        if not self.singer_names:
            self.reduction_list.setEnabled(False)
        self.chords = QCheckBox("Include chord symbols from a \\chordmode definition")
        self.chords.toggled.connect(lambda *_: self._invalidate())

        preset_row = QHBoxLayout()
        pianist = QPushButton("Pianist + all singers")
        pianist.clicked.connect(self._pianist_preset)
        clear = QPushButton("Clear additions")
        clear.clicked.connect(self._clear_additions)
        preset_row.addWidget(pianist)
        preset_row.addWidget(clear)
        preset_row.addStretch(1)

        form = QFormLayout()
        form.addRow("Primary part", self.instrument)
        form.addRow("Extra staves", self.extra_list)
        form.addRow("Vocal reduction", self.reduction_list)
        form.addRow("", self.chords)

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addLayout(form)
        layout.addLayout(preset_row)
        layout.addStretch(1)
        tab.setLayout(layout)
        self.instrument.currentTextChanged.connect(self._primary_changed)
        self._primary_changed(self.instrument.currentText())
        return tab

    def _primary_changed(self, *_):
        primary = self.instrument.currentText()
        for widget in (self.extra_list, self.reduction_list):
            for row in range(widget.count()):
                item = widget.item(row)
                is_primary = item.text() == primary
                if is_primary:
                    item.setFlags(item.flags() & ~Qt.ItemIsEnabled)
                else:
                    item.setFlags(item.flags() | Qt.ItemIsEnabled)
                if is_primary and item.checkState() == Qt.Checked:
                    item.setCheckState(Qt.Unchecked)
        self._invalidate()

    def _checked(self, widget: QListWidget, exclude: str) -> tuple[str, ...]:
        result = []
        for row in range(widget.count()):
            item = widget.item(row)
            if item.checkState() == Qt.Checked and item.text() != exclude:
                result.append(item.text())
        return tuple(result)

    def _pianist_preset(self):
        piano = next(
            (name for name in self.part_names if "piano" in name.lower()),
            None)
        if piano:
            self.instrument.setCurrentText(piano)
        self._updating = True
        for row in range(self.reduction_list.count()):
            item = self.reduction_list.item(row)
            if item.isEnabled():
                item.setCheckState(Qt.Checked)
        self._updating = False
        self._invalidate()

    def _clear_additions(self):
        self._updating = True
        for widget in (self.extra_list, self.reduction_list):
            for row in range(widget.count()):
                widget.item(row).setCheckState(Qt.Unchecked)
        self.chords.setChecked(False)
        self._updating = False
        self._invalidate()

    def _cell_changed(self, item):
        if self._updating:
            return
        row, column = item.row(), item.column()
        self._updating = True
        if item.checkState() == Qt.Checked:
            for other in range(len(self.ROLES)):
                if other != column:
                    self.grid.item(row, other).setCheckState(Qt.Unchecked)
        else:
            # Every singer must stay in exactly one column.
            item.setCheckState(Qt.Checked)
        self._updating = False
        self._invalidate()

    def _invalidate(self, *_):
        if self._updating:
            return
        if self.plan is not None:
            self.plan = None
            self.save_button.setEnabled(False)
            self.preview_area.clear()
            self.status.setText("Selection changed; preview again.")

    def _roles(self) -> dict[str, str]:
        roles = {}
        for row, name in enumerate(self.names):
            for column, role in enumerate(self.ROLES):
                if self.grid.item(row, column).checkState() == Qt.Checked:
                    roles[name] = role
                    break
        return roles

    def _set_roles(self, roles: dict[str, str]):
        self._updating = True
        for row, name in enumerate(self.names):
            role = roles.get(name, "Omit")
            for column, label in enumerate(self.ROLES):
                self.grid.item(row, column).setCheckState(
                    Qt.Checked if label == role else Qt.Unchecked)
        self._updating = False
        self._invalidate()

    def _anchor(self) -> str:
        roles = self._roles()
        for name in self.names:
            if roles.get(name) == "Vocal":
                return name
        return self.names[0] if self.names else ""

    def _set_solo(self, cue: bool):
        anchor = self._anchor()
        roles = {name: ("Cue" if cue else "Omit") for name in self.names}
        if anchor:
            roles[anchor] = "Vocal"
        self._set_roles(roles)

    def _tags(self, field: QLineEdit) -> tuple[str, ...]:
        return tuple(tag.strip() for tag in field.text().split(",")
                     if tag.strip())

    def spec(self):
        keep_tags = self._tags(self.keep_tags)
        remove_tags = self._tags(self.remove_tags)
        if self.tabs.currentWidget() is self.sheet_tab:
            primary = self.instrument.currentText()
            return ExportSpec(
                instrument=primary or None,
                extra_staves=self._checked(self.extra_list, primary),
                vocal_reduction=self._checked(self.reduction_list, primary),
                chords=self.chords.isChecked(),
                transpose=self.transpose.text().strip() or None,
                keep_tags=keep_tags,
                remove_tags=remove_tags,
            )
        roles = self._roles()
        vocal = tuple(name for name in self.names if roles.get(name) == "Vocal")
        cue = tuple(name for name in self.names if roles.get(name) == "Cue")
        return ExportSpec(vocal=vocal, cue=cue,
                          piano=self.piano.isChecked(),
                          global_line=self.global_line.isChecked(),
                          transpose=self.transpose.text().strip() or None,
                          keep_tags=keep_tags,
                          remove_tags=remove_tags)

    def preview(self):
        if self.worker is not None:
            return
        spec = self.spec()
        if self.tabs.currentWidget() is self.vocal_tab and not spec.vocal:
            self.status.setText("Choose at least one singer in the Vocal column.")
            return
        if self.tabs.currentWidget() is self.sheet_tab and not spec.instrument:
            self.status.setText("Choose a primary part for the sheet.")
            return
        self._busy(True)
        self.status.setText("Generating and compiling the export…")

        def task():
            return plan_export(self.scene_data.path, spec,
                               text=self.scene_data.text, timeout=300)

        self.worker = TaskWorker(task, f"export {spec.label}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, plan):
        self.plan = plan
        lines = plan.text.splitlines()
        start = next((index for index, line in enumerate(lines)
                      if line.lstrip().startswith("\\score")), 0)
        self.preview_area.setPlainText("\n".join(lines[start:]))
        summary = f"LilyPond accepted the export “{plan.spec.label}”."
        if plan.overlaps:
            summary += (f" {len(plan.overlaps)} bar(s) with two singers were "
                        "engraved as two voices.")
        warnings = list(plan.warnings)
        if warnings:
            summary += "\n" + "\n".join(warnings)
        self.status.setText(summary)
        self.save_button.setEnabled(True)

    def _failed(self, message):
        self.plan = None
        self.save_button.setEnabled(False)
        self.preview_area.clear()
        self.status.setText(message)

    def _finished(self):
        self._busy(False)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _busy(self, busy: bool):
        self.preview_button.setEnabled(not busy)
        self.tabs.setEnabled(not busy)
        self.pdf.setEnabled(not busy)
        self.transpose.setEnabled(not busy)
        self.keep_tags.setEnabled(not busy)
        self.remove_tags.setEnabled(not busy)
        self.preset_combo.setEnabled(not busy)
        for button in self.preset_buttons:
            button.setEnabled(not busy)
        self.save_button.setEnabled(not busy and self.plan is not None)

    def save_as(self):
        if self.plan is None or self.worker is not None:
            return
        stem = self.scene_data.path.stem
        default = self.scene_data.path.with_name(f"{stem}-{self.plan.spec.label}.ly")
        filename, _ = QFileDialog.getSaveFileName(
            self, "Save export", str(default), "LilyPond (*.ly)")
        if not filename:
            return
        target = Path(filename)
        if target.suffix.lower() != ".ly":
            target = target.with_suffix(".ly")
        try:
            write_text_atomic(target, self.plan.text, backup=False)
        except Exception as exc:  # noqa: BLE001 - report filesystem errors
            QMessageBox.warning(self, "Export", str(exc))
            return
        if not self.pdf.isChecked():
            self.status.setText(f"Saved {target}")
            self.accept()
            return
        self._busy(True)
        self.status.setText("Rendering the PDF…")
        text = self.plan.text

        def task():
            with tempfile.TemporaryDirectory(prefix="komponist-export-") as tmp:
                pdf = render_text(self.scene_data.path, text,
                                  output_dir=Path(tmp), timeout=300)
                destination = target.with_suffix(".pdf")
                copy_file_atomic(pdf, destination, backup=False)
                return destination

        self.worker = TaskWorker(task, "export PDF")
        self.worker.done.connect(
            lambda pdf: self._pdf_done(Path(pdf), target))
        self.worker.error.connect(self._pdf_failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _pdf_done(self, pdf: Path, target: Path):
        self.status.setText(f"Saved {target.name} and {pdf.name}")
        self.accept()

    def _pdf_failed(self, message):
        self.status.setText("The .ly file was saved, but LilyPond could not "
                            f"render the PDF:\n{message}")

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.status.setText("Still working; please wait a moment.")
            event.ignore()
            return
        super().closeEvent(event)


class NormalizeDialog(QDialog):
    """Preview a strip's pad/clip plan against the meter map. No writes.

    The strip stays inspection-only; this dialog answers "what would
    normalizing to N bars change?" with the real compile-gated plan.
    """

    def __init__(self, parent, strip: D.StripData):
        super().__init__(parent)
        self.strip = strip
        self.plan = None
        self.worker = None
        self.setWindowTitle(f"Normalize source · {strip.title}")

        longest = max((row.length for row in strip.rows), default=strip.total)
        self.target = QSpinBox()
        self.target.setRange(1, max(strip.total, longest) + 100)
        self.target.setValue(strip.total)
        self.allow_loss = QCheckBox("Allow note loss (destructive clip)")
        form = QFormLayout()
        form.addRow("Target bars", self.target)
        form.addRow("", self.allow_loss)

        self.preview_button = QPushButton("Preview")
        self.preview_button.clicked.connect(self.preview)
        buttons = QDialogButtonBox()
        buttons.addButton(self.preview_button, QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["Part", "Old", "New", "Action", "Removed notes",
             "Removed syllables"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setMinimumHeight(140)

        self.diff = QPlainTextEdit()
        self.diff.setReadOnly(True)
        self.diff.setMinimumSize(560, 260)
        self.diff.setPlaceholderText(
            "Preview compiles the normalized strip with LilyPond.")

        self.summary = QLabel("Choose a target bar count, then Preview.")
        self.summary.setWordWrap(True)

        layout = QVBoxLayout()
        layout.addLayout(form)
        layout.addWidget(self.table)
        layout.addWidget(self.diff, 1)
        layout.addWidget(self.summary)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.resize(760, 560)

    def preview(self):
        if self.worker is not None:
            return
        self._busy(True)
        self.summary.setText("Probing, normalizing, and compiling…")
        target = self.target.value()

        def task():
            return plan_normalize(
                self.strip.source, target,
                allow_note_loss=self.allow_loss.isChecked(),
                timeout=300)

        self.worker = TaskWorker(task, f"normalize {self.strip.source.name}")
        self.worker.done.connect(self._planned)
        self.worker.error.connect(self._failed)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _planned(self, plan):
        self.plan = plan
        self.table.setRowCount(len(plan.rows))
        for row_index, change in enumerate(plan.rows):
            for column, value in enumerate(
                    (change.part, change.old_bars, change.new_bars,
                     change.action or "—",
                     ", ".join(sorted(set(change.removed_notes))) or "—",
                     " ".join(change.removed_syllables) or "—")):
                item = QTableWidgetItem(str(value))
                if change.removed_notes:
                    item.setBackground(QColor("#f2b8b2"))
                    item.setForeground(QColor("#6b1f1a"))
                self.table.setItem(row_index, column, item)
        self.diff.setPlainText(plan.diff)
        summary = (f"Normalization to {plan.target_bars} bars compiles. "
                   f"{len(plan.rows)} row(s).")
        if plan.warnings:
            summary += "\n" + "\n".join(plan.warnings)
        self.summary.setText(summary)

    def _failed(self, message):
        self.plan = None
        self.diff.setPlainText("")
        self.summary.setText(message)

    def _finished(self):
        self._busy(False)
        if self.worker is not None:
            self.worker.deleteLater()
            self.worker = None

    def _busy(self, busy: bool):
        self.preview_button.setEnabled(not busy)
        self.target.setEnabled(not busy)
        self.allow_loss.setEnabled(not busy)

    def reject(self):
        if self.worker is not None and self.worker.isRunning():
            self.summary.setText("Still working; please wait a moment.")
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.summary.setText("Still working; please wait a moment.")
            event.ignore()
            return
        super().closeEvent(event)


class LogDialog(QDialog):
    """Show this run's debug log so it can be read or copied out."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Komponist debug log")
        self.resize(980, 600)

        self.path = current_log_path() or latest_log()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        shown = QLabel(str(self.path) if self.path else "No log file yet.")
        shown.setTextInteractionFlags(Qt.TextSelectableByMouse)
        shown.setWordWrap(True)
        shown.setStyleSheet("color:#4a4437;")
        layout.addWidget(shown)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.text.setFont(QFont("Monospace", 9))
        self.text.setPlainText(tail(self.path, 4000) if self.path else "")
        layout.addWidget(self.text, 1)

        buttons = QDialogButtonBox()
        copy_path = buttons.addButton("Copy path", QDialogButtonBox.ActionRole)
        copy_all = buttons.addButton("Copy log", QDialogButtonBox.ActionRole)
        buttons.addButton(QDialogButtonBox.Close)
        if not self.path:
            copy_path.setEnabled(False)
            copy_all.setEnabled(False)
        copy_path.clicked.connect(self._copy_path)
        copy_all.clicked.connect(self._copy_log)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _copy_path(self):
        if self.path:
            QApplication.clipboard().setText(str(self.path))

    def _copy_log(self):
        QApplication.clipboard().setText(self.text.toPlainText())


