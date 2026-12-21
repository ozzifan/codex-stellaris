# Phase 2 Plan: PatchEntry Source Fields, Source Recording & Staleness Check

**Date:** 2026-12-21
**Spec:** `docs/specs/2026-12-21-log-paths-stale-patches-folder-rules-design.md` (§4.1, §4.2, §4.3)
**Scope:** Data model, recording the source when entries are created, a public entry loader, and the server-free staleness check with unit tests. No new API fields, audit finding, PUT changes, or UI (Phase 3 and Phase 4).

---

## Files Created / Modified

1. `stellaris_codex/patch/materializer.py` — two defaulted `PatchEntry` fields
2. `stellaris_codex/patch/workspace.py` — read the new fields; public `load_entries`
3. `stellaris_codex/patch/source_tracking.py` (new) — helpers that pick the source layer/hash
4. `stellaris_codex/patch/staleness.py` (new) — `EntryStaleness`, `check_entry_staleness`
5. `stellaris_codex/api/routers/patches.py` — resolve-conflict and tech-layout record the source
6. `stellaris_codex/api/routers/catalog.py` — send-to-patch records the source
7. `tests/test_patch_staleness.py` (new)
8. `tests/test_api.py` — recording tests

**Guardrails:**
- New `PatchEntry` fields have defaults; `PatchEntry(entry_id=..., tier=..., category=..., key=..., rule=...)` without them must keep working.
- `_ERROR_LOG_FILE_RE`, `_is_benign_error_log_line`, and the `lookup_folder_rule` signature stay unchanged.
- `staleness.py` and `source_tracking.py` must not import `stellaris_codex.api` or `fastapi`.

---

## Task 1: Data model (`patch/materializer.py`, `patch/workspace.py`)

1. Append to `PatchEntry` (after `updated_at`):

   ```python
   source_registry_id: str = ""
   source_hash: str = ""
   ```

2. In `workspace._entry_from_dict`, add `source_registry_id=str(raw.get("source_registry_id", "") or "")` and `source_hash=str(raw.get("source_hash", "") or "")`. Entry JSON is written with `asdict(entry)`, so the fields persist automatically.
3. Confirm `update_patch_entry` (PUT) keeps the fields: it loads the existing entry via `_load_entries`, mutates content/target/local_vars, and upserts the same object, so no change is needed; add a test (Task 5).
4. Add a public method on `PatchWorkspace`:

   ```python
   def load_entries(self, slug: str) -> list[PatchEntry]:
       """Return a patch's entries (non-strict: unreadable entry files are skipped)."""
       return self._load_entries(validate_slug(slug), strict=False)
   ```

---

## Task 2: Source helpers (`patch/source_tracking.py`, new)

```python
def is_codex_patch_registry_id(registry_id: str) -> bool:
    return registry_id.startswith("mod/codex_patch_") and registry_id.endswith(".mod")

def pick_source_provenance(timeline, preferred_layer: int | None) -> ProvenanceEntry | None:
    """The preferred layer's entry if it is not a Codex patch; otherwise the first
    non-patch entry in timeline order; otherwise None."""

def object_hash_in_layer(layer: VfsLayerInput, relpath: str, object_id: str, start_line: int | None) -> str:
    """normalized_hash of the ObjectDef in layer.manifest.files[relpath.lower()]
    whose object_id matches (and whose start_line matches when given); "" if absent."""

def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()
```

- `relpath` normalization: `.replace("\\", "/").strip("/").lower()`, matching `read_layer_bytes`.

---

## Task 3: Record the source when entries are created

Use the table in spec §4.2.

1. **`POST /api/patches/{slug}/resolve-conflict`** (`patches.py` ~line 195):
   - `prov = pick_source_provenance(conflict.timeline, req.source_layer)`. The router keeps using the user-chosen `entry_prov` for content and `target_filename`; only the recorded source metadata uses `prov`.
   - If `prov` is the same layer as `entry_prov`: `source_mod = entry_prov.mod_name`, `source_relpath = entry_prov.relpath`, `source_registry_id = prov.registry_id`; object tier → `source_hash = entry_prov.normalized_hash or ""`; file tier → `source_hash = sha256_bytes(raw_bytes)` (bytes already read).
   - If `entry_prov` is a Codex patch and `prov` is a different layer: `source_mod = prov.mod_name`, `source_relpath = prov.relpath`, `source_registry_id = prov.registry_id`; object tier → `source_hash = prov.normalized_hash or ""`; file tier → hash of that layer's bytes via `read_layer_bytes` (catch `OSError`/`KeyError`/`zipfile.BadZipFile` → `""`).
   - If `prov is None`: keep `source_mod = entry_prov.mod_name`, `source_relpath = entry_prov.relpath`, and set `source_registry_id = ""`, `source_hash = ""`.
