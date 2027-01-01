# Game Update Report — Phase 2: Bundled 4.6 Knowledge Pack, Packaging & Migration Rules Scanner

**Date:** 2027-01-02  
**Base Commit:** `c9cd2c0` (`feat/game-update-report`)  
**Spec:** `docs/specs/2027-01-01-game-update-report-design.md` (§3.3)  
**Scope:** Bundled rule pack, packaging & `.gitignore` updates, pure-Python `migration_rules.py` engine, and unit tests (no FastAPI routes, no UI).

---

## Goal

Bundle the curated 83-rule `stellaris_codex/knowledge/4.6.json` pack (with packaging and `.gitignore` updates) and implement the standalone `stellaris_codex/validate/migration_rules.py` scanner reusing `build_winner_lookup`, `classify_hit_winner`, `group_category_for_relpath`, and `round_robin_cap` from `stellaris_codex/validate/vanilla_diff.py`.

---

## Files to Create / Modify

1. **`stellaris_codex/knowledge/4.6.json`** (create)
   - Copy the 83 curated 4.x rules verbatim from the local compatibility knowledge base (`E:\Modding\Stellaris\compat\knowledge\4.6.json`: 69 `confirmed`, 14 `lead`; `logged`: 24 `true`, 48 `null`, 11 `false`; includes `inline-script-formula-variable`).
   - All rules must pass regex compilation, empty-match rejection, and 100% of `matches`/`ignores` self-tests with zero warnings.

2. **`pyproject.toml`** (modify)
   - Update `[tool.setuptools.package-data]` (`pyproject.toml:40-41`):
     ```toml
     stellaris_codex = ["static/**/*", "static/*", "knowledge/*.json"]
     ```

3. **`packaging/windows/codex-stellaris.spec`** (modify)
   - Add `(str(REPO_ROOT / "stellaris_codex" / "knowledge"), "stellaris_codex/knowledge")` to `common_datas` (`codex-stellaris.spec:9-12`).

4. **`.gitignore`** (modify)
   - Add `/knowledge/` next to `/vanilla_snapshots/` and `/frozen_mods/` so user rule packs in a repo-root `data_root` never show as untracked.

