"""Time a cold and a warm Stellaris Codex start on this machine without touching the real cache.

The script copies the repo's ``playsets/`` into a fresh temp data root, lets ``CodexState`` build every
layer manifest from scratch (cold), then starts again on the populated cache (warm). Nothing is written
to the game dir, the Paradox user dir or the repo's own ``.stellariscodex_cache/``.

Usage:
    python tools/agent/measure_index_timing.py            # cold + warm, temp data root deleted afterwards
    python tools/agent/measure_index_timing.py --keep     # keep the temp data root for a later warm run
    python tools/agent/measure_index_timing.py --warm-only --data-root <dir built by a previous run>
"""

from __future__ import annotations

import argparse
import ctypes
import shutil
import sys
import tempfile
import time
from ctypes import wintypes
from dataclasses import replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

import stellaris_codex.api.state as state_mod  # noqa: E402
from stellaris_codex.env import discover_paths  # noqa: E402


def _memory_mb() -> tuple[float, float]:
    """Return (peak working set MB, current working set MB); (nan, nan) where Windows APIs are unavailable."""
    if sys.platform != "win32":
        return float("nan"), float("nan")

    class _PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("a", ctypes.c_size_t),
            ("b", ctypes.c_size_t),
            ("c", ctypes.c_size_t),
            ("d", ctypes.c_size_t),
            ("e", ctypes.c_size_t),
            ("f", ctypes.c_size_t),
        ]

    pmc = _PMC()
    pmc.cb = ctypes.sizeof(_PMC)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    if not k32.K32GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        return float("nan"), float("nan")
    return pmc.PeakWorkingSetSize / 1e6, pmc.WorkingSetSize / 1e6


def _timed(label: str, paths, data_root: Path) -> None:
    real_build = state_mod.build_or_load_layer_manifest
    real_resolve = state_mod.resolve_world_index
    calls: list[tuple[str, float, int, str]] = []

    def build(cache_dir, layer_key, root_path, archive_path, force_rebuild=False):
        started = time.perf_counter()
        manifest, warns = real_build(cache_dir, layer_key, root_path, archive_path, force_rebuild)
        calls.append((layer_key, time.perf_counter() - started, len(manifest.files), manifest.source_kind))
        return manifest, warns

    def resolve(layers, **kwargs):
        started = time.perf_counter()
        world_index = real_resolve(layers, **kwargs)
        calls.append(("__resolve__", time.perf_counter() - started, len(world_index.conflicts), ""))
        return world_index

    state_mod.build_or_load_layer_manifest = build
    state_mod.resolve_world_index = resolve
    try:
        started = time.perf_counter()
        state = state_mod.CodexState(paths=paths, data_root=data_root, force_rebuild=False)
        total = time.perf_counter() - started
    finally:
        state_mod.build_or_load_layer_manifest = real_build
        state_mod.resolve_world_index = real_resolve

    builds = [c for c in calls if c[0] != "__resolve__"]
    resolve_secs = sum(c[1] for c in calls if c[0] == "__resolve__")
    world_index = state.world_index
    peak, rss = _memory_mb()
    print(f"\n=== {label} ===")
    print(f"total CodexState(): {total:.2f} s | manifests {sum(c[1] for c in builds):.2f} s over {len(builds)} layers | resolve {resolve_secs:.2f} s")
    print(
        f"manifest entries {sum(c[2] for c in builds)} | layers {len(world_index.layers)} | active files {len(world_index.active_files)} "
        f"| objects {world_index.object_count} | conflicts {len(world_index.conflicts)}"
    )
    print(f"memory: peak working set {peak:.0f} MB, now {rss:.0f} MB")
    print("slowest layers:")
    for key, secs, nfiles, kind in sorted(builds, key=lambda c: -c[1])[:10]:
        desc = state.descriptor_map.get(key)
        print(f"  {secs:7.2f} s  {nfiles:6d} files  [{kind}] {(desc.name if desc else key)[:60]}")
    cache = data_root / ".stellariscodex_cache"
    files = [p for p in cache.glob("*.json")] if cache.is_dir() else []
    print(f"cache: {len(files)} files, {sum(p.stat().st_size for p in files) / 1e6:.1f} MB")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-root", type=Path, default=None, help="Existing data root for --warm-only (its manifests are rewritten)")
    parser.add_argument("--warm-only", action="store_true", help="Skip the cold build (needs --data-root)")
    parser.add_argument("--keep", action="store_true", help="Keep the temp data root instead of deleting it")
    args = parser.parse_args()

    paths = discover_paths()
    if paths.game_dir is None or paths.user_dir is None:
        print("Stellaris game dir or user dir not found; pass config.json or CLI-equivalent env vars.")
        return 1

    # No Workshop dir means no descriptor sync into the user dir. read_only=True would also stop the
    # manifest cache from being written, and the warm run needs that cache.
    paths = replace(paths, workshop_dir=None)

    temp_root: Path | None = None
    if args.data_root is not None:
        data_root = args.data_root
    else:
        temp_root = Path(tempfile.mkdtemp(prefix="stellaris-codex-timing-"))
        data_root = temp_root
        if (REPO / "playsets").is_dir():
            shutil.copytree(REPO / "playsets", data_root / "playsets")

    try:
        if not args.warm_only:
            cache = data_root / ".stellariscodex_cache"
            if cache.exists():
                shutil.rmtree(cache)
            _timed("COLD START (empty cache)", paths, data_root)
        _timed("WARM START", paths, data_root)
    finally:
        if temp_root is not None and not args.keep:
            shutil.rmtree(temp_root, ignore_errors=True)
        elif temp_root is not None:
            print(f"\ntemp data root kept: {temp_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
