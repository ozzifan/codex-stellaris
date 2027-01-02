# Q7 + Q8 Design: Active-Playset Warnings & Save-Game Content Usage Check

**Date:** 2027-01-02
**Status:** Approved (2027-01-02)
**Roadmap Items:** `Q7` (Active-playset warnings for outdated/unavailable mods) + `Q8` (Save-game content usage check) — combined into one feature pass.

---

## 1. Intent & Why

Both Simple-mode and Advanced-mode users need clearer, strictly factual signals when curating an active playset or trimming mods mid-campaign:

- **Q7 (Active-playset warnings):** Codex already computes rich version and Steam Workshop signals (`major_older` vs `minor_older`, `steam_delisted`, `author_warning`, `confirmed_for_game`, `steam_updated_at`) in `analyze_version_signals()`, but Load Order rows currently flatten all older versions into a single amber `Outdated (ver)` badge and hide Workshop unavailability, author deprecation notices, and last-updated dates. Meanwhile, Baseline Health omits `author_warning`.
- **Q8 (Save-game content usage check):** Before disabling a mod in an active campaign, users want to know which gameplay objects (traits, civics, origins, species classes, buildings, zones, districts, pop jobs, megastructures, events, ship designs, etc.) from that mod actually appear in their save file — without slowing down routine mod toggling or making false promises that removing a mod is "safe".

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Q7:**
  - Surface `version_detail` (`major_older` vs `minor_older`), `steam_delisted`, `author_warning` + `warning_snippet`, `confirmed_for_game` + `confirmed_snippet`, and `steam_updated_at` on active playset mod rows (`LoadOrderView`) and in `ModInspectorDrawer`.
  - Distinguish major version gaps (prominent warning) from minor version gaps (quiet/muted pill) in Load Order.
  - Make Workshop `result=9` prominent in Load Order and `ModInspectorDrawer` as an **amber** **"Unavailable on Workshop"** badge with tooltip *"Steam Workshop returned result=9 — item may be removed, hidden, or unlisted."* Keep Baseline Health `workshop_delisted` at **`info`** severity (avoiding noisy warnings for live unlisted sub-mods).
  - Show the last Workshop update as a plain date (no "abandoned" label).
  - Add an `author_warning` Baseline Health finding at **`info`** severity showing the matched snippet.
  - Never present `confirmed_for_game` as a confirmation badge; at most show neutral `"Mentions <ver>"` (or `"Mentions <codename>"`) with the matched snippet.
- **Q8:**
  - Provide a playset-level **"Check against save"** action (accessible in both Simple and Advanced modes from Load Order) that scans a save once and reports matches per enabled mod.
  - Provide a per-mod **"Check against save"** entry in `ModInspectorDrawer` that reuses the cached save token set and scopes results to that mod.
  - Default save selection to the active playset's linked campaign save (via `CampaignRecordStore`), falling back to the most recent save under `<user_dir>/save games/`.
  - Exclude vanilla-defined IDs completely (disabling a mod that overrides a vanilla object leaves vanilla defining it).
  - Never let Codex patches (`mod/codex_patch_*.mod`) hide a source mod's ownership; attribute the ID to the underlying mod and note the defining patch(es).
  - Keep IDs also defined by another enabled non-patch mod (e.g. Workshop fix/compat mods) **out of the primary exclusive count**, but still show them per mod in a separate **"Also defined by: `<mod>`"** section so they are not silently lost.
  - Report `common/ship_sizes` and `common/component_templates` in a separate, collapsed-by-default **"Ship designs"** group.
  - Exclude `common/technology` (saves list nearly all technologies from day one).
  - Keep matched IDs visible per mod so users can recognize generic-name false positives.
  - Handle real 166–204 MB uncompressed `gamestate` files (~2.0–2.7 s uncached) without holding `state._lock`, with a clear loading state in the modal.
  - Always display a prominent guardrail notice — **even on zero matches** — stating that flags, variables, and modifiers are **not checked** (never say "unindexed" for modifiers, since `common/static_modifiers` is indexed, and never say "safe to remove").

