# Conflict Acceptance, Guarded Reorder & Validation Triage Implementation Plan

**Goal:** Add per-playset, fingerprint-bound conflict acceptance (single, checkbox multi-select, and bulk-filtered with full UI inverse and toast Undo), guarded Tier-1 `Flip Order…` preview & apply, richer conflict filtering, and evidence-bound Validate finding ignore/unignore triage to **Codex: Stellaris**.

**Architecture:** Persist accepted conflict fingerprints and ignored finding records per playset in an atomic sidecar store (`playsets/.triage/<slug>.json`) via `PlaysetTriageStore` without bloating `playsets/<slug>.json` or churning load-order Undo snapshots. Memoize lazy VFS asset SHA-256 digests in memory so `resolve_active()` and `POST /api/playsets/{slug}/reorder-relative` dry-run previews compute collateral winner changes and dependency violations without re-reading gigabytes of assets; retain pre-cap `all_findings` in memory on `ScriptImpactReport` so truncated (`> 500`) overlays backfill and recompute exact summaries without re-scanning; and decompose the React 19 Conflicts & Validate triage UI into focused subcomponents.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, `pytest`, React 19, TypeScript 5.7, Vite 6, Tailwind CSS 4, Lucide Icons, Vitest + Testing Library.

**Spec:** [2026-12-19-conflict-triage-and-filtering-design.md](../specs/2026-12-19-conflict-triage-and-filtering-design.md)

## Global Constraints

- **Never perform blind 1-click whole-mod moves from a single file conflict row:** Always preview collateral winner changes and dependency violations (`dry_run=True`), and refuse unacknowledged `late_dependency` or `replace_path` breakage with `HTTP 409` on the API unless `allow_dependency_violation=True`.
- **Never offer load-order reorder buttons on `REPLACE_PATH` or Tier 2 rows.**
- **Never churn or coalesce load-order snapshots unexpectedly:** Triage edits never create `PlaysetStore` snapshots; confirmed `Flip Order` moves create an explicit, labelled `pre_reorder_conflict` snapshot (`create_auto_snapshot=False`).
- **Never overwrite corrupt user sidecars silently:** Quarantine unreadable `.triage/<slug>.json` files to `<slug>.json.corrupt.<YYYYMMDD-HHMMSS>` on writable access and record a warning; leave disk untouched when `read_only=True`.
- **Never break Paradox Launcher / Irony JSON export compatibility:** Default `GET /api/playsets/{slug}/export/json` omits `"codex_triage"` unless `include_triage=true` is passed; `POST /api/playsets/import/json` imports `"codex_triage"` onto the newly allocated slug whenever present.
- **Respect `read_only` mode (`--check`, `--validate`):** Read existing `.triage/<slug>.json` files if present, but never create directories, quarantine files, or write anything to disk when `read_only=True`.
- **Zero live directory mutations in tests:** Every test operates strictly inside `tmp_path` fixtures with mocked process and HTTP boundaries.

## Review Focus

