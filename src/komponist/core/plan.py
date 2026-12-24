"""Shared result and apply protocol for source-editing operations.

Every operation returns its own dataclass (``AssignPlan``, ``InsertBarsPlan``,
``NormalizePlan``, ``RenamePlan``, ``ReorderPlan``) with the same core fields:
``source`` (the before text), ``updated`` (the after text), ``diff``,
``compile`` (the successful compile gate), and ``warnings``. Plans that edit an
existing file inherit :class:`PlanMixin` and can be applied transactionally
through :func:`apply_plan`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from .compile import CompileResult
from .save import write_text_atomic
from .source import SourceError, SourceFile


class PlanLike(Protocol):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    warnings: list[str]


def attach_file_updates(plan: Any, originals: dict[Path, str],
                        updates: dict[Path, str]) -> None:
    """Attach multi-file updates and originals to a plan instance."""
    plan.file_updates = {Path(path).resolve(): text
                         for path, text in updates.items()}
    plan.original_files = {Path(path).resolve(): text
                           for path, text in originals.items()}
    main = plan.source.path.resolve()
    if main in plan.file_updates:
        plan.updated = plan.file_updates[main]


def copy_file_updates(source_plan: Any, target_plan: Any) -> None:
    if hasattr(source_plan, "file_updates"):
        target_plan.file_updates = dict(source_plan.file_updates)
    if hasattr(source_plan, "original_files"):
        target_plan.original_files = dict(source_plan.original_files)


def apply_plan(plan: PlanLike, backup: bool = True) -> Path | None:
    """Write *plan* transactionally; refuse if any file changed since planning."""
    path = plan.source.path.resolve()
    file_updates = getattr(plan, "file_updates", None)
    if file_updates:
        originals = getattr(plan, "original_files", {})
        for target, old_text in originals.items():
            try:
                current = Path(target).read_text(encoding="utf-8")
            except OSError as exc:
                raise SourceError(f"could not re-read {target}: {exc}") from exc
            if current != old_text:
                raise SourceError(
                    "a score file changed after the preview; re-run the preview")
        main_backup: Path | None = None
        for target in sorted(file_updates):
            updated = file_updates[target]
            current = Path(target).read_text(encoding="utf-8")
            if current == updated:
                continue
            made = write_text_atomic(Path(target), updated, backup=backup)
            if Path(target).resolve() == path and made is not None or main_backup is None:
                main_backup = made
        return main_backup
    try:
        current = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SourceError(f"could not re-read {path}: {exc}") from exc
    if current != plan.source.text:
        raise SourceError("the score changed after the preview; re-run the preview")
    return write_text_atomic(path, plan.updated, backup=backup)


class PlanMixin:
    """Adds the shared ``plan.apply()`` method to an operation dataclass."""

    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    warnings: list[str]

    def apply(self, backup: bool = True) -> Path | None:
        return apply_plan(self, backup=backup)
