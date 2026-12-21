# Phase 1 Plan: Script Documentation Loader, Vanilla Learner & Standalone Checker

**Date:** 2026-12-21
**Spec:** `docs/specs/2026-12-21-script-doc-check-design.md`
**Scope:** Pure Python library modules (`script_docs.py`, `script_check.py`, `validate/__init__.py`) and comprehensive unit tests (`test_script_docs.py`, `test_script_check.py`) with zero FastAPI/`api` imports. All three phases ship together in one PR; `NOTICE.md`, `THIRD_PARTY_NOTICES.md`, `CHANGELOG.md`, `README.md`, and `ARCHITECTURE.md` updates land in Phase 3 of the same PR.

---

## Files Created / Modified

1. **Create** `stellaris_codex/validate/script_docs.py`
2. **Create** `stellaris_codex/validate/script_check.py`
3. **Modify** `stellaris_codex/validate/__init__.py` (re-export standalone script-doc types and entry points)
4. **Create** `tests/test_script_docs.py`
5. **Create** `tests/test_script_check.py`

*(Guardrails: `validate/baseline.py`, `patch/materializer.py`, and `index/rules.py` are not modified.)*

---

## Task 1: `stellaris_codex/validate/script_docs.py`

Credit DrukhalManager (`core/src/paradox/script_docs.rs`, MIT License) in the module docstring.

1. **Dataclasses:**
   - `ScriptDocEntry(name: str, text: str)` (frozen)
   - `ScriptDocs(effects: dict[str, ScriptDocEntry], triggers: dict[str, ScriptDocEntry], scopes: frozenset[str], source_label: str, effects_mtime: float | None, game_binary_mtime: float | None, is_stale: bool)` (frozen)
2. **Header & entry parser (`_parse_doc_entries(text: str) -> dict[str, ScriptDocEntry]`):**
   - Match entry start lines `<name> - <description>` where `<name>` matches `^[A-Za-z_][A-Za-z0-9_:]*$`.
   - Attach subsequent non-header lines to the active entry, trimming trailing blank lines on flush. First entry wins on duplicate names.
   - Ignore `modifiers.log` completely (never read or parse it).
3. **Game binary mtime helper (`_game_binary_mtime(game_dir: Path | None) -> float | None`):**
   - Check candidates in order: `stellaris.exe`, `stellaris`, `Stellaris.app/Contents/MacOS/stellaris`, then `launcher-settings.json` fallback. Return `st.st_mtime` of the first existing file (catching `OSError`), or `None`.
4. **Loader (`load_script_docs(user_dir=None, *, docs_dir=None, snapshot_zip=None, game_dir=None) -> ScriptDocs | None`):**
   - Decode all `.log` files with `utf-8-sig`, `errors="replace"`.
   - Resolution order:
     1. `docs_dir`: read `effects.log`, `triggers.log`, optional `scopes.log`; compute `effects_mtime` and `is_stale = (effects_mtime < game_binary_mtime)` when both mtimes exist.
     2. `snapshot_zip`: open `zipfile.ZipFile` (catching `OSError`, `zipfile.BadZipFile`, `RuntimeError` -> return `None`), locate `script_documentation/effects.log`, `script_documentation/triggers.log`, optional `script_documentation/scopes.log` (case-insensitive member fallback); `effects_mtime = None`, `game_binary_mtime = None`, `is_stale = False`.
     3. `user_dir`: use `user_dir / "logs" / "script_documentation"` with the same disk-reading and staleness logic as `docs_dir`.
   - Return `None` if either `effects.log` or `triggers.log` is missing, raises `(OSError, zipfile.BadZipFile, RuntimeError)` on read, or parses to **zero entries**.
   - `scopes` is `frozenset(k.lower() for k in _parse_doc_entries(scopes_text))` (empty frozenset if `scopes.log` is absent or unreadable).

---

## Task 2: `stellaris_codex/validate/script_check.py`

Credit DrukhalManager (`core/src/merge/script_check.rs`, MIT License) in the module docstring.

