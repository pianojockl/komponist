"""Per-run debug logging for Komponist.

Every launch writes one file below ``$XDG_STATE_HOME/komponist/logs`` (default
``~/.local/state/komponist/logs``) and prunes older runs. ``setup_logging`` is
idempotent, so the CLI, the Qt prototype, and tests can call it freely.

The log is meant to be read after the fact: timings for probe/compile/render,
the exact LilyPond command line, LilyPond's own errors, Qt warnings, and full
tracebacks for exceptions raised in worker threads.
"""
from __future__ import annotations

import logging
import os
import platform
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

LOGGER_NAME = "komponist"
_CONFIGURED = False
_CURRENT: Path | None = None
_HOOKS_INSTALLED = False
_QT_HANDLER_INSTALLED = False
_HANDLERS: list[logging.Handler] = []
_FORMAT = "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def default_log_dir() -> Path:
    override = os.environ.get("KOMPONIST_LOG_DIR")
    if override:
        return Path(override).expanduser()
    state = os.environ.get("XDG_STATE_HOME")
    base = Path(state).expanduser() if state else Path.home() / ".local" / "state"
    return base / "komponist" / "logs"


def current_log_path() -> Path | None:
    """The log file of this process, once ``setup_logging`` has run."""
    return _CURRENT


def setup_logging(
    log_dir: Path | None = None,
    debug: bool = False,
    console: bool = True,
    force: bool = False,
) -> Path:
    """Configure the root logger and return this run's log file."""
    global _CONFIGURED, _CURRENT
    log_dir = Path(log_dir).expanduser() if log_dir else default_log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)

    if _CONFIGURED and not force:
        assert _CURRENT is not None
        return _CURRENT

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = log_dir / f"komponist-{stamp}-{os.getpid()}.log"

    root = logging.getLogger()
    for handler in _HANDLERS:
        handler.close()
        root.removeHandler(handler)
    _HANDLERS.clear()

    root.setLevel(logging.DEBUG)
    formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)

    file_handler = logging.FileHandler(path, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    _HANDLERS.append(file_handler)

    if console:
        stream = logging.StreamHandler()
        stream.setLevel(logging.DEBUG if debug else logging.INFO)
        stream.setFormatter(formatter)
        root.addHandler(stream)
        _HANDLERS.append(stream)

    _install_exception_hooks()
    _cleanup_old_logs(log_dir)
    _CONFIGURED = True
    _CURRENT = path
    logging.getLogger(LOGGER_NAME).info("log file: %s", path)
    return path


def latest_log(log_dir: Path | None = None) -> Path | None:
    """The most recent log file, even from an earlier run."""
    log_dir = Path(log_dir).expanduser() if log_dir else default_log_dir()
    try:
        logs = sorted(
            log_dir.glob("komponist-*.log"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return None
    return logs[0] if logs else None


def tail(path: Path, lines: int = 200) -> str:
    """The last ``lines`` lines of a file, without loading all of it into memory."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            recent = deque(handle, maxlen=max(1, lines))
    except OSError as exc:
        return f"cannot read {path}: {exc}"
    return "".join(recent)


def _cleanup_old_logs(log_dir: Path, keep: int = 20) -> None:
    try:
        logs = sorted(
            log_dir.glob("komponist-*.log"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for old in logs[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def _install_exception_hooks() -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True
    logger = logging.getLogger(LOGGER_NAME)
    previous = sys.excepthook

    def excepthook(exc_type: Any, exc: Any, tb: Any) -> None:
        logger.critical("unhandled exception", exc_info=(exc_type, exc, tb))
        previous(exc_type, exc, tb)

    sys.excepthook = excepthook

    def thread_hook(args: Any) -> None:
        logger.critical(
            "unhandled exception in thread %s",
            args.thread.name if args.thread else "?",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = thread_hook


def log_environment(argv: list[str] | None = None) -> None:
    logger = logging.getLogger(LOGGER_NAME)
    logger.info("starting komponist")
    logger.info("argv: %s", argv or sys.argv)
    logger.info("python: %s", sys.version.replace("\n", " "))
    logger.info("platform: %s", platform.platform())
    logger.info("cwd: %s", Path.cwd())
    try:
        import PySide6

        logger.info("pyside6: %s", PySide6.__version__)
        from PySide6.QtCore import qVersion

        logger.info("qt: %s", qVersion())
    except Exception:
        logger.debug("PySide6 not available / not a Qt run")
    from shutil import which

    logger.info("lilypond: %s", which("lilypond") or "not found")


def install_qt_message_handler() -> None:
    """Route Qt's own warnings into the log; silently skip without PySide6."""
    global _QT_HANDLER_INSTALLED
    if _QT_HANDLER_INSTALLED:
        return
    try:
        from PySide6.QtCore import QtMsgType, qInstallMessageHandler
    except Exception:
        return
    _QT_HANDLER_INSTALLED = True

    logger = logging.getLogger("qt")
    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }
    # A log record must never re-enter Qt and recurse.
    guard = threading.local()

    def handler(mode: str, context: Any, message: str) -> None:
        if getattr(guard, "active", False):
            return
        guard.active = True
        try:
            where = ""
            if context is not None and getattr(context, "file", None):
                where = f" ({context.file}:{context.line})"
            logger.log(levels.get(mode, logging.WARNING), "%s%s", message, where)
        finally:
            guard.active = False

    qInstallMessageHandler(handler)
