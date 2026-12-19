# Conflict Acceptance, Inline Resolution & Validation Triage — Design Specification

**Date:** 2026-12-19
**Status:** Implemented (2026-12-19)
**Parent Project:** Codex: Stellaris

---

## 1. Intent & Why

Large Stellaris playsets routinely produce thousands of file-level and Clausewitz object-level conflicts where the current winner is **already intentional**—for example, a dedicated compatibility patch, UI overhaul, or late-loaded balance mod overriding an upstream mod as designed.

Today, while **Codex: Stellaris** lets users slice the conflict table transiently by `scope`, `tier`, `rule`, `category`, `mod`, and `search`, the only persistent ways to shrink the unresolved queue are `Hide Identical` and `Hide Patched` (which requires authoring a local Codex patch mod). There is no way to:
1. Mark single or bulk conflicts as **accepted** ("the current winning resolution is intended") so the remaining list and badges act as a true unreviewed work queue—and undo or bulk-unaccept those decisions cleanly.
2. Preview and apply a Tier 1 (`LOAD_ORDER`) mod-order flip directly from a conflict row—seeing collateral winner changes and dependency warnings upfront—without hunting through a 150+ mod list.
3. Filter conflicts separately by **Winning Mod** vs. **Overridden Mod**, click category count chips, or run multi-token searches across mod names alongside object keys and file paths.
4. Dismiss known/harmless warnings in the **Validate** tab (Baseline Health Audit and Script Impact) with evidence-bound keys that automatically re-surface when underlying affected files, dependencies, versions, or patch deploy states change.

This specification adds per-playset, fingerprint-bound conflict acceptance (single, checkbox multi-select, and bulk-filtered with full UI inverse/undo), guarded Tier-1 relative-reorder preview & apply, richer conflict filtering, and Validate finding ignore/unignore triage.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Per-playset sidecar triage persistence (`playsets/.triage/<slug>.json`):** Store accepted conflict fingerprints and ignored validation finding records per playset using atomic writes (quarantining any corrupt sidecar file to `.corrupt.<timestamp>` rather than silently clobbering it), without bloating `playsets/<slug>.json` or churning the 25-entry load-order Undo snapshot ring buffer.
- **Resolution- & identity-bound conflict fingerprints:** Bind each conflict acceptance to `tier + category + key + identical + winning_mod + sorted(overridden_mods)` so an accepted conflict stays hidden across routine updates by the same winner, but **automatically re-surfaces** if:
  - a load-order change, newly enabled mod, or removed mod changes who wins or which mods collide, or
  - two previously byte-identical files (`identical=True`) diverge in content (`identical=False`).
- **Single, checkbox-selected, and bulk-filtered acceptance (with full UI inverse):**
  - Single-conflict **Accept / Accepted (Unaccept)** button on each row in `ConflictsView.tsx` and in `ConflictDiffDrawer.tsx`.
  - Per-row selection checkboxes (with header select-all-on-page) and a bulk action bar for **Accept Selected (N)** / **Unaccept Selected (N)**.
  - **Accept All Matching Filter (N)** button (with confirmation when `N > 25`) AND symmetric **Unaccept All Matching Filter (N)** when `Show Accepted` is active—plus an immediate **Undo** action in the completion toast carrying the newly added fingerprints.
  - Hidden by default (`include_accepted = false`), with a **`Show Accepted (N)`** toggle pill displaying accepted rows dimmed with an `Accepted` badge and 1-click `Unaccept`.
