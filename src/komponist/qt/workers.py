"""Background task worker for LilyPond probe/compile/render jobs."""
from __future__ import annotations

import logging

from PySide6.QtCore import QThread, Signal


class TaskWorker(QThread):
    """Run a blocking probe/compile/render task off the UI thread."""

    done = Signal(object)
    error = Signal(str)

    def __init__(self, fn, label: str = "task"):
        super().__init__()
        self.fn = fn
        self.label = label

    def run(self):
        logger = logging.getLogger("komponist.task")
        logger.debug("start %s", self.label)
        try:
            result = self.fn()
        except Exception as exc:
            logger.exception("%s failed: %s", self.label, exc)
            self.error.emit(str(exc))
            return
        logger.debug("done %s", self.label)
        self.done.emit(result)
