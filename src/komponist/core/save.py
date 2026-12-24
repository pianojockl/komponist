"""Atomic source writes with a backup, shared by the CLI and the app."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

BACKUP_KEEP = 30
BACKUP_MAX_AGE_DAYS = 30


def backups_dir(path: Path) -> Path:
    return path.parent / ".komponist" / "backups"


def prune_backups(
    directory: Path,
    keep: int = BACKUP_KEEP,
    max_age_days: int = BACKUP_MAX_AGE_DAYS,
) -> int:
    """Delete old excess backups in *directory*; return how many were removed."""
    if not directory.is_dir():
        return 0
    try:
        entries = sorted(
            (entry for entry in directory.iterdir() if entry.is_file()),
            key=lambda entry: entry.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return 0
    cutoff = datetime.now(UTC).timestamp() - max_age_days * 86400
    removed = 0
    for index, entry in enumerate(entries):
        try:
            if index >= keep or entry.stat().st_mtime < cutoff:
                entry.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


def backup_path_for(path: Path, prune: bool = True) -> Path:
    directory = backups_dir(path)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"{stamp}-{path.name}"
    if prune:
        prune_backups(directory)
    return target


def write_text_atomic(path: Path, text: str, backup: bool = True) -> Path | None:
    """Write *text* to *path* atomically; return the backup path if made."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Path | None = None
    if backup and path.exists():
        backup_path = backup_path_for(path)
        shutil.copy2(path, backup_path)
        prune_backups(backup_path.parent)

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".tmp",
        prefix=f".{path.stem}-", dir=path.parent, delete=False
    ) as handle:
        handle.write(text)
        temp_name = handle.name
    try:
        if path.exists():
            os.chmod(temp_name, path.stat().st_mode & 0o777)
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    return backup_path


def copy_file_atomic(source: Path, target: Path, backup: bool = True) -> Path | None:
    """Copy *source* over *target* atomically, backing up the old target."""
    target = target.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    backup_path: Path | None = None
    if backup and target.exists():
        backup_path = backup_path_for(target)
        shutil.copy2(target, backup_path)
        prune_backups(backup_path.parent)
    with tempfile.NamedTemporaryFile(
            suffix=".tmp", prefix=f".{target.stem}-", dir=target.parent,
            delete=False) as handle:
        temp_name = handle.name
    try:
        shutil.copy2(source, temp_name)
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    return backup_path
