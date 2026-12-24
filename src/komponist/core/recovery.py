"""Unsaved-work recovery copies kept under ``<score>/.komponist/recovery``.

Recovery files are separate from the canonical ``.ly`` source and from backups:
they are written while the composer works in memory, removed when the working
text is saved or discarded, and offered back on the next open.

Plain text recovery files store only the main score text. When in-memory edits
also touch included files, the recovery file uses a small JSON envelope with
paths relative to the score folder so staged include edits survive a crash too.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

_RECOVERY_FORMAT = "komponist-recovery"
_RECOVERY_VERSION = 2
_MISSING = object()


@dataclass(frozen=True)
class RecoverySnapshot:
    """Working text plus any pending included-file edits."""

    text: str
    extras: dict[Path, str] = field(default_factory=dict)
    saved_extras: dict[Path, str] = field(default_factory=dict)


def recovery_dir(score_path: Path) -> Path:
    return score_path.parent / ".komponist" / "recovery"


def recovery_path(score_path: Path) -> Path:
    return recovery_dir(score_path) / f"{score_path.name}.recovery"


def _pending_includes(
    score_path: Path,
    extras: dict[Path, str] | None,
    saved_extras: dict[Path, str] | None,
) -> list[dict[str, object]]:
    score = Path(score_path).resolve()
    saved = {Path(path).resolve(): text
             for path, text in (saved_extras or {}).items()}
    pending: list[dict[str, object]] = []
    for raw_path, text in (extras or {}).items():
        path = Path(raw_path).resolve()
        baseline = saved.get(path, _MISSING)
        if text == baseline:
            continue
        if baseline is _MISSING:
            baseline = None
        relative = os.path.relpath(path, score.parent)
        pending.append({
            "path": relative,
            "text": text,
            "baseline": baseline,
        })
    return pending


def write_recovery(
    score_path: Path,
    text: str,
    *,
    extras: dict[Path, str] | None = None,
    saved_extras: dict[Path, str] | None = None,
) -> Path:
    target = recovery_path(score_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = _pending_includes(score_path, extras, saved_extras)
    if pending:
        payload = {
            "format": _RECOVERY_FORMAT,
            "version": _RECOVERY_VERSION,
            "main": text,
            "includes": pending,
        }
        content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    else:
        content = text
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", suffix=".tmp",
        prefix=f".{score_path.stem}-", dir=target.parent, delete=False
    ) as handle:
        handle.write(content)
        temp_name = handle.name
    try:
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    return target


def read_recovery_snapshot(score_path: Path) -> RecoverySnapshot | None:
    target = recovery_path(score_path)
    try:
        raw = target.read_text(encoding="utf-8")
    except OSError:
        return None
    if raw.lstrip().startswith("{"):
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if (isinstance(data, dict)
                and data.get("format") == _RECOVERY_FORMAT
                and isinstance(data.get("main"), str)):
            base = Path(score_path).resolve().parent
            extras: dict[Path, str] = {}
            saved_extras: dict[Path, str] = {}
            for item in data.get("includes", []):
                if not isinstance(item, dict):
                    continue
                relative = item.get("path")
                text = item.get("text")
                baseline = item.get("baseline")
                if (not isinstance(relative, str) or not relative
                        or Path(relative).is_absolute()
                        or not isinstance(text, str)):
                    continue
                path = (base / relative).resolve()
                extras[path] = text
                if isinstance(baseline, str):
                    saved_extras[path] = baseline
            return RecoverySnapshot(
                data["main"], extras=extras, saved_extras=saved_extras)
    return RecoverySnapshot(raw)


def read_recovery(score_path: Path) -> str | None:
    snapshot = read_recovery_snapshot(score_path)
    return snapshot.text if snapshot is not None else None


def recovery_info(score_path: Path) -> dict[str, str] | None:
    target = recovery_path(score_path)
    if not target.exists():
        return None
    try:
        stat = target.stat()
    except OSError:
        return None
    return {
        "path": str(target),
        "saved_at": datetime.fromtimestamp(stat.st_mtime, UTC)
        .isoformat(timespec="seconds"),
    }


def clear_recovery(score_path: Path) -> bool:
    target = recovery_path(score_path)
    try:
        target.unlink()
        return True
    except OSError:
        return False


def list_recoveries(directory: Path) -> list[Path]:
    """Recovery files in *directory* (the parent folder of scores)."""
    folder = directory / ".komponist" / "recovery"
    if not folder.is_dir():
        return []
    return sorted(folder.glob("*.ly.recovery"))