- **Actionable unreviewed conflict badges:** Keep `status.mod_conflicts` raw for backward compatibility, and add `non_identical_mod_conflicts`, `accepted_mod_conflicts` (non-identical accepted), and `unreviewed_mod_conflicts` (`non_identical_mod_conflicts - accepted_mod_conflicts`) in `GET /api/status` so `TopBar` and the **Conflicts & Overrides** tab badge drop cleanly to **`0`** when all non-identical `mod_conflict` rows are accepted. (Per-mod `win_count` / `loss_count` in Load Order and `ModInspectorDrawer` intentionally continue reporting raw physical engine wins/losses.)
- **Guarded Tier-1 load-order flip preview & apply (respecting whole-mod collateral & dependencies):**
  - **Tier 1 `LOAD_ORDER` rows only** (where both winner and at least one overridden layer are active non-vanilla, non-`codex_patch_*` mods; **`REPLACE_PATH` rows are excluded** because moving a `replace_path` mod activates or suppresses entire folders): show an inline **`Flip Order…`** button that opens a lightweight **Reorder Preview Modal** (`dry_run=true`).
  - The preview lets the user choose between **`Move <Loser> after <Winner>`** and **`Move <Winner> before <Loser>`**, displays how many conflicts between the pair flip vs. **collateral file/object winner changes on third mods** and **resurfaced accepted conflicts**, checks `.mod` dependencies (blocking/warning on new `late_dependency` violations unless explicitly overridden), notes that applying invalidates cached Script Impact / Disabled-Mod Triage reports, and records a dedicated, un-coalesced **`pre_reorder_conflict`** Undo snapshot on apply.
  - Also memoize lazy VFS asset SHA-256 digests (`_lazy_file_sha256`) in memory so `dry_run` reorder previews and `resolve_active()` avoid re-reading gigabytes of unchanged colliding binary assets.
  - **Tier 2 (`LIOS` / `FIOS` / `LOCA_REPLACE` / `LOCA_ORDINARY` / `UNKNOWN_DEFAULT`) & other rows:** Omit load-order reorder buttons (even on the rare subfolder same-basename tie rows where `resolver.py` breaks ties by layer, moving an entire mod carries heavy Tier-1 collateral whereas filename patching is surgical) and label the row drawer action accurately (**`Inspect / Patch`** when patchable, or **`Inspect Diff`** for `MERGE` / `DUPL` / `REPLACE_PATH`).
- **Sharper conflict filtering & pagination:**
  - Multi-token case-insensitive AND search matching `key`, `category`, `resolution_reason`, participating `mod_name`, `registry_id`, and `relpath`.
  - Separate **Winning Mod** and **Overridden Mod** dropdown filters (while preserving the existing `mod` query parameter for "any touching mod" jump links).
  - Clickable **Category Chips** with live matching counts (computed pre-category-filter so sibling chips stay visible) alongside the category prefix input.
  - Configurable page size (`25`, `50`, `100`).
- **Validate tab `Ignore` / `Show Ignored (N)` triage (content-bound & truncation-exact):**
  - Deduplicate enabled mod IDs in `audit_baseline`, make directed pair `finding_id`s unique (`dependent -> target` discriminator so mutual fuzzy dependencies never collide), and bind Baseline ignores to a **canonical evidence digest** (`evidence_hash`) so growing `error.log` hit lists, newly clobbered `replace_path` files, newly beaten `FIOS` keys, or changed mod/game versions automatically re-surface the finding (while unrelated layer-index shifts do not).
  - Retain the full pre-cap `all_findings` tuple in memory on `ScriptImpactReport` (`findings` stays capped at `500` per HTTP response) so ignoring/unignoring under truncation (`> 500` findings) backfills findings `501+` and recomputes `total_findings`, `summary`, `affected_mod_count`, and `override_groups` **exactly** in milliseconds without an 85-second re-scan.
- **Playset lifecycle portability:** Copy `.triage/<slug>.json` on playset `clone_from`, delete it on `delete_playset`, and support optional `"codex_triage"` round-tripping on JSON playset export (`include_triage=true`) and import (applied to the newly allocated import slug whenever present).

### Non-Goals
- Inline Clausewitz text diff snippets on every table row in `ConflictsView` (diffs remain on-demand in `ConflictDiffDrawer`).
- Mutating third-party Workshop mods or altering `WorldIndex` conflict resolution rules.
- Triage/ignore on Disabled-Mod Triage (`candidates`) or What-If simulation reports.

