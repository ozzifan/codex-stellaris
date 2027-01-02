# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec producing a dual-EXE shared-runtime bundle for Codex: Stellaris."""

from pathlib import Path

REPO_ROOT = Path(SPECPATH).resolve().parents[1]
ICON_PATH = REPO_ROOT / "packaging" / "windows" / "codex.ico"

common_datas = [
    (str(REPO_ROOT / "stellaris_codex" / "static"), "stellaris_codex/static"),
    (str(REPO_ROOT / "stellaris_codex" / "knowledge"), "stellaris_codex/knowledge"),
    (str(ICON_PATH), "packaging/windows"),
]

common_hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "pystray._win32",
    "packaging.version",
]


def _dedupe_toc(entries):
    seen = set()
    result = []
    for entry in entries:
        key = entry[0]
        if key not in seen:
            seen.add(key)
            result.append(entry)
    return result


tray_a = Analysis(
    [str(REPO_ROOT / "packaging" / "windows" / "tray_entry.py")],
    pathex=[str(REPO_ROOT)],
    binaries=[],
    datas=common_datas,
    hiddenimports=common_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

cli_a = Analysis(
    [str(REPO_ROOT / "run.py")],
    pathex=[str(REPO_ROOT)],
    binaries=[],
    datas=common_datas,
    hiddenimports=common_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

tray_pyz = PYZ(tray_a.pure)
cli_pyz = PYZ(cli_a.pure)

tray_exe = EXE(
    tray_pyz,
    tray_a.scripts,
    [],
    exclude_binaries=True,
    name="Codex Stellaris",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(ICON_PATH),
)

cli_exe = EXE(
    cli_pyz,
    cli_a.scripts,
    [],
    exclude_binaries=True,
    name="codex-stellaris",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    icon=str(ICON_PATH),
)

merged_binaries = _dedupe_toc(list(tray_a.binaries) + list(cli_a.binaries))
merged_zipfiles = _dedupe_toc(list(tray_a.zipfiles) + list(cli_a.zipfiles))
merged_datas = _dedupe_toc(list(tray_a.datas) + list(cli_a.datas))

coll = COLLECT(
    tray_exe,
    cli_exe,
    merged_binaries,
    merged_zipfiles,
    merged_datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="codex-stellaris",
)
