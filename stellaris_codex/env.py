"""Cross-platform discovery of Stellaris game, user, and Steam Workshop paths."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.formats.vdf import parse_vdf
from stellaris_codex.model.types import GameVersionInfo, StellarisPaths
from stellaris_codex.runtime import is_frozen

STELLARIS_APP_ID = "281990"
_COMPAT_RE = re.compile(r"^v?(\d+)\.(\d+)")
# Groups are None where the author wrote a wildcard: "*", "v4.*", "v4.*.*"
_SUPPORTED_RE = re.compile(r"^v?(?:\*+(?:\.\*+)*|(\d+)\.(?:\*+|(\d+)\*?)(?:\.(?:\d+|\*+))?)$")


def read_game_version(game_dir: Path) -> GameVersionInfo | None:
    """Read Stellaris version metadata from `<game_dir>/launcher-settings.json`."""
    settings_path = game_dir / "launcher-settings.json"
    if not settings_path.is_file():
        return None
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    version = str(data.get("version") or "")
    raw_version = str(data.get("rawVersion") or "")
    compat = str(data.get("modsCompatibilityVersion") or "")
    if not (version or raw_version or compat):
        return None
    return GameVersionInfo(
        version=version,
        raw_version=raw_version,
        mods_compatibility_version=compat,
    )


def classify_supported_version(
    supported_version: str | None,
    compat_version: str | None,
) -> Literal["compatible", "older", "newer", "invalid", "unknown"]:
    """Classify a mod's `supported_version` against `modsCompatibilityVersion`."""
    if not supported_version or not supported_version.strip():
        return "unknown"
    if not compat_version or not compat_version.strip():
        return "unknown"

    compat_match = _COMPAT_RE.match(compat_version.strip())
    if not compat_match:
        return "unknown"
    c_major, c_minor = int(compat_match.group(1)), int(compat_match.group(2))

    sv_match = _SUPPORTED_RE.match(supported_version.strip())
    if not sv_match:
        return "invalid"
    # A wildcard part matches whatever the game has
    sv_major = int(sv_match.group(1) or c_major)
    sv_minor = int(sv_match.group(2) or c_minor)

    if (sv_major, sv_minor) == (c_major, c_minor):
        return "compatible"
    if (sv_major, sv_minor) < (c_major, c_minor):
        return "older"
    return "newer"


