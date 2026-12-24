"""Safe unpacking and hashing of uploaded score bundles."""
from __future__ import annotations

import hashlib
import io
import stat
import zipfile
from pathlib import Path, PurePosixPath

from .config import ServerSettings


class BundleError(Exception):
    """The uploaded bundle is invalid or exceeds a limit."""


def normalize_name(raw: str, *, allow_directory: bool = False) -> str:
    if not raw or "\x00" in raw or "\\" in raw:
        raise BundleError("bundle contains an invalid path")
    if raw.startswith("/"):
        raise BundleError("bundle paths must be relative")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts:
        if allow_directory:
            return ""
        raise BundleError("bundle contains an empty path")
    if any(part == ".." for part in parts):
        raise BundleError("bundle paths must not contain '..'")
    if any(part.startswith(".") for part in parts):
        # Dotfiles are not needed for LilyPond projects and keep the extracted
        # tree free of hidden control/state files.
        raise BundleError("bundle paths must not contain hidden files")
    return "/".join(parts)


def normalize_main(raw: str) -> str:
    main = normalize_name(raw)
    if not main.endswith(".ly"):
        raise BundleError("the main entry must be a .ly file")
    return main


def extract_bundle(
    data: bytes,
    main: str,
    dest: Path,
    settings: ServerSettings,
) -> str:
    """Extract a zip bundle under *dest* and return the normalized main path.

    Total uncompressed bytes, entry count, duplicate names, symlinks and
    traversal paths are all rejected. Extraction streams each entry so a zip
    bomb stops at the configured limit.
    """
    main_name = normalize_main(main)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BundleError("upload is not a valid zip bundle") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > settings.max_files:
            raise BundleError(
                f"bundle has too many entries (limit {settings.max_files})"
            )
        seen: set[str] = set()
        total = 0
        for info in infos:
            if info.flag_bits & 0x1:
                raise BundleError("encrypted zip entries are not supported")
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise BundleError("bundle must not contain symlinks")
            is_dir = info.is_dir()
            name = normalize_name(info.filename, allow_directory=is_dir)
            if not name:
                continue
            if name in seen:
                raise BundleError(f"bundle contains duplicate path: {name}")
            seen.add(name)
            target = dest.joinpath(*PurePosixPath(name).parts)
            resolved = target.resolve()
            if resolved != dest.resolve() and dest.resolve() not in resolved.parents:
                raise BundleError("bundle path escapes the project directory")
            if is_dir:
                try:
                    target.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    raise BundleError(f"cannot extract bundle: {exc}") from exc
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as output:
                    while True:
                        chunk = source.read(64 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > settings.max_uncompressed_bytes:
                            raise BundleError(
                                "bundle exceeds the uncompressed size limit"
                            )
                        output.write(chunk)
            except BundleError:
                raise
            except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
                raise BundleError(f"cannot extract bundle: {exc}") from exc
    main_path = dest.joinpath(*PurePosixPath(main_name).parts)
    if not main_path.is_file():
        raise BundleError(f"main file not found in bundle: {main_name}")
    return main_name


def hash_bundle(root: Path) -> str:
    """Content hash of every file in the extracted project, path included."""
    digest = hashlib.sha256()
    files = sorted(
        (path for path in root.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    for path in files:
        relative = path.relative_to(root).as_posix().encode("utf-8")
        content = path.read_bytes()
        digest.update(len(relative).to_bytes(8, "big"))
        digest.update(relative)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()
