from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from komponist.cli import main
from komponist.core.library import check_library, check_scene
from komponist.core.ops.build_parts import build_parts
from komponist.core.ops.export import ExportSpec
from komponist.core.ops.remove_part import plan_remove_part
from komponist.core.probe import probe_text
from komponist.core.project import (
    CastMember,
    assign_role,
    delete_export_preset,
    export_preset,
    export_preset_from_dict,
    export_preset_to_dict,
    export_presets,
    load_project,
    project_scene_paths,
    register_scene,
    remove_role,
    replace_cast,
    save_export_preset,
    unregister_scene,
)
from komponist.core.source import SourceError

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
SHEET = FIXTURES / "sheet.ly"
DELETE = FIXTURES / "delete.ly"


def _copy(tmp_path: Path, fixture: Path) -> Path:
    target = tmp_path / fixture.name
    target.write_text(fixture.read_text(encoding="utf-8"), encoding="utf-8")
    return target


def test_project_scene_library_registration_roundtrip(tmp_path: Path) -> None:
    first = _copy(tmp_path, SHEET)
    second = _copy(tmp_path, DELETE)
    register_scene(first, first)
    register_scene(first, second)
    register_scene(first, second)
    paths = project_scene_paths(first)
    assert paths == [first.resolve(), second.resolve()]
    payload = json.loads(
        (tmp_path / ".komponist" / "project.json").read_text(encoding="utf-8"))
    assert payload["scenes"] == ["sheet.ly", "delete.ly"]
    unregister_scene(first, second)
    assert project_scene_paths(first) == [first.resolve()]
    with pytest.raises(ValueError, match="not registered"):
        unregister_scene(first, second)
    with pytest.raises(FileNotFoundError):
        register_scene(first, tmp_path / "missing.ly")
    with pytest.raises(ValueError, match="\\.ly"):
        register_scene(first, tmp_path)


