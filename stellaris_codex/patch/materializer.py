"""Deterministic Stellaris mod-tree materializer for patch entries."""

from __future__ import annotations

import ntpath
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal

from stellaris_codex.formats.clausewitz import starts_with_clausewitz_assignment
from stellaris_codex.index.rules import (
    TRUNCATION_ADVICE as TRUNCATION_BLOCK_REASON,
    is_truncation_folder,
)

_AT_VAR_RE = re.compile(r"@[A-Za-z0-9_]+")
_TOP_VAR_DEF_RE = re.compile(r"^(@[A-Za-z0-9_]+)\s*=\s*(.+?)\s*$")
_EVENT_ID_RE = re.compile(r"(?m)^\s*id\s*=\s*([A-Za-z0-9_]+)\.[A-Za-z0-9_]+")
_NAMESPACE_LINE_RE = re.compile(r"(?m)^\s*namespace\s*=\s*[A-Za-z0-9_]+\s*(?:#.*)?\n?")
_LOCA_HEADER_RE = re.compile(r"^\s*l_[A-Za-z0-9_]+:\s*(?:#.*)?$")

_BLOCKED_OBJECT_RULES = frozenset({"MERGE", "DUPL", "REPLACE_PATH", "FIOS_TRUNCATE"})
_LIOS_LIKE_RULES = frozenset({"LIOS", "UNKNOWN_DEFAULT"})
_LOCA_RULES = frozenset({"LOCA_REPLACE", "LOCA_ORDINARY"})


@dataclass
class PatchEntry:
    """Single resolved conflict or custom override entry inside a patch mod."""

    entry_id: str
    tier: Literal["file", "object"]
    category: str
    key: str
    rule: str
    conflict_id: str | None = None
    source_mod: str = ""
    source_relpath: str = ""
    target_filename: str = ""
    content_kind: Literal["text", "binary"] = "text"
    local_vars: dict[str, str] = field(default_factory=dict)
    content: str = ""
    blob_path: str | None = None
    updated_at: str = ""
    source_registry_id: str = ""
    source_hash: str = ""


class FilenameSelectionError(Exception):
    """Raised when a deterministic winning filename cannot be selected for an entry."""

    def __init__(
        self,
        status_code: int,
        reason: str,
        blocking_relpath: str | None = None,
    ) -> None:
        super().__init__(reason)
        self.status_code = status_code
        self.reason = reason
        self.blocking_relpath = blocking_relpath


_MAX_PREFIX_ESCALATION = 16
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_WINDOWS_ILLEGAL_CHARS = frozenset('<>"|?*')


def _validate_safe_relpath(raw: str) -> str:
    """Validate and normalize a relative path, rejecting traversal, drive/ADS, and Windows-unsafe names."""
    if "\x00" in raw:
        raise FilenameSelectionError(
            status_code=400,
            reason=f"Invalid relative path {raw!r}: null byte is not allowed.",
        )
    norm = raw.strip("\r\n").replace("\\", "/")
    if not norm:
        raise FilenameSelectionError(
            status_code=400,
            reason="Relative path must not be empty.",
        )
    if norm.startswith("/"):
        raise FilenameSelectionError(
            status_code=400,
            reason=f"Invalid relative path {raw!r}: leading '/' is not allowed.",
        )
    drive, _ = ntpath.splitdrive(norm)
    segments = norm.split("/")
    if drive or any(":" in seg for seg in segments):
        raise FilenameSelectionError(
            status_code=400,
            reason=f"Invalid relative path {raw!r}: drive prefix or ':' is not allowed.",
        )
    if any(seg in ("", ".", "..") for seg in segments):
        raise FilenameSelectionError(
            status_code=400,
            reason=f"Invalid relative path {raw!r}: '.' or '..' or empty segments are not allowed.",
        )
    for seg in segments:
        if any(ch in _WINDOWS_ILLEGAL_CHARS or ord(ch) < 32 for ch in seg):
            raise FilenameSelectionError(
                status_code=400,
                reason=f"Invalid relative path {raw!r}: illegal Windows character in segment {seg!r}.",
            )
        if seg.endswith(".") or seg.endswith(" "):
            raise FilenameSelectionError(
                status_code=400,
                reason=f"Invalid relative path {raw!r}: segment {seg!r} must not end with '.' or space.",
            )
        stem = seg.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            raise FilenameSelectionError(
                status_code=400,
                reason=f"Invalid relative path {raw!r}: reserved Windows device name {seg!r} is not allowed.",
            )
    return "/".join(segments)


