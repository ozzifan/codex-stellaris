"""Pure, server-free save-game gamestate token scanner and LRU token cache."""

from __future__ import annotations

import re
import threading
import time
import zipfile
import zlib
from collections import OrderedDict, defaultdict
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from stellaris_codex.index.cache import parse_manifest_file_objects
from stellaris_codex.index.resolver import WorldIndex
from stellaris_codex.index.rules import lookup_folder_rule
from stellaris_codex.index.vfs import VfsLayerInput
from stellaris_codex.model.types import ModDescriptor, Playset
from stellaris_codex.patch.source_tracking import is_codex_patch_registry_id
from stellaris_codex.playsets.saves import (
    CampaignRecordsData,
    SaveMeta,
    normalize_mod_name_for_match,
    resolve_campaign_match,
)

MAX_GAMESTATE_BYTES = 512 * 1024 * 1024

SAVE_CONTENT_CAVEAT = (
    "Warnings only — only the listed object types are checked. "
    "Flags, variables, modifiers (including static modifiers), technologies, "
    "and other folders are not checked here. Zero matches does not mean a mod "
    "can be safely removed mid-campaign."
)

PRIMARY_CATEGORIES: dict[str, str] = {
    "common/traits": "Traits",
    "common/leader_traits": "Leader Traits",
    "common/governments/civics": "Civics & Origins",
    "common/governments/authorities": "Authorities",
    "common/ethics": "Ethics",
    "common/species_classes": "Species Classes",
    "common/country_types": "Country Types",
    "common/buildings": "Buildings",
    "common/districts": "Districts",
    "common/zones": "Zones",
    "common/pop_jobs": "Pop Jobs",
    "common/megastructures": "Megastructures",
    "common/ascension_perks": "Ascension Perks",
    "common/traditions": "Traditions",
    "common/edicts": "Edicts",
    "common/decisions": "Decisions",
    "common/relics": "Relics",
    "common/armies": "Armies",
    "common/deposits": "Deposits",
    "common/planet_classes": "Planet Classes",
    "common/starbase_buildings": "Starbase Buildings",
    "common/starbase_modules": "Starbase Modules",
    "events": "Events",
}

SHIP_DESIGN_CATEGORIES: dict[str, str] = {
    "common/ship_sizes": "Ship Sizes",
    "common/component_templates": "Ship Components",
}

ALL_SAVE_CATEGORIES: dict[str, str] = {
    **PRIMARY_CATEGORIES,
    **SHIP_DESIGN_CATEGORIES,
}

# Possessive quantifiers prevent backtracking `building=` into `buildin` and
# require at least one non-digit identifier start so pure numbers are skipped.
_TOKEN_RE = re.compile(
    rb'(?<![A-Za-z0-9_.:-])([0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+)(?![A-Za-z0-9_.:-]|\s*=|"\s*=)'
)
_MATCHABLE_ID_RE = re.compile(r"^[0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+$")
_PEEL_RE = re.compile(rb'[A-Za-z0-9_.:-]+"?[ \t\r\n]*\Z')
_TOKEN_CLASS_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:-")


def is_matchable_object_id(object_id: str) -> bool:
    """Return True when ``object_id`` can be matched by the gamestate token scanner."""
    return _MATCHABLE_ID_RE.match(object_id) is not None


