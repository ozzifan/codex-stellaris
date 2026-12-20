"""Compare the conflict resolver's winner with the one the game itself reported in ``logs/error.log``.

For last-file-wins folders the engine logs
``[game_singleobjectdatabase.h:170]: Object with key: X already exists, using the one at  file: F``
once per duplicate, so the last such line for a key names the file the game actually used. The script
matches each of those keys to the resolver's conflict record and reports how often both agree, overall,
per folder and for alternative file-ordering rules. Keys whose files changed since the log was written
are counted as drift and skipped.

By default it copies the repo's ``.stellariscodex_cache/`` and ``playsets/`` to a temp data root so the
real cache is never rewritten. Nothing is written to the game dir or the Paradox user dir.

Usage:
    python tools/agent/check_resolver_oracle.py
    python tools/agent/check_resolver_oracle.py --error-log <path to error.log> --data-root <temp dir>
"""

from __future__ import annotations

import argparse
import collections
import posixpath
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

from stellaris_codex.api.app import CodexState  # noqa: E402
from stellaris_codex.env import discover_paths  # noqa: E402
from stellaris_codex.index.rules import lookup_folder_rule  # noqa: E402

_LINE_RE = re.compile(
    r"\[game_singleobjectdatabase\.h:170\]:\s*Object with key: (?P<key>\S+) already exists, "
    r"using the one at\s+file: (?P<file>\S+?)(?:\s+line:|\s*$)"
)
_HYPOTHESES = {
    "resolver rule: max basename, then layer": lambda d: max(d, key=lambda e: (posixpath.basename(e[1]).encode("utf-8"), e[0])),
    "max full relative path, then layer": lambda d: max(d, key=lambda e: (e[1].encode("utf-8"), e[0])),
    "max basename, case-insensitive": lambda d: max(d, key=lambda e: (posixpath.basename(e[1]).lower().encode("utf-8"), e[0])),
    "min basename (first wins)": lambda d: min(d, key=lambda e: (posixpath.basename(e[1]).encode("utf-8"), -e[0])),
    "last layer only (filename ignored)": lambda d: max(d, key=lambda e: e[0]),
}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--error-log", type=Path, default=None, help="Defaults to <user_dir>/logs/error.log")
    parser.add_argument("--data-root", type=Path, default=None, help="Existing data root to load instead of a temp copy of the repo cache")
    parser.add_argument("--keep", action="store_true", help="Keep the temp data root")
    parser.add_argument("--show", type=int, default=25, help="How many mismatches to print")
    args = parser.parse_args()

    paths = discover_paths()
    log_path = args.error_log or (paths.user_dir / "logs" / "error.log" if paths.user_dir else None)
    if log_path is None or not log_path.is_file():
        print("error.log not found; pass --error-log.")
        return 1

    temp_root: Path | None = None
    if args.data_root is not None:
        data_root = args.data_root
    else:
        temp_root = Path(tempfile.mkdtemp(prefix="stellaris-codex-oracle-"))
        data_root = temp_root
        if (REPO / ".stellariscodex_cache").is_dir():
            shutil.copytree(REPO / ".stellariscodex_cache", data_root / ".stellariscodex_cache")
        if (REPO / "playsets").is_dir():
            shutil.copytree(REPO / "playsets", data_root / "playsets")

    try:
        started = time.perf_counter()
        state = CodexState(paths=paths, data_root=data_root, force_rebuild=False, read_only=True)
        world_index = state.world_index
        print(f"state loaded in {time.perf_counter() - started:.2f} s | layers {len(world_index.layers)} | conflicts {len(world_index.conflicts)}")
        print(f"error.log written {time.strftime('%Y-%m-%d %H:%M', time.localtime(log_path.stat().st_mtime))}")

        compat = state._compat_version()
        final: dict[tuple[str, str], str] = {}
        for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = _LINE_RE.search(line)
            if not match:
                continue
            raw = match.group("file").strip("\"'").replace("\\", "/").lstrip("/")
            category, _ = lookup_folder_rule(raw.lower(), compat_version=compat)
            final[(category, match.group("key"))] = raw

        by_key = {(c.category, c.key): c for c in world_index.conflicts if c.tier == "object"}
        agree: collections.Counter[str] = collections.Counter()
        per_category: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
        mismatches: list[tuple] = []
        drift = no_record = tested = 0
        for (category, key), oracle_file in final.items():
            conflict = by_key.get((category, key))
            if conflict is None:
                no_record += 1
                continue
            definitions = sorted({(e.layer_index, e.relpath) for e in conflict.timeline})
            files = {d[1] for d in definitions}
            if oracle_file.lower() not in world_index.active_files or oracle_file not in files:
                drift += 1
                continue
            tested += 1
            per_category[category]["n"] += 1
            for name, rule in _HYPOTHESES.items():
                ok = rule(definitions)[1] == oracle_file
                agree[name] += ok
                if ok and name.startswith("resolver rule"):
                    per_category[category]["ok"] += 1
                elif not ok and name.startswith("resolver rule"):
                    mismatches.append((category, conflict.rule, key, oracle_file, rule(definitions)[1], sorted(files)))

        print(f"\nkeys with a game-stated winner: {len(final)} | tested: {tested} | no conflict record now: {no_record} | drift: {drift}")
        print("\nagreement with the game's stated winner:")
        for name in _HYPOTHESES:
            print(f"  {agree[name]:5d} / {tested}  {100 * agree[name] / max(tested, 1):5.1f}%  {name}")
        print("\nper folder (resolver rule):")
        for category, counts in sorted(per_category.items(), key=lambda kv: -kv[1]["n"]):
            flag = "" if counts["ok"] == counts["n"] else "   <-- mismatches"
            print(f"  {counts['ok']:4d}/{counts['n']:4d}  {category}{flag}")
        print(f"\nresolver mismatches: {len(mismatches)}")
        for row in mismatches[: args.show]:
            print("  ", row)
    finally:
        if temp_root is not None and not args.keep:
            shutil.rmtree(temp_root, ignore_errors=True)
        elif temp_root is not None:
            print(f"\ntemp data root kept: {temp_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
