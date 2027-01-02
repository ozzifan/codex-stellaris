"""Pure, server-free save-game gamestate token scanner and LRU token cache."""

from __future__ import annotations

import re
import threading
import time
import zipfile
import zlib
from collections import OrderedDict
from pathlib import Path

MAX_GAMESTATE_BYTES = 512 * 1024 * 1024

SAVE_CONTENT_CAVEAT = (
    "Warnings only — only the listed object types are checked. "
    "Flags, variables, modifiers (including static modifiers), technologies, "
    "and other folders are not checked here. Zero matches does not mean a mod "
    "can be safely removed mid-campaign."
)

PRIMARY_CATEGORIES: dict[str, str] = {
    "common/traits": "Traits",
    "common/leader_traits": "Leader Traits",
    "common/governments/civics": "Civics & Origins",
    "common/governments/authorities": "Authorities",
    "common/ethics": "Ethics",
    "common/species_classes": "Species Classes",
    "common/country_types": "Country Types",
    "common/buildings": "Buildings",
    "common/districts": "Districts",
    "common/zones": "Zones",
    "common/pop_jobs": "Pop Jobs",
    "common/megastructures": "Megastructures",
    "common/ascension_perks": "Ascension Perks",
    "common/traditions": "Traditions",
    "common/edicts": "Edicts",
    "common/decisions": "Decisions",
    "common/relics": "Relics",
    "common/armies": "Armies",
    "common/deposits": "Deposits",
    "common/planet_classes": "Planet Classes",
    "common/starbase_buildings": "Starbase Buildings",
    "common/starbase_modules": "Starbase Modules",
    "events": "Events",
}

SHIP_DESIGN_CATEGORIES: dict[str, str] = {
    "common/ship_sizes": "Ship Sizes",
    "common/component_templates": "Ship Components",
}

ALL_SAVE_CATEGORIES: dict[str, str] = {
    **PRIMARY_CATEGORIES,
    **SHIP_DESIGN_CATEGORIES,
}

# Possessive quantifiers prevent backtracking `building=` into `buildin` and
# require at least one non-digit identifier start so pure numbers are skipped.
_TOKEN_RE = re.compile(
    rb'(?<![A-Za-z0-9_.:-])([0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+)(?![A-Za-z0-9_.:-]|\s*=|"\s*=)'
)
_MATCHABLE_ID_RE = re.compile(r"^[0-9]*+[A-Za-z_][A-Za-z0-9_.:-]{2,}+$")
_PEEL_RE = re.compile(rb'[A-Za-z0-9_.:-]+"?[ \t\r\n]*\Z')
_TOKEN_CLASS_BYTES = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:-")


def is_matchable_object_id(object_id: str) -> bool:
    """Return True when ``object_id`` can be matched by the gamestate token scanner."""
    return _MATCHABLE_ID_RE.match(object_id) is not None


def extract_save_tokens(
    sav_path: Path,
    *,
    chunk_size: int = 4 * 1024 * 1024,
    max_bytes: int = MAX_GAMESTATE_BYTES,
) -> frozenset[str]:
    """Stream ``gamestate`` from a ``.sav`` archive and return unique non-key identifier tokens."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")

    tokens: set[bytes] = set()
    carry = b""
    total_read = 0

    try:
        with zipfile.ZipFile(sav_path, "r") as zf:
            try:
                info = zf.getinfo("gamestate")
            except KeyError:
                raise ValueError(f"Save archive '{sav_path}' is missing a 'gamestate' entry.") from None

            with zf.open(info, "r") as fh:
                while True:
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > max_bytes:
                        raise ValueError(
                            f"Save 'gamestate' entry in '{sav_path}' exceeds {max_bytes} bytes."
                        )

                    buf = carry + chunk
                    # Search only the trailing 4096 bytes to avoid O(chunk_size) full-buffer scans;
                    # walk backwards over token bytes if a run crosses the cutoff so work stays linear.
                    cutoff = max(0, len(buf) - 4096)
                    m = _PEEL_RE.search(buf, cutoff)
                    if m is not None and m.start() == cutoff and cutoff > 0:
                        start = cutoff
                        while start > 0 and buf[start - 1] in _TOKEN_CLASS_BYTES:
                            start -= 1
                        m = _PEEL_RE.match(buf, start)

                    if m is not None:
                        scan_slice = buf[: m.start()]
                        carry = buf[m.start() :]
                    else:
                        scan_slice = buf
                        carry = b""

                    if scan_slice:
                        tokens.update(_TOKEN_RE.findall(scan_slice))
    except FileNotFoundError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        NotImplementedError,
        RuntimeError,
        ValueError,
        OSError,
    ) as exc:
        raise ValueError(f"Could not read 'gamestate' from '{sav_path}': {exc}") from exc

    if total_read == 0:
        raise ValueError(f"Save 'gamestate' entry in '{sav_path}' is empty.")

    if carry:
        tokens.update(_TOKEN_RE.findall(carry))

    return frozenset(tok.decode("ascii") for tok in tokens)


class SaveTokenCache:
    """Thread-safe bounded LRU cache of extracted save-game token sets."""

    def __init__(self, max_entries: int = 4) -> None:
        if max_entries <= 0:
            raise ValueError("max_entries must be positive.")
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, int, int], frozenset[str]] = OrderedDict()
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def get_or_scan(
        self,
        sav_path: Path,
        *,
        chunk_size: int = 4 * 1024 * 1024,
        max_bytes: int = MAX_GAMESTATE_BYTES,
    ) -> tuple[frozenset[str], bool, int]:
        """Return ``(tokens, cache_hit, scan_ms)`` for ``sav_path`` without holding locks during I/O."""
        resolved = sav_path.resolve()
        try:
            st = resolved.stat()
        except FileNotFoundError:
            raise
        except OSError as exc:
            raise ValueError(f"Could not stat save '{sav_path}': {exc}") from exc

        key = (str(resolved), st.st_mtime_ns, st.st_size)
        with self._lock:
            cached = self._entries.get(key)
            if cached is not None:
                self._entries.move_to_end(key)
                return cached, True, 0

        t0 = time.perf_counter()
        tokens = extract_save_tokens(resolved, chunk_size=chunk_size, max_bytes=max_bytes)
        scan_ms = max(0, int(round((time.perf_counter() - t0) * 1000)))

        with self._lock:
            self._entries[key] = tokens
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

        return tokens, False, scan_ms
