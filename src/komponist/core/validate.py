"""Shared validation helpers for edits: compile gate and warning comparison."""
from __future__ import annotations

from pathlib import Path

from .compile import CompileResult, compile_text
from .lilypond import Diagnostic, diagnostics, new_diagnostics
from .probe import ProbeError, ProbeResult, probe_text
from .source import SourceError


def fresh_warnings(original_stderr: str, compiled: CompileResult) -> list[Diagnostic]:
    """Warnings/errors in *compiled* that the original probe did not report."""
    return new_diagnostics(diagnostics(original_stderr), compiled.diagnostics)


def compile_checked(
    path: Path,
    original_text: str,
    updated_text: str,
    *,
    timeout: int = 120,
    baseline_stderr: str | None = None,
    label: str = "the edited score",
) -> CompileResult:
    """Compile *updated_text* and enforce the A6 gate.

    LilyPond must exit 0 **and** must not introduce a warning that the original
    text did not already have. *baseline_stderr* can be supplied from an
    existing probe of the original text; otherwise the original is compiled
    once to establish the warning baseline.
    """
    if baseline_stderr is None:
        baseline = compile_text(path, original_text, timeout=timeout)
        baseline_stderr = baseline.stderr
    compiled = compile_text(path, updated_text, timeout=timeout)
    if not compiled.ok:
        detail = (compiled.stderr or compiled.stdout).strip()
        raise SourceError(f"LilyPond rejected {label}:\n{detail}")
    fresh = fresh_warnings(baseline_stderr, compiled)
    if fresh:
        details = "\n".join(str(item) for item in fresh)
        raise SourceError(
            f"LilyPond reported new warnings after editing {label}:\n{details}")
    return compiled


def reject_new_warnings(
    original_stderr: str,
    compiled: CompileResult,
    *,
    label: str = "the edited score",
) -> None:
    """Raise if an already-compiled result introduced new warnings."""
    fresh = fresh_warnings(original_stderr, compiled)
    if fresh:
        details = "\n".join(str(item) for item in fresh)
        raise SourceError(
            f"LilyPond reported new warnings after editing {label}:\n{details}")


def probe_checked(
    path: Path,
    original_text: str,
    updated_text: str,
    *,
    timeout: int = 120,
    baseline_stderr: str | None = None,
    label: str = "the edited score",
    use_cache: bool = True,
) -> tuple[CompileResult, ProbeResult]:
    """One LilyPond probe pass that also enforces the compile/warning gate.

    The probe already compiles the score, so source-editing operations do not
    need a separate ``compile_text`` run before probing the candidate.
    """
    if baseline_stderr is None:
        baseline = probe_text(path, original_text, timeout=timeout,
                              use_cache=use_cache)
        baseline_stderr = baseline.stderr
    try:
        candidate = probe_text(path, updated_text, timeout=timeout,
                               use_cache=use_cache)
    except ProbeError as exc:
        raise SourceError(f"LilyPond rejected {label}:\n{exc}") from exc
    fresh = fresh_warnings(baseline_stderr, CompileResult(
        True, [], candidate.stdout, candidate.stderr))
    if fresh:
        details = "\n".join(str(item) for item in fresh)
        raise SourceError(
            f"LilyPond reported new warnings after editing {label}:\n{details}")
    compiled = CompileResult(True, [], candidate.stdout, candidate.stderr)
    return compiled, candidate
