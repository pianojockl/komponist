"""Command-line entry points for Komponist."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.compile import CompileError
from .core.logging import (
    default_log_dir,
    latest_log,
    log_environment,
    setup_logging,
    tail,
)
from .core.model import build_scene, discover_voices, musical_lengths
from .core.ops.rename import DisplayChange, apply_rename, plan_rename
from .core.plan import apply_plan
from .core.probe import ProbeError, run_probe
from .core.source import SourceError


def _parse_mapping(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("expected TARGET=SOURCE")
    target, source = value.split("=", 1)
    target, source = target.strip(), source.strip()
    if not target or not source:
        raise argparse.ArgumentTypeError("expected TARGET=SOURCE with both names")
    return target, source


def _parse_time(value: str) -> tuple[int, int]:
    if "/" not in value:
        raise argparse.ArgumentTypeError("expected N/D, for example 5/8")
    raw_num, raw_den = value.split("/", 1)
    try:
        num, den = int(raw_num), int(raw_den)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected N/D with integers") from exc
    if num <= 0 or den <= 0:
        raise argparse.ArgumentTypeError("time signature must be positive")
    return num, den


def _emit_plan(plan, apply: bool) -> int:
    for warning in getattr(plan, "warnings", []):
        print(f"warning: {warning}", file=sys.stderr)
    diff = getattr(plan, "diff", "")
    if diff:
        print(diff, end="")
    if not apply:
        print("\nPreview only. Re-run with --apply to write the change.")
        return 0
    try:
        if hasattr(plan, "apply"):
            backup = plan.apply(backup=True)
        else:
            backup = apply_plan(plan, backup=True)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if backup:
        print(f"\nApplied. Backup: {backup}")
    else:
        print("\nApplied.")
    return 0


def _parse_rename(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("expected OLD=NEW")
    old, new = value.split("=", 1)
    old, new = old.strip(), new.strip()
    if not old or not new:
        raise argparse.ArgumentTypeError("expected OLD=NEW with both names")
    return old, new


def cmd_rename_part(args: argparse.Namespace) -> int:
    renames = args.rename or []
    display: list[DisplayChange] = []
    if args.old_name or args.new_name:
        if not (args.old_name and args.new_name):
            print("--old-name and --new-name must be used together", file=sys.stderr)
            return 2
        display.append(DisplayChange("instrumentName", args.old_name, args.new_name))
    if args.old_short or args.new_short:
        if not (args.old_short and args.new_short):
            print("--old-short and --new-short must be used together", file=sys.stderr)
            return 2
        display.append(
            DisplayChange("shortInstrumentName", args.old_short, args.new_short)
        )
    if not renames and not display:
        print("nothing to rename; use --rename, --old-name/--new-name, or --old-short/--new-short",
              file=sys.stderr)
        return 2

    try:
        plan = plan_rename(args.score, renames, display)
    except (SourceError, CompileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for warning in plan.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if plan.diff:
        print(plan.diff, end="")
    if not args.apply:
        print("\nPreview only. Re-run with --apply to write the change.")
        return 0

    try:
        backup = apply_rename(plan)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if backup:
        print(f"\nApplied. Backup: {backup}")
    else:
        print("\nApplied.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError:
        print(
            "the server extra is not installed; install with "
            "`pip install 'komponist[server]'`",
            file=sys.stderr,
        )
        return 2
    from dataclasses import replace

    from .server import ConfigError, ServerSettings, create_app

    if args.workers is not None and args.workers <= 0:
        print("error: --workers must be positive", file=sys.stderr)
        return 2
    if args.port is not None and not 1 <= args.port <= 65535:
        print("error: --port is out of range", file=sys.stderr)
        return 2
    try:
        settings = ServerSettings.from_env()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    updates: dict[str, object] = {}
    if args.host is not None:
        updates["host"] = args.host
    if args.port is not None:
        updates["port"] = args.port
    if args.data_dir is not None:
        updates["data_dir"] = args.data_dir
    if args.workers is not None:
        updates["workers"] = args.workers
        updates.setdefault("max_active_jobs", max(args.workers * 2, 4))
    if updates:
        settings = replace(settings, **updates)
    app = create_app(settings)
    print(
        f"komponist server on http://{settings.host}:{settings.port} "
        f"(data: {settings.data_dir}, workers: {settings.workers})"
    )
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    return 0


def cmd_assign(args: argparse.Namespace) -> int:
    from .core.ops.assign import apply_assign, plan_assign_range
    from .core.ops.insert import _find_binding
    from .core.workspace import load_workspace

    try:
        workspace = load_workspace(args.score)
        source = _find_binding(workspace, args.source)
        target = _find_binding(workspace, args.target)
        if source is None:
            raise SourceError(f"source part {args.source!r} was not found")
        if target is None:
            raise SourceError(f"target part {args.target!r} was not found")
        if not source.voice or not target.voice:
            raise SourceError("source or target part has no voice variable")
        plan = plan_assign_range(
            args.score, source.display, target.display,
            source.voice, target.voice, source.lyric, target.lyric,
            args.first, args.last, timeout=120, text=args.score.read_text(encoding="utf-8"),
            target_first_bar=args.to_first, target_last_bar=args.to_last,
        )
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for warning in plan.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if plan.diff:
        print(plan.diff, end="")
    if not args.apply:
        print("\nPreview only. Re-run with --apply to write the change.")
        return 0
    try:
        backup = apply_assign(plan)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"\nApplied. Backup: {backup}" if backup else "\nApplied.")
    return 0


def cmd_insert_bars(args: argparse.Namespace) -> int:
    from .core.ops.insert import plan_insert_bars

    numerator, denominator = args.time if args.time else (None, None)
    try:
        plan = plan_insert_bars(
            args.score, args.after, count=args.count,
            numerator=numerator, denominator=denominator, timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return _emit_plan(plan, args.apply)


def cmd_delete_bars(args: argparse.Namespace) -> int:
    from .core.ops.delete import plan_delete_bars

    try:
        plan = plan_delete_bars(
            args.score, args.first, args.last, timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return _emit_plan(plan, args.apply)


def cmd_duplicate_bars(args: argparse.Namespace) -> int:
    from .core.ops.duplicate import plan_duplicate_bars

    try:
        plan = plan_duplicate_bars(
            args.score, args.from_first, args.from_last, args.after,
            timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return _emit_plan(plan, args.apply)


def cmd_add_part(args: argparse.Namespace) -> int:
    from .core.ops.add_part import plan_add_part
    from .core.project import assign_role

    try:
        plan = plan_add_part(
            args.score, args.name, short_name=args.short, clef=args.clef,
            voice_type=args.voice_type, after_part=args.after,
            with_lyrics=args.lyrics, role=args.role or "", timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    result = _emit_plan(plan, args.apply)
    if result == 0 and args.apply and args.role:
        try:
            assign_role(
                args.score, plan.display_name, args.role,
                voice_type=plan.voice_type)
            print(f"Recorded cast role {args.role!r} for {plan.display_name}.")
        except OSError as exc:
            print(f"error: could not save project cast: {exc}", file=sys.stderr)
            return 1
    return result


def cmd_change_meter(args: argparse.Namespace) -> int:
    from .core.ops.meter import plan_change_meter

    numerator, denominator = args.time
    try:
        plan = plan_change_meter(
            args.score, args.first, args.last, numerator, denominator,
            timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return _emit_plan(plan, args.apply)


def cmd_insert_scene(args: argparse.Namespace) -> int:
    from .core.ops.insert import plan_insert_scene

    try:
        plan = plan_insert_scene(
            args.target, args.after, args.source,
            args.source_first, args.source_last,
            mapping=dict(args.map) if args.map else None, timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return _emit_plan(plan, args.apply)


def _spec_from_args(args: argparse.Namespace):
    from .core.ops.export import ExportSpec

    return ExportSpec(
        vocal=tuple(args.vocal or ()),
        cue=tuple(args.cue or ()),
        piano=not args.no_piano,
        global_line=not args.no_global_line,
        instrument=args.instrument,
        extra_staves=tuple(args.extra or ()),
        vocal_reduction=tuple(args.vocal_reduction or ()),
        chords=args.chords,
        transpose=args.transpose,
        keep_tags=tuple(args.keep_tag or ()),
        remove_tags=tuple(args.remove_tag or ()),
    )


def cmd_export(args: argparse.Namespace) -> int:
    from .core.ops.export import plan_export

    spec = _spec_from_args(args)
    try:
        plan = plan_export(args.score, spec, timeout=120)
    except (SourceError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for warning in plan.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if args.output:
        try:
            args.output.write_text(plan.text, encoding="utf-8")
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {args.output}")
    else:
        print(plan.text, end="")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    try:
        result = run_probe(args.score)
    except ProbeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        import json

        payload = {
            "source": str(result.source),
            "total_bars": result.total_bars,
            "bars": [
                {"number": b.number, "moment": str(b.moment),
                 "meter": f"{b.numerator}/{b.denominator}", "staff": b.staff}
                for b in result.bars
            ],
            "marks": [
                {"label": m.label, "moment": str(m.moment), "line": m.line}
                for m in result.marks
            ],
            "parts": [
                {
                    "staff": p.staff,
                    "events": len(p.events),
                    "notes": len(p.notes),
                    "end": str(max((e.moment + (e.duration or 0) for e in p.events),
                                   default=0)),
                }
                for p in result.parts
            ],
            "lyrics": len(result.lyrics),
            "lengths": {k: str(v) for k, v in result.lengths.items()},
        }
        print(json.dumps(payload, indent=2))
        return 0

    print(f"bars: {result.total_bars}")
    print("parts:")
    for part in result.parts:
        print(f"  {part.staff:20} {len(part.events):5} events  {len(part.notes):5} notes")
    if result.marks:
        print("marks: " + ", ".join(f"{m.label}@{m.moment}" for m in result.marks))
    print(f"lyrics: {len(result.lyrics)}")
    for name, length in sorted(result.lengths.items()):
        if length > 0 and name.endswith(("Voice", "Part")):
            print(f"  {name:20} {length}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    try:
        result = run_probe(args.score)
    except ProbeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    scene = build_scene(
        result, voices=discover_voices(args.score.read_text(encoding="utf-8")) or None)
    print(f"{scene.source}")
    print(f"bars: {scene.total_bars}  end: {scene.end}")
    for part in scene.parts:
        print(f"  {part.staff:20} {len(part.notes):5} notes  end {part.end}")
    musical = musical_lengths(result)
    for name, length in sorted(musical.items()):
        print(f"  {name:20} {length}")
    if scene.issues:
        print("issues:")
        for issue in scene.issues:
            print(f"  {issue.severity:7} {issue.code}: {issue.message}")
    else:
        print("issues: none")
    if not scene.bars or scene.has_errors:
        return 1
    if args.strict and scene.issues:
        return 1
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    log_dir = (args.log_dir or default_log_dir()).expanduser()
    if args.list:
        files = sorted(
            log_dir.glob("komponist-*.log"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        if not files:
            print(f"no logs in {log_dir}")
            return 1
        for path in files:
            size = path.stat().st_size
            print(f"{path}  {size:>9,} bytes")
        return 0

    path = latest_log(log_dir)
    if path is None:
        print(f"no logs in {log_dir}")
        return 1
    print(f"# {path}\n")
    print(tail(path, args.lines), end="")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    from .core.workspace import load_workspace

    try:
        workspace = load_workspace(args.score)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    definition_rows = [
        {
            "name": name,
            "file": unit.path.name,
            "line": unit.source.line_of(start),
        }
        for name, (unit, start, end) in sorted(workspace.definitions.items())
    ]
    payload = {
        "source": str(args.score),
        "files": [unit.path.name for unit in workspace.units],
        "definitions": definition_rows,
        "notes": workspace.notes,
        "warnings": workspace.warnings,
    }
    if args.json:
        import json

        print(json.dumps(payload, indent=2))
    else:
        print(f"{args.score}: {len(workspace.units)} file(s), "
              f"{len(workspace.definitions)} definition(s)")
        for unit in workspace.units:
            role = "main" if unit is workspace.main else "include"
            print(f"  {role:8} {unit.path}")
        for row in definition_rows:
            print(f"  define   {row['name']:16} {row['file']}:{row['line']}")
        for note in workspace.notes:
            print(f"  note: {note}")
        for warning in workspace.warnings:
            print(f"  warning: {warning}")
    return 1 if workspace.warnings else 0


def cmd_remove_part(args: argparse.Namespace) -> int:
    from .core.ops.remove_part import plan_remove_part
    from .core.project import remove_role

    try:
        plan = plan_remove_part(
            args.score, args.part, timeout=120)
    except SourceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    result = _emit_plan(plan, args.apply)
    if result == 0 and args.apply:
        try:
            if remove_role(args.score, plan.part_name):
                print(f"Removed cast role for {plan.part_name}.")
        except OSError as exc:
            print(f"error: could not update project cast: {exc}", file=sys.stderr)
            return 1
    return result


def cmd_project(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from .core.project import (
        export_preset_to_dict,
        export_presets,
        load_project,
        project_scene_paths,
        register_scene,
        save_project,
        unregister_scene,
    )

    anchor = args.path.expanduser()
    try:
        changed = False
        for scene in args.add_scene or []:
            register_scene(anchor, scene)
            changed = True
        for scene in args.remove_scene or []:
            unregister_scene(anchor, scene)
            changed = True
        project = load_project(anchor)
        if changed and not project.scenes:
            save_project(project)
        scenes = project_scene_paths(anchor)
        presets = export_presets(anchor) if project.export_presets else {}
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        import json

        print(json.dumps({
            "directory": str(project.directory),
            "scenes": [str(path) for path in scenes],
            "cast": [asdict(member) for member in project.cast],
            "export_presets": {
                name: export_preset_to_dict(spec)
                for name, spec in presets.items()
            },
        }, indent=2))
        return 0
    print(f"project: {project.directory}")
    print("scenes:")
    if scenes:
        for path in scenes:
            print(f"  {path}")
    else:
        print("  (none)")
    print("cast:")
    if project.cast:
        for member in sorted(project.cast, key=lambda item: item.part):
            details = []
            if member.voice_type:
                details.append(member.voice_type)
            if member.color:
                details.append(member.color)
            if member.notes:
                details.append(member.notes)
            suffix = (" (" + ", ".join(details) + ")") if details else ""
            print(f"  {member.part:20} {member.role}{suffix}")
    else:
        print("  (none)")
    print("export presets:")
    if presets:
        for name, spec in presets.items():
            print(f"  {name:24} {spec.label}")
    else:
        print("  (none)")
    return 0


def cmd_cast(args: argparse.Namespace) -> int:
    from dataclasses import asdict

    from .core.project import load_project, save_project

    try:
        project = load_project(args.score)
        changed = False
        for part in args.remove or []:
            if not project.remove_role(part):
                print(f"error: cast has no role for part {part!r}", file=sys.stderr)
                return 1
            changed = True
        if args.part is not None:
            part = args.part.strip()
            if not part:
                print("error: --part must not be empty", file=sys.stderr)
                return 2
            existing = project.member_for(part)
            role = (args.role if args.role is not None
                    else existing.role if existing else "")
            if not role:
                print("error: --role is required for a new cast member",
                      file=sys.stderr)
                return 2
            project.assign_role(
                part, role,
                voice_type=(args.voice_type if args.voice_type is not None
                            else existing.voice_type if existing else ""),
                color=(args.color if args.color is not None
                       else existing.color if existing else ""),
                notes=(args.notes if args.notes is not None
                       else existing.notes if existing else ""))
            changed = True
        elif any(value is not None for value in
                 (args.role, args.voice_type, args.color, args.notes)):
            print("error: --role/--voice-type/--color/--notes need --part",
                  file=sys.stderr)
            return 2
        if changed:
            save_project(project)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        import json

        print(json.dumps([asdict(member) for member in project.cast],
                         indent=2))
        return 0
    if project.cast:
        for member in sorted(project.cast, key=lambda item: item.part):
            details = []
            if member.voice_type:
                details.append(member.voice_type)
            if member.color:
                details.append(member.color)
            if member.notes:
                details.append(member.notes)
            suffix = (" (" + ", ".join(details) + ")") if details else ""
            print(f"{member.part:20} {member.role}{suffix}")
    else:
        print("cast: (none)")
    return 0


def cmd_export_preset(args: argparse.Namespace) -> int:
    from .core.project import (
        delete_export_preset,
        export_presets,
        save_export_preset,
    )

    if args.list:
        try:
            presets = export_presets(args.score)
        except (OSError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if args.json:
            import json

            from .core.project import export_preset_to_dict

            print(json.dumps({
                name: export_preset_to_dict(spec)
                for name, spec in presets.items()
            }, indent=2))
        elif presets:
            for name, spec in presets.items():
                print(f"{name:24} {spec.label}")
        else:
            print("export presets: (none)")
        return 0
    if args.delete:
        try:
            removed = delete_export_preset(args.score, args.delete)
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not removed:
            print(f"error: export preset {args.delete!r} was not found",
                  file=sys.stderr)
            return 1
        print(f"Deleted export preset {args.delete!r}.")
        return 0
    if not args.name:
        print("error: use --name NAME to save, --delete NAME, or --list",
              file=sys.stderr)
        return 2
    try:
        spec = _spec_from_args(args)
        save_export_preset(args.score, args.name, spec)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Saved export preset {args.name.strip()!r} ({spec.label}).")
    return 0


def cmd_build_parts(args: argparse.Namespace) -> int:
    from .core.ops.build_parts import build_parts

    try:
        result = build_parts(
            args.score, args.out, names=args.presets, timeout=120)
    except (SourceError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for warning in result.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for built in result.parts:
        print(f"wrote {built.path} ({built.preset})")
    return 0


def cmd_check_library(args: argparse.Namespace) -> int:
    from .core.library import check_library

    try:
        results = check_library(args.path, strict=args.strict)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not results:
        print("error: no scenes are registered in this project",
              file=sys.stderr)
        return 1
    if args.json:
        import json

        print(json.dumps([
            {
                "path": str(item.path),
                "ok": item.ok,
                "bars": item.total_bars,
                "notes": item.notes,
                "issues": [
                    {
                        "code": issue.code,
                        "severity": issue.severity,
                        "message": issue.message,
                        "part": issue.part,
                        "bar": issue.bar,
                    }
                    for issue in item.issues
                ],
                "error": item.error,
                "warnings": item.warnings,
            }
            for item in results
        ], indent=2))
    else:
        for item in results:
            if item.error:
                print(f"FAIL {item.path}: {item.error}")
            else:
                state = "OK  " if item.ok else "FAIL"
                print(f"{state} {item.path}: {item.total_bars} bar(s), "
                      f"{item.notes} note(s), {len(item.issues)} issue(s)")
            for issue in item.issues:
                print(f"  {issue.severity}: {issue.code}: {issue.message}")
            for warning in item.warnings:
                print(f"  warning: {warning}")
    return 0 if all(item.ok for item in results) else 1


def _add_export_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--instrument", help="primary instrumental part display name")
    parser.add_argument("--vocal", action="append", help="singer/voice to merge")
    parser.add_argument("--cue", action="append", help="cue singer/part")
    parser.add_argument("--no-piano", action="store_true")
    parser.add_argument("--no-global-line", action="store_true")
    parser.add_argument("--extra", action="append",
                        help="additional full staff/part")
    parser.add_argument("--vocal-reduction", action="append",
                        help="singer for a condensed staff on a sheet")
    parser.add_argument("--chords", action="store_true",
                        help="include chord symbols from a chordmode definition")
    parser.add_argument("--transpose", metavar="PITCH",
                        help="transpose the generated sheet (e.g. d, bes, fis)")
    parser.add_argument("--keep-tag", action="append",
                        help="keep only LilyPond \\tag music with this tag (repeatable)")
    parser.add_argument("--remove-tag", action="append",
                        help="remove LilyPond \\tag music with this tag (repeatable)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="komponist")
    parser.add_argument(
        "--log-dir",
        type=Path,
        help="write debug logs here (default: ~/.local/state/komponist/logs)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="mirror debug logs to stderr",
    )
    parser.add_argument(
        "--no-log",
        action="store_true",
        help="do not write a debug log for this run",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    rename = sub.add_parser(
        "rename-part",
        help="rename LilyPond identifiers and/or staff display names",
    )
    rename.add_argument("score", type=Path)
    rename.add_argument(
        "--rename",
        action="append",
        type=_parse_rename,
        metavar="OLD=NEW",
        help="rename an identifier (repeatable, e.g. oldVoice=newVoice)",
    )
    rename.add_argument("--old-name", help="current instrumentName string")
    rename.add_argument("--new-name", help="new instrumentName string")
    rename.add_argument("--old-short", help="current shortInstrumentName string")
    rename.add_argument("--new-short", help="new shortInstrumentName string")
    rename.add_argument(
        "--apply",
        action="store_true",
        help="write the change after a successful compile (default: preview only)",
    )
    rename.set_defaults(func=cmd_rename_part)

    assign = sub.add_parser(
        "assign",
        help="move a bar range from one voice/part to another (or elsewhere)",
    )
    assign.add_argument("score", type=Path)
    assign.add_argument("--from", dest="source", required=True,
                        help="source part display name")
    assign.add_argument("--to", dest="target", required=True,
                        help="target part display name")
    assign.add_argument("--first", type=int, required=True, help="first source bar")
    assign.add_argument("--last", type=int, required=True, help="last source bar")
    assign.add_argument("--to-first", type=int, help="first target bar (default: same bars)")
    assign.add_argument("--to-last", type=int, help="last target bar")
    assign.add_argument("--apply", action="store_true")
    assign.set_defaults(func=cmd_assign)

    insert_bars = sub.add_parser(
        "insert-bars", help="insert empty bars (optionally in another meter)",
    )
    insert_bars.add_argument("score", type=Path)
    insert_bars.add_argument("--after", type=int, required=True,
                             help="insert after this bar number")
    insert_bars.add_argument("--count", type=int, default=1)
    insert_bars.add_argument("--time", type=_parse_time, help="new meter N/D")
    insert_bars.add_argument("--apply", action="store_true")
    insert_bars.set_defaults(func=cmd_insert_bars)

    delete_bars = sub.add_parser(
        "delete-bars", help="delete a complete bar range from every voice",
    )
    delete_bars.add_argument("score", type=Path)
    delete_bars.add_argument("--first", type=int, required=True,
                             help="first bar to delete")
    delete_bars.add_argument("--last", type=int, required=True,
                             help="last bar to delete")
    delete_bars.add_argument("--apply", action="store_true")
    delete_bars.set_defaults(func=cmd_delete_bars)

    duplicate_bars = sub.add_parser(
        "duplicate-bars", help="copy a complete bar range within a score",
    )
    duplicate_bars.add_argument("score", type=Path)
    duplicate_bars.add_argument("--from-first", type=int, required=True,
                                help="first bar of the copied range")
    duplicate_bars.add_argument("--from-last", type=int, required=True,
                                help="last bar of the copied range")
    duplicate_bars.add_argument("--after", type=int, required=True,
                                help="insert the copy after this bar")
    duplicate_bars.add_argument("--apply", action="store_true")
    duplicate_bars.set_defaults(func=cmd_duplicate_bars)

    add_part = sub.add_parser(
        "add-part", help="add a new empty staff with the scene's meter map",
    )
    add_part.add_argument("score", type=Path)
    add_part.add_argument("--name", required=True, help="instrument/part display name")
    add_part.add_argument("--short", help="short instrument name")
    add_part.add_argument("--clef", help="clef name (treble, bass, alto, ...)")
    add_part.add_argument("--voice-type", help="optional voice/role type")
    add_part.add_argument("--after", help="insert after this part display name")
    add_part.add_argument("--lyrics", action="store_true",
                          help="create an empty lyric-mode block for the part")
    add_part.add_argument("--role", help="cast/role to record in project sidecar")
    add_part.add_argument("--apply", action="store_true")
    add_part.set_defaults(func=cmd_add_part)

    change_meter = sub.add_parser(
        "change-meter", help="change the meter of existing bars (same bar length)",
    )
    change_meter.add_argument("score", type=Path)
    change_meter.add_argument("--first", type=int, required=True)
    change_meter.add_argument("--last", type=int, required=True)
    change_meter.add_argument("--time", type=_parse_time, required=True,
                              help="new meter N/D (same bar length as old)")
    change_meter.add_argument("--apply", action="store_true")
    change_meter.set_defaults(func=cmd_change_meter)

    insert_scene = sub.add_parser(
        "insert-scene", help="copy bars from another score into a target",
    )
    insert_scene.add_argument("target", type=Path)
    insert_scene.add_argument("--after", type=int, required=True)
    insert_scene.add_argument("--source", type=Path, required=True)
    insert_scene.add_argument("--source-first", type=int, required=True)
    insert_scene.add_argument("--source-last", type=int)
    insert_scene.add_argument("--map", action="append", type=_parse_mapping,
                              metavar="TARGET=SOURCE")
    insert_scene.add_argument("--apply", action="store_true")
    insert_scene.set_defaults(func=cmd_insert_scene)

    export = sub.add_parser(
        "export", help="build a standalone part or combination sheet",
    )
    export.add_argument("score", type=Path)
    _add_export_arguments(export)
    export.add_argument("--output", type=Path, help="write the .ly here")
    export.set_defaults(func=cmd_export)

    preset = sub.add_parser(
        "export-preset", help="save, list or delete named export presets",
    )
    preset.add_argument("score", type=Path)
    _add_export_arguments(preset)
    preset.add_argument("--name", help="save the current export options as NAME")
    preset.add_argument("--delete", metavar="NAME", help="delete a saved preset")
    preset.add_argument("--list", action="store_true", help="list saved presets")
    preset.add_argument("--json", action="store_true")
    preset.set_defaults(func=cmd_export_preset)

    build_parts = sub.add_parser(
        "build-parts",
        help="generate standalone sheets for saved export presets",
    )
    build_parts.add_argument("score", type=Path)
    build_parts.add_argument("--out", type=Path, required=True,
                             help="directory for the generated .ly parts")
    build_parts.add_argument("--preset", action="append", dest="presets",
                             metavar="NAME", help="build only this preset")
    build_parts.set_defaults(func=cmd_build_parts)

    project = sub.add_parser(
        "project", help="show or update scenes, cast and presets in the sidecar")
    project.add_argument("path", type=Path,
                         help="project score or directory")
    project.add_argument("--add-scene", action="append", type=Path,
                         metavar="SCORE", help="register a .ly scene")
    project.add_argument("--remove-scene", action="append", type=Path,
                         metavar="SCORE", help="unregister a .ly scene")
    project.add_argument("--json", action="store_true")
    project.set_defaults(func=cmd_project)

    cast = sub.add_parser("cast", help="show or edit cast/role metadata")
    cast.add_argument("score", type=Path)
    cast.add_argument("--part", help="part display name to assign/update")
    cast.add_argument("--role", help="cast role or character name")
    cast.add_argument("--voice-type", help="voice/instrument type")
    cast.add_argument("--color", help="optional cast colour")
    cast.add_argument("--notes", help="optional cast notes")
    cast.add_argument("--remove", action="append", metavar="PART",
                      help="remove a part's cast role (repeatable)")
    cast.add_argument("--json", action="store_true")
    cast.set_defaults(func=cmd_cast)

    check_library = sub.add_parser(
        "check-library", help="probe and check every registered scene")
    check_library.add_argument("path", type=Path,
                               help="project score or directory")
    check_library.add_argument("--strict", action="store_true",
                               help="treat structural warnings as failure")
    check_library.add_argument("--json", action="store_true")
    check_library.set_defaults(func=cmd_check_library)

    remove_part = sub.add_parser(
        "remove-part", help="remove a named part and its unused definitions",
    )
    remove_part.add_argument("score", type=Path)
    remove_part.add_argument("--part", required=True,
                             help="part display name to remove")
    remove_part.add_argument("--apply", action="store_true")
    remove_part.set_defaults(func=cmd_remove_part)

    probe = sub.add_parser("probe", help="print the LilyPond bar/event/lyric model")
    probe.add_argument("score", type=Path)
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(func=cmd_probe)

    check = sub.add_parser("check", help="probe a score and report structural issues")
    check.add_argument("score", type=Path)
    check.add_argument("--strict", action="store_true",
                       help="treat ragged endings and other warnings as failure")
    check.set_defaults(func=cmd_check)

    audit = sub.add_parser(
        "audit",
        help="list includes, definitions, and constructs the tools do not model",
    )
    audit.add_argument("score", type=Path)
    audit.add_argument("--json", action="store_true")
    audit.set_defaults(func=cmd_audit)

    serve = sub.add_parser(
        "serve",
        help="run the self-hosted authenticated render server",
    )
    serve.add_argument("--host", help="bind address (env KOMPONIST_SERVER_HOST)")
    serve.add_argument("--port", type=int, help="listen port (env KOMPONIST_SERVER_PORT)")
    serve.add_argument(
        "--data-dir",
        type=Path,
        help="cache/temp directory (env KOMPONIST_SERVER_DATA)",
    )
    serve.add_argument(
        "--workers",
        type=int,
        help="concurrent LilyPond jobs (env KOMPONIST_SERVER_WORKERS)",
    )
    serve.set_defaults(func=cmd_serve)

    logs = sub.add_parser("logs", help="show the newest debug log (or list all)")
    logs.add_argument(
        "--log-dir",
        type=Path,
        default=argparse.SUPPRESS,
        help="read logs from this directory",
    )
    logs.add_argument("--list", action="store_true", help="list log files instead")
    logs.add_argument("--lines", type=int, default=120, help="tail this many lines")
    logs.set_defaults(func=cmd_logs)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    # Inspecting logs must not create another log file.
    if args.command != "logs" and not args.no_log:
        setup_logging(log_dir=args.log_dir, console=args.verbose, debug=args.verbose)
        log_environment(["komponist", *argv])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
