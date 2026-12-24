"""Run LilyPond as a validation gate."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .lilypond import (
    Diagnostic,
    LilyPondError,
    diagnostics,
    lilypond_binary,
    lilypond_env,
    run_lilypond,
)

__all__ = [
    "CompileError",
    "CompileResult",
    "compile_file",
    "compile_text",
    "lilypond_binary",
    "lilypond_env",
]

logger = logging.getLogger(__name__)


class CompileError(LilyPondError):
    """LilyPond is unavailable or rejected the score."""


@dataclass(frozen=True)
class CompileResult:
    ok: bool
    command: list[str]
    stdout: str
    stderr: str

    @property
    def diagnostics(self) -> list[Diagnostic]:
        return diagnostics(self.stderr)


def compile_text(source_path: Path, text: str, timeout: int = 120) -> CompileResult:
    """Compile a candidate text as if it were saved at *source_path*.

    The text goes to LilyPond on stdin; nothing is written next to the score,
    and relative ``\\include`` files still resolve.
    """
    try:
        run = run_lilypond(source_path, text, args=["-dno-print-pages"],
                           timeout=timeout, label="compile")
    except LilyPondError as exc:
        raise CompileError(str(exc)) from exc
    return CompileResult(run.ok, run.command, run.stdout, run.stderr)


def compile_file(path: Path, timeout: int = 120) -> CompileResult:
    return compile_text(path, path.read_text(encoding="utf-8"), timeout=timeout)