1. **Intra-mod duplicate definitions (`winner_reg` also appearing in `losing_layers` when one mod defines the same key in two files alongside another mod):** `compute_conflict_fingerprint` excludes `winner_reg` from `loser_regs`, and `loser_mod` filtering excludes `winner_reg`-only matches so intra-mod duplicates never treat the winning mod as an overridden mod (*pinned in Task 1 `test_fingerprint_excludes_winner_from_losers_on_intra_mod_duplicate` and Task 2 `test_winner_and_loser_mod_filters_handle_intra_mod_duplicates`*).
2. **Unknown `conflict_id` in `POST /api/conflicts/accept` vs. partial selection after re-index:** returns `HTTP 404` when none of the explicitly requested `conflict_ids` exist in `world_index.conflicts`, while accepting valid IDs if at least one exists; frontend clears `selectedIds` whenever active filters, playset, or `refreshToken` change (*pinned in Task 2 `test_accept_unknown_conflict_id_returns_404` and Task 3 `ConflictTriage.test.tsx`*).
3. **Workspace with `active_slug = None` (empty workspace with zero playsets):** read endpoints (`GET /api/status`, `GET /api/conflicts`, `GET /api/validate/baseline`, `GET /api/validate/script-impact`) return `0` accepted/ignored counts cleanly without calling `validate_slug(None)`, while mutating triage endpoints (`POST /api/conflicts/accept`, `/unaccept`, `POST /api/validate/ignore`, `/unignore`) return `HTTP 400` (*pinned in Task 2 `test_triage_endpoints_with_no_active_playset`*).
4. **Intermediary third-mod dependency broken when `Flip Order` moves a mod across multiple positions:** `reorder-relative` compares all `late_dependency` pairs across the entire simulated active order against the baseline active order (`sim_late - base_late`), catching third-mod intermediary dependency violations with `HTTP 409` unless `allow_dependency_violation=True` (*pinned in Task 2 `test_reorder_relative_catches_third_mod_intermediary_dependency_violation`*).
5. **Toast `Undo` clicked after switching playsets:** `POST /api/conflicts/accept` returns `playset_slug` with `added_fingerprints`, and `POST /api/conflicts/unaccept` accepts optional `playset_slug: str | None = None` so toast Undo always targets the exact playset where the acceptance occurred (*pinned in Task 2 `test_unaccept_honors_explicit_playset_slug` and Task 3 `ConflictTriage.test.tsx`*).

---

### Task 1: `PlaysetTriageStore`, Resolution Fingerprints, VFS Digest Memoization & Validation Overlays

**Files:**
- Create: `stellaris_codex/playsets/triage.py`
- Modify: `stellaris_codex/index/vfs.py:39-108`
- Modify: `stellaris_codex/index/resolver.py:49-85`
- Modify: `stellaris_codex/validate/rules.py:63-95`
- Modify: `stellaris_codex/validate/baseline.py:120-245, 325-370, 428-610`
- Modify: `stellaris_codex/validate/script_impact.py:103-130, 886-925`
- Create: `tests/test_triage.py`
- Modify: `tests/test_validate.py`

**Interfaces:**
- Consumes:
  - `stellaris_codex.playsets.store.validate_slug(slug: str) -> str`
  - `stellaris_codex.utils.atomic_write_json(path: Path, data: Any) -> None`
  - `stellaris_codex.model.types.ConflictRecord`
