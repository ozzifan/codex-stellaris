"""Git-backed workspace for building and committing local patch mods for Codex: Stellaris."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    materialize_patch_tree,
    validate_patch_entry,
)
from stellaris_codex.patch.source_tracking import (
    MAX_UPSTREAM_TEXT_BYTES,
    normalize_upstream_text,
)
from stellaris_codex.playsets.store import find_unreadable, validate_slug
from stellaris_codex.runtime import resolve_git_executable
from stellaris_codex.utils import atomic_write_json as _atomic_write_json
from stellaris_codex.utils import atomic_write_text as _atomic_write_text
from stellaris_codex.utils import slugify_name as _base_slugify_name

_ENTRY_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*\Z")
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}\Z")


class GitUnavailableError(RuntimeError):
    """Raised when the Git CLI is not installed or not available on PATH."""


class GitCommandError(RuntimeError):
    """Raised when a Git command fails; carries Git's own message."""


class GitConflictError(RuntimeError):
    """Raised when a Git revert or merge operation encounters a conflict."""


@dataclass
class PatchMeta:
    """Metadata stored in `<patch-slug>/patch.json`."""

    slug: str
    name: str
    description: str = ""
    supported_version: str = ""
    tags: list[str] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


def validate_entry_id(entry_id: str) -> str:
    """Validate that an entry ID matches ^[a-z0-9][a-z0-9_-]*$."""
    if not isinstance(entry_id, str) or not _ENTRY_ID_RE.match(entry_id):
        raise ValueError(f"Invalid entry_id: {entry_id!r}")
    return entry_id


def validate_sha(sha: str) -> str:
    """Validate that a Git commit SHA matches ^[0-9a-f]{7,40}$."""
    if not isinstance(sha, str) or not _SHA_RE.match(sha):
        raise ValueError(f"Invalid commit SHA: {sha!r}")
    return sha


def _slugify_name(name: str, fallback: str = "codex-patch") -> str:
    return _base_slugify_name(name, fallback=fallback)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_VALID_PIN_ORIGINS = frozenset({"", "creation", "manual_live", "caller", "new_in_patch"})


@dataclass(frozen=True)
class SourcePinInput:
    """Input describing a source pin update for a single patch entry."""

    entry_id: str
    source_registry_id: str = ""
    source_hash: str = ""
    upstream_text: str | None = None
    source_pin_origin: Literal["manual_live", "caller", "new_in_patch"] = "caller"
    source_pinned_at: str = ""
    source_is_binary: bool = False
    source_text_omitted: bool = False
    source_frozen_ref: str = ""


def _upstream_path(patch_dir: Path, entry_id: str) -> Path:
    return patch_dir / "upstream" / f"{entry_id}.txt"


def _has_source_pin(entry: PatchEntry) -> bool:
    return bool(
        entry.source_registry_id
        or entry.source_hash
        or entry.source_pin_origin == "new_in_patch"
    )