### Non-Goals
- Automatic replacement mod suggestions (`X2` — dropped).
- Automatic confirmation dialog or blocking prompt when toggling a mod off in Load Order.
- Modifying `.sav` files on disk (strictly read-only).
- Scanning `common/technology`, `common/static_modifiers`, localisation keys, or non-Clausewitz assets (`gfx/`, `sound/`, `interface/`).
- Parsing full Clausewitz save ASTs or persisting save token caches to disk across restarts.

### Anti-Goals (Failure Conditions)
- Labeling any mod `"Abandoned"`, `"Probably fine"`, or `"Safe to remove"` (`X4`).
- Labeling `result=9` as `"Delisted"` in rose or bumping `workshop_delisted` to `warning` (real playsets have live hidden/unlisted sub-mods that return `result=9`).
- Showing `confirmed_for_game` as a green "Confirmed for 4.6" badge (regex matches `"broken in 4.6"`).
- Allowing a Codex patch (`mod/codex_patch_*.mod`) to mask a source mod's exclusive IDs, or silently dropping IDs shared with Workshop fix/compat mods.
- Holding `state._lock` while decompressing or scanning a 200 MB `.sav` file.
- Dropping a token split across a chunk boundary, backtracking `building=` into `buildin`, matching quoted keys `"x"=`, or truncating lines on `#` inside in-game names.

## 3. Constraints

- **Backend:** Python 3.11+ (`stellaris_codex/`), FastAPI routers, standard library only for `.sav` zip streaming (possessive quantifier `{2,}+` requires Python 3.11+).
- **Frontend:** React + TypeScript (`web/`), Tailwind CSS, modals rendered via `ModalShell` (and `createPortal` if ever inside `TopBar`).
- **Simple vs. Advanced mode:** Both Q7 Load Order badges/dates and Q8 "Check against save" (playset modal + `ModInspectorDrawer`) must work in Simple mode and Advanced mode.
- **Safety:** `validate_save_path()` path-traversal guards and `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024` (512 MB) cap on uncompressed `gamestate`.
- **Concurrency:** Snapshot `WorldIndex`, active playset, descriptors, and patch metadata under `state._lock`, then release the lock before opening or streaming any `.sav` file.

## 4. Approaches Considered

### Q7 — Active-Playset Warnings
Single sensible approach: reuse `analyze_version_signals()` from `stellaris_codex/validate/rules.py` inside `build_mod_summary_payload()` (`state_helpers.py`, called through `state._serialize_mod()`) and extend `baseline.py`, `LoadOrderView.tsx`, and `ModInspectorDrawer.tsx`.

### Q8 — Save-Game `gamestate` Scanner
1. **Approach A — Single-pass chunked byte-token scan + in-memory token-set cache (Selected):**
   - Stream `gamestate` from `.sav` in 4 MB byte chunks, carrying partial identifier tokens and trailing `"=`/`=` context across chunk boundaries, with **no `#` comment stripping** (real saves contain no comments, and in-game names may contain `#`).
   - Extract unique identifier tokens (~28k tokens) using a possessive regex that excludes both bare LHS keys (`building=`) and quoted LHS keys (`"x"=`).
   - Cache the `frozenset[str]` in memory keyed strictly by `(resolved_path, mtime_ns, size)` (no playset fingerprint; bounded 4-entry LRU).
   - Compute per-mod playset results on demand via O(1) set intersection.
   - *Why selected:* ~2.0–2.7 s on 204 MB saves, low peak RAM, zero lock contention, immune to Stellaris 4.x save-block schema changes, and instant reuse across the playset modal, `ModInspectorDrawer`, and playset edits.