- Produces:
  - `stellaris_codex.playsets.triage`:
    - `compute_conflict_fingerprint(conflict: ConflictRecord, layer_reg_map: dict[int, str]) -> str` (`sha256(f"{tier}:{category}:{key}|id={1 if identical else 0}|win={winner_reg}|lose={','.join(loser_regs)}")[:16]`)
    - `build_layer_reg_map(layers: Sequence[Any]) -> dict[int, str]` (`0 -> "vanilla"`, `layer.layer_index -> layer.registry_id`)
    - `PlaysetTriageStore(playsets_root: Path, *, read_only: bool = False)` with `RLock` and `last_warnings: list[str]`:
      - `get_triage(slug: str) -> dict[str, Any]`
      - `accepted_conflicts_map(slug: str) -> dict[str, dict[str, Any]]`
      - `ignored_findings_map(slug: str, source: Literal["baseline", "script_impact"] | None = None) -> dict[str, dict[str, Any]]`
      - `accept_conflicts(slug: str, entries: dict[str, dict[str, Any]]) -> tuple[list[str], int]` (returns `(added_fingerprints, total_accepted)`)
      - `unaccept_conflicts(slug: str, fingerprints: Iterable[str]) -> tuple[int, int]` (returns `(removed_count, total_accepted)`)
      - `ignore_findings(slug: str, entries: dict[str, dict[str, Any]]) -> tuple[int, int]` (returns `(added_or_updated_count, total_for_source_or_all)`)
      - `unignore_findings(slug: str, keys: Iterable[str]) -> tuple[int, int]`
      - `copy_triage(src_slug: str, dst_slug: str) -> None`
      - `delete_triage(slug: str) -> None`
      - `export_triage_dict(slug: str) -> dict[str, Any]`
      - `import_triage_dict(slug: str, raw: dict[str, Any]) -> None`
  - `stellaris_codex.index.vfs.DigestCache = dict[tuple[str, str, int, int], str]`
  - `stellaris_codex.index.vfs.build_vfs_plan(layers: list[VfsLayerInput], *, digest_cache: DigestCache | None = None) -> VfsPlan`
  - `stellaris_codex.index.resolver.resolve_world_index(layers: list[VfsLayerInput], *, collect_winning_objects: bool = False, compat_version: str | None = None, digest_cache: DigestCache | None = None) -> WorldIndex`
  - `stellaris_codex.validate.rules`:
    - `AuditFinding.evidence_hash: str = ""`
    - `make_finding_id(code: str, registry_ids: tuple[str, ...] | list[str], *, directed: bool = False) -> str`
    - `make_evidence_hash(*parts: Any) -> str` (`sha256` 16-char hex over JSON-canonicalized parts)
  - `stellaris_codex.validate.baseline`:
    - `compute_health_score(errors: int, warnings: int) -> int` (`max(0, 100 - min(60, 15 * errors) - min(40, 2 * warnings))`)
    - `overlay_baseline_triage(report: BaselineReport, ignored_map: dict[str, dict[str, Any]], *, include_ignored: bool = False) -> dict[str, Any]`
  - `stellaris_codex.validate.script_impact`:
    - `ScriptImpactReport.all_findings: tuple[ScriptImpactFinding, ...] = ()`
    - `script_impact_evidence_hash(finding: ScriptImpactFinding) -> str` (`sha256(f"{finding.finding_id}|{finding.call_site_count}")[:16]`)
    - `overlay_script_impact_triage(report: ScriptImpactReport, ignored_map: dict[str, dict[str, Any]], *, include_ignored: bool = False) -> dict[str, Any]`

- [ ] **Step 1: Write failing unit tests in `tests/test_triage.py` and `tests/test_validate.py`**

Create `tests/test_triage.py` testing:
- `test_fingerprint_stability_invalidation_and_revert_recovery`: unrelated layer index shift keeps `compute_conflict_fingerprint` identical; changing `winner_layer`, adding/removing a losing mod, or flipping `identical` (`True -> False`) changes the fingerprint; reverting layer winners matches the stored fingerprint again.
- `test_fingerprint_excludes_winner_from_losers_on_intra_mod_duplicate`: when `winner_layer` and one `losing_layers` entry map to the same `registry_id`, `loser_regs` excludes `winner_reg`.
- `test_triage_store_crud_clone_delete_export_import_and_corrupt_quarantine`:
  - `accept_conflicts` / `unaccept_conflicts` and `ignore_findings` / `unignore_findings` persist to `playsets/.triage/<slug>.json`.
  - `copy_triage`, `delete_triage`, `export_triage_dict`, and `import_triage_dict` round-trip cleanly and reject invalid slugs via `validate_slug`.
  - Corrupt `<slug>.json` under `read_only=True` returns empty maps, records a warning, and leaves the corrupt file untouched; under `read_only=False` renames `<slug>.json` to `<slug>.json.corrupt.*` before writing new state.
- `test_vfs_digest_cache_avoids_rereading_colliding_assets`: monkeypatch `_lazy_file_sha256` file reads with a read counter; running `resolve_world_index(..., digest_cache=cache)` twice on two colliding binary `.dds` layers reads each file once across both runs.

Add tests in `tests/test_validate.py`:
- `test_directed_mutual_dependency_finding_ids_are_unique_and_duplicate_playset_mods_deduped`: two mods naming each other with version suffixes emit two `dependency_name_mismatch` findings with distinct `finding_id`s; duplicate enabled `registry_id`s in `playset.items` do not emit duplicate per-mod findings.
- `test_baseline_overlay_evidence_hash_resurfaces_on_growth_but_ignores_layer_shift`:
  - `late_dependency` stays ignored when both mods shift down by +1 layer index (`evidence_hash` unchanged).
  - `engine_log_errors`, `missing_dependency`, and `vanilla_wins_fios` re-surface (`ignored == False`, `health_score` updated) as soon as an extra error hit, missing dependency, or beaten FIOS key changes `evidence_hash`.