5. **`stellaris_codex/validate/migration_rules.py`** (create)
   - Pure-Python module (no FastAPI or `stellaris_codex.api` imports).
   - Constants:
     - `KNOWLEDGE_DIRNAME = "knowledge"`
     - `MAX_MIGRATION_FINDINGS = 1000`
     - `_PACK_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.json\Z")`
     - `COMMENT_RE = re.compile(r'"[^"\n]*"|#[^\n]*')`
     - `BLOCK_RE = re.compile(r"^\S[^\n]*\{.*?^\}", re.MULTILINE | re.DOTALL)`
   - Dataclasses:
     - `MigrationRule`:
       - `id: str`
       - `status: Literal["confirmed", "lead"]`
       - `logged: bool | None`
       - `folders: tuple[str, ...]` (normalized lowercase with trailing `/`)
       - `old_pattern: str`
       - `new_recipe: str`
       - `without_pattern: str | None`
       - `when: str`
       - `evidence: str`
       - `source: str`
       - `compiled_old: re.Pattern[str]`
       - `compiled_without: re.Pattern[str] | None`
       - `at_group: str | int` (`"at"` if `"at" in compiled_old.groupindex` else `0`)
     - `RulePackInfo`:
       - `pack_id: str`
       - `source: Literal["bundled", "user"]`
       - `rule_count: int`
       - `confirmed_count: int`
       - `lead_count: int`
       - `warnings: tuple[str, ...]`
       - `rules: tuple[MigrationRule, ...]`
     - `MigrationFinding`:
       - `rule_id: str`
       - `pack_id: str`
       - `status: Literal["confirmed", "lead"]`
       - `logged: bool | None`
       - `registry_id: str`
       - `mod_name: str`
       - `relpath: str`
       - `display_path: str`
       - `line: int`
       - `snippet: str`
       - `new_recipe: str`
       - `when: str`
       - `evidence: str`
       - `source: str`
       - `overridden: bool`
       - `overridden_by: str | None`
     - `MigrationScanReport`:
       - `pack_ids: list[str]`
       - `scanned_mod_count: int`
       - `scanned_file_count: int`
       - `skipped_file_count: int`
       - `total_findings: int`
       - `active_findings: int`
       - `overridden_findings: int`
       - `confirmed_findings: int`
       - `lead_findings: int`
       - `silent_findings: int` (strictly `logged is False`)
       - `warnings: list[str]`
       - `truncated: bool`
       - `per_mod_counts: dict[str, dict[str, int]]` (pre-cap per `registry_id`: `active`, `overridden`, `confirmed`, `lead`, `silent`, `active_confirmed`, `active_lead`, `active_silent`)
       - `findings: list[MigrationFinding]`
   - Helpers:
     - `bundled_knowledge_dir() -> Path`: returns `runtime.bundle_dir() / "stellaris_codex" / "knowledge"` (works identically for source and frozen builds).
     - `user_knowledge_dir(data_root: Path) -> Path`: returns `Path(data_root) / KNOWLEDGE_DIRNAME` (never creates it eagerly).
     - `strip_comments(text: str) -> str`: `COMMENT_RE.sub(lambda m: m[0] if m[0][0] == '"' else "", text)` — replaces `#...` with the empty string (0 chars), preserving quoted strings and newlines so line numbers remain exact.
     - `find_rule_offsets(rule: MigrationRule, stripped_text: str) -> list[int]`:
       - If `rule.compiled_without is None`: `[m.start(rule.at_group) for m in rule.compiled_old.finditer(stripped_text)]`.
       - Else: iterate `m_block` in `BLOCK_RE.finditer(stripped_text)`; if `rule.compiled_without.search(m_block.group(0))` is `None`, collect `m.start(rule.at_group)` from `rule.compiled_old.finditer(stripped_text, m_block.start(), m_block.end())` so offsets stay file-absolute.
     - `_normalize_folder(raw: str) -> tuple[str, bool]`: strips whitespace and leading `/`, converts `\` to `/`, appends trailing `/` if non-empty, lowercases; returns `(normalized, was_non_lowercase)`.
     - `_compile_and_validate_rule(raw: dict[str, Any], pack_id: str) -> tuple[MigrationRule | None, list[str]]`:
       - Validates required fields (`id`, `status` in `{"confirmed", "lead"}`, `logged` is `bool | None`, `folders` non-empty list of strings, `old`, `new`).
       - Normalizes `folders` and records warning if any entry had uppercase characters.
       - Compiles `old` with `re.MULTILINE` and optional `without` with no extra flags.
       - Rejects (skips with warning) any rule where `compiled_old.search("") is not None`.
       - Runs every sample in `matches` (must return `>= 1` offset) and every sample in `ignores` (must return `0` offsets) through `find_rule_offsets(rule, strip_comments(sample))`.
       - On any validation, regex, empty-match, or self-test failure, returns `(None, [warning_str])`.
     - `discover_rule_packs(data_root: Path | None = None, *, bundled_dir: Path | None = None) -> list[RulePackInfo]`:
       - Loads bundled packs from `bundled_dir or bundled_knowledge_dir()` first (source `"bundled"`).
       - If `data_root is not None` and `user_knowledge_dir(data_root).is_dir()`, scans `*.json` matching `_PACK_FILENAME_RE` with `path.is_file(follow_symlinks=False)` (skipping symlinks/non-files/bad filenames with no crash).
       - If a user pack shares a `pack_id` (stem) with a bundled pack, the user pack replaces the bundled pack wholesale (source `"user"`).
       - Supports both bare JSON list and wrapper dict `{"rules": [...]}`.
       - Catches `(OSError, ValueError)` on corrupt pack JSON and records a `RulePackInfo` with 0 valid rules and a warning string (never crashes discovery).
     - `_find_enclosing_object(fe: FileEntry, line: int) -> tuple[str, str] | None`: finds the `ObjectDef` spanning `obj.start_line <= line <= obj.end_line` (if any), returning `(group_category, obj.object_id)` via `group_category_for_relpath(fe.relpath)`.
     - `analyze_migration_rules(world_index, packs, *, compat_version=None, max_findings=MAX_MIGRATION_FINDINGS) -> MigrationScanReport`:
       - Uses `build_winner_lookup(world_index)` from `vanilla_diff.py`.
       - Builds a union of unique folder prefixes from all rules in `packs` so each mod `.txt` file is read and comment-stripped **at most once**.
       - Iterates active mod layers (`layer.layer_index > 0`) and `.txt` files matching any rule folder prefix:
         - Reads file via `read_layer_bytes(layer, fe.relpath)`, catching `(OSError, zipfile.BadZipFile, KeyError, RuntimeError)` to skip unreadable files and increment `skipped_file_count`.
         - Decodes `utf-8-sig` (`errors="replace"`), calls `strip_comments(text)` once, splits display lines once via `stripped.split("\n")`.
         - For each rule whose normalized `folders` match `fe.relpath`:
           - Computes offsets via `find_rule_offsets(rule, stripped)`.
           - Computes 1-based `line = stripped.count("\n", 0, offset) + 1`.
           - Classifies winner using `classify_hit_winner(world_index, winner_lookup, layer, fe, group_category=group_cat, rule_spec=rule_spec, object_id=enclosing_obj_id)` (where `overridden = not is_winner`).
       - Computes `per_mod_counts` and aggregate totals **before** capping (`silent` counts **strictly** `logged is False`).
       - Within each mod, sorts hits by `(f.overridden, f.status != "confirmed", f.rule_id, f.relpath, f.line)`, then caps via `round_robin_cap(items_by_mod, max_findings)`.

6. **`tests/test_migration_rules.py`** (create)
   - Tests:
     - Bundled `4.6.json` loads with zero warnings, 83 rules (69 `confirmed`, 14 `lead`), exact `logged` counts (24 `true`, 48 `null`, 11 `false`), includes `inline-script-formula-variable`, and passes 100% of `matches`/`ignores` self-tests.
     - Empty-string comment stripping discriminating test: `"@x = @[ $A$ * 2 ]\n# comment\ncategory = research"` triggers `inline-script-formula-variable` (1 hit, not 0).
     - `without` block guard keeps file-absolute line numbers on the second/later top-level block.
     - `(?P<at>...)` group targeting reports the line of the named group.
     - Empty-match regex (`old: ""` or `old: "a*"`) is rejected with a warning and does not flood.
     - Non-lowercase folder entries are normalized to lowercase with trailing `/` and emit a warning.
     - Malformed/corrupt user JSON pack and failing self-test rule are skipped with warnings (no exception).
     - User pack with same stem (`4.6.json`) replaces bundled pack wholesale with `source == "user"`.
     - Symlinked user pack is ignored (`follow_symlinks=False`).
     - `user_knowledge_dir` is never created automatically.
     - `analyze_migration_rules`: Active vs. Overridden classification across Tier 1 shadowing, `replace_path` suppression (`active_files.get(...) is None`), Tier 2 object shadowing, and `MERGE`/`DUPL` staying active.
     - Strict 3-state `logged` counting (`logged=False` counted as `silent`; `logged=True` and `logged=None` excluded from `silent`).
     - Unreadable mod file skips cleanly and increments `skipped_file_count`.
     - Pre-cap `per_mod_counts` accuracy + deterministic round-robin capping.

---

## Verification

- `python -m pytest tests/test_migration_rules.py -q`
- `python -m pytest -q`
- `ruff check stellaris_codex tests`
- Commit Phase 2 cleanly on `feat/game-update-report` (do not push).