def default_data_root() -> Path:
    """Return the per-user folder for Codex's own data on this system."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "StellarisCodex"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "StellarisCodex"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "stellaris-codex"


def resolve_data_root(data_root: Path | None = None) -> Path:
    """Pick the data folder: given path > STELLARIS_DATA_ROOT > current project folder > per-user folder.

    The current folder counts only when it holds ``pyproject.toml`` or ``config.json``, so starting Codex
    from an unrelated folder does not scatter data there.
    """
    explicit = _resolve_override(data_root, "STELLARIS_DATA_ROOT", {}, "")
    if explicit is not None:
        return explicit.absolute()
    cwd = Path.cwd()
    if (cwd / "pyproject.toml").is_file() or (cwd / "config.json").is_file():
        return cwd
    return default_data_root()


def legacy_data_warning(data_root: Path) -> str | None:
    """Point out data in the current or the per-user folder when Codex picked the other one of the two."""
    cwd, user_folder = Path.cwd(), default_data_root()
    cwd_res, user_res, root_res = cwd.resolve(), user_folder.resolve(), data_root.resolve()
    if cwd_res == user_res or root_res not in (cwd_res, user_res):
        return None
    unused = user_folder if root_res == cwd_res else cwd
    if not any((unused / name).is_dir() for name in (".stellariscodex_cache", "playsets", "codex_patches")):
        return None
    return (
        f"{unused} holds Codex data that is not in use: Codex now keeps its data in {data_root}. "
        f'To use the other data, start Codex with --data-root "{unused}" or move the files.'
    )


def _load_config(config_path: Path | None, errors: list[str], data_root: Path | None = None) -> dict[str, Any]:
    candidates: list[Path] = []
    if config_path is not None:
        candidates.append(config_path)
    else:
        raw_candidates = [Path.cwd() / "config.json"]
        if data_root is not None:
            raw_candidates.append(data_root / "config.json")
        if not is_frozen():
            raw_candidates.append(Path(__file__).resolve().parent.parent / "config.json")
        seen: set[Path] = set()
        for cand in raw_candidates:
            try:
                resolved = cand.resolve()
            except (RuntimeError, OSError):
                continue
            if resolved not in seen:
                seen.add(resolved)
                candidates.append(cand)

    for candidate in candidates:
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    return data
                errors.append(f"Ignored {candidate}: it must hold a JSON object.")
            except (OSError, ValueError) as exc:  # ValueError covers bad JSON and bad UTF-8
                errors.append(f"Ignored {candidate}: {exc}")
                return {}
    return {}


def _get_windows_documents_dir() -> Path:
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_PERSONAL = 5 (My Documents)
            res = ctypes.windll.shell32.SHGetFolderPathW(0, 5, 0, 0, buf)
            if res == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def _get_steam_roots() -> list[Path]:
    roots: list[Path] = []
    if sys.platform == "win32":
        try:
            import winreg

            reg_locations = [
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ]
            for hive, subkey, value_name in reg_locations:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, value_name)
                        if val:
                            p = Path(val)
                            if p not in roots:
                                roots.append(p)
                except OSError:
                    continue
        except ImportError:
            pass
        for fallback in (Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Program Files\Steam")):
            if fallback not in roots:
                roots.append(fallback)
    elif sys.platform == "darwin":
        roots.append(Path.home() / "Library" / "Application Support" / "Steam")
    else:
        roots.extend(
            [
                Path.home() / ".local" / "share" / "Steam",
                Path.home() / ".steam" / "steam",
                Path.home() / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            ]
        )
    return [r for r in roots if r.is_dir()]


def _get_steam_library_folders(steam_root: Path) -> list[Path]:
    libraries: list[Path] = [steam_root]
    vdf_path = steam_root / "steamapps" / "libraryfolders.vdf"
    if not vdf_path.is_file():
        return libraries
    try:
        parsed = parse_vdf(vdf_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return libraries

    root_block = parsed.get("libraryfolders") or parsed.get("LibraryFolders") or {}
    if not isinstance(root_block, dict):
        return libraries

    for entry in root_block.values():
        if isinstance(entry, dict) and "path" in entry:
            lib_path = Path(str(entry["path"]))
            if lib_path.is_dir() and lib_path not in libraries:
                libraries.append(lib_path)
    return libraries


def _discover_steam_paths() -> tuple[Path | None, Path | None, Path | None, list[Path]]:
    """Return (game_dir, workshop_dir, appworkshop_acf, all_libraries)."""
    all_libraries: list[Path] = []
    for steam_root in _get_steam_roots():
        for lib in _get_steam_library_folders(steam_root):
            if lib not in all_libraries:
                all_libraries.append(lib)

    found_game: Path | None = None
    found_workshop: Path | None = None
    found_acf: Path | None = None

    for lib in all_libraries:
        steamapps = lib / "steamapps"
        if found_game is None:
            candidate_game = steamapps / "common" / "Stellaris"
            if candidate_game.is_dir():
                found_game = candidate_game
        if found_workshop is None:
            candidate_ws = steamapps / "workshop" / "content" / STELLARIS_APP_ID
            if candidate_ws.is_dir():
                found_workshop = candidate_ws
        if found_acf is None:
            candidate_acf = steamapps / "workshop" / f"appworkshop_{STELLARIS_APP_ID}.acf"
            if candidate_acf.is_file():
                found_acf = candidate_acf

    return found_game, found_workshop, found_acf, all_libraries


def _discover_user_dir(all_libraries: list[Path]) -> Path | None:
    if sys.platform == "win32":
        candidate = _get_windows_documents_dir() / "Paradox Interactive" / "Stellaris"
        return candidate if candidate.is_dir() else None
    if sys.platform == "darwin":
        candidate = Path.home() / "Documents" / "Paradox Interactive" / "Stellaris"
        return candidate if candidate.is_dir() else None

    # Linux native
    native = Path.home() / ".local" / "share" / "Paradox Interactive" / "Stellaris"
    if native.is_dir():
        return native
    # Proton compatdata fallback
    for lib in all_libraries:
        proton = (
            lib
            / "steamapps"
            / "compatdata"
            / STELLARIS_APP_ID
            / "pfx"
            / "drive_c"
            / "users"
            / "steamuser"
            / "Documents"
            / "Paradox Interactive"
            / "Stellaris"
        )
        if proton.is_dir():
            return proton
    return None


def _resolve_override(
    cli_val: Path | None,
    env_key: str,
    cfg: dict[str, Any],
    cfg_key: str,
) -> Path | None:
    if cli_val is not None:
        return Path(cli_val)
    env_val = os.environ.get(env_key)
    if env_val and env_val.strip():
        return Path(env_val.strip())
    cfg_val = cfg.get(cfg_key)
    if isinstance(cfg_val, str) and cfg_val.strip():
        return Path(cfg_val.strip())
    return None


def discover_paths(
    game_dir: Path | None = None,
    user_dir: Path | None = None,
    workshop_dir: Path | None = None,
    config_path: Path | None = None,
    data_root: Path | None = None,
) -> StellarisPaths:
    """Resolve Stellaris game, user, and Workshop paths with CLI > env > config > OS precedence.

    ``data_root`` only adds that folder's ``config.json`` to the places searched.
    """
    errors: list[str] = []
    cfg = _load_config(config_path, errors, data_root)

    explicit_game = _resolve_override(game_dir, "STELLARIS_GAME", cfg, "game_dir")
    explicit_user = _resolve_override(user_dir, "STELLARIS_USER", cfg, "user_dir")
    explicit_ws = _resolve_override(workshop_dir, "STELLARIS_WORKSHOP", cfg, "workshop_dir")

    resolved_game = explicit_game
    resolved_user = explicit_user
    resolved_ws = explicit_ws
    ws_from_sibling = False

    if resolved_ws is None and explicit_game is not None:
        sibling_ws = explicit_game.parent.parent / "workshop" / "content" / STELLARIS_APP_ID
        if sibling_ws.is_dir():
            resolved_ws = sibling_ws
            ws_from_sibling = True

    allow_host_steam_ws = not (explicit_game is not None and explicit_user is not None)

    steam_game: Path | None = None
    steam_ws: Path | None = None
    steam_acf: Path | None = None
    all_libraries: list[Path] = []

    if (
        resolved_game is None
        or resolved_user is None
        or (resolved_ws is None and allow_host_steam_ws)
    ):
        steam_game, steam_ws, steam_acf, all_libraries = _discover_steam_paths()

    if resolved_game is None:
        resolved_game = steam_game
        if resolved_game is None and sys.platform == "win32":
            for alt in (Path(r"C:\GOG Games\Stellaris"), Path(r"C:\XboxGames\Stellaris\Content")):
                if alt.is_dir():
                    resolved_game = alt
                    break

    if resolved_user is None:
        resolved_user = _discover_user_dir(all_libraries)

    if resolved_ws is None and allow_host_steam_ws:
        resolved_ws = steam_ws

    if resolved_game is None:
        errors.append("Stellaris game_dir could not be discovered.")
    elif not resolved_game.is_dir():
        errors.append(f"Stellaris game_dir does not exist: {resolved_game}")

    if resolved_user is None:
        errors.append("Stellaris user_dir could not be discovered.")
    elif not resolved_user.is_dir():
        errors.append(f"Stellaris user_dir does not exist: {resolved_user}")

    if resolved_ws is not None and not resolved_ws.is_dir():
        errors.append(f"Stellaris workshop_dir does not exist: {resolved_ws}")

    appworkshop_acf: Path | None = None
    if resolved_ws is not None and resolved_ws.is_dir():
        candidate_acf = resolved_ws.parent.parent / f"appworkshop_{STELLARIS_APP_ID}.acf"
        if candidate_acf.is_file():
            appworkshop_acf = candidate_acf
    if (
        appworkshop_acf is None
        and allow_host_steam_ws
        and explicit_ws is None
        and not ws_from_sibling
        and steam_acf is not None
        and steam_acf.is_file()
    ):
        appworkshop_acf = steam_acf

    game_version: GameVersionInfo | None = None
    if resolved_game is not None and resolved_game.is_dir():
        game_version = read_game_version(resolved_game)

    return StellarisPaths(
        game_dir=resolved_game,
        user_dir=resolved_user,
        workshop_dir=resolved_ws,
        appworkshop_acf=appworkshop_acf,
        game_version=game_version,
        errors=errors,
    )
