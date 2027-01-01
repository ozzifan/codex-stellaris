"""Shared error.log capture, baseline resolution, and diff report helpers."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from fastapi import HTTPException

from stellaris_codex.api.deps import resolve_paradox_status_fn
from stellaris_codex.api.state import CodexState
from stellaris_codex.frozen_refs import map_dlc_or_launcher_id
from stellaris_codex.model.types import ModDescriptor, Playset
from stellaris_codex.patch.workspace import GitUnavailableError
from stellaris_codex.validate.baseline import ErrorLogCache, parse_error_log_cached
from stellaris_codex.validate.error_log import (
    CompareMode,
    ErrorBaselineSlot,
    ErrorBaselineStore,
    ErrorLogWarning,
    aggregate_with_disk_roots,
    build_baseline_slot,
    build_disk_roots,
    classify_error_log_entries,
    compute_staleness_warnings,
    diff_error_log_report,
    read_session_game_version,
)

logger = logging.getLogger(__name__)
_parse_lock = threading.Lock()


def _enabled_mod_ids(playset: Playset) -> list[str]:
    return [
        item.registry_id
        for item in playset.items
        if item.type == "mod" and item.enabled and item.registry_id
    ]


def _enabled_mod_pins(playset: Playset) -> dict[str, str]:
    return {
        item.registry_id: item.frozen_ref
        for item in playset.items
        if item.type == "mod" and item.enabled and item.registry_id and item.frozen_ref
    }


def _parse_dlc_enabled_with_pins(
    dlc_enabled: list[str],
) -> tuple[list[str], dict[str, str]]:
    """Reverse-map ``dlc_load.json`` entries into ``(base_ids, frozen_refs)``."""
    base_ids: list[str] = []
    pins: dict[str, str] = {}
    for raw_id in dlc_enabled:
        base_id, frozen_ref = map_dlc_or_launcher_id(raw_id)
        base_ids.append(base_id)
        if frozen_ref is not None:
            pins[base_id] = frozen_ref
    return base_ids, pins


def _stat_file_sig(path: Path) -> tuple[int, int, float] | None:
    """Return `(st_mtime_ns, st_size, st_mtime)` for a regular file, else `None`."""
    try:
        if not path.is_file():
            return None
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_mtime)
    except OSError:
        return None


def resolve_active_baseline(
    store: ErrorBaselineStore,
    playset: Playset | None,
    user_dir: Path | None,
) -> tuple[ErrorBaselineSlot | None, Literal["last_run", "pinned"] | None]:
    """Return the active baseline slot for `playset`, or `(None, None)` on load-order mismatch."""
    if playset is None:
        return None, None
    record = store.load(playset.slug)
    error_log_mtime: float | None = None
    if user_dir is not None:
        sig = _stat_file_sig(Path(user_dir) / "logs" / "error.log")
        if sig is not None:
            error_log_mtime = sig[2]

    warnings = compute_staleness_warnings(user_dir, error_log_mtime, playset, {}, None, ())
    if any(w.code == "load_order_mismatch" for w in warnings):
        return None, None

    if record.pinned is not None:
        return record.pinned, "pinned"
    if record.last_run is not None:
        return record.last_run, "last_run"
    return None, None


def build_slot_from_log_file(
    error_log_path: Path,
    *,
    error_log_cache: ErrorLogCache | None,
    descriptors: Mapping[str, ModDescriptor],
    game_dir: Path | None,
    user_dir: Path | None,
    enabled_mod_ids: Sequence[str],
    fallback_game_version: str | None = None,
) -> tuple[ErrorBaselineSlot, ErrorLogCache]:
    """Parse `error.log`, strip disk roots, and return `(ErrorBaselineSlot, new_cache)`."""
    relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
        error_log_path, cache=error_log_cache
    )
    if not out_cache.raw_groups and relpath_counts:
        relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
            error_log_path, cache=None
        )

    disk_roots = build_disk_roots(descriptors, game_dir, user_dir)
    agg_entries, _ = aggregate_with_disk_roots(out_cache.raw_groups, disk_roots)
    session_gv = read_session_game_version(user_dir, fallback=fallback_game_version)

    slot = build_baseline_slot(
        agg_entries,
        log_mtime_ns=out_cache.mtime_ns,
        log_size=out_cache.size,
        log_mtime_sec=error_log_mtime,
        game_version=session_gv,
        enabled_mod_ids=enabled_mod_ids,
        truncated_groups=out_cache.truncated_groups,
    )
    return slot, out_cache


def warm_error_log_cache(state: CodexState) -> None:
    """Pre-warm `state.error_log_cache` outside `state._lock` (serialized by `_parse_lock`)."""
    with state._lock:
        user_dir = state.paths.user_dir
    if user_dir is None:
        return
    error_log_path = user_dir / "logs" / "error.log"
    if not error_log_path.is_file():
        return
    with _parse_lock:
        with state._lock:
            cache = state.error_log_cache
        relpath_counts, _, out_cache = parse_error_log_cached(error_log_path, cache=cache)
        if not out_cache.raw_groups and relpath_counts:
            _, _, out_cache = parse_error_log_cached(error_log_path, cache=None)
    with state._lock:
        state.error_log_cache = out_cache


def capture_last_run_error_baseline(
    state: CodexState,
    *,
    already_checked_idle: bool = False,
) -> str | None:
    """Best-effort, lock-free capture of the previous run's `error.log` into `last_run`."""
    try:
        # Step A: brief lock snapshot (no process scan).
        with state._lock:
            read_only = state.read_only
            user_dir = state.paths.user_dir
            game_dir = state.paths.game_dir
            active_slug = state.active_slug
            active_ps = state.get_active_playset()
            active_descriptors, _ = state.effective_descriptors_for_playset(active_ps)
            cache = state.error_log_cache
            effective_gv = state.effective_game_version()
            fallback_gv = (
                (effective_gv.raw_version or effective_gv.version or None)
                if effective_gv is not None
                else None
            )
            last_applied = None
            try:
                last_applied = state.campaign_store.load().last_applied
            except Exception as exc:
                logger.warning("Failed to load campaign records for error baseline capture: %s", exc)

        if read_only or user_dir is None:
            return None

        # Step B: outside state._lock — cheap stat/mtime checks first, then process guard, then parse.
        error_log_path = user_dir / "logs" / "error.log"
        dlc_load_path = user_dir / "dlc_load.json"

        err_sig = _stat_file_sig(error_log_path)
        if err_sig is None:
            return None
        dlc_sig = _stat_file_sig(dlc_load_path)
        if dlc_sig is not None and err_sig[2] < dlc_sig[2]:
            return None

        try:
            raw_dlc = json.loads(dlc_load_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(raw_dlc, dict):
            return None
        dlc_enabled = raw_dlc.get("enabled_mods")
        if not isinstance(dlc_enabled, list) or not all(isinstance(x, str) for x in dlc_enabled):
            return None

        dlc_base_ids, dlc_pins = _parse_dlc_enabled_with_pins(dlc_enabled)

        owner_slug: str | None = None
        owner_enabled: list[str] = []
        if (
            last_applied is not None
            and (state.playsets_dir / f"{last_applied.playset_slug}.json").is_file()
            and dlc_base_ids == list(last_applied.enabled_mod_ids)
            and dlc_pins == dict(last_applied.frozen_refs)
        ):
            owner_slug = last_applied.playset_slug
            owner_enabled = list(last_applied.enabled_mod_ids)
        elif active_slug is not None:
            try:
                active_ps = state.store.get_playset(active_slug)
            except (FileNotFoundError, OSError, ValueError):
                return None
            if (
                dlc_base_ids == _enabled_mod_ids(active_ps)
                and dlc_pins == _enabled_mod_pins(active_ps)
            ):
                owner_slug = active_slug
                owner_enabled = list(dlc_base_ids)
            else:
                return None
        else:
            return None

        if owner_slug == active_slug:
            descriptors = active_descriptors
        else:
            with state._lock:
                try:
                    owner_ps = state.store.get_playset(owner_slug)
                except (FileNotFoundError, OSError, ValueError):
                    owner_ps = None
                descriptors, _ = state.effective_descriptors_for_playset(owner_ps)

        existing = state.error_baseline_store.load(owner_slug)
        if (
            existing.last_run is not None
            and existing.last_run.log_mtime_ns == err_sig[0]
            and existing.last_run.log_size == err_sig[1]
        ):
            return None

        if not already_checked_idle and resolve_paradox_status_fn()().get("blocked_apply"):
            return None

        slot, new_cache = build_slot_from_log_file(
            error_log_path,
            error_log_cache=cache,
            descriptors=descriptors,
            game_dir=game_dir,
            user_dir=user_dir,
            enabled_mod_ids=owner_enabled,
            fallback_game_version=fallback_gv,
        )

        # Step C: brief lock commit with re-stat and blocked_apply re-check.
        with state._lock:
            if state.read_only or resolve_paradox_status_fn()().get("blocked_apply"):
                return None
            err_sig_after = _stat_file_sig(error_log_path)
            dlc_sig_after = _stat_file_sig(dlc_load_path)
            if err_sig_after != err_sig or dlc_sig_after != dlc_sig:
                return None
            current = state.error_baseline_store.load(owner_slug)
            if (
                current.last_run is not None
                and current.last_run.log_mtime_ns == err_sig_after[0]
                and current.last_run.log_size == err_sig_after[1]
            ):
                return None
            state.error_log_cache = new_cache
            state.error_baseline_store.save_last_run(owner_slug, slot)
            return owner_slug
    except Exception as exc:
        logger.warning("Failed to capture last_run error.log baseline: %s", exc)
        return None


def build_error_log_report(
    state: CodexState,
    *,
    compare: Literal["auto", "last_run", "pinned", "all"] = "auto",
) -> dict[str, Any]:
    """Build the `ErrorLogReportResponse` payload without holding `state._lock` during parsing."""
    with state._lock:
        playset = state.get_active_playset()
        user_dir = state.paths.user_dir
        game_dir = state.paths.game_dir
        world_index = state.world_index
        descriptors, _ = state.effective_descriptors_for_playset(playset)
        compat_version = state._compat_version()
        effective_gv = state.effective_game_version()
        error_log_cache = state.error_log_cache
        error_baseline_store = state.error_baseline_store
        workspace = state.workspace

    fallback_gv = (
        (effective_gv.raw_version or effective_gv.version or None)
        if effective_gv is not None
        else None
    )

    if playset is None:
        return diff_error_log_report(
            log_available=False,
            playset_slug=None,
            error_log_mtime=None,
            error_log_size=0,
            session_game_version=None,
            compare_mode="all",
            baseline_record=None,
            baseline_slot=None,
            staleness_warnings=(),
            noise_counts={},
            active_items=(),
            knock_on_items=(),
            overridden_items=(),
            world_index=world_index,
            descriptors=descriptors,
            truncated_groups=0,
        )

    record = error_baseline_store.load(playset.slug)
    effective_compare: CompareMode
    baseline_slot: ErrorBaselineSlot | None
    if compare == "auto":
        if record.pinned is not None:
            effective_compare = "pinned"
            baseline_slot = record.pinned
        elif record.last_run is not None:
            effective_compare = "last_run"
            baseline_slot = record.last_run
        else:
            effective_compare = "all"
            baseline_slot = None
    elif compare == "pinned":
        if record.pinned is None:
            raise HTTPException(
                status_code=404,
                detail="No pinned baseline recorded for active playset.",
            )
        effective_compare = "pinned"
        baseline_slot = record.pinned
    elif compare == "last_run":
        if record.last_run is None:
            raise HTTPException(
                status_code=404,
                detail="No last_run baseline recorded for active playset.",
            )
        effective_compare = "last_run"
        baseline_slot = record.last_run
    else:
        effective_compare = "all"
        baseline_slot = None

    error_log_path = user_dir / "logs" / "error.log" if user_dir is not None else None
    if error_log_path is None or not error_log_path.is_file():
        return diff_error_log_report(
            log_available=False,
            playset_slug=playset.slug,
            error_log_mtime=None,
            error_log_size=0,
            session_game_version=None,
            compare_mode=effective_compare,
            baseline_record=record,
            baseline_slot=baseline_slot,
            staleness_warnings=(),
            noise_counts={},
            active_items=(),
            knock_on_items=(),
            overridden_items=(),
            world_index=world_index,
            descriptors=descriptors,
            truncated_groups=0,
        )

    with _parse_lock:
        with state._lock:
            latest_cache = state.error_log_cache or error_log_cache
        relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
            error_log_path, cache=latest_cache
        )
        if not out_cache.raw_groups and relpath_counts:
            relpath_counts, error_log_mtime, out_cache = parse_error_log_cached(
                error_log_path, cache=None
            )
    with state._lock:
        state.error_log_cache = out_cache

    disk_roots = build_disk_roots(descriptors, game_dir, user_dir)
    agg_entries, _ = aggregate_with_disk_roots(out_cache.raw_groups, disk_roots)
    active_items, knock_on_items, overridden_items = classify_error_log_entries(
        agg_entries, world_index, descriptors, compat_version
    )

    patches: list[dict[str, Any]] | None = None
    try:
        patches = workspace.list_patches()
    except (GitUnavailableError, OSError):
        patches = None

    staleness_warnings = compute_staleness_warnings(
        user_dir,
        error_log_mtime,
        playset,
        descriptors,
        patches,
        out_cache.missing_mod_paths,
    )
    if baseline_slot is not None and baseline_slot.truncated_signatures > 0:
        staleness_warnings.append(
            ErrorLogWarning(
                code="baseline_truncated",
                message=(
                    f"The baseline is missing {baseline_slot.truncated_signatures:,} entries that did "
                    "not fit when it was saved, so old errors can show as new. Save a new baseline."
                ),
            )
        )
    session_gv = read_session_game_version(user_dir, fallback=fallback_gv)

    return diff_error_log_report(
        log_available=True,
        playset_slug=playset.slug,
        error_log_mtime=error_log_mtime,
        error_log_size=out_cache.size,
        session_game_version=session_gv,
        compare_mode=effective_compare,
        baseline_record=record,
        baseline_slot=baseline_slot,
        staleness_warnings=staleness_warnings,
        noise_counts=out_cache.noise_counts,
        active_items=active_items,
        knock_on_items=knock_on_items,
        overridden_items=overridden_items,
        world_index=world_index,
        descriptors=descriptors,
        truncated_groups=out_cache.truncated_groups,
    )