def test_cast_edit_remove_and_cli_project_commands(
    tmp_path: Path, capsys
) -> None:
    score = _copy(tmp_path, SHEET)
    assign_role(score, "Alpha", "Singer", voice_type="soprano",
                color="#cc8844", notes="lead")
    assert main(["--no-log", "cast", str(score), "--part", "Beta",
                 "--role", "Guard", "--voice-type", "bass"]) == 0
    project = load_project(score)
    assert project.member_for("Beta").role == "Guard"
    assert project.member_for("Beta").voice_type == "bass"
    assert main(["--no-log", "cast", str(score), "--part", "Alpha",
                 "--role", "Captain"]) == 0
    member = load_project(score).member_for("Alpha")
    assert member.role == "Captain"
    assert member.voice_type == "soprano" and member.color == "#cc8844"
    assert main(["--no-log", "cast", str(score), "--remove", "Beta"]) == 0
    assert load_project(score).member_for("Beta") is None
    assert main(["--no-log", "cast", str(score), "--remove", "Beta"]) == 1
    replace_cast(score, [
        CastMember("Hero", "Alpha", "tenor"),
        CastMember("", "Ignored"),
    ])
    assert [m.part for m in load_project(score).cast] == ["Alpha"]
    assert remove_role(score, "Alpha")
    assert not remove_role(score, "Alpha")
    capsys.readouterr()

    assert main(["--no-log", "project", str(score),
                 "--add-scene", str(score), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["scenes"] == [str(score.resolve())]
    assert payload["cast"] == []
    assert main(["--no-log", "project", str(score), "--json"]) == 0
    capsys.readouterr()
    assert main(["--no-log", "project", str(score),
                 "--remove-scene", str(score), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["scenes"] == []


def test_export_presets_validate_roundtrip_and_cli(tmp_path: Path, capsys) -> None:
    score = _copy(tmp_path, SHEET)
    spec = ExportSpec(
        vocal=("Alpha",), piano=False, transpose="d", remove_tags=("draft",))
    data = export_preset_to_dict(spec)
    assert export_preset_from_dict(data) == spec
    save_export_preset(score, "Solo Alpha", spec)
    assert export_preset(score, "Solo Alpha") == spec
    assert list(export_presets(score)) == ["Solo Alpha"]
    with pytest.raises(ValueError, match="slashes"):
        save_export_preset(score, "../bad", spec)
    with pytest.raises(ValueError, match="at least one"):
        save_export_preset(score, "empty", ExportSpec())
    with pytest.raises(ValueError, match="unknown preset field"):
        export_preset_from_dict({**data, "extra": 1})
    with pytest.raises(ValueError, match="list of strings"):
        export_preset_from_dict({**data, "vocal": "Alpha"})
    with pytest.raises(ValueError, match="was not found"):
        export_preset(score, "missing")
    assert delete_export_preset(score, "Solo Alpha")
    assert not delete_export_preset(score, "Solo Alpha")

    assert main(["--no-log", "export-preset", str(score), "--name", "Vocal",
                 "--vocal", "Alpha", "--no-piano", "--transpose", "d"]) == 0
    assert main(["--no-log", "export-preset", str(score), "--list"]) == 0
    assert "Vocal" in capsys.readouterr().out
    assert main(["--no-log", "export-preset", str(score), "--name", "Bad"]) == 1
    capsys.readouterr()
    assert main(["--no-log", "export-preset", str(score), "--list",
                 "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["Vocal"]["vocal"] == ["Alpha"]
    assert listed["Vocal"]["transpose"] == "d"
    assert main(["--no-log", "export-preset", str(score),
                 "--delete", "Vocal"]) == 0
    assert main(["--no-log", "export-preset", str(score),
                 "--delete", "Vocal"]) == 1


def test_cli_check_library_reports_good_and_bad_scenes(
    tmp_path: Path, capsys
) -> None:
    good = _copy(tmp_path, DELETE)
    bad = tmp_path / "bad.ly"
    bad.write_text('\\version "2.26.0"\n\nthis is not lilypond {{{{\n',
                   encoding="utf-8")
    register_scene(good, good)
    register_scene(good, bad)
    results = check_library(good)
    assert [item.path for item in results] == [good.resolve(), bad.resolve()]
    assert results[0].ok and not results[1].ok
    assert results[0].total_bars > 0
    assert not check_scene(bad).ok

    assert main(["--no-log", "check-library", str(good)]) == 1
    output = capsys.readouterr().out
    assert "OK" in output and "FAIL" in output
    assert main(["--no-log", "check-library", str(good), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert [item["ok"] for item in payload] == [True, False]
    unregister_scene(good, bad)
    assert main(["--no-log", "check-library", str(good)]) == 0
    capsys.readouterr()


@pytest.mark.skipif(shutil.which("lilypond") is None,
                    reason="LilyPond is not installed")
def test_remove_part_plan_and_cli_apply(tmp_path: Path, capsys) -> None:
    score = _copy(tmp_path, DELETE)
    text = score.read_text(encoding="utf-8")
    before = probe_text(score, text, timeout=120)
    plan = plan_remove_part(score, "Beta", timeout=120, text=text)
    assert plan.compile.ok
    assert plan.part_name == "Beta"
    assert "betaPart" in plan.removed_variables
    assert "betaVoice" in plan.removed_variables
    assert score.read_text(encoding="utf-8") == text
    assert "\\betaPart" not in plan.updated

    assign_role(score, "Beta", "Ghost")
    assert main(["--no-log", "remove-part", str(score),
                 "--part", "Beta", "--apply"]) == 0
    output = capsys.readouterr().out
    assert "Applied" in output and "Removed cast role" in output
    after = probe_text(score, score.read_text(encoding="utf-8"), timeout=120)
    assert [part.staff for part in after.parts] == ["Alpha"]
    alpha_before = next(p for p in before.parts if p.staff == "Alpha")
    alpha_after = next(p for p in after.parts if p.staff == "Alpha")
    assert [(e.moment, e.duration, e.pitch) for e in alpha_after.notes] == [
        (e.moment, e.duration, e.pitch) for e in alpha_before.notes]
    assert load_project(score).member_for("Beta") is None
    assert list((tmp_path / ".komponist" / "backups").glob("*-delete.ly"))


@pytest.mark.skipif(shutil.which("lilypond") is None,
                    reason="LilyPond is not installed")
def test_remove_part_can_remove_a_definition_from_an_include(tmp_path: Path) -> None:
    main = tmp_path / "main.ly"
    include = tmp_path / "voices.ily"
    include.write_text(
        "alphaVoice = \\relative c'' { \\time 4/4 c1 | d1 | }\n"
        "betaVoice = \\relative c' { \\time 4/4 e1 | f1 | }\n"
        "alphaLyrics = \\lyricmode { one two }\n"
        "betaLyrics = \\lyricmode { three four }\n"
        "alphaPart = << \\new Staff \\with { instrumentName = "
        "\"Alpha\" } { \\alphaVoice } \\addlyrics { \\alphaLyrics } >>\n"
        "betaPart = << \\new Staff \\with { instrumentName = "
        "\"Beta\" } { \\betaVoice } \\addlyrics { \\betaLyrics } >>\n",
        encoding="utf-8")
    main.write_text(
        "\\version \"2.26.0\"\n\\include \"voices.ily\"\n"
        "\\score { << \\alphaPart \\betaPart >> \\layout { } }\n",
        encoding="utf-8")
    main_before = main.read_text(encoding="utf-8")
    plan = plan_remove_part(main, "Beta", timeout=120)
    assert plan.compile.ok
    assert include.resolve() in plan.file_updates
    updated_include = plan.file_updates[include.resolve()]
    for name in ("betaPart", "betaVoice", "betaLyrics"):
        assert name not in updated_include
    assert "alphaPart" in updated_include
    assert main.resolve() in plan.file_updates
    assert "\\betaPart" not in plan.updated
    assert "\\alphaPart" in plan.updated
    assert main.read_text(encoding="utf-8") == main_before


@pytest.mark.skipif(shutil.which("lilypond") is None,
                    reason="LilyPond is not installed")
def test_build_parts_writes_all_or_selected_presets(tmp_path: Path, capsys) -> None:
    score = _copy(tmp_path, SHEET)
    save_export_preset(score, "Solo Alpha",
                       ExportSpec(vocal=("Alpha",), piano=False))
    save_export_preset(score, "Solo Beta",
                       ExportSpec(vocal=("Beta",), piano=False))
    original = score.read_text(encoding="utf-8")
    out = tmp_path / "parts"
    result = build_parts(score, out)
    assert [item.preset for item in result.parts] == ["Solo Alpha", "Solo Beta"]
    assert [path.name for path in sorted(out.glob("*.ly"))] == [
        "Solo-Alpha-sheet.ly", "Solo-Beta-sheet.ly"]
    assert all(item.plan.compile.ok for item in result.parts)
    assert all("\\version" in path.read_text(encoding="utf-8")
               for path in out.glob("*.ly"))
    assert score.read_text(encoding="utf-8") == original

    selected = tmp_path / "selected"
    result = build_parts(score, selected, names=["Solo Beta"])
    assert [item.preset for item in result.parts] == ["Solo Beta"]
    assert [path.name for path in selected.glob("*.ly")] == ["Solo-Beta-sheet.ly"]
    with pytest.raises(SourceError, match="unknown export preset"):
        build_parts(score, tmp_path / "none", names=["Missing"])

    assert main(["--no-log", "build-parts", str(score),
                 "--out", str(tmp_path / "cli-parts"),
                 "--preset", "Solo Alpha"]) == 0
    output = capsys.readouterr().out
    assert "Solo-Alpha-sheet.ly" in output
    assert (tmp_path / "cli-parts" / "Solo-Alpha-sheet.ly").exists()