2. **Approach B — Section-aware Clausewitz `gamestate` parser:**
   - Higher precision on generic IDs, but ~10–30 s in pure Python on 200 MB files and brittle across Stellaris patches. Rejected.
3. **Approach C — Disk-cached SQLite save token index:**
   - Persists across restarts, but adds disk cache lifecycle/invalidation overhead unnecessary for an on-demand check. Rejected.

## 5. Detailed Design

### Part 1: Q7 — Active-Playset Warnings

#### Backend (`stellaris_codex/api/state_helpers.py`, `stellaris_codex/api/state.py`, `stellaris_codex/api/schemas.py`, `stellaris_codex/validate/baseline.py`)
1. **`build_mod_summary_payload()`** (called through `state._serialize_mod()`) accepts `game_version: GameVersionInfo | None = None` (passed from `state.effective_game_version()`) and calls `analyze_version_signals(desc, game_version, steam_entry)` to include:
   - `version_detail: VersionDetail` (`"major_older" | "minor_older" | "compatible" | "newer" | "invalid" | "unknown"`)
   - `steam_delisted: bool` (Workshop `result == 9`; field name preserved for parity with `CandidateScore`)
   - `author_warning: bool`
   - `warning_snippet: str`
   - `confirmed_for_game: bool` (field name preserved for parity with `CandidateScore`; rendered strictly as `"Mentions <ver/codename>"` in UI — never "Confirmed")
   - `confirmed_snippet: str`
   - `steam_updated_at: int | None`
2. **`baseline.py` (`audit_baseline`)**:
   - Keep `workshop_delisted` at **`info`** severity (do not bump to `warning`). Update its title/detail text to clarify that `result=9` means the Workshop item may be removed, hidden, or unlisted (keeping `code="workshop_delisted"` for triage compatibility).
   - Add `author_warning` finding when `sig.author_warning` is `True`:
     - `code="author_warning"`, `severity="info"`, `category="versions"`
     - `title=f"Author notice in title/description: {desc.name}"`
     - `detail=f'Matched text: "{sig.warning_snippet}"'`
     - `evidence_hash=make_evidence_hash("author_warning", reg_id, sig.warning_snippet)`
   - Existing `major_version_older` (`warning`), `minor_version_older` (`warning`), `version_invalid` (`warning`), `version_newer` (`info`) remain unchanged.

#### Frontend (`web/src/api/types.ts`, `web/src/views/LoadOrderView.tsx`, `web/src/components/ModInspectorDrawer.tsx`, `web/src/components/validate/BaselineAuditPanel.tsx`)
1. **Load Order mod row (`LoadOrderView.tsx`)**:
   - **Version badge** driven by `mod.version_detail` (falling back to `mod.version_status` if absent):
     - `compatible`: emerald pill `{ver}`.
     - `major_older`: prominent amber/rose warning pill, e.g. `Major Outdated ({ver})` with tooltip explaining it targets an older major game version.
     - `minor_older`: quiet muted slate pill `{ver}` with tooltip `"Targets an older minor version ({ver})"` — no loud `"Outdated"` banner.
     - `newer`: sky pill `Newer Version ({ver})`.
     - `invalid`: rose pill `Invalid Version ({ver})`.
     - `unknown`: muted slate pill `{ver}`.
   - **Unavailable on Workshop badge:** When `mod.steam_delisted` is `true`, render a prominent **amber** badge labeled **`Unavailable on Workshop`** with tooltip `"Steam Workshop returned result=9 — item may be removed, hidden, or unlisted."`
   - **Last Workshop update date:** When `mod.steam_updated_at` (or `mod.steam?.time_updated`) is present, render a quiet muted date label (e.g. `Updated Mar 14, 2023` with full timestamp tooltip) — **never** use the word `"abandoned"`.
   - **Author notice:** When `mod.author_warning` is `true`, render a quiet slate/sky info pill (`Author notice`) whose tooltip shows `mod.warning_snippet`.
   - **Game version mention:** Do **not** render a green "Confirmed" badge. At most show neutral `"Mentions <ver>"` with `mod.confirmed_snippet` in tooltip / `ModInspectorDrawer`.
