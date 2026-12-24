"""Check registered project scenes in one batch."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .model import Issue, build_scene, part_voices
from .probe import ProbeError, probe_text
from .project import load_project, project_scene_paths
from .source import SourceError
from .workspace import load_workspace


@dataclass(frozen=True)
class SceneCheck:
    path: Path
    ok: bool
    total_bars: int = 0
    notes: int = 0
    issues: list[Issue] = field(default_factory=list)
    error: str | None = None
    warnings: list[str] = field(default_factory=list)


def check_scene(score_path: Path, *, strict: bool = False) -> SceneCheck:
    path = Path(score_path).expanduser().resolve()
    if not path.exists():
        return SceneCheck(path=path, ok=False, error="scene file is missing")
    try:
        text = path.read_text(encoding="utf-8")
        result = probe_text(path, text)
        workspace = load_workspace(path, text)
        scene = build_scene(
            result, voices=part_voices(workspace.layout) or None)
    except (OSError, ProbeError, SourceError, ValueError) as exc:
        return SceneCheck(path=path, ok=False, error=str(exc))
    ok = bool(scene.bars) and not scene.has_errors
    if strict and scene.issues:
        ok = False
    notes = sum(len(part.notes) for part in scene.parts)
    return SceneCheck(
        path=path, ok=ok, total_bars=len(scene.bars), notes=notes,
        issues=list(scene.issues),
        warnings=list(workspace.warnings))


def check_library(score_or_directory: Path, *,
                  strict: bool = False) -> list[SceneCheck]:
    anchor = Path(score_or_directory).expanduser().resolve()
    if not anchor.exists():
        raise FileNotFoundError(f"project path does not exist: {anchor}")
    paths = project_scene_paths(anchor)
    if not paths and anchor.is_file():
        paths = [anchor]
    project = load_project(anchor)
    if not paths and project.scenes:
        # Preserve missing registered entries so the report names them.
        base = Path(project.directory).resolve()
        for entry in project.scenes:
            item = Path(entry)
            paths.append((item if item.is_absolute() else base / item).resolve())
    return [check_scene(path, strict=strict) for path in paths]
