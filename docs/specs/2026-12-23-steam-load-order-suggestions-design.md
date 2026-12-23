# Steam Description Load-Order Suggestions (Step 2) — Design Specification

**Date:** 2026-12-23  
**Feature Slug:** `steam-load-order-suggestions`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Build on PR 1 (`mod-records-and-load-after-links`, merged on `main`) by reading already-cached Steam Workshop descriptions (`steam_meta.json`) to surface **opt-in load-order link suggestions** and **read-only load-order advice** without ever moving a mod automatically.

### What This Delivers

1. **Server-free description parser (`stellaris_codex/playsets/steam_suggestions.py`):** Scans cached Steam Workshop descriptions for installed mods and produces three per-mod buckets:
   - **Suggestions** (`mod` loads after `target`, with a plain-text `quote` and `source_mod_id` naming whose description it came from): rendered with **Accept** and **Reject** buttons.
   - **Conflicting suggestions**: suggestions that would close a cycle with existing `load_after` links, shown with the cycle path and **no Accept button** (still dismissible via **Reject**).
   - **Advice**: general or direction-unclear load-order statements (e.g., `"place last in the load order"`, a sentence about an uninstalled third-party subject like `"The X patch should be placed below Other"`, or a sentence mentioning another mod without clear before/after direction), shown read-only with no Accept/Reject button.
2. **Zero schema migration:** Reuses `source: "steam"`, `quote`, and `dismissed` already present in `mod_records.json` (`schema_version: 1`), adding `ModRecordStore.dismiss_suggestion(mod_id, target_id)`.
3. **API & UI integration:**
   - `GET /api/mod-records/suggestions` returns server-computed per-mod `suggestions`, `conflicts`, `advice`, and `suggestion_count` so React holds zero parsing or cycle logic. Fetched on app startup, after Steam Refresh / Workshop Sync, and after link add/remove/dismiss—**never** inside `refreshAll()` (which runs after every drag).
   - `POST /api/mod-records/links` accepts optional `source: "user" | "steam"` (default `"user"`) and `quote: str` (default `""`, max 500 chars) so **Accept** reuses the exact PR 1 enforcement, snapshot, and pairwise conflict outcome flow.
   - `POST /api/mod-records/suggestions/dismiss` persists a rejected target in `mod_records.json`'s `dismissed` list so minor description edits never resurrect it.
   - **`ModInspectorDrawer`** renders the three groups inside the Mod Record section.
   - **`LoadOrderView`** displays a compact sky-tinted `N tip(s)` chip on rows with `suggestion_count > 0`, clicking directly into `ModInspectorDrawer`.
4. **PR 1 follow-up fix (`reorder_playset_relative` `undone_by_link` check):** Compare relative order (`moved` above vs below `target`), not strict adjacency, **and** treat a move that reverts outright to the pre-request order (when `requested_items != original_items`) as undone. Thus `[M, P, Z, T]` with `P -> M`, requesting `"move M before T"` → `[Z, M, P, T]` succeeds, while `[X, T, M, Y]` with `M -> T`, requesting `"move M after X"` → reverted back to `[X, T, M, Y]` still returns HTTP 409.

### Non-Goals & Anti-Goals

