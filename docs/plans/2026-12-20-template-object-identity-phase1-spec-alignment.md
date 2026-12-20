# Template Object Identity — Phase 1 Implementation Plan

> Supersedes the warning-format, colour-counting, changelog, and prototype-timing steps of `docs/plans/2026-12-20-template-object-identity.md`. Real-install verification per spec §7 (including the tenth-folder category scan and warm-digest interleaved timing) remains a manual pre-ready PR check against a copy of the Stellaris user folder.

**Goal:** Align the existing `claude/template-identity` implementation (`c3aa7ec`) with the revised design specification (`docs/specs/2026-12-20-template-object-identity-design.md`): separate skip-note diagnostics (excluding colour blocks), bump `CACHE_VERSION` to `6`, exclude identical verbatim copies from `vanilla_wins_fios`, add the missing spec §6 regression tests, and update `CHANGELOG.md`.

**Architecture:** All changes stay within the Python backend and tests (`formats/clausewitz.py`, `index/cache.py`, `validate/baseline.py`, `tests/test_template_identity.py`, `CHANGELOG.md`). No changes under `web/` or `stellaris_codex/static/`.

**Spec:** `docs/specs/2026-12-20-template-object-identity-design.md`

---

## Files to Modify

- `stellaris_codex/formats/clausewitz.py:44`, `:313-322`, `:367-393`, `:418-422`, `:451-455`
- `stellaris_codex/index/cache.py:19`
- `stellaris_codex/validate/baseline.py:511`
- `tests/test_template_identity.py`
- `CHANGELOG.md:8`

---

## Step 1: Separate skip-note counts & exclude colour blocks (`stellaris_codex/formats/clausewitz.py`)

1. Change `UNIDENTIFIED_BLOCKS_NOTE` at line 44 to:
   ```python
   UNIDENTIFIED_BLOCKS_NOTE = "not indexed:"
   ```
2. Replace `skipped_count` / `first_skipped_line` with separate tracking:
   ```python
   missing_id_count = 0
   unlisted_type_count = 0
   first_unlisted_type: str | None = None
   first_skipped_line: int | None = None
   ```
3. In the `key = {` branch (lines 367-393):
   - If `allowed_types is not None and key not in allowed_types`: increment `unlisted_type_count`, record `first_unlisted_type = key` if unset, and record `first_skipped_line = tok.line` if unset.
   - Else extract `ident = _extract_direct_child_value(tokens, i + 2, rbrace_idx if closed else n, id_field, ignore_case=True)`. If `ident` is truthy, emit `ObjectDef(object_id=ident, kind=key, ...)`; otherwise increment `missing_id_count` and record `first_skipped_line = tok.line` if unset.
4. In the colour block branch (`key = rgb { ... }`, lines 418-422):
   - When `template_spec is not None`, still skip emitting an `ObjectDef`, and update **neither** counter **nor** `first_skipped_line`.
5. After the loop (lines 451-455):
   ```python
   if (missing_id_count > 0 or unlisted_type_count > 0) and first_skipped_line is not None:
       parts: list[str] = []
       if missing_id_count > 0:
           parts.append(f"{missing_id_count} missing identity")
       if unlisted_type_count > 0:
           parts.append(f"{unlisted_type_count} unlisted type `{first_unlisted_type}`")
       warnings.append(
           f"{relpath}: {UNIDENTIFIED_BLOCKS_NOTE} {', '.join(parts)} (first at line {first_skipped_line})"
       )
   ```

## Step 2: Bump `CACHE_VERSION` from 5 to 6 (`stellaris_codex/index/cache.py`)

Change line 19 from `CACHE_VERSION = 5` to `CACHE_VERSION = 6` because the per-file warning format stored inside cached manifests changed in Step 1.

## Step 3: Exclude verbatim identical copies from `vanilla_wins_fios` (`stellaris_codex/validate/baseline.py`)

At line 511, change:
```python
elif conflict.scope == "vanilla_wins" and conflict.rule == "FIOS":
```
to:
```python
elif conflict.scope == "vanilla_wins" and conflict.rule == "FIOS" and not conflict.identical:
```
This matches `validate/whatif.py:217` so unchanged vanilla template copies in later-sorting files do not emit false warnings or deduct health points.

## Step 4: Expand `tests/test_template_identity.py`

1. Update `test_unidentified_blocks_are_skipped_with_one_note` and `test_scripted_loc_indexes_live_misspelled_blocks_by_name` to assert the new `UNIDENTIFIED_BLOCKS_NOTE` format:
   - Missing identity + unlisted type in one file emits one warning:
     `f"{COMPONENTS}/a.txt: {UNIDENTIFIED_BLOCKS_NOTE} 2 missing identity, 1 unlisted type `define_text` (first at line 2)"`
   - Top-level `odd_color = rgb { 1 2 3 }` produces no `ObjectDef` and is excluded from the warning counts.
2. Add a colour-first test (colour block on line 1 before a missing-identity block on line 2 asserts `first at line 2`) and a colour-only test (`warnings == []`, `objs == []`).
3. Extend `test_old_cache_version_is_rebuilt` to verify a version-5 manifest carrying an old-format warning note is rebuilt to the new warning format.
4. Add a test for an uppercase `KEY` special project block excerpt in `common/special_projects/00_projects.txt`.
5. Add a `vanilla_wins_fios` test verifying:
   - A mod with one verbatim identical copy (`A`) and one non-identical override (`B`) beaten by vanilla emits a finding whose `evidence_hash == make_evidence_hash("vanilla_wins_fios", reg_id, ["B"])` (confirming `A` is excluded).
   - A mod with only a verbatim identical copy emits **no** `vanilla_wins_fios` finding.
6. Add a triage & patch-entry lookup test verifying:
   - Seeding `PlaysetTriageStore` with the collapsed-row fingerprint (`weapon_component_template`) does not match the new per-template `MISSILE_1` conflict via `accepted_conflicts_map` + `compute_conflict_fingerprint`.
   - A collapsed-row patch entry `conflict_id` does not match the new per-template `conflict_id` in the patched map (`patched_map.get(c.conflict_id, []) == []`).

## Step 5: Update `CHANGELOG.md`

Update the existing `## [Unreleased]` / `### Fixed` bullet for template object identity to note:
- Read-only `--check` and `--validate` runs do not write cache files, so they remain slower until Codex is started once with write access on that data root.
- Baseline Health Audit `vanilla_wins_fios` now excludes verbatim identical copies.
- Skip-note warnings separate missing-identity and unlisted-type counts and exclude top-level colour blocks.

## Step 6: Verify and commit (scoped)

```powershell
Set-Location "E:\Projects\Stellaris Codex"
$env:PYTHONPATH = (Get-Location).Path
ruff check stellaris_codex tests
python -m pytest -q
```

Expected: `ruff` reports no issues and all `pytest` tests pass. Then stage **only** the task files (never the untracked `Codex - Stellaris.lnk`):

```powershell
git add docs/specs/2026-12-20-template-object-identity-design.md docs/plans/2026-12-20-template-object-identity-phase1-spec-alignment.md stellaris_codex/formats/clausewitz.py stellaris_codex/index/cache.py stellaris_codex/validate/baseline.py tests/test_template_identity.py CHANGELOG.md
git commit -m "fix: align template object identity diagnostics, cache version, and tests"
```
