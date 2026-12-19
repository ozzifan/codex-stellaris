"""Per-playset sidecar triage store and conflict resolution fingerprinting."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from stellaris_codex.model.types import ConflictRecord
from stellaris_codex.playsets.store import validate_slug
from stellaris_codex.utils import atomic_write_json

TriageSource = Literal["baseline", "script_impact"]
_VALID_SOURCES = frozenset({"baseline", "script_impact"})
_READ_ONLY_MSG = "PlaysetTriageStore is in read-only mode."


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_layer_reg_map(layers: Sequence[Any]) -> dict[int, str]:
    """Map numeric layer indices to canonical `registry_id`s (`0 -> "vanilla"`)."""
    reg_map: dict[int, str] = {0: "vanilla"}
    for layer in layers:
        idx = int(layer.layer_index)
        if idx == 0:
            reg_map[0] = "vanilla"
        else:
            reg_map[idx] = str(layer.registry_id)
    return reg_map


def _resolve_layer_registry_id(
    layer_idx: int,
    conflict: ConflictRecord,
    layer_reg_map: dict[int, str],
    *,
    is_winner: bool = False,
) -> str:
    mapped = layer_reg_map.get(layer_idx)
    if mapped:
        return "vanilla" if layer_idx == 0 else mapped
    if layer_idx == 0:
        return "vanilla"
    for entry in conflict.timeline:
        if entry.layer_index == layer_idx and entry.registry_id:
            return entry.registry_id
    if is_winner:
        for entry in conflict.timeline:
            if entry.status == "winner" and entry.registry_id:
                return "vanilla" if entry.layer_index == 0 else entry.registry_id
        return "vanilla"
    return ""


def compute_conflict_fingerprint(
    conflict: ConflictRecord,
    layer_reg_map: dict[int, str],
) -> str:
    """Compute a 16-char SHA-256 fingerprint bound to resolution identity and winner/losers."""
    winner_reg = _resolve_layer_registry_id(
        conflict.winner_layer,
        conflict,
        layer_reg_map,
        is_winner=True,
    )
    loser_set: set[str] = set()
    for idx in conflict.losing_layers:
        reg = _resolve_layer_registry_id(idx, conflict, layer_reg_map, is_winner=False)
        if reg and reg != winner_reg:
            loser_set.add(reg)
    loser_regs = sorted(loser_set)
    id_flag = 1 if conflict.identical else 0
    payload = (
        f"{conflict.tier}:{conflict.category}:{conflict.key}"
        f"|id={id_flag}|win={winner_reg}|lose={','.join(loser_regs)}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class PlaysetTriageStore:
    """Thread-safe sidecar JSON store (`<playsets_root>/.triage/<slug>.json`) for playset triage."""

    def __init__(self, playsets_root: Path, *, read_only: bool = False) -> None:
        self.playsets_root = Path(playsets_root)
        self.root = self.playsets_root
        self.read_only = bool(read_only)
        self._lock = threading.RLock()
        self.last_warnings: list[str] = []

    def _require_writable(self) -> None:
        if self.read_only:
            raise PermissionError(_READ_ONLY_MSG)

    def _sidecar_path(self, slug: str) -> Path:
        validated = validate_slug(slug)
        return self.playsets_root / ".triage" / f"{validated}.json"

    @staticmethod
    def _empty_payload(slug: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "slug": slug,
            "updated_at": "",
            "accepted_conflicts": {},
            "ignored_findings": {},
        }

    def _quarantine_corrupt_unlocked(self, slug: str, path: Path, reason: str) -> None:
        if self.read_only:
            self.last_warnings.append(
                f"Corrupt triage sidecar for playset '{slug}' ({path.name}): {reason}; "
                "ignored in read-only mode."
            )
            return

        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        quarantine_path = path.with_name(f"{slug}.json.corrupt.{ts}")
        suffix = 1
        while quarantine_path.exists():
            quarantine_path = path.with_name(f"{slug}.json.corrupt.{ts}-{suffix}")
            suffix += 1
        try:
            os.replace(path, quarantine_path)
            self.last_warnings.append(
                f"Quarantined corrupt triage sidecar for playset '{slug}' "
                f"to '{quarantine_path.name}': {reason}"
            )
        except OSError as exc:
            self.last_warnings.append(
                f"Failed to quarantine corrupt triage sidecar for playset '{slug}' "
                f"({path.name}): {exc}"
            )

    def _load_unlocked(self, slug: str) -> dict[str, Any]:
        path = self._sidecar_path(slug)
        if not path.is_file():
            return self._empty_payload(slug)

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._quarantine_corrupt_unlocked(slug, path, str(exc))
            return self._empty_payload(slug)

        if not isinstance(raw, dict):
            self._quarantine_corrupt_unlocked(slug, path, "Root JSON value is not an object")
            return self._empty_payload(slug)

        ac = raw.get("accepted_conflicts", {})
        ig = raw.get("ignored_findings", {})
        if (
            not isinstance(ac, dict)
            or not isinstance(ig, dict)
            or any(not isinstance(v, dict) for v in ac.values())
            or any(not isinstance(v, dict) for v in ig.values())
        ):
            self._quarantine_corrupt_unlocked(
                slug,
                path,
                "accepted_conflicts and ignored_findings must be objects mapping to objects",
            )
            return self._empty_payload(slug)

        return {
            "schema_version": 1,
            "slug": slug,
            "updated_at": str(raw.get("updated_at", "")),
            "accepted_conflicts": {str(k): dict(v) for k, v in ac.items()},
            "ignored_findings": {str(k): dict(v) for k, v in ig.items()},
        }

    def _save_unlocked(self, slug: str, data: dict[str, Any]) -> None:
        self._require_writable()
        path = self._sidecar_path(slug)
        payload = {
            "schema_version": 1,
            "slug": slug,
            "updated_at": str(data.get("updated_at") or _utc_now_iso()),
            "accepted_conflicts": data.get("accepted_conflicts", {}),
            "ignored_findings": data.get("ignored_findings", {}),
        }
        atomic_write_json(path, payload)

    @staticmethod
    def _filter_ignored_map(
        ignored: dict[str, dict[str, Any]],
        source: TriageSource | None,
    ) -> dict[str, dict[str, Any]]:
        if source is None:
            return {k: dict(v) for k, v in ignored.items()}
        prefix = f"{source}:"
        return {
            k: dict(v)
            for k, v in ignored.items()
            if k.startswith(prefix) or v.get("source") == source
        }

    def get_triage(self, slug: str) -> dict[str, Any]:
        slug = validate_slug(slug)
        with self._lock:
            return self._load_unlocked(slug)

    def accepted_conflicts_map(self, slug: str) -> dict[str, dict[str, Any]]:
        return self.get_triage(slug)["accepted_conflicts"]

    def ignored_findings_map(
        self,
        slug: str,
        source: TriageSource | None = None,
    ) -> dict[str, dict[str, Any]]:
        ig = self.get_triage(slug)["ignored_findings"]
        return self._filter_ignored_map(ig, source)

    def accept_conflicts(
        self,
        slug: str,
        entries: dict[str, dict[str, Any]],
    ) -> tuple[list[str], int]:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            data = self._load_unlocked(slug)
            accepted: dict[str, dict[str, Any]] = data["accepted_conflicts"]
            now_iso = _utc_now_iso()
            added_fingerprints: list[str] = []
            mutated = False

            for raw_fp, raw_entry in entries.items():
                fp = str(raw_fp).strip()
                if not fp:
                    continue
                entry = dict(raw_entry) if isinstance(raw_entry, dict) else {}
                prev = accepted.get(fp)
                if not entry.get("accepted_at"):
                    if prev is not None and prev.get("accepted_at"):
                        entry["accepted_at"] = prev["accepted_at"]
                    else:
                        entry["accepted_at"] = now_iso
                if prev is None:
                    added_fingerprints.append(fp)
                accepted[fp] = entry
                mutated = True

            if mutated or self._sidecar_path(slug).is_file():
                data["updated_at"] = now_iso
                self._save_unlocked(slug, data)

            return added_fingerprints, len(accepted)

    def unaccept_conflicts(
        self,
        slug: str,
        fingerprints: Iterable[str],
    ) -> tuple[int, int]:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            data = self._load_unlocked(slug)
            accepted: dict[str, dict[str, Any]] = data["accepted_conflicts"]
            removed_count = 0
            for raw_fp in fingerprints:
                fp = str(raw_fp)
                if fp in accepted:
                    del accepted[fp]
                    removed_count += 1

            if removed_count > 0:
                data["updated_at"] = _utc_now_iso()
                self._save_unlocked(slug, data)

            return removed_count, len(accepted)

    def ignore_findings(
        self,
        slug: str,
        entries: dict[str, dict[str, Any]],
        *,
        source: TriageSource | None = None,
    ) -> tuple[int, int]:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            data = self._load_unlocked(slug)
            ignored: dict[str, dict[str, Any]] = data["ignored_findings"]
            now_iso = _utc_now_iso()
            changed_count = 0
            mutated = False

            for raw_key, raw_entry in entries.items():
                key_str = str(raw_key).strip()
                if not key_str:
                    continue
                entry = dict(raw_entry) if isinstance(raw_entry, dict) else {}

                if ":" in key_str and key_str.split(":", 1)[0] in _VALID_SOURCES:
                    key_src, key_fid = key_str.split(":", 1)
                    if (source is not None and key_src != source) or (
                        entry.get("source") and str(entry.get("source")) != key_src
                    ):
                        raise ValueError(
                            f"Conflicting finding source for {key_str!r} "
                            f"(key_src={key_src!r}, source={source!r}, entry.source={entry.get('source')!r})"
                        )
                    src = key_src
                    finding_id = str(entry.get("finding_id") or key_fid)
                else:
                    src = str(entry.get("source") or source or "")
                    if src not in _VALID_SOURCES:
                        raise ValueError(
                            f"Valid finding source ('baseline' or 'script_impact') required for {key_str!r}"
                        )
                    finding_id = str(entry.get("finding_id") or key_str)

                full_key = f"{src}:{finding_id}"
                entry["source"] = src
                entry["finding_id"] = finding_id

                prev = ignored.get(full_key)
                if not entry.get("ignored_at"):
                    if prev is not None and prev.get("ignored_at") and prev.get("evidence_hash") == entry.get("evidence_hash"):
                        entry["ignored_at"] = prev["ignored_at"]
                    else:
                        entry["ignored_at"] = now_iso

                if prev is None or prev.get("evidence_hash") != entry.get("evidence_hash"):
                    changed_count += 1

                ignored[full_key] = entry
                mutated = True

            if mutated or self._sidecar_path(slug).is_file():
                data["updated_at"] = now_iso
                self._save_unlocked(slug, data)

            total_for_source = len(self._filter_ignored_map(ignored, source))
            return changed_count, total_for_source

    def unignore_findings(
        self,
        slug: str,
        keys: Iterable[str],
        *,
        source: TriageSource | None = None,
    ) -> tuple[int, int]:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            data = self._load_unlocked(slug)
            ignored: dict[str, dict[str, Any]] = data["ignored_findings"]
            removed_count = 0

            for raw_k in keys:
                k = str(raw_k).strip()
                if not k:
                    continue
                target_key: str | None = None
                if source is not None:
                    prefixed = k if k.startswith(f"{source}:") else f"{source}:{k}"
                    if prefixed in ignored:
                        target_key = prefixed
                    elif k in ignored and ignored[k].get("source") == source:
                        target_key = k
                elif k in ignored:
                    target_key = k

                if target_key is not None:
                    del ignored[target_key]
                    removed_count += 1

            if removed_count > 0:
                data["updated_at"] = _utc_now_iso()
                self._save_unlocked(slug, data)

            total_for_source = len(self._filter_ignored_map(ignored, source))
            return removed_count, total_for_source

    def copy_triage(self, src_slug: str, dst_slug: str) -> None:
        self._require_writable()
        src_slug = validate_slug(src_slug)
        dst_slug = validate_slug(dst_slug)
        if src_slug == dst_slug:
            return
        with self._lock:
            src_path = self._sidecar_path(src_slug)
            dst_path = self._sidecar_path(dst_slug)
            if not src_path.is_file():
                if dst_path.is_file():
                    dst_path.unlink(missing_ok=True)
                return

            src_data = self._load_unlocked(src_slug)
            if not src_path.is_file():
                # Source sidecar was corrupt and got quarantined on load
                if dst_path.is_file():
                    dst_path.unlink(missing_ok=True)
                return

            dst_data = {
                "schema_version": 1,
                "slug": dst_slug,
                "updated_at": _utc_now_iso(),
                "accepted_conflicts": src_data["accepted_conflicts"],
                "ignored_findings": src_data["ignored_findings"],
            }
            self._save_unlocked(dst_slug, dst_data)

    def delete_triage(self, slug: str) -> None:
        self._require_writable()
        slug = validate_slug(slug)
        with self._lock:
            path = self._sidecar_path(slug)
            if path.is_file():
                path.unlink(missing_ok=True)

    def export_triage_dict(self, slug: str) -> dict[str, Any]:
        data = self.get_triage(slug)
        return {
            "schema_version": 1,
            "accepted_conflicts": data["accepted_conflicts"],
            "ignored_findings": data["ignored_findings"],
        }

    def import_triage_dict(self, slug: str, raw: dict[str, Any]) -> None:
        self._require_writable()
        slug = validate_slug(slug)
        if not isinstance(raw, dict):
            raise ValueError("Imported triage data must be a dictionary.")

        now_iso = _utc_now_iso()
        sanitized_ac: dict[str, dict[str, Any]] = {}
        raw_ac = raw.get("accepted_conflicts")
        if isinstance(raw_ac, dict):
            for k, v in raw_ac.items():
                fp = str(k).strip()
                if fp and isinstance(v, dict):
                    entry = dict(v)
                    if not isinstance(entry.get("accepted_at"), str) or not entry.get("accepted_at"):
                        entry["accepted_at"] = now_iso
                    sanitized_ac[fp] = entry

        sanitized_ig: dict[str, dict[str, Any]] = {}
        raw_ig = raw.get("ignored_findings")
        if isinstance(raw_ig, dict):
            for k, v in raw_ig.items():
                key_str = str(k).strip()
                if not key_str or not isinstance(v, dict):
                    continue
                entry = dict(v)
                if ":" in key_str and key_str.split(":", 1)[0] in _VALID_SOURCES:
                    k_src, k_fid = key_str.split(":", 1)
                    if not k_fid:
                        continue
                    entry["source"] = k_src
                    entry.setdefault("finding_id", k_fid)
                elif entry.get("source") in _VALID_SOURCES:
                    k_src = str(entry["source"])
                    k_fid = str(entry.get("finding_id") or key_str)
                    key_str = f"{k_src}:{k_fid}"
                    entry["finding_id"] = k_fid
                else:
                    continue
                if not isinstance(entry.get("ignored_at"), str) or not entry.get("ignored_at"):
                    entry["ignored_at"] = now_iso
                sanitized_ig[key_str] = entry

        with self._lock:
            self._save_unlocked(
                slug,
                {
                    "schema_version": 1,
                    "slug": slug,
                    "updated_at": now_iso,
                    "accepted_conflicts": sanitized_ac,
                    "ignored_findings": sanitized_ig,
                },
            )