- `test_script_impact_overlay_backfills_and_recomputes_exactly_under_500_cap`: construct a `ScriptImpactReport` with `505` synthetic `ScriptImpactFinding`s (`all_findings` length `505`, `findings` length `500`, `truncated=True`); ignoring `10` findings in the top `500` returns `total_findings == 495`, `len(payload["findings"]) == 495`, `truncated is False`, `ignored_count == 10`, and exact recomputed `summary`, `affected_mod_count`, and `override_groups` (while `include_ignored=True` returns `500` items with `truncated is True` and active-only `summary`).

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_triage.py tests/test_validate.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'stellaris_codex.playsets.triage'`).

- [ ] **Step 3: Implement `PlaysetTriageStore`, `digest_cache`, unique/evidence-bound `AuditFinding`s, and triage overlays**

1. Create `stellaris_codex/playsets/triage.py` implementing `build_layer_reg_map`, `compute_conflict_fingerprint`, and `PlaysetTriageStore` (`playsets/.triage/<slug>.json`, `RLock`, `read_only` guard, `.corrupt.<YYYYMMDD-HHMMSS>` quarantine on malformed JSON/non-dict payloads).
2. Update `stellaris_codex/index/vfs.py` (`_lazy_file_sha256` & `build_vfs_plan`) and `stellaris_codex/index/resolver.py` (`resolve_world_index`) to accept and populate `digest_cache: DigestCache | None = None` keyed by `(layer.registry_id, fe.relpath, fe.size, fe.mtime_ns)`.
3. Update `stellaris_codex/validate/rules.py` (`AuditFinding.evidence_hash`, `make_finding_id(..., directed=False)`, `make_evidence_hash`) and `stellaris_codex/validate/baseline.py` (deduplicate `enabled_regs` preserving order; pass `directed=True` on `dependency_name_mismatch`, `disabled_dependency`, and `late_dependency`; populate `evidence_hash` per spec §4.1.2; extract `compute_health_score` and `overlay_baseline_triage`).
4. Update `stellaris_codex/validate/script_impact.py` to retain `all_findings=tuple(all_findings)` on `ScriptImpactReport` and add `script_impact_evidence_hash` + `overlay_script_impact_triage` (excluding `all_findings` from the serialized dict output so HTTP responses never double-send 500+ items).

- [ ] **Step 4: Run tests and lint to verify pass**

Run: `ruff check stellaris_codex tests && pytest tests/test_triage.py tests/test_validate.py -v`
Expected: PASS, 0 lint errors.

- [ ] **Step 5: Commit Task 1**

```bash
git add stellaris_codex/playsets/triage.py stellaris_codex/index/vfs.py stellaris_codex/index/resolver.py stellaris_codex/validate/rules.py stellaris_codex/validate/baseline.py stellaris_codex/validate/script_impact.py tests/test_triage.py tests/test_validate.py
git commit -m "feat(triage): add per-playset triage store, VFS digest cache, and evidence-bound overlays"
```

---

### Task 2: State Wiring, Conflict Filter/Accept/Unaccept API, Guarded Relative Reorder API, Validate Ignore API & CLI

**Files:**
- Modify: `stellaris_codex/playsets/store.py:23-35, 115-125`
- Modify: `stellaris_codex/api/schemas.py`
- Modify: `stellaris_codex/api/deps.py:63-81`
- Modify: `stellaris_codex/api/state.py:85-150, 250-290, 520-692`
- Modify: `stellaris_codex/api/routers/conflicts.py`
- Modify: `stellaris_codex/api/routers/playsets.py`
- Modify: `stellaris_codex/api/routers/validate.py`
- Modify: `stellaris_codex/cli.py:170-272`
- Modify: `tests/test_api.py`, `tests/test_cli.py`, `tests/test_openapi_schema.py`

**Interfaces:**
- Consumes: Task 1 `PlaysetTriageStore`, `compute_conflict_fingerprint`, `build_layer_reg_map`, `overlay_baseline_triage`, `overlay_script_impact_triage`, `script_impact_evidence_hash`, `DigestCache`.
- Produces:
  - `StatusResponse` fields: `non_identical_mod_conflicts: int = 0`, `accepted_mod_conflicts: int = 0`, `unreviewed_mod_conflicts: int = 0`, `accepted_conflicts_total: int = 0`.
  - `GET /api/conflicts`: query params `scope`, `tier`, `rule`, `category`, `mod`, `winner_mod`, `loser_mod`, `search` (multi-token), `hide_identical`, `hide_patched`, `include_accepted` (default `False`), `limit`, `offset`; returns `{ total, limit, offset, accepted_count, unaccepted_count, category_counts, items }` where each item (and `GET /api/conflicts/{conflict_id}/diff`) includes `resolution_fingerprint: str`, `accepted: bool`, `accepted_at: str | None`.
  - `POST /api/conflicts/accept` (`AcceptConflictsRequest`: `conflict_ids: list[str] = []`, `accept_filtered: bool = False`, `filters: ConflictFilterPayload | None = None`) -> `{ playset_slug, accepted_added, total_accepted, added_fingerprints }`.
  - `POST /api/conflicts/unaccept` (`UnacceptConflictsRequest`: `conflict_ids: list[str] = []`, `fingerprints: list[str] = []`, `unaccept_filtered: bool = False`, `filters: ConflictFilterPayload | None = None`, `playset_slug: str | None = None`) -> `{ playset_slug, unaccepted_removed, total_accepted }`.
  - `POST /api/playsets/{slug}/reorder-relative` (`RelativeReorderRequest`: `registry_id`, `relation: Literal["before", "after"]`, `target_registry_id`, `dry_run: bool = False`, `allow_dependency_violation: bool = False`) -> `{ applied, slug, moved, moved_name, relation, target, target_name, snapshot_id, pair_conflicts_flipped, collateral_file_winner_changes, collateral_file_samples, collateral_object_winner_changes, resurfaced_accepted_conflicts, new_late_dependencies, replace_path_crossings, invalidates_caches }`.
  - `GET /api/validate/baseline?include_ignored=false`, `GET /api/validate/script-impact?include_ignored=false`, `POST /api/validate/script-impact/scan?include_ignored=false`, `POST /api/validate/ignore`, `POST /api/validate/unignore` (`ValidateIgnoreRequest`: `source: Literal["baseline", "script_impact"]`, `finding_ids: list[str]`).

- [ ] **Step 1: Write failing API, CLI, and OpenAPI schema tests**

Add tests in `tests/test_api.py`, `tests/test_cli.py`, and `tests/test_openapi_schema.py`:
- `test_conflicts_filtering_bulk_accept_unaccept_and_status_badges`:
  - Verifies multi-token search matching `mod_name` and `relpath`, `winner_mod` and `loser_mod` filtering, `category_counts`, `accepted_count`, `unaccepted_count`, and `status.unreviewed_mod_conflicts` dropping to `0` when all non-identical `mod_conflict` rows are accepted (even when `identical` rows remain).
  - Verifies XOR validation (`400` on `accept_filtered=True` with `filters=None`, or combined with `conflict_ids`), `accept_filtered=True` across pages without creating `PlaysetStore` snapshots, toast Undo via `fingerprints` + `test_unaccept_honors_explicit_playset_slug`, and `unaccept_filtered=True`.
- `test_winner_and_loser_mod_filters_handle_intra_mod_duplicates` and `test_accept_unknown_conflict_id_returns_404` and `test_triage_endpoints_with_no_active_playset`.
- `test_playset_lifecycle_triage_hooks_and_duplicate_mod_guard`:
  - `clone_from` copies triage sidecar; `DELETE /api/playsets/{slug}` removes it; `GET /api/playsets/{slug}/export/json` omits `"codex_triage"` by default and includes it with `?include_triage=true`; `POST /api/playsets/import/json` imports `"codex_triage"` onto the newly allocated slug; `PUT /api/playsets/{slug}` rejects duplicate `registry_id` mod items with `400`.
- `test_reorder_relative_preview_collateral_dependency_gate_and_labelled_snapshot` & `test_reorder_relative_catches_third_mod_intermediary_dependency_violation`:
  - Rejects `vanilla`, `mod/codex_patch_*`, disabled/missing mods, and duplicate `registry_id`s with `400`.
  - `dry_run=True` reports `pair_conflicts_flipped`, `collateral_file_winner_changes`, `resurfaced_accepted_conflicts`, and `new_late_dependencies` without mutating the playset or dropping `state.script_impact_report`.
  - Introducing a direct or third-mod intermediary `late_dependency` returns `HTTP 409` (with preview detail) when `allow_dependency_violation=False`, succeeds when `allow_dependency_violation=True`, and records a `pre_reorder_conflict` snapshot.
- `test_validate_ignore_unignore_endpoints_and_cli_readonly_triage` (`tests/test_api.py` & `tests/test_cli.py`):
  - Ignoring/unignoring Baseline and Script Impact findings updates `ignored_count`, `health_score`, and `override_groups` without re-scanning Script Impact (`409` if Script Impact is unscanned, `404` on unknown `finding_id`).
  - `cli_main(["--check", ...])` and `cli_main(["--validate", "--strict", ...])` read existing `.triage/<slug>.json`, suppress ignored Baseline errors for `--strict` exit code `0`, print `ignored=1`, and write zero files under `--data-root`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_api.py tests/test_cli.py tests/test_openapi_schema.py -v`