def _select_lios_filename(
    existing_basenames: list[str],
    default_name: str,
    make_escalated: callable,
) -> str:
    for b in existing_basenames:
        raw = b.encode("utf-8")
        if raw and raw[0] > 0x7E:
            raise FilenameSelectionError(
                status_code=409,
                reason=(
                    f"Cannot outrank non-ASCII filename '{b}' via LIOS ASCII prefix; "
                    "resolve via a Tier 1 full-file override instead."
                ),
                blocking_relpath=b,
            )

    if not existing_basenames:
        return default_name

    max_existing = max(b.encode("utf-8") for b in existing_basenames)
    if default_name.encode("utf-8") > max_existing:
        return default_name

    max_tildes = max((len(b) - len(b.lstrip("~")) for b in existing_basenames), default=0)
    tilde_count = max(2, max_tildes + 1)
    if tilde_count > _MAX_PREFIX_ESCALATION:
        raise FilenameSelectionError(
            status_code=409,
            reason=(
                f"Cannot outrank existing filename via LIOS ASCII prefix within {_MAX_PREFIX_ESCALATION} '~' characters; "
                "resolve via a Tier 1 full-file override instead."
            ),
        )
    candidate = make_escalated(tilde_count)
    while candidate.encode("utf-8") <= max_existing:
        tilde_count += 1
        if tilde_count > _MAX_PREFIX_ESCALATION:
            raise FilenameSelectionError(
                status_code=409,
                reason=(
                    f"Cannot outrank existing filename via LIOS ASCII prefix within {_MAX_PREFIX_ESCALATION} '~' characters; "
                    "resolve via a Tier 1 full-file override instead."
                ),
            )
        candidate = make_escalated(tilde_count)
    return candidate


def reject_blocked_object_rule(
    rule: str,
    category: str,
    *,
    resolved_relpath: str = "",
) -> None:
    """Raise when a folder's rule or path disallows object-level new-file patching."""
    rule_upper = rule.strip().upper()
    if (
        rule_upper == "FIOS_TRUNCATE"
        or is_truncation_folder(category)
        or (resolved_relpath and is_truncation_folder(resolved_relpath))
    ):
        raise FilenameSelectionError(
            status_code=400,
            reason=TRUNCATION_BLOCK_REASON,
        )
    if rule_upper == "LOAD_ORDER":
        raise FilenameSelectionError(
            status_code=400,
            reason="Rule 'LOAD_ORDER' is only valid for file-tier entries.",
        )
    if rule_upper in _BLOCKED_OBJECT_RULES:
        raise FilenameSelectionError(
            status_code=400,
            reason=(
                f"Object-level new-file patching is not supported for {rule_upper} folders "
                f"({category}): creating a new file causes duplicate execution / double-firing. "
                "Use a Tier 1 full-file override instead."
            ),
        )


