> [!WARNING]
> **Release candidate: for testing, not yet for everyday use.**
> Codex: Stellaris can write to your Paradox launcher files (`launcher-v2.sqlite` and `dlc_load.json`) when you click **Apply to Paradox**, and to your `mod` folder when you deploy a patch. When it starts or re-indexes, it also adds `ugc_<id>.mod` entries for your installed Workshop mods and removes the ones for mods you have unsubscribed from (the same files the Paradox launcher manages). It backs up the launcher files and any `ugc_<id>.mod` it is about to overwrite or remove (to `backups/workshop_sync/` in its data folder, keeping the newest 10) before changing them, and from this version it also makes a first backup of your launcher files and playsets for you when it first starts (see **Backups…** in the power menu). Because this is a release candidate, please still make your own copy of:
> - your Stellaris user folder's `launcher-v2.sqlite` and `dlc_load.json`
> - any playsets you care about
>
> Close Stellaris and the Paradox launcher before applying changes; the app refuses to write while they are running.

## Installing
- **Windows:** Download `Codex-Stellaris-{{VERSION}}-Setup.exe` (below) and optionally verify it against `SHA256SUMS.txt`. It installs per-user under `%LOCALAPPDATA%\Programs\Codex Stellaris` (no admin prompt), includes the system-tray launcher, `codex-stellaris.exe` CLI, and bundled MinGit for Patch Builder, and leaves `%LOCALAPPDATA%\StellarisCodex` untouched on upgrade or uninstall. Because the installer is not yet code-signed, Windows Defender SmartScreen may warn — click **More info → Run anyway** after checking the SHA-256 hash.
- **Linux, macOS, and source installs:** Follow [Requirements & Installation](https://github.com/ozzifan/codex-stellaris/blob/{{TAG}}/README.md#requirements--installation) in the README. Before you change anything, `codex-stellaris --check` does a read-only test run against your game.

## What's changed in {{VERSION}}
{{CHANGES}}

The full history is in [CHANGELOG.md](https://github.com/ozzifan/codex-stellaris/blob/{{TAG}}/CHANGELOG.md).

## How to help test
Reports are very welcome in the [Issues](https://github.com/ozzifan/codex-stellaris/issues) tab, especially about:
1. **Your real modlist:** do the conflict results match what you see in game?
2. **Unusual setups:** Windows mods on another drive or a network share, Linux/Proton, a non-default user folder.
3. **Apply to Paradox:** does the launcher show the right mods and order afterwards? (Back up first, as above.)
4. **Patch Builder and Smart Merge:** does a patch you build load and behave in game?

When reporting, please include:
- your operating system
- your Stellaris version
- what you did, what you expected, and what happened
- any error text

## Credits
- Project direction, design decisions and review by **ozzifan**.
- Authored by **Gemini 4 Neon**.
- External design and code review by **GLM 5.4**.
- Public-release readiness review and fixes by **Claude Opus 5.5**.

*Stellaris* is a trademark of Paradox Interactive AB. This project is not affiliated with or endorsed by Paradox Interactive.
