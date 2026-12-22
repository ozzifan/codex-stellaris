# Error Log Paths, Stale Patch Entries & Probed Folder Rules — Design Specification

**Date:** 2026-12-21
**Status:** Revised after Spec Review 1
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal

Three small, related accuracy fixes, shipped together:

1. **Error log paths.** Credit `error.log` lines that name a game file without the `file:` marker, so errors from removed effects and triggers reach the right mod in the Baseline Health Audit.
2. **Stale patch entries.** Warn when the mod (or game file) a patch entry was copied from has changed since the entry was made, or when the folder rule the entry was written for has changed.
3. **Probed folder rules.** Correct two folder rules that an in-game probe on Stellaris 4.6.2 showed to be wrong.

### Library compatibility guardrails (must not break)

An external repository imports Codex as a library:

- `validate/baseline.py`: keep `_ERROR_LOG_FILE_RE` unchanged (the path stays in capture group 1 or 2, and `match.end()` stays at the end of the path, because callers read a line number after it) and keep `_is_benign_error_log_line` unchanged.
- `patch/materializer.py`: every new `PatchEntry` field has a default value. Callers construct entries without them.
- `index/rules.py`: the `lookup_folder_rule(relpath, compat_version=None) -> tuple[str, RuleSpec]` signature stays the same. The PR description lists every folder whose rule changed.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **A. Fallback path finder beside the existing regex (selected)** | Leave `_ERROR_LOG_FILE_RE` as is. Add a public `extract_error_log_path(line)` that tries it first, then a second pattern for bare game paths. | Library callers keep identical behaviour and can opt in. One extra function. |
| B. Widen `_ERROR_LOG_FILE_RE` | One regex with alternatives. | Python `re` has no branch reset, so a new alternative lands in group 3 and breaks callers that read only groups 1 and 2. Rejected. |
| **C. Record a content hash of what was copied (selected)** | Store the source layer's registry ID and a hash of the copied source when the entry is created; compare it with the live index. Object tier uses `normalized_hash`; file tier uses the SHA-256 of the copied bytes. | A mod update flags only entries whose source actually changed. Entries made before this change have no hash and are reported as `unknown`, never stale. |
| D. Record mod version / Workshop timestamp | Compare descriptor `version` or ACF update time. | Coarse: any mod update flags every entry from that mod, even untouched objects. Rejected. |

---

## 3. Error Log Paths (`validate/baseline.py`)

