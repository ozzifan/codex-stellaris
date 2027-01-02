# Pin Patch Sources, Upstream Diff & Track External Patches — Design Specification

**Date:** 2027-01-02  
**Feature Slug:** `patch-source-pinning-and-upstream-diff`  
**Roadmap Item:** `Q6`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal, Ground Truth & Priority Order

Existing native patches in `codex_patches/` (including all 46 `compat-*` patches deployed as `codex_patch_compat-*.mod`, 1,530 entries total) currently have empty or missing `source_registry_id` and `source_hash`. As a result, `check_entry_staleness()` returns `"unknown"` and `auto_disable_patches_with_missing_sources()` skips them completely. Meanwhile, native entries that *do* have `source_hash` still lack the saved upstream text, so Codex can flag `source_changed` without showing **Old Upstream → New Upstream**. Separately, a small set (~6) of truly external local mods live outside `codex_patches/` with no staleness tracking or missing-source auto-disable protection.

`Q6` addresses these in priority order:

1. **Native patches — saved upstream baselines:** Save upstream text for tracked objects/files inside each patch's own folder (`codex_patches/<slug>/upstream/`) so it follows the patch's Git history and deletion and is **never** deployed to `<user_dir>/mod/`. Show **Old Upstream → New Upstream** diffs from it.
2. **Existing untracked native entries — "Pin sources" action:** Per-patch UI action that suggests source mod(s) from `source_mod` / `source_relpath` (supporting multiple source mods per patch) and lets the user confirm. Pins today's upstream text labeled **`"pinned on <date>"`** — never implying the patch was originally written against that version.
3. **Library caller API:** Let callers pass `source_registry_id`, `source_hash`, and original upstream text when saving entries (so external extractors that have the true original under e.g. a `pristine` Git tag can record the exact baseline directly).
4. **Truly external local mods (Option A sidecar, small UI):** Sidecar in `<data_root>/tracked_patches.json` + `<data_root>/tracked_patches/` (external mod folder is never written to), reusing the same hash, staleness, and diff code as native entries.

### Non-Goals & Hard Guardrails
- **Never copy whole upstream mods:** Save only the tracked object slice (`start_line..end_line`) or tracked file bytes/text. For binary files, store the SHA-256 hash only and show `"changed"` with no diff.
- **Never deploy upstream baselines:** `deploy_patch()` copies only `codex_patches/<slug>/mod_tree/` into `<user_dir>/mod/codex_patch_<slug>/`; `upstream/` stays strictly inside `codex_patches/<slug>/`.
- **Never write into external mod folders:** External mod tracking writes only under `<data_root>/`.
- **Honest baseline provenance:** When a user pins from today's live files via **Pin sources**, label it **`"pinned on <date>"`** (e.g. `pinned_at`, `pin_origin="manual_live"`), never `"created against"` or `"verified on"`. Library callers passing a true original can set `pin_origin="caller"` (or `"creation"` for newly created entries).
- **No `CACHE_VERSION` bump or change to `mod_tree/` materialization.**

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Patch-local `upstream/` for native patches + `<data_root>/tracked_patches.json` sidecar for external mods (Selected)** | Native baselines live inside `codex_patches/<slug>/upstream/` (versioned and deleted with the patch, never deployed). Truly external mods use a minimal sidecar under `<data_root>/` reusing the exact same staleness and diff helpers. | Keeps native baselines atomic with Git history and patch deletion, avoids polluting `codex_patches/` with non-managed mods, and never touches external mod folders on disk. |
| **2. Single `<data_root>/tracked_patches/` store for both native and external patches** | Put all upstream snapshots in a sidecar outside `codex_patches/`. | Splits native patch state across two locations; deleting or reverting a native patch leaves orphaned or out-of-sync upstream blobs. Rejected. |
| **3. Import/convert external mods into `codex_patches/`** | Copy external local mods into Codex's Git workspace. | Conflicts with external tools that edit those folders on disk, and unnecessary for the ~6 truly external mods. Rejected. |

---

## 3. Architecture & Detailed Design

### 3.1 Native Patch Upstream Baseline Storage (`codex_patches/<slug>/upstream/`)

Inside each native patch folder `codex_patches/<slug>/`:

```text
codex_patches/<slug>/
  patch.json
  entries/<entry_id>.json
  blobs/<entry_id>.bin            # existing binary patch payload (deployed via mod_tree)
  mod_tree/...                    # deployed to <user_dir>/mod/codex_patch_<slug>/
  upstream/<entry_id>.txt         # NEW: UTF-8 saved upstream text (object slice or full file); NOT deployed
```