def choose_target_filename(
    rule: str,
    category: str,
    slug: str,
    existing_basenames: list[str],
    source_relpath: str = "",
) -> str:
    """Choose a deterministic winning filename (or exact relpath for LOAD_ORDER)."""
    rule_upper = rule.strip().upper()
    if rule_upper == "LOAD_ORDER":
        return _validate_safe_relpath(source_relpath)
    reject_blocked_object_rule(rule, category)

    ext = Path(source_relpath).suffix or ".txt"
    cleaned_existing = [b for b in existing_basenames if b]

    if rule_upper in _LIOS_LIKE_RULES:
        return _select_lios_filename(
            cleaned_existing,
            f"~zz_codex_{slug}{ext}",
            lambda count: f"{'~' * count}zz_codex_{slug}{ext}",
        )

    if rule_upper in _LOCA_RULES:
        return _select_lios_filename(
            cleaned_existing,
            f"~zz_codex_{slug}_l_english.yml",
            lambda count: f"{'~' * count}zz_codex_{slug}_l_english.yml",
        )

    if rule_upper == "FIOS":
        for b in cleaned_existing:
            raw = b.encode("utf-8")
            if raw and raw[0] < 0x21:
                raise FilenameSelectionError(
                    status_code=409,
                    reason=(
                        f"Cannot sort before filename '{b}' (leading byte < 0x21) via FIOS "
                        "ASCII prefix; resolve via a Tier 1 full-file override instead."
                    ),
                    blocking_relpath=b,
                )

        default_name = f"!00_codex_{slug}{ext}"
        if not cleaned_existing:
            return default_name

        min_existing = min(b.encode("utf-8") for b in cleaned_existing)
        if default_name.encode("utf-8") < min_existing:
            return default_name

        max_bangs = max((len(b) - len(b.lstrip("!")) for b in cleaned_existing), default=0)
        bang_count = max(2, max_bangs + 1)
        if bang_count > _MAX_PREFIX_ESCALATION:
            raise FilenameSelectionError(
                status_code=409,
                reason=(
                    f"Cannot sort before existing filename via FIOS ASCII prefix within {_MAX_PREFIX_ESCALATION} '!' characters; "
                    "resolve via a Tier 1 full-file override instead."
                ),
            )
        candidate = f"{'!' * bang_count}00_codex_{slug}{ext}"
        while candidate.encode("utf-8") >= min_existing:
            bang_count += 1
            if bang_count > _MAX_PREFIX_ESCALATION:
                raise FilenameSelectionError(
                    status_code=409,
                    reason=(
                        f"Cannot sort before existing filename via FIOS ASCII prefix within {_MAX_PREFIX_ESCALATION} '!' characters; "
                        "resolve via a Tier 1 full-file override instead."
                    ),
                )
            candidate = f"{'!' * bang_count}00_codex_{slug}{ext}"
        return candidate

    raise FilenameSelectionError(
        status_code=400,
        reason=f"Unsupported folder rule '{rule}' for target filename selection.",
    )


