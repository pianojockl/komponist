"""Multi-file edit support: patch accumulation, overlays, and plans.

Most scores are one `.ly` file, but voices and lyrics may live in ``\\include``
files. Operations accumulate patches per source unit, preview/verify them by
running LilyPond in a temporary mirror tree (so the real includes are never
touched), and attach the resulting per-file updates to the plan for
transactional apply.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from .compile import CompileResult
from .plan import attach_file_updates
from .probe import ProbeResult, probe_text
from .source import Patch, SourceError, apply_patches, unified_diff
from .validate import probe_checked
from .workspace import Workspace, load_workspace


class PatchAccumulator:
    """Collect source patches per file and produce updated texts/diffs."""

    def __init__(self, workspace: Workspace, main_text: str | None = None):
        self.main_path = workspace.main.path.resolve()
        self.originals: dict[Path, str] = {
            unit.path.resolve(): unit.text for unit in workspace.units
        }
        if main_text is not None:
            self.originals[self.main_path] = main_text
        self.originals.setdefault(self.main_path, workspace.main.text)
        self.patches: dict[Path, list[Patch]] = {}

    def add(self, unit_or_path: Any, patch: Patch) -> None:
        path = getattr(unit_or_path, "path", unit_or_path)
        resolved = Path(path).resolve()
        if resolved not in self.originals:
            raise SourceError(f"source file {resolved} is not in the workspace")
        self.patches.setdefault(resolved, []).append(patch)

    def extend(self, unit_or_path: Any, patches: list[Patch]) -> None:
        for patch in patches:
            self.add(unit_or_path, patch)

    def changed(self) -> bool:
        return bool(self.patches)

    def updated(self) -> dict[Path, str]:
        result: dict[Path, str] = {}
        for path, patches in self.patches.items():
            updated = apply_patches(self.originals[path], patches)
            if updated != self.originals[path]:
                result[path] = updated
        return result

    def updated_text(self, path: Path) -> str:
        resolved = Path(path).resolve()
        return self.updated().get(resolved, self.originals[resolved])

    def updated_main(self) -> str:
        return self.updated_text(self.main_path)

    def diff(self) -> str:
        pieces: list[str] = []
        for path, updated in sorted(self.updated().items()):
            pieces.append(unified_diff(
                self.originals[path], updated, str(path)))
        return "".join(pieces)


@contextmanager
def temp_score_tree(
    score_path: Path,
    updates: dict[Path, str],
    files: list[Path],
) -> Iterator[tuple[Path, Path]]:
    """Yield ``(temp_main, temp_base)`` with updated files in a temp mirror."""
    score_path = score_path.resolve()
    resolved_updates = {Path(path).resolve(): text
                        for path, text in updates.items()}
    all_paths = [score_path, *[Path(path).resolve() for path in files],
                 *resolved_updates.keys()]
    base = Path(os.path.commonpath([str(path) for path in all_paths]))
    if base == score_path:
        base = score_path.parent
    with tempfile.TemporaryDirectory(prefix="komponist-overlay-") as tmp:
        temp_base = Path(tmp) / "root"
        temp_base.mkdir(parents=True)
        seen_dirs: set[Path] = set()

        def ensure_parent(path: Path) -> Path:
            temp_path = temp_base / path.relative_to(base)
            parent = temp_path.parent
            if parent not in seen_dirs:
                parent.mkdir(parents=True, exist_ok=True)
                seen_dirs.add(parent)
            return temp_path

        for path in sorted(set(all_paths)):
            if not path.exists() and path not in resolved_updates:
                continue
            temp_path = ensure_parent(path)
            if path in resolved_updates:
                temp_path.write_text(resolved_updates[path], encoding="utf-8")
            else:
                try:
                    temp_path.symlink_to(path)
                except OSError:
                    shutil.copy2(path, temp_path)
        temp_main = ensure_parent(score_path)
        yield temp_main, temp_base


def _remap_file(path: Path | None, temp_base: Path, real_base: Path,
                temp_main: Path, real_score: Path) -> Path | None:
    if path is None:
        return None
    try:
        path = Path(path)
        if path.resolve() == temp_main.resolve():
            return real_score
        relative = path.resolve().relative_to(temp_base.resolve())
    except (OSError, ValueError):
        return path
    return (real_base / relative).resolve()


def remap_probe_result(result: ProbeResult, temp_base: Path, temp_main: Path,
                       real_score: Path, real_base: Path) -> ProbeResult:
    def map_file(path: Path | None) -> Path | None:
        return _remap_file(path, temp_base, real_base, temp_main, real_score)

    parts = []
    for part in result.parts:
        events = [replace(event, file=map_file(event.file))
                  for event in part.events]
        new_part = replace(part, events=events)
        parts.append(new_part)
    lyrics = [replace(lyric, file=map_file(lyric.file))
              for lyric in result.lyrics]
    aux_events = [replace(event, file=map_file(event.file))
                  for event in result.aux_events]
    files = [map_file(path) for path in result.files]
    return replace(
        result,
        source=real_score,
        parts=parts,
        lyrics=lyrics,
        aux_events=aux_events,
        files=[path for path in files if path is not None],
    )


def compile_and_probe_overlay(
    workspace: Workspace,
    score_path: Path,
    original_text: str,
    accumulator: PatchAccumulator,
    *,
    baseline_stderr: str | None,
    timeout: int = 120,
    label: str = "the edited score",
) -> tuple[CompileResult, ProbeResult]:
    updates = accumulator.updated()
    main_path = score_path.resolve()
    original_main = accumulator.originals[main_path]
    updated_main = updates.get(main_path, original_main)
    overlay = dict(updates)
    overlay[main_path] = updated_main
    files = list(accumulator.originals)
    with temp_score_tree(score_path, overlay, files) as (temp_main, temp_base):
        compiled, candidate = probe_checked(
            temp_main, original_text, updated_main, timeout=timeout,
            baseline_stderr=baseline_stderr, label=label, use_cache=False)
        candidate = remap_probe_result(
            candidate, temp_base, temp_main, main_path,
            main_path.parent)
    return compiled, candidate


def attach_plan_updates(plan: Any, workspace: Workspace,
                        accumulator: PatchAccumulator) -> None:
    updates = accumulator.updated()
    attach_file_updates(plan, accumulator.originals, updates)


def probe_with_updates(
    score_path: Path,
    main_text: str,
    updates: dict[Path, str] | None = None,
    *,
    timeout: int = 120,
) -> ProbeResult:
    """Probe *main_text* with in-memory replacement texts for included files."""
    main_path = Path(score_path).resolve()
    overlay = {Path(path).resolve(): value
               for path, value in (updates or {}).items()}
    overlay[main_path] = main_text
    workspace = load_workspace(score_path, main_text, file_texts=overlay)
    files = [unit.path for unit in workspace.units]
    with temp_score_tree(score_path, overlay, files) as (temp_main, temp_base):
        candidate = probe_text(temp_main, main_text, timeout=timeout,
                               use_cache=False)
        candidate = remap_probe_result(
            candidate, temp_base, temp_main, main_path, main_path.parent)
    return candidate
