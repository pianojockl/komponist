"""Add a new empty timed staff/part to a score."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from ..bars import span_rests
from ..compile import CompileResult
from ..model import Bar, build_scene, discover_voices
from ..plan import PlanMixin
from ..probe import ProbeResult, probe_text
from ..source import (
    Patch,
    SourceError,
    SourceFile,
    apply_patches,
    unified_diff,
)
from ..validate import probe_checked
from ..workspace import load_workspace

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InstrumentTemplate:
    clef: str
    short_name: str
    voice_type: str = ""
    group: str | None = None


INSTRUMENT_TEMPLATES: dict[str, InstrumentTemplate] = {
    "flute": InstrumentTemplate("treble", "Fl."),
    "piccolo": InstrumentTemplate("treble", "Picc."),
    "oboe": InstrumentTemplate("treble", "Ob."),
    "cor anglais": InstrumentTemplate("treble", "C. A."),
    "clarinet": InstrumentTemplate("treble", "Cl."),
    "bass clarinet": InstrumentTemplate("treble", "B. Cl."),
    "bassoon": InstrumentTemplate("bass", "Bsn."),
    "horn": InstrumentTemplate("treble", "Hn."),
    "trumpet": InstrumentTemplate("treble", "Tpt."),
    "trombone": InstrumentTemplate("bass", "Tbn."),
    "tuba": InstrumentTemplate("bass", "Tb."),
    "timpani": InstrumentTemplate("bass", "Timp."),
    "percussion": InstrumentTemplate("percussion", "Perc."),
    "violin": InstrumentTemplate("treble", "Vln."),
    "viola": InstrumentTemplate("alto", "Vla."),
    "cello": InstrumentTemplate("bass", "Vc."),
    "double bass": InstrumentTemplate("bass", "Cb."),
    "contrabass": InstrumentTemplate("bass", "Cb."),
    "harp": InstrumentTemplate("treble", "Hp."),
    "guitar": InstrumentTemplate("treble_8", "Gtr."),
    "piano": InstrumentTemplate("treble", "Pno."),
}


@dataclass
class AddPartPlan(PlanMixin):
    source: SourceFile
    updated: str
    diff: str
    compile: CompileResult
    display_name: str
    short_name: str
    part_name: str
    voice_name: str
    lyric_name: str | None
    clef: str
    after_part: str | None = None
    role: str = ""
    voice_type: str = ""
    warnings: list[str] = field(default_factory=list)
    candidate: ProbeResult | None = None


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _identifier_base(name: str) -> str:
    words = [word for word in re.split(r"[^0-9A-Za-z]+", name) if word]
    if not words:
        return "newPart"
    base = words[0].lower()
    for word in words[1:]:
        base += word[:1].upper() + word[1:].lower()
    if base[0].isdigit():
        base = "part" + base
    return base


def _unique_name(base: str, existing: set[str]) -> str:
    candidate = base
    suffix = 2
    while candidate in existing:
        candidate = f"{base}{suffix}"
        suffix += 1
    return candidate


def _rest_body(bars: list[Bar], end: Fraction) -> str:
    return span_rests(bars, bars[0].start, end, symbol="R",
                      meters="changes-anywhere")


def plan_add_part(
    path: Path,
    display_name: str,
    *,
    short_name: str | None = None,
    clef: str | None = None,
    voice_type: str | None = None,
    after_part: str | None = None,
    with_lyrics: bool = False,
    template: bool = True,
    role: str = "",
    timeout: int = 120,
    text: str | None = None,
    result: ProbeResult | None = None,
) -> AddPartPlan:
    """Add an empty staff whose rests fill the scene's exact meter map."""
    display_name = display_name.strip()
    if not display_name:
        raise SourceError("the part name must not be empty")
    if text is None:
        text = path.read_text(encoding="utf-8")
    if result is None:
        result = probe_text(path, text, timeout=timeout)
    scene = build_scene(result, voices=discover_voices(text) or None)
    if not scene.bars:
        raise SourceError("the score has no bars to fill")
    workspace = load_workspace(path, text)
    source = workspace.main.source
    existing_displays = {binding.display for binding in workspace.layout.bindings}
    if display_name in existing_displays:
        raise SourceError(
            f"a part named {display_name!r} already exists; rename or choose another name")
    template_info = (INSTRUMENT_TEMPLATES.get(display_name.lower())
                     if template else None)
    if clef is None:
        clef = template_info.clef if template_info else "treble"
    if short_name is None:
        short_name = (template_info.short_name if template_info
                      else display_name[:4])
    if voice_type is None:
        voice_type = template_info.voice_type if template_info else ""
    clef = clef.strip()
    if not clef:
        raise SourceError("the clef must not be empty")

    layout = workspace.layout
    if layout.unknown_entries:
        raise SourceError(
            "the \\score block contains inline or unknown entries; "
            "adding a part currently requires part references in the score")
    if not layout.entries or layout.block is None:
        raise SourceError(
            "could not find part references inside a \\score block")
    if after_part is not None:
        by_part = layout.by_part()
        anchor_entry = None
        for entry in layout.entries:
            binding = by_part.get(entry.part)
            if binding is not None and binding.display == after_part:
                anchor_entry = entry
                break
        if anchor_entry is None:
            raise SourceError(f"part {after_part!r} was not found in the score")
    else:
        anchor_entry = layout.entries[-1]

    existing_names = set(workspace.definitions)
    base = _unique_name(_identifier_base(display_name), existing_names)
    voice_name = _unique_name(f"{base}Voice", existing_names)
    existing_names.add(voice_name)
    part_name = _unique_name(f"{base}Part", existing_names)
    existing_names.add(part_name)
    lyric_name = None
    if with_lyrics:
        lyric_name = _unique_name(f"{base}Lyrics", existing_names)

    end = scene.bars[-1].start + scene.bars[-1].duration
    rests = _rest_body(scene.bars, end)
    definitions = [f"{voice_name} = \\relative c' {{\n  {rests}\n}}"]
    staff = (
        f"  \\new Staff \\with {{\n"
        f"    instrumentName = \"{_escape(display_name)}\"\n"
        f"    shortInstrumentName = \"{_escape(short_name)}\"\n"
        f"  }} {{ \\clef {clef} \\{voice_name} }}"
    )
    if lyric_name is not None:
        definitions.append(f"{lyric_name} = \\lyricmode {{ }}")
    definitions.append(staff.replace("  \\new Staff", f"{part_name} = \\new Staff", 1))
    definition_text = "\n\n".join(definitions) + "\n\n"

    # Insert new definitions immediately before the first top-level \score.
    score_token = next(
        (token for token in source.tokens
         if type(token).__name__ == "Score"),
        None,
    )
    if score_token is None:
        raise SourceError("could not find a \\score block in the score")
    score_line_start = source.text.rfind("\n", 0, score_token.pos) + 1
    reference = f"\n    \\{part_name}"
    patches = [
        Patch(score_line_start, score_line_start, definition_text,
              "add-part-definitions", source.line_of(score_line_start)),
        Patch(anchor_entry.end, anchor_entry.end, reference,
              "add-part-reference", source.line_of(anchor_entry.end)),
    ]
    updated = apply_patches(text, patches)
    compiled, candidate = probe_checked(
        path, text, updated, timeout=timeout,
        baseline_stderr=result.stderr, label="the score after adding a part")
    candidate_scene = build_scene(
        candidate, voices=discover_voices(updated) or None)
    before_grid = [
        (bar.number, bar.start, bar.duration, bar.numerator, bar.denominator)
        for bar in scene.bars
    ]
    after_grid = [
        (bar.number, bar.start, bar.duration, bar.numerator, bar.denominator)
        for bar in candidate_scene.bars
    ]
    if before_grid != after_grid:
        raise SourceError("internal check: adding a part changed the bar grid")
    before_notes = sorted(
        (part.staff, event.moment, event.duration, event.pitch)
        for part in result.parts for event in part.notes)
    after_notes = sorted(
        (part.staff, event.moment, event.duration, event.pitch)
        for part in candidate.parts for event in part.notes)
    if before_notes != after_notes:
        raise SourceError("internal check: adding a part changed existing notes")
    before_lyrics = sorted((lyric.text, lyric.moment) for lyric in result.lyrics)
    after_lyrics = sorted((lyric.text, lyric.moment) for lyric in candidate.lyrics)
    if before_lyrics != after_lyrics:
        raise SourceError("internal check: adding a part changed lyrics")
    before_marks = sorted((mark.label, mark.moment) for mark in result.marks)
    after_marks = sorted((mark.label, mark.moment) for mark in candidate.marks)
    if before_marks != after_marks:
        raise SourceError("internal check: adding a part changed marks")
    new_part = next((part for part in candidate.parts
                     if part.staff == display_name), None)
    if new_part is None:
        # Inline/unnamed probe staff naming can differ; ensure at least a new
        # part exists with the expected length and no notes.
        if len(candidate.parts) != len(result.parts) + 1:
            raise SourceError("internal check: the new part was not discovered")
        new_part = [part for part in candidate.parts
                    if part.staff not in {p.staff for p in result.parts}][0]
    if new_part.notes:
        raise SourceError("internal check: the new part contains sounding notes")
    new_length = candidate.lengths.get(voice_name)
    if new_length != end:
        raise SourceError(
            f"internal check: the new part spans {new_length} instead of {end}")
    layout_after = load_workspace(path, updated).layout
    by_display = layout_after.by_display()
    if display_name not in by_display:
        raise SourceError("internal check: the new part binding was not discovered")
    if after_part is not None:
        ordered = [
            by_display[entry.part].display for entry in layout_after.entries
            if entry.part in by_display
        ]
        if (display_name in ordered and after_part in ordered
                and ordered.index(display_name) <= ordered.index(after_part)):
            raise SourceError(
                "internal check: the new part was not placed after "
                f"{after_part!r}")

    logger.info("add part plan: %s (%s) clef=%s after=%s",
                display_name, part_name, clef, after_part)
    return AddPartPlan(
        source=source,
        updated=updated,
        diff=unified_diff(text, updated, str(path)),
        compile=compiled,
        display_name=display_name,
        short_name=short_name,
        part_name=part_name,
        voice_name=voice_name,
        lyric_name=lyric_name,
        clef=clef,
        after_part=after_part,
        role=role,
        voice_type=voice_type,
        warnings=[],
        candidate=candidate,
    )