2. **`POST /api/catalog/send-to-patch`** (`catalog.py` ~line 254):
   - Keep using the chosen/winner layer (`source_layer_idx`, `content_relpath`) for content reading and `target_filename`.
   - With a conflict timeline: `prov = pick_source_provenance(conflict.timeline, source_layer_idx)`; if `prov is not None`, record `source_mod = prov.mod_name`, `source_relpath = prov.relpath`, `source_registry_id = prov.registry_id`, `source_hash = prov.normalized_hash or ""`; else keep content mod/relpath and set both source fields `""`.
   - Without a timeline (single layer): if the layer is not a Codex patch, `source_registry_id = layer_input.registry_id`, `source_hash = object_hash_in_layer(layer_input, content_relpath, wo.object_id, start_line)`; otherwise both `""`.
3. **`POST /api/patches/{slug}/tech-layout`** (`patches.py` ~line 456):
   - When `existing is not None`: preserve `existing.get("source_registry_id", "") or ""` and `existing.get("source_hash", "") or ""` as-is (do not back-fill empty fields on legacy entries, because content is reused from `existing["content"]`).
   - When `existing is None`: timeline of `conflict_by_id.get(wo.conflict_id)` if any → `prov = pick_source_provenance(timeline, wo.winner_layer)` (recording `prov.mod_name`, `prov.relpath`, `prov.registry_id`, `prov.normalized_hash or ""`, or empty source fields if `prov is None`); with no conflict, the winner layer if it is not a Codex patch, hash via `object_hash_in_layer`.
4. **`POST /api/patches/{slug}/entries`** (custom): unchanged (empty fields).

---

## Task 4: Staleness check (`patch/staleness.py`, new)

```python
StalenessStatus = Literal[
    "rule_changed", "source_not_installed", "source_not_in_playset",
    "source_object_missing", "source_changed", "unknown",
]

_FIRST_WINS = frozenset({"FIOS"})
_LAST_WINS = frozenset({"LIOS", "UNKNOWN_DEFAULT"})
_BLOCKED = frozenset({"MERGE", "DUPL", "REPLACE_PATH"})

@dataclass(frozen=True)
class EntryStaleness:
    status: StalenessStatus
    detail: str
    live_rule: str | None = None
    current_hash: str | None = None

def precedence_class(rule: str) -> str | None:
    """'first' | 'last' | 'blocked' | None (localisation, FILE_ONLY, unknown strings)."""

def live_rule_for_entry(entry: PatchEntry, compat_version: str | None) -> str:
    folder_src = posixpath.dirname(entry.source_relpath.replace("\\", "/")) if entry.source_relpath else ""
    probe = f"{folder_src}/x.txt" if folder_src else f"{entry.category.rstrip('/')}/x.txt"
    return lookup_folder_rule(probe, compat_version)[1].rule

def check_entry_staleness(entry, world_index, *, compat_version, installed_registry_ids, digest_cache=None) -> EntryStaleness | None:
```

Evaluate in this order; first match returns:

1. **`rule_changed`** — `entry.tier == "object"`; `stored = precedence_class(entry.rule)`, `live_rule = live_rule_for_entry(...)`, `live = precedence_class(live_rule)`; flag when both are not `None` and differ. Detail: `f"Folder rule is now {live_rule} (entry was written for {entry.rule})."`. Applies even when the source fields are empty.
2. If `entry.source_registry_id == ""` or `entry.source_hash == ""` → **`unknown`** ("Source not tracked."). (Rows 2–5 need the fields; ordering this check here keeps row 1 first, as the spec requires.)
3. **`source_not_installed`** — `source_registry_id != "vanilla"` and not in `installed_registry_ids`.
4. **`source_not_in_playset`** — no layer in `world_index.layers` has that `registry_id`.
5. **`source_object_missing`** — `fe = layer.manifest.files.get(norm(entry.source_relpath))` is `None`, or (object tier) no `ObjectDef` in `fe.objects` with `object_id == entry.key`.
6. **`source_changed`** — object tier: no matching `ObjectDef` has `normalized_hash == entry.source_hash` → `current_hash` = the first matching object's hash. File tier: `current = _lazy_file_sha256(layer, fe, digest_cache)`; if `current` is empty return `EntryStaleness("unknown", "Source digest unavailable.")`, else flag when `current != entry.source_hash`.
7. Otherwise `None`.