def extract_save_tokens(
    sav_path: Path,
    *,
    chunk_size: int = 4 * 1024 * 1024,
    max_bytes: int = MAX_GAMESTATE_BYTES,
) -> frozenset[str]:
    """Stream ``gamestate`` from a ``.sav`` archive and return unique non-key identifier tokens."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")

    tokens: set[bytes] = set()
    carry = b""
    total_read = 0

    try:
        with zipfile.ZipFile(sav_path, "r") as zf:
            try:
                info = zf.getinfo("gamestate")
            except KeyError:
                raise ValueError(f"Save archive '{sav_path}' is missing a 'gamestate' entry.") from None

            with zf.open(info, "r") as fh:
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > max_bytes:
                        raise ValueError(
                            f"Save 'gamestate' entry in '{sav_path}' exceeds {max_bytes} bytes."
                        )

                    buf = carry + chunk
                    # Search only the trailing 4096 bytes to avoid O(chunk_size) full-buffer scans;
                    # walk backwards over token bytes if a run crosses the cutoff so work stays linear.
                    cutoff = max(0, len(buf) - 4096)
                    m = _PEEL_RE.search(buf, cutoff)
                    if m is not None and m.start() == cutoff and cutoff > 0:
                        start = cutoff
                        while start > 0 and buf[start - 1] in _TOKEN_CLASS_BYTES:
                            start -= 1
                        m = _PEEL_RE.match(buf, start)

                    if m is not None:
                        scan_slice = buf[: m.start()]
                        carry = buf[m.start() :]
                    else:
                        scan_slice = buf
                        carry = b""

                    if scan_slice:
                        tokens.update(_TOKEN_RE.findall(scan_slice))
    except FileNotFoundError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        NotImplementedError,
        RuntimeError,
        ValueError,
        OSError,
    ) as exc:
        raise ValueError(f"Could not read 'gamestate' from '{sav_path}': {exc}") from exc

    if total_read == 0:
        raise ValueError(f"Save 'gamestate' entry in '{sav_path}' is empty.")

    if carry:
        tokens.update(_TOKEN_RE.findall(carry))

    return frozenset(tok.decode("ascii") for tok in tokens)


class SaveTokenCache:
    """Thread-safe bounded LRU cache of extracted save-game token sets."""

    def __init__(self, max_entries: int = 4) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive.")
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, int, int], frozenset[str]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get_or_scan(
        self,
        sav_path: Path,
        *,
        chunk_size: int = 4 * 1024 * 1024,
        max_bytes: int = MAX_GAMESTATE_BYTES,
    ) -> tuple[frozenset[str], bool, int]:
        """Return ``(tokens, cache_hit, scan_ms)`` for ``sav_path`` without holding locks during I/O."""
        resolved = sav_path.resolve()
        try:
            st = resolved.stat()
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise ValueError(f"Could not stat save '{sav_path}': {exc}") from exc

        key = (str(resolved), st.st_mtime_ns, st.st_size)
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                return cached, True, 0

        t0 = time.perf_counter()
        tokens = extract_save_tokens(resolved, chunk_size=chunk_size, max_bytes=max_bytes)
        scan_ms = max(0, int(round((time.perf_counter() - t0) * 1000)))

        with self._lock:
            self._entries[key] = tokens
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

        return tokens, False, scan_ms


@dataclass(frozen=True)
class SaveContentMatch:
    """Single mod object ID matched against a save's gamestate tokens."""

    id: str
    also_defined_by: tuple[str, ...] = ()
    also_in_patches: tuple[str, ...] = ()


@dataclass(frozen=True)
class SaveContentCategory:
    """Matched object IDs grouped under one Stellaris content category."""

    category: str
    label: str
    matches: tuple[SaveContentMatch, ...]


@dataclass(frozen=True)
class ModSaveUsage:
    """Per-mod save content usage summary and categorized matches."""

    registry_id: str
    name: str
    primary_match_count: int
    shared_match_count: int
    ship_design_match_count: int
    primary_categories: tuple[SaveContentCategory, ...]
    shared_categories: tuple[SaveContentCategory, ...]
    ship_design_categories: tuple[SaveContentCategory, ...]
    checked_id_count: int
    unchecked_id_count: int


