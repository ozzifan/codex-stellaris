# Security Policy

## Local-Server Threat Model

**Codex: Stellaris** runs a local FastAPI web server on `127.0.0.1:8765` by default. Because it reads and writes Paradox Launcher files (`dlc_load.json`, `launcher-v2.sqlite`, and `<user_dir>/continue_game.json`), synchronizes Steam Workshop `ugc_<id>.mod` descriptors, and deploys patch mods to your local `<user_dir>/mod/` directory, it includes:

- **Host allowlist:** restricts accepted `Host` headers to `127.0.0.1`, `localhost`, and `[::1]` by default to prevent DNS-rebinding attacks. When bound to `0.0.0.0` or `::`, DNS-rebinding protection remains active for loopback, the machine's hostname, and local network interface IPs; pass `--allow-host <hostname>` to authorize additional custom hostnames (avoid `--allow-host '*'`, which disables `Host` checking).
- **CSRF guard:** mutating `/api/*` requests verify same-origin headers, reject `Sec-Fetch-Site: cross-site`, and require `X-Codex-Request: 1`.
- **Safe Workshop descriptor sync & ACF-verified pruning:** automatic startup/re-index sync (skipped in read-only mode or when Stellaris/Paradox Launcher is running) and `POST /api/steam/sync-workshop` write `<user_dir>/mod/ugc_<id>.mod` atomically while preserving valid existing descriptors and user hand-edits, validating that archive paths remain inside their Workshop item directory, and skipping non-mod tool folders. Orphaned `ugc_<id>.mod` files are pruned only when their target resolves inside `workshop_dir`, the Workshop item folder is absent on disk, and `appworkshop_281990.acf` confirms the item is no longer subscribed (pruning is skipped completely if `workshop_dir` or `appworkshop_281990.acf` is unavailable or unparseable, and local `.mod` / `codex_patch_*.mod` descriptors are never modified or pruned). Any `ugc_<id>.mod` is first copied to `<data_root>/backups/workshop_sync/<UTC timestamp>/` (outside `mod/`, newest 10 kept) before being overwritten or pruned; if that backup fails the file is skipped with a warning, and the backup folder is reported as `backup_dir` in the sync response.
- **Zero credentials & conservative SQLite scope:** Codex never prompts for, stores, or transmits Steam API keys, OAuth tokens, or user credentials, and never inserts synthetic rows into `launcher-v2.sqlite`'s `mods` table (newly synced Workshop descriptors and local patches are written directly to `dlc_load.json` for `Direct Executable` launch).
- **Do not expose `--host 0.0.0.0` on untrusted networks:** binding to a non-loopback interface exposes unauthenticated write endpoints to anyone who can reach that port on your network.

## Reporting a Vulnerability

Please open a private security advisory on GitHub (`https://github.com/ozzifan/codex-stellaris/security/advisories/new`) or contact **ozzifan** via GitHub rather than posting exploit details in a public issue before a fix is available.