1. **Public Types & Constants:**
   - `ScriptCtx = Literal["effect", "trigger"]`
   - `ScriptProblem = Literal["unknown", "wrong_kind", "capitalisation", "unsure", "elsewhere", "bom"]`
   - `KIND_ORDER: dict[ScriptProblem, int] = {"unknown": 0, "wrong_kind": 1, "bom": 2, "capitalisation": 3, "unsure": 4, "elsewhere": 5}`
   - `CONTEXT_RULES_VERSION = 1`, `MIN_CHILDREN = 8`, `MATCH_PERCENT = 85`, `MAX_INLINE_DEPTH = 16`, `MAX_EXPANDED_NODES_PER_FILE = 50_000`, `MAX_REPORT_FINDINGS = 500`.
   - `_SEEDED_ANCHORS`: `{"trigger": "trigger", "potential": "trigger", "allow": "trigger", "possible": "trigger", "immediate": "effect", "option": "effect", "effect": "effect"}`.
   - Dataclasses: `ScriptNode(key, op, value, kids, line)`, `ScriptDocFinding(file, line, name, kind, ctx, uncertain, mod_name="", registry_id="")`, `KnownNames`, `LearnedVanillaContext` (including `vanilla_scripted_effects: set[str]` and `vanilla_scripted_triggers: set[str]` so warm cache hits retain vanilla scripted definitions), `ScriptDocReport`.
2. **Iterative Clausewitz Tree Parser (`build_script_tree(text: str) -> list[ScriptNode]`):**
   - Calls `_tokenize_clausewitz(text)` from `stellaris_codex.formats.clausewitz`.
   - Uses an explicit Python list stack (zero recursion depth risk) to parse:
     - `KEY OP { ... }` → `ScriptNode(key=KEY, op=OP, value=None, kids=[...], line=KEY.line)`
     - `KEY OP VALUE` → `ScriptNode(key=KEY, op=OP, value=VALUE, kids=None, line=KEY.line)`
     - Bare `VALUE` or bare `{ ... }` inside lists → `ScriptNode(key=None, op=None, value=..., kids=..., line=...)`
     - Handles `=`, `>=`, `<=`, `!=`, `?=`, `<`, `>` cleanly, plus statement-level recovery on stray `}` or unexpected tokens.
