"""Render a score to PDF with LilyPond, with a content-hash cache."""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from .lilypond import LilyPondError, lilypond_version, run_lilypond

logger = logging.getLogger(__name__)


class RenderError(Exception):
    """LilyPond could not render the score."""


def content_hash(score: Path) -> str:
    return hashlib.sha256(score.read_bytes()).hexdigest()[:16]


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _render_key(path: Path, text: str) -> str:
    # The PDF depends on the LilyPond version, the main text, and the content
    # of every included file. Include paths are relative to the score folder
    # (not the absolute folder), so copying/extracting the same project to a
    # different temporary directory still hits the cache.
    try:
        version = lilypond_version()
    except LilyPondError:
        version = "unknown"
    digest = hashlib.sha256()
    digest.update(version.encode("utf-8"))
    digest.update(b"\0")
    digest.update(text.encode("utf-8"))
    digest.update(b"\0")
    try:
        from .workspace import load_workspace

        workspace = load_workspace(path, text)
        base = path.resolve().parent
        for unit in workspace.units:
            try:
                label = str(unit.path.resolve().relative_to(base))
            except ValueError:
                label = unit.path.name
            digest.update(label.encode("utf-8"))
            digest.update(b"\0")
            digest.update(unit.text.encode("utf-8"))
            digest.update(b"\0")
    except Exception:  # noqa: BLE001 - cache key must still work on odd inputs
        digest.update(str(path.resolve()).encode("utf-8"))
    return digest.hexdigest()[:16]


def render_pdf(
    score: Path,
    output_dir: Path | None = None,
    timeout: int = 180,
) -> Path:
    score = score.resolve()
    return render_text(score, score.read_text(encoding="utf-8"),
                       output_dir=output_dir, timeout=timeout)


def render_text(
    path: Path,
    text: str,
    output_dir: Path | None = None,
    timeout: int = 180,
) -> Path:
    """Render unsaved *text* as if it were saved at *path*.

    The text is piped to LilyPond, so relative ``\\include`` files resolve
    and nothing is written next to *path*. The PDF cache is keyed by the
    text, the score path, and the LilyPond version.

    Point-and-click links in the PDF name the main file ``-``; resolve them
    with :func:`komponist.core.lilypond.origin_path`.
    """
    path = path.resolve()
    output_dir = (output_dir or Path.cwd() / "build" / "render").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"{path.stem}-{_render_key(path, text)}.pdf"
    if target.exists():
        logger.info("render cache hit: %s", target)
        return target
    logger.info("render start: %s -> %s", path, target)
    try:
        run = run_lilypond(path, text, args=["--pdf"], timeout=timeout,
                           collect=(".pdf",), label="render")
    except LilyPondError as exc:
        raise RenderError(f"LilyPond render failed: {exc}") from exc
    if not run.ok:
        detail = (run.stderr or run.stdout).strip()
        logger.error("render failed: %s", detail[:4000])
        raise RenderError("LilyPond could not render the score:\n" + detail)
    pdf = run.outputs.get(".pdf")
    if pdf is None:
        raise RenderError("LilyPond produced no PDF")
    staging = target.with_name(f".{target.name}.tmp")
    staging.write_bytes(pdf)
    os.replace(staging, target)
    logger.info("render done in %.2fs: %s", run.seconds, target)
    return target
