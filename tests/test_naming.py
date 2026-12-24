from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD = "kom" + "onist"
TEXT_SUFFIXES = {".py", ".md", ".sh", ".toml", ".ly", ".txt", ".cfg", ".ini"}
SKIP_PARTS = {".git", "__pycache__", ".venv", "venv", "build", "node_modules"}
SCAN_DIRS = ("src", "tests", "prototypes", "docs")
SCAN_FILES = ("README.md", "CHANGELOG.md", "run-qt.sh", "pyproject.toml")


def _text_files():
    for directory in SCAN_DIRS:
        base = ROOT / directory
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if (path.is_file() and path.suffix.lower() in TEXT_SUFFIXES
                    and not any(part in SKIP_PARTS for part in path.parts)):
                yield path
    for name in SCAN_FILES:
        path = ROOT / name
        if path.exists():
            yield path


def test_project_name_is_spelled_komponist() -> None:
    offenders = []
    for path in _text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        if BAD in text.lower():
            offenders.append(str(path.relative_to(ROOT)))
    assert not offenders, (
        "the project name is Komponist; fix the misspelling in: "
        + ", ".join(offenders))
