# Phase 1: ModRecordStore, Cross-Process Locking & Pure Placement Rules

**Goal:** Deliver the server-free `stellaris_codex/playsets/mod_records.py` module (cross-process locked JSON store, strict validation, cycle filtering/prevention, and pure placement calculation), wire `ModRecordStore` into `CodexState` with stale-temp cleanup and fail-open `load_acyclic_links_safe()`, update `.gitignore`, and cover everything with fast deterministic tests in `tests/test_mod_records.py`.

---

## Files to Create / Modify

1. **Create `stellaris_codex/playsets/mod_records.py`**
   - Pure, server-free module (no FastAPI imports) so external compatibility scripts can import it directly.
   - **No module-level import of `stellaris_codex.playsets.sorter`** (avoids circular imports when `sorter.py`, `whatif.py`, and `baseline.py` import from `mod_records` in Phase 2): import `_find_sccs` lazily inside the cycle-filtering helper.
   - Constants:
     - `MOD_RECORDS_FILENAME = "mod_records.json"`
     - `MOD_RECORDS_LOCK_FILENAME = "mod_records.json.lock"`
     - `SCHEMA_VERSION = 1`
     - `VALID_SOURCES = frozenset({"user", "steam", "patch"})`
     - `MAX_NOTES_LENGTH = 10_000`
     - `MAX_LINKS_PER_MOD = 200`
     - `DEFAULT_LOCK_TIMEOUT_SEC = 2.0`
     - `DEFAULT_LOCK_POLL_INTERVAL_SEC = 0.015`
     - `DEFAULT_PERMISSION_BACKOFF = (0.015, 0.030, 0.045, 0.060)`
   - Exceptions:
     - `ModRecordsUnavailableError(OSError)` — wraps all lock timeout, lockfile creation/acquisition, read, and write `OSError`s (`from exc`).
     - `ModRecordsSchemaError(ValueError)` — unsupported `schema_version > 1`.
     - `LinkCycleError(ValueError)` — carries `cycle_ids: tuple[str, ...]` and human-readable message naming the cycle.
   - Dataclasses:
     - `LoadAfterLink(target: str, source: Literal["user", "steam", "patch"] = "user", quote: str = "", mod_updated: int | None = None, target_updated: int | None = None)`
     - `ModRecordData(load_after: list[LoadAfterLink], dismissed: list[str], notes: str)`
     - `LoadedModRecords(records: dict[str, ModRecordData], acyclic_links: dict[str, tuple[str, ...]], cycle_edges: set[tuple[str, str]], warnings: list[str])`
     - `LinkMove(registry_id: str, mod_name: str, anchor_registry_id: str, anchor_mod_name: str, from_pos: int, to_pos: int)`
   - Placement & graph helpers:
     - `build_link_reachability(links: Mapping[str, Sequence[str]]) -> dict[str, set[str]]` — returns `{mod_id: set_of_transitive_targets}` for contradiction checks in `sorter.py` and `baseline.py`.
     - `enforce_links(items: Sequence[PlaysetItem], links: Mapping[str, Sequence[str]]) -> tuple[list[PlaysetItem], list[tuple[str, str]]]` — bottom-up fixed-point scan with `max_passes = len(result) + 1`, preserving relative order of multiple mods linked to the same target and returning `[(moved_mod_id, anchor_mod_id), ...]`.
     - `calculate_link_enforcement(items: Sequence[PlaysetItem], acyclic_links: Mapping[str, Sequence[str]] | None, descriptors: Mapping[str, ModDescriptor] | None = None) -> tuple[list[PlaysetItem], list[LinkMove]]` — pure calculation returning `(new_items, link_moves)` with 1-based enabled-mod `from_pos`/`to_pos` (dropping any zero-net-displacement entry) and resolving display names from `descriptors` (falling back to `registry_id` when `descriptors is None` or ID is absent). When `acyclic_links` is `None` or empty, returns a copy of `items` and `[]`.
   - `ModRecordStore`:
     - Constructor: `__init__(self, data_root: Path, *, read_only: bool = False, lock_timeout_sec: float = DEFAULT_LOCK_TIMEOUT_SEC, lock_poll_interval_sec: float = DEFAULT_LOCK_POLL_INTERVAL_SEC, permission_backoff: Sequence[float] = DEFAULT_PERMISSION_BACKOFF, sleep_fn: Callable[[float], None] = time.sleep)`
     - **Re-entrant cross-process lock (`_file_lock()`):**
       - Tracks owner thread and nesting depth per `ModRecordStore` instance so nested calls (e.g., `add_link` calling `_load_locked()` which calls quarantine) reuse the already-held OS handle instead of deadlocking.
       - Outside `read_only=True`, creates `self.data_root` (`mkdir(parents=True, exist_ok=True)`) before opening `<data_root>/mod_records.json.lock`.
       - Acquires in-process `threading.RLock()` and non-blocking OS byte-range lock (`msvcrt.locking(..., msvcrt.LK_NBLCK, 1)` on Windows, `fcntl.flock(..., fcntl.LOCK_EX | fcntl.LOCK_NB)` on POSIX).
       - Derives max attempts from attempt count (`max(1, int(math.ceil(lock_timeout_sec / lock_poll_interval_sec)))`) rather than `time.monotonic()` so an injected `sleep_fn` executes tests instantly without hot-spinning. Raises `ModRecordsUnavailableError` on exhaustion.
       - Never creates the lockfile in `read_only=True` mode; raises `PermissionError` on any mutating method.
       - Wraps remaining `OSError`s from lock/create/write operations in `ModRecordsUnavailableError(...) from exc`.
     - Transient `PermissionError` retry helper around reading `mod_records.json` (`encoding="utf-8-sig"`) and replacing via `atomic_write_json`, using `permission_backoff` and `sleep_fn`.
     - **Validation, per-field defaults, & safe race-free quarantine:**
       - `FileNotFoundError` → empty `LoadedModRecords` (no warning, no file created).
       - Any other `OSError` → raise `ModRecordsUnavailableError` (never quarantine).
       - `schema_version > 1` (int, not bool) → raise `ModRecordsSchemaError` (never quarantine).
       - Bad UTF-8, invalid JSON, non-`dict` root, invalid `schema_version` (`< 1`, bool, or non-int), non-`dict` `mods`:
         - In `read_only=True` mode: do not rename; return empty `LoadedModRecords` with warning.
         - When `not read_only`: acquire `_file_lock()` (re-entrant if already held), **re-read and re-validate** the file from disk. If the file is now missing, return empty `LoadedModRecords` with warning (already quarantined). If the file is now valid, return the freshly parsed result instead of quarantining it. Only if the bytes are *still* invalid, rename to `mod_records.json.corrupt.<UTC-timestamp>` (adding `-1`, `-2`, ... on collision) and return empty `LoadedModRecords` with warning.
       - **Per-record / per-field validation (never quarantines the whole file):**
         - Strip `mod_id` keys and `target` / `dismissed` IDs on load; ignore empty/`"vanilla"` keys and unknown keys on both records and link objects.
         - Non-`dict` mod record → drop record with warning.
         - Non-`str` `notes` → default to `""` with warning.
         - Non-`list` `dismissed` → default to `[]` with warning; drop non-`str`/empty items with warning.
         - Non-`list` `load_after` → default to `[]` with warning.
         - Inside `load_after`: `target` (stripped non-empty `str`, `!= mod_id`, `!= "vanilla"`) is required (otherwise drop entry with warning). Optional fields default gracefully: invalid/missing `source` → `"user"` (with warning if present and invalid), non-`str`/missing `quote` → `""`, non-int/bool/float/missing `mod_updated` / `target_updated` → `None`. Deduplicate by `target` (keeping first occurrence).
         - Limits (`MAX_NOTES_LENGTH`, `MAX_LINKS_PER_MOD`) are enforced **only on write**, never dropping existing over-limit data on read.
     - Public methods (every call reads fresh from disk and returns warnings):
       - `load() -> LoadedModRecords`
       - `load_acyclic_links_safe() -> tuple[dict[str, tuple[str, ...]], list[str]]` (fail-open wrapper returning `({}, [warning])` on `ModRecordsUnavailableError` / `ModRecordsSchemaError` / `OSError`)
       - `add_link(mod_id: str, target_id: str, *, source: str = "user", quote: str = "", mod_updated: int | None = None, target_updated: int | None = None) -> LoadedModRecords`
       - `remove_link(mod_id: str, target_id: str) -> tuple[bool, LoadedModRecords]`
       - `mark_link_checked(mod_id: str, target_id: str, *, mod_updated: int | None, target_updated: int | None) -> tuple[bool, LoadedModRecords]`
       - `set_notes(mod_id: str, notes: str) -> LoadedModRecords`
       - `delete_mod_and_inbound_links(mod_id: str) -> tuple[bool, LoadedModRecords]`
     - Empty-record pruning on save: omit any mod key where `not load_after and not dismissed and notes.strip() == ""`.