- **Why plain `<entry_id>.txt`:** Human-readable in `git diff`, matches `entries/<entry_id>.json` and `blobs/<entry_id>.bin`, automatically staged by `git add -A -- <slug>/`, reverted by `revert_or_restore()` (`workspace.py:682`), and deleted when the patch or entry is deleted (`delete_entry()` removes `upstream/<entry_id>.txt` alongside the entry JSON and blob).
- **Binary entries:** Do **not** write `upstream/<entry_id>.txt`; store only `source_hash` (SHA-256) on `PatchEntry`. `compute_upstream_diff()` and the upstream diff endpoint return the single `UpstreamDiffResult` shape with `available: false`, `is_binary: true`, `reason: "binary"`, `message: "Binary file changed (no text diff available)."`, and `unified_diff: ""`.
- **Size cap:** Text baselines written to `upstream/<entry_id>.txt` are capped at `MAX_UPSTREAM_TEXT_BYTES = 2_000_000` (2 MB). If an upstream text file exceeds 2 MB, store `source_hash` only and set `source_text_omitted = True` so the diff view explains why no text diff is stored.
- **Optional `PatchEntry` provenance fields** (backward-compatible defaults, **must** be parsed in `_entry_from_dict()` in `workspace.py` and serialized cleanly so they are never lost on load):
  - `source_pinned_at: str = ""` (ISO-8601 UTC timestamp stamped whenever a baseline is recorded or written)
  - `source_pin_origin: Literal["", "creation", "manual_live", "caller", "new_in_patch"] = ""`
    - `"creation"`: recorded automatically when Codex creates a patch entry from a conflict/file/catalog/from-mod.
    - `"manual_live"`: pinned from the active playset via **Pin sources**.
    - `"caller"`: supplied explicitly by a library caller (e.g. from a `pristine` Git tag).
    - `"new_in_patch"`: explicit state for entries with no upstream source (excluded from untracked counts and auto-disable checks; folder-rule staleness still applies).
  - `source_is_binary: bool = False`
  - `source_text_omitted: bool = False` (True when text exceeded `MAX_UPSTREAM_TEXT_BYTES`)
  - `source_frozen_ref: str = ""` (records the `frozen_ref` when pinned/created from a frozen copy in the active playset; `""` for live mods)
