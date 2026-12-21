# Script Documentation Check — Design Specification

**Date:** 2026-12-21
**Status:** Revised after Spec Review 1
**Parent Project:** Codex: Stellaris (`stellaris_codex`)
**Prior Art / Attribution:** Algorithm adapted from [DrukhalManager](https://github.com/Dukko/DrukhalManager) (`core/src/paradox/script_docs.rs` and `core/src/merge/script_check.rs`, MIT License). Credit DrukhalManager in module docstrings, `NOTICE.md`, and `THIRD_PARTY_NOTICES.md`.

---

## 1. Goal, Users & Constraints

Stellaris silently skips unrecognized effect and trigger names in mod scripts at runtime, causing features to break without obvious feedback after game updates. At each launch, Stellaris writes its own C++ engine scripting reference to `<user_dir>/logs/script_documentation/` (`effects.log`, `triggers.log`, `scopes.log`, `modifiers.log`).

This feature checks mod scripts against that documentation (plus vanilla and enabled-mod `scripted_effects` / `scripted_triggers`) for two consumers:

1. **Codex: Stellaris UI users:** On-demand **Script Docs** sub-tab under **Validate** (alongside **Baseline Audit** and **Script Impact**), scanning the active playset without slowing startup or holding `CodexState._lock`.
2. **Standalone Python library callers:** Plain Python functions callable without FastAPI, `CodexState`, or a running server to check a single mod folder against either a live Stellaris installation or a saved vanilla snapshot archive (a `.zip` containing `game/`, `script_documentation/`, and `manifest.json` with `game_version`).

### Non-Goals & Explicit Limitations
- **Names only:** Checks whether effect and trigger names are known and used in the right context. It does **not** check scopes, argument values, or changed engine behaviour. The Web UI states this clearly in an always-visible banner.
- **No `modifiers.log` vanilla assumption:** Stellaris writes modifiers from whatever mods were enabled at launch into `modifiers.log`. Do **not** load or treat `modifiers.log` as a vanilla modifier list.
- **No modifications to Paradox/mod files:** Strictly read-only against game, user, and mod directories (writes only its own versioned JSON cache file under `cache_dir` when `read_only=False`).

### Library Compatibility Guardrails (Do Not Break)
- `stellaris_codex/validate/baseline.py`: Keep `_ERROR_LOG_FILE_RE` (with the extracted path in capture group 1 or group 2) and `_is_benign_error_log_line` intact.
- `stellaris_codex/patch/materializer.py`: Any future `PatchEntry` fields must have default values.
- `stellaris_codex/index/rules.py`: Keep the `lookup_folder_rule` signature intact.
*(None of these three files are modified by this feature.)*

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **A. Standalone library modules + on-demand Validate sub-tab (Selected)** | Pure Python modules `validate/script_docs.py` and `validate/script_check.py` with zero FastAPI/`api` imports, plus an on-demand epoch-cached API/UI panel mirroring `script_impact.py`. | Cleanly serves standalone Python callers without starting a server; zero startup overhead; reuses existing Validate tab patterns and lock-free scanning. |
| **B. Integrate into `WorldIndex` / `CodexState` indexing** | Learn vanilla context and scan mods during `resolve_active()` / `reindex()`. | Slows every startup/reindex; couples the check to `CodexState` so standalone callers cannot use it without a server. Rejected. |

---

## 3. Architecture, Data Model & Public Signatures

### 3.1 Script Documentation Loader (`stellaris_codex/validate/script_docs.py`)

```python
@dataclass(frozen=True)
class ScriptDocEntry:
    name: str
    text: str


@dataclass(frozen=True)
class ScriptDocs:
    effects: dict[str, ScriptDocEntry]
    triggers: dict[str, ScriptDocEntry]
    scopes: frozenset[str]          # lowercased scope link names from scopes.log
    source_label: str               # directory or zip path used
    effects_mtime: float | None     # None when loaded from snapshot zip
    game_binary_mtime: float | None # mtime of stellaris.exe / stellaris if found
    is_stale: bool                  # True when effects_mtime < game_binary_mtime


def load_script_docs(
    user_dir: Path | None = None,
    *,
    docs_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    game_dir: Path | None = None,
) -> ScriptDocs | None:
```

**Loading & Parsing:**
- Resolution order: explicit `docs_dir` → `snapshot_zip` (`script_documentation/*.log`) → `user_dir / "logs" / "script_documentation"`.
- Requires both `effects.log` and `triggers.log`; returns `None` if either is missing or unreadable. `scopes.log` is optional. `modifiers.log` is intentionally ignored.
- Entry header rule: lines matching `<name> - <description>` where `<name>` starts with `[A-Za-z_]` and contains only `[A-Za-z0-9_:]`. Subsequent non-header lines attach to the current entry (trailing blank lines trimmed).
- **Staleness check:** When loading from disk (`user_dir` or `docs_dir`) and `game_dir` is provided, compare `effects.log` mtime against the installed game binary (`stellaris.exe` on Windows, `stellaris` on Linux, `Stellaris.app/Contents/MacOS/stellaris` on macOS, falling back to `launcher-settings.json` if the binary is absent). Set `is_stale = True` if `effects_mtime < game_binary_mtime`.

### 3.2 Core Types, Vanilla Context Learning & Caching (`stellaris_codex/validate/script_check.py`)

```python
ScriptCtx = Literal["effect", "trigger"]
ScriptProblem = Literal[
    "unknown",
    "wrong_kind",
    "capitalisation",
    "unsure",
    "elsewhere",
    "bom",
]

KIND_ORDER: dict[ScriptProblem, int] = {
    "unknown": 0,
    "wrong_kind": 1,
    "bom": 2,
    "capitalisation": 3,
    "unsure": 4,
    "elsewhere": 5,
}

CONTEXT_RULES_VERSION: int = 1  # Bump when learning rules or tree parser semantics change.


@dataclass(frozen=True)
class ScriptDocFinding:
    file: str                       # Original-case POSIX relative path inside mod
    line: int                       # 1-based line number (call-site line for inline_script expansions)
    name: str                       # Offending token (or relpath for "bom")
    kind: ScriptProblem             # Problem classification
    ctx: ScriptCtx                  # "effect" or "trigger"
    uncertain: bool                 # True for "capitalisation", "unsure", and "elsewhere"
    mod_name: str = ""
    registry_id: str = ""


@dataclass(frozen=True)
class KnownNames:
    effects: frozenset[str]         # exact-case effect names
    triggers: frozenset[str]        # exact-case trigger names
    effects_lower: frozenset[str]   # lowercased effect names
    triggers_lower: frozenset[str]  # lowercased trigger names
    scopes: frozenset[str]          # lowercased scope links
    effect_iters: frozenset[str]    # lowercased documented effects starting with every_/random_/ordered_
    trigger_iters: frozenset[str]   # lowercased documented triggers starting with any_/count_


@dataclass
class LearnedVanillaContext:
    version: str
    rules_version: int
    anchors: dict[str, ScriptCtx]                   # lowercased block name -> "effect" | "trigger"
    allowed: dict[tuple[str, ScriptCtx], set[str]]  # (lowercased anchor, ctx) -> lowercased plain settings
    seen: set[str]                                  # all lowercased plain keys seen inside vanilla blocks
    inline_scripts: dict[str, str]                  # lowercased normalized inline_script name -> raw text
    vanilla_scripted_effects: set[str] = field(default_factory=set)   # exact-case vanilla scripted effect names
    vanilla_scripted_triggers: set[str] = field(default_factory=set)  # exact-case vanilla scripted trigger names


@dataclass
class ScriptDocReport:
    scanned: bool
    docs_available: bool
    docs_stale: bool
    vanilla_available: bool
    docs_source: str | None
    playset_slug: str | None
    game_version: str | None        # displayed version (effective_game_version)
    installed_game_version: str | None
    generated_at: str
    elapsed_ms: int
    scanned_mod_count: int
    scanned_file_count: int
    skipped_file_count: int
    truncated: bool
    total_findings: int             # total BEFORE 500-finding cap
    summary: dict[str, int]         # keys: total, certain, uncertain, unknown, wrong_kind, capitalisation, unsure, elsewhere, bom
    findings: list[ScriptDocFinding]
```

**Public helper signatures:**
```python
def learn_vanilla_context(
    docs: ScriptDocs,
    *,
    game_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    version: str = "",
) -> LearnedVanillaContext: ...

def ensure_vanilla_context(
    docs: ScriptDocs,
    *,
    game_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    cache_dir: Path | None = None,
    version: str | None = None,
    read_only: bool = False,
) -> LearnedVanillaContext: ...

def check_mod_script_docs(
    mod_dir: Path,
    *,
    game_dir: Path | None = None,
    user_dir: Path | None = None,
    docs_dir: Path | None = None,
    snapshot_zip: Path | None = None,
    extra_mod_dirs: Sequence[Path] = (),
    cache_dir: Path | None = None,
    version: str | None = None,
    read_only: bool = False,
    context: LearnedVanillaContext | None = None,
    docs: ScriptDocs | None = None,
) -> list[ScriptDocFinding]: ...

def analyze_playset_script_docs(
    world_index: WorldIndex,
    *,
    playset_slug: str | None,
    game_dir: Path | None,
    user_dir: Path | None,
    cache_dir: Path | None,
    read_only: bool,
    display_game_version: str | None,
    installed_game_version: str | None,
) -> ScriptDocReport: ...
```

**Exception mapping for standalone callers:**
- `ValueError`: neither `docs` nor any of `(docs_dir, snapshot_zip, user_dir)` was provided; or neither `context` nor `(game_dir, snapshot_zip)` was provided.
- `FileNotFoundError`: `mod_dir` does not exist / is not a directory; `game_dir` / `snapshot_zip` does not exist; or `load_script_docs(...)` returned `None` (`effects.log` or `triggers.log` missing).

**Learning algorithm (`learn_vanilla_context`):**
- Reads either loose `game_dir` (recursively via `rglob("*.txt")`) or `snapshot_zip` (`game/...` entries; `manifest.json` supplies `game_version` when `version` is not passed). Never reads mod files.
- Builds vanilla `KnownNames` from `ScriptDocs` plus vanilla `common/scripted_effects/**/*.txt` and `common/scripted_triggers/**/*.txt` top-level block names.
- **Seeded anchors:** Pre-populates core Stellaris block anchors (`trigger`, `potential`, `allow`, `possible` → `"trigger"`; `immediate`, `option`, `effect` → `"effect"`) so trimmed fixtures and small snapshots always check event/decision/building bodies.
- **Two-pass anchor learning** over vanilla `events/**/*.txt` and `common/**/*.txt` (excluding `common/inline_scripts/**`), expanding vanilla `inline_script` calls before walking:
  - Tallies are **summed per lowercased block name across all vanilla files** for undecided blocks (`ctx is None`), counting each plain non-scope/non-logic/non-flow child key as `effect`, `trigger`, `both`, or `other`.
  - Flow (`if`, `else_if`, `else`, `while`), logic (`and`, `or`, `not`, `nor`, `nand`), iterators, and known effect/trigger names are never learned as anchors.
  - Threshold (`MIN_CHILDREN = 8`, `85%` match):
    - `total = effect + trigger + both + other >= 8`
    - `(effect + both) * 100 >= 85 * total and effect >= trigger` → `anchors[anchor_l] = "effect"`
    - `(trigger + both) * 100 >= 85 * total and trigger > effect` → `anchors[anchor_l] = "trigger"`
  - Pass 2 re-walks with Pass 1's `anchors` to discover nested anchors and populate `allowed[(anchor_l, ctx)]` (every lowercased key vanilla itself places in that block). If Pass 2 adds new anchors, run one final `allowed` collection pass.
  - Collects `seen` (every lowercased plain key inside any top-level vanilla block, plus all `allowed` keys) and vanilla `common/inline_scripts/**/*.txt` templates.
- **Caching (`ensure_vanilla_context`):**
  - Cache version key is strictly the **installed** vanilla version (from `<game_dir>/launcher-settings.json` via `env.read_game_version(game_dir)` or `manifest.json["game_version"]`), never the `--target-version` override.
  - If installed version is empty/unknown, or `cache_dir is None`, or `read_only=True`, skip reading/writing the cache file and learn in-memory.
  - Plain JSON file at `<cache_dir>/script-doc-context-r{CONTEXT_RULES_VERSION}-{safe_version}.json` (no gzip, no cross-version pruning). `allowed` serializes as `{"<anchor>\t<ctx>": sorted_list}` and deserializes back to `dict[tuple[str, ScriptCtx], set[str]]`.
  - Atomic write via unique temp file (`f"{path.name}.{os.getpid()}.{uuid4().hex}.tmp"`) + `os.replace`. Any `OSError`, `ValueError`, or `KeyError` during cache load is treated as a cache miss and re-learned cleanly.
  - Expected cold-scan cost on full vanilla Stellaris (~5,000 `.txt` files) is ~1–3 seconds; warm scans reuse the JSON cache in <50 ms.

### 3.3 Clausewitz Tree Parser, `inline_script` Expansion & Traversal

- **Tree parser (`build_script_tree`):**
  - Reuses `_tokenize_clausewitz` from `stellaris_codex/formats/clausewitz.py` so comments, escaped quotes, `@[ ... ]` math, and comparison operators (`=`, `>=`, `<=`, `!=`, `?=`, `<`, `>`) stay consistent with the rest of Codex.
  - Iterative stack-based builder (no recursion limit issues) producing `ScriptNode(key: str | None, op: str | None, value: str | None, kids: list[ScriptNode] | None, line: int)`.
  - Statement-level recovery on unexpected closing braces or bare value tokens; wraps unexpected `(ValueError, RecursionError)` per file, increments `skipped_file_count`, and continues scanning remaining files.
- **Shared byte-source core (`_check_mod_files`):**
  - Both `check_mod_script_docs` (reading loose files from `mod_dir`) and `analyze_playset_script_docs` (reading active mod files via `read_layer_bytes` from `index/resolver.py`, supporting both loose folders and `.zip` archives) feed `(display_relpath, raw_bytes)` into the same internal checker.
  - `file` on every `ScriptDocFinding` is always the original-case POSIX relative path (`display_path`).
  - **Known names assembly:**
    - `check_mod_script_docs`: `ScriptDocs` + vanilla scripted definitions + `extra_mod_dirs` + **`mod_dir` itself**.
    - `analyze_playset_script_docs`: `ScriptDocs` + all `common/scripted_effects` and `common/scripted_triggers` keys from `world_index.winning_objects` (covering vanilla and every enabled mod without re-parsing).
- **`inline_script` expansion (`MAX_INLINE_DEPTH = 16`, `MAX_EXPANDED_NODES_PER_FILE = 50_000`, cycle-guarded):**
  - Recognizes `inline_script = <name>` and `inline_script = { script = <name> PARAM = val ... }`.
  - Normalizes `<name>` to lowercase POSIX path on **all** platforms (stripping quotes, leading `/`, optional `common/inline_scripts/` prefix, and optional `.txt` suffix).
  - Substitutes `$PARAM$` and `$PARAM|default$` placeholders (using the supplied argument or `default` if omitted), parses the expanded text, and re-stamps expanded nodes with the call-site line number.
  - Unresolved or dynamic (`$...$`) script names are skipped cleanly.
- **Context transitions during walk:**
  - Recursive file discovery under `events/**/*.txt` and `common/**/*.txt` (excluding `common/inline_scripts/**`), taking `<folder>` from the first path segment under `common/`.
  - Top-level file start:
    - `events/**/*.txt` → `("<events>", None)`
    - `common/scripted_effects/**/*.txt` → `("<common/scripted_effects>", "effect")` (top-level block keys are definitions, not judged; their children are walked in `"effect"` context)
    - `common/scripted_triggers/**/*.txt` → `("<common/scripted_triggers>", "trigger")` (top-level block keys are definitions, not judged; their children are walked in `"trigger"` context)
    - Other `common/<folder>/**/*.txt` → `("<common/<folder>>", None)`
  - Child transition (using `key_l = key.lower()`):
    1. `anchor == "switch"` → `("switch_case", ctx)` (switch keys themselves are case labels / `trigger`, not judged).
    2. `key_l == "limit"` or `key_l in {"and", "or", "not", "nor", "nand"}` → `(anchor, "trigger")`.
    3. `key_l in {"if", "else_if", "else", "while"}` or `is_scope(known, key)` → `(anchor, ctx)`.
    4. `ctx is not None` and `key_l == "custom_tooltip"` → `(anchor, ctx)` (transparent in both effect and trigger contexts).
    5. `ctx == "effect"` and `key_l == "hidden_effect"` → `(anchor, "effect")`.
    6. `key_l == "random_list"` and `ctx != "trigger"` → `("random_list", "effect")` (if `random_list` is used inside a trigger context and documented in both logs, it stays `"trigger"`).
    7. `key_l == "switch"` and `ctx is not None` → `("switch", ctx)`.
    8. If `ctx is not None` and `key_l in known.effects_lower and key_l in known.triggers_lower`: keep `(anchor, ctx)` for iterators (`effect_iters` / `trigger_iters`), else `(key_l, None)` (parameter block).
    9. `key_l in known.effect_iters` → `(anchor, "effect")`; `key_l in known.trigger_iters` → `(anchor, "trigger")`.
    10. `ctx == "trigger"` and `key_l in {"calc_true_if", "hidden_trigger"}` → `(anchor, "trigger")`.
    11. `ctx is not None` and `(key_l in known.effects_lower or key_l in known.triggers_lower)` → `(key_l, None)` (parameter block, not checked).
    12. Otherwise → `(key_l, anchors.get(key_l))`.
- **Scope detection (`is_scope`):** Contains `.`, `:`, or `[`; starts with `$` or `@`; lowercased (stripping trailing `?`) in `known.scopes` or `{"root", "this", "owner"}`; `from`×1..4 or `prev`×1..4; or numeric/percentage literal.
- **Finding classification (`judge`):**
  1. Skip non-plain keys (`$`, `[`, `@`), scopes, logic, flow, iterators, universal settings (`limit`, `inline_script`, `count`), exact-case known right-kind names, and `context.allowed[(anchor, ctx)]` (lowercased lookup).
  2. If in opposite kind (exact-case or lowercased) → `wrong_kind` (`uncertain=False`).
  3. If `key_l` is in right-kind lowercased set → `capitalisation` (`uncertain=True`).
  4. If `key_l` is in `context.seen` → `unsure` (`uncertain=True`).
  5. Otherwise provisionally `unknown` (`uncertain=False`); per-mod post-pass upgrades a name to `elsewhere` (`uncertain=True`) when **every** occurrence of that name in the **single mod being checked** is call-shaped (`= yes`/`no`, an empty block `= {}`, or a block whose children are all plain scalar `key = value` assignments).
  6. **BOM check:** If raw file bytes start with UTF-8 BOM (`b"\xef\xbb\xbf"`), emit `ScriptDocFinding(file=display_relpath, line=1, name=display_relpath, kind="bom", ctx="effect", uncertain=False)`.

---

## 4. Codex Backend State & REST API

- **`stellaris_codex/api/state.py`:**
  - Add `script_doc_report: ScriptDocReport | None = None` and `_script_doc_epoch: int = 0` on `CodexState`.
  - Clear `script_doc_report = None` and increment `_script_doc_epoch += 1` inside `resolve_active()`.
- **`stellaris_codex/api/routers/validate.py`:**
  - `GET /api/validate/script-docs`: Always returns the full `ScriptDocReport` shape. Recomputes `docs_available`, `docs_stale`, `docs_source`, and `vanilla_available` live from disk so launching Stellaris clears missing/stale banners without requiring a rescan.
  - `POST /api/validate/script-docs/scan`: Snapshots `world_index`, `playset_slug`, `paths`, `cache_dir`, `read_only`, `display_game_version`, `installed_game_version`, and `_script_doc_epoch` under `state._lock`. Runs `analyze_playset_script_docs(...)` **outside `state._lock`**. If `game_dir` or `docs` is unavailable, returns a full `ScriptDocReport` with `scanned=False` and `vanilla_available=False` / `docs_available=False` (HTTP 200). Caches the result only if `_script_doc_epoch` still matches; otherwise returns the computed report without caching.
  - Findings are capped at 500 (`truncated = total_findings > 500`) and sorted by `(uncertain, KIND_ORDER[kind], mod_name.lower(), file.lower(), line, name.lower())`.

---

## 5. Web UI (`web/`)

- **`web/src/api/types.ts` & `client.ts`:** Add `ScriptDocFindingDto`, `ScriptDocReportDto`, `fetchScriptDocs()`, and `scanScriptDocs()`.
- **`web/src/components/validate/ScriptDocPanel.tsx`:** Rendered in a new **Script Docs** sub-tab inside `ValidateView.tsx`, mirroring `ScriptImpactPanel`'s active-playset-slug reset and request-sequence async guards:
  - **Scope disclaimer banner (always visible):** *"Checks effect and trigger names only — does not check scopes, values, or changed behaviour."*
  - **Environment alerts:**
    - If `!vanilla_available`: callout stating the Stellaris game directory is not configured or unreadable.
    - If `!docs_available`: callout instructing the user to launch Stellaris once so it generates `logs/script_documentation/`.
    - If `docs_stale`: amber warning banner stating `logs/script_documentation/` is older than the installed Stellaris executable and should be refreshed by launching the game once.
  - **Controls & Summary:** Primary **Scan Script Docs** button, summary KPI pills (`Unknown`, `Wrong Kind`, `BOM`, `Uncertain`), mod filter, kind filter, **Show Uncertain** checkbox (defaults to **unchecked/off** so certain errors stand out first), and search input.
  - **Findings table:** Displays `mod_name`, `file:line`, `name`, `ctx` (`effect`/`trigger`), `kind` badge, and `Uncertain` badge when `uncertain` is true.

---

## 6. Verification & Documentation Deliverables

- **`tests/test_script_docs.py`:**
  - Parses `effects.log`, `triggers.log`, `scopes.log` (multi-line entries, colons in names).
  - Ignores `modifiers.log` even when present.
  - Returns `None` when `effects.log` or `triggers.log` is missing.
  - Detects `is_stale` when `effects.log` is older vs. newer than the game executable (and `launcher-settings.json` fallback).
  - Loads from a snapshot `.zip` with `script_documentation/*.log` layout.
- **`tests/test_script_check.py`:**
  - **Vanilla self-scan invariant:** Scanning the vanilla fixture with the context learned from it produces **zero certain findings**.
  - **AST import isolation:** Verifies neither `script_docs.py` nor `script_check.py` imports `stellaris_codex.api` or `fastapi`.
  - **Tree parser corpus test:** Runs `build_script_tree` over `tests/fixtures/tricky_buildings.txt` without crashing and handles comparison operators (`>=`, `<=`, `!=`, `?=`, `<`, `>`).
  - Two-pass vanilla learning respects `MIN_CHILDREN = 8`, `85%` threshold, global per-name tallying, seeded anchors, and vanilla plain-setting `allowed` skips.
  - Checked mod's own `common/scripted_effects` / `common/scripted_triggers` definitions and calls produce zero findings.
  - `random_list` listed in both logs stays in trigger context inside triggers; `custom_tooltip` is checked in both effect and trigger contexts.
  - Detects `unknown`, `wrong_kind`, `capitalisation` (`uncertain=True`), `unsure` (`uncertain=True`), `elsewhere` (`uncertain=True`, per-mod scope, empty-block & plain-scalar calls), and `bom`.
  - Expands `inline_script` (scalar, parameterized, `$PARAM|default$`), normalizes lowercase on all platforms, guards cycles (`MAX_INLINE_DEPTH`), and attributes findings to the call-site line.
  - Standalone `check_mod_script_docs(...)` works with both loose `game_dir`+`user_dir` and `snapshot_zip`, respects `extra_mod_dirs`, and raises `ValueError` / `FileNotFoundError` as specified.
  - Active playset scan handles `.zip` mod archives via `read_layer_bytes` (preserving BOMs and original-case `display_path`), caches/reloads plain JSON keyed on installed version, recovers from corrupt cache files, and skips cache writes when `CodexState(read_only=True)`.
- **`tests/test_api.py`:** Covers `GET /api/validate/script-docs` (full not-scanned shape + live `docs_stale`/`docs_available` refresh), `POST /api/validate/script-docs/scan`, missing `game_dir`/`user_dir` graceful `scanned=False` response, epoch invalidation, and updated route count.
- **Frontend (`web/src/__tests__/ScriptDocPanel.test.tsx`):** Covers disclaimer banner, missing-vanilla / missing-docs / stale-docs alerts, **Scan Script Docs** button, **Show Uncertain** default-off toggle, and finding rendering.
- **Documentation & Notices (same PR):**
  - `CHANGELOG.md`: Add entry under `## [Unreleased]`.
  - `README.md`: Document **Script Docs** under Validate, update the Validate persistence note (line 54) to mention the versioned script-doc context cache in `.stellariscodex_cache/`, and list `script_docs.py` / `script_check.py` in the architecture tree.
  - `ARCHITECTURE.md`: Update the `validate/` module summary.
  - `NOTICE.md` & `THIRD_PARTY_NOTICES.md`: Credit DrukhalManager (MIT License) for the adapted `script_docs.rs` and `script_check.rs` algorithms.
- **CI checks:** `ruff check stellaris_codex tests`, `pytest`, `npm run lint --prefix web`, `npm test --prefix web`, `npm run build --prefix web` (with rebuilt `stellaris_codex/static/`).