def _merge_existing_source_pin(
    existing: PatchEntry | None,
    incoming: PatchEntry,
    upstream_text: str | None,
    *,
    clear_source_pin: bool,
    now: str,
) -> tuple[bool, bool]:
    """Apply pin preservation/update rules to ``incoming`` in place.

    Returns ``(write_upstream, delete_upstream)``.
    """
    if clear_source_pin:
        incoming.source_registry_id = ""
        incoming.source_hash = ""
        incoming.source_pinned_at = ""
        incoming.source_pin_origin = ""
        incoming.source_is_binary = False
        incoming.source_text_omitted = False
        incoming.source_frozen_ref = ""
        return (False, True)

    if existing is not None and _has_source_pin(existing):
        is_new_in_patch = incoming.source_pin_origin == "new_in_patch"
        is_complete_new_pin = bool(
            incoming.source_registry_id
            and incoming.source_hash
            and (
                upstream_text is not None
                or incoming.source_is_binary
                or incoming.source_text_omitted
            )
        )
        if incoming.source_relpath != existing.source_relpath or incoming.key != existing.key:
            if not (is_complete_new_pin or is_new_in_patch):
                raise ValueError(
                    f"Entry '{incoming.entry_id}' already has a source pin; changing "
                    "source_relpath or key requires clear_source_pin=True or a complete new pin."
                )

        if not incoming.source_registry_id and not incoming.source_hash and not is_new_in_patch:
            incoming.source_registry_id = existing.source_registry_id
            incoming.source_hash = existing.source_hash
            incoming.source_pinned_at = existing.source_pinned_at
            incoming.source_pin_origin = existing.source_pin_origin
            incoming.source_is_binary = existing.source_is_binary
            incoming.source_text_omitted = existing.source_text_omitted
            incoming.source_frozen_ref = existing.source_frozen_ref
            return (False, False)

        if (
            (incoming.source_registry_id or incoming.source_hash)
            and upstream_text is None
            and not incoming.source_is_binary
            and not incoming.source_text_omitted
            and not is_new_in_patch
        ):
            incoming.source_registry_id = existing.source_registry_id
            incoming.source_hash = existing.source_hash
            incoming.source_pinned_at = existing.source_pinned_at
            incoming.source_pin_origin = existing.source_pin_origin
            incoming.source_is_binary = existing.source_is_binary
            incoming.source_text_omitted = existing.source_text_omitted
            incoming.source_frozen_ref = existing.source_frozen_ref
            return (False, False)

    if incoming.source_pin_origin == "new_in_patch":
        incoming.source_registry_id = ""
        incoming.source_hash = ""
        incoming.source_is_binary = False
        incoming.source_text_omitted = False
        incoming.source_frozen_ref = ""
        same_as_existing = (
            existing is not None
            and existing.source_pin_origin == "new_in_patch"
            and bool(incoming.source_pinned_at)
            and incoming.source_pinned_at == existing.source_pinned_at
        )
        if not incoming.source_pinned_at or (
            existing is not None
            and incoming.source_pinned_at == existing.source_pinned_at
            and not same_as_existing
        ):
            incoming.source_pinned_at = now
        return (False, True)

    if incoming.source_is_binary:
        same_as_existing = (
            existing is not None
            and existing.source_is_binary
            and incoming.source_registry_id == existing.source_registry_id
            and incoming.source_hash == existing.source_hash
            and bool(incoming.source_pinned_at)
            and incoming.source_pinned_at == existing.source_pinned_at
        )
        if not incoming.source_pinned_at or (
            existing is not None
            and incoming.source_pinned_at == existing.source_pinned_at
            and not same_as_existing
        ):
            incoming.source_pinned_at = now
        incoming.source_text_omitted = False
        return (False, True)

    if incoming.source_text_omitted:
        same_as_existing = (
            existing is not None
            and existing.source_text_omitted
            and incoming.source_registry_id == existing.source_registry_id
            and incoming.source_hash == existing.source_hash
            and bool(incoming.source_pinned_at)
            and incoming.source_pinned_at == existing.source_pinned_at
        )
        if not incoming.source_pinned_at or (
            existing is not None
            and incoming.source_pinned_at == existing.source_pinned_at
            and not same_as_existing
        ):
            incoming.source_pinned_at = now
        return (False, True)

    if upstream_text is not None:
        if not incoming.source_pinned_at or (
            existing is not None and incoming.source_pinned_at == existing.source_pinned_at
        ):
            incoming.source_pinned_at = now
        normalized = normalize_upstream_text(upstream_text)
        if len(normalized.encode("utf-8")) <= MAX_UPSTREAM_TEXT_BYTES:
            incoming.source_text_omitted = False
            return (True, False)
        incoming.source_text_omitted = True
        return (False, True)

    return (False, False)


def _apply_upstream_file(
    patch_dir: Path,
    entry_id: str,
    upstream_text: str | None,
    write_upstream: bool,
    delete_upstream: bool,
) -> None:
    up_path = _upstream_path(patch_dir, entry_id)
    if write_upstream and upstream_text is not None:
        up_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(up_path, normalize_upstream_text(upstream_text))
    elif delete_upstream:
        up_path.unlink(missing_ok=True)


def _entry_from_dict(raw: dict[str, Any]) -> PatchEntry:
    entry_id = validate_entry_id(str(raw["entry_id"]))
    raw_origin = str(raw.get("source_pin_origin", "") or "")
    pin_origin = raw_origin if raw_origin in _VALID_PIN_ORIGINS else ""
    return PatchEntry(
        entry_id=entry_id,
        tier="file" if raw.get("tier") == "file" else "object",
        category=str(raw.get("category", "")),
        key=str(raw.get("key", "")),
        rule=str(raw.get("rule", "")),
        conflict_id=raw.get("conflict_id"),
        source_mod=str(raw.get("source_mod", "")),
        source_relpath=str(raw.get("source_relpath", "")),
        target_filename=str(raw.get("target_filename", "")),
        content_kind="binary" if raw.get("content_kind") == "binary" else "text",
        local_vars=dict(raw.get("local_vars") or {}),
        content=str(raw.get("content", "")),
        blob_path=raw.get("blob_path"),
        updated_at=str(raw.get("updated_at", "")),
        source_registry_id=str(raw.get("source_registry_id", "") or ""),
        source_hash=str(raw.get("source_hash", "") or ""),
        source_pinned_at=str(raw.get("source_pinned_at", "") or ""),
        source_pin_origin=pin_origin,
        source_is_binary=bool(raw.get("source_is_binary", False)),
        source_text_omitted=bool(raw.get("source_text_omitted", False)),
        source_frozen_ref=str(raw.get("source_frozen_ref", "") or ""),
    )


def _meta_from_dict(raw: dict[str, Any]) -> PatchMeta:
    slug = validate_slug(str(raw["slug"]))
    return PatchMeta(
        slug=slug,
        name=str(raw.get("name", slug)),
        description=str(raw.get("description", "")),
        supported_version=str(raw.get("supported_version", "")),
        tags=[str(t) for t in (raw.get("tags") or [])],
        created_at=str(raw.get("created_at", "")),
        updated_at=str(raw.get("updated_at", "")),
    )


