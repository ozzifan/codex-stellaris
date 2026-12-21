# Phase 1 Plan: Error Log Bare-Path Matching & Probed Folder Rules

**Date:** 2026-12-21
**Spec:** `docs/specs/2026-12-21-log-paths-stale-patches-folder-rules-design.md` (§1 guardrails, §3, §5, §6)
**Scope:** Backend only. Add the bare-path fallback for `error.log` attribution and correct two folder rules. No `PatchEntry`, API, or UI changes (those are Phases 2–4). All four phases ship in one PR; README updates for the corrected FIOS/LIOS list land in Phase 4.

---

## Files Modified

1. `stellaris_codex/validate/baseline.py`
2. `stellaris_codex/validate/__init__.py`
3. `stellaris_codex/index/rules.py`
4. `tests/test_validate.py`
5. `tests/test_resolver.py`
6. `CHANGELOG.md`

**Guardrails (verify before committing):**
- `_ERROR_LOG_FILE_RE` pattern string, flags, groups and `match.end()` behaviour are byte-for-byte unchanged.
- `_is_benign_error_log_line` is unchanged.
- `lookup_folder_rule(relpath: str, compat_version: str | None = None) -> tuple[str, RuleSpec]` is unchanged.
- `patch/materializer.py` is not touched in this phase.
- The PR description must list every folder whose rule changed (`common/event_chains` FIOS → LIOS, `common/start_screen_messages` FIOS → DUPL), for library callers of `lookup_folder_rule`.

---

## Task 1: Bare-path fallback (`stellaris_codex/validate/baseline.py`)

1. Directly below `_ERROR_LOG_FILE_RE`, add:

   ```python
   _BARE_ROOTS = (
       "common|events|interface|localisation|localization|gfx|map|prescripted_countries"
       "|flags|music|sound|fonts|missions|situation_log"
   )
   _BARE_EXTS = "txt|yml|gui|gfx|asset|dds|png|tga|mesh|anim|shader|csv|wav|ogg|fnt"
   _BARE_SEG = r'[^\s"<>|,;/]+'
   _ERROR_LOG_BARE_PATH_RE = re.compile(
       rf"(?<![\w/])((?:{_BARE_ROOTS})/(?:{_BARE_SEG}/)*{_BARE_SEG}(?: {_BARE_SEG})*?\.(?:{_BARE_EXTS}))(?!\w)",
       re.IGNORECASE,
   )
   ```

2. Add the public helper (placed after `_norm_relpath`):

   ```python
   def extract_error_log_path(line: str) -> str | None:
       """Return the normalized game-relative path an error.log line names, or None.

       Tries the `file:` marker first (`_ERROR_LOG_FILE_RE`, groups 1/2), then a bare
       game path such as `at common/scripted_effects/x.txt:10`.
       """
       match = _ERROR_LOG_FILE_RE.search(line)
       if match:
           raw = match.group(1) or match.group(2) or ""
       else:
           bare = _ERROR_LOG_BARE_PATH_RE.search(line)
           raw = bare.group(1) if bare else ""
       norm = _norm_relpath(raw.strip())
       return norm or None
   ```

3. In `parse_error_log_cached`, replace the `_ERROR_LOG_FILE_RE.search(line)` / group extraction / `_norm_relpath` block with:

   ```python
   norm_path = extract_error_log_path(line)
   if not norm_path:
       continue
   relpath_counts[norm_path] = relpath_counts.get(norm_path, 0) + 1
   ```

   Benign filtering (`_is_benign_error_log_line`) stays first and unchanged. `ErrorLogCache` is in-memory only, so no cache-format change is needed.

---

## Task 2: Re-export (`stellaris_codex/validate/__init__.py`)

- Import `extract_error_log_path` from `stellaris_codex.validate.baseline` and add it to `__all__` (alphabetical order).

---

## Task 3: Folder rules (`stellaris_codex/index/rules.py`)

