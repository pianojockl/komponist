"""The single place where Komponist starts LilyPond.

Every probe, compile, and render goes through :func:`run_lilypond`. It

- feeds the score text on **stdin**, so no scratch file is ever written next
  to the user's score (nothing for Frescobaldi, file sync, or git to see, and
  nothing left behind after a crash). LilyPond still resolves ``\\include``
  relative to the score because the score's directory is passed with ``-I``
  and used as the working directory;
- writes all output into a private temporary directory;
- strips server secrets from the environment (:func:`lilypond_env`);
- applies a timeout and logs the exact command line.

In LilyPond's point-and-click links and in event origins, the stdin file is
reported as ``-``; :data:`STDIN_NAME` names it and :func:`origin_path` maps
it back to the real score.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

STDIN_NAME = "-"


class LilyPondError(Exception):
    """LilyPond is unavailable or did not finish."""


@dataclass(frozen=True)
class LilyPondRun:
    returncode: int
    command: list[str]
    stdout: str
    stderr: str
    seconds: float
    # Files produced in the output directory, read before it is deleted:
    # suffix (".pdf", ".midi", …) -> bytes.
    outputs: dict[str, bytes] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def lilypond_env() -> dict[str, str]:
    """Environment for LilyPond subprocesses without server secrets."""
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("KOMPONIST_SERVER_")
    }


def lilypond_binary() -> str:
    binary = os.environ.get("KOMPONIST_LILYPOND") or shutil.which("lilypond")
    if not binary:
        raise LilyPondError("lilypond was not found on PATH")
    return binary


_VERSION_CACHE: dict[str, str] = {}


def lilypond_version() -> str:
    """The installed LilyPond version, e.g. ``2.26.0`` (cached per binary)."""
    binary = lilypond_binary()
    if binary not in _VERSION_CACHE:
        try:
            proc = subprocess.run([binary, "--version"], capture_output=True,
                                  text=True, timeout=30, env=lilypond_env())
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LilyPondError(f"could not run {binary} --version: {exc}") from exc
        match = re.search(r"LilyPond (\d+\.\d+\.\d+)", proc.stdout)
        _VERSION_CACHE[binary] = match.group(1) if match else "unknown"
    return _VERSION_CACHE[binary]


def origin_path(reported: str, score: Path) -> Path | None:
    """Turn a file name from LilyPond output into an absolute path.

    ``-`` (stdin) and an empty name are the main score; relative names are
    relative to the score's directory, which is LilyPond's working directory.
    """
    if reported in ("", STDIN_NAME):
        return score.resolve()
    path = Path(reported)
    if not path.is_absolute():
        path = score.resolve().parent / path
    try:
        return path.resolve()
    except OSError:
        return None


def run_lilypond(
    score: Path,
    text: str,
    *,
    args: list[str] | None = None,
    include_dirs: list[Path] | None = None,
    timeout: int = 120,
    collect: tuple[str, ...] = (),
    label: str = "lilypond",
) -> LilyPondRun:
    """Run LilyPond on *text* as if it were the file *score*.

    *args* are extra LilyPond options (``--pdf``, ``-dno-print-pages`` …).
    *collect* lists output suffixes whose files are returned in
    :attr:`LilyPondRun.outputs`.
    """
    score = score.resolve()
    directory = score.parent
    with tempfile.TemporaryDirectory(prefix="komponist-ly-") as tmp:
        command = [lilypond_binary(), *(args or [])]
        for extra in include_dirs or []:
            command += ["-I", str(extra)]
        command += ["-I", str(directory), "-o", str(Path(tmp) / "score"), STDIN_NAME]
        logger.debug("%s command: %s (stdin = %s)", label, " ".join(command), score)
        started = time.monotonic()
        try:
            proc = subprocess.run(
                command,
                input=text,
                cwd=directory if directory.is_dir() else None,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=lilypond_env(),
            )
        except subprocess.TimeoutExpired as exc:
            logger.error("%s timed out after %ss", label, timeout)
            raise LilyPondError(f"LilyPond timed out after {timeout}s") from exc
        except OSError as exc:
            raise LilyPondError(f"could not start LilyPond: {exc}") from exc
        seconds = time.monotonic() - started
        outputs: dict[str, bytes] = {}
        for suffix in collect:
            produced = Path(tmp) / f"score{suffix}"
            if produced.is_file():
                outputs[suffix] = produced.read_bytes()
    level = logging.INFO if proc.returncode == 0 else logging.ERROR
    logger.log(level, "%s %s in %.2fs", label,
               "ok" if proc.returncode == 0 else "failed", seconds)
    if proc.returncode != 0:
        logger.error("%s stderr: %s", label, (proc.stderr or proc.stdout)[:4000])
    return LilyPondRun(proc.returncode, command, proc.stdout, proc.stderr,
                       seconds, outputs)


# ---------------------------------------------------------------------------
# Warnings

_WARNING = re.compile(
    r"^(?P<file>[^\n:]*):(?P<line>\d+):(?P<column>\d+): "
    r"(?P<kind>warning|error|programming error): (?P<message>.*)$",
    re.MULTILINE,
)
_BARE_WARNING = re.compile(r"^(?P<kind>warning|programming error): (?P<message>.*)$",
                           re.MULTILINE)
_NUMBERS = re.compile(r"\d+(/\d+)?")


@dataclass(frozen=True)
class Diagnostic:
    """One LilyPond warning or error, normalised for comparison."""

    kind: str
    message: str
    file: str = ""
    line: int = 0
    column: int = 0

    @property
    def key(self) -> str:
        """What the warning says, independent of where and of exact numbers.

        Two runs of an edited score place the same warning at shifted lines
        and moments (``bar check failed at: 3/4``), so comparison uses the
        message with numbers removed.
        """
        return f"{self.kind}: {_NUMBERS.sub('#', self.message.strip())}"

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}:{self.column}: " if self.line else ""
        return f"{where}{self.kind}: {self.message}"


def diagnostics(stderr: str) -> list[Diagnostic]:
    """Warnings and errors from LilyPond's stderr."""
    found: list[Diagnostic] = []
    for match in _WARNING.finditer(stderr):
        found.append(Diagnostic(match["kind"], match["message"], match["file"],
                                int(match["line"]), int(match["column"])))
    for match in _BARE_WARNING.finditer(stderr):
        found.append(Diagnostic(match["kind"], match["message"]))
    return found


def new_diagnostics(before: list[Diagnostic], after: list[Diagnostic]) -> list[Diagnostic]:
    """Diagnostics in *after* that *before* did not already have.

    Counted as a multiset by :attr:`Diagnostic.key`: a score that had one
    "bar check failed" warning may still have one, but not two.
    """
    budget: dict[str, int] = {}
    for item in before:
        budget[item.key] = budget.get(item.key, 0) + 1
    fresh: list[Diagnostic] = []
    for item in after:
        if budget.get(item.key, 0) > 0:
            budget[item.key] -= 1
        else:
            fresh.append(item)
    return fresh