def extract_referenced_local_vars(file_text: str, block_text: str) -> dict[str, str]:
    """Extract top-level `@var = value` definitions transitively referenced by `block_text`."""
    top_vars: dict[str, str] = {}
    depth = 0
    in_string = False
    math_depth = 0
    pending_parts: list[str] = []

    for raw_line in file_text.splitlines():
        if math_depth > 0 and not in_string and starts_with_clausewitz_assignment(raw_line, 0):
            math_depth = 0
            pending_parts.clear()
        line_start_depth = depth
        line_started_in_math = math_depth > 0
        aborted_pending = False
        code_chars: list[str] = []
        i = 0
        n = len(raw_line)

        while i < n:
            ch = raw_line[i]
            if in_string:
                code_chars.append(ch)
                if ch == "\\" and i + 1 < n:
                    code_chars.append(raw_line[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    in_string = False
                i += 1
                continue

            if ch == "#":
                break
            if ch == '"':
                in_string = True
                code_chars.append(ch)
                i += 1
                continue

            if math_depth > 0:
                if ch == "[":
                    math_depth += 1
                elif ch == "]":
                    math_depth -= 1
                elif ch in ("{", "}"):
                    math_depth = 0
                    pending_parts.clear()
                    aborted_pending = True
                    if ch == "{":
                        depth += 1
                    else:
                        depth = max(0, depth - 1)
                code_chars.append(ch)
                i += 1
                continue

            if ch == "@" and i + 1 < n and raw_line[i + 1] == "[":
                math_depth = 1
                code_chars.append("@[")
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            code_chars.append(ch)
            i += 1

        code_line = "".join(code_chars).strip()
        if pending_parts:
            if not aborted_pending:
                if code_line:
                    pending_parts.append(code_line)
                if math_depth == 0:
                    joined = " ".join(pending_parts)
                    pending_parts.clear()
                    match = _TOP_VAR_DEF_RE.match(joined)
                    if match:
                        top_vars[match.group(1)] = match.group(2).strip()
        elif line_start_depth == 0 and not line_started_in_math and not aborted_pending:
            if math_depth > 0:
                if code_line:
                    pending_parts.append(code_line)
            else:
                match = _TOP_VAR_DEF_RE.match(code_line)
                if match:
                    top_vars[match.group(1)] = match.group(2).strip()

    if not top_vars:
        return {}

    needed: set[str] = set()
    queue = list(dict.fromkeys(_AT_VAR_RE.findall(block_text)))
    while queue:
        var_name = queue.pop(0)
        if var_name in needed or var_name not in top_vars:
            continue
        needed.add(var_name)
        for dep in _AT_VAR_RE.findall(top_vars[var_name]):
            if dep not in needed and dep in top_vars:
                queue.append(dep)

    return {name: val for name, val in top_vars.items() if name in needed}


def _resolve_entry_relpath(entry: PatchEntry, slug: str) -> str:
    if entry.tier == "file" or entry.rule.strip().upper() == "LOAD_ORDER":
        raw_rel = entry.target_filename or entry.source_relpath
        if not raw_rel or not raw_rel.strip():
            raise ValueError(f"Tier 1 file entry '{entry.entry_id}' has no target_filename or source_relpath")
        return _validate_safe_relpath(raw_rel)

    rule_upper = entry.rule.strip().upper()
    raw_fname = entry.target_filename or ""
    if raw_fname.strip():
        fname = _validate_safe_relpath(raw_fname)
    else:
        try:
            fname = choose_target_filename(
                rule=entry.rule,
                category=entry.category,
                slug=slug,
                existing_basenames=[],
                source_relpath=entry.source_relpath,
            )
        except FilenameSelectionError as exc:
            raise FilenameSelectionError(
                status_code=exc.status_code,
                reason=(
                    f"Entry '{entry.entry_id}' has no stored target_filename and cannot select one: "
                    f"{exc.reason} Delete the entry and re-add as a full-file override."
                ),
                blocking_relpath=entry.category,
            ) from exc

    if rule_upper in _LOCA_RULES:
        if fname.startswith("localisation/replace/"):
            return _validate_safe_relpath(fname)
        return _validate_safe_relpath(f"localisation/replace/{PurePosixPath(fname).name}")

    raw_cat = entry.category or ""
    if raw_cat.strip():
        cat = _validate_safe_relpath(raw_cat)
        if not fname.startswith(f"{cat}/"):
            return _validate_safe_relpath(f"{cat}/{fname}")
    return fname


def _format_local_vars(local_vars: dict[str, str]) -> str:
    if not local_vars:
        return ""
    lines = [f"{name} = {val}" for name, val in local_vars.items()]
    return "\n".join(lines)


def _render_defines(entries: list[PatchEntry], local_vars: dict[str, str]) -> str:
    grouped: dict[str, list[str]] = {}
    standalone_blocks: list[str] = []

    for entry in entries:
        content = entry.content.strip()
        if "." in entry.key:
            group, subkey = entry.key.split(".", 1)
            if re.match(rf"^{re.escape(group)}\s*=\s*\{{", content):
                standalone_blocks.append(content)
            else:
                line = content if "=" in content else f"{subkey} = {content}"
                grouped.setdefault(group, []).append(line)
        else:
            standalone_blocks.append(content)

    sections: list[str] = []
    vars_block = _format_local_vars(local_vars)
    if vars_block:
        sections.append(vars_block)

    for group, lines in grouped.items():
        inner = "\n".join(f"\t{line}" for line in lines)
        sections.append(f"{group} = {{\n{inner}\n}}")

    sections.extend(block for block in standalone_blocks if block)
    return "\n\n".join(sections).rstrip() + "\n"


def _render_events(entries: list[PatchEntry], local_vars: dict[str, str]) -> str:
    grouped: dict[str | None, list[str]] = {}

    for entry in entries:
        cleaned = _NAMESPACE_LINE_RE.sub("", entry.content).strip()
        ns_match = _EVENT_ID_RE.search(cleaned)
        if ns_match:
            ns: str | None = ns_match.group(1)
        elif "." in entry.key:
            ns = entry.key.split(".", 1)[0]
        else:
            ns = None
        grouped.setdefault(ns, []).append(cleaned)

    sections: list[str] = []
    vars_block = _format_local_vars(local_vars)
    if vars_block:
        sections.append(vars_block)

    for ns, blocks in grouped.items():
        if ns is not None:
            sections.append(f"namespace = {ns}")
        sections.extend(b for b in blocks if b)

    return "\n\n".join(sections).rstrip() + "\n"


def _render_localisation(entries: list[PatchEntry]) -> str:
    lines: list[str] = ["l_english:"]
    for entry in entries:
        cleaned = entry.content.lstrip("\ufeff")
        for raw_line in cleaned.splitlines():
            if not raw_line.strip():
                continue
            if _LOCA_HEADER_RE.match(raw_line):
                continue
            lines.append(" " + raw_line.lstrip())
    return "\ufeff" + "\n".join(lines) + "\n"


def _render_generic_text(entries: list[PatchEntry], local_vars: dict[str, str]) -> str:
    sections: list[str] = []
    vars_block = _format_local_vars(local_vars)
    if vars_block:
        sections.append(vars_block)
    for entry in entries:
        body = entry.content.strip()
        if body:
            sections.append(body)
    return "\n\n".join(sections).rstrip() + "\n"


def validate_patch_entry(entry: PatchEntry, slug: str) -> str:
    """Validate an entry's target path (and blob path if binary) before persisting to disk."""
    relpath = _resolve_entry_relpath(entry, slug)
    if entry.content_kind == "binary" and entry.blob_path:
        _validate_safe_relpath(entry.blob_path)
    return relpath


def _rename_with_retry(src: Path, dst: Path) -> None:
    """Rename, waiting up to about two seconds while another program (often antivirus) has a file open."""
    for attempt in range(10):
        try:
            src.rename(dst)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05 * (attempt + 1))


def _shared_path_error(relpath: str) -> FilenameSelectionError:
    return FilenameSelectionError(
        status_code=409,
        reason=(
            f"A full-file override owns all of '{relpath}', but another entry in this patch writes "
            "different content to the same path. Delete one of the two entries."
        ),
        blocking_relpath=relpath,
    )


def materialize_patch_tree(
    patch_dir: Path,
    slug: str,
    entries: list[PatchEntry],
) -> list[str]:
    """Deterministically rebuild `patch_dir/mod_tree/` atomically from `entries` and `blobs/`."""
    mod_tree = patch_dir / "mod_tree"
    for stale_backup in patch_dir.glob(".mod_tree.old.*"):
        shutil.rmtree(stale_backup, ignore_errors=True)
    staging = patch_dir / ".mod_tree.tmp"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    patch_dir_resolved = patch_dir.resolve()
    staging_resolved = staging.resolve()

    generated: set[str] = set()
    generated_lower: dict[str, str] = {}
    text_groups: dict[str, list[PatchEntry]] = {}
    whole_files: dict[str, str | bytes] = {}

    def _register_relpath(relpath: str) -> None:
        key = relpath.lower()
        prev = generated_lower.get(key)
        if prev is not None and prev != relpath:
            raise FilenameSelectionError(
                status_code=409,
                reason=f"Case-insensitive filename collision between '{prev}' and '{relpath}'.",
                blocking_relpath=relpath,
            )
        generated_lower[key] = relpath
        generated.add(relpath)

    def _write_text(relpath: str, text: str) -> None:
        dst = staging / relpath
        if not dst.resolve().is_relative_to(staging_resolved):
            raise ValueError(f"Target path escapes mod_tree: {relpath!r}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        # Same bytes on every OS, also for entries stored with CRLF by older versions.
        dst.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")

    try:
        for entry in entries:
            relpath = _resolve_entry_relpath(entry, slug)
            if entry.content_kind == "binary":
                if not entry.blob_path:
                    raise ValueError(f"Binary entry '{entry.entry_id}' is missing blob_path")
                blob_rel = _validate_safe_relpath(entry.blob_path)
                src_blob = patch_dir / blob_rel
                if not src_blob.resolve().is_relative_to(patch_dir_resolved):
                    raise ValueError(f"Blob path escapes patch_dir: {entry.blob_path!r}")
                data = src_blob.read_bytes()
                if whole_files.setdefault(relpath, data) != data:
                    raise _shared_path_error(relpath)
            elif entry.tier == "file":
                normalized = entry.content.replace("\r\n", "\n")
                if whole_files.setdefault(relpath, normalized) != normalized:
                    raise _shared_path_error(relpath)
            else:
                text_groups.setdefault(relpath, []).append(entry)

        for relpath, content in whole_files.items():
            if relpath in text_groups:
                raise _shared_path_error(relpath)
            _register_relpath(relpath)
            if isinstance(content, bytes):
                dst = staging / relpath
                if not dst.resolve().is_relative_to(staging_resolved):
                    raise ValueError(f"Target path escapes mod_tree: {relpath!r}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(content)
                continue
            # Reading a source drops its BOM, and the game needs one on localisation files.
            bom = "\ufeff" if relpath.lower().endswith(".yml") else ""
            _write_text(relpath, bom + content.removeprefix("\ufeff"))

        final_groups: dict[str, tuple[list[PatchEntry], dict[str, str]]] = {}
        reserved_lower: set[str] = set(generated_lower.keys()) | {rp.lower() for rp in text_groups}

        for relpath, group_entries in text_groups.items():
            is_txt = relpath.lower().endswith(".txt")
            if not is_txt:
                merged_vars: dict[str, str] = {}
                for e in group_entries:
                    merged_vars.update(e.local_vars)
                final_groups[relpath] = (group_entries, merged_vars)
                continue

            accepted_vars: dict[str, str] = {}
            main_entries: list[PatchEntry] = []

            for e in group_entries:
                has_conflict = any(
                    var_name in accepted_vars and accepted_vars[var_name] != var_val
                    for var_name, var_val in e.local_vars.items()
                )
                if has_conflict:
                    p = PurePosixPath(relpath)
                    base_candidate = f"{p.stem}_{e.entry_id}"
                    split_rel = _validate_safe_relpath(
                        str(p.with_name(f"{base_candidate}{p.suffix}"))
                    )
                    suffix_idx = 2
                    while split_rel.lower() in reserved_lower:
                        split_rel = _validate_safe_relpath(
                            str(p.with_name(f"{base_candidate}_{suffix_idx}{p.suffix}"))
                        )
                        suffix_idx += 1
                    reserved_lower.add(split_rel.lower())
                    final_groups[split_rel] = ([e], dict(e.local_vars))
                else:
                    main_entries.append(e)
                    accepted_vars.update(e.local_vars)

            if main_entries:
                final_groups[relpath] = (main_entries, accepted_vars)

        for relpath, (group_entries, local_vars) in final_groups.items():
            _register_relpath(relpath)
            norm_lower = relpath.lower()
            if norm_lower.startswith("common/defines/"):
                rendered = _render_defines(group_entries, local_vars)
            elif norm_lower.startswith("events/"):
                rendered = _render_events(group_entries, local_vars)
            elif norm_lower.startswith("localisation/") or norm_lower.endswith(".yml"):
                rendered = _render_localisation(group_entries)
            else:
                rendered = _render_generic_text(group_entries, local_vars)

            _write_text(relpath, rendered)

        backup: Path | None = None
        if mod_tree.exists():
            backup = patch_dir / f".mod_tree.old.{uuid.uuid4().hex[:8]}"
            _rename_with_retry(mod_tree, backup)
        try:
            _rename_with_retry(staging, mod_tree)
        except Exception as exc:
            if backup is not None and backup.exists() and not mod_tree.exists():
                try:
                    _rename_with_retry(backup, mod_tree)
                except OSError as restore_exc:
                    raise RuntimeError(
                        f"Failed to replace {mod_tree} ({exc}), and could not restore the "
                        f"previous tree from {backup} ({restore_exc})."
                    ) from exc
            raise
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    return sorted(generated)