Expected: FAIL on missing endpoints and `StatusResponse` triage fields.

- [ ] **Step 3: Implement state wiring, routers, schemas, and CLI triage integration**

1. Add `"pre_reorder_conflict"` to `SnapshotReason` and `find_duplicate_mod_registry_ids(items: Sequence[PlaysetItem]) -> list[str]` in `stellaris_codex/playsets/store.py`.
2. Add request/response schemas in `stellaris_codex/api/schemas.py` and extend `_serialize_conflict` in `stellaris_codex/api/deps.py`.
3. Wire `self.triage_store = PlaysetTriageStore(self.playsets_dir, read_only=self.read_only)` and `self._digest_cache: DigestCache = {}` (cleared on `force_rebuild` in `reindex`, passed into `resolve_world_index`) in `stellaris_codex/api/state.py`, and compute `non_identical_mod_conflicts`, `accepted_mod_conflicts`, `unreviewed_mod_conflicts`, and `accepted_conflicts_total` under `self._lock` in `status_payload()`.
4. Implement shared conflict filtering, `category_counts` (`common/<sub>` for `common/*`, top segment otherwise, top 12), `GET /api/conflicts`, `GET /api/conflicts/{conflict_id}/diff` triage fields, `POST /api/conflicts/accept`, and `POST /api/conflicts/unaccept` in `stellaris_codex/api/routers/conflicts.py`.
5. Implement `clone_from`/`delete`/`export/json?include_triage=`/`import/json` triage hooks, `PUT /api/playsets/{slug}` duplicate-mod `400` check, and `POST /api/playsets/{slug}/reorder-relative` (`dry_run`, full-playset `late_dependency` + `replace_path` diff check, `409` guard, `pre_reorder_conflict` snapshot) in `stellaris_codex/api/routers/playsets.py`.
6. Implement `include_ignored` query parameter and `POST /api/validate/ignore` + `POST /api/validate/unignore` in `stellaris_codex/api/routers/validate.py`, and wire read-only triage reporting into `stellaris_codex/cli.py` (`--check` and `--validate`).