- **Never move a mod or create a link because of a Steam description alone:** Only an explicit **Accept** click creates a link and runs PR 1's `enforce_links`.
- **No live Steam network fetches during suggestion parsing:** Reads only the existing local `.stellariscodex_cache/steam_meta.json` cache (updated via the existing **Refresh Steam** / **Sync Workshop** flows).
- **No new persistent suggestion cache file:** Parsing ~260 cached descriptions takes ~350 ms on demand, which is fast enough for startup, Steam Refresh / Workshop Sync, and link add/remove/dismiss without adding stale-cache bugs—provided it is **never** called inside `refreshAll()` on every drag/toggle.
- **Never render Steam descriptions or quotes as HTML/BBCode:** Strip BBCode tags for clean plain-text quotes and render exclusively as React text nodes.
- **No bulk "Accept All" button:** Heuristic text extraction requires per-suggestion human review.
- **Do not alter `validate/baseline.py`, `patch/materializer.py`, or `index/rules.py` library contracts.**

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Server-free deterministic heuristic parser + dedicated `GET /api/mod-records/suggestions` endpoint (selected)** | Parse `steam_meta.json` on demand in `stellaris_codex/playsets/steam_suggestions.py`, cross-referencing `descriptor_map` and `ModRecordStore` (`load_after` + `dismissed`). Expose `GET /api/mod-records/suggestions` and `POST /api/mod-records/suggestions/dismiss`, and extend `POST /api/mod-records/links` with optional `source`/`quote`. Fetch suggestions only at startup, after Steam Refresh / Workshop Sync, and after link add/remove/dismiss. | Zero new cache files, zero schema migration, deterministic and unit-testable, keeps `GET /api/mod-records` and `refreshAll()` fast during drag/toggle edits (~350 ms parser never runs on drag). |
| 2. Fold suggestions into `GET /api/mod-records` | Re-parse all 270+ Steam descriptions on every `GET /api/mod-records` call (which runs inside `refreshAll()` after every drag/toggle). | Unnecessary repeated parsing on every playset save; couples Steam cache parsing to core record fetches. Rejected. |
| 3. Client-side JS parsing of `steam_meta` descriptions | Send full descriptions to React and parse in TypeScript. | Violates the architecture rule that React holds no rules, and `GET /api/mods` intentionally omits `description` (`include_description=False`). Rejected. |

---

## 3. Steam Description Parser (`stellaris_codex/playsets/steam_suggestions.py`)

Pure, server-free module (no FastAPI imports).

### 3.1 Inputs & Outputs

```python
@dataclass(frozen=True)
class SteamLinkSuggestion:
    mod_registry_id: str          # mod that would load AFTER target
    mod_name: str
    target_registry_id: str       # mod that would load BEFORE mod
    target_name: str
    source_mod_id: str            # registry_id of the mod whose description produced this
    source_mod_name: str
    quote: str                    # plain-text snippet (BBCode stripped, max 300 chars)
    kind: Literal["olist", "sentence"]
    conflict_cycle: tuple[str, ...] = ()      # non-empty iff accepting would close a loop
    conflict_cycle_names: tuple[str, ...] = ()

@dataclass(frozen=True)
class SteamAdviceItem:
    source_mod_id: str
    source_mod_name: str
    quote: str                    # plain-text snippet (max 300 chars)

@dataclass(frozen=True)
class ModSuggestionsBundle:
    suggestions: list[SteamLinkSuggestion]   # actionable (conflict_cycle == ())
    conflicts: list[SteamLinkSuggestion]     # loop-closing (conflict_cycle != ())
    advice: list[SteamAdviceItem]            # read-only general / undirected advice
```

Entry point:

```python
def extract_steam_suggestions(
    descriptors: Mapping[str, ModDescriptor],
    steam_items: Mapping[str, Mapping[str, Any]],
    loaded_records: LoadedModRecords,
) -> dict[str, ModSuggestionsBundle]:
```

### 3.2 BBCode Normalization & Mod Matching

1. **Workshop URL extraction (before stripping BBCode):**
   - Match Steam Workshop item URLs (`steamcommunity.com/sharedfiles/filedetails/?id=<digits>` or `steamcommunity.com/workshop/filedetails/?id=<digits>`).
   - **Skip discussion links** (`/filedetails/discussion/...`, `/discussions/`).
   - **Skip self-links** (`wid == current_mod.remote_file_id`).
   - Map matched `<digits>` to installed `registry_id` via `wid_to_reg: dict[str, str]` built from `descriptors` (`desc.remote_file_id`). Ignore uninstalled Workshop IDs.
2. **Exact installed mod-name matching & own-name initials (`<Self>`):**
   - Build a lookup mapping case-folded installed mod names (`desc.name`, plus `steam_items[wid]["title"]` if distinct) to a **`set[str]` of `registry_id`s**, **requiring length >= 4** (to avoid false matches on 2–3 character abbreviations or common words).
   - If a name maps to **2 or more distinct `registry_id`s**, treat it as **ambiguous** (skip it in Pass A; treat as unclear/advice if matched in Pass B).
   - Match on word/punctuation boundaries (`(?<!\w)...(?!\w)`), longest name first so `"UI Overhaul Dynamic + Tiny Outliner"` matches before `"UI Overhaul Dynamic"`.
   - Never match the current mod against itself as an `<Other>` reference.
   - **Self-reference aliases (`<Self>`):** Inside a mod's **own** description only, `<Self>` matches:
     - `"this mod"`, `"this patch"`, `"this"` (in `"below this"` / `"above this"` / `"after this"` / `"before this"`),
     - the mod's own installed name / Steam title, and
     - **the initials of the mod's own name (3+ letters)** extracted from alphabetic word tokens (e.g., `"Dawn Of Ascension"` → `"DoA"`, `"Expanded Stellaris Ascension Perks"` → `"ESAP"`), matched case-insensitively on word boundaries. Never use initials to match *other* mods.
