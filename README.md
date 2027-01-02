# Codex: Stellaris

**Codex: Stellaris** is a local, load-order-aware mod manager and Clausewitz conflict inspector for *Stellaris*. It lets you organize mods into named playsets with Mod Organizer 2–style collapsible section separators, sync your active load order safely to the Paradox Launcher, import Steam Workshop collections, and inspect exact file-level and object-level conflicts across your entire load order.

## Quick Start

**Windows:** Download the file ending in `Setup.exe` from the newest release on the [Releases page](https://github.com/ozzifan/codex-stellaris/releases) (under **Assets**) and run it. You don't need Python, Git or administrator rights. Codex then opens in your web browser. Windows may warn you first, because the installer is not code-signed yet: see [Windows Installer](#windows-installer) for the steps.

**Linux and macOS:** Run it from source with Python 3.11 or newer: see [Source Installation](#source-installation).

This is a release candidate, so please read the safety notes below before you click **Apply to Paradox**.

> [!IMPORTANT]
> **Safety Notes Before Writing to Game Files**
> - **Close Stellaris and Paradox Launcher** before clicking **Apply to Paradox**, **Sync Workshop**, or deploying/undeploying patch mods. The process guard blocks writes (and skips automatic startup/re-index Workshop descriptor sync) when running processes are detected and fails closed if process inspection fails.
> - **Backups:** The first time Codex starts its server it makes one automatic backup of `launcher-v2.sqlite`, `dlc_load.json`, the `.mod` files in your `mod` folder, and its own playsets, in the `backups` folder of its data folder (outside your Stellaris user folder). Use **Back up now** in the **Backups…** window (top-bar power menu) to make more. Deleted playsets go to a recycle bin there. This is a release candidate, so a copy of your own is still a good idea. On every apply, **Codex: Stellaris** also preserves a never-overwritten `.codex.orig.bak` alongside up to 10 rolling timestamped backups next to the launcher files (using SQLite's backup API for WAL safety). See [Backups and Restoring](#backups-and-restoring).
> - **Steam Workshop Descriptor Sync (`<user_dir>/mod/ugc_<id>.mod`):** On startup, re-index, and manual **Sync Workshop**, Codex creates missing `ugc_<id>.mod` descriptors for installed Workshop mods (preserving existing valid descriptors and user hand-edits such as `supported_version` overrides). Orphaned `ugc_<id>.mod` files are pruned **only** when their target points inside your Workshop content folder, the Workshop folder is absent on disk, **and** `appworkshop_281990.acf` does not list the item in `WorkshopItemsInstalled` (or in `NeedsDownload`/`NeedsUpdate` when present as blocks); historical `WorkshopItemDetails`-only entries do not block pruning (local `.mod` and `codex_patch_*.mod` descriptors are never pruned). Before any `ugc_<id>.mod` is overwritten or pruned, the original is copied to `<data_root>/backups/workshop_sync/<UTC timestamp>/` (outside `mod/`, newest 10 folders kept); if the backup cannot be written, that file is left untouched and a warning is shown.
> - **Do not expose `--host 0.0.0.0` on untrusted networks.** By default the server binds to `127.0.0.1` and enforces a loopback `Host` allowlist. Binding to `0.0.0.0` exposes unauthenticated write endpoints to your local network (DNS-rebinding `Host` protection stays active for loopback, your machine hostname, local interface IPs, and any `--allow-host` names). When browsing from another device over LAN, **Launch Stellaris** and **Open in Steam** open on the machine running Codex (use **Open in Browser** on the remote device to view Workshop pages locally).
> - **Smart Merge (Experimental):** Always review the merged text before saving. Smart Merge groups contiguous `if`/`else_if`/`else` chains, preserves `#` comments, and falls back to the **Raw Clausewitz Editor** whenever non-contiguous repeated keys would change statement order.

---

## Features

- **Simple / Advanced Mode Toggle:** Switch between **Simple** and **Advanced** mode from the top bar (defaults to **Advanced** when patch mods exist and **Simple** otherwise, persisted in browser storage). **Simple** hides the analysis tabs (**Conflicts & Overrides**, **Patch Builder**, **Validate**, **Catalog**) and conflict/VFS clutter while keeping load-order management, `"always load after"` links, Steam description suggestions, **Resume**, and **Refresh mods**.
- **Campaign Resume Picker (`campaign_records.json`) & Save-Game Content Check (`save_content.py`):** Click **Resume** in the top bar to browse recent Stellaris campaigns with current-playset diff counts (`+N / -M / reordered`), `probably_renamed`, `version_mismatch`, and missing/ambiguous mod warnings. Applying to Paradox records the active playset in `campaign_records.json`; drifted recorded orders and `.sav` fallbacks restore non-destructively into reusable campaign playsets (`source: "campaign"`), and **Restore & Launch** writes `<user_dir>/continue_game.json` and launches `stellaris.exe --continuelastsave` with pre-flight guards and partial-failure reporting. Use **Check against save** in **Load Order** or **Mod Inspector** to scan a `.sav` archive's `gamestate` for enabled mod object IDs (with an always-visible caveat that flags, variables, modifiers, and technologies are not checked and zero matches never proves a mod is safe to remove). All `.sav` files are opened strictly read-only and never modified.
- **Playsets & MO2-Style Separators:** Create, duplicate, reorder, and filter named playsets (`playsets/<slug>.json`; each mod can appear only once per playset) with collapsible, color-coded section separators, an inline **Add Mod** picker (inserting into a targeted section or before trailing Codex patches), and a keyboard-accessible right-click context menu (**Open in Steam**, **Open in Browser**, **Copy Workshop ID**, **Always load after...** / **Always load before...**, load-order & section actions).
- **Finalize Playset & Frozen Mod Store (`frozen_mods/`):** Click **Finalize** next to the playset selector to snapshot all enabled Workshop mods and deployed Codex patches into a deduplicated, hard-linked store (`<data_root>/frozen_mods/`), record the installed *Stellaris* version, and lock load-order edits (notes, separators, and renaming stay editable; un-finalize unlocks edits and can switch every frozen mod to its installed version in the same step). Switch individual rows between **Live Workshop / Live Patch** and previously frozen versions from the Load Order view, view unique vs. uncompressed disk usage and delete unreferenced snapshots in **Backups… → Frozen Mods**, and restore exact pinned versions through **Campaign Resume**. See [Finalizing a Playset & Frozen Mods](#finalizing-a-playset--frozen-mods).
- **Mod Records & `"Always Load After"` Links (`mod_records.json`):** Attach durable per-mod notes and `"always load after"` links across playsets via row pick mode or the **Mod Inspector** drawer (with `Updated — check again` Steam update alerts and **Mark checked**). Cached Steam Workshop descriptions are parsed on demand to surface opt-in **Suggested Links** (`N tip(s)` chips on Load Order rows, **Accept** / **Reject** in the drawer), cycle-conflict warnings, and read-only **Load-Order Advice** without ever moving mods automatically. Linked mods automatically stay below their enabled targets on playset saves, activations, **Apply to Paradox**, **Flip Order…**, **What-If**, **Fix Late Deps**, and patch deployments—with one-click **Remove link** / **Manage links** toasts on direct drag violations and honest feedback when filename or `FIOS` rules still decide conflicts.
- **Playset Snapshots, Undo & Side-by-Side Compare Builder:** Automatic ring-buffer JSON snapshots (`playsets/.snapshots/<slug>/`, up to 25 per playset with 10-second `auto_edit` coalescing and named manual checkpoints), 1-click **Undo** / **Restore**, and a two-pane **Side-by-Side Compare & Staging Builder** between any two playsets or snapshots—featuring relative-order filtering (`Only in Left`, `Order Differs`, `Added to Stage`), multi-select order-preserving drag-and-drop into exact rows or MO2 section separators, `Stage Missing →` and `Align →` neighbor placement, 30-step in-memory Undo/Reset, a live **Diff Summary** (`Moved`, `Added`, `Removed`, `Toggled`) toggle, and atomic **Create & Load Playset** that saves and activates the merged result while inheriting conflict-acceptance and validation-ignore triage from the target playset's current `.triage/<slug>.json` sidecar (including when staging from a historical snapshot of that playset).
- **One-Click Dependency Auto-Fixer:** Fixpoint minimal-movement topological sorter (`Minimal (Auto)`, `Move Requirements Up`, `Move Dependents Down`) that resolves late `.mod` dependencies (including normalized and token-Jaccard matches), preserves separators and deployed Codex patches, previews What-If conflict deltas before applying, and saves a `pre_fix_deps` snapshot automatically.
- **Safe Paradox Launcher Sync:** Import from and apply directly to `dlc_load.json` and `launcher-v2.sqlite` with:
  - Automatic `.codex.orig.bak` (never overwritten) plus rolling timestamped backups before any write (using `sqlite3.Connection.backup()` for WAL safety).
  - A **running-process safety guard** (via `psutil`, failing closed on error) that blocks writes (`409 Conflict`) while `stellaris.exe`, `Paradox Launcher.exe`, `dowser.exe`, or Proton/Wine equivalents are running.
  - A **remembered launcher playset**: Codex stores the launcher's ID in `playsets/<slug>.json`, so a rename carries over. If a launcher playset only shares the name, **Apply to Paradox** asks before replacing its mod list. **Restore & Launch** never asks and creates a separate launcher playset instead.
  - A `PRAGMA table_info` **schema guard** that verifies expected `launcher-v2.sqlite` tables and columns before touching the database. A `launcher-v2.sqlite` that can't be read (damaged, or locked by another program) is refused the same way, with a message naming the file. It never stops Codex from starting: on a first start, Codex imports your load order from `dlc_load.json` instead and shows a warning.
  - **Direct Executable vs. Paradox Launcher Registration:** **Apply to Paradox** writes every enabled mod (including newly synced `ugc_<id>.mod` Workshop mods and local `codex_patch_*.mod` patches) directly to `dlc_load.json` for immediate **Launch → Direct Executable** (`stellaris.exe`) play without opening Paradox Launcher. Mods not yet scanned into `launcher-v2.sqlite` are reported in `skipped_unregistered_mods` so users launching via **Paradox Launcher / Launch via Steam** know to open Paradox Launcher once to register them.
- **Steam Workshop Descriptor Sync, Metadata & Collection Import:** Automatic startup/re-index and on-demand (**Sync Workshop**) `ugc_<id>.mod` descriptor synchronization in `<user_dir>/mod/` (supporting both loose `descriptor.mod` and legacy `.zip`/`.bin` Workshop archives while preserving hand-edits and pruning only ACF-confirmed unsubscriptions), cached Steam Workshop HTTP metadata lookup, Steam Workshop collection import by URL or ID, and `appworkshop_281990.acf` staleness detection (`Stale Download` badges).
- **Paradox & Irony JSON Import/Export:** Import existing Paradox Launcher playsets or Irony Mod Manager JSON exports, and export playsets for sharing.
- **Two-Tier Conflict Inspector & Acceptance Triage:** Models both Tier 1 file-path overrides and Tier 2 Clausewitz object-level overrides (`FIOS`, `FIOS_TRUNCATE`, `LIOS`, `MERGE`, `DUPL`, `LOCA_REPLACE`, `LOCA_ORDINARY`, `REPLACE_PATH`, `LOAD_ORDER`) with ordered provenance timelines, on-demand unified/side-by-side diffs, **Winning Mod** / **Overridden Mod** filters, clickable **Category Chips**, multi-token search across mod names and paths, per-playset fingerprint-bound **Conflict Acceptance** (stored beside your playsets in `playsets/.triage/<slug>.json`, and re-surfacing automatically when the winning or overridden mods change) (single, checkbox-selected, and bulk-filtered **Accept** / **Unaccept** with inline **Undo** and **Show Accepted**), an **Expected** badge and **Expected Only** filter for conflicts whose winning mod declares every mod it overrides as a dependency (a hint that the override is intended, not a check that nothing is lost; bulk-accept them with **Accept All Matching Filter**), guarded **Flip Order…** dry-run impact previews on Tier 1 `LOAD_ORDER` rows (applying requires ticking an override when the move breaks a declared `.mod` dependency or crosses a `replace_path`, and saves an Undo snapshot first), **Hide Patched** filtering, and `Patched` / `Accepted` status badges.
- **Multi-Patch Mod Builder & Deployer:** Create multiple independent local patch mods (`codex_patches/`) backed by a local Git repository, resolve conflicts in 1 click or via side-by-side manual merge, and deploy safely into your Stellaris `mod/` directory.
- **Validate & What-If Sandbox:** Audit active playsets for health issues (including `error.log` mod attribution and optional `.mod` dependency hints), triage disabled mods with `.mod` + cached Steam confirmation signals, run on-demand **Script Impact** static breakage analysis across active mod overrides, dismiss known Baseline Health or Script Impact findings with evidence-bound **Ignore** / **Show Ignored** triage (respected read-only by `--validate --strict`), and simulate load-order changes in a strictly read-only What-If sandbox.
- **English Encyclopedia (Catalog) & Pop-Out Tech Whiteboard:** Browse load-order-resolved game objects across 10 curated categories plus generic folders with resolved English tooltips, on-demand stat/modifier parsing, 1-click **Send to Patch**, and a dedicated pop-out **Tech Whiteboard** (`/?view=tech-whiteboard`) for dragging technologies across Tier columns and rewiring prerequisites into patch mods.
- **Automatic Vanilla Version Snapshots (`vanilla_snapshots/`):** After startup or **Re-index**, Codex captures a compact (~20 MB) self-contained `.zip` snapshot of the installed *Stellaris* build in `<data_root>/vanilla_snapshots/` in the background (without reading binary textures/audio or blocking the UI). View captured versions, `script_documentation` status, and delete older builds inside the **Backups…** window; the currently installed build is kept automatically.
- **Zero-Node End-User Runtime:** Ships with a pre-built production web UI in `stellaris_codex/static/` so Python-only users can run the app without Node.js.

---

## Multi-Patch Mod Builder & Deployer

Codex: Stellaris lets you resolve Tier 1 and Tier 2 conflicts into one or more local patch mods without ever modifying third-party Workshop mods:

- **1-Click & Side-by-Side Manual Merge:** From any conflict's diff drawer, pick a target patch (or create one inline) and click **Take Left** / **Take Right** to copy the winning layer, or open **Manual Merge / Edit** to combine both layers side-by-side with an optional `target_filename` override. (Object-level new-file patching is guarded on `MERGE`/`DUPL`/`REPLACE_PATH`/`FIOS_TRUNCATE` folders — including `common/solar_system_initializers`, where a new file can truncate later files and remove other systems.)
- **Field-Level 3-Way Smart Merge (Experimental — always review the merged text before saving):** Opening **Manual Merge / Edit** on supported Tier 2 (`LIOS` / `FIOS`) object conflicts runs a 3-way (when a Vanilla base layer exists) or 2-way depth-1 Clausewitz field merge via `GET /api/conflicts/{conflict_id}/merge-preview`—auto-merging non-conflicting changes (`auto_left`, `auto_right`, and `auto_both` union for contiguous repeatable keys), keeping `if`/`else_if`/`else` chains intact and preserving `#` comments, highlighting modify-vs-modify conflicts, locking `required` keys (such as `id` in `events/`), surfacing local `@var` collisions, and preserving `@var` definitions from both mods via `extra_source_layers`. Blocks with non-contiguous repeated keys around other statements, as well as `MERGE`, `DUPL`, `REPLACE_PATH`, `FIOS_TRUNCATE` (`common/solar_system_initializers`), `common/defines`, `common/scripted_variables`, `localisation/*`, or Tier 1 file conflicts, fall back cleanly to the **Raw Clausewitz Editor** with a reason banner.
- **Deterministic Stellaris Materialization:**
  - **`LIOS` / `FIOS` Filename Ordering:** Automatically generates ASCII-winning filenames (`~zz_codex_<slug><ext>` for `LIOS`, `!00_codex_<slug><ext>` for `FIOS`), escalating `~` or `!` prefixes against competing mods. If a `LIOS` conflict involves a non-ASCII leading filename, Codex surfaces the blocking relative path (`HTTP 409`) so you can resolve via a Tier 1 full-file override.
  - **Syntax Wrappers:** Groups `common/defines/` keys into `NGroup = { ... }`, emits per-namespace `namespace = <ns>` headers in `events/`, and writes UTF-8 BOM + `l_english:` files under `localisation/replace/`.
  - **`@var` & Binary Asset Preservation:** Transitively extracts file-scoped `@var` definitions referenced by copied Clausewitz blocks (splitting conflicting `@var` values into separate files), and copies binary Tier 1 assets (`.dds`, `.wav`, `.mesh`, etc.) byte-for-byte via `blobs/<entry_id>.bin`.
- **Git History, Revert & Restore:** Every patch creation, edit, and conflict resolution is committed to `<data_root>/codex_patches/` (with `.deploy_state.json` gitignored so the tree stays clean). Inspect commit diffs, revert individual commits, or restore a single patch or the entire workspace tree from the **Git History** sub-tab.
- **Staleness Badges & Re-save with Current Rule:** Patch Builder compares each entry against your active playset and folder rules, surfacing badges for drifted sources, missing mods/objects, changed folder rules, and legacy untracked entries (**Source not tracked**). When a folder rule changes to another object-patchable rule, an explicit **Re-save with current rule** button updates the entry's rule and recomputes its target filename while preserving editor edits.
- **Auto-Disable Patches on Missing Source Mods:** When any tracked non-vanilla source mod of an enabled Codex patch is disabled, removed, or uninstalled (including after **Re-index**, **Sync Workshop**, or post-deploy re-index), Codex automatically disables the patch in your active playset without deleting deployed files or touching other playsets, shows an amber warning toast (noting remaining active dependencies on combo patches), allows explicit manual re-enable, and keeps **Undo** working for both the mod and the patch.
- **Safe `.codex_managed` Deployment & Paradox Launcher Registration:**
  - Deploying writes `user_dir/mod/codex_patch_<slug>/` (marked with `.codex_managed`) and `codex_patch_<slug>.mod` using a Windows-safe 3-step swap, refuses to touch unmanaged mod folders, and blocks deploy/undeploy (`HTTP 409`) while Stellaris or Paradox Launcher is running.
  - **Direct Executable vs. Paradox Launcher Registration (`dlc_load.json` vs. `launcher-v2.sqlite`):** `Apply to Paradox` immediately writes all enabled `mod/ugc_<id>.mod` and `mod/codex_patch_<slug>.mod` entries into `dlc_load.json` (ready for **Launch → Direct Executable**), while `launcher-v2.sqlite` only registers mods after Paradox Launcher itself scans `<user_dir>/mod/`. If `Apply to Paradox` reports unregistered mods (`skipped_unregistered_mods` — newly synced Workshop descriptors or newly deployed local patches) and you prefer launching via **Paradox Launcher / Launch via Steam**, open Paradox Launcher once so it registers them, close it, and click **Apply to Paradox** once more.

---

## Validate & What-If Sandbox

The **Validate** tab provides diagnostics and simulation before you commit changes to your playset or Paradox Launcher. It never writes game or launcher files; the only things it saves are inline **Disable** and **Enable** changes to your active playset (`playsets/<slug>.json`), your **Ignore** choices in `playsets/.triage/<slug>.json`, per-playset `error.log` baselines in `playsets/.error_baselines/<slug>.json`, and the versioned vanilla script-documentation context cache in `.stellariscodex_cache/`:

- **Baseline Health Audit:** Scores your active playset (`0–100` health score) across dependencies (with version-suffix & token-Jaccard normalization so optional `.mod` `dependencies` hints don't emit false errors), missing/shadowed mods, `replace_path` clobbers, silent `vanilla_wins` `FIOS` overrides, `solar_system_initializer_truncation` warnings when truncated files leave systems lost, major/minor `supported_version` gaps, unpublished Codex patches, drifted patch sources in Codex patches enabled in the active playset (`patch_source_changed` warnings), unregistered local mods, and cached `user_dir/logs/error.log` mod attribution (filtering duplicate-key, descriptor, and saved-empire-design noise plus Tier-2 overridden blocks). When a `Last Run` or `Pinned Baseline` exists for the playset (and the load order matches `dlc_load.json`), mods with **new** active errors promote to `warning` severity (`-2` health score each, capped at `-40`) and include a **View in Error Log** button that jumps directly to that mod. Eligible cards also include per-finding **Ignore** / **Un-ignore** and **Show Ignored** triage bound to evidence hashes and inline **Disable** with an **Undo** toast; jumping across tabs via **View Conflicts**, **Patch Builder**, or **View in Error Log** keeps a **`← Back to {Tab}`** button.
- **Error Log Diff (`Advanced` Mode):** Automatically archives a deduplicated **Last Run** baseline of `<user_dir>/logs/error.log` in `playsets/.error_baselines/<slug>.json` right before **Apply to Paradox**, **Launch**, or **Restore & Launch** (even in **Simple** mode, with zero UI clutter). *Tip:* starting Stellaris via Codex (**Launch** / **Resume**) — or clicking **Apply to Paradox** between external Steam/Launcher runs — ensures each session's `error.log` is archived before the next launch overwrites it. In **Validate → Error Log**, compare the latest log against **Last Run**, an optional **Pinned Baseline** (`Pin Current Log` / `Update Pin` / `Clear Pin` — blocked while Stellaris/Launcher runs, with a confirmable prompt when the log is stale vs `dlc_load.json` or your active load order), or **Show All**, and switch between **Deduped** (default, collapsing entries sharing mod, file path, and leading `[file:line]` tag after comparison and filtering, with summed `×N` counts and expandable rows) and **Raw**. Errors are grouped into **Active Mod Errors** (with inline **Inspect** and **Disable**), **Vanilla / Unattributed Knock-On Errors**, and **Already Overridden by Winning Mod / Patch** (collapsed by default), with **Show Unchanged**, staleness warnings (including truncated-baseline warnings), digits-collapsed fuzzy-match indicators, and a filtered-noise footer. *(After upgrading from a release that misattributed `in file: " file: common/...` entries under `"`, re-pin once to clear the one-time resurface.)*
- **Disabled-Mod Triage:** Scans and caches disabled/unlisted mods on demand into `Blocked`, `Conflict`, `Caution`, and `Clean` risk tiers—separating gameplay collisions (`common/`, `events/`, `interface/`, `localisation/replace/`) from non-gameplay asset overlaps and combining `.mod` version checks with signals from the cached Steam Workshop description (`Mentions this version`, `Author Warning`, `No Workshop details`, `Stale`). Click anywhere on a card (or press Enter) to open its **Mod Inspector** drawer, or use the per-card **Enable** button and toolbar **Enable Selected (N)** action to enable mods directly in your active playset with an **Undo** toast.
- **Read-Only What-If Sandbox:** Simulates adding disabled mods (`Bottom`, `Top`, or `Target #`), disabling active mods, or reordering layers using the real `resolve_world_index` engine—reporting new/resolved conflicts, winner changes, and audit deltas without mutating any saved playset or Paradox file until you explicitly click **Apply Simulation to Playset**.
- **Script Impact Analyzer:** On-demand, epoch-cached static analyzer (`validate/script_impact.py`) that scans active mod overrides for broken script references—missing reachable `inline_script` targets and technology references (`missing_reference`), Tier-1 shadowed definitions still called by surviving scripts (`broken_reference`), dropped `set_country_flag`/`set_variable`/chained-event producers (`dropped_producer`), and overridden dependencies (`overridden_dependency`)—with grouped `affected_mod -> winning_mod` override summaries, expandable `relpath:line` call-site snippets, and evidence-bound **Ignore** / **Show Ignored** triage.
- **Script Documentation Check:** On-demand, epoch-cached checker (`validate/script_docs.py`, `validate/script_check.py`) that compares active mod scripts against Stellaris's `logs/script_documentation/` (`effects.log`, `triggers.log`, `scopes.log`) plus vanilla and active-mod scripted effects/triggers—learning vanilla effect/trigger block containers, expanding `inline_script` invocations, flagging unknown/misplaced names and UTF-8 BOMs, warning when logs are older than the installed game executable, and clearly noting that it checks names only (not scopes, values, or changed behaviour). Also callable directly as a standalone Python function (`check_mod_script_docs`) without starting the server.
- **Game Update Report & Migration Rules:** Unified **Game Update** sub-tab under **Validate** joining four factual signals per mod (never declaring a mod "safe" or "compatible"): **Changed Vanilla Overlaps** between any two captured vanilla snapshots with on-demand `Old Vanilla → New Vanilla` and `New Vanilla → Mod` unified diffs, **Migration Rules** powered by the bundled `4.6.json` pack (83 curated 4.x rules) plus optional user packs placed in `<data_root>/knowledge/*.json`, cached **Script Docs** counts, and **Error Log** counts with deep links to each tab.

---

## English Encyclopedia (Catalog) & Interactive Tech Whiteboard

The **Catalog** tab turns your active playset's resolved `WorldIndex` into a searchable, load-order-aware English encyclopedia without forcing a cold cache rebuild:

- **Curated Categories & Generic Folders:** Browse 10 curated categories (Technologies, Traditions, Ascension Perks, Civics & Origins, Traits, Buildings, Districts, Edicts & Decisions, Ship Sizes, Relics & Modifiers) plus all other indexed `common/*` and `events/` folders, filtered by search text, winning mod, or **Overridden Only**.
- **On-Demand Entity Inspector:** Click any entry to view its resolved English name/description (respecting `LOCA_ORDINARY` vs. `localisation/replace/` `LOCA_REPLACE` precedence), parsed stats (with `@var` resolution), depth-1 formatted modifiers, full layer provenance timeline, collapsible raw Clausewitz source, and **Send to Patch...** (which extracts referenced `@var` definitions and computes the winning `LIOS`/`FIOS` filename server-side).
- **Interactive Pop-Out Tech Whiteboard (`/?view=tech-whiteboard`):** Open the full-screen whiteboard from the Catalog toolbar or any technology's inspector drawer (`&tech=<id>` for focused subgraph mode):
  - Drag-and-drop technology cards across dynamic **Tier 0..N** and **Untiered** columns (or use each card's accessible Tier selector).
  - View interactive SVG Bezier prerequisite/unlock curves and toggle prerequisites in **Rewire Prereqs** mode with instant cycle rejection (`OR`/`NOR` complex prerequisite blocks are safely locked for prerequisite rewiring while still allowing Tier edits).
  - Save all pending layout changes directly to any Codex patch mod in one atomic Git commit via `POST /api/patches/{slug}/tech-layout` using surgical `rewrite_tech_block` edits.

---

## How Stellaris Overrides Work

Understanding *why* a mod wins in Stellaris determines whether you can fix a conflict by dragging mods in your load order or whether you need a compatibility patch. Stellaris resolves mods in **two tiers**:

### Tier 1: Virtual File System (Load Order & `replace_path`)

1. **Same Relative File Path (`LOAD_ORDER`):** If two mods ship the exact same relative file path (for example, `common/defines/00_defines.txt`), the mod loaded **later** (higher load-order index / lower in the list) completely overwrites the earlier file. **Reordering fixes Tier 1 file conflicts.**
2. **`replace_path` (`REPLACE_PATH`):** A mod's `.mod` descriptor can declare `replace_path = "common/buildings"`, which suppresses all vanilla and earlier-mod files in that folder. Only files from that mod (and mods loaded after it) survive.

### Tier 2: Clausewitz Object Resolution (ASCII Filename Sorting)

When two mods use **different filenames** inside the same folder (for example, `common/buildings/mod_a.txt` and `common/buildings/mod_b.txt`) and define the same top-level object ID (such as `building_research_lab_1`), **load order does not decide the winner**. Instead, Stellaris sorts filenames in **ASCII order** (`0-9`, `A-Z`, `_`, `a-z`) and applies the folder's rule:

In folders where every block is named after its type (such as `weapon_component_template` in `common/component_templates/`), the object ID is the block's `key` or `name` field.

- **`LIOS` (Last In, Only Served):** Most `common/` folders (buildings, technologies, civics, districts, edicts, defines, etc., plus `common/traits` on Stellaris 4.6+ or when the game version is unknown). The **last** filename in ASCII order (`z_` beats `a_`) wins for that object ID. In `common/technology` and `common/governments/authorities`, fields the last file leaves out keep their earlier value.
- **`FIOS` (First In, Only Served):** Folders such as `events/`, `common/component_templates/`, `common/scripted_variables/`, and `common/traits/` (before Stellaris 4.6). The **first** filename in ASCII order (`00_` beats `zz_`) wins for that object ID.
- **`FIOS_TRUNCATE` (First In, Truncates on Duplicate):** `common/solar_system_initializers/`. Files load in ASCII order, and when a later file defines a system ID that an earlier file already defined, Stellaris stops reading the rest of that later file and drops every system after the duplicate. Use full-file overrides under the original paths to change winners, or copy lost systems into a file whose name sorts last (for example `common/solar_system_initializers/~zz_restore.txt`) to restore them without changing any winner.
- **`MERGE` (Additive Merge):** Folders where blocks with the same key are merged additively across files rather than one overwriting the other (`common/on_actions`, `common/country_limits/ownership_limits`, and `common/random_names/base`).
- **`DUPL` (Duplicate Allowed):** Folders where duplicate definitions are permitted or handled independently by the engine (`common/name_lists`, `common/diplo_phrases`, `common/strategic_resources`, `common/terraform`).
- **Localisation (`LOCA_ORDINARY` vs. `LOCA_REPLACE`):** Ordinary `localisation/**/*_l_english*.yml` keys (including files placed directly under `localisation/` or in custom subfolders) do not follow reliable filename `LIOS` (smallest UTF-8 byte sequence wins), whereas files under `localisation/replace/` and `localisation/english/replace/` load afterward using `LIOS` and reliably override standard keys.

> **When does reordering fix a conflict?**
> Reordering only changes the outcome for **Tier 1** (`LOAD_ORDER` / `REPLACE_PATH`) conflicts where mods share the exact same file path or `replace_path`. For **Tier 2** (`LIOS` / `FIOS` / `FIOS_TRUNCATE`) conflicts across different filenames, reordering your playset has no effect—the winner is determined by ASCII filename sorting, so resolving the conflict requires a patch mod or filename adjustment. (For `FIOS_TRUNCATE` in `common/solar_system_initializers/`, renaming a file earlier truncates later files instead of safely winning; use a full-file override or copy lost systems into a `~zz_` file instead.)

---

## Requirements & Installation

### Windows Installer

For 64-bit Windows. You don't need Python, Node.js, Git or administrator rights.

1. Open the [GitHub Releases](https://github.com/ozzifan/codex-stellaris/releases) page. Under the newest release, open **Assets** and download `Codex-Stellaris-<version>-Setup.exe`. (A release without this file is older than the installer.)
2. *Optional:* check that the download is intact. Download `SHA256SUMS.txt` too, open PowerShell in your download folder, run the command below, and compare the result with the text in that file (capital and small letters don't matter):

   ```powershell
   Get-FileHash .\Codex-Stellaris-<version>-Setup.exe -Algorithm SHA256
   ```

3. Run the Setup file. The installer is not code-signed yet, so Windows may show a "Windows protected your PC" box. If you downloaded the file from the page above, click **More info → Run anyway**.
4. Choose whether you want a desktop shortcut (on by default) and the `codex-stellaris` command in your user `PATH` (off by default), then finish the setup.
5. Codex opens in your default browser, and its icon appears near the clock (maybe under the **^** arrow).

If **Smart App Control** is turned on in Windows 11, it can block apps that are not code-signed without offering **Run anyway**. In that case, use the source installation below.

**Good to know**

- **Tray icon & web power menu:** Right-click the tray icon for **Open Codex**, **Open Data Folder**, **Open Backup Folder**, **View Log**, and **Quit** (which lets a change that is still being saved finish first). You can also open **Backups…**, **Restart Codex** or **Shut Down Codex** from the power icon menu in the top bar (restart and shut down are localhost only and blocked while indexing). Closing the browser tab does not stop Codex. Starting it a second time opens the running copy instead of another server.
- **Updating:** Open the power icon menu in the top bar and click **Check for updates** (manual and offline by default — checks GitHub Releases including beta pre-releases). When a newer installer is available, click the **Update available** link, quit Codex, and run the newer Setup file. Your data is kept.
- **Uninstalling:** Use **Settings → Apps → Installed apps**. This removes the app and its shortcuts, but keeps your playsets, patches, records, backups (`backups/`, `backup_settings.json`), and logs in `%LOCALAPPDATA%\StellarisCodex`.
- **Moving from a source copy:** The installed app keeps its own data, so playsets from a source copy don't show up in it by themselves. To bring them over before you make new ones in the installed app, close both, then copy `playsets`, `codex_patches`, `mod_records.json`, and `campaign_records.json` (those that exist) from the source copy's data folder to `%LOCALAPPDATA%\StellarisCodex`. To keep your backups too, also copy `backups` (but not `backup_settings.json`, which records paths in the old folder); the installed app then finds the existing first backup instead of making another. See [Where Codex Keeps Its Data](#where-codex-keeps-its-data).
- **Where things are:** The app is in `%LOCALAPPDATA%\Programs\Codex Stellaris` (along with `install_meta.json`, which records the installed version, commit SHA, channel, and build timestamp for the power menu), and the log is `%LOCALAPPDATA%\StellarisCodex\logs\codex.log`. MinGit (`2.56.1.2`) is included for Patch Builder.

### Source Installation

For Linux, macOS, development, or if you prefer Python on Windows. You need:

- **Python:** 3.11 or newer
- **Git:** required for the Patch Builder, which keeps all patches in one local Git repository
- **Optional (UI development only):** Node.js 20+ and npm (only needed if you modify `web/`)

`pip` installs the rest, as declared in `pyproject.toml`: `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`, `psutil>=5.9`, and `packaging>=23`, plus `pytest>=8.0` and `ruff>=0.8` for development (`[dev]`).

**Updating a git checkout:** Open the top-bar power menu and click **Check for updates** (manual and offline by default). When on a clean `main` checkout with no `pyproject.toml` dependency changes, click **Update now** to run a fast-forward merge from `origin/main` and restart automatically. If dependencies changed, update manually: run `git pull`, then `pip install -e .`, then restart Codex. If Codex files changed since the server started, the power menu shows a restart notice instead of **Up to date**.

Download the code, then install it in editable mode:

```bash
git clone https://github.com/ozzifan/codex-stellaris.git
cd codex-stellaris
pip install -e .
```

Or include test dependencies for development:

```bash
pip install -e ".[dev]"
```

If you want to rebuild the frontend bundle from `web/`:

```bash
cd web
npm install
npx tsc --noEmit
npm run build
```

---

## Usage

**Installed on Windows:** Open **Codex Stellaris** from the Start menu.

**Installed from source:** Start **Codex: Stellaris** and open the web UI in your default browser:

```bash
codex-stellaris
# (alias: stellaris-codex) or directly from the repo root:
python run.py
```

You can also run it as a Python module:

```bash
python -m stellaris_codex
```

### CLI Flags

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--check` | `false` | Verify paths, descriptors, active playset, and conflict counts without starting the server (read-only) |
| `--validate` | `false` | Run baseline health audit and disabled-mod triage read-only and print summary counts without starting the server |
| `--strict` | `false` | With `--validate`, exit with code `2` if any baseline `error` findings are reported |
| `--rebuild` | `false` | Force rebuild of the incremental layer manifest cache |
| `--no-open` | `false` | Start the server without opening the web UI in the default browser |
| `--host` | `127.0.0.1` | Bind host address |
| `--allow-host` | loopback/local | Additional `Host` header(s) allowed on LAN/wildcard binds (repeatable; `*` disables `Host` checking) |
| `--port` | `8765` | Bind port (auto-picks the next available port in a 50-port range if busy) |
| `--game-dir` | auto | Override the Stellaris game installation directory |
| `--user-dir` | auto | Override the Paradox Interactive Stellaris user data directory |
| `--workshop-dir` | auto | Override the Steam Workshop `281990` content directory |
| `--data-root` | see below | Directory where Codex stores `playsets/`, `mod_records.json` (plus `mod_records.json.lock`), `campaign_records.json`, `backups/`, `vanilla_snapshots/`, `backup_settings.json`, and `.stellariscodex_cache/` |
| `--target-version` | `auto` | Override target Stellaris compatibility version (e.g. `4.6` or `auto`) |

The Windows system-tray launcher (`Codex Stellaris.exe`) only accepts `--smoke` for isolated verification and does not expose `--host` or `--allow-host`.

### Where Codex Keeps Its Data

Codex uses the first of these folders for its playsets, patches, records, cache, `backups/` (unless you choose another backup folder), `backup_settings.json`, `runtime.json` (active tray server PID/URL), and `logs/` (`logs/codex.log` for the tray launcher), and prints the choice at every start:

1. `--data-root`
2. The `STELLARIS_DATA_ROOT` environment variable
3. The folder you start it from, if that folder holds `pyproject.toml` or `config.json` (so starting from a clone of this repository keeps the data in the clone)
4. One folder per user: `%LOCALAPPDATA%\StellarisCodex` on Windows, `~/Library/Application Support/StellarisCodex` on macOS, `$XDG_DATA_HOME/stellaris-codex` or `~/.local/share/stellaris-codex` on Linux

Earlier versions always used the folder you started from. Codex never moves data. When rule 3 or 4 picked the folder and the other one of the two also holds Codex data, for example because you just added a `config.json`, it says so at the start and in the web UI, where **Don't show again** hides the notice in that browser. Start it with `--data-root <that folder>`, or move the files, to use that data.

For installed Windows builds, the install folder (`%LOCALAPPDATA%\Programs\Codex Stellaris`) is not a supported config location — keep `config.json` in `%LOCALAPPDATA%\StellarisCodex`.

### Backups and Restoring

Codex keeps its backups in one folder, `backups` inside the data folder by default. Open **Backups…** from the power icon in the top bar to see them, or use **Open Backup Folder** there or in the tray menu.

- **First-run backup:** the first time Codex starts its server with your Stellaris user folder found, it copies `launcher-v2.sqlite` (with SQLite's online backup API, opened read-only), `dlc_load.json`, the top-level `.mod` files in your `mod` folder, its `playsets` folder (with history and conflict decisions), `mod_records.json`, `campaign_records.json`, and (when present) `tracked_patches.json` and `tracked_patches/` into a `<UTC time>_first-run` folder. It does this once. `--check` and `--validate` never make one. If that backup is later deleted, the Backups window says so instead of making a new one.
- **Back up now:** makes a `<UTC time>_manual` folder with the same contents. Codex never deletes these. The window shows each backup's size.
- **Recycle bin:** deleting a playset first copies it, with its history and triage file, to `recycle-bin/` in the backup folder. If that copy fails, the playset is not deleted. Remove entries with **Delete forever** or **Empty recycle bin**.
- **Choosing another folder:** type or paste a full path in the Backups window. Codex refuses folders inside your Stellaris user folder or its own `playsets` folder, checks that it can write there, and saves the choice in `backup_settings.json` in the data folder. Earlier backups are not moved. Workshop sync's own backups stay in `backups/workshop_sync/` in the data folder.
- **Not backed up:** `codex_patches/`, `vanilla_snapshots/`, `frozen_mods/`, the cache, and logs.

To restore, close Codex, the Paradox Launcher and Stellaris first. Every backup folder has a `README.txt` with these steps:

1. **Launcher files:** delete `launcher-v2.sqlite-wal` and `launcher-v2.sqlite-shm` in your Stellaris user folder if they are there (a leftover `-wal` file can damage a restored database), then copy `stellaris-user/launcher-v2.sqlite` and `stellaris-user/dlc_load.json` back.
2. **Mod descriptors:** copy the `.mod` files you want from `stellaris-user/mod/` back into your `mod` folder.
3. **A playset:** copy `<name>.json` back into the data folder's `playsets` folder under the same file name (in a dated backup it is in `codex/playsets/`; in a recycle-bin entry it is in `playsets/`), only if no playset with that name exists. Don't rename it: the name is also stored inside the file. Copy `.snapshots/<name>/`, `.triage/<name>.json`, and `.error_baselines/<name>.json` from the same folder with it if you want its history, conflict decisions, and saved `error.log` baselines.

### Finalizing a Playset & Frozen Mods

Before starting a long campaign, click **Finalize** next to the playset selector to freeze every enabled Steam Workshop mod and deployed Codex patch (other local mods stay live):

- **Preview & lock:** The confirmation dialog runs a dry-run preview showing how many mods and patches will be frozen, how many are already pinned, estimated disk size, any missing mods blocking Finalize, and the installed *Stellaris* version to record. While copying, a live progress bar inside the dialog shows mod count, bytes copied, and the current mod (falling back to an indeterminate `"Preparing snapshot…"` state before start or if polling pauses). Once finalized, the toggle turns green (**Finalized**), and adding/removing mods, reordering, toggling enable state, or changing pins is locked. Separators, notes, and renaming stay editable.
- **Un-finalizing:** Click **Finalized** to unlock edits. The checkbox **Also switch … to Live**, on by default, moves every frozen mod and patch to its installed version, including Workshop updates since the freeze. Clear it to keep the frozen versions, for example for a small edit during a campaign; re-finalizing then freezes only items that are not yet pinned.
- **Set All to Live:** This button in the Load Order toolbar does the same for a playset that is already un-finalized but still has frozen mods. Mods without an installed copy stay frozen. A snapshot is saved first, so **Undo** brings the frozen versions back, and the frozen snapshots stay on disk. Click **Apply to Paradox** to use the change in the game.
- **Per-mod version picker:** On Load Order rows, Workshop mods and Codex patches with snapshots show a compact selector to switch between **Live Workshop / Live Patch** and any saved frozen snapshot (showing **Snapshot missing** if the backing folder is gone).
- **Files created:**
  - `<data_root>/frozen_mods/<key>/<digest12>/` — deduplicated snapshot store using hard links across identical files (`ugc_<workshop_id>` for Workshop mods, `patch_<slug>` for deployed Codex patches).
  - `<data_root>/frozen_mods_settings.json` — optional custom folder location configured from **Backups… → Frozen Mods** (changing it is blocked while snapshots exist).
  - `<data_root>/frozen_launch_guard.json` — persisted list of frozen descriptors skipped during launcher SQLite registration.
  - `<user_dir>/mod/codex_frozen_*.mod` — materialized descriptors written for pinned mods and patches when you click **Apply to Paradox** or **Restore & Launch**. Those two actions also remove any `codex_frozen_*.mod` the applied playset does not use (its snapshot stays in the frozen mod store), so it cannot hide the live mod with the same name. Descriptor scans ignore these files so they do not appear as duplicate mods.
- **Default launch & Update Launcher workflow:** **`Launch Stellaris → Direct Executable`** (`EXE`, top/default option) starts `stellaris.exe` directly from `dlc_load.json`, which already includes all mods, patches, and `codex_frozen_*.mod` descriptors. Because Paradox Launcher only registers Codex-created `.mod` files when it scans `<user_dir>/mod/`, **`Launch Stellaris → Update Launcher`** opens the launcher so it can register them into `launcher-v2.sqlite`. When **Apply to Paradox** skipped any frozen item, clicking **`Update Launcher`** prompts you to **close Paradox Launcher without clicking Play, then click Apply to Paradox again**. **Campaign Resume** also stays available.
- **Forking a single Workshop mod (`<user_dir>/mod/<local_slug>/`):** Open any installed Workshop mod in **Mod Inspector** and click **Fork Locally…** to make a true, editable local copy (extracting `.zip`/`.bin` archives to loose files) with `<user_dir>/mod/<local_slug>.mod` omitting `remote_file_id` so Workshop sync leaves it alone. Codex swaps the fork into the active playset at the same index when un-finalized (keeping `enabled`, `note`, accepted conflicts, and a `pre_fork` undo snapshot), copies `notes`/`load_after`/`dismissed`, **copies** (without moving) other mods' `load_after` links so other playsets keep their order, and tracks the upstream Workshop ID in `mod_records.json` (`upstream_workshop_id`, `upstream_registry_id`, `upstream_updated`, `forked_at`) so **Upstream updated** badges appear when the author updates. Active forks stand in for their upstream in patch staleness, auto-disable, dependency checks, and expected-conflict labels. Local forks are not frozen by **Finalize**.
- **Whole-file overrides in Patch Builder:** Open **Override Whole File…** from **Mod Inspector** or **Add Whole File from Mod…** from **Patch Builder** to copy any text or binary file (`32 MB` text / `256 MB` binary cap) into a Codex patch as a `tier="file"` (`LOAD_ORDER`) override at its exact original path (useful for `MERGE` and `FIOS_TRUNCATE` folders). Existing files require explicit replacement confirmation.
- **Pin sources & Upstream Diff (`codex_patches/<slug>/upstream/`):** Native patch entries store UTF-8 upstream baselines in `codex_patches/<slug>/upstream/<entry_id>.txt` (2 MB cap; binary files store SHA-256 only; never deployed). Use **Pin Sources** on native patches with untracked entries to pin today's installed upstream text (honestly labeled `pinned on <date>` or `pinned from frozen copy on <date>`), mark entries `new in this patch`, and enable missing-source auto-disable protection. Click **View Upstream Diff** on any pinned entry to inspect **Old Upstream → New Upstream** diffs and optionally **Re-pin to Current Upstream**.
- **Tracked External Mods (`<data_root>/tracked_patches.json`):** For local patch mods maintained outside `codex_patches/`, expand **Tracked External Mods** in **Patch Builder** and click **Track Local Mod** to pin one or more source files without modifying the external mod folder. Tracked external mods receive the same staleness badges, upstream diffs, missing-source auto-disable protection, and checkbox override support as native patches.
- **In-place edit warning:** Frozen snapshots share unchanged files via hard links to save disk space. Do not edit files directly inside `<data_root>/frozen_mods/`, or other snapshots sharing that inode will also change.
- **Game-version drift & Steam Beta rollback:** If *Stellaris* updates past the version recorded on a finalized playset, an amber warning banner appears in the top bar. To roll back on Steam: **Steam → Library → Right-click Stellaris → Properties → Betas** and select the matching branch.
- **Managing snapshots:** Open **Backups… → Frozen Mods** from the power menu to inspect unique vs. uncompressed disk usage, change the store location (when empty), open the folder, or delete unreferenced snapshots. Deletion is blocked whenever a snapshot is referenced by any playset, Undo snapshot, recycle-bin entry, campaign record, or `dlc_load.json`, or while *Stellaris* or Paradox Launcher is running.

### Configuration & Path Discovery Precedence

**Codex: Stellaris** resolves `game_dir`, `user_dir`, and `workshop_dir` in the following order (highest priority first):

1. **CLI flags:** `--game-dir`, `--user-dir`, `--workshop-dir`
2. **Environment variables:** `STELLARIS_GAME`, `STELLARIS_USER`, `STELLARIS_WORKSHOP`
3. **`config.json`:** Placed in the current working directory, the data folder, or the repository root (searched in that order). Copy `config.example.json` to `config.json` and edit the paths:
   ```json
   {
     "game_dir": "D:\\Steam\\steamapps\\common\\Stellaris",
     "user_dir": "C:\\Users\\YourName\\Documents\\Paradox Interactive\\Stellaris",
     "workshop_dir": "D:\\Steam\\steamapps\\workshop\\content\\281990"
   }
   ```
   A `config.json` that cannot be read is ignored; Codex prints why when it starts and shows it in the web UI.
4. **Cross-platform OS & Steam auto-discovery:**
   - **Windows:** Reads Steam install paths from the Windows Registry and `libraryfolders.vdf`, checks GOG (`C:\GOG Games\Stellaris`) and Xbox (`C:\XboxGames\Stellaris\Content`) fallbacks, and resolves the Documents folder via `SHGetFolderPathW`.
   - **macOS:** Checks `~/Library/Application Support/Steam` and `~/Documents/Paradox Interactive/Stellaris`.
   - **Linux:** Checks `~/.local/share/Steam`, `~/.steam/steam`, Flatpak Steam, native `~/.local/share/Paradox Interactive/Stellaris`, and Proton `compatdata/281990` prefixes.

---

## Architecture

```text
run.py / stellaris_codex/__main__.py
  ├── cli.py                 # CLI argument parser & Uvicorn launcher
  ├── runtime.py             # Source vs. frozen (PyInstaller) path & MinGit resolution
  ├── tray.py                # Windows system-tray launcher, mutex & rotating logs
  ├── env.py                 # Cross-platform path & game version discovery
  ├── frozen_refs.py         # Pure frozen_ref format, key parsing & reverse-mapping helpers
  ├── frozen_mods.py         # Deduplicated frozen mod/patch store, descriptors & launch guard
  ├── model/types.py         # Core dataclasses (ModDescriptor, Playset, ConflictRecord, etc.)
  ├── formats/               # Parsers & sync: descriptor.py, workshop_sync.py, clausewitz.py, localisation.py, vdf.py
  ├── playsets/              # store.py, saves.py, save_content.py, mod_records.py, steam_suggestions.py, triage.py, paradox_sync.py, steam_api.py, diff.py, sorter.py
  ├── index/                 # rules.py, vfs.py, cache.py, resolver.py (Tier 1 & Tier 2 engine)
  ├── catalog/               # loca.py, categories.py, parser.py, tech_tree.py (Encyclopedia & Tech Whiteboard)
  ├── patch/                 # entry_builder.py, materializer.py, smart_merge.py, workspace.py, deploy.py (Git-backed Patch Builder & Smart Merge)
  ├── validate/              # rules.py, baseline.py, error_log.py, candidates.py, whatif.py, script_impact.py, script_docs.py, script_check.py (Audit, Error Log Diff, What-If, Script Impact & Script Docs)
  ├── api/app.py             # FastAPI app, security middleware & SPA static serving
  ├── api/routers/           # REST endpoints
  └── static/                # Pre-built Vite/React/Tailwind production bundle
packaging/                   # Windows PyInstaller spec & Inno Setup installer script
tools/packaging/             # Reproducible Windows bundle & installer build script
web/                         # React + TypeScript + Tailwind frontend source
tests/                       # Pytest unit and FastAPI integration suite
```

---

## First-Run Performance, Limitations & Tested Platforms

- **Cold vs. Warm Startup:** The first run builds per-layer JSON manifests in `.stellariscodex_cache/` under `--data-root` (parsing `.txt` definitions and English `.yml` localisation while lazily deferring SHA-256 hashing of binary `.dds`/`.wav` assets until an actual file-level collision occurs). Subsequent startups reuse the cached manifests and finish in seconds.
- **Localisation Scope:** The Catalog and Entity Inspector index English localisation (`localisation/**/*_l_english*.yml` and English `localisation/replace/`). Non-English localisation files are not parsed.
- **Tested Platforms:** Primarily developed and verified on Windows 11 with Python 3.13 (CI tests Python 3.11 and 3.13) and Node.js 20+.

---

## Development & Testing

Run the Python unit and API test suite:

```bash
pytest -v
```

Type-check and build the React/TypeScript frontend into `stellaris_codex/static/`:

```bash
cd web
npx tsc --noEmit
npm run build
```

Run a read-only smoke check against your local Stellaris installation:

```bash
python run.py --check
```

---

## License & Acknowledgements

- **Architecture:** See [ARCHITECTURE.md](ARCHITECTURE.md) for the full module layout, data flow, and threading model.
- **License:** Released under the [MIT License](LICENSE).
- **Trademarks & Affiliation:** See [NOTICE.md](NOTICE.md). *Stellaris* and the *Clausewitz* engine are trademarks and copyright of Paradox Interactive AB. **Codex: Stellaris** is an unofficial, non-affiliated fan tool.
- **Prior Art & Acknowledgements:** Inspired by **Irony Mod Manager** and the **Stellaris Wiki (Modding)** community documentation on FIOS, LIOS, Additive Merge, and `replace_path` semantics. The Script Documentation Check also draws ideas and adapted MIT-licensed algorithms from [**DrukhalManager**](https://github.com/Dukko/DrukhalManager) — see [NOTICE.md](NOTICE.md) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Authorship & Review:** Project direction, design decisions, and review by **ozzifan**. Authored by **Gemini 4 Neon**. External design and code review by **GLM 5.4**. Public-release readiness review and fixes by **Claude Opus 5.5**.