- [ ] **Step 4: Run backend test suite and linter**

Run: `ruff check stellaris_codex tests tools/agent/export_openapi.py && pytest -v`
Expected: All Python tests PASS, 0 ruff issues.

- [ ] **Step 5: Commit Task 2**

```bash
git add stellaris_codex/playsets/store.py stellaris_codex/api/schemas.py stellaris_codex/api/deps.py stellaris_codex/api/state.py stellaris_codex/api/routers/conflicts.py stellaris_codex/api/routers/playsets.py stellaris_codex/api/routers/validate.py stellaris_codex/cli.py tests/test_api.py tests/test_cli.py tests/test_openapi_schema.py
git commit -m "feat(api,cli): wire conflict acceptance, guarded relative reorder, and validation ignore endpoints"
```

---

### Task 3: Frontend Conflict Triage, Guarded `Flip Order…` Modal, Validate Ignore UI & Documentation

**Files:**
- Modify: `web/src/api/types.ts`
- Modify: `web/src/api/client.ts`
- Create: `web/src/components/conflicts/ConflictFilterBar.tsx`
- Create: `web/src/components/conflicts/ConflictBulkBar.tsx`
- Create: `web/src/components/conflicts/ConflictRow.tsx`
- Create: `web/src/components/conflicts/ReorderPreviewModal.tsx`
- Modify: `web/src/views/ConflictsView.tsx`
- Modify: `web/src/components/ConflictDiffDrawer.tsx`
- Modify: `web/src/components/TopBar.tsx`
- Modify: `web/src/App.tsx`
- Modify: `web/src/views/ValidateView.tsx`
- Modify: `web/src/components/validate/BaselineAuditPanel.tsx`
- Modify: `web/src/components/ScriptImpactPanel.tsx`
- Create: `web/src/__tests__/ConflictTriage.test.tsx`
- Modify: `web/src/__tests__/Views.test.tsx`, `web/src/__tests__/App.test.tsx`
- Modify: `README.md`, `CHANGELOG.md`, `ARCHITECTURE.md`, `docs/specs/2026-12-19-conflict-triage-and-filtering-design.md`