def collect_dlc_vanilla_ids(game_dir: Path | None) -> tuple[dict[str, frozenset[str]], list[str]]:
    """Collect object IDs defined in ``<game_dir>/dlc/*/<category>/*.txt`` for all save categories."""
    if game_dir is None:
        return {}, []

    dlc_root = Path(game_dir) / "dlc"
    try:
        if dlc_root.is_symlink() or not dlc_root.is_dir():
            return {}, []
        dlc_dirs = sorted(dlc_root.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        return {}, [f"Could not read DLC directory '{dlc_root}': {exc}"]

    collected: dict[str, set[str]] = {}
    warnings: list[str] = []

    for dlc_dir in dlc_dirs:
        try:
            if dlc_dir.is_symlink() or not dlc_dir.is_dir():
                continue
        except OSError as exc:
            warnings.append(f"Could not inspect DLC directory '{dlc_dir}': {exc}")
            continue

        for category in ALL_SAVE_CATEGORIES:
            cur = dlc_dir
            skip_cat = False
            for part in category.split("/"):
                cur = cur / part
                try:
                    if cur.is_symlink() or not cur.is_dir():
                        skip_cat = True
                        break
                except OSError as exc:
                    warnings.append(f"Could not inspect DLC directory '{cur}': {exc}")
                    skip_cat = True
                    break
            if skip_cat:
                continue

            stack: list[tuple[Path, str]] = [(cur, category)]
            while stack:
                scan_dir, rel_prefix = stack.pop()
                try:
                    children = sorted(scan_dir.iterdir(), key=lambda p: p.name)
                except OSError as exc:
                    warnings.append(f"Could not read DLC directory '{scan_dir}': {exc}")
                    continue

                for child in children:
                    try:
                        if child.is_symlink():
                            continue
                        child_rel = f"{rel_prefix}/{child.name}"
                        if child.is_dir():
                            stack.append((child, child_rel))
                            continue
                        if not child.is_file() or not child.name.lower().endswith(".txt"):
                            continue
                        raw = child.read_bytes()
                    except OSError as exc:
                        warnings.append(f"Could not read DLC file '{child}': {exc}")
                        continue

                    objs, _ = parse_manifest_file_objects(raw, child_rel.lower())
                    if not objs:
                        continue
                    bucket = collected.setdefault(category, set())
                    for obj in objs:
                        if obj.object_id and obj.object_id != "inline_script":
                            bucket.add(obj.object_id)

    return {cat: frozenset(ids) for cat, ids in collected.items() if ids}, warnings


def _resolve_save_category(relpath: str, *, compat_version: str | None = None) -> str | None:
    norm = relpath.replace("\\", "/").strip("/").lower()
    category, _ = lookup_folder_rule(norm, compat_version=compat_version)
    if category in ALL_SAVE_CATEGORIES:
        return category
    if norm.startswith("common/leader_traits/"):
        return "common/leader_traits"
    return None


def _layer_display_name(layer: VfsLayerInput, descriptors: Mapping[str, ModDescriptor]) -> str:
    desc = descriptors.get(layer.registry_id)
    if desc is not None and desc.name:
        return desc.name
    return layer.mod_name or layer.registry_id


def _build_save_categories(
    buckets: Mapping[str, list[SaveContentMatch]],
    category_order: Mapping[str, str],
) -> tuple[SaveContentCategory, ...]:
    out: list[SaveContentCategory] = []
    for cat, label in category_order.items():
        matches = buckets.get(cat)
        if not matches:
            continue
        sorted_matches = sorted(matches, key=lambda m: (m.id.casefold(), m.id))
        out.append(SaveContentCategory(category=cat, label=label, matches=tuple(sorted_matches)))
    return tuple(out)


def compute_playset_save_usage(
    world_index: WorldIndex,
    descriptors: Mapping[str, ModDescriptor],
    tokens: frozenset[str],
    *,
    dlc_vanilla_ids: Mapping[str, AbstractSet[str]] | None = None,
    compat_version: str | None = None,
    registry_id_filter: str | None = None,
) -> list[ModSaveUsage]:
    """Attribute matched save tokens to enabled non-patch mods across all ``world_index.layers``."""
    vanilla_ids: dict[str, set[str]] = {}
    if dlc_vanilla_ids:
        for cat, ids in dlc_vanilla_ids.items():
            vanilla_ids.setdefault(cat, set()).update(ids)

    non_patch_layers: list[VfsLayerInput] = []
    patch_layers: list[VfsLayerInput] = []

    for layer in world_index.layers:
        if layer.layer_index == 0:
            for relpath, fe in layer.manifest.files.items():
                if not fe.objects:
                    continue
                cat = _resolve_save_category(fe.relpath or relpath, compat_version=compat_version)
                if cat is None:
                    continue
                bucket = vanilla_ids.setdefault(cat, set())
                for obj in fe.objects:
                    if obj.object_id and obj.object_id != "inline_script":
                        bucket.add(obj.object_id)
        elif layer.layer_index > 0:
            if is_codex_patch_registry_id(layer.registry_id):
                patch_layers.append(layer)
            else:
                non_patch_layers.append(layer)

    patch_owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    for layer in patch_layers:
        pname = _layer_display_name(layer, descriptors)
        for relpath, fe in layer.manifest.files.items():
            if not fe.objects:
                continue
            cat = _resolve_save_category(fe.relpath or relpath, compat_version=compat_version)
            if cat is None:
                continue
            van_set = vanilla_ids.get(cat, ())
            for obj in fe.objects:
                oid = obj.object_id
                if not oid or oid == "inline_script" or oid in van_set:
                    continue
                if is_matchable_object_id(oid):
                    patch_owners[(cat, oid)].add(pname)

    non_patch_owners: dict[tuple[str, str], set[str]] = defaultdict(set)
    mod_names_by_rid: dict[str, str] = {}
    mod_defs: dict[str, tuple[str, set[tuple[str, str]], set[tuple[str, str]]]] = {}

    for layer in non_patch_layers:
        rid = layer.registry_id
        mname = _layer_display_name(layer, descriptors)
        mod_names_by_rid[rid] = mname
        if rid not in mod_defs:
            mod_defs[rid] = (mname, set(), set())
        _, matchable_keys, unchecked_keys = mod_defs[rid]

        for relpath, fe in layer.manifest.files.items():
            if not fe.objects:
                continue
            cat = _resolve_save_category(fe.relpath or relpath, compat_version=compat_version)
            if cat is None:
                continue
            van_set = vanilla_ids.get(cat, ())
            for obj in fe.objects:
                oid = obj.object_id
                if not oid or oid == "inline_script" or oid in van_set:
                    continue
                key = (cat, oid)
                if is_matchable_object_id(oid):
                    matchable_keys.add(key)
                    non_patch_owners[key].add(rid)
                else:
                    unchecked_keys.add(key)

    results: list[ModSaveUsage] = []
    for rid, (mname, matchable_keys, unchecked_keys) in mod_defs.items():
        primary_buckets: dict[str, list[SaveContentMatch]] = defaultdict(list)
        shared_buckets: dict[str, list[SaveContentMatch]] = defaultdict(list)
        ship_buckets: dict[str, list[SaveContentMatch]] = defaultdict(list)

        for cat, oid in matchable_keys:
            if oid not in tokens:
                continue
            owners = non_patch_owners[(cat, oid)]
            other_owners = tuple(sorted(mod_names_by_rid[o] for o in owners if o != rid))
            patches = tuple(sorted(patch_owners.get((cat, oid), ())))
            match = SaveContentMatch(
                id=oid,
                also_defined_by=other_owners,
                also_in_patches=patches,
            )
            if cat in SHIP_DESIGN_CATEGORIES:
                ship_buckets[cat].append(match)
            elif other_owners:
                shared_buckets[cat].append(match)
            else:
                primary_buckets[cat].append(match)

        primary_cats = _build_save_categories(primary_buckets, PRIMARY_CATEGORIES)
        shared_cats = _build_save_categories(shared_buckets, PRIMARY_CATEGORIES)
        ship_cats = _build_save_categories(ship_buckets, SHIP_DESIGN_CATEGORIES)

        results.append(
            ModSaveUsage(
                registry_id=rid,
                name=mname,
                primary_match_count=sum(len(c.matches) for c in primary_cats),
                shared_match_count=sum(len(c.matches) for c in shared_cats),
                ship_design_match_count=sum(len(c.matches) for c in ship_cats),
                primary_categories=primary_cats,
                shared_categories=shared_cats,
                ship_design_categories=ship_cats,
                checked_id_count=len(matchable_keys),
                unchecked_id_count=len(unchecked_keys),
            )
        )

    results.sort(
        key=lambda u: (
            -u.primary_match_count,
            -u.shared_match_count,
            -u.ship_design_match_count,
            u.name.casefold(),
            u.registry_id,
        )
    )
    if registry_id_filter is not None:
        return [u for u in results if u.registry_id == registry_id_filter]
    return results


def find_disabled_save_mods(
    save_mod_names: Sequence[str],
    enabled_mod_names: Sequence[str],
) -> list[str]:
    """Return save mod names that do not match any currently enabled mod name."""
    enabled_cf = {n.strip().casefold() for n in enabled_mod_names if n.strip()}
    enabled_norm = {norm for n in enabled_mod_names if (norm := normalize_mod_name_for_match(n))}
    disabled: list[str] = []
    for save_name in save_mod_names:
        cf = save_name.strip().casefold()
        norm = normalize_mod_name_for_match(save_name)
        if cf in enabled_cf or (norm and norm in enabled_norm):
            continue
        disabled.append(save_name)
    return disabled


def select_default_save(
    campaigns: Sequence[SaveMeta],
    records_data: CampaignRecordsData,
    playsets: Sequence[Playset],
    active_playset: Playset | None,
    descriptors: Mapping[str, ModDescriptor],
    *,
    compat_version: str | None = None,
    frozen_root: Path | None = None,
) -> tuple[
    SaveMeta | None,
    Literal["linked_campaign", "most_recent", "none"],
    dict[tuple[str, str], bool],
]:
    """Select the default save to scan and compute ``linked_to_playset`` flags via ``resolve_campaign_match()``."""
    if not campaigns:
        return None, "none", {}

    desc_dict = descriptors if isinstance(descriptors, dict) else dict(descriptors)
    effective_cache: dict[str, tuple[dict[str, ModDescriptor], list[str]]] = {}
    linked_map: dict[tuple[str, str], bool] = {}
    linked_saves: list[SaveMeta] = []

    for save in campaigns:
        res = resolve_campaign_match(
            save,
            records_data,
            playsets,
            active_playset,
            desc_dict,
            compat_version=compat_version,
            frozen_root=frozen_root,
            effective_cache=effective_cache,
        )
        is_linked = active_playset is not None and res.matched_playset_slug == active_playset.slug
        linked_map[(save.campaign_dir, save.save_filename)] = is_linked
        if is_linked:
            linked_saves.append(save)

    if linked_saves:
        selected = max(linked_saves, key=lambda s: s.mtime_epoch)
        return selected, "linked_campaign", linked_map

    selected = max(campaigns, key=lambda s: s.mtime_epoch)
    return selected, "most_recent", linked_map