- Add `_ERROR_LOG_BARE_PATH_RE` (separate from `_ERROR_LOG_FILE_RE`, compiled with `re.IGNORECASE`):

  ```python
  _BARE_ROOTS = (
      "common|events|interface|localisation|localization|gfx|map|prescripted_countries"
      "|flags|music|sound|fonts|missions|situation_log"
  )
  _BARE_EXTS = "txt|yml|gui|gfx|asset|dds|png|tga|mesh|anim|shader|csv|wav|ogg|fnt"
  _SEG = r'[^\s"<>|,;/]+'
  _ERROR_LOG_BARE_PATH_RE = re.compile(
      rf"(?<![\w/])((?:{_BARE_ROOTS})/(?:{_SEG}/)*{_SEG}(?: {_SEG})*?\.(?:{_BARE_EXTS}))(?!\w)",
      re.IGNORECASE,
  )
  ```

  - Starts at a word boundary, not after a letter, digit, `_` or `/` (so `ui_common/…` and the inner `…/common/…` of an absolute path don't match).
  - At least one non-space character follows the root.
  - Directory segments contain no spaces, quotes or `<>|,;`. Spaces are allowed only inside the final file-name segment, between non-empty parts (mod file names can contain spaces).
  - Ends at the first known extension that is followed by a non-word character.
  - The leftmost match wins when a line contains several paths.
- Add public `extract_error_log_path(line: str) -> str | None`:
  1. `_ERROR_LOG_FILE_RE.search(line)` → group 1 or 2.
  2. Otherwise `_ERROR_LOG_BARE_PATH_RE.search(line)` → group 1.
  3. Return the normalized relative path (`_norm_relpath`), or `None`.
- `parse_error_log_cached` calls `extract_error_log_path` instead of `_ERROR_LOG_FILE_RE` directly. Benign-line filtering is unchanged.
- Re-export `extract_error_log_path` from `stellaris_codex.validate` so library callers can adopt it.
- Out of scope: absolute paths that the `file:` branch returns verbatim. That branch is unchanged, so those lines behave as they do today.

---

## 4. Stale Patch Entries

### 4.1 Data model (`patch/materializer.py`, `patch/workspace.py`)

New `PatchEntry` fields, all defaulted:

```python
source_registry_id: str = ""   # e.g. "vanilla", "mod/ugc_123.mod"
source_hash: str = ""          # see 4.2
```

- `workspace.py` reads them with `str(raw.get(..., ""))`, like the existing fields, so old entry JSON loads unchanged. They are written to the entry JSON and committed with the entry.
- Add a public `PatchWorkspace.load_entries(slug) -> list[PatchEntry]` (wrapping the existing private loader, non-strict) for the audit and the patch detail route.

### 4.2 Where they are filled in, and with what

| Entry source | `source_registry_id` | `source_hash` |
|---|---|---|
| `POST /api/patches/{slug}/resolve-conflict`, object tier | `registry_id` of the chosen `ProvenanceEntry` | that entry's `normalized_hash` |
| `POST /api/patches/{slug}/resolve-conflict`, file tier | `registry_id` of the chosen `ProvenanceEntry` | `sha256(raw_bytes)` of the bytes actually copied (already read in the router) |
| `POST /api/catalog/send-to-patch` with a conflict timeline | the selected `ProvenanceEntry` | its `normalized_hash` |
| `POST /api/catalog/send-to-patch`, single layer (no timeline) | the winner's layer | the `ObjectDef.normalized_hash` in that layer's own `manifest.files[source_relpath.lower()]` whose `start_line` matches the winner |
| `POST /api/patches/{slug}/tech-layout` | keep the existing entry's fields if it has them; otherwise the highest timeline layer below the winner that is not a Codex patch | that layer's `normalized_hash` |
| `POST /api/patches/{slug}/entries` (custom) | `""` | `""` |

- **Never record a Codex patch as a source.** If the chosen or winning layer is any `mod/codex_patch_*.mod`, take the highest non-patch layer below it in the timeline instead (the mod the patch overrides; falling back to the highest non-patch layer), or leave both fields empty. Taking the first non-patch layer would usually pick vanilla and miss changes to the overridden mod. (A deployed patch's `~zz_codex_…` file is often the winner; recording it would make the entry its own source.)
- Editing an entry's content does **not** change `source_hash`: it records what was copied, not what the patch contains.

### 4.3 Staleness check (`patch/staleness.py`, new, server-free)

```python
@dataclass(frozen=True)
class EntryStaleness:
    status: Literal[
        "rule_changed", "source_not_installed", "source_not_in_playset",
        "source_object_missing", "source_changed", "unknown",
    ]
    detail: str
    live_rule: str | None = None      # rule_changed
    current_hash: str | None = None   # source_changed

def check_entry_staleness(
    entry: PatchEntry,
    world_index: WorldIndex,
    *,
    compat_version: str | None,
    installed_registry_ids: set[str],
    digest_cache: DigestCache | None = None,
) -> EntryStaleness | None:
```

Evaluated **in table order; the first match wins.** `None` means verified up to date.

| # | Status | Condition |
|---|---|---|
| 1 | `rule_changed` | Object tier only, evaluated whatever the source fields hold (so legacy and custom entries are covered). The live rule is `lookup_folder_rule(posixpath.dirname(entry.source_relpath) or entry.category, compat_version)`. Flag only when the **precedence class** differs between the stored and live rule: *first-wins* {`FIOS`}, *last-wins* {`LIOS`, `UNKNOWN_DEFAULT`}, *blocked* {`MERGE`, `DUPL`, `REPLACE_PATH`}. Localisation rules (`LOCA_*`) are never flagged. |
| 2 | `source_not_installed` | `source_registry_id` is set, is not `"vanilla"`, and is not in `installed_registry_ids`. |
| 3 | `source_not_in_playset` | Installed, but not a layer of `world_index`. |
| 4 | `source_object_missing` | The layer is present but its own manifest no longer has the file, or (object tier) no `ObjectDef` with `object_id == entry.key` in that file. A same-named object in another file of that layer is not searched. |
| 5 | `source_changed` | Object tier: none of the matching `ObjectDef`s in that file has `normalized_hash == source_hash`. File tier: `_lazy_file_sha256(layer, fe, digest_cache)` differs from `source_hash`. |
| 6 | `unknown` | `source_registry_id` or `source_hash` is empty (entries made before this change, custom entries). |

- Lookups normalize `source_relpath` with `.replace("\\", "/").strip("/").lower()` and use the source layer's own `manifest.files`, because a source that lost Tier 1 is absent from `active_files`.
- **Gate:** callers return no staleness and emit no finding unless `state.has_ready_index()` is true and a playset is active. Otherwise every entry would look "not in playset" while the index is still building.

### 4.4 Where it is shown

- **Patch Builder** (`PatchBuilderView.tsx`): `GET /api/patches/{slug}` adds a `staleness` object (or `null`) to each entry. Badges:
  - `rule_changed` with a non-blocked live rule: **Rule changed**, with a **Re-save with current rule** button.
  - `rule_changed` with a blocked live rule: **Folder no longer accepts object patches**, with the note "replace this entry with a full-file override".
  - `source_changed`: **Source changed**. `source_object_missing`: **Source no longer defines this object**. `source_not_in_playset`: **Source mod not in playset**. `source_not_installed`: **Source mod not installed**. `unknown`: a muted **Source not tracked** label.
- **Re-save:** `UpdatePatchEntryRequest` gains an optional `rule`. When `rule` is set and `target_filename` is not, the server recomputes `target_filename` with `choose_target_filename` for the new rule. Setting a blocked rule (`MERGE`/`DUPL`/`REPLACE_PATH`) on an object-tier entry returns HTTP 400 with the existing guard's wording. The button PUTs the live rule; nothing is changed without that click.
- **Baseline Health Audit** (`validate/baseline.py`):
  - One `warning` per patch with at least one stale entry (statuses 1–5; `unknown` does not count), code `patch_source_changed`, `category="patches"`, `registry_ids=(f"mod/codex_patch_{slug}.mod",)`.
  - Uses `patch_workspace.load_entries(slug)`, `compat_version` from `game_version.mods_compatibility_version`, and installed IDs from the descriptor map.
  - Detail: the total number of stale entries and up to 10 entry keys with their status.
  - Evidence hash over the sorted `(entry_id, status, current_hash or live_rule or "")` tuples. An **Ignore** therefore resurfaces whenever the set changes, including when some entries are repaired.
  - The same gate as §4.3 applies.
- **What-If and `--validate`:** both call `audit_baseline`, so the finding appears there too. This is intended: disabling a source mod in What-If shows the new `patch_source_changed` finding in the delta.
- No automatic rewriting of entries.

---

## 5. Probed Folder Rules (`index/rules.py`)

A test mod defined the same object in `00_codex_probe_a.txt` and `zz_codex_probe_b.txt` in each disputed folder and was loaded alone on Stellaris 4.6.2 (9281). `common/scripted_triggers` (known LIOS) and `common/component_sets` (known FIOS) were controls and behaved as expected.

| Folder | Before | Evidence in `error.log` | After |
|---|---|---|---|
| `common/event_chains` | FIOS | `Object with key: codex_probe_chain already exists, using the one at file: common/event_chains/zz_codex_probe_b.txt` | **LIOS** |
| `common/start_screen_messages` | FIOS | Both copies' `part` blocks loaded (missing-localization warnings for both A and B); `part` blocks have no identity | **DUPL** |
| `common/scripted_loc` | FIOS | Only copy A's invalid trigger was reported; copy B was never checked | FIOS (confirmed, no change) |
| `common/ship_behaviors`, `common/ambient_objects`, `common/governments/authorities`, `common/random_names` | as today | Both copies validated at parse time; survivor not observable | unchanged (unverified) |

- The new rules apply to all game versions (no version gate like `common/traits`). Only 4.6.2 was probed; this is noted beside the rule.
- Rules are applied at resolve time, so no `CACHE_VERSION` bump is needed.
- **Effects of the change, all intended and listed in CHANGELOG and the PR:**
  - Existing object-tier patch entries in `common/event_chains` were written with FIOS filenames (`!00_…`) and now lose; §4.3 flags them `rule_changed` and offers **Re-save with current rule**.
  - Object-tier entries in `common/start_screen_messages` can no longer be created (DUPL is blocked; the existing guard returns HTTP 400). Existing ones are flagged "Folder no longer accepts object patches".
  - Accepted `common/event_chains` conflicts whose winner flips reappear as unreviewed, because the acceptance fingerprint includes the winner.
- Add the probe evidence as a comment beside each changed rule.

---

## 6. Verification

- **`tests/test_validate.py`:**
  - `extract_error_log_path` handles `file: "…"`, `file: …`, `at common/scripted_effects/x.txt:10`, a file name with spaces, `missions/` and `situation_log/` roots, a line with two paths (leftmost wins), a root mention followed by prose and a later path (no gluing), mixed case, and ignores `ui_common/…` and the inner `…/common/…` of an absolute path.
  - `_ERROR_LOG_FILE_RE` is unchanged: a test pins its pattern string, groups 1/2, and `match.end()`.
  - A bare-path line is credited to the right mod in `audit_baseline`.
  - `patch_source_changed`: emitted with total count and evidence hash; not emitted when the index is not ready or no playset is active; resurfaces after a partial repair.
- **`tests/test_patch_staleness.py`** (new): each status in §4.3 including table-order precedence; a binary Tier-1 entry (file hash via `_lazy_file_sha256`); a `LOCA_REPLACE` entry never `rule_changed`; a legacy entry with empty fields but a FIOS rule in `common/event_chains` → `rule_changed`; a custom entry → `unknown`; `PatchEntry(...)` built without the new fields.
- **`tests/test_api.py`:** resolve-conflict and send-to-patch record `source_registry_id`/`source_hash`; a deployed patch that wins is never recorded as the source; tech-layout keeps existing source fields; `GET /api/patches/{slug}` returns `staleness` after the source file changes and is re-indexed; PUT with `rule` recomputes `target_filename`; PUT with a blocked rule returns 400; Baseline Audit emits `patch_source_changed`.
- **`tests/test_validate.py` What-If case:** disabling a source mod produces one new `patch_source_changed` finding.
- **`tests/test_resolver.py`:** `common/event_chains` → LIOS, `common/start_screen_messages` → DUPL, `common/scripted_loc` → FIOS; signature unchanged.
- **Frontend (`web/src/__tests__/PatchBuilderView.test.tsx`):** each badge renders; **Re-save with current rule** PUTs the live rule.
- **Live check:** `codex-stellaris --validate --user-dir <copy of the user folder>` on a copy whose `error.log` contains lines without `file:`, if one is available; otherwise the synthetic cases above.
- **Docs:** `CHANGELOG.md` entries (including the resurfaced acceptances and the new HTTP 400 for `start_screen_messages` object patches); `README.md` updated for the new Baseline finding, the Patch Builder badges, and the corrected FIOS/LIOS list in *How Stellaris Overrides Work*.
- **CI:** `ruff check stellaris_codex tests`, `pytest`, `npm run lint --prefix web`, `npm test --prefix web`, `npm run build --prefix web` with the rebuilt `stellaris_codex/static/` committed.
