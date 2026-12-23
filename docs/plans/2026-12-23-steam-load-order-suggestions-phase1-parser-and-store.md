# Phase 1: Steam Description Parser & `ModRecordStore.dismiss_suggestion`

**Goal:** Implement the server-free Steam Workshop description parser (`stellaris_codex/playsets/steam_suggestions.py`), add `ModRecordStore.dismiss_suggestion` and `add_link` `dismissed`-clearing / quote capping in `stellaris_codex/playsets/mod_records.py`, and cover all parser and store rules with fast, deterministic unit tests.

**Base Commit:** `56cbccf` (`Merge pull request #37 from ozzifan/feat/mod-records-and-load-after-links`)

---

## Files to Create / Modify

1. **`stellaris_codex/playsets/mod_records.py`**
   - Add `MAX_QUOTE_LENGTH = 500`.
   - In `add_link(...)`:
     - Normalize `quote = (quote or "").strip()[:MAX_QUOTE_LENGTH]`.
     - If `target_id` is currently in `records[mod_id].dismissed`, remove it from `dismissed` on explicit add/accept (manual add-then-remove is the only un-dismiss path).
   - Add `dismiss_suggestion(self, mod_id: str, target_id: str) -> LoadedModRecords`:
     - Calls `self._require_writable()`.
     - Strips both IDs; validates non-empty, `mod_id != target_id`, neither `== "vanilla"` (matching `add_link`'s exact comparison) via `ValueError`.
     - Acquires `self._file_lock()`, loads fresh records, appends `target_id` to `records[mod_id].dismissed` if not already present.
     - If adding would exceed `MAX_LINKS_PER_MOD` (200), raise `ValueError` (never evict).
     - Writes atomically via `self._write_records_locked(...)` and returns module-level `_build_loaded(records, warnings)`.

2. **Create `stellaris_codex/playsets/steam_suggestions.py`**
   - Pure, server-free module (no FastAPI imports).
   - Dataclasses:
     - `SteamLinkSuggestion(mod_registry_id, mod_name, target_registry_id, target_name, source_mod_id, source_mod_name, quote, kind: Literal["olist", "sentence"], conflict_cycle: tuple[str, ...] = (), conflict_cycle_names: tuple[str, ...] = ())`
     - `SteamAdviceItem(source_mod_id, source_mod_name, quote)`
     - `ModSuggestionsBundle(suggestions: list[SteamLinkSuggestion], conflicts: list[SteamLinkSuggestion], advice: list[SteamAdviceItem])`
   - Public entry point:
     `extract_steam_suggestions(descriptors: Mapping[str, ModDescriptor], steam_items: Mapping[str, Mapping[str, Any]], loaded_records: LoadedModRecords) -> dict[str, ModSuggestionsBundle]`
   - **Matching & normalization:**
     - Workshop URL extraction **before** stripping BBCode: match `steamcommunity.com/(?:sharedfiles|workshop)/filedetails/?id=<digits>`; skip `/discussion/` and `/discussions/` URLs; skip self-links (`wid == current_mod.remote_file_id`); build **`wid_to_reg: dict[str, set[str]]`** from `descriptors` and treat any `wid` mapping to 2+ distinct `registry_id`s as ambiguous (skip, matching duplicate-name handling).
     - Installed mod-name lookup: map case-folded `desc.name` (and distinct `(steam_items.get(wid) or {}).get("title")`, using `.get` for partial cache entries) to **`set[str]` of `registry_id`s**, requiring `len(name) >= 4`. Names mapping to 2+ distinct IDs are marked **ambiguous** (skipped in Pass A; advice-only in Pass B). Match with `re.escape` on word/punctuation boundaries, longest name first.
     - `<Self>` aliases (only inside the mod's own description): `"this mod"`, `"this patch"`, `"this"` (bare object/preposition slot), own name/title, and **3+ letter initials** extracted from alphabetic word tokens of own name (e.g., `"Dawn Of Ascension"` → `"DoA"`), matched case-insensitively on word boundaries **only if the case-folded initials string is not in a hard-coded English stop-word set** (`the`, `are`, `for`, `and`, `not`, `but`, `you`, `all`, `can`, `had`, `her`, `was`, `one`, `our`, `out`, `has`, `his`, `how`, `its`, `may`, `new`, `now`, `old`, `see`, `way`, `who`, `did`, `get`, `let`, `put`, `say`, `she`, `too`, `use`, `mod`, `pro`, `via`, `per`, `off`, `own`, `set`, `end`, `add`, `max`, `min`, `top`, `low`, etc.). Never use initials to match other mods.
     - Block-level BBCode normalization: replace `[url=...]label[/url]` with `label` (or resolved mod name if label is a raw URL); replace block-level tags (`[*]`, `[list]`, `[/list]`, `[olist]`, `[/olist]`, `[h1]`-`[h3]` open/close, `[quote]`/`[/quote]`, `[code]`/`[/code]`) with `\n`; strip remaining inline BBCode tags to `""`; normalize `\r\n` to `\n`; collapse inline whitespace and truncate display quotes to 300 chars (`...`). Keep raw HTML characters as plain text (never unescape/execute).
   - **Pass A — Ordered lists under a `"Load Order"` heading (`kind="olist"`):**
     - Detect headings/bold labels containing `"load order"` (allowing at most 2 short non-heading intro lines).
     - Only parse `[olist]...[/olist]` (split on `[*]`) or plain-text numbered sequences (`1.`/`1)` then `2.`/`2)` …). Never treat plain `[list]` or bullet lists (`-`, `*`) as ordered.
     - Resolve each item counting `<Self>` references toward ambiguity (URL first, else longest exact installed name, else `<Self>`; if both `<Self>` and an installed non-self mod appear on one line, treat as ambiguous and skip—preventing `[olist][*]Alpha[*]This mod (requires X)[*]Beta[/olist]` from emitting `X`). Skip items with 0 or 2+ distinct mods.
     - Emit consecutive pairs `M_i loads after M_{i-1}` with quote `"Load Order list: {i-1}. {name(M_{i-1})} -> {i}. {name(M_i)}"`.
   - **Pass B — Sentence-level proximity & direction (`kind="sentence"`):**
     - Shared verb stems across triggers and direction rules (longer phrases before bare copulas):
       `be\s+(?:loaded|placed|put)|(?:is|are|was|were)\s+(?:loaded|placed|put)|loads?|load(?:ed|ing)?|places?|placed|puts?|go(?:es|ing)?|being|be|is|are|was|were`
     - Derived triggers (`load order`, verb stem within 2 words of `after|below|under|above|before|last|at the bottom`, `bottom of (?:the |your )?load order`, `prioriti[sz](?:e|ed|es) over`, `below this`, `above this`, `after this`, `before this`).
     - Explicit placement wording check (required for 1-mod / 2+-mod advice catch-alls so `"After this update, Mod X is fully compatible"` is ignored).
     - Sentence-scoped load-order negation filter with contrast-clause rescue (`outside of`, `except`, `unless`, `however`, `but`).
     - Negated-directive skip (skipping any sentence matching):
       - `(?:do(?:es)?\s*not|do(?:es)?n'?t|never|cannot|can'?t|won'?t|will\s+not|no\s+need\s+to|not\s+(?:necessary|required)\s+to)\s+(?:\w+\s+){0,3}?(?:load|place|put|go|be\s+loaded|be\s+placed)`, OR
       - `(?:should|must|needs?\s+to|has\s+to|have\s+to)\s*(?:not|never|n't)\s+(?:\w+\s+){0,3}?(?:load|place|put|go|be\s+loaded|be\s+placed)`.
     - Zero other mods: emit `SteamAdviceItem` only on general placement advice (`load(ed) last`, `place(d) last / at the bottom / near the bottom`, `put last / at the bottom`, `bottom of (the/your) load order`).
     - Exactly one other mod `Other`:
       - **Object slot for `<Self>`:** `this(?:\s+(?:mod|patch))?|it|<Self-name/initials>`.
       - **Strict clause-start imperative:** verb stem directly at clause start (after optional whitespace/list marker/conjunction), **not** after an arbitrary noun phrase.
       - **Adjacent subject + modal + verb stem:** subject directly followed by optional modal (`must|should|needs?\s+to|has\s+to|will|can`) and verb stem (no unbounded gap).
       - **Subject guard for `Self loads after Other`:** strict imperative or explicit `this(?:\s+(?:mod|patch))?` / `<Self>` subject only.
       - **Explicit filler allow-list for `Other loads after Self`:** `<Other>` + optional parenthetical alias `\([^)]{1,20}\)` + optional `,?\s*then` + optional pronoun `(?:that|it|they)` + optional `and`-compound (e.g., `and (?:related |its )?(?:compatibility )?patch(?:es)?`) + optional modal + verb stem. No free 60-char wildcard gap.
       - **All 6 direction patterns:**
         - `Self` after `Other`:
           1. Imperative or `<Self>` subject + verb stem + optional `this(?:\s+(?:mod|patch))?|it` + `(?:after|below|under)\s+<Other>`
           2. Imperative or `<Self>` subject + `(?:(?:should|must)\s+be\s+|be\s+)?prioriti[sz](?:e|ed|es)\s+over\s+<Other>`
           3. `<Other>` + explicit filler + optional modal + verb stem + `(?:above|before)\s+<Self-object>`
         - `Other` after `Self`:
           4. `<Other>` + explicit filler + optional modal + verb stem + `(?:below|after|under)\s+<Self-object>`
           5. Imperative `(?:load|place|put)\s+<Other>\s+(?:below|after|under|above|before)\s+<Self-object>` (where `below|after|under` means `Other` after `Self`, and `above|before` **also** puts `Other` after `Self` only when phrased as `"Put B above this"`? Wait — `"Put B above this"` means B loads **before** Self, i.e., **`Self` loads after `B`**! Map `below|after|under` → `Other` after `Self`, and `above|before` → `Self` after `Other`!)
           6. Imperative or `<Self>` subject + verb stem + optional `this(?:\s+(?:mod|patch))?` + `(?:above|before)\s+<Other>`
       - Drop `"over"` for `load`/`place`/`put`.
       - Unclear/conflicting direction or third-party subject emits `SteamAdviceItem` only if explicit placement wording is present.
     - 2+ other mods in one prose sentence: emit `SteamAdviceItem` only if explicit placement wording is present.
   - **Filtering, deduplication, & cycle check:**
     - Skip self-links, missing descriptors, already-linked (`load_after`), and already-dismissed (`dismissed`).
     - Deduplicate by `(mod_id, target_id)` preferring `kind="olist"` over `kind="sentence"`.
     - Reuse `_find_cycle_path(loaded_records.records, mod_id, target_id)` from `stellaris_codex.playsets.mod_records` (same graph as `add_link`, including externally injected cycles). Non-empty path routes to `bundle[mod_id].conflicts`; otherwise `bundle[mod_id].suggestions`.
     - Deduplicate `SteamAdviceItem` per mod by case-folded quote, capped at 5 per mod.

3. **Create `tests/test_steam_suggestions.py`**
   - Tests covering:
     - Server-free check: `steam_suggestions.py` source contains no `fastapi` imports.
     - Verb stems & both directions: `"This mod loads after X"`, `"X loads after this mod"`, `"X must be loaded before this mod"`, `"load below X"`, `"X should be above this mod"`, `"New Ship Classes and related compatibility patches should be below this"`.
     - Verbatim Dawn Of Ascension line (`"    [*]  load order generally doesn't matter, outside of if you use Acquisition of Technology (AOT), then that needs to go below DoA "`) with installed `"Dawn Of Ascension"` and `"Acquisition of Technology"` → `Acquisition of Technology loads after Dawn Of Ascension`.
     - Initials stop-word guard (`Trade Hubs Expanded` → `the` ignored) and negative test (`DoA` inside *another* mod's description does not resolve to Dawn Of Ascension).
     - Subject guards (both directions): `"The X patch should be placed below Other"` → advice; `"If you are using Gigastructural Engineering, the ISA patch should be placed below DoA"` → advice; `"place over Other"` / `"load over Other"` → no suggestion.
     - Negations & negated directives: `"Compatible with X (load order does not matter)"`, `"Do not load this mod before X"`, `"just don't put it below X"`, `"This mod doesn't have to be loaded after X"`, `"This mod does not need to be loaded after X"`, `"This mod won't work if loaded after X"` → no suggestion.
     - Single-mod catch-all requires explicit placement wording: `"After this update, Mod X is fully compatible"` → no advice.
     - BBCode list-item separation with 4+ char names: `[list][*]Load this after Alpha Mod[*]Put Beta Mod above this[/list]` → two separate suggestions (`Self` after `Alpha Mod`, and `Self` after `Beta Mod`).
     - Positive Workshop URL resolution through `remote_file_id` (both Pass A and Pass B), plus duplicate `remote_file_id` treated as ambiguous and skipped.
     - Longest-name-first with regex-special characters (`UI Overhaul Dynamic + Tiny Outliner` vs `UI Overhaul Dynamic`), plus ambiguous duplicate mod names skipped.
     - Pass A `<Self>` + other mod on one line (`[olist][*]Alpha Mod[*]This mod (requires New Ship Classes)[*]Beta Mod[/olist]`) skipped cleanly without emitting `New Ship Classes`.
     - Self-links and `/filedetails/discussion/` URLs ignored.
     - Plain `[list]` under `"Load Order"` produces no chain; `[olist]` and `1. 2. 3.` emit consecutive installed pairs skipping uninstalled middle items.
     - General `"placed last in the load order"` becomes read-only `advice`.
     - Existing `load_after` and `dismissed` suppress suggestions (minor quote change does not resurrect dismissed).
     - Partial cache item missing `"title"` (e.g. `{"time_updated": 2000}`) does not crash.
     - Loop-closing suggestion routed to `conflicts` via `_find_cycle_path` (including externally injected cycle).
     - BBCode stripped and raw `<script>` kept as plain text.
     - Non-mutation check: deep-equal `LoadedModRecords` and `descriptors` before/after, plus real `mod_records.json` bytes unchanged.

4. **Extend `tests/test_mod_records.py`**
   - `dismiss_suggestion`: persists, deduplicates, enforces 200-entry cap with `ValueError` (no eviction), respects `read_only=True` (`PermissionError`), rejects empty/equal/`"vanilla"` IDs (`ValueError`).
   - `add_link`: normalizes/truncates `quote` to `MAX_QUOTE_LENGTH` (500); un-dismiss lifecycle: `dismiss` → `add_link` clears → `remove_link` leaves cleared and prunes empty record.

---

## Verification

1. Run `pytest tests/test_steam_suggestions.py tests/test_mod_records.py tests/test_mod_records_api.py -v`.
2. Run `ruff check stellaris_codex/playsets/steam_suggestions.py stellaris_codex/playsets/mod_records.py tests/test_steam_suggestions.py tests/test_mod_records.py`.
3. Optional quick sanity check on local `.stellariscodex_cache/steam_meta.json` (if present) measuring parse time and generated initials aliases.
