"""Build every saved export preset for a project score."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..project import export_presets
from ..save import write_text_atomic
from ..source import SourceError
from .export import ExportPlan, plan_export


@dataclass(frozen=True)
class BuiltPart:
    preset: str
    path: Path
    plan: ExportPlan


@dataclass
class BuildPartsResult:
    parts: list[BuiltPart] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")
    return cleaned or "part"


def build_parts(
    score_path: Path,
    output_dir: Path,
    names: list[str] | None = None,
    timeout: int = 120,
) -> BuildPartsResult:
    """Generate and write standalone sheets for saved export presets."""
    score = Path(score_path).expanduser().resolve()
    if not score.exists():
        raise SourceError(f"score not found: {score}")
    presets = export_presets(score)
    if not presets:
        raise SourceError(
            "no saved export presets for this project; save one with "
            "`komponist export-preset` or the export dialog first")
    chosen = list(names or presets)
    missing = [name for name in chosen if name not in presets]
    if missing:
        raise SourceError(
            "unknown export preset(s): " + ", ".join(missing))
    plans = []
    for name in chosen:
        plan = plan_export(score, presets[name], timeout=timeout)
        if not plan.compile.ok:
            raise SourceError(f"preset {name!r} did not compile")
        plans.append((name, plan))
    out = Path(output_dir).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    used: set[Path] = set()
    result = BuildPartsResult()
    for name, plan in plans:
        stem = f"{_safe_filename(name)}-{score.stem}"
        target = out / f"{stem}.ly"
        suffix = 2
        while target in used:
            target = out / f"{stem}-{suffix}.ly"
            suffix += 1
        used.add(target)
        write_text_atomic(target, plan.text, backup=False)
        result.parts.append(BuiltPart(name, target, plan))
        result.warnings.extend(
            f"{name}: {warning}" for warning in plan.warnings)
    return result
