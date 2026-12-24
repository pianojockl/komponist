from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest

from komponist.core.logging import (
    current_log_path,
    latest_log,
    setup_logging,
    tail,
)


@pytest.fixture
def restore_logging():
    """Undo the global side effects of ``setup_logging`` for other tests."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    level = root.level
    yield
    for handler in list(root.handlers):
        if handler not in handlers:
            handler.close()
            root.removeHandler(handler)
    root.setLevel(level)


def test_setup_writes_one_file_per_run(tmp_path, restore_logging):
    path = setup_logging(tmp_path, console=False, force=True)
    logging.getLogger("komponist.test").error("boom")
    assert path.exists()
    assert "boom" in path.read_text(encoding="utf-8")
    assert current_log_path() == path
    assert latest_log(tmp_path) == path


def test_setup_is_idempotent(tmp_path, restore_logging):
    first = setup_logging(tmp_path, console=False, force=True)
    second = setup_logging(tmp_path, console=False)
    assert first == second
    assert len(list(tmp_path.glob("komponist-*.log"))) == 1


def test_old_logs_are_pruned(tmp_path, restore_logging):
    import os

    for index in range(25):
        old = tmp_path / f"komponist-20260101-0000{index:02d}-1.log"
        old.write_text("x", encoding="utf-8")
        stamp = time.time() - (100 - index)
        os.utime(old, (stamp, stamp))
    setup_logging(tmp_path, console=False, force=True)
    assert len(list(tmp_path.glob("komponist-*.log"))) == 20


def test_tail_keeps_the_end(tmp_path):
    path = tmp_path / "sample.log"
    path.write_text("".join(f"line {i}\n" for i in range(500)), encoding="utf-8")
    text = tail(path, 3)
    assert text == "line 497\nline 498\nline 499\n"


def test_tail_reports_missing_file(tmp_path):
    assert "cannot read" in tail(tmp_path / "missing.log")


def test_default_log_dir_honours_override(tmp_path, monkeypatch):
    from komponist.core import logging as log_module

    monkeypatch.setenv("KOMPONIST_LOG_DIR", str(tmp_path / "custom"))
    assert log_module.default_log_dir() == tmp_path / "custom"


def test_cli_logs_lists_and_shows(tmp_path, capsys):
    from komponist.cli import main

    setup_logging(tmp_path, console=False, force=True)
    logging.getLogger("komponist.test").warning("visible in the log")
    assert main(["--log-dir", str(tmp_path), "logs"]) == 0
    out = capsys.readouterr().out
    assert "visible in the log" in out
    assert main(["--log-dir", str(tmp_path), "logs", "--list"]) == 0
    assert "komponist-" in capsys.readouterr().out


def test_logs_command_creates_no_log(tmp_path, restore_logging, monkeypatch):
    from komponist.cli import main

    monkeypatch.setenv("KOMPONIST_LOG_DIR", str(tmp_path))
    main(["logs"])
    assert list(Path(tmp_path).glob("komponist-*.log")) == []
