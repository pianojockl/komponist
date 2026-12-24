"""Project sidecar for scenes, cast/roles, and saved export presets.

The music stays in ordinary LilyPond files. Only metadata LilyPond cannot
express lives in ``<project>/.komponist/project.json``; this module never
stores a second editable copy of the score.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_PRESET_TUPLE_FIELDS = {
    "vocal", "cue", "extra_staves", "vocal_reduction",
    "keep_tags", "remove_tags",
}
_PRESET_BOOL_FIELDS = {"piano", "global_line", "chords"}
_PRESET_STR_FIELDS = {"title", "instrument", "transpose"}
_PRESET_FIELDS = _PRESET_TUPLE_FIELDS | _PRESET_BOOL_FIELDS | _PRESET_STR_FIELDS


@dataclass
class CastMember:
    role: str
    part: str
    voice_type: str = ""
    color: str = ""
    notes: str = ""


@dataclass
class Project:
    directory: Path
    scenes: list[str] = field(default_factory=list)
    cast: list[CastMember] = field(default_factory=list)
    export_presets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def member_for(self, part: str) -> CastMember | None:
        return next((member for member in self.cast if member.part == part), None)

    def assign_role(self, part: str, role: str, *, voice_type: str = "",
                    color: str = "", notes: str = "") -> CastMember:
        member = CastMember(
            role=role.strip(), part=part.strip(), voice_type=voice_type.strip(),
            color=color, notes=notes)
        for index, existing in enumerate(self.cast):
            if existing.part == member.part:
                self.cast[index] = member
                return member
        self.cast.append(member)
        return member

    def remove_role(self, part: str) -> bool:
        before = len(self.cast)
        self.cast = [member for member in self.cast if member.part != part]
        return len(self.cast) != before

    def add_scene(self, score_path: Path) -> str:
        target = Path(score_path).resolve()
        base = Path(self.directory).resolve()
        relative = os.path.relpath(target, base)
        if relative not in self.scenes:
            self.scenes.append(relative)
        return relative

    def remove_scene(self, score_path: Path) -> bool:
        target = Path(score_path).resolve()
        base = Path(self.directory).resolve()
        wanted = {
            target,
            (base / os.path.relpath(target, base)).resolve(),
        }
        kept = []
        removed = False
        for entry in self.scenes:
            candidate = Path(entry)
            resolved = (candidate if candidate.is_absolute()
                        else base / candidate).resolve()
            if resolved in wanted:
                removed = True
                continue
            kept.append(entry)
        self.scenes = kept
        return removed


def project_json_path(score_path: Path) -> Path:
    path = Path(score_path)
    directory = path if path.is_dir() else path.resolve().parent
    return directory / ".komponist" / "project.json"


def load_project(score_path: Path) -> Project:
    path = project_json_path(score_path)
    directory = path.parent.parent
    if not path.exists():
        return Project(directory=directory)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Project(directory=directory)
    cast = [
        CastMember(
            role=str(item.get("role", "")),
            part=str(item.get("part", "")),
            voice_type=str(item.get("voice_type", "")),
            color=str(item.get("color", "")),
            notes=str(item.get("notes", "")),
        )
        for item in data.get("cast", [])
        if isinstance(item, dict) and item.get("part")
    ]
    return Project(
        directory=directory,
        scenes=[str(scene) for scene in data.get("scenes", [])],
        cast=cast,
        export_presets={
            str(name): dict(value)
            for name, value in (data.get("export_presets") or {}).items()
            if isinstance(value, dict)
        },
    )


def save_project(project: Project) -> Path:
    path = project_json_path(project.directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "scenes": list(project.scenes),
        "cast": [
            {
                "role": member.role,
                "part": member.part,
                "voice_type": member.voice_type,
                "color": member.color,
                "notes": member.notes,
            }
            for member in project.cast
        ],
        "export_presets": project.export_presets,
    }
    with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".project-",
            suffix=".tmp", delete=False) as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
        temp_name = handle.name
    try:
        os.replace(temp_name, path)
    finally:
        Path(temp_name).unlink(missing_ok=True)
    return path


def assign_role(score_path: Path, part: str, role: str, *,
                voice_type: str = "", color: str = "",
                notes: str = "") -> Path:
    project = load_project(score_path)
    project.assign_role(part, role, voice_type=voice_type, color=color,
                        notes=notes)
    return save_project(project)


def remove_role(score_path: Path, part: str) -> bool:
    project = load_project(score_path)
    if not project.remove_role(part):
        return False
    save_project(project)
    return True


def replace_cast(score_path: Path, members: list[CastMember]) -> Path:
    project = load_project(score_path)
    project.cast = [
        CastMember(
            role=member.role.strip(), part=member.part.strip(),
            voice_type=member.voice_type.strip(), color=member.color,
            notes=member.notes)
        for member in members
        if member.part.strip() and member.role.strip()
    ]
    return save_project(project)


def cast_for(score_path: Path, part: str) -> CastMember | None:
    return load_project(score_path).member_for(part)


def register_scene(score_path: Path, scene_path: Path | None = None) -> Path:
    project = load_project(score_path)
    target = Path(scene_path) if scene_path is not None else Path(score_path)
    if target.is_dir():
        raise ValueError("a scene must be a .ly file, not a directory")
    if target.suffix.lower() != ".ly":
        raise ValueError(f"scene must be a .ly file: {target}")
    if not target.exists():
        raise FileNotFoundError(f"scene file does not exist: {target}")
    project.add_scene(target)
    return save_project(project)


def unregister_scene(score_path: Path, scene_path: Path | None = None) -> Path:
    project = load_project(score_path)
    target = Path(scene_path) if scene_path is not None else Path(score_path)
    if not project.remove_scene(target):
        raise ValueError(f"scene is not registered: {target}")
    return save_project(project)


def project_scene_paths(score_path: Path) -> list[Path]:
    project = load_project(score_path)
    base = Path(project.directory).resolve()
    found: list[Path] = []
    seen: set[Path] = set()
    for entry in project.scenes:
        candidate = Path(entry)
        resolved = (candidate if candidate.is_absolute()
                    else base / candidate).resolve()
        if resolved not in seen:
            seen.add(resolved)
            found.append(resolved)
    return found


def _valid_preset_name(name: str) -> str:
    cleaned = name.strip()
    if (not cleaned or cleaned in {".", ".."}
            or "/" in cleaned or "\\" in cleaned
            or any(ord(char) < 32 for char in cleaned)):
        raise ValueError(
            "preset name must be a plain non-empty name without slashes or "
            "control characters")
    return cleaned


def export_preset_to_dict(spec: Any) -> dict[str, Any]:
    """Serialize an ``ExportSpec`` into JSON-compatible project data."""
    payload: dict[str, Any] = {}
    for name in sorted(_PRESET_FIELDS):
        value = getattr(spec, name)
        if name in _PRESET_TUPLE_FIELDS:
            payload[name] = list(value)
        else:
            payload[name] = value
    return payload


def export_preset_from_dict(data: dict[str, Any]) -> Any:
    """Validate project preset data and return an ``ExportSpec``."""
    from .ops.export import ExportSpec

    kwargs: dict[str, Any] = {}
    for name in _PRESET_TUPLE_FIELDS:
        value = data.get(name, [])
        if (not isinstance(value, (list, tuple))
                or not all(isinstance(item, str) for item in value)):
            raise ValueError(f"preset field {name!r} must be a list of strings")
        kwargs[name] = tuple(value)
    for name in _PRESET_BOOL_FIELDS:
        value = data.get(name, name in {"piano", "global_line"})
        if not isinstance(value, bool):
            raise ValueError(f"preset field {name!r} must be true or false")
        kwargs[name] = value
    for name in _PRESET_STR_FIELDS:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"preset field {name!r} must be a string or null")
        kwargs[name] = value
    spec = ExportSpec(**kwargs)
    if not spec.vocal and not spec.instrument:
        raise ValueError(
            "preset needs at least one vocal part or an instrument part")
    unknown = set(data) - _PRESET_FIELDS
    if unknown:
        raise ValueError("unknown preset field(s): " + ", ".join(sorted(unknown)))
    return spec


def save_export_preset(score_path: Path, name: str,
                       spec: Any) -> Path:
    cleaned = _valid_preset_name(name)
    from .ops.export import ExportSpec

    if not isinstance(spec, ExportSpec):
        raise ValueError("export preset must be an ExportSpec")
    if not spec.vocal and not spec.instrument:
        raise ValueError(
            "preset needs at least one vocal part or an instrument part")
    project = load_project(score_path)
    project.export_presets[cleaned] = export_preset_to_dict(spec)
    return save_project(project)


def delete_export_preset(score_path: Path, name: str) -> bool:
    project = load_project(score_path)
    if name not in project.export_presets:
        return False
    del project.export_presets[name]
    save_project(project)
    return True


def export_presets(score_path: Path) -> dict[str, Any]:
    project = load_project(score_path)
    result: dict[str, Any] = {}
    for name, payload in project.export_presets.items():
        result[name] = export_preset_from_dict(dict(payload))
    return result


def export_preset(score_path: Path, name: str) -> Any:
    presets = export_presets(score_path)
    if name not in presets:
        raise ValueError(f"export preset {name!r} was not found")
    return presets[name]
