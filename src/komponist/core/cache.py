"""On-disk cache for probe results.

Probing is the slowest thing Komponist does (seconds per scene), and the same
text is probed again and again: opening a score, every preview, undo/redo.
The cache stores the probe's raw stdout, not pickled objects, so an entry can
never smuggle code or stale Python types into a newer version.

The key covers everything the probe output depends on:

- the probe protocol version (``PROBE_VERSION``) and the probe file's bytes;
- the LilyPond version;
- the score's absolute path (relative includes and staff remapping depend on
  where the text lives) and its text;
- the content of every **other** file LilyPond read for this score (the
  ``KSRC`` records), so editing an ``\\include`` invalidates the entry.

Included files are only known after probing, so an index entry keyed by
(probe, LilyPond, path, text) lists the files and their hashes at probe time;
a lookup re-hashes them and misses when any changed.

Location: ``$KOMPONIST_CACHE_DIR/probe`` or ``$XDG_CACHE_HOME/komponist/probe``
(``~/.cache/komponist/probe``). ``KOMPONIST_NO_CACHE=1`` disables it. Entries
older than 30 days or beyond 2000 files are pruned on write.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .probe import ProbeResult

logger = logging.getLogger(__name__)

MAX_ENTRIES = 2000
MAX_AGE_SECONDS = 30 * 24 * 3600


def cache_dir() -> Path:
    explicit = os.environ.get("KOMPONIST_CACHE_DIR")
    if explicit:
        return Path(explicit).expanduser() / "probe"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "komponist" / "probe"


def enabled() -> bool:
    return os.environ.get("KOMPONIST_NO_CACHE", "") in ("", "0")


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> str | None:
    try:
        return _hash_bytes(path.read_bytes())
    except OSError:
        return None


def _base_key(path: Path, text: str) -> str:
    from .lilypond import LilyPondError, lilypond_version
    from .probe import PROBE_FILE, PROBE_VERSION

    try:
        version = lilypond_version()
    except LilyPondError:
        version = "unknown"
    digest = hashlib.sha256()
    for part in (str(PROBE_VERSION), _hash_file(PROBE_FILE) or "", version,
                 str(path.resolve()), text):
        digest.update(part.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _write_atomic(target: Path, data: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, prefix=".tmp-",
            delete=False) as handle:
        handle.write(data)
        temp_name = handle.name
    try:
        os.replace(temp_name, target)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def load_probe(path: Path, text: str) -> ProbeResult | None:
    """A cached probe result for *text* at *path*, or None."""
    if not enabled():
        return None
    from .probe import ProbeError, _remap_anonymous_staves, parse_probe

    index_file = cache_dir() / f"{_base_key(path, text)}.json"
    try:
        index = json.loads(index_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    for name, expected in index.get("deps", {}).items():
        if _hash_file(Path(name)) != expected:
            logger.debug("probe cache stale: %s changed", name)
            return None
    try:
        stdout = (cache_dir() / f"{index['output']}.out").read_text(encoding="utf-8")
        result = parse_probe(path.resolve(), stdout, index.get("version"))
    except (OSError, KeyError, ProbeError):
        return None
    result = replace(result, stderr=index.get("stderr", ""))
    return _remap_anonymous_staves(result, path.resolve(), text)


def store_probe(path: Path, text: str, result: ProbeResult) -> None:
    """Remember *result* for *text* at *path*. Errors are logged, not raised."""
    if not enabled():
        return
    try:
        main = path.resolve()
        deps: dict[str, str] = {}
        for file in result.files:
            if file == main:
                continue
            digest = _hash_file(file)
            if digest is not None:
                deps[str(file)] = digest
        output_key = _hash_bytes(result.stdout.encode("utf-8"))
        directory = cache_dir()
        output_file = directory / f"{output_key}.out"
        if not output_file.exists():
            _write_atomic(output_file, result.stdout)
        index = {"output": output_key, "deps": deps, "version": result.version,
                 "stderr": result.stderr, "path": str(main)}
        _write_atomic(directory / f"{_base_key(path, text)}.json", json.dumps(index))
        _prune(directory)
    except OSError as exc:
        logger.warning("could not write the probe cache: %s", exc)


def _prune(directory: Path) -> None:
    try:
        entries = sorted(
            (entry for entry in directory.iterdir() if entry.is_file()),
            key=lambda entry: entry.stat().st_mtime,
        )
    except OSError:
        return
    now = time.time()
    excess = max(0, len(entries) - MAX_ENTRIES)
    for index, entry in enumerate(entries):
        try:
            if index < excess or now - entry.stat().st_mtime > MAX_AGE_SECONDS:
                entry.unlink(missing_ok=True)
        except OSError:
            continue


def clear() -> int:
    """Delete every cache entry; return how many files were removed."""
    directory = cache_dir()
    removed = 0
    if directory.is_dir():
        for entry in directory.iterdir():
            if entry.is_file():
                entry.unlink(missing_ok=True)
                removed += 1
    return removed
