# Phase 3 Plan: Mod File Listing & Whole-File Patch Creation API Routes

**Spec:** `docs/specs/2027-01-01-fork-mod-and-whole-file-patch-design.md` (§2.4)  
**Phase:** 3 of 4 (`whole-file-patch-api`)  
**Base HEAD:** Phase 2 (`30e9488`) on `feat/fork-mod-and-whole-file-patch`  
**Goal:** Add read-only `GET /api/mods/files` (fast `mod_manifests` lookup for indexed layers, disk/zip fallback otherwise, `is_non_mod_relpath` hidden, extension-based `is_text`, fail-closed `409` on invalid pinned snapshots) and `POST /api/patches/{slug}/entries/from-mod` (always `tier="file"`, `rule="LOAD_ORDER"`, exact original path with no `target_filename`, `sha256("file:{category}:{key}")[:16]`, same-relpath duplicate detection across all `tier="file"` entries returning `409` with `code: "entry_exists"` unless `replace: true`, `32 MB` text / `256 MB` binary caps, strict UTF-8 else binary blob, and source tracking only when enabled in the active playset), plus focused pytest tests.

---

## Step 1: Schemas (`stellaris_codex/api/schemas.py`)
- Add `CreatePatchEntryFromModRequest(BaseModel)`:
  - `source_registry_id: str`
  - `source_relpath: str`
  - `replace: bool = False`
- Add `ModFileItemDto(BaseModel)`:
  - `relpath: str`
  - `size: int`
  - `is_text: bool`
- Add `ModFilesResponse(BaseModel)`:
  - `registry_id: str`
  - `total_count: int`
  - `truncated: bool`
  - `files: list[ModFileItemDto]`

## Step 2: `GET /api/mods/files` (`stellaris_codex/api/routers/playsets.py`)
- Add a small shared helper `_resolve_mod_descriptor_fail_closed(state, registry_id)`:
  - Look up `active_ps = state.get_active_playset()`.
  - If `active_ps` contains an enabled item with `item.registry_id == registry_id` and `item.frozen_ref`:
    - Call `state.effective_descriptors_for_playset(active_ps)`.
    - If `registry_id` is missing from the returned effective map, raise HTTP `409` with the matching frozen warning (never fall back to live `state.descriptor_map`).
    - Return `(eff_map[registry_id], True)` (`is_active_layer = True`).
  - Otherwise look up `state.descriptor_map.get(registry_id)` (raising `404` if absent) and check whether `registry_id` is an enabled layer in `state.world_index.layers`.
- Define `_TEXT_EXTENSIONS` (e.g. `.txt`, `.yml`, `.yaml`, `.gui`, `.gfx`, `.asset`, `.mod`, `.lua`, `.shader`, `.fxh`, `.json`, `.csv`, `.md`, `.ini`, `.cfg`, `.xml`, `.log`) for fast extension-based `is_text(relpath)`.
- Implement `GET /api/mods/files(registry_id: str, search: str = "", limit: int = Query(default=500, ge=1, le=5000))`:
  - Resolve descriptor via `_resolve_mod_descriptor_fail_closed`.
  - If `registry_id` is an active layer present in `state.mod_manifests` (keyed properly with `layer_cache_key` / `frozen_ref`): read `(relpath, fe.size)` directly from `manifest.files` (already indexed for loose & zip).
  - Otherwise walk loose folder (skipping symlinks escaping root) or list `.zip`/`.bin` entries (validating via `_validate_safe_relpath`).
  - Filter out any path where `is_non_mod_relpath(relpath)` is `True` (`stellaris_codex/index/cache.py:198`).
  - Apply case-insensitive substring filter on `search.strip()` if non-empty.
  - Sort by lowercase `relpath`, compute `total_count`, slice to `limit`, and return `{ registry_id, total_count, truncated: total_count > len(sliced), files }`.

