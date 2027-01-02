"""Application state, indexing progress tracking, and catalog caches for Codex: Stellaris."""

from __future__ import annotations

import json
import logging
import re
import secrets
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException

from stellaris_codex.api.deps import _utc_now_iso, _validate_slug_or_400, resolve_paradox_status_fn
from stellaris_codex.api.state_helpers import (
    _COMMON_TARGET_VERSIONS,
    build_mod_summary_payload,
    normalize_target_game_version,
    parse_acf_workshop_times,
)
from stellaris_codex.catalog import LocaStore, TechGraph, build_loca_store, build_tech_graph
from stellaris_codex.env import classify_supported_version, discover_paths, read_game_version, resolve_data_root
from stellaris_codex.formats.descriptor import discover_descriptors
from stellaris_codex.formats.workshop_sync import WorkshopSyncResult, sync_workshop_descriptors
from stellaris_codex.frozen_mods import (
    load_skipped_frozen_items,
    resolve_descriptors_for_playset,
    resolve_frozen_root,
)
from stellaris_codex.index.cache import (
    LayerManifest,
    build_or_load_layer_manifest,
    default_cache_dir,
    layer_cache_key,
)
from stellaris_codex.index.resolver import VfsLayerInput, WorldIndex, resolve_world_index
from stellaris_codex.index.vfs import DigestCache
from stellaris_codex.model.types import GameVersionInfo, ModDescriptor, Playset, StellarisPaths
from stellaris_codex.mod_fork import sweep_stale_fork_partials
from stellaris_codex.patch.external_tracking import ExternalPatchStore
from stellaris_codex.patch.staleness import (
    auto_disable_patches_with_missing_sources,
    reconcile_missing_dep_overrides,
)
from stellaris_codex.patch.workspace import PatchWorkspace
from stellaris_codex.playsets.mod_records import ModRecordStore, active_fork_upstream_map
from stellaris_codex.playsets.paradox_sync import (
    LauncherDatabaseError,
    SchemaMismatchError,
    has_unapplied_changes,
    import_from_dlc_load,
    import_from_sqlite,
)
from stellaris_codex.playsets.save_content import SaveTokenCache, collect_dlc_vanilla_ids
from stellaris_codex.playsets.saves import CampaignRecordStore
from stellaris_codex.playsets.steam_api import SteamWorkshopClient
from stellaris_codex.playsets.store import PlaysetStore, _atomic_write_json, _slugify_name
from stellaris_codex.playsets.triage import (
    PlaysetTriageStore,
    build_layer_reg_map,
    compute_conflict_fingerprint,
)
from stellaris_codex.validate.baseline import ErrorLogCache
from stellaris_codex.validate.candidates import CandidatesReport
from stellaris_codex.validate.error_log import ErrorBaselineStore
from stellaris_codex.validate.rules import (
    VersionSignal,
    analyze_version_signals,
    extract_game_codename,
)
from stellaris_codex.validate.script_check import ScriptDocReport
from stellaris_codex.validate.script_impact import ScriptImpactReport
from stellaris_codex.vanilla_snapshots import VanillaSnapshotStore


logger = logging.getLogger(__name__)
SERVER_INSTANCE_ID: str = secrets.token_hex(16)


@dataclass
class IndexingProgress:
    state: Literal["idle", "indexing", "ready", "error"] = "idle"
    phase: Literal["idle", "descriptors", "vanilla", "mods", "resolving", "ready", "error"] = "idle"
    completed_layers: int = 0
    total_layers: int = 0
    current_layer_name: str = ""
    started_at: float | None = None
    elapsed_ms: int = 0
    error: str | None = None