class PatchWorkspace:
    """Manages `<root>/codex_patches/` as a local Git repository of patch mods."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._known_good: dict[Path, tuple[int, int]] = {}
        self._needs_deploy_cache: dict[tuple[str, str, str], bool] = {}

    @property
    def _deploy_state_path(self) -> Path:
        return self.root / ".deploy_state.json"

    def _require_git(self) -> str:
        git_exe = resolve_git_executable()
        if not git_exe:
            raise GitUnavailableError(
                "Git CLI ('git') is not installed or not found on PATH. "
                "Install Git to create and manage patch mods."
            )
        return git_exe

    def _run_git(
        self,
        args: list[str],
        *,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        git_exe = self._require_git()
        extra_kwargs: dict[str, Any] = {}
        if sys.platform == "win32":
            extra_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(
            [git_exe, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=", *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **extra_kwargs,
        )
        if check and proc.returncode != 0:
            raise GitCommandError(
                f"Git command failed ({' '.join(args)}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return proc

    def _ensure_repo(self) -> None:
        self._require_git()
        self.root.mkdir(parents=True, exist_ok=True)
        git_dir = self.root / ".git"
        gitignore_path = self.root / ".gitignore"

        if not git_dir.exists():
            init_proc = self._run_git(["init", "-b", "main"], check=False)
            if init_proc.returncode != 0:
                self._run_git(["init"])
                self._run_git(["symbolic-ref", "HEAD", "refs/heads/main"])
            self._run_git(["config", "user.name", "Codex: Stellaris"])
            self._run_git(["config", "user.email", "codex@local"])
            gitignore_path.write_text(".deploy_state.json\n", encoding="utf-8")
            self._run_git(["add", ".gitignore"])
            self._run_git(["commit", "-m", "chore: initialize codex_patches workspace"])
        else:
            if not gitignore_path.is_file():
                gitignore_path.write_text(".deploy_state.json\n", encoding="utf-8")
                self._run_git(["add", ".gitignore"])
                self._commit_if_staged("chore: add .gitignore")
            else:
                content = gitignore_path.read_text(encoding="utf-8")
                lines = [ln.strip() for ln in content.splitlines()]
                if ".deploy_state.json" not in lines:
                    suffix = "" if not content or content.endswith("\n") else "\n"
                    gitignore_path.write_text(
                        f"{content}{suffix}.deploy_state.json\n",
                        encoding="utf-8",
                    )
                    self._run_git(["add", ".gitignore"])
                    self._commit_if_staged("chore: ignore .deploy_state.json")

    def _commit_if_staged(self, message: str) -> str | None:
        diff_proc = self._run_git(["diff", "--cached", "--quiet"], check=False)
        if diff_proc.returncode == 0:
            return None
        self._run_git(["commit", "-m", message])
        return self._run_git(["rev-parse", "HEAD"]).stdout.strip()

    def _patch_dir(self, slug: str) -> Path:
        validated = validate_slug(slug)
        return self.root / validated

    def _load_meta(self, slug: str) -> PatchMeta:
        patch_dir = self._patch_dir(slug)
        meta_path = patch_dir / "patch.json"
        if not meta_path.is_file():
            raise FileNotFoundError(f"Patch not found: {slug}")
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return _meta_from_dict(data)

    def _scan_entries(self, slug: str) -> tuple[list[PatchEntry], list[str]]:
        """Load every readable entry and list the file names of entries that could not be read."""
        entries_dir = self._patch_dir(slug) / "entries"
        if not entries_dir.is_dir():
            return [], []
        entries: list[PatchEntry] = []
        corrupt: list[str] = []
        for path in sorted(entries_dir.glob("*.json")):
            if not path.is_file():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                entries.append(_entry_from_dict(data))
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                corrupt.append(path.name)
        return entries, corrupt

    def _load_entries(self, slug: str, *, strict: bool = False) -> list[PatchEntry]:
        entries, corrupt = self._scan_entries(slug)
        if strict and corrupt:
            raise ValueError(
                f"Corrupt patch entry '{corrupt[0]}' in patch '{slug}'; fix or delete it before rebuilding."
            )
        return entries

    def load_entries(self, slug: str) -> list[PatchEntry]:
        """Return a patch's entries (non-strict: unreadable entry files are skipped)."""
        return self._load_entries(validate_slug(slug), strict=False)

    def _entry_file_for_delete(self, slug: str, entry_id: str) -> Path:
        """Find the file to delete for ``entry_id``.

        Valid entry IDs map to ``entries/<id>.json``. A corrupt entry file whose name is not a valid ID
        (for example ``Copy of e1.json``) may also be deleted by its file stem, so users can always recover,
        but only if that exact file exists directly inside this patch's ``entries/`` folder.
        """
        entries_dir = self._patch_dir(slug) / "entries"
        try:
            validate_entry_id(entry_id)
            return entries_dir / f"{entry_id}.json"
        except ValueError:
            pass
        if (
            not isinstance(entry_id, str)
            or not entry_id.strip()
            or entry_id.startswith(".")
            or any(sep in entry_id for sep in ("/", "\\", "\x00"))
        ):
            raise ValueError(f"Invalid entry_id: {entry_id!r}")
        candidate = entries_dir / f"{entry_id}.json"
        _, corrupt = self._scan_entries(slug)
        if candidate.name not in corrupt or candidate.resolve().parent != entries_dir.resolve():
            raise ValueError(f"Invalid entry_id: {entry_id!r}")
        return candidate

    def _list_mod_tree_files(self, slug: str) -> list[str]:
        mod_tree = self._patch_dir(slug) / "mod_tree"
        if not mod_tree.is_dir():
            return []
        return sorted(
            p.relative_to(mod_tree).as_posix()
            for p in mod_tree.rglob("*")
            if p.is_file()
        )

    def get_deploy_state(self) -> dict[str, dict[str, Any]]:
        if not self._deploy_state_path.is_file():
            return {}
        try:
            data = json.loads(self._deploy_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {slug: value for slug, value in data.items() if isinstance(value, dict)}

    def set_deploy_state(
        self,
        slug: str,
        last_deployed_sha: str | None,
        last_deployed_at: str | None = None,
    ) -> None:
        slug = validate_slug(slug)
        if last_deployed_sha is not None:
            validate_sha(last_deployed_sha)

        self.root.mkdir(parents=True, exist_ok=True)
        state = self.get_deploy_state()
        if last_deployed_sha is None:
            state.pop(slug, None)
        else:
            state[slug] = {
                "last_deployed_sha": last_deployed_sha,
                "last_deployed_at": last_deployed_at or _utc_now_iso(),
            }
        _atomic_write_json(self._deploy_state_path, state)

    def get_patch_latest_sha(self, slug: str) -> str | None:
        slug = validate_slug(slug)
        if not (self.root / ".git").exists():
            return None
        proc = self._run_git(
            ["log", "-n", "1", "--format=%H", "--", f"{slug}/"],
            check=False,
        )
        if proc.returncode != 0:
            return None
        sha = proc.stdout.strip()
        return sha or None

    def _patch_needs_deploy(
        self,
        slug: str,
        last_deployed_sha: str | None,
        latest_sha: str | None,
    ) -> bool:
        if not last_deployed_sha:
            return False
        if latest_sha == last_deployed_sha:
            return False
        cache_key = (slug, last_deployed_sha, latest_sha or "")
        cached = self._needs_deploy_cache.get(cache_key)
        if cached is not None:
            return cached
        if not (self.root / ".git").exists():
            result = True
        else:
            proc = self._run_git(
                [
                    "diff",
                    "--quiet",
                    last_deployed_sha,
                    "HEAD",
                    "--",
                    f"{slug}/mod_tree",
                    f"{slug}/patch.json",
                ],
                check=False,
            )
            result = proc.returncode != 0
        self._needs_deploy_cache[cache_key] = result
        return result

    def unreadable_patches(self) -> list[Path]:
        """`patch.json` files that `list_patches` skips because they cannot be read."""
        paths = (
            p for p in sorted(self.root.glob("*/patch.json")) if not p.parent.name.startswith(".")
        )
        return find_unreadable(paths, lambda p: self._load_meta(p.parent.name), self._known_good)

    def list_patches(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        deploy_state = self.get_deploy_state()
        patches: list[dict[str, Any]] = []
        for child in sorted(self.root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            meta_path = child / "patch.json"
            if not meta_path.is_file():
                continue
            try:
                meta = self._load_meta(child.name)
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            entries, corrupt = self._scan_entries(meta.slug)
            latest_sha = self.get_patch_latest_sha(meta.slug)
            dep = deploy_state.get(meta.slug, {})
            last_deployed_sha = dep.get("last_deployed_sha")
            deployed = bool(last_deployed_sha)
            needs_deploy = self._patch_needs_deploy(meta.slug, last_deployed_sha, latest_sha)
            patches.append(
                {
                    "slug": meta.slug,
                    "name": meta.name,
                    "description": meta.description,
                    "supported_version": meta.supported_version,
                    "tags": meta.tags,
                    "entry_count": len(entries),
                    "corrupt_entries": corrupt,
                    "latest_sha": latest_sha,
                    "last_deployed_sha": last_deployed_sha,
                    "deployed": deployed,
                    "needs_deploy": needs_deploy,
                    "registry_id": f"mod/codex_patch_{meta.slug}.mod",
                }
            )
        return patches

    def get_patch(self, slug: str) -> dict[str, Any]:
        slug = validate_slug(slug)
        meta = self._load_meta(slug)
        entries, corrupt = self._scan_entries(slug)
        files = self._list_mod_tree_files(slug)
        latest_sha = self.get_patch_latest_sha(slug)
        deploy_state = self.get_deploy_state()
        last_deployed_sha = deploy_state.get(slug, {}).get("last_deployed_sha")
        deployed = bool(last_deployed_sha)
        needs_deploy = self._patch_needs_deploy(slug, last_deployed_sha, latest_sha)
        return {
            "meta": asdict(meta),
            "entries": [asdict(e) for e in entries],
            "corrupt_entries": corrupt,
            "files": files,
            "latest_sha": latest_sha,
            "last_deployed_sha": last_deployed_sha,
            "deployed": deployed,
            "needs_deploy": needs_deploy,
            "registry_id": f"mod/codex_patch_{slug}.mod",
        }

    def create_patch(
        self,
        name: str,
        slug: str | None = None,
        description: str = "",
        supported_version: str = "",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        self._ensure_repo()
        resolved_slug = validate_slug(slug) if slug is not None else validate_slug(_slugify_name(name))
        patch_dir = self._patch_dir(resolved_slug)
        if patch_dir.exists():
            raise ValueError(f"Patch '{resolved_slug}' already exists.")

        now = _utc_now_iso()
        meta = PatchMeta(
            slug=resolved_slug,
            name=name.strip() or resolved_slug,
            description=description,
            supported_version=supported_version,
            tags=list(tags or []),
            created_at=now,
            updated_at=now,
        )
        (patch_dir / "entries").mkdir(parents=True, exist_ok=True)
        (patch_dir / "blobs").mkdir(parents=True, exist_ok=True)
        materialize_patch_tree(patch_dir, resolved_slug, [])
        _atomic_write_json(patch_dir / "patch.json", asdict(meta))

        self._run_git(["add", "-A", "--", f"{resolved_slug}/"])
        self._commit_if_staged(f"patch({resolved_slug}): create patch")
        return self.get_patch(resolved_slug)

    def update_patch_meta(
        self,
        slug: str,
        name: str | None = None,
        description: str | None = None,
        supported_version: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        self._ensure_repo()
        slug = validate_slug(slug)
        meta = self._load_meta(slug)
        if name is not None:
            meta.name = name
        if description is not None:
            meta.description = description
        if supported_version is not None:
            meta.supported_version = supported_version
        if tags is not None:
            meta.tags = list(tags)
        meta.updated_at = _utc_now_iso()

        patch_dir = self._patch_dir(slug)
        _atomic_write_json(patch_dir / "patch.json", asdict(meta))
        self._run_git(["add", "-A", "--", f"{slug}/patch.json"])
        self._commit_if_staged(f"patch({slug}): update metadata")
        return self.get_patch(slug)

    def delete_patch(self, slug: str) -> None:
        self._ensure_repo()
        slug = validate_slug(slug)
        patch_dir = self._patch_dir(slug)
        if not (patch_dir / "patch.json").is_file():
            raise FileNotFoundError(f"Patch not found: {slug}")

        shutil.rmtree(patch_dir)
        self._run_git(["add", "-A", "--", f"{slug}/"])
        self._commit_if_staged(f"patch({slug}): delete patch")
        self.set_deploy_state(slug, None)

    def _write_entry_to_disk(
        self,
        patch_dir: Path,
        entry: PatchEntry,
        now: str,
        blob_bytes: bytes | None = None,
    ) -> None:
        entry.updated_at = now
        blobs_dir = patch_dir / "blobs"
        blobs_dir.mkdir(parents=True, exist_ok=True)
        blob_file = blobs_dir / f"{entry.entry_id}.bin"

        if entry.content_kind == "binary":
            if blob_bytes is not None:
                blob_file.write_bytes(blob_bytes)
                entry.blob_path = f"blobs/{entry.entry_id}.bin"
                entry.content = ""
            elif entry.blob_path:
                expected = patch_dir / entry.blob_path
                if not expected.is_file():
                    raise FileNotFoundError(f"Missing binary blob: {entry.blob_path}")
            else:
                raise ValueError(
                    f"Binary entry '{entry.entry_id}' requires blob_bytes or an existing blob_path."
                )
        else:
            entry.blob_path = None
            entry.content = entry.content.replace("\r\n", "\n")
            if blob_file.exists():
                blob_file.unlink()

        entry_path = patch_dir / "entries" / f"{entry.entry_id}.json"
        _atomic_write_json(entry_path, asdict(entry))

    def _snapshot_files(self, paths: list[Path]) -> dict[Path, bytes | None]:
        return {p: (p.read_bytes() if p.is_file() else None) for p in paths}

    def _restore_snapshot(self, snapshot: dict[Path, bytes | None]) -> None:
        for path, data in snapshot.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

    def has_entry(self, slug: str, entry_id: str) -> bool:
        validate_entry_id(entry_id)
        return (self._patch_dir(validate_slug(slug)) / "entries" / f"{entry_id}.json").is_file()

    def _load_existing_entry(self, patch_dir: Path, entry_id: str) -> PatchEntry | None:
        entry_path = patch_dir / "entries" / f"{entry_id}.json"
        if not entry_path.is_file():
            return None
        try:
            data = json.loads(entry_path.read_text(encoding="utf-8"))
            return _entry_from_dict(data)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def read_upstream_text(self, slug: str, entry_id: str) -> str | None:
        """Read normalized upstream baseline text for an entry, or None if absent."""
        slug = validate_slug(slug)
        entry_id = validate_entry_id(entry_id)
        up_path = _upstream_path(self._patch_dir(slug), entry_id)
        if not up_path.is_file():
            return None
        raw = up_path.read_bytes()
        return normalize_upstream_text(raw.decode("utf-8-sig", errors="replace"))

    def upsert_entry(
        self,
        slug: str,
        entry: PatchEntry,
        blob_bytes: bytes | None = None,
        *,
        upstream_text: str | None = None,
        clear_source_pin: bool = False,
    ) -> PatchEntry:
        self._ensure_repo()
        slug = validate_slug(slug)
        validate_entry_id(entry.entry_id)
        validate_patch_entry(entry, slug)
        patch_dir = self._patch_dir(slug)
        meta = self._load_meta(slug)

        now = _utc_now_iso()
        existing = self._load_existing_entry(patch_dir, entry.entry_id)
        write_up, delete_up = _merge_existing_source_pin(
            existing,
            entry,
            upstream_text,
            clear_source_pin=clear_source_pin,
            now=now,
        )

        snap = self._snapshot_files([
            patch_dir / "entries" / f"{entry.entry_id}.json",
            patch_dir / "blobs" / f"{entry.entry_id}.bin",
            _upstream_path(patch_dir, entry.entry_id),
            patch_dir / "patch.json",
        ])
        try:
            self._write_entry_to_disk(patch_dir, entry, now, blob_bytes=blob_bytes)
            _apply_upstream_file(patch_dir, entry.entry_id, upstream_text, write_up, delete_up)

            meta.updated_at = now
            _atomic_write_json(patch_dir / "patch.json", asdict(meta))

            entries = self._load_entries(slug, strict=True)
            materialize_patch_tree(patch_dir, slug, entries)
        except Exception:
            self._restore_snapshot(snap)
            raise

        self._run_git(["add", "-A", "--", f"{slug}/"])
        self._commit_if_staged(f"patch({slug}): upsert entry {entry.entry_id}")
        return entry

    def upsert_entries_batch(
        self,
        slug: str,
        entries: list[PatchEntry],
        commit_message: str | None = None,
        *,
        upstream_texts: Mapping[str, str | None] | None = None,
        clear_source_pins: Collection[str] = (),
    ) -> list[PatchEntry]:
        slug = validate_slug(slug)
        if not entries:
            return []
        for entry in entries:
            validate_entry_id(entry.entry_id)
            validate_patch_entry(entry, slug)

        self._ensure_repo()
        patch_dir = self._patch_dir(slug)
        meta = self._load_meta(slug)

        now = _utc_now_iso()
        up_map = upstream_texts or {}
        clear_set = set(clear_source_pins)
        decisions: list[tuple[PatchEntry, str | None, bool, bool]] = []
        for entry in entries:
            existing = self._load_existing_entry(patch_dir, entry.entry_id)
            up_text = up_map.get(entry.entry_id)
            write_up, delete_up = _merge_existing_source_pin(
                existing,
                entry,
                up_text,
                clear_source_pin=(entry.entry_id in clear_set),
                now=now,
            )
            decisions.append((entry, up_text, write_up, delete_up))

        watched = [patch_dir / "patch.json"]
        for entry in entries:
            watched.append(patch_dir / "entries" / f"{entry.entry_id}.json")
            watched.append(patch_dir / "blobs" / f"{entry.entry_id}.bin")
            watched.append(_upstream_path(patch_dir, entry.entry_id))
        snap = self._snapshot_files(watched)

        try:
            for entry, up_text, write_up, delete_up in decisions:
                self._write_entry_to_disk(patch_dir, entry, now)
                _apply_upstream_file(patch_dir, entry.entry_id, up_text, write_up, delete_up)

            meta.updated_at = now
            _atomic_write_json(patch_dir / "patch.json", asdict(meta))

            all_entries = self._load_entries(slug, strict=True)
            materialize_patch_tree(patch_dir, slug, all_entries)
        except Exception:
            self._restore_snapshot(snap)
            raise

        self._run_git(["add", "-A", "--", f"{slug}/"])
        self._commit_if_staged(commit_message or f"patch({slug}): upsert {len(entries)} entries")
        return entries

    def pin_entry_sources(
        self,
        slug: str,
        pins: Sequence[SourcePinInput],
        *,
        commit_message: str | None = None,
    ) -> list[PatchEntry]:
        """Atomically update source pins and ``upstream/*.txt`` baselines in one commit.

        Commits any pre-existing dirt under ``<slug>/`` first so unrelated pending edits are
        isolated. Never modifies ``patch.json`` or ``mod_tree/``, and never changes
        ``source_mod`` or ``source_relpath``.
        """
        slug = validate_slug(slug)
        patch_dir = self._patch_dir(slug)
        if not (patch_dir / "patch.json").is_file():
            raise FileNotFoundError(f"Patch not found: {slug}")
        if not pins:
            return []

        seen_ids: set[str] = set()
        duplicate_ids: list[str] = []
        for pin in pins:
            validate_entry_id(pin.entry_id)
            if pin.entry_id in seen_ids:
                duplicate_ids.append(pin.entry_id)
            seen_ids.add(pin.entry_id)
        if duplicate_ids:
            raise ValueError(f"Duplicate entry_id(s) in pin batch: {', '.join(sorted(set(duplicate_ids)))}")

        loaded: list[tuple[SourcePinInput, PatchEntry]] = []
        missing_ids: list[str] = []
        for pin in pins:
            existing = self._load_existing_entry(patch_dir, pin.entry_id)
            if existing is None:
                missing_ids.append(pin.entry_id)
            else:
                loaded.append((pin, existing))
        if missing_ids:
            raise FileNotFoundError(
                f"Entry(ies) not found in patch '{slug}': {', '.join(missing_ids)}"
            )

        self._ensure_repo()
        status_proc = self._run_git(["status", "--porcelain", "--", f"{slug}/"], check=False)
        if status_proc.returncode == 0 and status_proc.stdout.strip():
            self._run_git(["add", "-A", "--", f"{slug}/"])
            self._commit_if_staged(f"chore({slug}): recover pending workspace changes")

        watched: list[Path] = []
        for pin, _entry in loaded:
            watched.append(patch_dir / "entries" / f"{pin.entry_id}.json")
            watched.append(_upstream_path(patch_dir, pin.entry_id))
        snap = self._snapshot_files(watched)

        now = _utc_now_iso()
        updated: list[PatchEntry] = []
        try:
            for pin, entry in loaded:
                if pin.source_pin_origin == "new_in_patch":
                    entry.source_registry_id = ""
                    entry.source_hash = ""
                    entry.source_is_binary = False
                    entry.source_text_omitted = False
                    entry.source_frozen_ref = ""
                    entry.source_pin_origin = "new_in_patch"
                    entry.source_pinned_at = pin.source_pinned_at or now
                    _apply_upstream_file(patch_dir, entry.entry_id, None, False, True)
                else:
                    entry.source_registry_id = pin.source_registry_id
                    entry.source_hash = pin.source_hash
                    entry.source_pin_origin = pin.source_pin_origin
                    entry.source_pinned_at = pin.source_pinned_at or now
                    entry.source_is_binary = bool(pin.source_is_binary)
                    entry.source_frozen_ref = pin.source_frozen_ref
                    if entry.source_is_binary or pin.source_text_omitted:
                        entry.source_text_omitted = bool(pin.source_text_omitted) and not entry.source_is_binary
                        _apply_upstream_file(patch_dir, entry.entry_id, None, False, True)
                    elif pin.upstream_text is not None:
                        normalized = normalize_upstream_text(pin.upstream_text)
                        if len(normalized.encode("utf-8")) <= MAX_UPSTREAM_TEXT_BYTES:
                            entry.source_text_omitted = False
                            _apply_upstream_file(patch_dir, entry.entry_id, normalized, True, False)
                        else:
                            entry.source_text_omitted = True
                            _apply_upstream_file(patch_dir, entry.entry_id, None, False, True)
                    else:
                        entry.source_text_omitted = False
                        _apply_upstream_file(patch_dir, entry.entry_id, None, False, True)

                entry_path = patch_dir / "entries" / f"{entry.entry_id}.json"
                _atomic_write_json(entry_path, asdict(entry))
                updated.append(entry)
        except Exception:
            self._restore_snapshot(snap)
            raise

        self._run_git(["add", "-A", "--", f"{slug}/"])
        self._commit_if_staged(
            commit_message or f"patch({slug}): pin sources for {len(updated)} entries"
        )
        return updated

    def delete_entry(self, slug: str, entry_id: str) -> str:
        """Delete one entry (or one corrupt entry file) and rebuild the patch tree.

        If other corrupt entries remain after this deletion, the file is still removed and committed, but
        ``mod_tree`` is left untouched rather than rebuilt without the unreadable entries. Deploys stay blocked
        until every corrupt file is fixed or deleted; deleting the last one triggers a normal strict rebuild.
        The same holds while the remaining entries still claim the same path.
        Returns the deleted file's entry stem.
        """
        self._ensure_repo()
        slug = validate_slug(slug)
        patch_dir = self._patch_dir(slug)
        meta = self._load_meta(slug)

        entry_path = self._entry_file_for_delete(slug, entry_id)
        if not entry_path.is_file():
            raise FileNotFoundError(f"Entry '{entry_id}' not found in patch '{slug}'.")
        stem = entry_path.stem

        blob_file = patch_dir / "blobs" / f"{stem}.bin"
        upstream_file = _upstream_path(patch_dir, stem)
        snap = self._snapshot_files([entry_path, blob_file, upstream_file, patch_dir / "patch.json"])
        try:
            entry_path.unlink()
            if blob_file.exists():
                blob_file.unlink()
            if upstream_file.exists():
                upstream_file.unlink()

            meta.updated_at = _utc_now_iso()
            _atomic_write_json(patch_dir / "patch.json", asdict(meta))

            entries, remaining_corrupt = self._scan_entries(slug)
            if not remaining_corrupt:
                try:
                    materialize_patch_tree(patch_dir, slug, entries)
                except FilenameSelectionError:
                    pass  # the next deletion can clear it; until then a deploy reports it
        except Exception:
            self._restore_snapshot(snap)
            raise

        self._run_git(["add", "-A", "--", f"{slug}/"])
        self._commit_if_staged(f"patch({slug}): delete entry {stem}")
        return stem

    def get_history(self, slug: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if slug is not None:
            slug = validate_slug(slug)
        if not (self.root / ".git").exists():
            return []
        args = [
            "log",
            f"-n{max(1, int(limit))}",
            "--name-only",
            "--format=%x1e%H%x1f%h%x1f%s%x1f%aI",
        ]
        if slug is not None:
            args.extend(["--", f"{slug}/"])
        proc = self._run_git(args, check=False)
        if proc.returncode != 0:
            return []

        commits: list[dict[str, Any]] = []
        for chunk in proc.stdout.split("\x1e"):
            chunk = chunk.strip()
            if not chunk:
                continue
            lines = chunk.splitlines()
            header_parts = lines[0].split("\x1f")
            if len(header_parts) < 4:
                continue
            sha, short_sha, message, author_date = header_parts[:4]
            files_changed = [ln.strip() for ln in lines[1:] if ln.strip()]
            commits.append(
                {
                    "sha": sha,
                    "short_sha": short_sha,
                    "message": message,
                    "author_date": author_date,
                    "files_changed": files_changed,
                }
            )
        return commits

    def get_commit_diff(self, sha: str) -> str:
        sha = validate_sha(sha)
        self._require_git()
        if not (self.root / ".git").exists():
            raise FileNotFoundError("Git workspace is not initialized.")
        proc = self._run_git(["show", "--no-color", sha], check=False)
        if proc.returncode != 0:
            raise FileNotFoundError(f"Commit not found: {sha}")
        return proc.stdout

    def revert_or_restore(
        self,
        sha: str,
        mode: Literal["revert", "restore"],
        slug: str | None = None,
    ) -> dict[str, Any]:
        sha = validate_sha(sha)
        if slug is not None:
            slug = validate_slug(slug)
        self._require_git()
        if not (self.root / ".git").exists():
            raise FileNotFoundError("Git workspace is not initialized.")

        verify = self._run_git(["rev-parse", "--verify", f"{sha}^{{commit}}"], check=False)
        if verify.returncode != 0:
            raise FileNotFoundError(f"Commit not found: {sha}")

        if mode == "revert":
            if slug is not None:
                touched = self._run_git(
                    ["diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", sha]
                ).stdout.split("\0")
                if any(path and not path.startswith(f"{slug}/") for path in touched):
                    raise ValueError(
                        f"Commit {sha[:7]} also changes other patches, so it cannot be reverted "
                        f"for '{slug}' alone."
                    )
            proc = self._run_git(["revert", "--no-edit", sha], check=False)
            if proc.returncode != 0:
                self._run_git(["revert", "--abort"], check=False)
                raise GitConflictError(
                    f"Git revert of {sha} encountered a conflict: {proc.stderr.strip()}"
                )
            new_sha = self._run_git(["rev-parse", "HEAD"]).stdout.strip()
            return {
                "mode": "revert",
                "target_sha": sha,
                "new_sha": new_sha,
                "slug": slug,
            }

        if mode == "restore":
            short_sha = sha[:7]
            if slug is not None:
                try:
                    self._run_git(["rm", "-rf", "--ignore-unmatch", "--", f"{slug}/"])
                    tree_check = self._run_git(
                        ["ls-tree", "-d", "--name-only", sha, "--", slug],
                        check=False,
                    )
                    if tree_check.returncode == 0 and tree_check.stdout.strip():
                        self._run_git(["checkout", sha, "--", f"{slug}/"])
                    new_sha = self._commit_if_staged(f"patch({slug}): restore to {short_sha}")
                except GitCommandError:
                    self._reset_to_head(f"{slug}/")
                    raise
            else:
                try:
                    self._run_git(["read-tree", "--reset", "-u", sha])
                    new_sha = self._commit_if_staged(f"patch: restore tree to {short_sha}")
                except GitCommandError:
                    self._reset_to_head(".")
                    raise

            if new_sha is None:
                new_sha = self._run_git(["rev-parse", "HEAD"]).stdout.strip()
            self._prune_empty_dirs(self.root / slug if slug is not None else self.root)
            return {
                "mode": "restore",
                "target_sha": sha,
                "new_sha": new_sha,
                "slug": slug,
            }

        raise ValueError(f"Unsupported revert_or_restore mode: {mode!r}")

    def _reset_to_head(self, pathspec: str) -> None:
        """Undo a failed restore. Every write is committed, so HEAD is the state to go back to."""
        # `git restore` also removes files that only the restored commit has.
        self._run_git(
            ["restore", "--source=HEAD", "--staged", "--worktree", "--", pathspec], check=False
        )

    def _prune_empty_dirs(self, target: Path) -> None:
        if not target.is_dir():
            return
        for root_str, _dirs, _files in os.walk(target, topdown=False):
            root_path = Path(root_str)
            if ".git" in root_path.parts or root_path == self.root:
                continue
            try:
                if not any(root_path.iterdir()):
                    root_path.rmdir()
            except OSError:
                pass

    def resolve_patched_conflicts(self) -> dict[str, list[dict[str, Any]]]:
        if not self.root.is_dir():
            return {}
        deploy_state = self.get_deploy_state()
        mapping: dict[str, list[dict[str, Any]]] = {}
        for child in sorted(self.root.iterdir()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            if not (child / "patch.json").is_file():
                continue
            try:
                meta = self._load_meta(child.name)
                entries = self._load_entries(meta.slug)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            deployed = bool(deploy_state.get(meta.slug, {}).get("last_deployed_sha"))
            for entry in entries:
                if not entry.conflict_id:
                    continue
                mapping.setdefault(entry.conflict_id, []).append(
                    {
                        "slug": meta.slug,
                        "name": meta.name,
                        "entry_id": entry.entry_id,
                        "deployed": deployed,
                    }
                )
        return mapping
