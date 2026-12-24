"""Remove one named part and its now-unused definitions from a score."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..compile import CompileResult
from ..multifile import PatchAccumulator, attach_plan_updates, compile_and_probe_overlay
from ..parts import PartBinding, discover
from ..plan import PlanMixin
from ..probe import ProbeResult, probe_text
from ..scene import ordered_rows
from ..source import Patch, SourceError, SourceFile, unified_diff
from ..workspace import load_workspace


@dataclass
class RemovePartPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    part_name: str
    removed_variables: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _line_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Widen a token span to its whole line when nothing else shares the line."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if (not text[line_start:start].strip()
            and (line_end == -1 or not text[end:line_end].strip())):
        return line_start, (line_end + 1 if line_end != -1 else len(text))
    return start, end


def _structured_notes(row: Any) -> list[tuple]:
    return [(event.moment, event.duration, event.pitch)
            for event in row.notes]


def plan_remove_part(
    path: Path,
    part_name: str,
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> RemovePartPlan:
    path = Path(path).resolve()
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    workspace = load_workspace(path, text)
    layout = workspace.layout
    if layout.block is None or not layout.entries:
        raise SourceError("could not find part references inside a \\score block")
    if layout.unknown_entries:
        raise SourceError(
            "the \\score block contains inline music or other entries; "
            "removing a part is only available for part references")
    all_bindings = list(layout.bindings)
    seen_parts = {binding.part for binding in all_bindings}
    known = set(workspace.definitions)
    for unit in workspace.units[1:]:
        for include_binding in discover(unit.text, known_names=known).bindings:
            if include_binding.part not in seen_parts:
                seen_parts.add(include_binding.part)
                all_bindings.append(include_binding)
    binding: PartBinding | None = next(
        (item for item in all_bindings if item.display == part_name), None)
    if binding is None:
        binding = next((item for item in all_bindings
                        if item.part == part_name), None)
    if binding is None:
        raise SourceError(f"part {part_name!r} was not found")
    if binding.inline or binding.staff is not None:
        raise SourceError(
            f"{part_name!r} is an inline staff entry; move it into a named "
            "part definition before removing it")
    if len(layout.entries) <= 1:
        raise SourceError("the score must keep at least one part")
    entries = [entry for entry in layout.entries if entry.part == binding.part]
    if len(entries) != 1:
        raise SourceError(
            f"part reference \\{binding.part} appears {len(entries)} times in "
            "the score; remove the duplicate reference first")
    entry = entries[0]
    part_definition = workspace.definition(binding.part)
    if part_definition is not None:
        part_unit, part_start, part_end = part_definition
        part_span = part_unit.text[part_start:part_end]
    else:
        part_span = text[binding.define_start:binding.define_end]
    for lyric in binding.lyrics:
        found = workspace.definition(lyric)
        if found is not None and ("\\" + lyric) not in part_span:
            raise SourceError(
                f"{part_name!r} has an attached external \\addlyrics block "
                f"for {lyric}; move the lyric block inside the part definition "
                "before removing the part")
    other_bindings = [item for item in all_bindings if item is not binding]
    shared_names = {
        name for item in other_bindings
        for name in (item.part, *item.voices, *item.lyrics)
    }

    accumulator = PatchAccumulator(workspace, text)
    entry_start, entry_end = _line_span(text, entry.pos, entry.end)
    accumulator.add(
        workspace.main,
        Patch(entry_start, entry_end, "", "remove-part-reference",
              workspace.main.source.line_of(entry.pos)))
    removed_variables: list[str] = []
    names = [binding.part, *binding.voices, *binding.lyrics]
    for name in dict.fromkeys(names):
        if name in shared_names:
            continue
        found = workspace.definition(name)
        if found is None:
            continue
        unit, start, end = found
        start, end = _line_span(unit.text, start, end)
        accumulator.add(
            unit,
            Patch(start, end, "", f"remove-definition-{name}",
                  unit.source.line_of(start)))
        removed_variables.append(name)
    if not accumulator.changed():
        raise SourceError("removing the part produces no source change")

    baseline = result
    compiled, candidate = compile_and_probe_overlay(
        workspace, path, text, accumulator,
        baseline_stderr=baseline.stderr, timeout=timeout,
        label="the score after removing a part")
    updates = accumulator.updated()
    updated_main = accumulator.updated_text(workspace.main.path)
    after_workspace = load_workspace(path, updated_main, file_texts=updates)
    before_rows = {name: raw for raw, name, _binding, _staff
                   in ordered_rows(baseline, layout)}
    after_rows = {name: raw for raw, name, _binding, _staff
                  in ordered_rows(candidate, after_workspace.layout)}
    expected_names = [name for name in before_rows if name != part_name]
    if list(after_rows) != expected_names:
        raise SourceError(
            "internal check: removing the part changed the remaining part order")
    for name in expected_names:
        if _structured_notes(before_rows[name]) != _structured_notes(after_rows[name]):
            raise SourceError(
                f"internal check: removing {part_name!r} changed notes in {name!r}")
    removed_staff = next(
        (raw.staff for raw, name, _binding, _staff in ordered_rows(baseline, layout)
         if name == part_name), None)
    before_lyrics = sorted(
        (lyric.text, lyric.moment, lyric.staff)
        for lyric in baseline.lyrics if lyric.staff != removed_staff)
    after_lyrics = sorted(
        (lyric.text, lyric.moment, lyric.staff) for lyric in candidate.lyrics)
    if before_lyrics != after_lyrics:
        raise SourceError(
            "internal check: removing the part changed remaining lyrics")
    if sorted((mark.label, mark.moment) for mark in baseline.marks) != sorted(
            (mark.label, mark.moment) for mark in candidate.marks):
        raise SourceError(
            "internal check: removing the part changed rehearsal marks")
    updated = accumulator.updated_main()
    plan = RemovePartPlan(
        source=workspace.main.source,
        updated=updated,
        diff=accumulator.diff() or unified_diff(text, updated, str(path)),
        compile=compiled,
        part_name=part_name,
        removed_variables=removed_variables,
    )
    attach_plan_updates(plan, workspace, accumulator)
    return plan