class CodexState:
    """In-memory application state coordinating descriptors, playsets, caches, and WorldIndex."""

    def __init__(
        self,
        paths: StellarisPaths | None = None,
        data_root: Path | None = None,
        force_rebuild: bool = False,
        defer_index: bool = False,
        index_pause_event: threading.Event | None = None,
        target_game_version: str | None = None,
        read_only: bool = False,
        auto_snapshot_vanilla: bool | None = None,
    ) -> None:
        self.data_root: Path = resolve_data_root(data_root)
        self.paths: StellarisPaths = (
            paths if paths is not None else discover_paths(data_root=self.data_root)
        )
        self.read_only: bool = read_only
        self.auto_snapshot_vanilla: bool = (
            bool(defer_index and not read_only)
            if auto_snapshot_vanilla is None
            else bool(auto_snapshot_vanilla and not read_only)
        )
        self.playsets_dir: Path = self.data_root / "playsets"
        self.cache_dir: Path = default_cache_dir(self.data_root)
        self.state_file: Path = self.cache_dir / "active_playset.json"
        self._readonly_playset: Playset | None = None

        if not self.read_only:
            self._sweep_stale_tmp_files()

        self.store = PlaysetStore(self.playsets_dir)
        self.triage_store = PlaysetTriageStore(self.playsets_dir, read_only=self.read_only)
        self.error_baseline_store = ErrorBaselineStore(self.playsets_dir, read_only=self.read_only)
        self.record_store = ModRecordStore(self.data_root, read_only=self.read_only)
        self.campaign_store = CampaignRecordStore(self.data_root)
        self.vanilla_snapshot_store = VanillaSnapshotStore(self.data_root, read_only=self.read_only)
        self._vanilla_snapshot_thread: threading.Thread | None = None
        self._digest_cache: DigestCache = {}
        self.workspace = PatchWorkspace(self.data_root / "codex_patches")
        self.external_patch_store = ExternalPatchStore(self.data_root, read_only=self.read_only)
        self.steam_client = SteamWorkshopClient(self.cache_dir / "steam_meta.json")
        self._version_signal_memo: tuple[
            dict[str, dict[str, Any]] | None, dict[tuple[Any, ...], VersionSignal]
        ] = (None, {})
        self._lock = threading.RLock()
        self._progress_lock = threading.Lock()

        self.progress = IndexingProgress()
        self._has_ready_index: bool = False
        self._pending_reindex: bool = False
        self._pending_reindex_full: bool = False
        self._pending_reindex_sync_workshop: bool = False
        self._index_pause_event: threading.Event | None = index_pause_event

        self.descriptors: list[ModDescriptor] = []
        self.descriptor_map: dict[str, ModDescriptor] = {}
        self.vanilla_manifest: LayerManifest | None = None
        self.mod_manifests: dict[str, LayerManifest] = {}
        self.manifest_warnings: list[str] = []
        self._vanilla_manifest_warnings: list[str] = []
        self.last_workshop_sync: WorkshopSyncResult | None = None
        self.workshop_sync_warnings: list[str] = []
        self.frozen_snapshot_warnings: list[str] = []
        self.frozen_root_notice: str | None = None
        self.acf_installed_times: dict[str, int] = {}
        self.acf_latest_times: dict[str, int] = {}

        self.active_slug: str | None = None
        self.target_game_version: str | None = None
        if target_game_version is not None:
            self.target_game_version = normalize_target_game_version(target_game_version)
        else:
            saved_ui = self._load_ui_state()
            raw_target = saved_ui.get("target_game_version")
            if isinstance(raw_target, str) and raw_target.strip():
                try:
                    self.target_game_version = normalize_target_game_version(raw_target)
                except ValueError:
                    self.target_game_version = None

        self.world_index: WorldIndex = WorldIndex(layers=[], active_files={}, conflicts=[])
        self.candidates_report: CandidatesReport | None = None
        self._candidates_epoch: int = 0
        self.script_impact_report: ScriptImpactReport | None = None
        self._script_impact_epoch: int = 0
        self.script_doc_report: ScriptDocReport | None = None
        self._script_doc_epoch: int = 0
        self.game_update_report: dict[str, Any] | None = None
        self._game_update_epoch: int = 0
        self.loca_store: LocaStore | None = None
        self.tech_graph: TechGraph | None = None
        self._catalog_epoch: int = 0
        self.error_log_cache: ErrorLogCache | None = None
        # Steam items, descriptors and mod records that the suggestion bundles were computed from.
        self.suggestions_cache: tuple[Any, Any, Any, dict[str, Any]] | None = None
        self._auto_disable_event: tuple[int, str | None, list[dict[str, Any]]] = (0, None, [])
        self.save_token_cache = SaveTokenCache(max_entries=4)
        self._dlc_vanilla_ids_cache: tuple[Path | None, dict[str, frozenset[str]], list[str]] | None = None

        self._maybe_sync_workshop_descriptors()
        self.manifest_warnings = list(self.workshop_sync_warnings)
        self._refresh_descriptors()
        self._load_acf_times()
        self._unreadable_files: list[Path] = []
        self._startup_warnings: list[str] = []
        self._init_active_playset()
        if target_game_version is not None:
            self._save_ui_state()
        if defer_index:
            self.start_background_reindex(full=force_rebuild, sync_workshop=False)
        else:
            self.reindex(full=force_rebuild, sync_workshop=False)

    def _sweep_stale_tmp_files(self) -> None:
        if self.data_root.is_dir():
            for tmp_file in self.data_root.glob(".mod_records.json.*.tmp"):
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    pass
        if self.paths.user_dir is not None:
            sweep_stale_fork_partials(self.paths.user_dir / "mod")
        if not self.cache_dir.is_dir():
            return
        for tmp_file in self.cache_dir.glob("*.tmp"):
            try:
                tmp_file.unlink(missing_ok=True)
            except OSError:
                pass

    def load_acyclic_links_safe(self) -> tuple[dict[str, tuple[str, ...]], list[str]]:
        return self.record_store.load_acyclic_links_safe()

    def active_fork_upstream_map_for_playset(self, playset: Playset | None) -> dict[str, str]:
        if playset is None:
            return {}
        try:
            loaded = self.record_store.load()
        except Exception:
            return {}
        return active_fork_upstream_map(playset, loaded.records)

    def is_indexing(self) -> bool:
        with self._progress_lock:
            return self.progress.state == "indexing"

    def has_ready_index(self) -> bool:
        with self._progress_lock:
            return self._has_ready_index

    def indexing_payload(self) -> dict[str, Any]:
        with self._progress_lock:
            elapsed = self.progress.elapsed_ms
            if self.progress.state == "indexing" and self.progress.started_at is not None:
                elapsed = max(0, int((time.monotonic() - self.progress.started_at) * 1000))
            return {
                "state": self.progress.state,
                "phase": self.progress.phase,
                "completed_layers": self.progress.completed_layers,
                "total_layers": self.progress.total_layers,
                "current_layer_name": self.progress.current_layer_name,
                "elapsed_ms": elapsed,
                "error": self.progress.error,
            }

    def start_background_reindex(self, full: bool = False, *, sync_workshop: bool = True) -> bool:
        with self._progress_lock:
            if self.progress.state == "indexing":
                self._pending_reindex = True
                self._pending_reindex_full = self._pending_reindex_full or bool(full)
                self._pending_reindex_sync_workshop = self._pending_reindex_sync_workshop or bool(sync_workshop)
                return False
            self._pending_reindex = False
            self._pending_reindex_full = False
            self._pending_reindex_sync_workshop = False
            self.progress = IndexingProgress(
                state="indexing",
                phase="descriptors",
                completed_layers=0,
                total_layers=0,
                current_layer_name="Discovering mods",
                started_at=time.monotonic(),
                elapsed_ms=0,
                error=None,
            )
        worker = threading.Thread(
            target=self._background_reindex_worker,
            args=(full, sync_workshop),
            daemon=True,
            name="codex-reindex",
        )
        worker.start()
        return True

    def start_background_vanilla_snapshot(self) -> bool:
        if not self.auto_snapshot_vanilla or self.vanilla_snapshot_store.is_capturing():
            return False
        existing = self._vanilla_snapshot_thread
        if existing is not None and existing.is_alive():
            return False
        worker = threading.Thread(
            target=self._run_vanilla_snapshot_capture,
            daemon=True,
            name="codex-vanilla-snapshot",
        )
        self._vanilla_snapshot_thread = worker
        worker.start()
        return True

    def _run_vanilla_snapshot_capture(self) -> None:
        try:
            with self._lock:
                game_dir = self.paths.game_dir
                user_dir = self.paths.user_dir
                vanilla_manifest = self.vanilla_manifest
            result = self.vanilla_snapshot_store.ensure_snapshot(
                game_dir,
                user_dir,
                vanilla_manifest=vanilla_manifest,
                paradox_status_fn=resolve_paradox_status_fn(),
            )
            if result.status in ("created", "upgraded_script_docs"):
                logger.info(
                    "Vanilla snapshot %s: %s",
                    result.snapshot_id or "unknown",
                    result.status,
                )
        except Exception as exc:
            logger.warning("Background vanilla snapshot capture failed: %s", exc, exc_info=True)

    def _background_reindex_worker(self, full: bool, sync_workshop: bool = True) -> None:
        cur_full = full
        cur_sync = sync_workshop
        while True:
            try:
                self.reindex(full=cur_full, log_stderr=False, sync_workshop=cur_sync)
            except Exception:
                # Error state and message are already recorded in self.progress by reindex().
                logger.exception("Background index build failed")
                return
            with self._progress_lock:
                if not self._pending_reindex:
                    break
                cur_full = self._pending_reindex_full
                cur_sync = self._pending_reindex_sync_workshop
                self._pending_reindex = False
                self._pending_reindex_full = False
                self._pending_reindex_sync_workshop = False
                self.progress = IndexingProgress(
                    state="indexing",
                    phase="descriptors",
                    completed_layers=0,
                    total_layers=0,
                    current_layer_name="Discovering mods",
                    started_at=time.monotonic(),
                    elapsed_ms=0,
                    error=None,
                )
        self.start_background_vanilla_snapshot()

    def effective_game_version(self) -> GameVersionInfo | None:
        installed = self.paths.game_version
        if self.target_game_version is None:
            return installed
        parts = self.target_game_version.split(".")
        major_minor = f"{parts[0]}.{parts[1]}"
        if installed is not None and installed.mods_compatibility_version == major_minor:
            return GameVersionInfo(
                version=installed.version,
                raw_version=self.target_game_version if len(parts) == 3 else installed.raw_version,
                mods_compatibility_version=major_minor,
            )
        return GameVersionInfo(
            version=f"Target v{self.target_game_version}",
            raw_version=self.target_game_version,
            mods_compatibility_version=major_minor,
        )

    def _compat_version(self) -> str | None:
        eff = self.effective_game_version()
        if eff is not None:
            return eff.mods_compatibility_version or None
        return None

    def available_target_versions(self) -> list[str]:
        versions: set[str] = set(_COMMON_TARGET_VERSIONS)
        if self.paths.game_version and self.paths.game_version.mods_compatibility_version:
            versions.add(self.paths.game_version.mods_compatibility_version)
        if self.target_game_version:
            parts = self.target_game_version.split(".")
            versions.add(f"{parts[0]}.{parts[1]}")
        for d in self.descriptors:
            if not d.supported_version:
                continue
            cleaned = d.supported_version.strip().lstrip("vV")
            m = re.match(r"^(\d+)\.(\d+)", cleaned)
            if m:
                versions.add(f"{int(m.group(1))}.{int(m.group(2))}")

        def _ver_key(v: str) -> tuple[int, int]:
            p = v.split(".")
            return (int(p[0]), int(p[1]))

        return sorted(versions, key=_ver_key, reverse=True)

    def set_target_game_version(self, value: str | None) -> None:
        normalized = normalize_target_game_version(value)
        with self._lock:
            self.target_game_version = normalized
            self._save_ui_state()
            compat = self._compat_version()
            for desc in self.descriptors:
                desc.version_status = classify_supported_version(desc.supported_version, compat)
            self.resolve_active()

    def _refresh_manifest_warnings(self) -> None:
        self.manifest_warnings = [*self.workshop_sync_warnings, *self._vanilla_manifest_warnings]

    def _maybe_sync_workshop_descriptors(self) -> None:
        try:
            self.sync_workshop()
        except HTTPException as exc:
            self.workshop_sync_warnings = (
                ["Skipped Steam Workshop descriptor sync because Stellaris or Paradox Launcher is running."]
                if exc.status_code == 409
                else []
            )

    def sync_workshop(self) -> WorkshopSyncResult:
        """Sync the Workshop descriptors, or raise the HTTP error that says why it cannot run."""
        if self.read_only:
            raise HTTPException(
                status_code=403, detail="Workshop sync is disabled in read-only mode."
            )
        if self.paths.user_dir is None or not self.paths.user_dir.is_dir():
            raise HTTPException(status_code=400, detail="Stellaris user_dir is not configured.")
        if self.paths.workshop_dir is None or not self.paths.workshop_dir.is_dir():
            raise HTTPException(
                status_code=400,
                detail="Stellaris workshop_dir is not configured or not found on disk.",
            )
        if resolve_paradox_status_fn()().get("blocked_apply"):
            raise HTTPException(
                status_code=409,
                detail="Cannot sync Workshop descriptors while Stellaris or Paradox Launcher is running.",
            )
        result = sync_workshop_descriptors(
            self.paths.user_dir,
            self.paths.workshop_dir,
            appworkshop_acf=self.paths.appworkshop_acf,
            backup_root=self.data_root / "backups" / "workshop_sync",
        )
        self.last_workshop_sync = result
        self.workshop_sync_warnings = list(result.warnings)
        return result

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
        self.acf_installed_times, self.acf_latest_times = parse_acf_workshop_times(
            self.paths.appworkshop_acf
        )

    def _load_ui_state(self) -> dict[str, Any]:
        if not self.state_file.is_file():
            return {}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _save_ui_state(self) -> None:
        if self.read_only:
            return
        _atomic_write_json(
            self.state_file,
            {
                "active_slug": self.active_slug,
                "target_game_version": self.target_game_version,
            },
        )

    def _save_active_slug(self, slug: str | None) -> None:
        self.active_slug = slug
        if slug is not None or self.target_game_version is not None:
            self._save_ui_state()

    def _load_saved_active_slug(self) -> str | None:
        data = self._load_ui_state()
        slug = data.get("active_slug")
        return str(slug) if slug else None

    def _init_active_playset(self) -> None:
        existing = self.store.list_playsets()
        if not existing and self.paths.user_dir is not None and self.paths.user_dir.is_dir():
            imported: Playset | None = None
            try:
                imported = import_from_sqlite(self.paths.user_dir)
            except LauncherDatabaseError as exc:
                # A damaged launcher database must not stop Codex from starting: fall back to dlc_load.json.
                logger.warning("Could not import the launcher playset: %s", exc)
                self._startup_warnings.append(
                    f"Your first playset was not imported from the Paradox Launcher. {exc}"
                )
                imported = None
            except (FileNotFoundError, ValueError, SchemaMismatchError, OSError):
                imported = None

            if imported is None:
                try:
                    imported = import_from_dlc_load(self.paths.user_dir, name="Active Paradox Load Order", slug="default")
                except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError):
                    imported = None

            if imported is not None:
                imported.slug = self._unique_slug(imported.slug)  # a damaged file may hold it
                if self.read_only:
                    self._readonly_playset = imported
                    self.active_slug = imported.slug
                else:
                    self.store.save_playset(imported)
                    self._save_active_slug(imported.slug)
                return

        saved_slug = self._load_saved_active_slug()
        slugs = {ps.slug for ps in existing}
        if saved_slug and saved_slug in slugs:
            self.active_slug = saved_slug
        elif existing:
            if self.read_only:
                self.active_slug = existing[0].slug
            else:
                self._save_active_slug(existing[0].slug)
        else:
            self.active_slug = None

    def get_active_playset(self) -> Playset | None:
        if self.active_slug is None:
            return None
        if self.read_only and self._readonly_playset is not None and self.active_slug == self._readonly_playset.slug:
            return self._readonly_playset
        try:
            return self.store.get_playset(self.active_slug)
        except (FileNotFoundError, ValueError):
            return None

    def _unique_slug(self, base_name: str, requested_slug: str | None = None) -> str:
        if requested_slug is not None:
            slug = _validate_slug_or_400(requested_slug)
            if self._playset_file_exists(slug):
                raise HTTPException(status_code=409, detail=f"Playset already exists: {slug}")
            return slug
        base = _slugify_name(base_name)
        if not self._playset_file_exists(base):
            return base
        idx = 2
        while self._playset_file_exists(f"{base}-{idx}"):
            idx += 1
        return f"{base}-{idx}"

    def _playset_file_exists(self, slug: str) -> bool:
        # Ask the disk, not `list_playsets`: that skips damaged files, which must not be overwritten.
        return (self.playsets_dir / f"{slug}.json").exists()

    def invalidate_candidates(self) -> None:
        self.candidates_report = None
        self._candidates_epoch += 1

    def invalidate_script_impact(self) -> None:
        self.script_impact_report = None
        self._script_impact_epoch += 1

    def invalidate_script_docs(self) -> None:
        self.script_doc_report = None
        self._script_doc_epoch += 1

    def invalidate_game_update(self) -> None:
        self.game_update_report = None
        self._game_update_epoch += 1

    def invalidate_catalog(self) -> None:
        self.loca_store = None
        self.tech_graph = None
        self._catalog_epoch += 1

    def get_dlc_vanilla_ids_for(
        self, game_dir: Path | None
    ) -> tuple[dict[str, frozenset[str]], list[str]]:
        """Return cached per-category DLC object IDs for ``game_dir`` without acquiring ``_lock``."""
        cached = self._dlc_vanilla_ids_cache
        if cached is not None and cached[0] == game_dir:
            return cached[1], list(cached[2])
        dlc_ids, warnings = collect_dlc_vanilla_ids(game_dir)
        self._dlc_vanilla_ids_cache = (game_dir, dlc_ids, list(warnings))
        return dlc_ids, list(warnings)

    def get_loca_store(self) -> LocaStore:
        with self._lock:
            if self.loca_store is not None:
                return self.loca_store
            epoch = self._catalog_epoch
            world_index = self.world_index
        built = build_loca_store(world_index)
        with self._lock:
            if self._catalog_epoch == epoch:
                if self.loca_store is None:
                    self.loca_store = built
                return self.loca_store
        return built

    def get_tech_graph(self) -> TechGraph:
        loca = self.get_loca_store()
        with self._lock:
            if self.tech_graph is not None:
                return self.tech_graph
            epoch = self._catalog_epoch
            world_index = self.world_index
        built = build_tech_graph(world_index, loca)
        with self._lock:
            if self._catalog_epoch == epoch:
                if self.tech_graph is None:
                    self.tech_graph = built
                return self.tech_graph
        return built

    def active_frozen_refs(self, playset: Playset | None = None) -> dict[str, str]:
        ps = playset if playset is not None else self.get_active_playset()
        if ps is None:
            return {}
        return {
            it.registry_id: it.frozen_ref
            for it in ps.items
            if it.type == "mod" and it.frozen_ref
        }

    def effective_descriptors_for_playset(
        self, playset: Playset | None
    ) -> tuple[dict[str, ModDescriptor], list[str]]:
        store_root, notice = resolve_frozen_root(self.data_root)
        self.frozen_root_notice = notice
        return resolve_descriptors_for_playset(
            playset,
            self.descriptor_map,
            store_root,
            compat_version=self._compat_version(),
        )

    def _maybe_auto_disable_missing_dep_patches(self) -> list[dict[str, Any]]:
        if self.read_only or self.active_slug is None or self.paths.user_dir is None:
            return []
        try:
            ps = self.store.get_playset(self.active_slug)
            if ps.finalized:
                return []
            effective_descriptors, _ = self.effective_descriptors_for_playset(ps)
            if not effective_descriptors:
                return []
            try:
                steam_items = self.steam_client.cached_items()
            except Exception:
                steam_items = None
            prev_overrides = list(ps.missing_dep_override_patch_ids)
            fork_upstream_map = self.active_fork_upstream_map_for_playset(ps)
            disabled = auto_disable_patches_with_missing_sources(
                ps.items,
                effective_descriptors,
                self.workspace,
                user_dir=self.paths.user_dir,
                explicitly_enabled_patch_ids=prev_overrides,
                steam_items_cache=steam_items,
                fork_upstream_map=fork_upstream_map,
                external_store=self.external_patch_store,
            )
            new_overrides = reconcile_missing_dep_overrides(
                ps.items,
                effective_descriptors,
                self.workspace,
                prev_overrides,
                user_dir=self.paths.user_dir,
                fork_upstream_map=fork_upstream_map,
                external_store=self.external_patch_store,
            )
            overrides_changed = new_overrides != prev_overrides
            if overrides_changed:
                ps.missing_dep_override_patch_ids = new_overrides
            if disabled:
                ts = _utc_now_iso()
                ps.updated_at = ts
                self.store.save_playset(ps)
                dicts = [d.to_dict() for d in disabled]
                self._auto_disable_event = (self._auto_disable_event[0] + 1, ts, dicts)
                return dicts
            if overrides_changed:
                self.store.save_playset(ps, create_auto_snapshot=False)
            return []
        except Exception as exc:
            logger.warning("Auto-disable missing patch deps check failed: %s", exc)
            return []

    def _reindex_unlocked(
        self,
        full: bool = False,
        *,
        report_progress: bool = True,
        log_stderr: bool = True,
        sync_workshop: bool = True,
        invalidate_mods: Iterable[str] | None = None,
    ) -> None:
        if report_progress:
            with self._progress_lock:
                if self.progress.state != "indexing" or self.progress.started_at is None:
                    self.progress = IndexingProgress(
                        state="indexing",
                        phase="descriptors",
                        completed_layers=0,
                        total_layers=0,
                        current_layer_name="Discovering mods",
                        started_at=time.monotonic(),
                        elapsed_ms=0,
                        error=None,
                    )
                else:
                    self.progress.phase = "descriptors"
                    self.progress.current_layer_name = "Discovering mods"

        if self._index_pause_event is not None:
            self._index_pause_event.wait(timeout=10.0)

        try:
            if sync_workshop:
                self._maybe_sync_workshop_descriptors()
            if self.paths.game_dir is not None and self.paths.game_dir.is_dir():
                detected_version = read_game_version(self.paths.game_dir)
                if detected_version is not None:
                    self.paths = replace(self.paths, game_version=detected_version)
            self._refresh_descriptors()
            self._maybe_auto_disable_missing_dep_patches()
            self._load_acf_times()
            invalidate_set = frozenset(invalidate_mods) if invalidate_mods is not None else None
            if full:
                self.vanilla_manifest = None
                self.mod_manifests.clear()
                self._digest_cache.clear()
            elif invalidate_set is None:
                self.mod_manifests.clear()
            else:
                for reg_id in invalidate_set:
                    self.mod_manifests.pop(reg_id, None)
                    prefix = f"{reg_id}@frozen:"
                    for cached_key in [k for k in self.mod_manifests if k.startswith(prefix)]:
                        self.mod_manifests.pop(cached_key, None)

            if full or invalidate_set is None or self.vanilla_manifest is None:
                self._vanilla_manifest_warnings = []
                self._refresh_manifest_warnings()
                if report_progress:
                    with self._progress_lock:
                        self.progress.phase = "vanilla"
                        self.progress.current_layer_name = "Stellaris (Vanilla)"
                    if log_stderr:
                        print("[codex] Indexing vanilla...", file=sys.stderr)

                if self.paths.game_dir is not None and self.paths.game_dir.is_dir():
                    manifest, warns = build_or_load_layer_manifest(
                        self.cache_dir,
                        layer_key="vanilla",
                        root_path=self.paths.game_dir,
                        archive_path=None,
                        force_rebuild=full,
                        **({"write_cache": False} if self.read_only else {}),
                    )
                    self.vanilla_manifest = manifest
                    self._vanilla_manifest_warnings = list(warns)
                    self._refresh_manifest_warnings()
                else:
                    self.vanilla_manifest = LayerManifest(layer_key="vanilla", source_kind="dir")
            else:
                self._refresh_manifest_warnings()

            self.resolve_active(
                force_rebuild=full,
                force_rebuild_mods=invalidate_set or frozenset(),
                report_progress=report_progress,
                log_stderr=log_stderr,
            )
        except Exception as exc:
            if report_progress:
                with self._progress_lock:
                    started = self.progress.started_at
                    elapsed = max(0, int((time.monotonic() - started) * 1000)) if started is not None else 0
                    self.progress.state = "error"
                    self.progress.phase = "error"
                    self.progress.elapsed_ms = elapsed
                    self.progress.error = str(exc)
            raise

        if report_progress:
            with self._progress_lock:
                started = self.progress.started_at
                elapsed = max(0, int((time.monotonic() - started) * 1000)) if started is not None else 0
                self.progress.state = "ready"
                self.progress.phase = "ready"
                self.progress.elapsed_ms = elapsed
                self.progress.error = None
                self._has_ready_index = True
            if log_stderr:
                print(f"[codex] Index ready ({elapsed} ms)", file=sys.stderr)

    def reindex(self, full: bool = False, *, log_stderr: bool = True, sync_workshop: bool = True) -> None:
        with self._lock:
            self._reindex_unlocked(
                full=full,
                report_progress=True,
                log_stderr=log_stderr,
                sync_workshop=sync_workshop,
            )

    def resolve_active(
        self,
        force_rebuild: bool = False,
        *,
        force_rebuild_mods: frozenset[str] = frozenset(),
        report_progress: bool = False,
        log_stderr: bool = False,
    ) -> WorldIndex:
        with self._lock:
            if force_rebuild:
                self._digest_cache.clear()
            if self.vanilla_manifest is None:
                if self.paths.game_dir is not None and self.paths.game_dir.is_dir():
                    manifest, warns = build_or_load_layer_manifest(
                        self.cache_dir,
                        layer_key="vanilla",
                        root_path=self.paths.game_dir,
                        archive_path=None,
                        force_rebuild=force_rebuild,
                        **({"write_cache": False} if self.read_only else {}),
                    )
                    self.vanilla_manifest = manifest
                    self._vanilla_manifest_warnings = list(warns)
                    self._refresh_manifest_warnings()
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
            effective_map, frozen_warnings = self.effective_descriptors_for_playset(active_ps)
            self.frozen_snapshot_warnings = list(frozen_warnings)
            resolve_warnings: list[str] = list(frozen_warnings)
            enabled_entries: list[tuple[ModDescriptor, str]] = []
            if active_ps is not None:
                for item in active_ps.items:
                    if item.type != "mod" or not item.enabled or not item.registry_id:
                        continue
                    desc = effective_map.get(item.registry_id)
                    if desc is None:
                        if not item.frozen_ref:
                            resolve_warnings.append(
                                f"Missing descriptor for enabled mod: {item.registry_id}"
                            )
                        continue
                    cache_key = layer_cache_key(item.registry_id, item.frozen_ref)
                    enabled_entries.append((desc, cache_key))

            needed_mods = [
                desc
                for desc, cache_key in enabled_entries
                if force_rebuild
                or desc.registry_id in force_rebuild_mods
                or cache_key in force_rebuild_mods
                or cache_key not in self.mod_manifests
            ]
            if report_progress:
                with self._progress_lock:
                    self.progress.phase = "mods"
                    self.progress.completed_layers = 0
                    self.progress.total_layers = len(needed_mods)
                    self.progress.current_layer_name = needed_mods[0].name if needed_mods else ""
                if log_stderr and needed_mods:
                    print(f"[codex] Indexing {len(needed_mods)} mod(s)...", file=sys.stderr)

            for layer_idx, (desc, cache_key) in enumerate(enabled_entries, start=1):
                mod_force = (
                    force_rebuild
                    or desc.registry_id in force_rebuild_mods
                    or cache_key in force_rebuild_mods
                )
                if mod_force or cache_key not in self.mod_manifests:
                    if report_progress:
                        with self._progress_lock:
                            self.progress.current_layer_name = desc.name
                    manifest, warns = build_or_load_layer_manifest(
                        self.cache_dir,
                        layer_key=cache_key,
                        root_path=desc.path,
                        archive_path=desc.archive,
                        force_rebuild=mod_force,
                        **({"write_cache": False} if self.read_only else {}),
                    )
                    self.mod_manifests[cache_key] = manifest
                    resolve_warnings.extend(warns)
                    if report_progress:
                        with self._progress_lock:
                            self.progress.completed_layers += 1
                else:
                    manifest = self.mod_manifests[cache_key]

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

            if report_progress:
                with self._progress_lock:
                    self.progress.phase = "resolving"
                    self.progress.current_layer_name = "Finalizing mod index"
                if log_stderr:
                    print("[codex] Finalizing mod index...", file=sys.stderr)

            new_index = resolve_world_index(
                layers,
                compat_version=self._compat_version(),
                digest_cache=self._digest_cache,
            )
            new_index.parse_warnings.extend(resolve_warnings)
            self.world_index = new_index
            self.invalidate_candidates()
            self.invalidate_script_impact()
            self.invalidate_script_docs()
            self.invalidate_game_update()
            self.invalidate_catalog()
            return self.world_index

    def status_payload(self) -> dict[str, Any]:
        # Read the indexing state BEFORE the world index. reindex() swaps in the new
        # world index and only then marks itself "ready", so reading in this order
        # means a "ready" status never comes with the previous (possibly empty) index.
        indexing = self.indexing_payload()
        lock_acquired = self._lock.acquire(blocking=not self.is_indexing())
        try:
            active_ps = self.get_active_playset()
            world_index = self.world_index
            descriptors = list(self.descriptors)
            manifest_warnings = list(self.manifest_warnings)
            triage_warnings = list(self.triage_store.last_warnings)
            eff_version = self.effective_game_version()
            installed_version = self.paths.game_version
            target_version = self.target_game_version
            avail_versions = self.available_target_versions()
            last_sync = self.last_workshop_sync
            frozen_snapshot_warnings = list(self.frozen_snapshot_warnings)
            frozen_root_notice = self.frozen_root_notice
            auto_disable_seq, auto_disable_at, auto_disabled_patches = self._auto_disable_event
            accepted_map = (
                self.triage_store.accepted_conflicts_map(active_ps.slug)
                if active_ps is not None
                else {}
            )
            # Only under the lock: on Windows a save fails while its file is open for reading.
            if lock_acquired:
                self._unreadable_files = [
                    *self.store.unreadable_files(),
                    *self.workspace.unreadable_patches(),
                ]
            unreadable = self._unreadable_files
        finally:
            if lock_acquired:
                self._lock.release()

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
        layer_reg_map = build_layer_reg_map(world_index.layers)
        non_identical_mod_conflicts = 0
        accepted_mod_conflicts = 0
        accepted_conflicts_total = 0

        for c in world_index.conflicts:
            if c.scope in scope_counts:
                scope_counts[c.scope] += 1
            is_accepted = bool(accepted_map) and (
                compute_conflict_fingerprint(c, layer_reg_map) in accepted_map
            )
            if is_accepted:
                accepted_conflicts_total += 1
            if c.scope == "mod_conflict" and not c.identical:
                non_identical_mod_conflicts += 1
                if is_accepted:
                    accepted_mod_conflicts += 1

        unreviewed_mod_conflicts = non_identical_mod_conflicts - accepted_mod_conflicts

        game_version_drift_warning: str | None = None
        if (
            active_ps is not None
            and active_ps.finalized
            and active_ps.finalized_game_version
            and installed_version is not None
        ):
            installed_raw = installed_version.raw_version or installed_version.version
            if installed_raw and active_ps.finalized_game_version != installed_raw:
                game_version_drift_warning = (
                    f"Active playset '{active_ps.name}' was finalized on Stellaris "
                    f"{active_ps.finalized_game_version}, but Stellaris {installed_raw} is installed."
                )

        last_apply_skipped_frozen = load_skipped_frozen_items(self.data_root)

        warnings: list[str] = []
        seen_w: set[str] = set()
        for w in [
            *(w for d in descriptors for w in d.parse_warnings),
            *manifest_warnings,
            *frozen_snapshot_warnings,
            *([frozen_root_notice] if frozen_root_notice else []),
            *([game_version_drift_warning] if game_version_drift_warning else []),
            *world_index.parse_warnings,
            *triage_warnings,
            *self.paths.errors,
            *self._startup_warnings,
            *(f"Skipped unreadable file {path}; it was left as it is." for path in unreadable),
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
                "unused_data_notice": self.paths.unused_data_notice,
            },
            "game_version": asdict(eff_version) if eff_version else None,
            "installed_game_version": asdict(installed_version) if installed_version else None,
            "target_game_version": target_version,
            "available_target_versions": avail_versions,
            "active_playset_slug": active_ps.slug if active_ps else None,
            "active_playset_name": active_ps.name if active_ps else None,
            "has_unapplied_changes": unapplied,
            "active_mods": max(0, len(world_index.layers) - 1),
            "total_mods": len(descriptors),
            "layer_count": len(world_index.layers),
            "file_count": len(world_index.active_files),
            "object_count": world_index.object_count,
            "mod_conflicts": scope_counts["mod_conflict"],
            "non_identical_mod_conflicts": non_identical_mod_conflicts,
            "accepted_mod_conflicts": accepted_mod_conflicts,
            "unreviewed_mod_conflicts": unreviewed_mod_conflicts,
            "accepted_conflicts_total": accepted_conflicts_total,
            "vanilla_overrides": scope_counts["vanilla_override"],
            "vanilla_wins": scope_counts["vanilla_wins"],
            "additive_merges": scope_counts["additive_merge"],
            "duplicate_ok": scope_counts["duplicate_ok"],
            "parse_warnings": warnings,
            "indexing": indexing,
            "last_workshop_sync": asdict(last_sync) if last_sync is not None else None,
            "auto_disabled_patches": list(auto_disabled_patches),
            "auto_disable_seq": auto_disable_seq,
            "auto_disable_at": auto_disable_at,
            "frozen_snapshot_warnings": frozen_snapshot_warnings,
            "frozen_root_notice": frozen_root_notice,
            "game_version_drift_warning": game_version_drift_warning,
            "last_apply_skipped_frozen": last_apply_skipped_frozen,
            "instance_id": SERVER_INSTANCE_ID,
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

    def _version_signal_for(
        self,
        desc: ModDescriptor,
        steam_items: dict[str, dict[str, Any]],
        game_version: GameVersionInfo | None,
    ) -> VersionSignal:
        steam_ref, cache = self._version_signal_memo
        if steam_items is not steam_ref:
            cache = {}
            self._version_signal_memo = (steam_items, cache)
        compat_version = game_version.mods_compatibility_version if game_version else None
        codename = extract_game_codename(game_version)
        key = (desc.registry_id, compat_version, codename, desc.supported_version, desc.name)
        cached = cache.get(key)
        if cached is not None:
            return cached
        steam_entry = steam_items.get(desc.remote_file_id) if desc.remote_file_id else None
        sig = analyze_version_signals(desc, game_version, steam_entry)
        cache[key] = sig
        return sig

    def _serialize_mod(
        self,
        desc: ModDescriptor,
        steam_items: dict[str, dict[str, Any]],
        win_count: int,
        loss_count: int,
        include_description: bool = False,
    ) -> dict[str, Any]:
        sig = self._version_signal_for(desc, steam_items, self.effective_game_version())
        return build_mod_summary_payload(
            desc,
            user_dir=self.paths.user_dir,
            acf_installed_times=self.acf_installed_times,
            acf_latest_times=self.acf_latest_times,
            steam_items=steam_items,
            win_count=win_count,
            loss_count=loss_count,
            include_description=include_description,
            version_signal=sig,
        )