2. **`ModInspectorDrawer.tsx`**:
   - Show the same `version_detail` badge, prominent amber `Unavailable on Workshop` badge + tooltip, plain `Last Workshop update` date, `Author notice` info note with `warning_snippet`, and neutral `"Mentions ..."` note with `confirmed_snippet` when present.
3. **`BaselineAuditPanel.tsx`**:
   - Render `author_warning` cleanly at `info` severity with its snippet detail, and keep `workshop_delisted` at `info` severity.

---

### Part 2: Q8 — Save-Game Content Usage Check

#### Save Token Scanner & Cache (`stellaris_codex/playsets/save_content.py`)
A pure, server-free module alongside `saves.py`:

1. **Curated Save-Relevant Categories:**
   - **Primary gameplay categories (22 categories):**
     - `common/traits` → `Traits`
     - `common/governments/civics` → `Civics & Origins`
     - `common/governments/authorities` → `Authorities`
     - `common/ethics` → `Ethics`
     - `common/species_classes` → `Species Classes`
     - `common/country_types` → `Country Types`
     - `common/buildings` → `Buildings`
     - `common/districts` → `Districts`
     - `common/zones` → `Zones`
     - `common/pop_jobs` → `Pop Jobs`
     - `common/megastructures` → `Megastructures`
     - `common/ascension_perks` → `Ascension Perks`
     - `common/traditions` → `Traditions`
     - `common/edicts` → `Edicts`
     - `common/decisions` → `Decisions`
     - `common/relics` → `Relics`
     - `common/armies` → `Armies`
     - `common/deposits` → `Deposits`
     - `common/planet_classes` → `Planet Classes`
     - `common/starbase_buildings` → `Starbase Buildings`
     - `common/starbase_modules` → `Starbase Modules`
     - `events` → `Events`
   - **Ship designs group (collapsed by default in UI):**
     - `common/ship_sizes` → `Ship Sizes`
     - `common/component_templates` → `Ship Components`
   - **Explicitly excluded:** `common/technology` (1,809+ matches on day one), `common/static_modifiers`, and all other categories not listed above.

2. **Ownership Attribution (Exclusive, Patch-Redefined, and Shared Non-Patch):**
   - Given a snapshot of `WorldIndex.layers`:
     - Collect `vanilla_ids: dict[str, set[str]]` from `layer_index == 0`.
     - Partition enabled mod layers (`layer_index > 0`) into:
       - **Non-patch mod layers:** `not is_codex_patch_registry_id(layer.registry_id)`
       - **Codex patch layers:** `is_codex_patch_registry_id(layer.registry_id)`
     - Skip any `(category, object_id)` where `object_id` is in `vanilla_ids[category]` (vanilla still defines it if the mod is disabled), or where `len(object_id) < 3` or `object_id.isdigit()`.
     - Track `non_patch_owners[(category, object_id)]: set[str]` and `patch_owners[(category, object_id)]: set[str]`.
     - For each non-patch mod `M` defining `(category, object_id)`:
       - **Sole non-patch owner (`non_patch_owners == {M}`):**
         - Counted in `M`'s **primary** (or **ship designs**) match list.
         - If `patch_owners[(category, object_id)]` is non-empty, attach `also_in_patches: list[str]` (patch display names) so the UI notes that an enabled Codex patch also defines it instead of dropping it.
       - **Shared with another enabled non-patch mod (`len(non_patch_owners) > 1`):**
         - **Excluded from `M`'s primary exclusive count**,
         - Recorded in `M`'s **`shared_categories`** list (with `also_defined_by: list[str]` naming the other non-patch mod(s), plus any `also_in_patches`), so Workshop fix/compat mods (e.g. "Sort Those Buildings", "Bug Fix: …", Guilli's compat patch) never silently hide matches.

