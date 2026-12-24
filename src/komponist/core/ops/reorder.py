"""Reorder the staff entries inside the first ``\\score`` block."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import ly.lex

from ..compile import CompileResult
from ..parts import discover
from ..plan import PlanMixin
from ..source import Patch, SourceError, SourceFile, apply_patches, unified_diff
from ..validate import probe_checked


@dataclass
class ReorderPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    order: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def plan_reorder(
    path: Path,
    order: list[str],
    timeout: int = 120,
    text: str | None = None,
) -> ReorderPlan:
    """Rewrite the score's part references in *order* (display names)."""
    if text is None:
        source = SourceFile.load(path)
    else:
        source = SourceFile(path, text, list(ly.lex.state("lilypond").tokens(text)))

    layout = discover(source.text)
    if not layout.entries or layout.block is None:
        raise SourceError("could not find part references inside a \\score block")
    if layout.unknown_entries:
        raise SourceError(
            "the \\score block contains inline music or other entries; "
            "reordering is only available for part references")
    by_part = layout.by_part()
    entries = {}
    for entry in layout.entries:
        binding = by_part.get(entry.part)
        display = binding.display if binding else entry.part
        if display in entries:
            raise SourceError(
                f"two parts are named {display!r}; rename one before reordering")
        entries[display] = entry
    if sorted(order) != sorted(entries):
        raise SourceError(
            "the requested order does not match the parts in the score: "
            + ", ".join(sorted(entries)))

    chosen = [entries[name] for name in order]
    suffix = source.text[layout.entries[-1].end : layout.block[1]]
    body = "".join(
        entry.prefix + source.text[entry.pos : entry.end] for entry in chosen
    ) + suffix
    patch = Patch(layout.block[0], layout.block[1], body, "part-order",
                  source.line_of(layout.block[0]))
    updated = apply_patches(source.text, [patch])
    if updated == source.text:
        raise SourceError("the requested order produces no source change")

    compiled, _candidate = probe_checked(
        path, source.text, updated, timeout=timeout,
        label="the new part order")

    return ReorderPlan(
        source=source,
        updated=updated,
        diff=unified_diff(source.text, updated, str(path)),
        compile=compiled,
        order=order,
    )