## Step 3: `POST /api/patches/{slug}/entries/from-mod` (`stellaris_codex/api/routers/patches.py`)
- Refuse `403` when `state.read_only` is `True`.
- Validate `slug` with `_validate_slug_or_400(slug)`.
- Validate `req.source_relpath` using `_validate_safe_relpath` (raising `400` on traversal/absolute paths) and reject (`400`) when `is_non_mod_relpath(relpath)` is `True`.
- Resolve source descriptor via `_resolve_mod_descriptor_fail_closed(state, req.source_registry_id)` (raising `409` on invalid/missing pinned snapshot, `404` on unknown mod).
- Read raw bytes from loose folder (rejecting symlinks leaving mod root) or `.zip`/`.bin` archive:
  - Enforce caps before committing:
    - Try strict UTF-8 decode (`raw_bytes.decode("utf-8", errors="strict")`). **No** CP1252 fallback.
    - If valid UTF-8: reject `400` if `len(raw_bytes) > 32 * 1024 * 1024` (`32 MB`); `content_kind = "text"`.
    - If invalid UTF-8 (`UnicodeDecodeError`): reject `400` if `len(raw_bytes) > 256 * 1024 * 1024` (`256 MB`); `content_kind = "binary"`.
- Compute:
  - `category`: normalized parent folder of `relpath` (`relpath.rsplit("/", 1)[0].lower()` if `"/"` in `relpath` else `""`).
  - `key`: `relpath.lower()`.
  - `entry_id`: `hashlib.sha256(f"file:{category}:{key}".encode("utf-8")).hexdigest()[:16]`.
  - Always `tier = "file"`, `rule = "LOAD_ORDER"`, `target_filename = relpath`.
- **Source tracking:**
  - If `source_registry_id` is an enabled layer of the active playset: set `source_mod = desc.name`, `source_registry_id = req.source_registry_id`, `source_relpath = relpath`, `source_hash = hashlib.sha256(raw_bytes).hexdigest()`.
  - Otherwise (disabled/unlisted mod): set `source_mod = desc.name`, `source_registry_id = ""`, `source_relpath = relpath`, `source_hash = ""` so auto-disable never switches off the patch.
- **Duplicate detection across ALL `tier="file"` entries:**
  - Under `state._lock`, load existing entries via `state.workspace.load_entries(valid)`.
  - Compare resolved relpath (`_resolve_entry_relpath(existing, valid).lower()`) against `relpath.lower()` across every existing `tier="file"` entry (regardless of how it was created).
  - If a match exists and `not req.replace`: return `JSONResponse(status_code=409, content={"detail": f"File '{relpath}' is already in patch '{valid}'. Pass replace=true to overwrite existing edits.", "code": "entry_exists", "existing_entry_id": existing.entry_id})`.
  - If a match exists and `req.replace`: remove or overwrite using `existing.entry_id` (cleanly replacing its blob if switching binary ↔ text).
  - Save via `state.workspace.upsert_entry(valid, entry, binary_bytes=raw_bytes if content_kind == "binary" else None)` and return `{"entry": asdict(saved), "patch": patch_detail, "replaced": bool(match)}`.

## Step 4: Tests & Verification
- Add `tests/test_whole_file_patch_api.py` covering:
  - `GET /api/mods/files`: indexed layer served from `mod_manifests`, non-indexed loose & `.zip`/`.bin` archive walked on disk, `is_non_mod_relpath` hidden, extension-based `is_text`, `search` + `limit` + `truncated`, traversal rejected, invalid/missing pinned snapshot returns `409` (no live fallback).
  - `POST /api/patches/{slug}/entries/from-mod`:
    - Text file (`tier="file"`, `rule="LOAD_ORDER"`, `target_filename == source_relpath`, `entry_id == sha256(f"file:{category}:{key}")[:16]`, `source_registry_id` & `source_hash` set when enabled).
    - Invalid UTF-8 file stored as `content_kind="binary"` byte-for-byte in `blobs/<entry_id>.bin` (no CP1252 fallback).
    - Disabled/unlisted mod leaves `source_registry_id == ""` and `source_hash == ""` (patch is NOT auto-disabled).
    - Adding the same whole file twice returns `409` with `code == "entry_exists"` and preserves user edits; retrying with `replace=True` updates it.
    - Same-path collision with a conflict-derived `tier="file"` entry returns `409` with `code == "entry_exists"`.
    - Rejects `is_non_mod_relpath` (`descriptor.mod`), traversal (`../x.txt`), `read_only` (`403`), missing pinned snapshot (`409`), and oversized text (`>32 MB` mocked) / binary (`>256 MB` mocked) with `400`.
- Update `tests/test_api.py` route count (`+2`: `GET /api/mods/files`, `POST /api/patches/{slug}/entries/from-mod`).
- Run `ruff check stellaris_codex tests` and targeted pytest suites (including `tests/test_whole_file_patch_api.py`, `tests/test_api.py`, `tests/test_mod_fork.py`).