3. **BBCode normalization & plain-text quote cleanup:**
   - Produce **one normalized text** for Pass B (and Pass A line matching) so list items never concatenate into a single sentence:
     - Replace `[url=...]label[/url]` with `label` (or the resolved mod name if the label is a raw URL).
     - Replace **block-level BBCode tags** (`[*]`, `[list]`, `[/list]`, `[olist]`, `[/olist]`, `[h1]`, `[/h1]`, `[h2]`, `[/h2]`, `[h3]`, `[/h3]`, `[quote]`, `[/quote]`, `[code]`, `[/code]`) with newlines (`\n`).
     - Strip remaining **inline BBCode tags** (`[b]`, `[/b]`, `[i]`, `[/i]`, `[u]`, `[/u]`, `[strike]`, `[/strike]`, `[spoiler]`, `[/spoiler]`, etc.) to empty strings.
   - For display quotes, collapse whitespace inside each line/sentence and truncate cleanly to 300 characters (`...`). Never render quotes as HTML/BBCode.

### 3.3 Extraction Rules (Two Structured Passes)

#### Pass A: Numbered Lists Under a `"Load Order"` Heading (`kind="olist"`)

- Locate headings or bold labels containing `"load order"` (e.g., `[h1]...Load Order...[/h1]`, `[h2]...[/h2]`, `[b]Load Order:?[/b]`, or a standalone line matching `^[^a-zA-Z]*load\s*order[^a-zA-Z]*:?$`, case-insensitive).
- **Only** read a list immediately following that heading (allowing at most 2 short non-heading lines of intro prose) if it is **explicitly ordered**:
  - A BBCode `[olist]...[/olist]` block (splitting items on `[*]`), **OR**
  - A plain-text numbered sequence (`1.` / `1)` followed by `2.` / `2)` …).
- **Never** treat an unordered `[list]...[/list]` or bullet list (`-`, `*`) as an order.
- For each list item, resolve the single installed mod referenced (via Workshop URL first, else longest exact installed mod name, else matching the current mod itself by name/title or `"this mod"`). Skip items that match no installed mod or are ambiguous (2+ distinct installed mods on one line).
- Across the resulting ordered sequence of distinct installed mods `[M_1, M_2, ..., M_k]` (`k >= 2`), emit consecutive pairs: **`M_i` loads after `M_{i-1}`** for `i = 2..k`, with plain-text quote `"Load Order list: {i-1}. {name(M_{i-1})} -> {i}. {name(M_i)}"`.

#### Pass B: Sentence-Level Proximity & Direction (`kind="sentence"`)

Run Pass B on the block-normalized text (§3.2.3), splitting into lines/sentences (on newlines and `. ` / `! ` / `? ` outside URLs). Use **shared verb stems** across both the trigger list and direction regexes:
- Placement verb stems: `loads?|load(?:ed|ing)?|places?|placed|puts?|go(?:es|ing)?|be\s+(?:loaded|placed|put)|(?:is|are)\s+(?:loaded|placed|put)` (matching `"load"`, `"loads"`, `"loaded"`, `"must be loaded"`, `"is placed"`, `"goes"`, etc.).
- Trigger wording (derived from the same stems): `load order`, any placement verb stem followed within 2 words by `after|below|under|above|before|last|at the bottom`, `bottom of (?:the |your )?load order`, `prioriti[sz](?:e|ed|es) over`, `below this`, `above this`, `after this`, `before this`.
- Explicit placement wording (required for emitting read-only `SteamAdviceItem` from 1-mod or 2+-mod sentences so non-advice lines like `"After this update, Mod X is fully compatible"` are ignored): matches a placement verb stem with a direction preposition (`after|below|under|above|before|last|bottom`) or `prioriti[sz](?:e|ed|es) over` or `load\s*order`.