3. **Streaming `gamestate` Token Extractor (`extract_save_tokens`):**
   - Opens `.sav` with `zipfile.ZipFile` and reads `gamestate` in chunks (default `chunk_size = 4 * 1024 * 1024`, parameterizable for tests).
   - Safety cap: `MAX_GAMESTATE_BYTES = 512 * 1024 * 1024` (512 MB).
   - **No `#` comment stripping:** real Stellaris saves contain no comments, and stripping `#` would truncate lines containing `#` inside empire/ship/planet names.
   - **Possessive token regex (Python 3.11+):**
     ```python
     _TOKEN_RE = re.compile(
         rb'(?<![A-Za-z0-9_.:-])([0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+)(?![A-Za-z0-9_.:-]|\s*=|"\s*=)'
     )
     ```
     - `[0-9]*+[A-Za-z_]` matches digit-prefixed mod IDs (e.g. `02_siphon_pilot` in `common/pop_jobs`) while still skipping pure numbers.
     - `{2,}+` prevents backtracking `building=` into `buildin`.
     - `(?![A-Za-z0-9_.:-]|\s*=|"\s*=)` skips both bare LHS keys (`building=`, `building =`) and quoted LHS keys (`"x"=`, `"x" =`), while matching quoted values (`"civic_foo"`), RHS values (`= megastructure_foo`), and bare list items (`civics={ civic_foo }`).
   - **Chunk-boundary carry (bounded tail search):**
     - Define `_PEEL_RE = re.compile(rb'[A-Za-z0-9_.:-]+"?[ \t\r\n]*\Z')`.
     - Before scanning a non-EOF chunk (`buf = carry + chunk`), search the carry pattern **only in the last 4096 bytes**:
       ```python
       cutoff = max(0, len(buf) - 4096)
       m = _PEEL_RE.search(buf, cutoff)
       if m is not None and m.start() == cutoff and cutoff > 0:
           m = _PEEL_RE.search(buf)
       ```
       Searching only the tail avoids scanning the entire 4 MB buffer for the trailing anchor (keeping 204 MB scan time at ~2.0–2.7 s instead of 15–19 s), while the fallback handles any unusually long trailing run that crosses the 4096-byte cut-off.
     - Flush the final `carry` at EOF.
   - Returns `frozenset[str]` of unique tokens (~28k tokens on a 200 MB save).

4. **In-Memory Token-Set Cache (`SaveTokenCache`):**
   - Thread-safe via a tiny internal lock around dict get/put only (**never** held during zip I/O or scanning).
   - Keyed strictly by `(str(sav_path.resolve()), st.st_mtime_ns, st.st_size)` — **no playset fingerprint**.
   - Bounded 4-entry LRU.

5. **Default Save Selection (`select_default_save`):**
   - Scan recent campaign saves via `scan_recent_campaigns(user_dir, limit=25)`.
   - Load `CampaignRecordStore` records.
   - If the active playset slug matches `rec.campaign_playset_slug` or `rec.playset_slug` for one or more discovered campaigns, pick the **newest** matching campaign save (by `mtime_epoch`).
   - Otherwise, fall back to the **most recent** save overall.
   - Return `selection_reason: "linked_campaign" | "most_recent" | "explicit" | "none"`.

