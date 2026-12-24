"""Rename a part's identifiers and staff display names, including includes."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import ly.lex

from ..compile import CompileResult
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..plan import PlanMixin
from ..probe import probe_text
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    assert_identifiers_absent,
    plan_display_name_patches,
    plan_identifier_patches,
    unified_diff,
)
from ..workspace import load_workspace

logger = logging.getLogger(__name__)


@dataclass
class RenamePlan(PlanMixin):
    source: SourceFile
    patches: list[Patch]
    updated: str
    diff: str
    compile: CompileResult
    warnings: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(getattr(self, "file_updates", None)) or (
            self.updated != self.source.text)


@dataclass(frozen=True)
class DisplayChange:
    property: str
    old: str
    new: str


def _validate_rename_pair(old: str, new: str,
                          all_used: set[str]) -> tuple[str, str]:
    old = old.lstrip("\\")
    new = new.lstrip("\\")
    if not old or not new:
        raise SourceError("identifier names must not be empty")
    if old == new:
        raise SourceError(f"identifier {old!r} is already named {new!r}")
    if not new[0].isalpha() or not all(c.isalnum() or c == "_" for c in new):
        raise SourceError(
            f"invalid LilyPond identifier {new!r}; use letters, digits, underscore")
    if new in all_used and new != old:
        raise SourceError(f"identifier {new!r} already exists in the score")
    if old not in all_used:
        raise SourceError(f"identifier {old!r} was not found")
    return old, new


def plan_rename(
    path: Path,
    renames: list[tuple[str, str]] | None = None,
    display_changes: list[DisplayChange] | None = None,
    timeout: int = 120,
    text: str | None = None,
) -> RenamePlan:
    path = path.resolve()
    if text is None:
        text = path.read_text(encoding="utf-8")
    logger.info("rename plan: %s renames=%s display=%s", path, renames, display_changes)
    workspace = load_workspace(path, text)
    accumulator = PatchAccumulator(workspace, text)
    warnings: list[str] = []

    if renames:
        all_used: set[str] = set()
        for unit in workspace.units:
            all_used.update(unit.source.identifiers())
        targets: set[str] = set()
        validated: list[tuple[str, str]] = []
        for old, new in renames:
            old, new = _validate_rename_pair(old, new, all_used)
            if new in targets:
                raise SourceError(f"duplicate target identifier {new!r}")
            targets.add(new)
            validated.append((old, new))
        found_any = False
        for old, new in validated:
            for unit in workspace.units:
                identifiers = unit.source.identifiers()
                if old not in identifiers:
                    continue
                found_any = True
                patches = plan_identifier_patches(unit.source, [(old, new)])
                accumulator.extend(unit, patches)
        if not found_any:
            raise SourceError(f"identifier {renames[0][0]!r} was not found")

    if display_changes:
        for change in display_changes:
            found = False
            for unit in workspace.units:
                tokens = [token for token in
                          unit.source.display_name_tokens(change.property)
                          if str(token) == change.old]
                if not tokens:
                    continue
                found = True
                patches, name_warnings = plan_display_name_patches(
                    unit.source,
                    [(change.property, change.old, change.new)])
                accumulator.extend(unit, patches)
                warnings.extend(name_warnings)
            if not found:
                warnings.append(
                    f"{change.property} value {change.old!r} was not found")

    if not accumulator.changed():
        raise SourceError("nothing to change")
    if accumulator.changed():
        # Detect a no-op rename/display replacement before compiling.
        for unit in workspace.units:
            updated_unit = accumulator.updated_text(unit.path)
            if unit.text != updated_unit:
                break
        else:
            raise SourceError("the requested names produce no source change")

    source = workspace.main.source
    baseline = probe_text(path, text, timeout=timeout)
    result, _candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=baseline.stderr, timeout=timeout,
        label="the renamed score")

    if renames:
        removed = {old.lstrip("\\") for old, _ in renames}
        for unit in workspace.units:
            updated_unit_text = accumulator.updated_text(unit.path)
            updated_source = SourceFile(
                unit.path, updated_unit_text,
                list(ly.lex.state("lilypond").tokens(updated_unit_text)))
            assert_identifiers_absent(updated_source, removed)
    logger.info("rename plan ok: %d file(s)",
                len(accumulator.updated()))
    updated = accumulator.updated_main()
    plan = RenamePlan(
        source=source,
        patches=sorted(
            [patch for patches in accumulator.patches.values()
             for patch in patches],
            key=lambda patch: patch.start),
        updated=updated,
        diff=accumulator.diff() if accumulator.changed()
        else unified_diff(text, updated, str(path)),
        compile=result,
        warnings=warnings,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan


def apply_rename(plan: RenamePlan, backup: bool = True) -> Path | None:
    """Write the plan atomically. Returns the backup path, if one was made."""
    logger.info("rename apply: %s", plan.source.path)
    return plan.apply(backup=backup)