1. **Sentence-scoped negation & negated-directive filter (with clause rescue):**
   - **Load-order negation:** If a sentence matches `load\s*order\s+(?:generally\s+)?(?:does\s+not|doesn't|doesnt)\s+matter`, `any\s+order`, `order\s+(?:does\s+not|doesn't)\s+matter`, or `no\s+specific\s+load\s*order`:
     - If it contains a contrast clause (`outside of`, `except`, `unless`, `however`, `but`) followed by further text, evaluate **only the trailing clause** after the contrast marker.
     - Otherwise skip that sentence (never skipping subsequent sentences).
   - **Negated directives (must NOT emit inverted links):** Skip any sentence matching:
     - `(?:do\s*not|don'?t|never)\s+(?:\w+\s+){0,3}?(?:load|place|put|go)` (e.g., `"Do not load this mod before X"`, `"don't put it below X"`), OR
     - `(?:should|must|needs?\s+to|has\s+to)\s*(?:not|never|n't)\s+(?:\w+\s+){0,3}?(?:load|place|put|go|be\s+loaded|be\s+placed)`.
2. **Resolve referenced installed mod(s) in the sentence:**
   - Extract installed non-self mod references via Workshop URL (excluding `/discussion/` and self-ID) or exact unambiguous installed mod name (`len >= 4`, mapping to a single `registry_id`).
   - **Zero other installed mods referenced:** If the sentence matches general placement advice (`load(?:ed)?\s+last`, `place(?:d)?\s+(?:last|at\s+the\s+bottom|near\s+the\s+bottom)`, `put\s+(?:last|at\s+the\s+bottom)`, `bottom\s+of\s+(?:the\s+|your\s+)?load\s*order`), emit a `SteamAdviceItem` on the current mod. Otherwise ignore.
   - **Exactly one other installed mod `Other` referenced:** Determine both **subject** and **direction** relative to `Self` (the mod whose description this is):
     - **Strict imperative definition:** An imperative clause starts directly with the placement verb (after optional list/whitespace/conjunction), **not** after an arbitrary noun phrase.
     - **Subject guard (both directions):**
       - For **`Self` loads after `Other`**: allow only a strict imperative clause OR an explicit `this mod` / `this patch` / `<Self>` subject (including `Self`'s own 3+ letter initials). Unrecognized third-party subjects (e.g. `"The X patch should be placed below Other"` where `X` is uninstalled) become read-only `SteamAdviceItem` (if explicit placement wording is present).
       - For **`Other` loads after `Self`**: **do NOT allow a free 60-char wildcard gap** between `<Other>` and the verb. Allow only explicit filler between `<Other>` and the verb/modal: an optional parenthetical alias `\([^)]{1,20}\)`, optional `,?\s*then`, optional pronoun `(?:that|it|they)`, or an `and`-compound (e.g., `and (?:related |its )?(?:compatibility )?patch(?:es)?`). A gap containing a determiner + unrecognized noun (e.g., `"If you are using Gigastructural Engineering, the ISA patch should be placed below DoA"`) must **not** match and instead becomes read-only `SteamAdviceItem` (if explicit placement wording is present).
     - **Drop `"over"` for `load`/`place`/`put`:** Do **not** treat `"load over"`, `"place over"`, or `"put over"` as a direction. Only `"prioriti[sz](?:e|ed|es) over <Other>"` (with imperative or `<Self>` subject) maps to `Self loads after Other`.
     - **`Self` loads after `Other`** (link owned by `Self`, `target = Other`):
       - Imperative or `<Self>` subject + verb stem (using `loads?|load(?:ed|ing)?|places?|placed|puts?|go(?:es|ing)?|be\s+(?:loaded|placed|put)|(?:is|are)\s+(?:loaded|placed|put)`) + optional `this\s+mod|this\s+patch|it` + `(?:after|below|under)\s+<Other>`
       - Imperative or `<Self>` subject + `(?:(?:should|must)\s+be\s+|be\s+)?prioriti[sz](?:e|ed|es)\s+over\s+<Other>`
       - `<Other>` + explicit filler + optional modal + verb stem + `(?:above|before)\s+<Self>`
     - **`Other` loads after `Self`** (link owned by `Other`, `target = Self`):
       - `<Other>` + explicit filler + optional modal + verb stem + `(?:below|after|under)\s+<Self>`
       - Imperative + `(?:load|place|put)\s+<Other>\s+(?:below|after|under)\s+<Self>`
       - Imperative or `<Self>` subject + verb stem + optional `this\s+mod|this\s+patch` + `(?:above|before)\s+<Other>`
     - **Unclear / conflicting direction or unrecognized subject:** Emit a `SteamAdviceItem` on `Self` **only if the sentence contains explicit placement wording** (otherwise ignore).
   - **Two or more other installed mods in one prose sentence:** Do not guess pairwise direction; emit as `SteamAdviceItem` on `Self` only if the sentence contains explicit placement wording.

### 3.4 Filtering, Deduplication, & Cycle Detection

For every candidate `(mod_id, target_id)` produced by Pass A or Pass B:
1. Ignore if `mod_id == target_id` or either ID is absent from `descriptors`.
2. **Already linked:** Ignore if `target_id` is already in `loaded_records.records[mod_id].load_after` (any source).
3. **Already dismissed:** Ignore if `target_id` is already in `loaded_records.records[mod_id].dismissed`.
4. **Deduplicate:** Keep at most one suggestion per `(mod_id, target_id)` (preferring `kind="olist"` over `kind="sentence"`, then first encountered).
5. **Cycle check (same graph as `add_link`):** Reuse `_find_cycle_path(loaded_records.records, mod_id, target_id)` from `stellaris_codex.playsets.mod_records` (checking **all** stored `load_after` links, including any in-cycle edges, so suggestions match the write path exactly and never show **Accept** on a link that would return HTTP 409).
   - If `_find_cycle_path` returns a path `[mod_id, target_id, ..., mod_id]`, set `conflict_cycle = tuple(path)` (with display names in `conflict_cycle_names`) and place the item in `bundle[mod_id].conflicts` instead of `bundle[mod_id].suggestions`.
   - Otherwise: place in `bundle[mod_id].suggestions`.
6. **Advice deduplication:** Deduplicate `SteamAdviceItem` per mod by case-folded quote, capping at 5 advice items per mod.

---

## 4. Store & API Extensions

### 4.1 `ModRecordStore` (`stellaris_codex/playsets/mod_records.py`)

- Add `dismiss_suggestion(self, mod_id: str, target_id: str) -> LoadedModRecords`:
  - Acquires `_file_lock()`, validates stripped non-empty distinct IDs (neither `"vanilla"`), loads fresh records, appends `target_id` to `records[mod_id].dismissed` if not already present (if already at `MAX_LINKS_PER_MOD` = 200, **raise `ValueError` → HTTP 400; never evict**), writes atomically, and returns the updated `LoadedModRecords`.
- Add `MAX_QUOTE_LENGTH = 500` constant. In `add_link(...)`:
  - Normalize `quote = (quote or "").strip()[:MAX_QUOTE_LENGTH]`.
  - **Dismissed lifecycle (explicit decision):** Explicitly adding/accepting `(mod_id, target_id)` via `add_link` **removes `target_id` from `records[mod_id].dismissed`** if present. Removing that link later allows the suggestion to reappear (making manual add-then-remove the only un-dismiss path; no separate un-dismiss route is needed).

### 4.2 API Routes (`stellaris_codex/api/routers/mod_records.py`, `stellaris_codex/api/schemas.py`)

Mount two new endpoints on the existing `mod_records.router` (keeping all existing 70 routes in exact order and appending the 2 new routes at the end of `mod_records.router`; update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py`):

1. **Extend `CreateModLinkRequest` (`schemas.py`):**
   - `registry_id: str`
   - `target_registry_id: str`
   - `source: Literal["user", "steam"] = "user"` (default `"user"` keeps PR 1 callers unchanged)
   - `quote: str = ""` (validated `<= 500` chars)
   - In `POST /api/mod-records/links`: pass `source=req.source` and `quote=req.quote` to `state.record_store.add_link(...)` (which clears `req.target_registry_id` from `dismissed` per §4.1).
2. **`GET /api/mod-records/suggestions`:**
   - Reads `loaded = state.record_store.load()` (HTTP 503 on `ModRecordsUnavailableError` / `ModRecordsSchemaError`) and `steam_items = state.steam_client._load_cache().get("items", {})`.
   - Calls `extract_steam_suggestions(state.descriptor_map, steam_items, loaded)`.
   - Returns:
     ```json
     {
       "mods": {
         "mod/ugc_456.mod": {
           "registry_id": "mod/ugc_456.mod",
           "suggestions": [
             {
               "mod_registry_id": "mod/ugc_456.mod",
               "mod_name": "UI Overhaul Dynamic - Tiny Outliner",
               "target_registry_id": "mod/ugc_123.mod",
               "target_name": "UI Overhaul Dynamic",
               "source_mod_id": "mod/ugc_456.mod",
               "source_mod_name": "UI Overhaul Dynamic - Tiny Outliner",
               "quote": "Load Order list: 1. UI Overhaul Dynamic -> 2. UI Overhaul Dynamic - Tiny Outliner",
               "kind": "olist"
             }
           ],
           "conflicts": [],
           "advice": [],
           "suggestion_count": 1
         }
       },
       "total_suggestions": 1,
       "warnings": []
     }
     ```
   - `suggestion_count` counts **only actionable `suggestions`** (so Load Order row chips don't light up for read-only advice).
   - Never modifies `mod_records.json` or any playset.
3. **`POST /api/mod-records/suggestions/dismiss`:**
   - Body: `DismissSuggestionRequest(registry_id: str, target_registry_id: str)`.
   - `.strip()`s both IDs; HTTP 400 on empty/equal/`"vanilla"`; HTTP 403 in `read_only` mode; HTTP 503 on `ModRecordsUnavailableError` / `ModRecordsSchemaError`.
   - Calls `state.record_store.dismiss_suggestion(reg_id, target_id)` (never modifies any playset).
   - Returns fresh `{"records": ..., "warnings": ...}` (same single refresh mechanism as every other mod-record mutation: the UI applies `records` and calls `fetchModSuggestions()`).

### 4.3 PR 1 Follow-Up Fix: `reorder_playset_relative` `undone_by_link` (`stellaris_codex/api/routers/playsets.py`)

In `reorder_playset_relative`, replace the strict-adjacency check with **relative-order comparison plus full-revert detection**:
- For `relation == "before"`: `order_violated = (moved_pos > target_pos)`.
- For `relation == "after"`: `order_violated = (moved_pos < target_pos)`.
- Also detect full revert: `reverted_to_original = (requested_enabled_order != orig_enabled_order and sim_enabled_order == orig_enabled_order)`.
- Set `undone_by_link = order_violated or reverted_to_original`.
  - `[M, P, Z, T]` (`P -> M`), `"move M before T"` → `[Z, M, P, T]` (`order_violated=False, reverted_to_original=False`) → accepted (200).
  - `[X, T, M, Y]` (`M -> T`), `"move M after X"` → requested `[X, M, T, Y]` → enforced `[X, T, M, Y]` (`reverted_to_original=True`) → still rejected (409).

---

## 5. Frontend UI (`web/src/`)

### 5.1 Types & Client (`web/src/api/types.ts`, `web/src/api/client.ts`)

- Add `SteamLinkSuggestionDto`, `SteamAdviceItemDto`, `ModSuggestionsBundleDto`, and `ModSuggestionsResponse`.
- Extend `api.createModLink(registryId, targetRegistryId, options?: { source?: "user" | "steam"; quote?: string })`.
- Add `api.getModSuggestions(): Promise<ModSuggestionsResponse>` and `api.dismissModSuggestion(registryId: string, targetRegistryId: string): Promise<ModRecordsResponse>`.

### 5.2 State Wiring (`web/src/App.tsx`)

- Store `modSuggestions: Record<string, ModSuggestionsBundleDto>` in `App.tsx`.
- **Do NOT call `api.getModSuggestions()` inside `refreshAll()`** (`refreshAll()` runs after every drag/toggle).
- Add a single `fetchModSuggestions()` helper with a **latest-wins `seq` guard** (`suggestionsReqSeqRef`, matching `baselineReqSeqRef` in `App.tsx`) that catches 503/errors without disturbing other state and preserves previous `modSuggestions`.
- Add a single `handleModRecordsChanged(res: ModRecordsResponse)` helper in `App.tsx` that calls `applyModRecordsSnapshot(res)` and then triggers `void fetchModSuggestions()`. Pass `handleModRecordsChanged` as `onModRecordsChanged` to `LoadOrderView` and `ModInspectorDrawer`, and use it in the toast **Remove link** action—so every link add, remove, and dismiss refreshes suggestions through one path (no extra `onSuggestionsChanged` / `onRefreshSuggestions` props).
- Invoke `fetchModSuggestions()` **only** at:
  1. Initial app startup (once indexing reaches `ready` / initial load completes),
  2. After **Refresh Steam** (`handleRefreshSteam`) or **Sync Workshop** (`handleSyncWorkshop`),
  3. After **Reindex** (`handleReindex`) completes and indexing is no longer running (since Reindex syncs Workshop descriptors by default),
  4. Inside `handleModRecordsChanged(res)` (covering link add, remove, mark-checked, and suggestion dismiss).
- Pass `modSuggestions` to `LoadOrderView` and `modSuggestions[inspectedModId] ?? null` to `ModInspectorDrawer`.

### 5.3 Load Order Row Chip (`web/src/views/LoadOrderView.tsx`)

- On any mod row where `(modSuggestions?.[regId]?.suggestion_count ?? 0) > 0`, render a compact sky-tinted pill chip (`1 tip` / `${count} tips`, with `Lightbulb` or `Sparkles` icon from `lucide-react`), `title="Steam description load-order suggestion(s) — click to review"`.
- Clicking the chip (`e.stopPropagation()`) calls `onInspectMod(regId)` to open `ModInspectorDrawer`.
- No bulk accept action and no automatic moves.

### 5.4 Mod Inspector Drawer (`web/src/components/ModInspectorDrawer.tsx`)

Inside the editable **Mod Record** section (below **Loaded before** and above **Notes**), render when any of `suggestions`, `conflicts`, or `advice` is non-empty:

1. **Suggested Links (`suggestions`):**
   - Each card shows:
     - `"Always load after {target_name}"` + muted attribution `"from {source_mod_name}'s Steam description"`.
     - Quoted plain-text sentence in a muted blockquote (`text-slate-300`, rendered as React text—never `dangerouslySetInnerHTML`).
     - Two buttons: **Accept** (calls `api.createModLink(mod_registry_id, target_registry_id, { source: "steam", quote })`, updates records, refreshes active playset if `res.playset_updated`, and shows the pairwise conflict outcome toast) and **Reject** (calls `api.dismissModSuggestion(mod_registry_id, target_registry_id)`).
     - Disabled while a mutation is in flight; errors display in the drawer's existing inline error slot.
2. **Conflicting Suggestions (`conflicts`):**
   - Amber card showing `"Conflicts with existing links: {conflict_cycle_names.join(' → ')}"`, the plain-text quote, **no Accept button**, and a **Dismiss** button (`dismissModSuggestion`).
3. **Load-Order Advice (`advice`):**
   - Muted read-only list of plain-text quotes (e.g., `"placed last in the load order"`), with no Accept or Reject button.

---

## 6. Verification & Tests

1. **Parser unit tests (`tests/test_steam_suggestions.py`):**
   - Sentence-level direction & verb stems: `"This mod loads after X"`, `"X loads after this mod"`, `"X must be loaded before this mod"`, `"load below X"`, and `"New Ship Classes and related compatibility patches should be below this"` (using 4+ char installed name `New Ship Classes`).
   - **Verbatim Dawn Of Ascension / initials test:** Installed mods `"Dawn Of Ascension"` and `"Acquisition of Technology"`, using the verbatim cached line `"    [*]  load order generally doesn't matter, outside of if you use Acquisition of Technology (AOT), then that needs to go below DoA "` → emits suggestion `Acquisition of Technology loads after Dawn Of Ascension` (matching 3-letter own-name initials `DoA`).
   - **Subject guards (both directions) & `"over"` drop:**
     - `"The X patch should be placed below Other"` (where `X` is uninstalled) emits read-only `advice`, **not** `Self -> Other`.
     - `"If you are using Gigastructural Engineering, the ISA patch should be placed below DoA"` (where `ISA` is uninstalled) emits read-only `advice`, **not** `Gigastructural Engineering -> DoA`.
     - `"place over Other"` / `"load over Other"` does **not** emit a suggestion.
   - **Negation & negated-directive skipping:** `"Compatible with X (load order does not matter)"`, `"Do not load this mod before X"`, and `"just don't put it below X"` produce **no** suggestion.
   - **Single-mod catch-all requires explicit placement wording:** `"After this update, Mod X is fully compatible"` produces **no** advice.
   - **BBCode list-item separation:** `[list][*]Load this after A[*]Put B above this[/list]` emits two separate suggestions (items are split by newlines, never concatenated).
   - **Ambiguous duplicate mod names:** Two installed mods sharing the same name/title are skipped (not resolved silently to one).
   - Self-links and `/filedetails/discussion/` URLs are ignored.
   - Plain `[list]` under a `"Load Order"` heading produces **no** ordered chain; `[olist]` and `1. 2. 3.` under a `"Load Order"` heading emit consecutive installed-mod pairs (skipping uninstalled middle items cleanly).
   - General `"placed last in the load order"` becomes read-only `advice`.
   - Existing `load_after` links and `dismissed` targets are suppressed; minor quote wording change does **not** resurrect a dismissed target.
   - Loop-closing suggestion lands in `conflicts` using `_find_cycle_path` (matching `add_link`, including an externally injected cycle edge).
   - BBCode tags and raw HTML characters (`<script>`) are stripped/kept as plain text.
   - Never mutates `mod_records.json` or any playset.
2. **API integration tests (`tests/test_mod_records_api.py`, `tests/test_api.py`):**
   - Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` (`70 -> 72` routes).
   - **PR 1 follow-up fix tests:**
     - `[M, P, Z, T]` (`P` linked after `M`), `"move M before T"` → `undone_by_link: false`, applies `[Z, M, P, T]` (200).
     - Existing regression `[X, T, M, Y]` (`M` linked after `T`), `"move M after X"` → reverted to original → `undone_by_link: true` (409).
   - `GET /api/mod-records/suggestions`: returns suggestions, conflicts, advice, and `suggestion_count`; returns 503 on store unavailable/schema error; never moves any mod.
   - `POST /api/mod-records/links` with `source="steam"` and `quote`: persists `source="steam"` and `quote`, clears `target` from `dismissed` if present, enforces active playset, returns `pair_outcome`.
   - `POST /api/mod-records/suggestions/dismiss`: persists in `dismissed`, enforces 200-entry cap with 400 (no eviction), suppresses suggestion on subsequent `GET /api/mod-records/suggestions`, returns 403 in `read_only` mode and 503 on store error.
3. **Frontend tests (`web/src/__tests__/`):**
   - `client.test.ts`: verify `getModSuggestions`, `dismissModSuggestion`, and `createModLink` with `{ source: "steam", quote }`.
   - `App.test.tsx`: verify `getModSuggestions` is called on initial load, after Steam Refresh / Workshop Sync / Reindex, and inside `handleModRecordsChanged` (add, remove, toast Remove-link, dismiss) — and is **NOT** called by `handleUpdateItems` / `refreshAll()` during a drag/reorder. Include a latest-wins `seq` check test.
   - `ModRecords.test.tsx`:
     - `LoadOrderView` renders `N tip(s)` chip when `suggestion_count > 0`, hides it when only `advice` exists, and clicking opens `ModInspectorDrawer`.
     - `ModInspectorDrawer` renders Suggested Links (Accept calls `createModLink` with `source: "steam"` + `quote` and refreshes when `playset_updated`; Reject calls `dismissModSuggestion`), Conflicting Suggestions (no Accept button, shows cycle path), and read-only Advice (no buttons, HTML-like text escaped as plain text).
4. **Docs, bundle & CI hygiene:**
   - Update `CHANGELOG.md`, `README.md`, and `ARCHITECTURE.md` (adding `steam_suggestions.py`).
   - Record measured parser duration on the real cache in the PR description.
   - Run `npm test`, `npm run lint`, `npm run build` in `web/` and commit rebuilt `stellaris_codex/static/`.
   - Run `pytest` and `ruff check stellaris_codex tests`.
