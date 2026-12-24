from __future__ import annotations

from pathlib import Path

from komponist.core.save import copy_file_atomic, write_text_atomic


def test_write_replaces_the_file_and_keeps_a_backup(tmp_path: Path) -> None:
    score = tmp_path / "score.ly"
    score.write_text("old", encoding="utf-8")
    backup = write_text_atomic(score, "new", backup=True)
    assert score.read_text(encoding="utf-8") == "new"
    assert backup is not None and backup.exists()
    assert backup.read_text(encoding="utf-8") == "old"
    assert backup.parent.name == "backups"
    assert backup.parent.parent.name == ".komponist"


def test_write_without_backup_leaves_no_directory(tmp_path: Path) -> None:
    score = tmp_path / "score.ly"
    score.write_text("old", encoding="utf-8")
    backup = write_text_atomic(score, "new", backup=False)
    assert backup is None
    assert not (tmp_path / ".komponist").exists()


def test_write_creates_parent_directories(tmp_path: Path) -> None:
    score = tmp_path / "nested" / "score.ly"
    write_text_atomic(score, "new", backup=False)
    assert score.read_text(encoding="utf-8") == "new"


def test_copy_with_backup(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"new pdf")
    target = tmp_path / "score.pdf"
    target.write_bytes(b"old pdf")
    backup = copy_file_atomic(source, target, backup=True)
    assert target.read_bytes() == b"new pdf"
    assert backup is not None and backup.read_bytes() == b"old pdf"