**Interfaces:**
- Consumes: Task 2 `/api/status`, `/api/conflicts`, `/api/conflicts/accept`, `/api/conflicts/unaccept`, `/api/playsets/{slug}/reorder-relative`, `/api/validate/baseline`, `/api/validate/script-impact`, `/api/validate/ignore`, `/api/validate/unignore`.
- Produces:
  - `web/src/api/types.ts`: updated `StatusResponse`, `ConflictRecordDto` (`resolution_fingerprint`, `accepted`, `accepted_at`), `ConflictListResponse` (`accepted_count`, `unaccepted_count`, `category_counts`), `ConflictFilterPayload`, `AcceptConflictsResponse`, `UnacceptConflictsResponse`, `RelativeReorderRequest`, `RelativeReorderResponse`, `AuditFinding` (`evidence_hash?`, `ignored?`), `BaselineReport` (`ignored_count?`), `ScriptImpactFindingDto` (`ignored?`), `ScriptImpactReportDto` (`ignored_count?`).
  - `web/src/api/client.ts`: `listConflicts` (new filter params), `acceptConflicts`, `unacceptConflicts`, `reorderPlaysetRelative`, `getBaselineReport(includeIgnored?)`, `fetchScriptImpact(includeIgnored?)`, `scanScriptImpact(includeIgnored?)`, `ignoreFindings`, `unignoreFindings`.
  - `ConflictFilterBar`, `ConflictBulkBar`, `ConflictRow`, `ReorderPreviewModal` under `web/src/components/conflicts/`.
  - `showToast(kind, text, action?: { label: string; onClick: () => void })` in `App.tsx` powering 1-click toast **Undo** after bulk/selected Accept.
  - Rebuilt `stellaris_codex/static/` bundle matching `npm run build`.

- [ ] **Step 1: Write failing frontend tests in `web/src/__tests__/ConflictTriage.test.tsx`**