1. Remove `"common/event_chains"` and `"common/start_screen_messages"` from `_FIOS_FOLDERS`.
2. Add `"common/event_chains"` to `_LIOS_COMMON_FOLDERS` (keep alphabetical order, between `common/ethics` and `common/event_targets`) with an inline evidence comment:

   ```python
   "common/event_chains",  # Probed 4.6.2 (9281): "already exists, using the one at ... zz_" -> LIOS; not version-gated
   ```

3. Add `"common/start_screen_messages"` to `_DUPL_FOLDERS` with an inline evidence comment:

   ```python
   "common/start_screen_messages",  # Probed 4.6.2 (9281): both `part` blocks load, no identity -> DUPL; not version-gated
   ```

   And beside `"common/scripted_loc"` in `_FIOS_FOLDERS`:

   ```python
   "common/scripted_loc",  # Probed 4.6.2 (9281): only the 00_ copy was validated -> FIOS confirmed
   ```
4. `common/scripted_loc`, `common/ship_behaviors`, `common/ambient_objects`, `common/governments/authorities`, `common/random_names` keep their current rules.
5. Leave `lookup_folder_rule` and `_SORTED_PREFIXES` logic unchanged (the sorted prefix tuple is rebuilt from `_BASE_RULES` automatically).

---

## Task 4: Tests

### `tests/test_validate.py`

Add, near the existing `parse_error_log_cached` test (~line 399):

1. `test_error_log_file_re_is_unchanged`:
   - `assert _ERROR_LOG_FILE_RE.pattern == r'\bfile:\s*(?:"([^"]+)"|([^\s,;]+))'`
   - `assert _ERROR_LOG_FILE_RE.flags & re.IGNORECASE`
   - For `'x file: "common/a b.txt" line: 3'`: group 1 is `common/a b.txt`, `m.end() == line.index('"', line.index('"') + 1) + 1`, and `line[m.end():] == " line: 3"`.
   - For `"x file: common/a.txt line: 3"`: group 2 is `common/a.txt` and `line[m.end():] == " line: 3"`.
2. `test_extract_error_log_path_cases` (parametrized):

   | Line | Expected |
   |---|---|
   | `[t][x.cpp:1]: Bad thing file: "common/buildings/My File.txt" line: 4` | `common/buildings/my file.txt` |
   | `[t][x.cpp:1]: Bad thing  file: events/foo.txt line: 4` | `events/foo.txt` |
   | `[t][e.cpp:9]: Invalid scripted effect: foo at common/scripted_effects/00_fx.txt:10` | `common/scripted_effects/00_fx.txt` |
   | `[t][e.cpp:9]: bad entry in Common/Scripted_Effects/My Effects.TXT line 3` | `common/scripted_effects/my effects.txt` |
   | `[t][e.cpp:9]: problem in missions/00_m.txt` | `missions/00_m.txt` |
   | `[t][e.cpp:9]: problem in situation_log/categories/00_c.txt` | `situation_log/categories/00_c.txt` |
   | `[t][e.cpp:9]: first common/a/x.txt then events/y.txt` | `common/a/x.txt` (leftmost) |
   | `[t][e.cpp:9]: in folder common/scripted_effects/ while loading events/e.txt` | `events/e.txt` (no gluing) |
   | `[t][e.cpp:9]: ui_common/foo.txt broke` | `None` |
   | `[t][e.cpp:9]: D:/Mods/thing/common/foo.txt broke` | `None` |
   | `[t][e.cpp:9]: nothing here` | `None` |
   | `[t][e.cpp:9]: at common/a/x.txt:3 in file: events/y.txt` | `events/y.txt` (`file:` wins) |
   | `[t][e.cpp:9]: bad (common/scripted_effects/x.txt), see` | `common/scripted_effects/x.txt` |
   | `[t][e.cpp:9]: common/x.txtfoo` | `None` |

