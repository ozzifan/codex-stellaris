from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from stellaris_codex.playsets.store import _atomic_write_json

_FILE_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
_COLLECTION_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/"
_BATCH_SIZE = 100
_DIGITS_RE = re.compile(r"^\d+$")


def extract_collection_id(raw: str) -> str:
    """Extract a numeric Steam Workshop collection ID from a URL or raw ID string."""
    text = str(raw).strip()
    if _DIGITS_RE.match(text):
        return text

    parsed = urlparse(text)
    if parsed.query:
        ids = parse_qs(parsed.query).get("id")
        if ids and _DIGITS_RE.match(ids[0].strip()):
            return ids[0].strip()

    raise ValueError(f"Could not extract Steam Workshop collection ID from: {raw!r}")


class SteamWorkshopClient:
    """Keyless Steam Workshop HTTP client with JSON disk cache and offline fallback."""

    def __init__(
        self,
        cache_path: Path,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.transport = transport
        self.timeout = timeout
        self.last_warnings: list[str] = []

    def _load_cache(self) -> dict[str, Any]:
        if not self.cache_path.is_file():
            return {"items": {}, "collections": {}}
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return {"items": {}, "collections": {}}
            data.setdefault("items", {})
            data.setdefault("collections", {})
            return data
        except (OSError, ValueError, TypeError):
            return {"items": {}, "collections": {}}

    def _save_cache(self, cache: dict[str, Any]) -> None:
        _atomic_write_json(self.cache_path, cache)

    def fetch_published_file_details(self, workshop_ids: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch Workshop item metadata in batches of 100, falling back to cache on network errors."""
        self.last_warnings = []
        unique_ids = list(dict.fromkeys(str(wid).strip() for wid in workshop_ids if str(wid).strip()))
        if not unique_ids:
            return {}

        cache = self._load_cache()
        items_cache: dict[str, dict[str, Any]] = cache["items"]

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        updated = False
        with httpx.Client(**client_kwargs) as client:
            for start in range(0, len(unique_ids), _BATCH_SIZE):
                batch = unique_ids[start : start + _BATCH_SIZE]
                payload: dict[str, str] = {"itemcount": str(len(batch))}
                for idx, wid in enumerate(batch):
                    payload[f"publishedfileids[{idx}]"] = wid

                try:
                    resp = client.post(_FILE_DETAILS_URL, data=payload)
                    resp.raise_for_status()
                    body = resp.json()
                    details = body.get("response", {}).get("publishedfiledetails", [])
                    for entry in details:
                        wid = str(entry.get("publishedfileid") or "").strip()
                        if not wid:
                            continue
                        items_cache[wid] = {
                            "publishedfileid": wid,
                            "result": entry.get("result", 1),
                            "title": entry.get("title", ""),
                            "time_updated": entry.get("time_updated"),
                            "file_size": entry.get("file_size"),
                            "preview_url": entry.get("preview_url", ""),
                            "tags": entry.get("tags", []),
                            "description": entry.get("description", ""),
                        }
                        updated = True
                except (httpx.HTTPError, ValueError) as exc:
                    self.last_warnings.append(f"Steam Workshop request failed; using cached metadata ({exc})")

        if updated:
            self._save_cache(cache)

        return {wid: items_cache[wid] for wid in unique_ids if wid in items_cache}

    def fetch_collection_details(self, collection_id: str) -> list[str]:
        """Fetch ordered child Workshop IDs for a collection URL or ID, with offline cache fallback."""
        self.last_warnings = []
        cid = extract_collection_id(collection_id)
        cache = self._load_cache()
        collections_cache: dict[str, list[str]] = cache["collections"]

        client_kwargs: dict[str, Any] = {"timeout": self.timeout}
        if self.transport is not None:
            client_kwargs["transport"] = self.transport

        try:
            with httpx.Client(**client_kwargs) as client:
                resp = client.post(
                    _COLLECTION_DETAILS_URL,
                    data={"collectioncount": "1", "publishedfileids[0]": cid},
                )
                resp.raise_for_status()
                body = resp.json()
                details = body.get("response", {}).get("collectiondetails", [])
                if details:
                    children = details[0].get("children", [])
                    child_ids = [
                        str(child["publishedfileid"]).strip()
                        for child in children
                        if child.get("publishedfileid") is not None
                    ]
                    collections_cache[cid] = child_ids
                    self._save_cache(cache)
                    return child_ids
        except (httpx.HTTPError, ValueError) as exc:
            self.last_warnings.append(f"Steam collection request failed; using cached collection ({exc})")

        return list(collections_cache.get(cid, []))