`norm(p) = p.replace("\\", "/").strip("/").lower()`. The function never raises for missing data; it returns a status or `None`.

---

## Task 5: Tests

### `tests/test_patch_staleness.py` (new)

Build small `WorldIndex` objects with the `_make_layer` + `resolve_world_index` pattern from `tests/test_resolver.py`.

- Precedence classes: `FIOS`→first, `LIOS`/`UNKNOWN_DEFAULT`→last, `DUPL`/`MERGE`/`REPLACE_PATH`→blocked, `LOCA_REPLACE`/`LOCA_ORDINARY`/`FILE_ONLY`→`None`.
- `rule_changed`: a legacy entry (empty source fields) with `rule="FIOS"`, `category="common/event_chains"`, `source_relpath="common/event_chains/00_x.txt"` → `rule_changed`, `live_rule == "LIOS"`.
- `rule_changed` blocked: `rule="FIOS"`, `common/start_screen_messages/...` → `rule_changed`, `live_rule == "DUPL"`.
- A `LOCA_REPLACE` entry with `category="localisation/english"`, `source_relpath="localisation/replace/x_l_english.yml"` → never `rule_changed`.
- `unknown`: custom entry (empty source fields, LIOS folder) → `unknown`.
- `source_not_installed`, `source_not_in_playset` (installed but not a layer), `source_object_missing` (file gone; object gone from file).
- `source_changed` object tier (edit the mod file with changed byte length or `force_rebuild=True`, rebuild manifest, hash differs) and up-to-date → `None`.
- File tier with a binary asset (`gfx/x.dds` bytes): recorded `sha256_bytes(raw)`; unchanged → `None` (digest via `_lazy_file_sha256`); bytes changed → `source_changed`; unreadable/missing file on disk (empty digest) → `unknown`.
- Vanilla source (`source_registry_id == "vanilla"`) with empty `installed_registry_ids` → `None` (not `source_not_installed`).
- Table order / adjacent step pairs: step 1 beats 2 (rule changed + empty source fields → `rule_changed`), step 2 beats 3 (empty source fields + mod not installed → `unknown`), step 3 beats 4 (mod not installed and not in playset → `source_not_installed`), step 4 beats 5 (not in playset → `source_not_in_playset`), step 5 beats 6 (object missing → `source_object_missing`), and `compat_version` is passed to `lookup_folder_rule`.
- `PatchEntry(entry_id="a"*16, tier="object", category="common/buildings", key="k", rule="LIOS")` constructs with empty new fields.
- AST check: `staleness.py` and `source_tracking.py` import neither `stellaris_codex.api` nor `fastapi`.

### `tests/test_api.py`

- resolve-conflict (object tier) records `source_registry_id` of the chosen layer and its `normalized_hash`; file tier records `sha256` of the copied bytes. End-to-end record-then-check: run `check_entry_staleness` on recorded entries for object tier, binary file tier, and parsed text Tier-1 file tier → expect `None`; edit source (changed byte length or `force_rebuild=True`) and re-index → expect `source_changed`.
- send-to-patch records the selected layer and hash; single-layer catalog object records `object_hash_in_layer`.
- A deployed Codex patch that is the winner is never recorded: deploy a patch, reindex, send the same object again with no `source_layer` → `source_registry_id` is the non-patch layer (never `mod/codex_patch_*.mod`), `source_relpath` points to that non-patch layer's file, and `check_entry_staleness` returns `None`.
- tech-layout re-apply keeps the existing entry's source fields (including keeping empty fields on a legacy entry, never back-filling).
- PUT content edit keeps `source_registry_id`/`source_hash` unchanged.
- An entry JSON without the new keys loads with empty fields.

---

## Verification

```bash
ruff check stellaris_codex tests
pytest tests/test_patch_staleness.py tests/test_api.py -q
pytest -q
```

Commit on `feat/log-paths-stale-patches-folder-rules`.