- **Existing `source_registry_id` and `source_hash` fields remain unchanged** on `PatchEntry`.
- **Deploy safety & `needs_deploy` isolation:**
  - `deploy_patch()` (`stellaris_codex/patch/deploy.py:139-145`) copies only `patch_dir / "mod_tree"`. Add an explicit test asserting `upstream/` is never present in `<user_dir>/mod/codex_patch_<slug>/`.
  - **Critical — keep `last_deployed_sha` as `get_patch_latest_sha()` and compute `needs_deploy` via `git diff`:**
    - `deploy_patch()` continues recording `get_patch_latest_sha(slug)` in `.deploy_state.json`.
    - Helper `_patch_needs_deploy(slug, last_deployed_sha, latest_sha)`: if `not last_deployed_sha`, return `False` (never-deployed patches keep today's `needs_deploy == False` contract so `baseline.py:1029` does not emit `patch_needs_deploy` and `PatchBuilderView.tsx:922` does not show "Unpublished Changes" beside "Not Deployed"); if `latest_sha == last_deployed_sha`, return `False`; else run `git diff --quiet <last_deployed_sha> HEAD -- <slug>/mod_tree <slug>/patch.json` (memoised per `(slug, last_deployed_sha, latest_sha)` on `PatchWorkspace`; returning `True` on diff or if `<last_deployed_sha>` is missing/unknown in the repo).
    - Used in `list_patches()` (`workspace.py:344-350`), `get_patch()` (`workspace.py:374-380`), `baseline.py:1029`, and `stellaris_codex/validate/error_log.py:908` (keeping the never-deployed case).
    - `pin_entry_sources()` does **not** touch `patch.json` or `mod_tree/`, so a pin commit leaves `needs_deploy == False` and produces no `patch_needs_deploy` or `patch_undeployed` warning.

---

### 3.2 Library Caller API & Saving Upstream Text (`workspace.py`, `entry_builder.py`)

#### `PatchWorkspace.upsert_entry` & `upsert_entries_batch` (`stellaris_codex/patch/workspace.py`)
- Add optional parameters to `upsert_entry`:
  ```python
  upstream_text: str | None = None
  clear_source_pin: bool = False
  ```
- Add optional parameters to `upsert_entries_batch`:
  ```python
  upstream_texts: Mapping[str, str | None] | None = None  # keyed by entry_id
  clear_source_pins: Collection[str] = ()
  ```
- **Pin preservation on upsert (single consistent rule):**
  - If `clear_source_pin=True`: **always wins** over incoming source fields — clear all `source_*` pin fields and delete `upstream/<entry_id>.txt`.
  - Else if an existing entry file on disk has a pin (`source_registry_id`/`source_hash` or `source_pin_origin == "new_in_patch"`):
    - If `source_relpath` or `key` changed on the incoming entry (ignoring `source_mod` free text so mod renames never strip pins): raise `ValueError` unless `clear_source_pin=True` or a new complete pin (`source_registry_id`, `source_hash`, and `upstream_text` or `source_is_binary` / `source_text_omitted`) is supplied.
    - If incoming `source_registry_id`/`source_hash` are empty (and `source_pin_origin != "new_in_patch"`), **preserve** all existing `source_*` fields and keep `upstream/<entry_id>.txt` untouched.
    - If incoming `source_registry_id`/`source_hash` are non-empty **without** `upstream_text` (and not `source_is_binary` / `source_text_omitted`), preserve the existing pin and baseline rather than silently wiping `upstream/<entry_id>.txt`.
  - Whenever `PatchWorkspace` writes a new baseline (including re-pinning via `pin_entry_sources()` or a complete new pin in upsert), it stamps `source_pinned_at = incoming_pinned_at or _utc_now_iso()`. Only preserve-branches keep the existing `source_pinned_at`.
- **Upstream file behavior:**
  - When `upstream_text` is provided (and `not entry.source_is_binary`):
    - Normalize line endings (`\r\n` → `\n`) and strip leading UTF-8 BOM.
    - If UTF-8 encoded length `<= MAX_UPSTREAM_TEXT_BYTES`, write `codex_patches/<slug>/upstream/<entry_id>.txt` atomically (included in `_snapshot_files` rollback).
    - Else skip writing the file and set `entry.source_text_omitted = True`.
  - When `clear_source_pin=True` or `entry.source_is_binary`, remove any stale `upstream/<entry_id>.txt`.
  - When `delete_entry()` deletes `entry_id`, also unlink `codex_patches/<slug>/upstream/<entry_id>.txt` if present (included in rollback/commit).
- **Helper methods on `PatchWorkspace`:**
  - `read_upstream_text(self, slug: str, entry_id: str) -> str | None` — validates `slug` and `entry_id`, reads UTF-8 (`utf-8-sig`, `errors="replace"`), normalizes `\r\n` → `\n` (in case a Git restore wrote CRLF), and returns `None` if absent.
  - `pin_entry_sources(self, slug: str, pins: Sequence[SourcePinInput], *, commit_message: str | None = None) -> list[PatchEntry]` — commits any pre-existing dirt under `<slug>/` first with a recovery commit message so partial crashes are never swept into an unrelated commit, then performs an **all-or-nothing** batch update (validates every pin first and snapshots all touched `entries/*.json` + `upstream/*.txt` for rollback on any error) writing updated `source_*` fields and `upstream/<entry_id>.txt` in a **single Git commit** without modifying `patch.json` or `mod_tree/` (so `needs_deploy` stays `False`).
    - **`SourcePinInput` fields:** `entry_id: str`, `source_registry_id: str = ""`, `source_hash: str = ""`, `upstream_text: str | None = None`, `source_pin_origin: Literal["manual_live", "caller", "new_in_patch"] = "caller"`, `source_pinned_at: str = ""`, `source_is_binary: bool = False`, `source_text_omitted: bool = False`, `source_frozen_ref: str = ""`.
    - **Never changes `source_mod` or `source_relpath`** (so external extractors that re-upsert original fields never break a pin).
    - *Note for library callers:* `upsert_entry` / `upsert_entries_batch` always rewrite `patch.json` (`updated_at`), so a caller that only backfills baselines must use `pin_entry_sources()`.
- **Public helper for library callers (`stellaris_codex/patch/source_tracking.py`):**
  - Add `extract_object_hash_and_slice(raw_bytes: bytes, relpath: str, object_id: str, *, start_line: int | None = None) -> tuple[str, str] | None` (reusing `parse_manifest_file_objects` and `split_lines`) so external callers like `compat_extract.py` can compute the exact `normalized_hash` and line slice from raw bytes (e.g. from a `pristine` Git tag) that `check_entry_staleness()` accepts.
- **Library caller example (e.g. `compat_extract.py` with `pristine` tag):**
  - Callers compute `(source_hash, upstream_text)` via `extract_object_hash_and_slice(...)` (or `sha256_bytes` + full decoded text for file tier) and pass `SourcePinInput(..., source_pin_origin="caller", upstream_text=...)` into `pin_entry_sources()`, or pass `upstream_text` into `upsert_entry` / `upsert_entries_batch` when creating/updating entry content.

#### `build_patch_entry` / `build_patch_entry_with_upstream` & Creation Routes (`entry_builder.py`, `routers/patches.py`, `routers/catalog.py`)
- Add `build_patch_entry_with_upstream(..., frozen_refs: Mapping[str, str] | None = None)` returning `(entry, blob_bytes, upstream_text)` (keeping `build_patch_entry(...)` returning `(entry, blob_bytes)` so existing callers and pinned surfaces stay unbroken). Callers build `frozen_refs` from the **active playset** (not `ModDescriptor`, which has no `frozen_ref`):
  ```python
  frozen_refs = {it.registry_id: it.frozen_ref for it in playset.items if it.type == "mod" and it.frozen_ref}
  ```
  Use the same `frozen_refs` map for `is_frozen` / `current_is_frozen` in preview, pin, and diff routes.
- **Important — read upstream text from the `tracked` layer, NOT `source`:** `build_patch_entry()` hashes `tracked = pick_source_provenance(conflict.timeline, source.layer_index)` (which skips Codex patch layers and picks the mod underneath). Read `upstream_text` from `tracked` (not `source`) so saved text always matches `source_hash`.
  - Object tier: captured text is `tracked`'s `start_line..end_line` slice (normalized `\n`, BOM stripped).
  - File tier (text): captured text is `tracked`'s full file (normalized `\n`, BOM stripped).
  - Binary: `upstream_text = None`, `source_is_binary = True`.
  - Frozen source: always use `source_pin_origin = "creation"` plus `source_frozen_ref = frozen_refs.get(tracked.registry_id, "")` (one canonical origin).
- **Route-by-route creation behavior:**
  - Conflict/object creation routes in `stellaris_codex/api/routers/patches.py` use `build_patch_entry_with_upstream(..., frozen_refs=...)` and pass `upstream_text` into `workspace.upsert_entry(...)`.
  - `POST /api/catalog/send-to-patch` (`stellaris_codex/api/routers/catalog.py:238,242`): use `build_patch_entry_with_upstream(..., frozen_refs=...)` and pass `upstream_text` into `workspace.upsert_entry(...)`.
  - `tech-layout` route (`patches.py:750`): uses `build_patch_entry_with_upstream(..., frozen_refs=...)` and saves through `upsert_entries_batch(..., upstream_texts=...)`.
  - `entries/from-mod` route (`patches.py:518`): saves its decoded file text as `upstream_text` when the source mod is an active layer (and records `source_frozen_ref` from `frozen_refs` if frozen; binary saves hash only).
  - Manual `POST` entries (`patches.py:315`): stay untracked (no upstream baseline written).

---

### 3.3 Shared Upstream Diff Helper (`stellaris_codex/patch/upstream_diff.py`)

Pure-Python module (no FastAPI imports), shared by **both** native patches and external tracked mods:

- `UpstreamDiffResult` (single canonical response shape for both native and external diff endpoints):
  - `available: bool` (`True` when a text diff comparison ran — including `unchanged` and `whitespace_or_encoding_only`; `False` for `binary`, `text_omitted`, `no_baseline`, `new_in_patch`, `digest_unavailable`, `too_large`, `source_not_installed`, `source_not_in_playset`, `source_object_missing`)
  - `reason: str | None`
  - `message: str` (human-readable explanation for every non-diff / binary / omitted / encoding-only state)
  - `is_binary: bool`
  - `changed: bool`
  - `source_registry_id: str`
  - `source_relpath: str`
  - `source_frozen_ref: str` (non-empty when baseline was pinned/created from a frozen copy)
  - `current_is_frozen: bool` (True when active playset's `PlaysetItem.frozen_ref` is set for this source mod)
  - `key: str`
  - `tier: Literal["file", "object"]`
  - `source_pinned_at: str`
  - `source_pin_origin: str`
  - `old_hash: str`
  - `new_hash: str`
  - `unified_diff: str` (Old Upstream → New Upstream via `difflib.unified_diff(..., lineterm="")`)
  - `diff_truncated: bool` (clipped on newline boundary at `DEFAULT_DIFF_MAX_BYTES = 512_000`)
- `compute_upstream_diff(entry, world_index, *, old_text, fork_upstream_map=None, frozen_refs=None, diff_max_bytes=512_000) -> UpstreamDiffResult`:
  - If `entry.source_pin_origin == "new_in_patch"`: returns `available=False`, `reason="new_in_patch"`.
  - Finds source layer in `world_index.layers` (exact `source_registry_id` first, then active fork via `fork_upstream_map`).
  - Computes `new_hash` through a shared helper used identically by `check_entry_staleness()` (handling duplicate `object_id`s identically; empty digest returns `reason="digest_unavailable"`).
  - If `entry.source_is_binary`: returns `available=False`, `is_binary=True`, `changed=(new_hash != entry.source_hash)`, `unified_diff=""`, `reason="binary"`.
  - If `old_text is None`: returns `available=False`, `reason="text_omitted" if entry.source_text_omitted else "no_baseline"`.
  - If either `old_text` or current text exceeds `MAX_UPSTREAM_TEXT_BYTES` (2 MB): returns `available=False`, `changed=(new_hash != entry.source_hash)`, `reason="too_large"` without running `difflib.unified_diff` on multi-MB text.
  - Normalizes **both** `old_text` (strip leading `\ufeff`, `\r\n` → `\n`) and current text (`utf-8-sig`, `errors="replace"`, `\r\n` → `\n`).
  - For object tier: slices current object lines (`read_layer_lines(layer, fe.relpath, obj.start_line, obj.end_line)`).
  - For file tier: reads full current text.
  - If `old_hash != new_hash` and normalized `old_text == new_text`: returns `available=True`, `changed=True`, `unified_diff=""`, `reason="whitespace_or_encoding_only"`.
  - Produces unified diff (`Old Upstream → New Upstream`), clipped at `diff_max_bytes`.

---

### 3.4 Existing Untracked Native Entries — "Pin sources" Workflow

#### Source Suggestion Algorithm (`suggest_patch_sources`)
For each entry in a patch whose `source_registry_id` or `source_hash` is empty (also returning existing `source_pin_origin == "new_in_patch"` entries in their own group so users can undo `new_in_patch` and re-pin):
1. Look up candidate non-patch layers (`layer.layer_index > 0` and not `is_codex_patch_registry_id(layer.registry_id)`), reading each source file at most once per request to compute `current_hash` and `is_binary`:
   - **Hint 1 (Embedded Workshop ID in `source_mod`):** Parse trailing `[<digits>]` (e.g. `"Name [123456789]"` → `mod/ugc_123456789.mod`).
     - **If that Workshop ID is NOT an active layer in `world_index.layers`:** return status/confidence **`"source_not_active"`** with that `registry_id` and **stop**.
     - **If active, verify `source_relpath` (and `entry.key` for object tier) exists in that layer:** if missing, return non-pinnable status **`"source_object_missing"`** (with empty `current_hash`).
   - **Hint 2 (Patch's stored `mod_records.json` links):** Include any mod linked from this patch's `"always load after"` links.
   - **Hint 3 (`source_mod` name match):** Layer whose `mod_name.casefold() == entry.source_mod.casefold()`.
   - **Hint 4 (`source_relpath` + object/file match):** Layer(s) whose `manifest.files` contains `norm(entry.source_relpath)` (and, for `tier == "object"`, an `ObjectDef` matching `entry.key`). If **more than one** non-patch layer matches the same path/object without a Hint 1/2/3 tiebreaker, mark confidence as **`"ambiguous"`** (never `"exact_match"`).
   - **Hint 5 (vanilla fallback):** Only suggest `"vanilla"` if no mod layer matches and vanilla defines `entry.source_relpath` (and `entry.key` for objects).
2. Return ranked candidate sources per entry with confidence label (`"exact_match"`, `"link_match"`, `"name_match"`, `"path_match"`, `"ambiguous"`, `"source_not_active"`, `"source_object_missing"`, `"vanilla"`, `"none"`), `is_frozen: bool` (from active playset's `PlaysetItem.frozen_ref`), `frozen_ref`, and a patch-level summary grouped by source mod. Entries whose `source_relpath` is not found in any active mod can be marked `"new_in_patch"` or left untracked.

#### API Endpoints (`stellaris_codex/api/routers/patches.py`)
1. **`GET /api/patches/{slug}/pin-sources/preview`**
   - Read-only; returns untracked entry count (excluding `source_pin_origin == "new_in_patch"`), a separate `new_in_patch` group (so mis-marked entries can be undone/re-pinned), per-entry suggested source(s) (`registry_id`, `mod_name`, `confidence`, `current_hash`, `is_binary`, `is_frozen`, `frozen_ref`), and all available non-patch layers in the active playset for manual override dropdowns. Reads each source file once per request.
2. **`POST /api/patches/{slug}/pin-sources`**
   - Refuses with HTTP `403` when `state.read_only` is `True`.
   - Body: `{ "pins": [{ "entry_id": str, "source_registry_id": str | None = None, "mark_new_in_patch": bool = False }] }`. (No `source_relpath` override: pinning never changes `source_mod` or `source_relpath`.)
   - **Request validation (`400`):** reject empty `pins`, empty-string `entry_id` or `source_registry_id`, duplicate `entry_id`s, `mark_new_in_patch=True` combined with a non-empty `source_registry_id`, and `mark_new_in_patch=False` with `source_registry_id: None`.
   - **All-or-nothing batch validation:** validate every entry before committing anything; if any entry fails (unknown `entry_id`, missing source layer, file, or object), return `400`/`404` naming **all** failing `entry_id`s in the error detail.
   - For entries with `mark_new_in_patch=True`: sets `source_pin_origin="new_in_patch"`, clears `source_registry_id`/`source_hash`, and removes any stale `upstream/<entry_id>.txt`.
   - For entries with `mark_new_in_patch=False` and a valid `source_registry_id` (including re-pinning an entry previously marked `new_in_patch`): reads current upstream hash + text once per source file outside `state._lock`, sets `source_pin_origin="manual_live"` and `source_frozen_ref = frozen_refs.get(source_registry_id, "")`, and calls `workspace.pin_entry_sources(...)` in **one Git commit** (without touching `patch.json` or `mod_tree/`).
   - Returns updated patch detail + pinned count.
3. **`GET /api/patches/{slug}/entries/{entry_id}/upstream-diff`**
   - Returns `UpstreamDiffResult` JSON (`404` if patch or entry does not exist).
   - Also works for re-pinning one stale entry after reviewing its diff (`POST /api/patches/{slug}/pin-sources` with a single entry).

#### Multi-Source Missing-Source Behaviour (Owner Decision: `DISABLE`)
- **Rule (same for native and external tracked patches, including multi-source patches such as `compat-sort-buildings`):** If **any** tracked non-vanilla source mod is missing from the active playset, `auto_disable_patches_with_missing_sources()` disables the patch (intended behavior).
- **Existing user override preserved:** `missing_dep_override_patch_ids` must continue working for newly pinned native patches and tracked external patches so the user can explicitly turn a patch back on.
- **Active forks satisfy their upstream source** via `fork_upstream_map`.
- **Finalized playsets** are never modified by auto-disable.
- **Non-pinnable entries in preview:** Entries with `"source_not_active"` or `"source_object_missing"` (empty `current_hash`) are shown as non-pinnable (*"enable this mod to pin"* / *"file or object not found"*) and excluded from the batch pin request.
- **Pin sources dialog copy:** Clearly state that pinning turns on missing-source auto-disable protection and display how many source mods the patch will depend on.
- **Auto-disable notice:** Name the missing source mod(s) explicitly.
- **`check_entry_staleness()` changes (`stellaris_codex/patch/staleness.py:301-382`):**
  - Keep the folder-rule check (`rule_changed`) **first** — even for `source_pin_origin == "new_in_patch"`. Replace only the `"unknown"` return *after* the rule check with `None` for `new_in_patch` entries.
  - Make both `source_changed` `detail` strings provenance-aware (e.g. `"since it was pinned on <YYYY-MM-DD>"` for `manual_live`, `"since it was supplied by caller on <YYYY-MM-DD>"` for `caller`, `"since this entry was created"` for `creation`, adding `"(frozen copy)"` when `source_frozen_ref` is non-empty).

---

### 3.5 Truly External Local Mods — Sidecar Store (`stellaris_codex/patch/external_tracking.py`)

Minimal sidecar under `<data_root>/` (external mod folder in `<user_dir>/mod/` is **never** written to):

```text
<data_root>/
  tracked_patches.json                      # registry of tracked external local mods & pinned entries
  tracked_patches/<track_id>/<item_id>.txt  # saved upstream text (never for binaries; 2 MB cap)
```

- **Never created eagerly:** Folder/file is only created when the user tracks their first external mod. Add `/tracked_patches.json` and `/tracked_patches/` to `.gitignore`.
- **Schema (`tracked_patches.json`, `format_version = 1`):**
  ```json
  {
    "format_version": 1,
    "patches": {
      "<track_id>": {
        "track_id": "<slug>",
        "registry_id": "mod/my_local_patch.mod",
        "name": "My Local Patch",
        "created_at": "...",
        "updated_at": "...",
        "entries": [
          {
            "entry_id": "...",
            "tier": "file",
            "category": "common/buildings",
            "key": "common/buildings/00_fix.txt",
            "rule": "LOAD_ORDER",
            "source_registry_id": "mod/ugc_12345.mod",
            "source_relpath": "common/buildings/00_fix.txt",
            "source_hash": "...",
            "source_pinned_at": "...",
            "source_pin_origin": "manual_live",
            "source_is_binary": false,
            "source_text_omitted": false,
            "source_frozen_ref": ""
          }
        ]
      }
    }
  }
  ```
- **Corrupt / unreadable / newer-version sidecar safety:** If `tracked_patches.json` exists but cannot be parsed or has `format_version > 1`, refuse all writes and never overwrite it; return an error naming the file and how to recover (rename it manually or trigger an explicit reset that quarantines the unreadable file).
- **Backups inclusion (`stellaris_codex/backups.py`):** Add **only** `tracked_patches.json` to `_CODEX_FILES` (treating it as optional so absent files are not reported in `missing`), and copy `tracked_patches/` via the optional `_copytree` branch used for `playsets` (`backups.py:440-444`).
- **Concurrency, validation & ordering:** Hold `state._lock` for sidecar read-modify-write mutations; validate `track_id` with `validate_slug` and `item_id`/`entry_id` with `validate_entry_id`; write text files first and registry last on add/pin, and delete registry entry first and text files last on delete. List tracked external mods whose `.mod` file is no longer installed with an **Untrack** action.
- **Reuse existing engines directly:**
  - Convert each external entry to a lightweight `PatchEntry` for `check_entry_staleness()` and `compute_upstream_diff()`.
  - Extend `auto_disable_patches_with_missing_sources()` (and `reconcile_missing_dep_overrides()`) in `staleness.py` to accept an optional `external_store: ExternalPatchStore | None = None` parameter so tracked external local mods get the exact same missing-source auto-disable protection as native `codex_patch_*` mods!
- **Atomic writes & read-only safety:** Uses `atomic_write_json` / `atomic_write_text` and refuses mutations when `read_only=True`.
- **API Endpoints (dedicated `/api/external-patches` prefix — no route-order conflict with `/api/patches/{slug}`):**
  - `GET /api/external-patches` — lists tracked external mods with live staleness status, plus eligible untracked local mods (non-`ugc_*`, non-`codex_patch_*`, non-`codex_frozen_*`).
  - `POST /api/external-patches` — track an external local mod (requires ≥1 pinned source entry; schema and API accept both `"file"` and `"object"` tiers).
  - `POST /api/external-patches/{track_id}/pin` — add or re-pin source entries (`manual_live` plus `source_frozen_ref`).
  - `GET /api/external-patches/{track_id}/entries/{entry_id}/upstream-diff` — returns `UpstreamDiffResult`.
  - `DELETE /api/external-patches/{track_id}` — stop tracking and delete `<data_root>/tracked_patches/<track_id>/`.
  - *Auto-disable call sites:* Pass `external_store` at both call sites of `auto_disable_patches_with_missing_sources()` and `reconcile_missing_dep_overrides()` (`stellaris_codex/api/state.py:637,646` and `stellaris_codex/api/routers/playsets.py:499,508`).

---

### 3.6 Frontend UI (Minimal, Focused Additions in `PatchBuilderView.tsx`)

1. **Native Patch Detail — "Pin sources" button & modal (`PinSourcesModal.tsx`):**
   - Shown on any native patch that has untracked entries (with a subtle badge like `"46 untracked"`).
   - Opens a clean table listing untracked entries grouped by suggested source mod, with a dropdown per entry (or per group to apply to all entries from the same mod in one click).
   - Explicitly states: *"Pins today's installed upstream text as your baseline (labeled 'pinned on <today>' — or 'pinned from frozen copy on <today>' when a frozen copy is active). This does not verify the patch was written against today's version. Pinning enables missing-source auto-disable protection: this patch will depend on **N** source mod(s) and will be disabled automatically if any is missing from the active playset."*
   - Entries whose embedded `[workshop_id]` is not an active layer (`"source_not_active"`) are shown with *"enable this mod to pin"* and excluded from the batch submit.
   - Confirm calls `POST /api/patches/{slug}/pin-sources` and refreshes patch detail + staleness.
2. **Entry Staleness Badge & Upstream Diff Modal (`UpstreamDiffModal.tsx`):**
   - One canonical label per `source_pin_origin` (appending `(frozen copy)` when `source_frozen_ref` is non-empty):
     - `"creation"` → `created on YYYY-MM-DD` (or `created from frozen copy on YYYY-MM-DD`)
     - `"manual_live"` → `pinned on YYYY-MM-DD` (or `pinned from frozen copy on YYYY-MM-DD`)
     - `"caller"` → `baseline from YYYY-MM-DD`
     - `"new_in_patch"` → `new in this patch` (excluded from untracked counts and auto-disable; `rule_changed` still shown)
   - When an entry is `source_changed` (or has a saved baseline), add a **View Upstream Diff** button that opens `UpstreamDiffModal` showing **Old Upstream → New Upstream** (or `message` for `binary`, `whitespace_or_encoding_only`, `too_large`, `text_omitted`, `no_baseline`, `digest_unavailable`), plus a **Re-pin to Current Upstream** action.
3. **Small "Tracked External Mods" section (collapsed/compact list in `PatchBuilderView`) & `App.tsx` override gates:**
   - Designed for ~6 external local mods: lists each tracked mod (including uninstalled tracked mods) with staleness badge, missing-source status, **View Diff**, **Pin/Re-pin**, and **Untrack**.
   - **Track Local Mod** button opens a compact modal picking from untracked local mods and selecting `≥1` source mod/file (`file`-tier in the UI to keep it small; `"object"` tier stays supported in the store/API for callers).
   - **Override gates in `web/src/App.tsx:655` and `1234`:** Extend both `CODEX_PATCH_ID_RE` checks so tracked external mod IDs returned by `GET /api/external-patches` are also included in `explicitly_enabled_patch_ids` when re-enabled via checkbox.

---

## 4. Verification Plan

1. **Backend unit tests (`python -m pytest -q`):**
   - `tests/test_upstream_diff.py`: `upstream/<entry_id>.txt` write/read/delete/rollback, `_entry_from_dict()` round-trip for all new fields, pin preservation (empty-source upsert preserves pin; non-empty without `upstream_text` preserves pin; `source_mod` rename does not drop pin; changed `source_relpath`/`key` raises `ValueError` unless `clear_source_pin=True` or complete new pin; `clear_source_pin=True` wins over incoming fields), pin after deploy leaves `needs_deploy == False` and no `patch_needs_deploy` or `patch_undeployed` warning, never-deployed patch has `needs_deploy is False` and still triggers `patch_undeployed`, pin then redeploy sets `last_deployed_sha == latest_sha`, unknown `last_deployed_sha` sets `needs_deploy == True`, re-pinning updates `source_pinned_at`, 2 MB cap (`source_text_omitted` and `too_large` diff guard), binary hash-only handling, `deploy_patch()` never deploys `upstream/`, `upsert_entry` / `upsert_entries_batch` caller API with `upstream_texts` & `clear_source_pins`, `pin_entry_sources()` with `SourcePinInput(..., source_pin_origin="caller")` leaving `patch.json` untouched and committing pre-existing dirt first, `extract_object_hash_and_slice()` (including mixed-case path normalization), `build_patch_entry_with_upstream` reads from `tracked` layer (not Codex patch `source`) with `source_pin_origin="creation"` + `source_frozen_ref` from `PlaysetItem.frozen_ref`, `compute_upstream_diff` (object & file tier, duplicate `object_id` parity with `check_entry_staleness`, binary, unchanged, file-tier CRLF/BOM `whitespace_or_encoding_only`, CRLF read normalization, `new_in_patch`, `digest_unavailable`, missing baseline, truncation), `check_entry_staleness` (`new_in_patch` + blocked live rule still returns `rule_changed`; provenance-aware `source_changed` details), and `suggest_patch_sources` (`[workshop_id]` parsing, `"source_not_active"` stops without fallback, `"source_object_missing"`, `new_in_patch` undo group, `mod_records` links, `"ambiguous"` multi-mod path).
   - `tests/test_external_patch_tracking.py`: `ExternalPatchStore` CRUD, never creates folder eagerly, never writes to external mod dir, corrupt/`format_version > 1` sidecar refuses writes with recovery message, `validate_slug`/`validate_entry_id` path safety, reuses `check_entry_staleness()` and `compute_upstream_diff()`, `auto_disable_patches_with_missing_sources()` disables multi-source native & external patches when any single source is missing (naming the missing mods), `missing_dep_override_patch_ids` keeps a patch enabled, an active fork of the source satisfies the dependency via `fork_upstream_map`, and finalized playsets are left alone.
   - `tests/test_patch_pin_routes.py`: `pin-sources/preview` (including `source_not_active`, `source_object_missing`, `new_in_patch` group), `pin-sources` (all-or-nothing validation listing all failing `entry_id`s, `400` on `None`/duplicates/`mark_new_in_patch` conflict, `403` in `read_only=True`, single-commit batch pin, re-pinning `new_in_patch`), `POST /api/catalog/send-to-patch` saving `upstream_text`, `upstream-diff`, and `/api/external-patches*` routes (`400`/`404`, `read_only=True`, uninstalled tracked mod listing).
   - `tests/test_backups.py`: optional `tracked_patches.json` + `tracked_patches/` copied when present and not listed in `missing` when absent.
   - `tests/test_error_log_diff.py` & `tests/test_validate.py`: existing `patch_undeployed` / `patch_needs_deploy` assertions remain green (and pin-only commit emits neither).
   - Update pinned route list, registration order, and counts in `tests/test_api.py`.
2. **Frontend checks (sequential, not concurrent with pytest):**
   - `npm run lint --prefix web`, `npm test --prefix web`, `npx tsc --noEmit -p web/tsconfig.json`, `npm run build --prefix web`.
   - Vitest tests covering `PinSourcesModal`, canonical origin labels (`created on`, `pinned on`, `from frozen copy`, `new in this patch`), `UpstreamDiffModal`, compact `Tracked External Mods` section, and checkbox re-enable of a tracked external mod sending `explicitly_enabled_patch_ids` in `App.tsx`.
   - Rebuilt `stellaris_codex/static/` committed.
3. **Documentation & hygiene:**
   - Add `/tracked_patches.json` and `/tracked_patches/` to `.gitignore`.
   - Update `CHANGELOG.md`, `ARCHITECTURE.md`, and `README.md`.