3. `test_bare_path_error_line_attributed_to_mod`: build a small world index (vanilla + one mod layer defining `common/scripted_effects/00_fx.txt`) the same way the existing baseline error-log test does, write an `error.log` with only the bare-path line `Invalid scripted effect: foo at common/scripted_effects/00_fx.txt:10`, run `audit_baseline(..., include_error_log=True)`, and assert one `engine_log_errors` finding with the mod's `registry_id` and `common/scripted_effects/00_fx.txt` in its detail.
4. Benign filter runs before the bare fallback: in the `parse_error_log_cached` test, add the line `[12:00:00][game_singleobjectdatabase.h:170]: Object with key: x already exists, using the one at common/buildings/00_b.txt` and assert `common/buildings/00_b.txt` is absent from the counts.

### `tests/test_resolver.py`

Add `test_probed_folder_rules`:

```python
assert lookup_folder_rule("common/event_chains/00_chains.txt", "4.6")[1].rule == "LIOS"
assert lookup_folder_rule("common/event_chains/00_chains.txt", "4.5")[1].rule == "LIOS"
assert lookup_folder_rule("common/start_screen_messages/00_ssm.txt", "4.6")[1].rule == "DUPL"
assert lookup_folder_rule("common/scripted_loc/00_loc.txt", "4.6")[1].rule == "FIOS"
assert lookup_folder_rule("common/ship_behaviors/00_b.txt", "4.6")[1].rule == "FIOS"
assert lookup_folder_rule("common/governments/authorities/00_auth.txt", "4.6")[1].rule == "FIOS"
cat, _ = lookup_folder_rule("common/event_chains/sub/00_chains.txt", "4.6")
assert cat == "common/event_chains"
```

Resolver-level checks (file-name order must differ from layer order so LIOS is distinguishable from "highest layer wins"):
- One mod layer defining `codex_chain = { }` in both `common/event_chains/00_a.txt` and `common/event_chains/zz_b.txt` → `winning_objects[("common/event_chains", "codex_chain")].relpath` ends with `zz_b.txt`.
- Vanilla (layer 0) `common/event_chains/zz_x.txt` defining `codex_chain2 = { a = 1 }` versus mod (layer 1) `common/event_chains/!00_codex_x.txt` defining `codex_chain2 = { a = 2 }` → the conflict's `rule == "LIOS"`, `winner_layer == 0`, and `scope == "vanilla_wins"` (a FIOS-named patch file now loses).
- Two mod layers each defining a `part = { localization = "X" }` block in `common/start_screen_messages/` → any resulting conflict has `rule == "DUPL"` (no LIOS/FIOS winner is reported).

Fix any existing assertion that pinned `common/event_chains` or `common/start_screen_messages` to FIOS.

---

## Task 5: `CHANGELOG.md`

Under `## [Unreleased]` → `### Fixed`, add:

- **`error.log` lines without `file:` (`validate/baseline.py`):** Baseline Health Audit now also credits errors that name a game file directly (for example `Invalid scripted effect: foo at common/scripted_effects/x.txt:10`), via a new public `extract_error_log_path` helper. `_ERROR_LOG_FILE_RE` is unchanged.
- **Folder rules corrected from an in-game probe (`index/rules.py`):** `common/event_chains` now uses LIOS (last file wins) and `common/start_screen_messages` is treated as duplicates-allowed (`part` blocks have no identity), as observed on Stellaris 4.6.2. Accepted `common/event_chains` conflicts whose winner flips will reappear as unreviewed. Object-tier patch entries can no longer be created for `common/start_screen_messages` (HTTP 400; use a full-file override).

Note for Phase 4: `README.md`'s FIOS folder list (`events/`, `common/component_templates/`, `common/scripted_variables/`, `common/solar_system_initializers/`, `common/traits/`) names neither changed folder, so it needs no edit.

---

## Verification

```bash
ruff check stellaris_codex tests
pytest tests/test_validate.py tests/test_resolver.py -v
pytest -q
```

Live check: the owner's current `error.log` (Stellaris 4.6.2) contains no lines that name a game path without `file:`, so no real sample is available; the synthetic cases above stand. Run `codex-stellaris --validate --user-dir <copy of the user folder> --data-root <empty folder>` once as a smoke test that the audit still completes.

Commit on `feat/log-paths-stale-patches-folder-rules`.