### Anti-Goals & Hard Constraints
- **Never perform blind 1-click whole-mod moves from a single file conflict row:** Always preview collateral winner changes and dependency violations (and refuse unacknowledged `late_dependency` breakage with `HTTP 409` on the API unless `allow_dependency_violation=True`).
- **Never offer load-order reorder buttons on `REPLACE_PATH` or Tier 2 rows.**
- **Never churn or coalesce load-order snapshots unexpectedly:** Triage edits never create `PlaysetStore` snapshots; confirmed `Flip Order` moves create an explicit, labelled `pre_reorder_conflict` snapshot (never coalesced into `auto_edit`).
- **Never overwrite corrupt user sidecars silently:** Quarantine unreadable `.triage/<slug>.json` files to `<slug>.json.corrupt.<timestamp>` on the next writable load/save and surface a warning.
- **Never break Paradox Launcher / Irony JSON export compatibility:** Default `GET /api/playsets/{slug}/export/json` omits `"codex_triage"` unless `include_triage=true` is passed.
- **Respect `read_only` mode (`--check`, `--validate`):** Read existing `.triage/<slug>.json` files if present, but never create directories, quarantine files, or write anything to disk when `read_only=True`.

---

## 3. Approaches Considered

1. **Approach A — Per-playset sidecar store (`playsets/.triage/<slug>.json`) *(Selected)*:**
   - *How it works:* `PlaysetTriageStore` (`stellaris_codex/playsets/triage.py`) persists accepted conflict fingerprints and ignored finding records per playset in `playsets/.triage/<slug>.json` via `atomic_write_json`, hooked into playset clone, delete, and optional JSON export/import.
   - *Trade-off:* One sidecar folder under `playsets/` (already covered by `/playsets/` in `.gitignore`), in exchange for `< 10 ms` atomic writes even at 6,000+ accepted conflicts, zero bloat in `playsets/<slug>.json`, zero Undo snapshot churn, and clean per-playset isolation.
2. **Approach B — Embed triage maps directly inside `playsets/<slug>.json`:**
   - *Trade-off:* Single file per playset, but adds up to ~1.5 MB of triage JSON to every load-order drag/save on large playsets and couples load-order writes to triage mutations. Rejected.
3. **Approach C — Workspace-wide global triage store (`<data_root>/triage.json`):**
   - *Trade-off:* Shares acceptances across sibling playsets automatically, but prevents two playsets from making different triage choices on the same mod collision. Rejected.

---

## 4. Detailed Design

### 4.1 Resolution Fingerprints, Finding Keys & `PlaysetTriageStore` (`stellaris_codex/playsets/triage.py`)