Create `web/src/__tests__/ConflictTriage.test.tsx` (and update mock payloads in `Views.test.tsx` / `App.test.tsx` where new required fields apply) testing:
- Row checkboxes + header select-all-on-page, **`Accept Selected (N)`**, **`Accept All Matching Filter (M)`** (confirming via `window.confirm` when `M > 25`), toast **`Undo`** calling `api.unacceptConflicts` with `{ fingerprints: added_fingerprints, playset_slug }`, **`Show Accepted (N)`** toggle + **`Unaccept All Matching Filter (K)`**, and selection clearing when filters change.
- **Winning Mod**, **Overridden Mod**, page-size (`25`/`50`/`100`), and **Category Chips** filter wiring to `api.listConflicts`.
- **`Flip Order…`** button appearing only on non-vanilla, non-`codex_patch_*` Tier-1 `LOAD_ORDER` rows (absent on `LIOS`, `FIOS`, `REPLACE_PATH`, and vanilla rows), opening `ReorderPreviewModal` (`dry_run: true`), toggling direction (`Move Loser after Winner` vs `Move Winner before Loser`), gating Apply behind the **"Override declared dependency warning"** checkbox when `new_late_dependencies.length > 0`, and applying with `allow_dependency_violation: true`.
- `ConflictDiffDrawer` **`Accept Resolution`** / **`Accepted (Unaccept)`** toggle updating acceptance state in place.
- `BaselineAuditPanel` and `ScriptImpactPanel` **`Ignore` / `Un-ignore`** buttons and **`Show Ignored (N)`** toggle.

- [ ] **Step 2: Run Vitest to verify failure**

Run: `cd web && npm test`
Expected: FAIL (`Cannot find module '../components/conflicts/ConflictFilterBar'` / missing API client methods).

- [ ] **Step 3: Implement frontend API client, decomposed conflict triage components, `ReorderPreviewModal`, drawer toggle, badges, and Validate ignore UI**

1. Extend `web/src/api/types.ts` and `web/src/api/client.ts` with all Task 2 contracts.
2. Create `ConflictFilterBar.tsx`, `ConflictBulkBar.tsx`, `ConflictRow.tsx` (showing `Flip Order…` only on eligible `LOAD_ORDER` rows, and `Inspect / Patch` vs `Inspect Diff` per spec §4.3.1), and `ReorderPreviewModal.tsx` (using `ModalShell`), and wire them in `ConflictsView.tsx` (passing `activePlaysetSlug`, `onConflictAcceptedChanged`, and `onToast` from `App.tsx`).
3. Add `Accept Resolution` / `Accepted (Unaccept)` toggle to `ConflictDiffDrawer.tsx`, update `TopBar.tsx` and `App.tsx` badges to display `status.unreviewed_mod_conflicts ?? status.mod_conflicts` with detailed tooltips and toast action button support, and wire `Ignore` / `Un-ignore` + `Show Ignored (N)` in `ValidateView.tsx`, `BaselineAuditPanel.tsx`, and `ScriptImpactPanel.tsx`.
4. Update `README.md`, `CHANGELOG.md` (`[Unreleased]`), `ARCHITECTURE.md`, and mark `docs/specs/2026-12-19-conflict-triage-and-filtering-design.md` `Status: Implemented (2026-12-19)`.
5. Run `cd web && npm run lint && npm test && npx tsc --noEmit && npm run build` so `stellaris_codex/static/` matches `web/src/`.

- [ ] **Step 4: Run full frontend + backend verification**

Run:
```bash
cd web && npm run lint && npm test && npx tsc --noEmit && npm run build
cd .. && ruff check stellaris_codex tests tools/agent/export_openapi.py && pytest -v
git diff --exit-code stellaris_codex/static # after staging or rebuilding cleanly
```
Expected: 0 ESLint issues, all Vitest suites PASS, 0 TypeScript errors, 0 ruff issues, all pytest suites PASS.

- [ ] **Step 5: Commit Task 3**

```bash
git add web/ stellaris_codex/static/ README.md CHANGELOG.md ARCHITECTURE.md docs/specs/2026-12-19-conflict-triage-and-filtering-design.md
git commit -m "feat(web,docs): add conflict acceptance UI, guarded Flip Order modal, and validation ignore triage"
```
