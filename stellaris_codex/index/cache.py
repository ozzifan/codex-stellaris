"""Incremental per-layer disk manifest cache."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from stellaris_codex.formats.clausewitz import extract_clausewitz_objects
from stellaris_codex.formats.localisation import is_english_localisation_text, parse_localisation_yml
from stellaris_codex.index.rules import english_localisation_rule
from stellaris_codex.model.types import FileEntry, ObjectDef

# Bump CACHE_VERSION whenever parser output, warning collection, or object hashing changes.
CACHE_VERSION = 10

_CLAUSEWITZ_ROOTS = (
    "common/",
    "events/",
    "missions/",
    "situation_log/",
    "prescripted_countries/",
    "interface/resource_groups/",
)
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class LayerManifest:
    layer_key: str
    source_kind: str  # "dir" or "zip"
    cache_version: int = CACHE_VERSION
    archive_size: int | None = None
    archive_mtime_ns: int | None = None
    files: dict[str, FileEntry] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "cache_version": self.cache_version,
            "layer_key": self.layer_key,
            "source_kind": self.source_kind,
            "archive_size": self.archive_size,
            "archive_mtime_ns": self.archive_mtime_ns,
            "files": {
                relpath: {
                    "relpath": fe.relpath,
                    "display_path": fe.display_path,
                    "size": fe.size,
                    "mtime_ns": fe.mtime_ns,
                    "sha256": fe.sha256,
                    "warnings": list(fe.warnings),
                    "objects": [
                        {
                            "object_id": o.object_id,
                            "kind": o.kind,
                            "start_line": o.start_line,
                            "end_line": o.end_line,
                            "normalized_hash": o.normalized_hash,
                        }
                        for o in fe.objects
                    ],
                }
                for relpath, fe in self.files.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> LayerManifest:
        files: dict[str, FileEntry] = {}
        for relpath, item in data.get("files", {}).items():
            objs = tuple(
                ObjectDef(
                    object_id=o["object_id"],
                    kind=o["kind"],
                    start_line=int(o["start_line"]),
                    end_line=int(o["end_line"]),
                    normalized_hash=o["normalized_hash"],
                )
                for o in item.get("objects", [])
            )
            files[relpath] = FileEntry(
                relpath=item["relpath"],
                display_path=item["display_path"],
                size=int(item["size"]),
                mtime_ns=int(item["mtime_ns"]),
                sha256=item["sha256"],
                objects=objs,
                warnings=tuple(str(w) for w in item.get("warnings", ())),
            )
        return cls(
            layer_key=data["layer_key"],
            source_kind=data["source_kind"],
            cache_version=int(data["cache_version"]),
            archive_size=data.get("archive_size"),
            archive_mtime_ns=data.get("archive_mtime_ns"),
            files=files,
        )


def default_cache_dir(data_root: Path) -> Path:
    """Return the manifest cache folder inside a data folder."""
    return data_root / ".stellariscodex_cache"


def layer_cache_key(registry_id: str, frozen_ref: str | None) -> str:
    """Return the cache key for a mod layer, distinguishing frozen snapshots from live mods."""
    if frozen_ref is None:
        return registry_id
    return f"{registry_id}@frozen:{frozen_ref}"


def _long_path(path: Path | str) -> str:
    """Convert an absolute path to Windows ``\\\\?\\`` extended-length form for filesystem I/O."""
    raw = os.fspath(path)
    if sys.platform != "win32" or raw.startswith("\\\\?\\"):
        return raw
    abs_str = os.path.abspath(raw)
    if abs_str.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_str[2:]
    return "\\\\?\\" + abs_str


def _walk_dir_files(root_path: Path) -> list[tuple[str, str]]:
    """Return sorted ``(display_path_posix, fs_path)`` pairs, handling Windows long paths."""
    root_lp = _long_path(root_path)
    results: list[tuple[str, str]] = []

    def _walk(dir_lp: str, rel_prefix: str) -> None:
        with os.scandir(dir_lp) as it:
            for entry in it:
                rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                try:
                    if entry.is_dir(follow_symlinks=False):
                        _walk(entry.path, rel)
                    elif entry.is_file(follow_symlinks=True):
                        results.append((rel, entry.path))
                except OSError:
                    continue

    _walk(root_lp, "")
    results.sort(key=lambda item: item[0])
    return results


def cache_filename(layer_key: str) -> str:
    """Return the cache file name for a layer key."""
    cleaned = _SAFE_KEY_RE.sub("_", layer_key).strip("._") or "layer"
    digest = hashlib.sha256(layer_key.encode("utf-8")).hexdigest()[:12]
    return f"{cleaned}_{digest}.json"


def load_cached_manifest(cache_file: Path, layer_key: str) -> LayerManifest | None:
    """Return the cached manifest, or None when it is missing, damaged, outdated or for another layer."""
    if not cache_file.is_file():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if int(data.get("cache_version", -1)) != CACHE_VERSION:
            return None
        if data.get("layer_key") != layer_key:
            return None
        return LayerManifest.from_dict(data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def save_manifest(cache_file: Path, manifest: LayerManifest) -> None:
    """Write a manifest atomically, creating the cache folder when needed."""
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_file.with_name(f"{cache_file.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp_path.write_text(json.dumps(manifest.to_dict(), separators=(",", ":")), encoding="utf-8")
        os.replace(tmp_path, cache_file)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


# Stellaris Advisor still imports the old private names; remove these when it uses the public ones.
_safe_cache_filename = cache_filename
_load_cached_manifest = load_cached_manifest
_save_manifest = save_manifest


_SKIP_TOP_DIRS = frozenset({"__macosx", "__pycache__", "node_modules"})
_SKIP_FILENAMES = frozenset({"thumbs.db", "desktop.ini"})


def is_non_mod_relpath(relpath: str) -> bool:
    """Return True for root-level metadata, dotfiles, and IDE/OS junk outside Stellaris VFS."""
    norm = relpath.lower()
    if not norm or "/" not in norm:
        return True
    parts = norm.split("/")
    if any(part.startswith(".") for part in parts):
        return True
    if parts[0] in _SKIP_TOP_DIRS:
        return True
    if parts[-1] in _SKIP_FILENAMES:
        return True
    return False


def _should_skip_relpath(relpath: str) -> bool:
    return is_non_mod_relpath(relpath)


def _needs_parse(relpath: str) -> bool:
    return (
        relpath.endswith(".txt") and relpath.startswith(_CLAUSEWITZ_ROOTS)
    ) or english_localisation_rule(relpath) is not None


def _parse_file_objects(raw: bytes, relpath: str) -> tuple[tuple[ObjectDef, ...], list[str]]:
    if relpath.endswith(".txt") and relpath.startswith(_CLAUSEWITZ_ROOTS):
        text = raw.decode("utf-8-sig", errors="replace")
        objs, warns = extract_clausewitz_objects(text, relpath)
        return tuple(objs), warns
    if english_localisation_rule(relpath) is not None:
        text = raw.decode("utf-8-sig", errors="replace")
        if not is_english_localisation_text(text, relpath):
            return (), []
        objs, warns = parse_localisation_yml(text, relpath)
        return tuple(objs), warns
    return (), []


def parse_manifest_file_objects(
    raw: bytes, relpath: str
) -> tuple[tuple[ObjectDef, ...], list[str]]:
    """Public wrapper around `_parse_file_objects` for offline/snapshot callers."""
    return _parse_file_objects(raw, relpath)


def build_or_load_layer_manifest(
    cache_dir: Path,
    layer_key: str,
    root_path: Path | None,
    archive_path: Path | None,
    force_rebuild: bool = False,
    *,
    write_cache: bool = True,
) -> tuple[LayerManifest, list[str]]:
    """Build or incrementally load a `LayerManifest` for a loose folder or `.zip` archive."""
    cache_file = cache_dir / cache_filename(layer_key)
    cached = None if force_rebuild else load_cached_manifest(cache_file, layer_key)
    warnings: list[str] = []

    if archive_path is not None:
        archive_lp = _long_path(archive_path)
        if not os.path.isfile(archive_lp):
            warnings.append(f"Archive not found for {layer_key}: {archive_path}")
            return LayerManifest(layer_key=layer_key, source_kind="zip"), warnings

        st = os.stat(archive_lp)
        if (
            cached is not None
            and cached.source_kind == "zip"
            and cached.archive_size == st.st_size
            and cached.archive_mtime_ns == st.st_mtime_ns
        ):
            for fe in cached.files.values():
                warnings.extend(fe.warnings)
            return cached, warnings

        files: dict[str, FileEntry] = {}
        try:
            with zipfile.ZipFile(archive_lp, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    display_path = info.filename.replace("\\", "/").lstrip("/")
                    relpath = display_path.lower()
                    if _should_skip_relpath(relpath):
                        continue
                    if _needs_parse(relpath):
                        raw = zf.read(info.filename)
                        sha256 = hashlib.sha256(raw).hexdigest()
                        objs, file_warns = _parse_file_objects(raw, relpath)
                        warnings.extend(file_warns)
                    else:
                        sha256 = ""
                        objs = ()
                        file_warns = []
                    files[relpath] = FileEntry(
                        relpath=relpath,
                        display_path=display_path,
                        size=info.file_size,
                        mtime_ns=st.st_mtime_ns,
                        sha256=sha256,
                        objects=objs,
                        warnings=tuple(file_warns),
                    )
        except (OSError, zipfile.BadZipFile) as exc:
            warnings.append(f"Failed to read archive {archive_path}: {exc}")
            return LayerManifest(layer_key=layer_key, source_kind="zip"), warnings

        manifest = LayerManifest(
            layer_key=layer_key,
            source_kind="zip",
            cache_version=CACHE_VERSION,
            archive_size=st.st_size,
            archive_mtime_ns=st.st_mtime_ns,
            files=files,
        )
        if write_cache:
            save_manifest(cache_file, manifest)
        return manifest, warnings

    if root_path is None or not os.path.isdir(_long_path(root_path)):
        warnings.append(f"Directory not found for {layer_key}: {root_path}")
        return LayerManifest(layer_key=layer_key, source_kind="dir"), warnings

    cached_files = cached.files if (cached is not None and cached.source_kind == "dir") else {}
    dirty = cached is None or cached.source_kind != "dir"
    files = {}

    for display_path, fs_path in _walk_dir_files(root_path):
        relpath = display_path.lower()
        if _should_skip_relpath(relpath):
            continue

        try:
            st = os.stat(fs_path)
        except OSError as exc:
            warnings.append(f"Failed to stat {fs_path}: {exc}")
            continue

        prev = cached_files.get(relpath)
        if (
            prev is not None
            and prev.display_path == display_path
            and prev.size == st.st_size
            and prev.mtime_ns == st.st_mtime_ns
        ):
            files[relpath] = prev
            warnings.extend(prev.warnings)
            continue

        dirty = True
        if _needs_parse(relpath):
            try:
                with open(fs_path, "rb") as fh:
                    raw = fh.read()
            except OSError as exc:
                warnings.append(f"Failed to read {fs_path}: {exc}")
                continue
            sha256 = hashlib.sha256(raw).hexdigest()
            objs, file_warns = _parse_file_objects(raw, relpath)
            warnings.extend(file_warns)
        else:
            sha256 = ""
            objs = ()
            file_warns = []

        files[relpath] = FileEntry(
            relpath=relpath,
            display_path=display_path,
            size=st.st_size,
            mtime_ns=st.st_mtime_ns,
            sha256=sha256,
            objects=objs,
            warnings=tuple(file_warns),
        )

    manifest = LayerManifest(
        layer_key=layer_key,
        source_kind="dir",
        cache_version=CACHE_VERSION,
        files=files,
    )
    if write_cache and (dirty or len(files) != len(cached_files)):
        save_manifest(cache_file, manifest)
    return manifest, warnings
