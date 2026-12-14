"""FastAPI REST API and application state for Stellaris Codex."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from stellaris_codex.catalog import (
    LocaStore,
    TechGraph,
    build_loca_store,
    build_tech_graph,
    detect_cycle_from_nodes,
    extract_entity_stats,
    get_tech_subgraph,
    list_catalog_categories,
    map_folder_to_category,
    rewrite_tech_block,
)
from stellaris_codex.catalog.tech_tree import _extract_top_vars
from stellaris_codex.env import STELLARIS_APP_ID, discover_paths
from stellaris_codex.formats.descriptor import discover_descriptors
from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.index.cache import LayerManifest, build_or_load_layer_manifest
from stellaris_codex.index.resolver import (
    VfsLayerInput,
    WinningObject,
    WorldIndex,
    read_layer_bytes,
    read_layer_lines,
    resolve_world_index,
)
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.model.types import ConflictRecord, ModDescriptor, Playset, PlaysetItem, StellarisPaths
from stellaris_codex.patch.deploy import UnmanagedModError, deploy_patch, undeploy_patch
from stellaris_codex.patch.materializer import (
    FilenameSelectionError,
    PatchEntry,
    choose_target_filename,
    extract_referenced_local_vars,
)
from stellaris_codex.patch.workspace import (
    GitConflictError,
    GitUnavailableError,
    PatchWorkspace,
    validate_entry_id,
)
from stellaris_codex.playsets.paradox_sync import (
    ParadoxRunningError,
    SchemaMismatchError,
    apply_playset_to_paradox,
    get_paradox_process_status,
    has_unapplied_changes,
    import_from_dlc_load,
    import_from_sqlite,
    list_sqlite_playsets,
)
from stellaris_codex.playsets.steam_api import SteamWorkshopClient, extract_collection_id
from stellaris_codex.validate.baseline import ErrorLogCache, audit_baseline
from stellaris_codex.validate.candidates import (
    CandidatesReport,
    _get_candidate_descriptors,
    build_active_lookup_maps,
    score_candidates_from_manifests,
)
from stellaris_codex.validate.whatif import (
    WhatIfAddMod,
    WhatIfReorder,
    WhatIfRequest,
    simulate_whatif,
)
from stellaris_codex.playsets.store import (
    PlaysetStore,
    _atomic_write_json,
    _item_from_dict,
    _slugify_name,
    validate_slug,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_slug_or_400(slug: str) -> str:
    try:
        return validate_slug(slug)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class CreatePlaysetRequest(BaseModel):
    name: str
    slug: str | None = None
    clone_from: str | None = None


class UpdatePlaysetRequest(BaseModel):
    name: str | None = None
    items: list[dict[str, Any]] | None = None


class ImportParadoxRequest(BaseModel):
    source: str = "sqlite"
    playset_id: str | None = None
    name: str | None = None
    slug: str | None = None
    activate: bool = True


class ImportCollectionRequest(BaseModel):
    collection: str
    name: str | None = None
    slug: str | None = None
    activate: bool = True


class LaunchRequest(BaseModel):
    mode: str = "steam"


class CreatePatchRequest(BaseModel):
    name: str
    slug: str | None = None
    description: str = ""
    supported_version: str | None = None
    tags: list[str] | None = None


class UpdatePatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    supported_version: str | None = None
    tags: list[str] | None = None


class RevertPatchRequest(BaseModel):
    mode: Literal["revert", "restore"] = "revert"
    slug: str | None = None


class ResolveConflictRequest(BaseModel):
    conflict_id: str
    source_layer: int
    custom_content: str | None = None
    target_filename: str | None = None
    tier_override: Literal["file"] | None = None


class CreatePatchEntryRequest(BaseModel):
    tier: Literal["file", "object"] = "object"
    category: str
    key: str
    rule: str = "LIOS"
    content: str = ""
    target_filename: str | None = None
    source_mod: str = "Custom"
    source_relpath: str = ""
    local_vars: dict[str, str] = Field(default_factory=dict)


class UpdatePatchEntryRequest(BaseModel):
    content: str | None = None
    target_filename: str | None = None
    local_vars: dict[str, str] | None = None


class WhatIfAddModPayload(BaseModel):
    registry_id: str
    placement: Literal["bottom", "top", "index"] = "bottom"
    target_index: int | None = None


class WhatIfReorderPayload(BaseModel):
    registry_id: str
    target_index: int


class WhatIfRequestPayload(BaseModel):
    add_mods: list[WhatIfAddModPayload] = Field(default_factory=list)
    disable_mods: list[str] = Field(default_factory=list)
    reorder_moves: list[WhatIfReorderPayload] = Field(default_factory=list)


class SendToPatchRequest(BaseModel):
    slug: str
    category: str
    object_id: str
    source_layer: int | None = None


class TechLayoutEditItem(BaseModel):
    tech_id: str
    tier: int | str | None = None
    prerequisites: list[str] | None = None


class TechLayoutRequest(BaseModel):
    edits: list[TechLayoutEditItem] = Field(default_factory=list)


@contextmanager
def _patch_http_errors() -> Iterator[None]:
    try:
        yield
    except HTTPException:
        raise
    except FilenameSelectionError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"reason": exc.reason, "blocking_relpath": exc.blocking_relpath},
        ) from exc
    except GitUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except (GitConflictError, ParadoxRunningError, UnmanagedModError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (FileNotFoundError, KeyError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class CodexState:
    """In-memory application state coordinating descriptors, playsets, caches, and WorldIndex."""

    def __init__(
        self,
        paths: StellarisPaths | None = None,
        data_root: Path | None = None,
        force_rebuild: bool = False,
    ) -> None:
        self.paths: StellarisPaths = paths if paths is not None else discover_paths()
        self.data_root: Path = Path(data_root) if data_root is not None else Path.cwd()
        self.playsets_dir: Path = self.data_root / "playsets"
        self.cache_dir: Path = self.data_root / ".stellariscodex_cache"
        self.state_file: Path = self.cache_dir / "active_playset.json"

        self.store = PlaysetStore(self.playsets_dir)
        self.workspace = PatchWorkspace(self.data_root / "codex_patches")
        self.steam_client = SteamWorkshopClient(self.cache_dir / "steam_meta.json")
        self._lock = threading.Lock()

        self.descriptors: list[ModDescriptor] = []
        self.descriptor_map: dict[str, ModDescriptor] = {}
        self.vanilla_manifest: LayerManifest | None = None
        self.mod_manifests: dict[str, LayerManifest] = {}
        self.manifest_warnings: list[str] = []
        self.acf_installed_times: dict[str, int] = {}
        self.acf_latest_times: dict[str, int] = {}

        self.active_slug: str | None = None
        self.world_index: WorldIndex = WorldIndex(layers=[], active_files={}, conflicts=[])
        self.candidates_report: CandidatesReport | None = None
        self._candidates_epoch: int = 0
        self.loca_store: LocaStore | None = None
        self.tech_graph: TechGraph | None = None
        self._catalog_epoch: int = 0
        self.error_log_cache: ErrorLogCache | None = None

        self._refresh_descriptors()
        self._load_acf_times()
        self._init_active_playset()
        self.reindex(full=force_rebuild)

    def _compat_version(self) -> str | None:
        if self.paths.game_version is not None:
            return self.paths.game_version.mods_compatibility_version or None
        return None

    def _refresh_descriptors(self) -> None:
        if self.paths.user_dir is not None and self.paths.user_dir.is_dir():
            self.descriptors = discover_descriptors(
                self.paths.user_dir,
                compat_version=self._compat_version(),
            )
        else:
            self.descriptors = []
        self.descriptor_map = {d.registry_id: d for d in self.descriptors}

    def _load_acf_times(self) -> None:
        self.acf_installed_times = {}
        self.acf_latest_times = {}
        acf_path = self.paths.appworkshop_acf
        if acf_path is None or not acf_path.is_file():
            return
        try:
            parsed = parse_vdf(acf_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        root = parsed.get("AppWorkshop") or {}
        if not isinstance(root, dict):
            return
        installed = root.get("WorkshopItemsInstalled") or {}
        if isinstance(installed, dict):
            for wid, info in installed.items():
                if isinstance(info, dict) and info.get("timeupdated") is not None:
                    try:
                        self.acf_installed_times[str(wid)] = int(info["timeupdated"])
                    except (TypeError, ValueError):
                        pass
        details = root.get("WorkshopItemDetails") or {}
        if isinstance(details, dict):
            for wid, info in details.items():
                if isinstance(info, dict):
                    raw_ts = info.get("latest_timeupdated") or info.get("timeupdated")
                    if raw_ts is not None:
                        try:
                            self.acf_latest_times[str(wid)] = int(raw_ts)
                        except (TypeError, ValueError):
                            pass

    def _save_active_slug(self, slug: str | None) -> None:
        self.active_slug = slug
        if slug is not None:
            _atomic_write_json(self.state_file, {"active_slug": slug})

    def _load_saved_active_slug(self) -> str | None:
        if not self.state_file.is_file():
            return None
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            slug = data.get("active_slug")
            return str(slug) if slug else None
        except (OSError, ValueError, TypeError):
            return None

    def _init_active_playset(self) -> None:
        existing = self.store.list_playsets()
        if not existing and self.paths.user_dir is not None and self.paths.user_dir.is_dir():
            imported: Playset | None = None
            try:
                imported = import_from_sqlite(self.paths.user_dir)
            except (FileNotFoundError, ValueError, SchemaMismatchError, OSError):
                imported = None

            if imported is None:
                try:
                    imported = import_from_dlc_load(self.paths.user_dir, name="Active Paradox Load Order", slug="default")
                except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError):
                    imported = None

            if imported is not None:
                self.store.save_playset(imported)
                self._save_active_slug(imported.slug)
                return

        saved_slug = self._load_saved_active_slug()
        slugs = {ps.slug for ps in existing}
        if saved_slug and saved_slug in slugs:
            self.active_slug = saved_slug
        elif existing:
            self._save_active_slug(existing[0].slug)
        else:
            self.active_slug = None

    def get_active_playset(self) -> Playset | None:
        if self.active_slug is None:
            return None
        try:
            return self.store.get_playset(self.active_slug)
        except (FileNotFoundError, ValueError):
            return None

    def _unique_slug(self, base_name: str, requested_slug: str | None = None) -> str:
        if requested_slug is not None:
            return _validate_slug_or_400(requested_slug)
        base = _slugify_name(base_name)
        existing = {ps.slug for ps in self.store.list_playsets()}
        if base not in existing:
            return base
        idx = 2
        while f"{base}-{idx}" in existing:
            idx += 1
        return f"{base}-{idx}"

    def invalidate_candidates(self) -> None:
        self.candidates_report = None
        self._candidates_epoch += 1

    def invalidate_catalog(self) -> None:
        self.loca_store = None
        self.tech_graph = None
        self._catalog_epoch += 1

    def _reindex_unlocked(self, full: bool = False) -> None:
        self._refresh_descriptors()
        self._load_acf_times()
        self.manifest_warnings = []
        if full:
            self.vanilla_manifest = None
            self.mod_manifests.clear()

        if self.paths.game_dir is not None and self.paths.game_dir.is_dir():
            manifest, warns = build_or_load_layer_manifest(
                self.cache_dir,
                layer_key="vanilla",
                root_path=self.paths.game_dir,
                archive_path=None,
                force_rebuild=full,
            )
            self.vanilla_manifest = manifest
            self.manifest_warnings.extend(warns)
        else:
            self.vanilla_manifest = LayerManifest(layer_key="vanilla", source_kind="dir")

        self.resolve_active(force_rebuild=full)

    def reindex(self, full: bool = False) -> None:
        with self._lock:
            self._reindex_unlocked(full=full)

    def resolve_active(self, force_rebuild: bool = False) -> WorldIndex:
        self.invalidate_candidates()
        self.invalidate_catalog()
        if self.vanilla_manifest is None:
            if self.paths.game_dir is not None and self.paths.game_dir.is_dir():
                manifest, warns = build_or_load_layer_manifest(
                    self.cache_dir,
                    layer_key="vanilla",
                    root_path=self.paths.game_dir,
                    archive_path=None,
                    force_rebuild=force_rebuild,
                )
                self.vanilla_manifest = manifest
                self.manifest_warnings.extend(warns)
            else:
                self.vanilla_manifest = LayerManifest(layer_key="vanilla", source_kind="dir")

        layers: list[VfsLayerInput] = [
            VfsLayerInput(
                layer_index=0,
                registry_id="vanilla",
                mod_name="Vanilla",
                root_path=self.paths.game_dir,
                archive_path=None,
                replace_paths=(),
                manifest=self.vanilla_manifest,
            )
        ]

        active_ps = self.get_active_playset()
        resolve_warnings: list[str] = []
        if active_ps is not None:
            layer_idx = 1
            for item in active_ps.items:
                if item.type != "mod" or not item.enabled or not item.registry_id:
                    continue
                desc = self.descriptor_map.get(item.registry_id)
                if desc is None:
                    resolve_warnings.append(f"Missing descriptor for enabled mod: {item.registry_id}")
                    continue
                if force_rebuild or desc.registry_id not in self.mod_manifests:
                    manifest, warns = build_or_load_layer_manifest(
                        self.cache_dir,
                        layer_key=desc.registry_id,
                        root_path=desc.path,
                        archive_path=desc.archive,
                        force_rebuild=force_rebuild,
                    )
                    self.mod_manifests[desc.registry_id] = manifest
                    resolve_warnings.extend(warns)
                else:
                    manifest = self.mod_manifests[desc.registry_id]

                layers.append(
                    VfsLayerInput(
                        layer_index=layer_idx,
                        registry_id=desc.registry_id,
                        mod_name=desc.name,
                        root_path=desc.path,
                        archive_path=desc.archive,
                        replace_paths=tuple(desc.replace_path),
                        manifest=manifest,
                    )
                )
                layer_idx += 1

        self.world_index = resolve_world_index(layers, compat_version=self._compat_version())
        self.world_index.parse_warnings.extend(resolve_warnings)
        return self.world_index

    def status_payload(self) -> dict[str, Any]:
        active_ps = self.get_active_playset()
        unapplied = False
        if active_ps is not None and self.paths.user_dir is not None:
            unapplied = has_unapplied_changes(active_ps, self.paths.user_dir)

        scope_counts = {
            "mod_conflict": 0,
            "vanilla_override": 0,
            "vanilla_wins": 0,
            "additive_merge": 0,
            "duplicate_ok": 0,
        }
        for c in self.world_index.conflicts:
            if c.scope in scope_counts:
                scope_counts[c.scope] += 1

        warnings: list[str] = []
        seen_w: set[str] = set()
        for w in [
            *(w for d in self.descriptors for w in d.parse_warnings),
            *self.manifest_warnings,
            *self.world_index.parse_warnings,
        ]:
            if w not in seen_w:
                seen_w.add(w)
                warnings.append(w)

        return {
            "paths": {
                "game_dir": str(self.paths.game_dir) if self.paths.game_dir else None,
                "user_dir": str(self.paths.user_dir) if self.paths.user_dir else None,
                "workshop_dir": str(self.paths.workshop_dir) if self.paths.workshop_dir else None,
                "appworkshop_acf": str(self.paths.appworkshop_acf) if self.paths.appworkshop_acf else None,
                "errors": list(self.paths.errors),
            },
            "game_version": asdict(self.paths.game_version) if self.paths.game_version else None,
            "active_playset_slug": active_ps.slug if active_ps else None,
            "active_playset_name": active_ps.name if active_ps else None,
            "has_unapplied_changes": unapplied,
            "active_mods": max(0, len(self.world_index.layers) - 1),
            "total_mods": len(self.descriptors),
            "layer_count": len(self.world_index.layers),
            "file_count": len(self.world_index.active_files),
            "object_count": self.world_index.object_count,
            "mod_conflicts": scope_counts["mod_conflict"],
            "vanilla_overrides": scope_counts["vanilla_override"],
            "vanilla_wins": scope_counts["vanilla_wins"],
            "additive_merges": scope_counts["additive_merge"],
            "duplicate_ok": scope_counts["duplicate_ok"],
            "parse_warnings": warnings,
        }

    def _mod_win_loss_counts(self) -> tuple[dict[str, int], dict[str, int]]:
        wins: dict[str, int] = {}
        losses: dict[str, int] = {}
        layer_reg = {l.layer_index: l.registry_id for l in self.world_index.layers}
        for c in self.world_index.conflicts:
            if c.scope in ("additive_merge", "duplicate_ok"):
                continue
            win_reg = layer_reg.get(c.winner_layer)
            if win_reg and win_reg != "vanilla":
                wins[win_reg] = wins.get(win_reg, 0) + 1
            for l_idx in c.losing_layers:
                lose_reg = layer_reg.get(l_idx)
                if lose_reg and lose_reg != "vanilla":
                    losses[lose_reg] = losses.get(lose_reg, 0) + 1
        return wins, losses

    def _serialize_mod(
        self,
        desc: ModDescriptor,
        steam_items: dict[str, dict[str, Any]],
        win_count: int,
        loss_count: int,
        include_description: bool = False,
    ) -> dict[str, Any]:
        wid = desc.remote_file_id
        steam_entry = steam_items.get(wid) if wid else None
        local_ts = self.acf_installed_times.get(wid) if wid else None
        if local_ts is None and self.paths.user_dir is not None:
            mod_file = self.paths.user_dir / desc.registry_id
            if mod_file.is_file():
                try:
                    local_ts = int(mod_file.stat().st_mtime)
                except OSError:
                    local_ts = None

        steam_ts = None
        if steam_entry and steam_entry.get("time_updated") is not None:
            try:
                steam_ts = int(steam_entry["time_updated"])
            except (TypeError, ValueError):
                steam_ts = None
        elif wid and wid in self.acf_latest_times:
            steam_ts = self.acf_latest_times[wid]

        is_outdated = bool(steam_ts is not None and local_ts is not None and steam_ts > local_ts)

        steam_payload: dict[str, Any] | None = None
        if steam_entry is not None:
            steam_payload = {
                "publishedfileid": steam_entry.get("publishedfileid"),
                "title": steam_entry.get("title", ""),
                "time_updated": steam_entry.get("time_updated"),
                "file_size": steam_entry.get("file_size"),
                "preview_url": steam_entry.get("preview_url", ""),
                "tags": steam_entry.get("tags", []),
            }
            if include_description:
                steam_payload["description"] = steam_entry.get("description", "")

        return {
            "registry_id": desc.registry_id,
            "name": desc.name,
            "supported_version": desc.supported_version,
            "version_status": desc.version_status,
            "remote_file_id": desc.remote_file_id,
            "tags": desc.tags,
            "picture": desc.picture,
            "version": desc.version,
            "path": str(desc.path) if desc.path else None,
            "archive": str(desc.archive) if desc.archive else None,
            "is_archive": desc.archive is not None,
            "replace_path": desc.replace_path,
            "dependencies": desc.dependencies,
            "parse_warnings": desc.parse_warnings,
            "steam": steam_payload,
            "is_outdated": is_outdated,
            "win_count": win_count,
            "loss_count": loss_count,
        }


def _serialize_conflict(
    c: ConflictRecord,
    patched_by: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "conflict_id": c.conflict_id,
        "tier": c.tier,
        "scope": c.scope,
        "rule": c.rule,
        "category": c.category,
        "key": c.key,
        "resolution_reason": c.resolution_reason,
        "identical": c.identical,
        "winner_layer": c.winner_layer,
        "losing_layers": list(c.losing_layers),
        "timeline": [asdict(entry) for entry in c.timeline],
        "patched_by": list(patched_by or []),
    }


def create_app(
    paths: StellarisPaths | None = None,
    data_root: Path | None = None,
    force_rebuild: bool = False,
) -> FastAPI:
    """Create and configure the Stellaris Codex FastAPI application."""
    state = CodexState(paths=paths, data_root=data_root, force_rebuild=force_rebuild)
    app = FastAPI(title="Stellaris Codex", version="0.1.0")
    app.state.codex = state

    _paradox_cache_lock = threading.Lock()
    _paradox_cache_ts = 0.0
    _paradox_cache_val: dict[str, bool] | None = None

    @app.middleware("http")
    async def _csrf_guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
                return JSONResponse({"detail": "Cross-site mutating requests are forbidden"}, status_code=403)
            origin = request.headers.get("origin")
            expected_origin = f"{request.url.scheme}://{request.url.netloc}".lower()
            if origin is not None and origin.rstrip("/").lower() != expected_origin:
                return JSONResponse({"detail": "Cross-origin mutating requests are forbidden"}, status_code=403)
            if request.headers.get("x-codex-request") != "1":
                return JSONResponse({"detail": "Missing X-Codex-Request header"}, status_code=403)
        return await call_next(request)

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        return state.status_payload()

    @app.get("/api/system/paradox-status")
    def get_system_paradox_status() -> dict[str, bool]:
        nonlocal _paradox_cache_ts, _paradox_cache_val
        now = time.monotonic()
        with _paradox_cache_lock:
            if _paradox_cache_val is not None and (now - _paradox_cache_ts) < 5.0:
                return dict(_paradox_cache_val)
        fresh = get_paradox_process_status()
        with _paradox_cache_lock:
            _paradox_cache_val = dict(fresh)
            _paradox_cache_ts = time.monotonic()
        return fresh

    @app.post("/api/reindex")
    def post_reindex(full: bool = Query(default=False)) -> dict[str, Any]:
        state.reindex(full=full)
        return state.status_payload()

    @app.post("/api/launch")
    def post_launch(req: LaunchRequest) -> dict[str, str]:
        mode = req.mode.strip().lower()
        if mode == "steam":
            uri = f"steam://rungameid/{STELLARIS_APP_ID}"
            if sys.platform == "win32":
                os.startfile(uri)  # type: ignore[attr-defined]
            else:
                webbrowser.open(uri)
            return {"status": "launched", "mode": "steam"}
        if mode == "direct":
            if state.paths.game_dir is None:
                raise HTTPException(status_code=404, detail="Stellaris game_dir is not configured.")
            exe_name = "stellaris.exe" if sys.platform == "win32" else "stellaris"
            exe_path = state.paths.game_dir / exe_name
            if not exe_path.is_file():
                raise HTTPException(status_code=404, detail=f"Stellaris executable not found: {exe_path}")
            subprocess.Popen([str(exe_path)], cwd=str(state.paths.game_dir))
            return {"status": "launched", "mode": "direct"}
        raise HTTPException(status_code=400, detail=f"Unsupported launch mode: {req.mode!r}")

    @app.get("/api/playsets")
    def list_playsets() -> dict[str, Any]:
        summaries = []
        for ps in state.store.list_playsets():
            mod_items = [i for i in ps.items if i.type == "mod"]
            summaries.append(
                {
                    "slug": ps.slug,
                    "name": ps.name,
                    "source": ps.source,
                    "updated_at": ps.updated_at,
                    "mod_count": len(mod_items),
                    "enabled_count": sum(1 for i in mod_items if i.enabled),
                }
            )
        return {"active_slug": state.active_slug, "playsets": summaries}

    @app.post("/api/playsets")
    def create_playset(req: CreatePlaysetRequest) -> dict[str, Any]:
        slug = state._unique_slug(req.name, req.slug)
        if (state.playsets_dir / f"{slug}.json").is_file():
            raise HTTPException(status_code=409, detail=f"Playset already exists: {slug}")

        items: list[PlaysetItem] = []
        source = "manual"
        if req.clone_from is not None:
            src_slug = _validate_slug_or_400(req.clone_from)
            try:
                src_ps = state.store.get_playset(src_slug)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=f"Source playset not found: {src_slug}") from exc
            items = [PlaysetItem(**asdict(i)) for i in src_ps.items]
            source = f"clone:{src_slug}"

        ps = Playset(
            slug=slug,
            name=req.name.strip() or slug,
            source=source,
            updated_at=_utc_now_iso(),
            items=items,
        )
        state.store.save_playset(ps)
        if state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return asdict(ps)

    # Registered BEFORE /api/playsets/{slug}
    @app.get("/api/playsets/paradox")
    def get_paradox_playsets() -> dict[str, Any]:
        if state.paths.user_dir is None or not state.paths.user_dir.is_dir():
            return {"sqlite_playsets": [], "dlc_load_available": False}
        try:
            sqlite_ps = list_sqlite_playsets(state.paths.user_dir)
        except SchemaMismatchError:
            sqlite_ps = []
        dlc_available = (state.paths.user_dir / "dlc_load.json").is_file()
        return {"sqlite_playsets": sqlite_ps, "dlc_load_available": dlc_available}

    @app.post("/api/playsets/import/paradox")
    def import_paradox_playset(req: ImportParadoxRequest) -> dict[str, Any]:
        if state.paths.user_dir is None:
            raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
        source = req.source.strip().lower()
        try:
            if source == "sqlite":
                ps = import_from_sqlite(state.paths.user_dir, playset_id=req.playset_id)
                if req.name:
                    ps.name = req.name
                ps.slug = state._unique_slug(ps.name, req.slug)
            elif source == "dlc_load":
                name = req.name or "Imported dlc_load"
                slug = state._unique_slug(name, req.slug)
                ps = import_from_dlc_load(state.paths.user_dir, name=name, slug=slug)
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported import source: {req.source!r}")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SchemaMismatchError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        state.store.save_playset(ps)
        if req.activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return asdict(ps)

    @app.post("/api/playsets/import/collection")
    def import_steam_collection(req: ImportCollectionRequest) -> dict[str, Any]:
        try:
            cid = extract_collection_id(req.collection)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        child_ids = state.steam_client.fetch_collection_details(cid)
        steam_to_reg: dict[str, str] = {}
        for desc in state.descriptors:
            if desc.remote_file_id:
                steam_to_reg[str(desc.remote_file_id)] = desc.registry_id

        items: list[PlaysetItem] = []
        missing_ids: list[str] = []
        for wid in child_ids:
            reg_id = steam_to_reg.get(wid)
            if reg_id is None:
                missing_ids.append(wid)
                reg_id = f"mod/ugc_{wid}.mod"
            items.append(PlaysetItem(type="mod", registry_id=reg_id, enabled=True))

        name = req.name or f"Steam Collection {cid}"
        slug = state._unique_slug(name, req.slug)
        ps = Playset(
            slug=slug,
            name=name,
            source=f"steam:collection:{cid}",
            updated_at=_utc_now_iso(),
            items=items,
        )
        state.store.save_playset(ps)
        if req.activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return {
            "playset": asdict(ps),
            "missing_ids": missing_ids,
            "warnings": list(state.steam_client.last_warnings),
        }

    @app.post("/api/playsets/import/json")
    def import_json_playset(payload: dict[str, Any]) -> dict[str, Any]:
        raw_data = payload.get("data") if "data" in payload and isinstance(payload["data"], dict) else payload
        req_slug = payload.get("slug")
        activate = bool(payload.get("activate", True))
        name = str(raw_data.get("name") or "Imported Playset")
        slug = state._unique_slug(name, str(req_slug) if req_slug is not None else None)
        ps = state.store.import_paradox_json(raw_data, slug=slug, descriptors=state.descriptor_map)
        state.store.save_playset(ps)
        if activate or state.active_slug is None:
            state._save_active_slug(ps.slug)
            state.resolve_active()
        return asdict(ps)

    @app.get("/api/playsets/{slug}")
    def get_playset(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return asdict(ps)

    @app.put("/api/playsets/{slug}")
    def update_playset(slug: str, req: UpdatePlaysetRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if req.name is not None:
            ps.name = req.name.strip() or ps.name
        if req.items is not None:
            ps.items = [_item_from_dict(item) for item in req.items]
        ps.updated_at = _utc_now_iso()
        state.store.save_playset(ps)

        if valid == state.active_slug:
            state.resolve_active()
        return asdict(ps)

    @app.delete("/api/playsets/{slug}")
    def delete_playset(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        if not state.store.delete_playset(valid):
            raise HTTPException(status_code=404, detail=f"Playset not found: {valid}")
        if state.active_slug == valid:
            remaining = state.store.list_playsets()
            next_slug = remaining[0].slug if remaining else None
            state._save_active_slug(next_slug)
            state.resolve_active()
        return {"deleted": valid, "active_slug": state.active_slug}

    @app.post("/api/playsets/{slug}/activate")
    def activate_playset(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        state._save_active_slug(valid)
        state.resolve_active()
        return {"active_slug": valid, "name": ps.name}

    @app.get("/api/playsets/{slug}/export/json")
    def export_json_playset(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        exported, warnings = state.store.export_paradox_json(ps, mod_lookup=state.descriptor_map)
        return {"export": exported, "warnings": warnings}

    @app.post("/api/playsets/{slug}/apply")
    def apply_playset(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        if state.paths.user_dir is None:
            raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
        try:
            ps = state.store.get_playset(valid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        try:
            return apply_playset_to_paradox(ps, state.paths.user_dir)
        except ParadoxRunningError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SchemaMismatchError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/mods")
    def list_mods() -> dict[str, Any]:
        steam_items = state.steam_client._load_cache().get("items", {})
        wins, losses = state._mod_win_loss_counts()
        mods_out = [
            state._serialize_mod(
                d,
                steam_items=steam_items,
                win_count=wins.get(d.registry_id, 0),
                loss_count=losses.get(d.registry_id, 0),
                include_description=False,
            )
            for d in state.descriptors
        ]
        return {"mods": mods_out}

    @app.get("/api/mods/detail")
    def get_mod_detail(registry_id: str = Query(...)) -> dict[str, Any]:
        desc = state.descriptor_map.get(registry_id)
        if desc is None:
            raise HTTPException(status_code=404, detail=f"Mod not found: {registry_id}")
        steam_items = state.steam_client._load_cache().get("items", {})
        wins, losses = state._mod_win_loss_counts()
        return state._serialize_mod(
            desc,
            steam_items=steam_items,
            win_count=wins.get(desc.registry_id, 0),
            loss_count=losses.get(desc.registry_id, 0),
            include_description=True,
        )

    @app.post("/api/steam/refresh")
    def refresh_steam_metadata() -> dict[str, Any]:
        workshop_ids = [d.remote_file_id for d in state.descriptors if d.remote_file_id]
        refreshed = state.steam_client.fetch_published_file_details(workshop_ids)
        with state._lock:
            state.invalidate_candidates()
        return {
            "refreshed_count": len(refreshed),
            "warnings": list(state.steam_client.last_warnings),
        }

    @app.get("/api/conflicts")
    def list_conflicts(
        scope: str | None = Query(default=None),
        tier: str | None = Query(default=None),
        rule: str | None = Query(default=None),
        category: str | None = Query(default=None),
        mod: str | None = Query(default=None),
        search: str | None = Query(default=None),
        hide_identical: bool = Query(default=False),
        hide_patched: bool = Query(default=False),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        filtered: list[ConflictRecord] = []
        search_lower = search.strip().lower() if search and search.strip() else None
        cat_lower = category.strip().lower() if category and category.strip() else None
        mod_lower = mod.strip().lower() if mod and mod.strip() else None
        patched_map = state.workspace.resolve_patched_conflicts()

        for c in state.world_index.conflicts:
            if scope and scope.lower() != "all" and c.scope != scope:
                continue
            if tier and tier.lower() != "all" and c.tier != tier:
                continue
            if rule and rule.lower() != "all" and c.rule.upper() != rule.upper():
                continue
            if hide_identical and c.identical:
                continue
            if hide_patched and c.conflict_id in patched_map:
                continue
            if cat_lower and not c.category.lower().startswith(cat_lower):
                continue
            if mod_lower and not any(
                e.registry_id.lower() == mod_lower or e.mod_name.lower() == mod_lower
                for e in c.timeline
            ):
                continue
            if search_lower and (
                search_lower not in c.key.lower()
                and search_lower not in c.category.lower()
                and search_lower not in c.resolution_reason.lower()
            ):
                continue
            filtered.append(c)

        total = len(filtered)
        page = filtered[offset : offset + limit]
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": [_serialize_conflict(c, patched_by=patched_map.get(c.conflict_id, [])) for c in page],
        }

    @app.get("/api/conflicts/{conflict_id}/diff")
    def get_conflict_diff(
        conflict_id: str,
        left_layer: int = Query(...),
        right_layer: int = Query(...),
    ) -> dict[str, Any]:
        conflict = next((c for c in state.world_index.conflicts if c.conflict_id == conflict_id), None)
        if conflict is None:
            raise HTTPException(status_code=404, detail=f"Conflict not found: {conflict_id}")

        entry_by_layer = {e.layer_index: e for e in conflict.timeline}
        if left_layer not in entry_by_layer or right_layer not in entry_by_layer:
            raise HTTPException(
                status_code=400,
                detail="Requested left_layer or right_layer does not participate in this conflict.",
            )

        layer_by_idx = {l.layer_index: l for l in state.world_index.layers}
        left_entry = entry_by_layer[left_layer]
        right_entry = entry_by_layer[right_layer]

        try:
            left_text = read_layer_lines(
                layer_by_idx[left_layer],
                left_entry.relpath,
                left_entry.start_line,
                left_entry.end_line,
            )
            right_text = read_layer_lines(
                layer_by_idx[right_layer],
                right_entry.relpath,
                right_entry.start_line,
                right_entry.end_line,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return {
            "conflict_id": conflict_id,
            "left_layer": left_layer,
            "right_layer": right_layer,
            "left_text": left_text,
            "right_text": right_text,
            "timeline": [asdict(e) for e in conflict.timeline],
        }

    # --- Patch Builder Endpoints (/api/patches/history* MUST precede /api/patches/{slug}) ---

    @app.get("/api/patches")
    def list_patches() -> dict[str, Any]:
        with _patch_http_errors():
            return {"patches": state.workspace.list_patches()}

    @app.post("/api/patches")
    def create_patch(req: CreatePatchRequest) -> dict[str, Any]:
        supported_version = req.supported_version
        if supported_version is None:
            compat = state._compat_version()
            supported_version = f"{compat}.*" if compat else ""
        with _patch_http_errors(), state._lock:
            return state.workspace.create_patch(
                name=req.name,
                slug=req.slug,
                description=req.description,
                supported_version=supported_version,
                tags=req.tags,
            )

    @app.get("/api/patches/history")
    def get_patches_history(
        slug: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=500),
    ) -> dict[str, Any]:
        valid_slug = _validate_slug_or_400(slug) if slug is not None else None
        with _patch_http_errors():
            return {"commits": state.workspace.get_history(slug=valid_slug, limit=limit)}

    @app.get("/api/patches/history/{sha}/diff")
    def get_patch_commit_diff(sha: str) -> dict[str, Any]:
        with _patch_http_errors():
            return {"sha": sha, "diff": state.workspace.get_commit_diff(sha)}

    @app.post("/api/patches/history/{sha}/revert")
    def revert_patch_commit(sha: str, req: RevertPatchRequest) -> dict[str, Any]:
        valid_slug = _validate_slug_or_400(req.slug) if req.slug is not None else None
        with _patch_http_errors(), state._lock:
            return state.workspace.revert_or_restore(sha, mode=req.mode, slug=valid_slug)

    @app.get("/api/patches/{slug}")
    def get_patch(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors():
            return state.workspace.get_patch(valid)

    @app.put("/api/patches/{slug}")
    def update_patch(slug: str, req: UpdatePatchRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors(), state._lock:
            return state.workspace.update_patch_meta(
                valid,
                name=req.name,
                description=req.description,
                supported_version=req.supported_version,
                tags=req.tags,
            )

    @app.delete("/api/patches/{slug}")
    def delete_patch(slug: str, undeploy: bool = Query(default=False)) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors(), state._lock:
            if undeploy:
                if state.paths.user_dir is None:
                    raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
                undep = undeploy_patch(
                    state.workspace,
                    valid,
                    state.paths.user_dir,
                    state.store,
                    state.active_slug,
                )
                state.workspace.delete_patch(valid)
                state._reindex_unlocked(full=False)
                return {"deleted": valid, **undep}
            state.workspace.delete_patch(valid)
            return {"deleted": valid, "undeployed": False}

    @app.post("/api/patches/{slug}/resolve-conflict")
    def resolve_conflict_to_patch(slug: str, req: ResolveConflictRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors():
            conflict = next(
                (c for c in state.world_index.conflicts if c.conflict_id == req.conflict_id),
                None,
            )
            if conflict is None:
                raise HTTPException(status_code=404, detail=f"Conflict not found: {req.conflict_id}")

            entry_prov = next(
                (e for e in conflict.timeline if e.layer_index == req.source_layer),
                None,
            )
            if entry_prov is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Layer {req.source_layer} does not participate in conflict {req.conflict_id}.",
                )

            layer_input = next(
                (l for l in state.world_index.layers if l.layer_index == req.source_layer),
                None,
            )
            if layer_input is None:
                raise HTTPException(status_code=404, detail=f"Layer not found: {req.source_layer}")

            tier: Literal["file", "object"] = "file" if req.tier_override == "file" else conflict.tier
            rule = "LOAD_ORDER" if tier == "file" else conflict.rule
            existing_basenames = [
                Path(e.relpath.replace("\\", "/")).name for e in conflict.timeline if e.relpath
            ]

            if req.target_filename is not None:
                if tier == "object" and rule.strip().upper() in {"MERGE", "DUPL", "REPLACE_PATH"}:
                    raise FilenameSelectionError(
                        status_code=400,
                        reason=(
                            f"Object-level new-file patching is not supported for {rule.strip().upper()} folders "
                            f"({conflict.category}): creating a new file causes duplicate execution / double-firing. "
                            "Use a Tier 1 full-file override instead."
                        ),
                    )
                target_filename = req.target_filename
            else:
                target_filename = choose_target_filename(
                    rule,
                    conflict.category,
                    valid,
                    existing_basenames,
                    source_relpath=entry_prov.relpath,
                )

            raw_bytes = read_layer_bytes(layer_input, entry_prov.relpath)
            is_binary = b"\x00" in raw_bytes
            if not is_binary and tier == "file":
                try:
                    raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    is_binary = True

            blob_bytes: bytes | None = None
            local_vars: dict[str, str] = {}
            if is_binary and req.custom_content is None:
                content_kind: Literal["text", "binary"] = "binary"
                blob_bytes = raw_bytes
                content = ""
            else:
                content_kind = "text"
                if req.custom_content is not None:
                    content = req.custom_content
                else:
                    content = read_layer_lines(
                        layer_input,
                        entry_prov.relpath,
                        entry_prov.start_line,
                        entry_prov.end_line,
                    )
                cat_lower = conflict.category.lower()
                if (
                    tier == "object"
                    and not cat_lower.startswith("common/scripted_variables")
                    and not cat_lower.startswith("localisation")
                ):
                    full_file_text = raw_bytes.decode("utf-8-sig", errors="replace")
                    local_vars = extract_referenced_local_vars(full_file_text, content)

            entry_id = validate_entry_id(conflict.conflict_id)
            entry = PatchEntry(
                entry_id=entry_id,
                tier=tier,
                category=conflict.category,
                key=conflict.key,
                rule=rule,
                conflict_id=conflict.conflict_id,
                source_mod=entry_prov.mod_name,
                source_relpath=entry_prov.relpath,
                target_filename=target_filename,
                content_kind=content_kind,
                local_vars=local_vars,
                content=content,
            )
            with state._lock:
                saved = state.workspace.upsert_entry(valid, entry, blob_bytes=blob_bytes)
                patch_detail = state.workspace.get_patch(valid)
                return {"entry": asdict(saved), "patch": patch_detail}

    @app.post("/api/patches/{slug}/entries")
    def create_patch_entry(slug: str, req: CreatePatchEntryRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors():
            entry_id = hashlib.sha256(
                f"{req.tier}:{req.category}:{req.key}".encode("utf-8")
            ).hexdigest()[:16]
            rule = "LOAD_ORDER" if req.tier == "file" else req.rule
            if req.target_filename is not None:
                target_filename = req.target_filename
            else:
                target_filename = choose_target_filename(
                    rule,
                    req.category,
                    valid,
                    [],
                    source_relpath=req.source_relpath,
                )
            entry = PatchEntry(
                entry_id=entry_id,
                tier=req.tier,
                category=req.category,
                key=req.key,
                rule=rule,
                conflict_id=None,
                source_mod=req.source_mod,
                source_relpath=req.source_relpath,
                target_filename=target_filename,
                content_kind="text",
                local_vars=dict(req.local_vars),
                content=req.content,
            )
            with state._lock:
                saved = state.workspace.upsert_entry(valid, entry)
                patch_detail = state.workspace.get_patch(valid)
                return {"entry": asdict(saved), "patch": patch_detail}

    @app.put("/api/patches/{slug}/entries/{entry_id}")
    def update_patch_entry(
        slug: str,
        entry_id: str,
        req: UpdatePatchEntryRequest,
    ) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors(), state._lock:
            valid_eid = validate_entry_id(entry_id)
            entries = state.workspace._load_entries(valid)
            existing = next((e for e in entries if e.entry_id == valid_eid), None)
            if existing is None:
                raise FileNotFoundError(f"Entry '{valid_eid}' not found in patch '{valid}'.")
            if req.content is not None:
                existing.content = req.content
            if req.target_filename is not None:
                existing.target_filename = req.target_filename
            if req.local_vars is not None:
                existing.local_vars = dict(req.local_vars)
            saved = state.workspace.upsert_entry(valid, existing)
            patch_detail = state.workspace.get_patch(valid)
            return {"entry": asdict(saved), "patch": patch_detail}

    @app.delete("/api/patches/{slug}/entries/{entry_id}")
    def delete_patch_entry(slug: str, entry_id: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        with _patch_http_errors(), state._lock:
            valid_eid = validate_entry_id(entry_id)
            state.workspace.delete_entry(valid, valid_eid)
            patch_detail = state.workspace.get_patch(valid)
            return {"deleted": valid_eid, "slug": valid, "patch": patch_detail}

    @app.post("/api/patches/{slug}/deploy")
    def deploy_patch_endpoint(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        if state.paths.user_dir is None:
            raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
        with _patch_http_errors(), state._lock:
            result = deploy_patch(
                state.workspace,
                valid,
                state.paths.user_dir,
                state.store,
                state.active_slug,
            )
            state._reindex_unlocked(full=False)
            return result

    @app.post("/api/patches/{slug}/undeploy")
    def undeploy_patch_endpoint(slug: str) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        if state.paths.user_dir is None:
            raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
        with _patch_http_errors(), state._lock:
            result = undeploy_patch(
                state.workspace,
                valid,
                state.paths.user_dir,
                state.store,
                state.active_slug,
            )
            state._reindex_unlocked(full=False)
            return result

    def _get_loca_store() -> LocaStore:
        with state._lock:
            if state.loca_store is not None:
                return state.loca_store
            epoch = state._catalog_epoch
            world_index = state.world_index
        built = build_loca_store(world_index)
        with state._lock:
            if state._catalog_epoch == epoch:
                if state.loca_store is None:
                    state.loca_store = built
                return state.loca_store
        return built

    def _get_tech_graph() -> TechGraph:
        loca = _get_loca_store()
        with state._lock:
            if state.tech_graph is not None:
                return state.tech_graph
            epoch = state._catalog_epoch
            world_index = state.world_index
        built = build_tech_graph(world_index, loca)
        with state._lock:
            if state._catalog_epoch == epoch:
                if state.tech_graph is None:
                    state.tech_graph = built
                return state.tech_graph
        return built

    def _build_global_vars(world_index: WorldIndex) -> dict[str, str]:
        layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}
        var_groups: dict[tuple[int, str], list[WinningObject]] = {}
        for wo in world_index.winning_objects.values():
            if wo.category == "common/scripted_variables":
                var_groups.setdefault((wo.winner_layer, wo.relpath), []).append(wo)
        global_vars: dict[str, str] = {}
        for (layer_idx, relpath), var_objs in var_groups.items():
            layer = layer_by_idx.get(layer_idx)
            if layer is None:
                continue
            file_text = read_layer_lines(layer, relpath, None, None)
            file_vars = _extract_top_vars(file_text)
            for wo in var_objs:
                if wo.object_id in file_vars:
                    global_vars[wo.object_id] = file_vars[wo.object_id]
        return global_vars

    @app.get("/api/catalog/categories")
    def catalog_categories() -> dict[str, Any]:
        with state._lock:
            world_index = state.world_index
        return {"categories": list_catalog_categories(world_index)}

    @app.get("/api/catalog/entries")
    def catalog_entries(
        category: str | None = Query(default=None),
        folder: str | None = Query(default=None),
        mod: str | None = Query(default=None),
        search: str | None = Query(default=None),
        overridden_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        with state._lock:
            world_index = state.world_index
        loca = _get_loca_store()

        cat_norm = category.replace("\\", "/").strip("/").lower() if category else None
        folder_norm = folder.replace("\\", "/").strip("/").lower() if folder else None
        mod_lower = mod.strip().lower() if mod else None
        search_lower = search.strip().lower() if search else None

        candidates: list[WinningObject] = []
        for wo in world_index.winning_objects.values():
            if folder_norm and wo.category != folder_norm:
                continue
            if cat_norm:
                mapped = map_folder_to_category(wo.category)
                if mapped != cat_norm and wo.category != cat_norm:
                    continue
            if overridden_only and wo.layer_count <= 1 and wo.conflict_id is None:
                continue
            if mod_lower and (
                wo.winner_registry_id.lower() != mod_lower
                and wo.winner_mod.lower() != mod_lower
            ):
                continue
            candidates.append(wo)

        candidates.sort(key=lambda obj: (obj.category, obj.object_id))

        if search_lower:
            matched: list[tuple[WinningObject, dict[str, str]]] = []
            for wo in candidates:
                loc = loca.resolve_entity_loca(wo.category, wo.object_id)
                if (
                    search_lower in wo.object_id.lower()
                    or search_lower in loc["name"].lower()
                    or search_lower in loc["description"].lower()
                ):
                    matched.append((wo, loc))
            total = len(matched)
            page_pairs = matched[offset : offset + limit]
        else:
            total = len(candidates)
            page_pairs = [
                (wo, loca.resolve_entity_loca(wo.category, wo.object_id))
                for wo in candidates[offset : offset + limit]
            ]

        items = [
            {
                "category": wo.category,
                "category_id": map_folder_to_category(wo.category),
                "object_id": wo.object_id,
                "name": loc["name"],
                "description": loc["description"],
                "kind": wo.kind,
                "winner_layer": wo.winner_layer,
                "winner_mod": wo.winner_mod,
                "winner_registry_id": wo.winner_registry_id,
                "relpath": wo.relpath,
                "conflict_id": wo.conflict_id,
                "layer_count": wo.layer_count,
            }
            for wo, loc in page_pairs
        ]
        return {
            "total": total,
            "limit": limit,
            "offset": offset,
            "items": items,
        }

    @app.get("/api/catalog/entity")
    def catalog_entity(
        category: str = Query(...),
        object_id: str = Query(...),
    ) -> dict[str, Any]:
        with state._lock:
            world_index = state.world_index
            compat_version = state._compat_version()
        loca = _get_loca_store()

        cat_norm = category.replace("\\", "/").strip("/").lower()
        wo = world_index.winning_objects.get((cat_norm, object_id))
        if wo is None:
            raise HTTPException(status_code=404, detail=f"Entity not found: {category}/{object_id}")

        layer = next((l for l in world_index.layers if l.layer_index == wo.winner_layer), None)
        if layer is None:
            raise HTTPException(status_code=404, detail=f"Layer not found: {wo.winner_layer}")

        full_file_text = read_layer_lines(layer, wo.relpath, None, None)
        raw_block = read_layer_lines(layer, wo.relpath, wo.start_line, wo.end_line)
        global_vars = _build_global_vars(world_index)
        stats = extract_entity_stats(wo.category, raw_block, full_file_text, global_vars, loca)
        custom_desc = stats.get("description") if isinstance(stats.get("description"), str) else None
        loc = loca.resolve_entity_loca(wo.category, wo.object_id, custom_desc_key=custom_desc)

        if wo.conflict_id is not None:
            conflict = next((c for c in world_index.conflicts if c.conflict_id == wo.conflict_id), None)
        else:
            conflict = None

        if conflict is not None:
            timeline = [
                {
                    "layer_index": e.layer_index,
                    "mod_name": e.mod_name,
                    "registry_id": e.registry_id,
                    "relpath": e.relpath,
                    "start_line": e.start_line,
                    "end_line": e.end_line,
                }
                for e in conflict.timeline
            ]
        else:
            timeline = [
                {
                    "layer_index": wo.winner_layer,
                    "mod_name": wo.winner_mod,
                    "registry_id": wo.winner_registry_id,
                    "relpath": wo.relpath,
                    "start_line": wo.start_line,
                    "end_line": wo.end_line,
                }
            ]

        _, rule_spec = lookup_folder_rule(wo.relpath, compat_version=compat_version)
        return {
            "category": wo.category,
            "category_id": map_folder_to_category(wo.category),
            "object_id": wo.object_id,
            "name": loc["name"],
            "description": loc["description"],
            "kind": wo.kind,
            "rule": rule_spec.rule,
            "winner_layer": wo.winner_layer,
            "winner_mod": wo.winner_mod,
            "winner_registry_id": wo.winner_registry_id,
            "relpath": wo.relpath,
            "start_line": wo.start_line,
            "end_line": wo.end_line,
            "conflict_id": wo.conflict_id,
            "layer_count": wo.layer_count,
            "stats": stats,
            "modifiers": stats.get("modifiers", []),
            "raw_block": raw_block,
            "timeline": timeline,
        }

    @app.post("/api/catalog/send-to-patch")
    def catalog_send_to_patch(req: SendToPatchRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(req.slug)
        with state._lock:
            world_index = state.world_index
            compat_version = state._compat_version()

        cat_norm = req.category.replace("\\", "/").strip("/").lower()
        wo = world_index.winning_objects.get((cat_norm, req.object_id))
        if wo is None:
            raise HTTPException(
                status_code=404,
                detail=f"Entity not found: {req.category}/{req.object_id}",
            )

        with _patch_http_errors():
            _, rule_spec = lookup_folder_rule(wo.relpath, compat_version=compat_version)
            rule = rule_spec.rule
            if rule.strip().upper() in {"MERGE", "DUPL", "REPLACE_PATH"}:
                raise FilenameSelectionError(
                    status_code=400,
                    reason=(
                        f"Object-level new-file patching is not supported for {rule.strip().upper()} folders "
                        f"({wo.category}): creating a new file causes duplicate execution / double-firing. "
                        "Use a Tier 1 full-file override instead."
                    ),
                )

            conflict = (
                next((c for c in world_index.conflicts if c.conflict_id == wo.conflict_id), None)
                if wo.conflict_id
                else None
            )
            if req.source_layer is not None and conflict is not None:
                prov = next((e for e in conflict.timeline if e.layer_index == req.source_layer), None)
                if prov is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Layer {req.source_layer} does not participate in {wo.object_id}.",
                    )
                source_layer_idx = prov.layer_index
                source_mod = prov.mod_name
                source_relpath = prov.relpath
                start_line = prov.start_line
                end_line = prov.end_line
            else:
                source_layer_idx = req.source_layer if req.source_layer is not None else wo.winner_layer
                source_mod = wo.winner_mod
                source_relpath = wo.relpath
                start_line = wo.start_line
                end_line = wo.end_line

            layer_input = next((l for l in world_index.layers if l.layer_index == source_layer_idx), None)
            if layer_input is None:
                raise HTTPException(status_code=404, detail=f"Layer not found: {source_layer_idx}")

            target_patch_reg_id = f"mod/codex_patch_{valid}.mod"
            existing_basenames: list[str] = []
            if wo.winner_registry_id != target_patch_reg_id and wo.relpath:
                existing_basenames.append(Path(wo.relpath.replace("\\", "/")).name)
            if conflict is not None:
                for ev in conflict.timeline:
                    if ev.relpath and ev.registry_id != target_patch_reg_id:
                        existing_basenames.append(Path(ev.relpath.replace("\\", "/")).name)

            target_filename = choose_target_filename(
                rule,
                wo.category,
                valid,
                existing_basenames,
                source_relpath=source_relpath,
            )

            raw_bytes = read_layer_bytes(layer_input, source_relpath)
            content = read_layer_lines(layer_input, source_relpath, start_line, end_line).replace(
                "\r\n", "\n"
            )
            local_vars: dict[str, str] = {}
            if not cat_norm.startswith("common/scripted_variables") and not cat_norm.startswith("localisation"):
                full_file_text = raw_bytes.decode("utf-8-sig", errors="replace")
                local_vars = extract_referenced_local_vars(full_file_text, content)

            entry_id = hashlib.sha256(
                f"object:{wo.category}:{wo.object_id}".encode("utf-8")
            ).hexdigest()[:16]
            entry = PatchEntry(
                entry_id=entry_id,
                tier="object",
                category=wo.category,
                key=wo.object_id,
                rule=rule,
                conflict_id=wo.conflict_id,
                source_mod=source_mod,
                source_relpath=source_relpath,
                target_filename=target_filename,
                content_kind="text",
                local_vars=local_vars,
                content=content,
            )
            with state._lock:
                saved = state.workspace.upsert_entry(valid, entry)
                patch_detail = state.workspace.get_patch(valid)
                return {"entry": asdict(saved), "patch": patch_detail}

    @app.get("/api/catalog/tech-tree")
    def catalog_tech_tree(
        area: str | None = Query(default=None),
        tier: int | None = Query(default=None),
        mod: str | None = Query(default=None),
        search: str | None = Query(default=None),
    ) -> dict[str, Any]:
        graph = _get_tech_graph()
        area_lower = area.strip().lower() if area else None
        mod_lower = mod.strip().lower() if mod else None
        search_lower = search.strip().lower() if search else None

        filtered = []
        for node in graph.nodes.values():
            if area_lower and (not node.area or node.area.lower() != area_lower):
                continue
            if tier is not None and node.tier != tier:
                continue
            if mod_lower and node.winner_mod.lower() != mod_lower:
                continue
            if search_lower and (
                search_lower not in node.tech_id.lower()
                and search_lower not in node.name.lower()
                and search_lower not in node.description.lower()
            ):
                continue
            filtered.append(node)

        filtered.sort(key=lambda n: (n.tier if n.tier is not None else 999, n.tech_id))
        return {
            "areas": graph.areas,
            "max_tier": graph.max_tier,
            "total": len(filtered),
            "nodes": [asdict(n) for n in filtered],
        }

    @app.get("/api/catalog/tech-tree/{tech_id}")
    def catalog_tech_tree_subgraph(
        tech_id: str,
        max_depth: int = Query(default=4, ge=1, le=10),
    ) -> dict[str, Any]:
        graph = _get_tech_graph()
        if tech_id not in graph.nodes:
            raise HTTPException(status_code=404, detail=f"Technology not found: {tech_id}")
        return get_tech_subgraph(graph, tech_id, max_depth=max_depth)

    @app.post("/api/patches/{slug}/tech-layout")
    def apply_tech_layout(slug: str, req: TechLayoutRequest) -> dict[str, Any]:
        valid = _validate_slug_or_400(slug)
        if not req.edits:
            raise HTTPException(status_code=400, detail="No tech layout edits provided.")

        graph = _get_tech_graph()
        with state._lock:
            world_index = state.world_index
            compat_version = state._compat_version()

        # Validate edits & complex prerequisites guard
        for edit in req.edits:
            node = graph.nodes.get(edit.tech_id)
            if node is None or ("common/technology", edit.tech_id) not in world_index.winning_objects:
                raise HTTPException(status_code=404, detail=f"Technology not found: {edit.tech_id}")
            if edit.prerequisites is not None and node.has_complex_prerequisites:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Cannot edit prerequisites for '{edit.tech_id}': complex prerequisite block "
                        "(OR/NOR) must be edited in Patch Builder."
                    ),
                )

        # Cycle check reachable from edited techs
        adj: dict[str, list[str]] = {
            tid: list(node.prerequisites) for tid, node in graph.nodes.items()
        }
        for edit in req.edits:
            if edit.prerequisites is not None:
                adj[edit.tech_id] = list(edit.prerequisites)
        cycle = detect_cycle_from_nodes(adj, {edit.tech_id for edit in req.edits})
        if cycle is not None:
            raise HTTPException(
                status_code=400,
                detail=f"Prerequisite cycle detected: {' -> '.join(cycle)}",
            )

        with _patch_http_errors():
            with state._lock:
                existing_patch = state.workspace.get_patch(valid)
            existing_by_id = {e["entry_id"]: e for e in existing_patch.get("entries", [])}
            target_patch_reg_id = f"mod/codex_patch_{valid}.mod"
            layer_by_idx = {l.layer_index: l for l in world_index.layers}
            conflict_by_id = {c.conflict_id: c for c in world_index.conflicts}

            entries_to_upsert: list[PatchEntry] = []
            for edit in req.edits:
                wo = world_index.winning_objects[("common/technology", edit.tech_id)]
                entry_id = hashlib.sha256(
                    f"object:common/technology:{edit.tech_id}".encode("utf-8")
                ).hexdigest()[:16]
                existing = existing_by_id.get(entry_id)

                if existing is not None:
                    block_text = existing["content"].replace("\r\n", "\n")
                    local_vars = dict(existing.get("local_vars") or {})
                    source_mod = existing.get("source_mod") or wo.winner_mod
                    source_relpath = existing.get("source_relpath") or wo.relpath
                else:
                    layer = layer_by_idx.get(wo.winner_layer)
                    if layer is None:
                        raise HTTPException(status_code=404, detail=f"Layer not found: {wo.winner_layer}")
                    raw_bytes = read_layer_bytes(layer, wo.relpath)
                    block_text = read_layer_lines(
                        layer, wo.relpath, wo.start_line, wo.end_line
                    ).replace("\r\n", "\n")
                    full_file_text = raw_bytes.decode("utf-8-sig", errors="replace")
                    local_vars = extract_referenced_local_vars(full_file_text, block_text)
                    source_mod = wo.winner_mod
                    source_relpath = wo.relpath

                updated_block = rewrite_tech_block(
                    block_text,
                    new_tier=edit.tier,
                    new_prerequisites=edit.prerequisites,
                )

                basenames: list[str] = []
                if wo.winner_registry_id != target_patch_reg_id and wo.relpath:
                    basenames.append(Path(wo.relpath.replace("\\", "/")).name)
                if wo.conflict_id and wo.conflict_id in conflict_by_id:
                    for ev in conflict_by_id[wo.conflict_id].timeline:
                        if ev.relpath and ev.registry_id != target_patch_reg_id:
                            basenames.append(Path(ev.relpath.replace("\\", "/")).name)

                _, rule_spec = lookup_folder_rule(wo.relpath, compat_version=compat_version)
                target_filename = choose_target_filename(
                    rule_spec.rule,
                    "common/technology",
                    valid,
                    basenames,
                    source_relpath=source_relpath,
                )

                entries_to_upsert.append(
                    PatchEntry(
                        entry_id=entry_id,
                        tier="object",
                        category="common/technology",
                        key=edit.tech_id,
                        rule=rule_spec.rule,
                        conflict_id=wo.conflict_id,
                        source_mod=source_mod,
                        source_relpath=source_relpath,
                        target_filename=target_filename,
                        content_kind="text",
                        local_vars=local_vars,
                        content=updated_block,
                    )
                )

            commit_msg = (
                f"patch({valid}): apply tech whiteboard layout ({len(entries_to_upsert)} techs)"
            )
            with state._lock:
                saved = state.workspace.upsert_entries_batch(
                    valid,
                    entries_to_upsert,
                    commit_message=commit_msg,
                )
                patch_detail = state.workspace.get_patch(valid)
            return {
                "updated_count": len(saved),
                "entries": [asdict(e) for e in saved],
                "patch": patch_detail,
            }

    @app.get("/api/validate/baseline")
    def validate_baseline() -> dict[str, Any]:
        with state._lock:
            ps = state.get_active_playset()
            steam_items = state.steam_client._load_cache().get("items", {})
            report, updated_cache = audit_baseline(
                playset=ps,
                world_index=state.world_index,
                descriptors=state.descriptor_map,
                steam_items=steam_items,
                game_version=state.paths.game_version,
                user_dir=state.paths.user_dir,
                patch_workspace=state.workspace,
                include_error_log=True,
                error_log_cache=state.error_log_cache,
            )
            state.error_log_cache = updated_cache
            return asdict(report)

    @app.get("/api/validate/candidates")
    def validate_candidates_cached() -> dict[str, Any]:
        with state._lock:
            if state.candidates_report is not None:
                return asdict(state.candidates_report)
            ps = state.get_active_playset()
            candidates, _, _ = _get_candidate_descriptors(ps, state.descriptor_map)
            return {
                "scanned": False,
                "total_candidates": len(candidates),
                "scanned_count": 0,
                "tier_counts": {"Blocked": 0, "Conflict": 0, "Caution": 0, "Clean": 0},
                "items": [],
            }

    @app.post("/api/validate/candidates/scan")
    def validate_candidates_scan() -> dict[str, Any]:
        with state._lock:
            scan_epoch = state._candidates_epoch
            active_ps = state.get_active_playset()
            descriptors = dict(state.descriptor_map)
            steam_items = state.steam_client._load_cache().get("items", {})
            game_version = state.paths.game_version
            compat_version = state._compat_version()
            acf_installed_times = dict(state.acf_installed_times)
            acf_latest_times = dict(state.acf_latest_times)
            cache_dir = state.cache_dir
            user_dir = state.paths.user_dir
            lookup_maps = build_active_lookup_maps(state.world_index, compat_version=compat_version)
            candidates, _, _ = _get_candidate_descriptors(active_ps, descriptors)

        # Build/load disabled mod manifests outside state._lock so other routes never block.
        candidate_manifests: dict[str, LayerManifest] = {}
        for desc in candidates:
            if desc.archive is not None:
                if not desc.archive.is_file():
                    continue
            elif desc.path is not None:
                if not desc.path.is_dir():
                    continue
            else:
                continue
            manifest, _ = build_or_load_layer_manifest(
                cache_dir,
                layer_key=desc.registry_id,
                root_path=desc.path,
                archive_path=desc.archive,
            )
            candidate_manifests[desc.registry_id] = manifest

        with state._lock:
            report = score_candidates_from_manifests(
                playset=active_ps,
                lookup_maps=lookup_maps,
                descriptors=descriptors,
                manifests=candidate_manifests,
                steam_items=steam_items,
                game_version=game_version,
                user_dir=user_dir,
                acf_installed_times=acf_installed_times,
                acf_latest_times=acf_latest_times,
            )
            if state._candidates_epoch == scan_epoch:
                state.candidates_report = report
            return asdict(report)

    @app.post("/api/validate/whatif")
    def validate_whatif(req: WhatIfRequestPayload) -> dict[str, Any]:
        with state._lock:
            active_ps = state.get_active_playset()
            world_index = state.world_index
            descriptors = dict(state.descriptor_map)
            cache_dir = state.cache_dir
            steam_items = state.steam_client._load_cache().get("items", {})
            game_version = state.paths.game_version
            user_dir = state.paths.user_dir
            workspace = state.workspace

        whatif_req = WhatIfRequest(
            add_mods=[
                WhatIfAddMod(
                    registry_id=item.registry_id,
                    placement=item.placement,
                    target_index=item.target_index,
                )
                for item in req.add_mods
            ],
            disable_mods=list(req.disable_mods),
            reorder_moves=[
                WhatIfReorder(registry_id=item.registry_id, target_index=item.target_index)
                for item in req.reorder_moves
            ],
        )

        extra_manifests: dict[str, LayerManifest] = {}
        for add in whatif_req.add_mods:
            desc = descriptors.get(add.registry_id)
            if desc is None:
                raise HTTPException(status_code=400, detail=f"Unknown mod descriptor: {add.registry_id}")
            if desc.archive is not None and desc.archive.is_file():
                manifest, _ = build_or_load_layer_manifest(
                    cache_dir,
                    layer_key=desc.registry_id,
                    root_path=desc.path,
                    archive_path=desc.archive,
                )
                extra_manifests[desc.registry_id] = manifest
            elif desc.path is not None and desc.path.is_dir():
                manifest, _ = build_or_load_layer_manifest(
                    cache_dir,
                    layer_key=desc.registry_id,
                    root_path=desc.path,
                    archive_path=None,
                )
                extra_manifests[desc.registry_id] = manifest

        try:
            report = simulate_whatif(
                playset=active_ps,
                baseline_world_index=world_index,
                descriptors=descriptors,
                request=whatif_req,
                cache_dir=cache_dir,
                steam_items=steam_items,
                game_version=game_version,
                user_dir=user_dir,
                patch_workspace=workspace,
                manifests=extra_manifests,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return asdict(report)

    static_dir = Path(__file__).resolve().parent.parent / "static"
    index_html = static_dir / "index.html"
    if index_html.is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        static_root = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            if full_path:
                candidate = (static_root / full_path).resolve()
                if candidate.is_relative_to(static_root) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return app