#### 1. Conflict Resolution Fingerprint
Given a `ConflictRecord` and layer-to-`registry_id` map (`0 -> "vanilla"`, `layer.layer_index -> layer.registry_id`):
- `winner_reg`: `registry_id` for `conflict.winner_layer` (fallback: winning timeline entry's `registry_id`, or `"vanilla"`).
- `loser_regs`: sorted, deduplicated `registry_id`s for `conflict.losing_layers` (excluding `winner_reg`).
- `id_flag`: `1` if `conflict.identical` else `0`.
- Canonical payload:
  ```text
  f"{conflict.tier}:{conflict.category}:{conflict.key}|id={id_flag}|win={winner_reg}|lose={','.join(loser_regs)}"
  ```
- `resolution_fingerprint`: `hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]`.

#### 2. Unique Baseline `finding_id` & Evidence-Bound Ignore Digest
- **Unique `finding_id`s (`validate/rules.py` & `validate/baseline.py`):**
  - Deduplicate `enabled_regs` on first occurrence in `audit_baseline` (matching `resolve_active`) so duplicate playset rows cannot emit duplicate per-mod `finding_id`s.
  - Extend `make_finding_id(code: str, registry_ids: tuple[str, ...] | list[str], *, directed: bool = False) -> str`: when `directed=True` (used for `dependency_name_mismatch`, `disabled_dependency`, and `late_dependency` where `(dependent_reg_id, target_reg_id)` is ordered), preserve `(reg_id, target_id)` order instead of sorting, eliminating mutual-dependency ID collisions while keeping single-mod and symmetric multi-mod IDs unchanged.
- **Canonical `evidence_hash` on `AuditFinding`:**
  - Add `evidence_hash: str = ""` to `AuditFinding` (`sha256` 16-char hex of canonical, layer-index-independent evidence):
    - `engine_log_errors`: sorted affected `norm_relpath`s *(excludes per-path hit counts so repeated runtime lines for an already-errored file keep the ignore intact, while any new failing file path resurfaces it)*
    - `missing_dependency`: sorted `missing_deps`
    - `disabled_dependency`: `(reg_id, target_id, sorted(dep_names))`
    - `dependency_name_mismatch`: `(reg_id, target_id, sorted(dep_names_and_kinds))`
    - `late_dependency`: `(reg_id, target_id, sorted(dep_names))` *(excludes numeric layer indices so unrelated load-order shifts above both mods do not invalidate the ignore, while descriptor dependency-name changes do)*
    - `replace_path_clobber`: sorted clobbered `relpath`s
    - `vanilla_wins_fios`: sorted beaten object keys
    - `major_version_older` / `minor_version_older` / `version_invalid` / `version_newer`: `(supported_version, compat_version)`
    - `dead_mod`: sorted `(relpath, file_digest, shadowing_winner_reg_or_replace_path)` tuples
    - `missing_mod_files`: `(reg_id, path, archive, version, supported_version)`
    - `workshop_delisted`: `(reg_id, remote_file_id, steam_result, steam_updated_at, version, supported_version)`
    - `patch_needs_deploy`: `(reg_id, latest_sha, last_deployed_sha)`
    - `patch_not_in_playset`: `(reg_id, last_deployed_sha, in_playset_disabled)`
    - `unregistered_local_mod`: `(reg_id, name, path, archive, version, supported_version)`
    - `duplicate_workshop_id` / `duplicate_mod_name`: shared identifier + sorted `(reg_id, name)` pairs
    - `missing_descriptor`: `finding_id` *(no `.mod` file exists on disk beyond `reg_id`)*
  - An ignored Baseline finding (`key = f"baseline:{finding.finding_id}"`) counts as actively ignored **only while** `stored_record["evidence_hash"] == finding.evidence_hash`. If newly affected `error.log` file paths, newly clobbered files, new patch commits, or a changed target game version change `evidence_hash`, the finding automatically re-surfaces as unignored!
- **Script Impact finding key:**
  - `key = f"script_impact:{finding.finding_id}"`, with `evidence_hash = sha256(f"{finding.finding_id}|{finding.call_site_count}")[:16]` (re-surfaces if new broken call sites appear for that symbol).

#### 3. Sidecar Schema & Corrupt-File Safety (`playsets/.triage/<slug>.json`)
```json
{
  "schema_version": 1,
  "slug": "codex-collection",
  "updated_at": "2026-12-19T08:00:00Z",
  "accepted_conflicts": {
    "a1b2c3d4e5f60718": {
      "conflict_id": "9f8e7d6c5b4a3210",
      "tier": "object",
      "category": "common/buildings",
      "key": "building_research_lab_1",
      "winner_registry_id": "mod/ugc_200.mod",
      "accepted_at": "2026-12-19T08:00:00Z"
    }
  },
  "ignored_findings": {
    "baseline:1122334455667788": {
      "source": "baseline",
      "finding_id": "1122334455667788",
      "evidence_hash": "99aabbccddeeff00",
      "code": "missing_dependency",
      "title": "Optional dependencies not installed for Mod A",
      "ignored_at": "2026-12-19T08:00:00Z"
    }
  }
}
```
- **Corrupt sidecar recovery:** If `<slug>.json` cannot be parsed as a valid dict:
  - When `read_only=True`: log/record a warning in `last_warnings` and return empty maps without touching disk.
  - When `read_only=False`: rename `<slug>.json` to `<slug>.json.corrupt.<YYYYMMDD-HHMMSS>` before returning empty maps / writing updates so user data is preserved for inspection.

---

### 4.2 Performance Memoization & Backend API Endpoints

#### 0. In-Memory VFS Asset Digest Memoization (`index/vfs.py` & `api/state.py`)
- `_lazy_file_sha256` currently re-reads colliding binary assets from disk/zip on every `build_vfs_plan` call because `FileEntry.sha256` is `""` on frozen manifest entries (`~1.28 GB` read / `~1.7 s` on a 154-mod playset).
- Add an optional `digest_cache: dict[tuple[str, str, int, int], str] | None = None` parameter keyed by `(layer.registry_id, fe.relpath, fe.size, fe.mtime_ns)` to `build_vfs_plan` / `resolve_world_index`, owned by `CodexState` (cleared only on `force_rebuild=True`). Subsequent `resolve_active()` and `reorder-relative` dry-run previews reuse computed SHA-256 digests in memory with zero repeat asset disk reads.

#### 1. `GET /api/status` (`StatusResponse`)
- Keep `mod_conflicts` (raw total, including identical) unchanged.
- Add:
  - `non_identical_mod_conflicts: int = 0` (`c.scope == "mod_conflict" and not c.identical`)
  - `accepted_mod_conflicts: int = 0` (count of current `c.scope == "mod_conflict" and not c.identical` records accepted in the active playset)
  - `unreviewed_mod_conflicts: int = 0` (`non_identical_mod_conflicts - accepted_mod_conflicts`)
  - `accepted_conflicts_total: int = 0` (all accepted current conflicts across all scopes/identicals)
- In `cli.py --check`: append `(unreviewed=<unreviewed_mod_conflicts>, accepted=<accepted_mod_conflicts>)` when `accepted_conflicts_total > 0`.

#### 2. `GET /api/conflicts` (`api/routers/conflicts.py`)
- Take `state._lock` when snapshotting `world_index`, `active_slug`, `patched_map`, and `accepted_map` so concurrent playset switches cannot tear state.
- Query parameters:
  - Existing: `scope`, `tier`, `rule`, `category`, `mod`, `search`, `hide_identical`, `hide_patched`, `limit` (`1..500`), `offset` (`>= 0`).
  - New: `winner_mod: str | None = None`, `loser_mod: str | None = None`, `include_accepted: bool = False`.
- Multi-token AND search across `c.key`, `c.category`, `c.resolution_reason`, and every timeline entry's `mod_name`, `registry_id`, and `relpath`.
- Response payload (`total` is existing, now reflecting `include_accepted`):
  - `accepted_count: int` (matching all active filters *except* `include_accepted` where `accepted == True`)
  - `unaccepted_count: int` (matching all active filters *except* `include_accepted` where `accepted == False`)
  - `category_counts: list[{"category": str, "count": int}]` (top 12 normalized category prefixes across conflicts matching all active filters *except* `category`, respecting `include_accepted`)
  - Each serialized item in `items` (and `GET /api/conflicts/{conflict_id}/diff`) adds `resolution_fingerprint: str`, `accepted: bool`, `accepted_at: str | None`.

#### 3. `POST /api/conflicts/accept` & `POST /api/conflicts/unaccept`
- **Strict request contract (mutual exclusivity):**
  - `AcceptConflictsRequest`: `conflict_ids: list[str] = []`, `accept_filtered: bool = False`, `filters: ConflictFilterPayload | None = None`.
    - Valid mode 1: `bool(conflict_ids) and not accept_filtered and filters is None`.
    - Valid mode 2: `accept_filtered is True and filters is not None and not conflict_ids`.
    - Any other combination (both set, neither set, or `accept_filtered=True` with `filters=None`) raises `HTTP 400`.
    - Returns `{ "playset_slug": str, "accepted_added": int, "total_accepted": int, "added_fingerprints": list[str] }` (`added_fingerprints` powers 1-click toast Undo!).
  - `UnacceptConflictsRequest`: `conflict_ids: list[str] = []`, `fingerprints: list[str] = []`, `unaccept_filtered: bool = False`, `filters: ConflictFilterPayload | None = None`.
    - Valid mode 1 (explicit targets): `(bool(conflict_ids) or bool(fingerprints)) and not unaccept_filtered and filters is None`.
    - Valid mode 2 (filtered): `unaccept_filtered is True and filters is not None and not conflict_ids and not fingerprints`.
    - Any other combination raises `HTTP 400`.
    - Returns `{ "playset_slug": str, "unaccepted_removed": int, "total_accepted": int }`.

#### 4. `POST /api/playsets/{slug}/reorder-relative` (`api/routers/playsets.py`)
- Request (`RelativeReorderRequest`):
  - `registry_id: str`
  - `relation: Literal["before", "after"]`
  - `target_registry_id: str`
  - `dry_run: bool = False`
  - `allow_dependency_violation: bool = False`
- Validation (`HTTP 400`):
  - `registry_id == target_registry_id`, either is `"vanilla"`, either starts with `mod/codex_patch_`, either is missing/disabled in `playset.items`, or `playset.items` contains duplicate `registry_id` entries for either mod.
- Impact & Dependency Analysis (computed in memory using `resolve_world_index(..., digest_cache=state._digest_cache)`):
  - Simulates moving `registry_id` immediately `before` or `after` `target_registry_id`.
  - Computes:
    - `pair_conflicts_flipped: int` (Tier-1/Tier-2 conflicts involving both `registry_id` and `target_registry_id` whose winner changed)
    - `collateral_file_winner_changes: int` (Tier-1 files whose winner changed involving any third mod, with up to 10 sample paths/mods)
    - `collateral_object_winner_changes: int` (Tier-2 objects whose winner changed involving any third mod)
    - `resurfaced_accepted_conflicts: int` (previously accepted fingerprints in this playset that are no longer satisfied after the move)
    - `new_late_dependencies: list[{"mod": str, "depends_on": str}]` (declared `.mod` dependencies newly violated by the simulated order)
    - `replace_path_crossings: int` (any `replace_path` declaration newly crossed by the moved mod)
    - `invalidates_caches: bool = True` (notes that Script Impact, Disabled-Mod Triage, and Catalog caches reset on apply)
- If `dry_run=True`: returns the impact preview payload (`applied: False`) without mutating disk or invalidating caches.
- If `dry_run=False`:
  - If `(new_late_dependencies or replace_path_crossings > 0) and not allow_dependency_violation`: raises `HTTP 409` with the impact preview detail so API/UI callers cannot accidentally break declared dependencies.
  - Otherwise records a dedicated snapshot `state.store.create_snapshot(slug, reason="pre_reorder_conflict", label=f"Before moving {moved_name} {relation} {target_name}", playset=current_ps)`, saves the updated playset with `create_auto_snapshot=False`, calls `state.resolve_active()` if `slug == state.active_slug`, and returns the impact summary with `applied: True` and `snapshot_id`.
- Also reject duplicate `registry_id` mod entries in `PUT /api/playsets/{slug}` with `HTTP 400` so playsets cannot enter an invalid duplicate-mod state.

#### 5. Validate Ignore Endpoints & Truncation-Exact Overlay (`api/routers/validate.py`)
- **`ScriptImpactReport` (`validate/script_impact.py`):**
  - Store `all_findings: tuple[ScriptImpactFinding, ...] = ()` on `ScriptImpactReport` alongside `findings: list[ScriptImpactFinding]` (`all_findings[:_MAX_FINDINGS]`).
  - `_serialize_script_impact_with_triage(report, ignored_map, include_ignored)` filters `source = report.all_findings or report.findings`:
    - An entry is `is_ignored` iff `ignored_map.get(f"script_impact:{f.finding_id}", {}).get("evidence_hash") == current_evidence_hash`.
    - Active findings = `[f for f in source if not is_ignored]`.
    - Recomputes `total_findings = len(active_findings)`, `summary`, `affected_mod_count`, and `override_groups` over `active_findings` **exactly**.
    - Candidate display list = `list(source)` when `include_ignored=True` else `active_findings`; slices to `[:_MAX_FINDINGS]`, sets `truncated = len(candidate_list) > _MAX_FINDINGS`, and attaches `ignored_count` + per-item `ignored: bool`.
- **`GET /api/validate/baseline?include_ignored=false` & CLI `--validate`:**
  - Shared helper `overlay_baseline_triage(report, ignored_map, include_ignored=False)` checks `evidence_hash` match for `f"baseline:{f.finding_id}"`, recomputes `summary` (including `health_score`) and `counts_by_code` strictly over active (unignored) findings, and returns `ignored_count` + per-finding `ignored: bool`.
  - `cli.py --validate` applies `overlay_baseline_triage(..., include_ignored=False)` read-only (appending `, ignored=<N>` when `ignored_count > 0`, and basing `--strict` exit code `2` on active `errors > 0`).
- **`POST /api/validate/ignore` & `POST /api/validate/unignore`:**
  - Request: `{ "source": Literal["baseline", "script_impact"], "finding_ids": list[str] }`.
  - Computes current `evidence_hash` from the live baseline audit or cached `ScriptImpactReport.all_findings` (`409` if `source == "script_impact"` and Script Impact has not been scanned yet; `404` if a requested `finding_id` does not exist in the current report) and persists to `PlaysetTriageStore`.

---

### 4.3 Frontend UX Design

#### 1. `ConflictsView.tsx` (Decomposed into Focused Subcomponents)
Extract `ConflictFilterBar.tsx`, `ConflictBulkBar.tsx`, `ConflictRow.tsx`, and `ReorderPreviewModal.tsx` so each component stays concise and testable.

- **Filter Bar (`ConflictFilterBar.tsx`):**
  - `Hide Identical` (default ON), `Hide Patched` (default OFF), **`Show Accepted (N)`** toggle pill (`Eye` / `EyeOff`, default OFF), page-size selector (`25`, `50`, `100`), and `Reset`.
  - Multi-token search input, Scope, Tier, Rule, **Winning Mod** (`All Winners`), and **Overridden Mod** (`All Overridden`) dropdowns.
  - **Category Chips** strip rendering top `category_counts` pills beside the category prefix input.
- **Bulk Triage Bar (`ConflictBulkBar.tsx`):**
  - Select-all-on-page checkbox, `N selected` counter, **`Accept Selected (N)`**, **`Unaccept Selected (N)`**, and **`Clear`**.
  - **`Accept All Matching Filter (M)`** (confirms when `M > 25`), plus **`Unaccept All Matching Filter (K)`** whenever `Show Accepted` is ON and `K > 0` (confirms when `K > 25`).
  - Completion toast after bulk/selected Accept includes an inline **`Undo`** action button that calls `POST /api/conflicts/unaccept` with `added_fingerprints`.
- **Conflict Rows (`ConflictRow.tsx`):**
  - Checkbox column (`e.stopPropagation()`), dimmed row styling + **`Accepted`** badge when `c.accepted` is true.
  - Actions column (`e.stopPropagation()`):
    - **`Accept`** / **`Unaccept`** toggle button.
    - **`Flip Order…`** button **only** on Tier 1 `rule === "LOAD_ORDER"` rows where winner and at least one loser are active non-vanilla, non-`codex_patch_*` mods → opens `ReorderPreviewModal`.
    - **`Inspect / Patch`** button on patchable rows (`LOAD_ORDER`, `LIOS`, `FIOS`, `LOCA_REPLACE`, `LOCA_ORDINARY`, `UNKNOWN_DEFAULT` when `!c.identical`), or **`Inspect Diff`** on `MERGE` / `DUPL` / `REPLACE_PATH` / identical rows.
- **Reorder Preview Modal (`ReorderPreviewModal.tsx` via `ModalShell`):**
  - Radio/pill toggle between **`Move "<Loser>" after "<Winner>"`** (with loser selector if the row has multiple non-vanilla losers) and **`Move "<Winner>" before "<Loser>"`**, fetching `dry_run=true` preview metrics for the chosen direction.
  - Shows: pair conflicts flipped, collateral file & object winner changes on third mods (with expandable sample list), resurfaced accepted conflicts, cache-invalidation note (`Script Impact and Disabled-Mod Triage caches will need a re-scan`), and a prominent rose warning banner with an explicit **"Override declared dependency warning"** checkbox whenever `new_late_dependencies.length > 0`.
  - Confirm button shows busy state during the ~1–3s `resolve_active()` pass and triggers `refreshAll()` + toast noting the saved Undo snapshot.

#### 2. `ConflictDiffDrawer.tsx`, `TopBar.tsx`, `App.tsx`, `BaselineAuditPanel.tsx` & `ScriptImpactPanel.tsx`
- **`ConflictDiffDrawer.tsx`:** Header/action bar **`Accept Resolution`** / **`Accepted (Unaccept)`** toggle button updating live state in place without closing the drawer.
- **`TopBar.tsx` & `App.tsx`:** Display `status.unreviewed_mod_conflicts` on the **Mod Conflicts** pill and **Conflicts & Overrides** tab badge, with tooltip `"<unreviewed> unreviewed of <non_identical> non-identical mod conflicts (<accepted> accepted, <total> total incl. identical)"`.
- **`BaselineAuditPanel.tsx` & `ScriptImpactPanel.tsx`:** Add **`Show Ignored (N)`** pill (`Eye` / `EyeOff`) in the filter bar and per-card **`Ignore` / `Un-ignore`** button (dimming ignored cards when shown).

---

## 5. Verification Criteria & Required Tests

1. **Fingerprint stability & invalidation (`tests/test_triage.py`):**
   - Unrelated mod reorder preserves `resolution_fingerprint` (`accepted` stays `True`).
   - Winner change, added/removed losing mod, or `identical` flipping from `True` to `False` changes `resolution_fingerprint` and re-surfaces the conflict (`accepted` becomes `False`), while reverting the load order restores `accepted == True`.
2. **Sidecar lifecycle & corrupt recovery (`tests/test_triage.py`, `tests/test_api.py`):**
   - `clone_from` copies `.triage/<src>.json` to `<dst>.json`; `delete_playset` removes `.triage/<slug>.json`; `export/json` omits `codex_triage` by default and includes it with `?include_triage=true`; `import/json` writes `codex_triage` onto the newly allocated unique playset slug.
   - Corrupt `.triage/<slug>.json` is renamed to `<slug>.json.corrupt.*` on writable access (never silently clobbered) and leaves zero disk changes under `read_only=True`.
   - Accepting/ignoring items creates zero `PlaysetStore` Undo snapshots.
3. **Read-only CLI guarantees (`tests/test_cli.py`):**
   - `codex-stellaris --check` and `--validate` (`--strict`) read existing `.triage/<slug>.json` files, respect ignored Baseline errors for `--strict` exit codes, and create/modify zero files under `--data-root`.
4. **Conflict filtering & bulk accept/unaccept (`tests/test_api.py`):**
   - Multi-token search matches mod names and relpaths; `winner_mod`, `loser_mod`, `category_counts`, `accepted_count`, `unaccepted_count`, and `status.unreviewed_mod_conflicts` (excluding `identical` rows) match exact counts.
   - `POST /api/conflicts/accept` and `/unaccept` enforce mutual exclusivity (`400` on `accept_filtered=True` with `filters=None`, or combined with `conflict_ids`), apply `accept_filtered` atomically across pages, and support `added_fingerprints` toast Undo + `unaccept_filtered`.
5. **Guarded relative reorder & duplicate-mod rejection (`tests/test_api.py`):**
   - `POST /api/playsets/{slug}/reorder-relative` rejects `vanilla`, `codex_patch_*`, disabled/missing mods, and duplicate playset `registry_id`s with `400` (and `PUT /api/playsets/{slug}` rejects duplicate `registry_id`s with `400`).
   - `dry_run=True` returns accurate collateral counts without mutating disk or dropping `script_impact_report`.
   - Moves introducing a `late_dependency` return `409` unless `allow_dependency_violation=True`, and confirmed moves cut a labelled `pre_reorder_conflict` snapshot.
6. **Unique `finding_id`s, evidence-bound ignores & truncated Script Impact overlay (`tests/test_validate.py`):**
   - Mutual fuzzy `dependency_name_mismatch` between two mods produces two distinct `finding_id`s (`directed=True`).
   - Ignored `engine_log_errors` / `missing_dependency` / `vanilla_wins_fios` findings stay ignored across unrelated layer-index shifts (`late_dependency`) but automatically re-surface when new errors/files/keys change `evidence_hash`.
   - When `ScriptImpactReport` has `> 500` findings (`truncated=True`), ignoring top findings backfills from `all_findings[500:]` and recomputes `total_findings`, `summary`, `affected_mod_count`, and `override_groups` identically to a fresh scan over unignored findings.
7. **Frontend component & interaction tests (`web/src/__tests__/`):**
   - Checkbox selection, `Accept Selected`, `Accept All Matching Filter` + confirmation + toast `Undo`, `Show Accepted (N)` + `Unaccept All Matching`, `Flip Order…` preview modal (including dependency warning gate), `ConflictDiffDrawer` `Accept Resolution` toggle, and `BaselineAuditPanel` / `ScriptImpactPanel` `Ignore` + `Show Ignored (N)`.