#### API Endpoint (`stellaris_codex/api/routers/saves.py` + `stellaris_codex/api/schemas.py`)
- **`GET /api/saves/content-usage`**
  - Query params: `campaign_dir: str | None = None`, `save_filename: str | None = None`, `registry_id: str | None = None`.
  - **Lock discipline:** Briefly acquire `state._lock` to snapshot `user_dir`, `active_playset_slug`, `world_index`, `descriptors`, `campaign_store` data, and patch names; release `state._lock` before resolving/reading the `.sav` file or calling `SaveTokenCache`.
  - **Response fields:**
    - `available_saves`: list of `{campaign_dir, save_filename, empire_name, in_game_date, game_version, mtime_epoch, linked_to_playset}`
    - `selected_save`: metadata of the scanned save (or `null` if none)
    - `selection_reason`: `"linked_campaign" | "most_recent" | "explicit" | "none"`
    - `cache_hit: bool`, `token_count: int`, `scan_ms: int`
    - `caveat`: `"Warnings only — flags, variables, and modifiers (including static modifiers) are not checked here. Zero matches does not mean a mod can be safely removed mid-campaign."`
    - `mods`: sorted by `primary_match_count` desc, `shared_match_count` desc, `ship_design_match_count` desc, then name; each item has:
      - `registry_id`, `name`
      - `primary_match_count: int`
      - `shared_match_count: int`
      - `ship_design_match_count: int`
      - `primary_categories`: `[{category, label, matches: [{id, also_in_patches: list[str]}]}]`
      - `shared_categories`: `[{category, label, matches: [{id, also_defined_by: list[str], also_in_patches: list[str]}]}]`
      - `ship_design_categories`: `[{category, label, matches: [{id, also_defined_by: list[str], also_in_patches: list[str]}]}]`
      - `checked_id_count: int`
    - `warnings: list[str]`

#### Frontend UI (`web/src/components/SaveContentCheckModal.tsx`, `web/src/views/LoadOrderView.tsx`, `web/src/components/ModInspectorDrawer.tsx`)
1. **Playset-level entry (`LoadOrderView.tsx`):**
   - **"Check against save"** button in the Load Order toolbar (visible in both Simple and Advanced modes). Opens `SaveContentCheckModal`.
2. **Per-mod entry (`ModInspectorDrawer.tsx`):**
   - **"Check against save"** button for enabled non-patch mods. Opens `SaveContentCheckModal` pre-scoped to that `registry_id` (with a `"Show all mods in playset"` toggle).
3. **`SaveContentCheckModal.tsx`:**
   - **Loading state:** Clear spinner + `"Scanning save gamestate…"` message during the ~2.0–2.7 s uncached scan (and when switching saves).
   - **Save selector dropdown** with empire name, in-game date, game version, and `"Linked"` badge.
   - **Always-visible guardrail banner** (shown even on zero matches): flags, variables, and modifiers are **not checked**; zero matches does not mean safe to remove.
   - **Playset filter & zero-match toggle:**
     - Text filter matching mod name or matched object ID.
     - `"Show mods with 0 matches"` toggle (**off by default** in playset view). When off, hide mods that have `primary_match_count === 0 && shared_match_count === 0` — **mods with only shared matches must stay visible**. (Single-mod view from `ModInspectorDrawer` always displays the selected mod.)
   - **Per-mod card:**
     - Mod name + exclusive primary count badge + muted shared count badge (if any) + muted ship-designs count badge (if any).
     - **Primary matches:** Visible by default with monospace ID chips (so generic-name false positives can be spotted) and inline `also in patch: <name>` notes when applicable.
     - **"Also defined by other mods" (`shared_categories`):** Kept out of the primary exclusive count, shown with each ID and `Also defined by: <mod(s)>`.
     - **"Ship designs" (`Ship Sizes` & `Ship Components`):** Separate collapsible section that **starts collapsed by default**.
   - **No automatic trigger on Load Order mod enable/disable toggle.**

## 6. Verification & Required Tests