2. **Modify `.gitignore`**
   - Add:
     - `/mod_records.json`
     - `/mod_records.json.lock`
     - `/mod_records.json.corrupt.*`

3. **Modify `stellaris_codex/api/state.py`**
   - Instantiate `self.record_store = ModRecordStore(self.data_root, read_only=self.read_only)` in `CodexState.__init__`.
   - Extend `_sweep_stale_tmp_files()` to sweep `self.data_root.glob(".mod_records.json.*.tmp")` **independently** of the `if not self.cache_dir.is_dir(): return` early return (leaving `mod_records.json` and `mod_records.json.lock` untouched).
   - Add `def load_acyclic_links_safe(self) -> tuple[dict[str, tuple[str, ...]], list[str]]` delegating to `self.record_store.load_acyclic_links_safe()`.

4. **Extend `tests/test_api.py`**
   - Extend `test_codex_state_stale_tmp_cleanup_and_progress_transitions` to assert `.mod_records.json.x.tmp` in `data_root` is removed even when `cache_dir` does not exist, while `mod_records.json` and `mod_records.json.lock` remain untouched.

5. **Create `tests/test_mod_records.py`**
   - Unit tests for:
     - `enforce_links`: chain (`C -> B -> A`), multiple targets (`P -> [A, B]`), disabled/uninstalled targets ignored, already-lower stays lower, separators preserved, sibling relative order preserved independent of dict order, genuine **multi-pass convergence** (`[T, M, G]` with `M -> T`, `T -> G` → `[G, T, M]`, moving `(T, G)` then `(M, T)`), and **idempotence** (re-running `enforce_links` on its output yields zero moves).
     - `calculate_link_enforcement`: 1-based enabled-mod positions, display names, `descriptors=None` fallback to `registry_id`, `acyclic_links=None` returns unchanged copy and `[]`, zero-displacement filtering.
     - `build_link_reachability`: transitive closure on DAGs and empty/missing keys.
     - `ModRecordStore`:
       - `read_only=True` blocks writes with `PermissionError`, never creates lockfile, never quarantines corrupt files.
       - Missing `data_root` is created on first write; write-path `OSError` wrapped as `ModRecordsUnavailableError`.
       - UTF-8 BOM file loads cleanly.
       - `schema_version > 1` raises `ModRecordsSchemaError` without renaming or modifying disk.
       - Malformed JSON quarantines with collision suffix (`-1`, ...) under lock and returns empty payload + warning.
       - **Concurrent quarantine race:** two loads see corrupt bytes before either locks; loser re-reads and neither throws `ModRecordsUnavailableError` nor renames a freshly written valid file.
       - **`add_link` on a corrupt file** (nested re-entrant `_file_lock()`) quarantines the corrupt file and persists the new link on disk.
       - **Lock timeout:** exhausted poll count with fake `sleep_fn` raises `ModRecordsUnavailableError` instantaneously.
       - **Per-record validation:** minimal external `{"target": "mod/b.mod"}` defaults properly; unknown keys ignored; keys/targets `.strip()`ped and deduped; invalid `load_after` / non-dict record dropped with warning; over-limit notes/links kept on read and rejected on write.
       - **Both `PermissionError` retry paths** (read path and `os.replace` write path) tested with fake `sleep_fn` recording exact attempt counts and backoff sequence; persistent `OSError` raises `ModRecordsUnavailableError` without quarantining.
       - `load_acyclic_links_safe()` fails open with warning on unavailable/schema error.
       - Upsert preserves existing `source` and non-`None` timestamps; `mark_link_checked` updates timestamps; empty-record pruning on write.
       - `add_link` rejects self-links (`ValueError`), `"vanilla"`, >200 links, and cycles (`LinkCycleError` naming path); externally injected cycle is excluded from `acyclic_links` with warning, `cycle_edges` populated, and `enforce_links` produces **zero phantom moves**.
       - `set_notes` enforces `MAX_NOTES_LENGTH`.
       - `delete_mod_and_inbound_links` removes own record and inbound `load_after` / `dismissed` refs.
       - **Deterministic OS-lock two-writer test:** Writer A holds `_file_lock()` across its write; Writer B uses a **separate `ModRecordStore` instance** on another thread whose injected `sleep_fn` sets a `"B blocked"` `Event`; after A releases, both links persist.

---

## Verification

1. Run `pytest tests/test_mod_records.py -v` and confirm all pass.
2. Run `pytest tests/test_api.py -k stale_tmp -v`.
3. Run `ruff check stellaris_codex/playsets/mod_records.py stellaris_codex/api/state.py tests/test_mod_records.py tests/test_api.py`.