3. **`inline_script` Normalization & Expansion:**
   - `_normalize_inline_script_name(raw: str) -> str`: strip quotes/whitespace, `\` -> `/`, strip leading `/`, strip optional `common/inline_scripts/` prefix (case-insensitive), strip optional `.txt` suffix (case-insensitive), lowercase on all platforms.
   - `_substitute_params(template: str, params: dict[str, str]) -> str`: regex-replace `$NAME$` and `$NAME|default$` tokens using `params.get(name, default)`.
   - `_expand_inline_scripts(nodes, inline_scripts, *, depth=0, seen_stack=frozenset(), node_budget: list[int] | None = None)`:
     - Never uses a mutable default argument: if `node_budget is None`, allocates a fresh `[MAX_EXPANDED_NODES_PER_FILE]` per top-level call (and callers pass a fresh `[MAX_EXPANDED_NODES_PER_FILE]` per file).
     - Recognizes `inline_script = <scalar>` and `inline_script = { script = <scalar> PARAM = val ... }`.
     - Skips dynamic (`$` in name) or unresolved script names cleanly.
     - Re-stamps expanded nodes with the call-site line number and enforces `MAX_INLINE_DEPTH`, cycle guard (`seen_stack`), and per-file `node_budget`.
4. **File Sources & Vanilla Learning (`learn_vanilla_context`, `ensure_vanilla_context`):**
   - Helper `_iter_dir_txt_files(root: Path)` (`rglob("*.txt")`, catching `OSError` per file) and `_iter_zip_game_txt_files(zip_path: Path)` (under `game/`, catching `(OSError, zipfile.BadZipFile, RuntimeError)` per member). All script files decoded with `utf-8-sig`, `errors="replace"`.
   - Helper `_resolve_installed_version(game_dir, snapshot_zip, version) -> str`: uses explicit non-empty `version`, else `read_game_version(game_dir)` (`.raw_version` or `.version`), else `manifest.json["game_version"]` from `snapshot_zip`, else `""`.
   - `_file_start(relpath_lower: str) -> tuple[str, ScriptCtx | None] | None`:
     - `events/*.txt` or `events/**/*.txt` → `("<events>", None)`
     - `common/inline_scripts/**` → `None`
     - `common/scripted_effects/**/*.txt` → `("<common/scripted_effects>", "effect")`
     - `common/scripted_triggers/**/*.txt` → `("<common/scripted_triggers>", "trigger")`
     - `common/<folder>/**/*.txt` → `(f"<common/{folder}>", None)`
     - anything else → `None`
   - `_build_known_names(docs, extra_effects, extra_triggers) -> KnownNames`: builds exact-case and lowercased sets, plus `effect_iters` (`every_`, `random_`, `ordered_`) and `trigger_iters` (`any_`, `count_`).
   - Two-pass `learn_vanilla_context`:
     - Collects vanilla `inline_scripts`, `vanilla_scripted_effects`, and `vanilla_scripted_triggers` (stored on `LearnedVanillaContext` and persisted in the cache JSON so cold and warm runs produce identical results).
     - Starts with `_SEEDED_ANCHORS`.
     - Expands vanilla `inline_script` calls before walking (with a fresh per-file budget).
     - Pass 1 tallies `(effect, trigger, both, other)` per lowercased anchor across all vanilla files (excluding flow, logic, iterators, and known effect/trigger names). Applies `total >= 8` and `>= 85%` rule.
     - Pass 2 re-walks with Pass 1 anchors to discover nested anchors and populate `allowed[(anchor_l, ctx)]`. If new anchors are discovered, runs one final `allowed` pass.
     - Collects `seen` (all lowercased plain keys inside top-level vanilla blocks + all `allowed` keys).
   - Plain JSON cache in `ensure_vanilla_context`:
     - Skips cache when `cache_dir is None`, `read_only=True`, or installed version is empty.
     - Path: `cache_dir / f"script-doc-context-r{CONTEXT_RULES_VERSION}-{safe_version}.json"`.
     - Load catches `(OSError, ValueError, KeyError, TypeError, AttributeError)` and treats any error as a cache miss.
     - Save creates `cache_dir.mkdir(parents=True, exist_ok=True)`, writes to `f"{path.name}.{os.getpid()}.{uuid4().hex}.tmp"`, and `os.replace`s inside `try/except OSError` (unlinking the temp file on failure and returning the in-memory context without failing the scan).
5. **Context Walk, Classification & Shared Byte-Source Core (`_check_mod_files`):**
   - Implements the exact 12-step child transition table from spec §3.3 (including `custom_tooltip` transparent in both contexts, `random_list` scoped to `ctx != "trigger"`, dual-log resolution before iterators, `switch` -> `switch_case`).
   - Top-level keys in `common/scripted_effects` and `common/scripted_triggers` are treated as definitions (not judged); their children are walked in `"effect"` / `"trigger"` context.
   - `judge` skips non-plain (`$`, `[`, `@`), scopes, logic, flow, iterators, `SETTINGS` (`limit`, `inline_script`, `count`), exact-case right-kind names, and `context.allowed[(anchor_l, ctx)]`. Classifies `wrong_kind` (`uncertain=False`), `capitalisation` (`uncertain=True`), `unsure` (`uncertain=True`), and provisional `unknown` (`uncertain=False`).
   - Per-mod post-pass upgrades provisional `unknown` names to `elsewhere` (`uncertain=True`) when **every** occurrence of that lowercased name in the single mod is call-shaped (`= yes`/`no`, empty block `= {}`, or block of all plain scalar `key = value` kids).
   - Emits `bom` (`line=1`, `name=display_relpath`, `ctx="effect"`, `uncertain=False`) when `raw_bytes.startswith(b"\xef\xbb\xbf")`, then decodes with `utf-8-sig`, `errors="replace"`.
   - Allocates a fresh `[MAX_EXPANDED_NODES_PER_FILE]` budget per file and catches `(OSError, zipfile.BadZipFile, RuntimeError, ValueError, RecursionError)` per file, incrementing `skipped_file_count`.
6. **Public Entry Points:**
   - `check_mod_script_docs(mod_dir, *, game_dir=None, user_dir=None, docs_dir=None, snapshot_zip=None, extra_mod_dirs=(), cache_dir=None, version=None, read_only=False, context=None, docs=None) -> list[ScriptDocFinding]`
     - Validates inputs (`ValueError` / `FileNotFoundError` per spec §3.2). Missing entries in `extra_mod_dirs` are skipped cleanly (non-fatal).
     - Builds `KnownNames` from `ScriptDocs` + `context.vanilla_scripted_effects`/`triggers` + `extra_mod_dirs` + `mod_dir` itself.
     - Overlays `inline_scripts` from `context.inline_scripts` + `extra_mod_dirs` + `mod_dir`.
     - Delegates to `_check_mod_files(...)` and returns findings sorted by `(uncertain, KIND_ORDER[kind], mod_name.lower(), file.lower(), line, name.lower())`.
   - `analyze_playset_script_docs(world_index, *, playset_slug, game_dir, user_dir, cache_dir, read_only, display_game_version, installed_game_version) -> ScriptDocReport`
     - Always forwards `game_dir` to `load_script_docs(user_dir=user_dir, game_dir=game_dir)` and sets `docs_stale = docs.is_stale` on the report.
     - When `installed_game_version is None`, falls back to `_resolve_installed_version(game_dir, None, None)`.
     - Handles missing `game_dir` (`vanilla_available=False`) or missing `docs` (`docs_available=False`) by returning a full `ScriptDocReport` with `scanned=False`.
     - Harvests vanilla + enabled-mod scripted effects/triggers directly from `world_index.winning_objects` (`common/scripted_effects`, `common/scripted_triggers`).
     - Filters `world_index.active_files` with `_file_start(relpath)` **before** calling `read_layer_bytes`, wrapping each `read_layer_bytes` in `try/except (OSError, zipfile.BadZipFile, RuntimeError)` to increment `skipped_file_count` and continue.
     - Overlays enabled-mod `common/inline_scripts/**` via `read_layer_bytes` (with the same read-error guard).
     - Runs `_check_mod_files(...)` per active mod (`layer_index > 0`) using `FileEntry.display_path`.
     - Computes `summary` over all findings before truncating `findings` to 500 (`truncated = total_findings > 500`).

---

## Task 3: `stellaris_codex/validate/__init__.py`

Re-export `ScriptDocEntry`, `ScriptDocs`, `load_script_docs`, `ScriptDocFinding`, `ScriptDocReport`, `LearnedVanillaContext`, `KnownNames`, `learn_vanilla_context`, `ensure_vanilla_context`, `check_mod_script_docs`, and `analyze_playset_script_docs`.

---

## Task 4: Unit Tests (`tests/test_script_docs.py` & `tests/test_script_check.py`)

1. **`tests/test_script_docs.py`:**
   - Parse `effects.log`, `triggers.log`, `scopes.log` (multi-line descriptions, colons in names).
   - Ignore `modifiers.log` even when present.
   - Return `None` when `effects.log` or `triggers.log` is missing, unreadable, or 0-byte / zero-entry.
   - `is_stale` true when `effects.log` mtime < `stellaris.exe` (or `launcher-settings.json` fallback), false when newer.
   - Load from a snapshot `.zip` with `script_documentation/*.log`.
2. **`tests/test_script_check.py`:**
   - **AST import isolation test:** Parse `script_docs.py` and `script_check.py` with `ast.parse` and assert neither imports `stellaris_codex.api` or `fastapi`.
   - **Tree parser corpus & operator test:** Parse `tests/fixtures/clausewitz/tricky_buildings.txt` (asserting non-empty expected top-level keys) and assert concrete `op` / `value` / `key` nodes for `count >= 2`, `weight <= 0.5`, `owner? = { ... }`, `a != b`, plus statement-level recovery on stray `}`.
   - **Vanilla learning & self-scan invariant (with negative control):** Synthetic vanilla fixture with ≥8 children / ≥85% learned block, 7-child non-learned block, <85% non-learned block, and vanilla plain settings; assert scanning vanilla produces **0 certain findings**, and mutating one effect name produces **1 certain `unknown` finding**.
   - **Checked mod's own scripted definitions & calls (with negative control):** Mod defining `my_fx` in `common/scripted_effects/` and calling `my_fx = yes` in `events/` produces 0 findings; renaming the call to `my_fx_typo` produces 1 finding.
   - **Dual-log `random_list` & bidirectional `custom_tooltip`:** Fixture with `random_list` in both logs stays trigger-context inside triggers; `custom_tooltip` checks body in both effect and trigger contexts.
   - **All 6 problem kinds & cp1252 tolerance:** `unknown` (`uncertain=False`), `wrong_kind` (`uncertain=False`), `bom` (`uncertain=False`), `capitalisation` (`uncertain=True`), `unsure` (`uncertain=True`), `elsewhere` (`uncertain=True`, including `= {}` and `{ who = root }` call shapes, scoped per mod), plus a cp1252-commented event file that still reports its unknown effect.
   - **`inline_script` expansion & per-file budget:** Scalar, block form `inline_script = { script = ... PARAM = val }`, `$PARAM|default$`, lowercase normalization, cycle/depth guard, call-site line attribution, and a test where file A exhausts the node budget while file B's inline script still expands.
   - **Standalone `check_mod_script_docs`:** Works with loose `game_dir`+`user_dir` and with `snapshot_zip` (`manifest.json`), respects `extra_mod_dirs` (skipping missing ones), cold == warm findings for a mod calling a vanilla scripted effect, and raises `ValueError`/`FileNotFoundError` for missing inputs.
   - **Playset scan & cache:** `.zip` mod layer via `read_layer_bytes` (BOM preserved, original-case `display_path`), deleted `.zip` after `resolve_world_index` yields `scanned=True` with `skipped_file_count == 1`, report-level `docs_stale=True` when `effects.log` is older than `stellaris.exe`, 500-finding cap with pre-cap `summary`, non-existent `cache_dir` auto-creation, wrong-shape/corrupt cache recovery, and `read_only=True` skips cache writes.

---

## Verification Commands

```bash
ruff check stellaris_codex tests
pytest tests/test_script_docs.py tests/test_script_check.py -v
pytest -q
```