- **Backend unit & API tests:**
  - **Q7:** `build_mod_summary_payload()` (via `state._serialize_mod()`) exposes `version_detail`, `steam_delisted`, `author_warning`, `warning_snippet`, `confirmed_for_game`, `confirmed_snippet`, `steam_updated_at`; `audit_baseline()` keeps `workshop_delisted` at `info` and emits `author_warning` at `info` with the matched snippet.
  - **Q8 — Overridden vanilla civic:** Mod A overrides a vanilla civic present in the save → **not** reported for Mod A.
  - **Q8 — Codex patch redefinition:** Mod A defines building `X`, an enabled Codex patch (`mod/codex_patch_*.mod`) redefines `X`, save contains `X` → **reported in Mod A's primary matches** with the patch noted in `also_in_patches`.
  - **Q8 — Shared non-patch mod ID:** Mod A and Mod B (both non-patch) define ID `Y`, save contains `Y` → **excluded from primary exclusive count**, reported under `shared_categories` with `also_defined_by: ["Mod B"]` (and vice versa).
  - **Q8 — New primary categories:** `species_classes`, `pop_jobs`, `zones`, `country_types`, `ethics`, `governments/authorities` all report matches in `primary_categories`.
  - **Q8 — Technology excluded:** Mod A defines a unique tech in `common/technology` present in the save → **excluded**.
  - **Q8 — Ship designs separated:** Mod A defines `common/ship_sizes` and `common/component_templates` IDs present in the save → placed in `ship_design_categories`, not `primary_categories`.
  - **Q8 — Possessive regex, digit-prefixed IDs & quoted keys:** `building=` must NOT match `buildin` or `building`; `"civic_foo"=` must NOT match `civic_foo`; `"civic_foo"` as a value MUST match; digit-prefixed IDs like `02_siphon_pilot` MUST match (while `02_siphon_pilot=` and pure numbers are skipped); `#` inside a quoted name does NOT truncate tokens later on the same line.
  - **Q8 — Chunk boundary split & 4096-byte peel cut-off:** Test `extract_save_tokens()` with a small `chunk_size` splitting an ID in the middle, splitting `building=` right before `=`, splitting `"civic_foo"=` right before `"=`, and a trailing token/whitespace run that crosses the 4096-byte peel cut-off (triggering the full-buffer fallback) → split value IDs captured intact, split keys still excluded.
  - **Q8 — Token cache key:** Changing playset order/enabled mods reuses the cached token set (`cache_hit=True`) for the same `(path, mtime_ns, size)`; modifying the `.sav` file invalidates the cache (`cache_hit=False`).
  - **Q8 — Default save selection:** Linked campaign save wins over a newer unrelated save; falls back to most recent save when unlinked.
  - **Q8 — Lock discipline:** Assert `state._lock` is not held during `extract_save_tokens()`.
- **Frontend tests (Vitest):**
  - **Q7:** `LoadOrderView` separates `major_older` (prominent) from `minor_older` (quiet), renders amber `Unavailable on Workshop` with the removed/hidden/unlisted tooltip, renders plain update date without `"abandoned"`, never renders `confirmed_for_game` as a confirmation badge; `ModInspectorDrawer` shows `author_warning` snippet and neutral `"Mentions ..."` text.
  - **Q8:** `SaveContentCheckModal` shows a loading state while scanning, filters by mod name or ID, hides mods with neither primary nor shared matches by default while keeping shared-only mods visible (with `"Show mods with 0 matches"` toggle), renders matched IDs visibly, separates `"Also defined by other mods"` from the primary count, collapses `"Ship designs"` by default, renders patch attribution notes, and shows the `"not checked"` caveat for flags/variables/modifiers even on zero matches; toggling a mod in `LoadOrderView` does **not** trigger a save scan.

## 7. Left to the Builder

- Exact Tailwind styling, icon selection, and responsive spacing consistent with existing `LoadOrderView`, `ModInspectorDrawer`, and `ModalShell` patterns.
- Whether `SaveContentCheckModal` is mounted inside `App.tsx` (lifted state shared between `LoadOrderView` and `ModInspectorDrawer`) or per-trigger.
- Exact `MAX_IDS_INITIAL_DISPLAY` cap (if any) before a `"Show all"` expander on huge single-category lists, ensuring matched IDs remain visible by default.
