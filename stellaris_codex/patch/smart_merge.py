"""Field-level 3-way and 2-way Clausewitz smart merger."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from stellaris_codex.formats.clausewitz import (
    BLOCK_TYPE_IDENTITY_FIELDS,
    TEMPLATE_IDENTITY_FIELDS,
    _find_matching_rbrace,
    _hash_tokens,
    _tokenize_clausewitz,
    extract_clausewitz_objects,
)
from stellaris_codex.index.rules import is_truncation_folder
from stellaris_codex.patch.materializer import (
    TRUNCATION_BLOCK_REASON,
    extract_referenced_local_vars,
)

MergeFieldStatus = Literal[
    "agreed",
    "auto_left",
    "auto_right",
    "auto_both",
    "only_left",
    "only_right",
    "removed_left",
    "removed_right",
    "conflict",
]
MergeChoice = Literal["left", "right", "both", "base", "omit"]

_BLOCKED_RULES = {"MERGE", "DUPL", "REPLACE_PATH"}
_BOTH_WARNING = "Both sides modified or replaced this block; choosing Both may stack modifiers."


@dataclass(frozen=True)
class MergeField:
    key: str
    repeatable: bool
    required: bool = False
    status: MergeFieldStatus = "agreed"
    default_choice: MergeChoice = "left"
    base_raw: str | None = None
    left_raw: str | None = None
    right_raw: str | None = None
    both_raw: str | None = None
    both_warning: str | None = None


@dataclass(frozen=True)
class MergePreview:
    conflict_id: str
    supported: bool
    reason: str | None = None
    mode: Literal["3way", "2way"] = "2way"
    base_layer: int | None = None
    left_layer: int = 0
    right_layer: int = 0
    header: str = ""
    footer: str = ""
    fields: list[MergeField] = field(default_factory=list)
    summary: dict[str, int] = field(default_factory=dict)
    default_merged_text: str = ""
    var_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Statement:
    key: str
    raw: str
    norm_hash: str
    is_block: bool


def _slice_normalized(text: str, start: int, end: int) -> str:
    raw = text[start:end]
    if "\n" not in raw:
        return raw
    line_start = text.rfind("\n", 0, start) + 1
    prefix = text[line_start:start]
    base_indent = prefix if prefix and prefix.strip() == "" else ""
    if not base_indent:
        return raw
    lines = raw.splitlines()
    out = [lines[0]]
    for line in lines[1:]:
        if line.startswith(base_indent):
            out.append(line[len(base_indent) :])
        else:
            out.append(line)
    return "\n".join(out)


def _extend_to_inline_comment(text: str, end_pos: int) -> int:
    """Extend statement end offset to include a trailing same-line '#' comment if present."""
    n = len(text)
    j = end_pos
    while j < n and text[j] in (" ", "\t"):
        j += 1
    if j < n and text[j] == "#":
        nl = text.find("\n", j)
        if nl == -1:
            return len(text.rstrip("\r"))
        return nl - 1 if nl > 0 and text[nl - 1] == "\r" else nl
    return end_pos


def _leading_comment_start(text: str, prev_end: int, stmt_start: int) -> int:
    """Return the start offset of any standalone '#' comment lines between prev_end and stmt_start."""
    if prev_end >= stmt_start:
        return stmt_start
    gap = text[prev_end:stmt_start]
    if "#" not in gap:
        return stmt_start
    # Walk lines in gap; start from the first line that begins with '#' (after optional whitespace).
    pos = prev_end
    for raw_line in gap.splitlines(keepends=True):
        stripped = raw_line.lstrip(" \t")
        if stripped.startswith("#"):
            return pos + (len(raw_line) - len(stripped))
        pos += len(raw_line)
    return stmt_start


def _coalesce_control_flow_chains(statements: list[_Statement]) -> list[_Statement]:
    """Group `if` followed by `else_if`/`else` blocks into a single atomic statement."""
    out: list[_Statement] = []
    i = 0
    n = len(statements)
    while i < n:
        cur = statements[i]
        if cur.key.lower() == "if":
            chain = [cur]
            j = i + 1
            while j < n and statements[j].key.lower() in ("else_if", "else"):
                chain.append(statements[j])
                j += 1
            if len(chain) > 1:
                h = hashlib.sha256()
                for item in chain:
                    h.update(item.norm_hash.encode("ascii"))
                    h.update(b"\0")
                out.append(
                    _Statement(
                        key=cur.key,
                        raw="\n".join(item.raw for item in chain),
                        norm_hash=h.hexdigest(),
                        is_block=True,
                    )
                )
                i = j
                continue
        out.append(cur)
        i += 1
    return out


def _extract_block_statements(text: str) -> tuple[str, str, str, list[_Statement]]:
    """Parse a single outer `{ ... }` Clausewitz block into header, footer, and depth-1 statements."""
    tokens, warnings = _tokenize_clausewitz(text)
    if not tokens:
        raise ValueError("Empty Clausewitz block.")

    if tokens[0].kind == "RBRACE":
        raise ValueError("Unbalanced braces in Clausewitz block.")

    if (
        len(tokens) < 4
        or tokens[0].kind not in ("ATOM", "QSTR")
        or tokens[1].kind != "OP"
        or tokens[2].kind != "LBRACE"
    ):
        raise ValueError("Block does not start with a braced Clausewitz object.")

    outer_rbrace_idx, closed = _find_matching_rbrace(tokens, 2)
    if not closed:
        raise ValueError("Unbalanced braces in Clausewitz block.")

    if outer_rbrace_idx + 1 < len(tokens) and tokens[outer_rbrace_idx + 1].kind == "RBRACE":
        raise ValueError("Unbalanced braces in Clausewitz block.")

    outer_end_line = tokens[outer_rbrace_idx].line
    for w in warnings:
        if w.startswith("Line "):
            line_part = w.split(":", 1)[0].removeprefix("Line ").strip()
            if line_part.isdigit() and int(line_part) <= outer_end_line:
                raise ValueError(f"Malformed Clausewitz syntax: {w}")

    header_key = tokens[0].value
    header = text[tokens[0].start : tokens[2].end]
    footer = "}"

    statements: list[_Statement] = []
    prev_end = tokens[2].end
    i = 3
    while i < outer_rbrace_idx:
        tok = tokens[i]
        if tok.kind in ("ATOM", "QSTR") and i + 1 < outer_rbrace_idx and tokens[i + 1].kind == "OP":
            key = tok.value
            if i + 2 >= outer_rbrace_idx:
                raise ValueError("Malformed statement in Clausewitz block.")
            val_tok = tokens[i + 2]
            if val_tok.kind == "LBRACE":
                rbrace_idx, stmt_closed = _find_matching_rbrace(tokens, i + 2)
                if not stmt_closed or rbrace_idx >= outer_rbrace_idx:
                    raise ValueError("Unbalanced braces in Clausewitz block.")
                eff_start = _leading_comment_start(text, prev_end, tok.start)
                eff_end = _extend_to_inline_comment(text, tokens[rbrace_idx].end)
                raw = _slice_normalized(text, eff_start, eff_end)
                norm_hash = _hash_tokens(tokens, i, rbrace_idx + 1)
                statements.append(_Statement(key=key, raw=raw, norm_hash=norm_hash, is_block=True))
                prev_end = eff_end
                i = rbrace_idx + 1
                continue
            if (
                val_tok.kind == "ATOM"
                and val_tok.value.lower() in ("rgb", "hsv", "hsv360")
                and i + 3 < outer_rbrace_idx
                and tokens[i + 3].kind == "LBRACE"
            ):
                rbrace_idx, stmt_closed = _find_matching_rbrace(tokens, i + 3)
                if not stmt_closed or rbrace_idx >= outer_rbrace_idx:
                    raise ValueError("Unbalanced braces in Clausewitz block.")
                eff_start = _leading_comment_start(text, prev_end, tok.start)
                eff_end = _extend_to_inline_comment(text, tokens[rbrace_idx].end)
                raw = _slice_normalized(text, eff_start, eff_end)
                norm_hash = _hash_tokens(tokens, i, rbrace_idx + 1)
                statements.append(_Statement(key=key, raw=raw, norm_hash=norm_hash, is_block=False))
                prev_end = eff_end
                i = rbrace_idx + 1
                continue
            if val_tok.kind in ("ATOM", "QSTR"):
                eff_start = _leading_comment_start(text, prev_end, tok.start)
                eff_end = _extend_to_inline_comment(text, val_tok.end)
                raw = _slice_normalized(text, eff_start, eff_end)
                norm_hash = _hash_tokens(tokens, i, i + 3)
                statements.append(_Statement(key=key, raw=raw, norm_hash=norm_hash, is_block=False))
                prev_end = eff_end
                i += 3
                continue
            raise ValueError("Malformed statement in Clausewitz block.")

        if tok.kind in ("ATOM", "QSTR"):
            eff_start = _leading_comment_start(text, prev_end, tok.start)
            eff_end = _extend_to_inline_comment(text, tok.end)
            raw = _slice_normalized(text, eff_start, eff_end)
            norm_hash = _hash_tokens(tokens, i, i + 1)
            statements.append(_Statement(key=tok.value, raw=raw, norm_hash=norm_hash, is_block=False))
            prev_end = eff_end
            i += 1
            continue

        if tok.kind == "LBRACE":
            rbrace_idx, stmt_closed = _find_matching_rbrace(tokens, i)
            if not stmt_closed or rbrace_idx >= outer_rbrace_idx:
                raise ValueError("Unbalanced braces in Clausewitz block.")
            eff_start = _leading_comment_start(text, prev_end, tok.start)
            eff_end = _extend_to_inline_comment(text, tokens[rbrace_idx].end)
            raw = _slice_normalized(text, eff_start, eff_end)
            norm_hash = _hash_tokens(tokens, i, rbrace_idx + 1)
            statements.append(_Statement(key=raw, raw=raw, norm_hash=norm_hash, is_block=True))
            prev_end = eff_end
            i = rbrace_idx + 1
            continue

        raise ValueError("Unexpected token in Clausewitz block.")

    trailing_gap = text[prev_end : tokens[outer_rbrace_idx].start]
    trailing_comments = [
        ln.strip()
        for ln in trailing_gap.splitlines()
        if ln.strip().startswith("#")
    ]
    if trailing_comments:
        footer = "\n".join([*(f"    {ln}" for ln in trailing_comments), "}"])

    return header_key, header, footer, _coalesce_control_flow_chains(statements)


def _has_unquoted_comment(raw: str | None) -> bool:
    if not raw:
        return False
    in_quote = False
    escaped = False
    for ch in raw:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_quote:
            escaped = True
        elif ch == '"':
            in_quote = not in_quote
        elif ch == "#" and not in_quote:
            return True
    return False


def _find_interleaved_repeated_key(statements: list[_Statement]) -> str | None:
    """Return the first key that reappears after a different key, or None if all repeats are contiguous."""
    closed_keys: set[str] = set()
    prev_key: str | None = None
    for stmt in statements:
        k = stmt.key.lower()
        if k != prev_key:
            if k in closed_keys:
                return stmt.key
            if prev_key is not None:
                closed_keys.add(prev_key)
            prev_key = k
    return None


def _merge_footers(left_footer: str, right_footer: str) -> str:
    if left_footer == "}" and right_footer == "}":
        return "}"
    if left_footer == "}":
        return right_footer
    if right_footer == "}" or left_footer == right_footer:
        return left_footer
    combined: list[str] = []
    for src in (left_footer, right_footer):
        for ln in src.splitlines():
            if ln.strip() != "}" and ln not in combined:
                combined.append(ln)
    return "\n".join([*combined, "}"])


def _group_by_key(statements: list[_Statement]) -> dict[str, list[_Statement]]:
    grouped: dict[str, list[_Statement]] = {}
    for stmt in statements:
        grouped.setdefault(stmt.key, []).append(stmt)
    return grouped


def _join_occurrences(occs: list[_Statement]) -> str | None:
    if not occs:
        return None
    return "\n".join(o.raw for o in occs)


def _hashes(occs: list[_Statement]) -> tuple[str, ...] | None:
    if not occs:
        return None
    return tuple(o.norm_hash for o in occs)


def _subtract_base_occurrences(
    base_occs: list[_Statement],
    side_occs: list[_Statement],
) -> list[_Statement]:
    """Return `side_occs` with one matching occurrence removed per `base_occs` item."""
    remaining_base = Counter(o.norm_hash for o in base_occs)
    added: list[_Statement] = []
    for occ in side_occs:
        if remaining_base[occ.norm_hash] > 0:
            remaining_base[occ.norm_hash] -= 1
        else:
            added.append(occ)
    return added


def _build_union_both_raw(
    base_occs: list[_Statement],
    left_occs: list[_Statement],
    right_occs: list[_Statement],
) -> str:
    right_added = _subtract_base_occurrences(base_occs, right_occs)
    left_added = _subtract_base_occurrences(base_occs, left_occs)
    seen_hashes = {o.norm_hash for o in base_occs} | {o.norm_hash for o in right_added}

    combined: list[_Statement] = [*base_occs, *right_added]
    for occ in left_added:
        if occ.norm_hash not in seen_hashes:
            combined.append(occ)
            seen_hashes.add(occ.norm_hash)
    return "\n".join(o.raw for o in combined)


def _build_conflict_both_raw(
    left_occs: list[_Statement],
    right_occs: list[_Statement],
) -> str:
    seen_hashes = {o.norm_hash for o in right_occs}
    combined: list[_Statement] = [*right_occs]
    for occ in left_occs:
        if occ.norm_hash not in seen_hashes:
            combined.append(occ)
            seen_hashes.add(occ.norm_hash)
    return "\n".join(o.raw for o in combined)


def _check_eligibility(tier: str, rule: str, category: str) -> str | None:
    if tier != "object":
        return "Smart Merge is only supported for object-level conflicts."
    norm_rule = rule.strip().upper()
    if norm_rule == "FIOS_TRUNCATE" or is_truncation_folder(category):
        return TRUNCATION_BLOCK_REASON
    if norm_rule in _BLOCKED_RULES:
        return f"Rule '{norm_rule}' is not eligible for Smart Merge."
    norm_cat = category.replace("\\", "/").strip("/").lower()
    if norm_cat == "localisation" or norm_cat.startswith("localisation/"):
        return "Localisation files are not supported by Smart Merge."
    if norm_cat == "common/defines" or norm_cat.startswith("common/defines/"):
        return "Defines files are not supported by Smart Merge."
    if norm_cat == "common/scripted_variables" or norm_cat.startswith("common/scripted_variables/"):
        return "Scripted variables files are not supported by Smart Merge."
    return None


def detect_var_collisions(
    left_file_text: str | None,
    left_block_text: str,
    right_file_text: str | None,
    right_block_text: str,
) -> list[str]:
    """Compare `@var` definitions referenced by Left and Right blocks; warn on differing values."""
    if not left_file_text or not right_file_text:
        return []
    left_vars = extract_referenced_local_vars(left_file_text, left_block_text)
    right_vars = extract_referenced_local_vars(right_file_text, right_block_text)
    warnings: list[str] = []
    for var_name in sorted(set(left_vars) & set(right_vars)):
        if left_vars[var_name] != right_vars[var_name]:
            warnings.append(
                f"{var_name}: Left defines {left_vars[var_name]!r}, Right defines {right_vars[var_name]!r}"
            )
    return warnings


def assemble_merged_block(
    preview: MergePreview,
    choices: dict[str, MergeChoice] | None = None,
    *,
    category: str = "",
    object_id: str = "",
) -> str:
    """Assemble a Clausewitz block from `preview` and per-key `choices`, validating re-parse."""
    body_lines: list[str] = []
    for f in preview.fields:
        choice: MergeChoice = choices.get(f.key, f.default_choice) if choices else f.default_choice
        if choice == "omit":
            if f.required:
                raise ValueError(f"Field '{f.key}' is required and cannot be omitted.")
            continue

        selected_raw: str | None
        if choice == "left":
            selected_raw = f.left_raw
        elif choice == "right":
            selected_raw = f.right_raw
        elif choice == "base":
            selected_raw = f.base_raw
        elif choice == "both":
            selected_raw = f.both_raw
        else:
            raise ValueError(f"Unknown merge choice '{choice}' for field '{f.key}'.")

        if not selected_raw:
            continue

        in_quote = False
        for line in selected_raw.splitlines():
            if in_quote:
                # Preserve exact indentation/content inside multi-line quoted string literals
                body_lines.append(line)
            elif line.strip():
                body_lines.append(f"    {line}")
            else:
                body_lines.append("")

            escaped = False
            for ch in line:
                if escaped:
                    escaped = False
                    continue
                if ch == "\\" and in_quote:
                    escaped = True
                elif ch == '"':
                    in_quote = not in_quote
                elif ch == "#" and not in_quote:
                    break

    if body_lines:
        assembled = f"{preview.header}\n" + "\n".join(body_lines) + f"\n{preview.footer}"
    else:
        assembled = f"{preview.header}\n{preview.footer}"

    norm_cat = category.replace("\\", "/").strip("/").lower()
    header_key = preview.header.split("=", 1)[0].strip().lower()
    is_events = (
        norm_cat == "events"
        or norm_cat.startswith("events/")
        or header_key == "event"
        or header_key.endswith("_event")
    )
    if is_events:
        relpath = "events/smart_merge.txt"
    elif norm_cat in TEMPLATE_IDENTITY_FIELDS or norm_cat in BLOCK_TYPE_IDENTITY_FIELDS:
        relpath = f"{norm_cat}/smart_merge.txt"
    else:
        relpath = "common/smart_merge/smart_merge.txt"
    objs, parse_warnings = extract_clausewitz_objects(assembled, relpath)
    if parse_warnings or len(objs) != 1:
        raise ValueError(
            f"Assembled block failed Clausewitz re-parse validation (objects={len(objs)}, warnings={parse_warnings})."
        )
    if object_id and objs[0].object_id != object_id:
        raise ValueError(
            f"Assembled block object_id '{objs[0].object_id}' does not match expected '{object_id}'."
        )
    return assembled


def _classify_merge_field(
    key: str,
    mode: Literal["3way", "2way"],
    is_events: bool,
    b_occs: list[_Statement],
    l_occs: list[_Statement],
    r_occs: list[_Statement],
) -> MergeField:
    """Classify one field key across base/left/right occurrences into a `MergeField`."""
    block_hashes = {o.norm_hash for o in (*b_occs, *l_occs, *r_occs) if o.is_block}
    repeatable = (
        len(b_occs) > 1
        or len(l_occs) > 1
        or len(r_occs) > 1
        or len(block_hashes) > 1
    )
    required = is_events and key == "id"

    b_raw = _join_occurrences(b_occs)
    l_raw = _join_occurrences(l_occs)
    r_raw = _join_occurrences(r_occs)

    b_hash = _hashes(b_occs)
    l_hash = _hashes(l_occs)
    r_hash = _hashes(r_occs)

    both_raw: str | None = None
    both_warning: str | None = None

    if mode == "3way":
        qualifies_auto_both = False
        if repeatable and l_occs and r_occs and l_hash != r_hash:
            b_counts = Counter(o.norm_hash for o in b_occs)
            l_counts = Counter(o.norm_hash for o in l_occs)
            r_counts = Counter(o.norm_hash for o in r_occs)
            if (
                b_counts <= l_counts
                and b_counts <= r_counts
                and len(l_occs) > len(b_occs)
                and len(r_occs) > len(b_occs)
            ):
                qualifies_auto_both = True

        if qualifies_auto_both:
            status: MergeFieldStatus = "auto_both"
            default_choice: MergeChoice = "both"
            both_raw = _build_union_both_raw(b_occs, l_occs, r_occs)
        elif l_hash == r_hash:
            status = "agreed"
            default_choice = (
                "right"
                if _has_unquoted_comment(r_raw) and not _has_unquoted_comment(l_raw)
                else "left"
            )
        elif l_hash == b_hash and r_hash != b_hash:
            if r_hash is None:
                status = "removed_right"
                default_choice = "omit"
            else:
                status = "auto_right"
                default_choice = "right"
        elif r_hash == b_hash and l_hash != b_hash:
            if l_hash is None:
                status = "removed_left"
                default_choice = "right"
            else:
                status = "auto_left"
                default_choice = "left"
        else:
            status = "conflict"
            default_choice = "right"
            if repeatable and l_occs and r_occs:
                candidate_both = _build_conflict_both_raw(l_occs, r_occs)
                if candidate_both != l_raw and candidate_both != r_raw:
                    both_raw = candidate_both
                    both_warning = _BOTH_WARNING
    else:
        if l_hash == r_hash:
            status = "agreed"
            default_choice = (
                "right"
                if _has_unquoted_comment(r_raw) and not _has_unquoted_comment(l_raw)
                else "left"
            )
        elif r_hash is None:
            status = "only_left"
            default_choice = "left"
        elif l_hash is None:
            status = "only_right"
            default_choice = "right"
        else:
            status = "conflict"
            default_choice = "right"
            if (
                repeatable
                and any(o.is_block for o in l_occs)
                and any(o.is_block for o in r_occs)
            ):
                candidate_both = _build_conflict_both_raw(l_occs, r_occs)
                if candidate_both != l_raw and candidate_both != r_raw:
                    both_raw = candidate_both
                    both_warning = _BOTH_WARNING

    return MergeField(
        key=key,
        repeatable=repeatable,
        required=required,
        status=status,
        default_choice=default_choice,
        base_raw=b_raw,
        left_raw=l_raw,
        right_raw=r_raw,
        both_raw=both_raw,
        both_warning=both_warning,
    )


def build_merge_preview(
    conflict_id: str = "",
    tier: str = "object",
    rule: str = "FIOS",
    category: str = "",
    object_id: str = "",
    left_layer: int = 1,
    right_layer: int = 2,
    left_text: str = "",
    right_text: str = "",
    base_layer: int | None = None,
    base_text: str | None = None,
    left_file_text: str | None = None,
    right_file_text: str | None = None,
) -> MergePreview:
    """Build a 3-way or 2-way field-level merge preview for a Clausewitz object conflict."""
    is_3way = base_text is not None and base_layer is not None and base_layer not in (left_layer, right_layer)
    mode: Literal["3way", "2way"] = "3way" if is_3way else "2way"
    effective_base_layer = base_layer if is_3way else None

    ineligible_reason = _check_eligibility(tier, rule, category)
    if ineligible_reason is not None:
        return MergePreview(
            conflict_id=conflict_id,
            supported=False,
            reason=ineligible_reason,
            mode=mode,
            base_layer=effective_base_layer,
            left_layer=left_layer,
            right_layer=right_layer,
        )

    try:
        left_hkey, left_header, left_footer, left_stmts = _extract_block_statements(left_text)
        _, _, right_footer, right_stmts = _extract_block_statements(right_text)
        base_stmts: list[_Statement] = []
        if is_3way and base_text is not None:
            _, _, _, base_stmts = _extract_block_statements(base_text)
    except ValueError as exc:
        return MergePreview(
            conflict_id=conflict_id,
            supported=False,
            reason=str(exc),
            mode=mode,
            base_layer=effective_base_layer,
            left_layer=left_layer,
            right_layer=right_layer,
        )

    for side_label, side_stmts in (("Base", base_stmts), ("Left", left_stmts), ("Right", right_stmts)):
        interleaved_key = _find_interleaved_repeated_key(side_stmts)
        if interleaved_key is not None:
            return MergePreview(
                conflict_id=conflict_id,
                supported=False,
                reason=(
                    f"{side_label} repeats '{interleaved_key}' around other statements; "
                    "Smart Merge refuses to reorder non-contiguous statements. Use Raw Text Edit."
                ),
                mode=mode,
                base_layer=effective_base_layer,
                left_layer=left_layer,
                right_layer=right_layer,
            )

    merged_footer = _merge_footers(left_footer, right_footer)

    base_grouped = _group_by_key(base_stmts)
    left_grouped = _group_by_key(left_stmts)
    right_grouped = _group_by_key(right_stmts)

    # Deterministic key ordering: base -> right -> left
    ordered_keys: list[str] = list(
        dict.fromkeys([*base_grouped.keys(), *right_grouped.keys(), *left_grouped.keys()])
    )

    norm_cat = category.replace("\\", "/").strip("/").lower()
    is_events = (
        norm_cat == "events"
        or norm_cat.startswith("events/")
        or left_hkey.lower() == "event"
        or left_hkey.lower().endswith("_event")
    )

    fields: list[MergeField] = [
        _classify_merge_field(
            key,
            mode,
            is_events,
            base_grouped.get(key, []),
            left_grouped.get(key, []),
            right_grouped.get(key, []),
        )
        for key in ordered_keys
    ]

    agreed_count = sum(1 for f in fields if f.status == "agreed")
    conflicts_count = sum(1 for f in fields if f.status == "conflict")
    summary = {
        "total": len(fields),
        "agreed": agreed_count,
        "auto_merged": len(fields) - agreed_count - conflicts_count,
        "conflicts": conflicts_count,
    }

    var_warnings = detect_var_collisions(left_file_text, left_text, right_file_text, right_text)

    preview = MergePreview(
        conflict_id=conflict_id,
        supported=True,
        reason=None,
        mode=mode,
        base_layer=effective_base_layer,
        left_layer=left_layer,
        right_layer=right_layer,
        header=left_header,
        footer=merged_footer,
        fields=fields,
        summary=summary,
        default_merged_text="",
        var_warnings=var_warnings,
    )

    try:
        default_merged_text = assemble_merged_block(
            preview,
            category=category,
            object_id=object_id,
        )
    except ValueError as exc:
        return MergePreview(
            conflict_id=conflict_id,
            supported=False,
            reason=str(exc),
            mode=mode,
            base_layer=effective_base_layer,
            left_layer=left_layer,
            right_layer=right_layer,
        )

    return MergePreview(
        conflict_id=preview.conflict_id,
        supported=preview.supported,
        reason=preview.reason,
        mode=preview.mode,
        base_layer=preview.base_layer,
        left_layer=preview.left_layer,
        right_layer=preview.right_layer,
        header=preview.header,
        footer=preview.footer,
        fields=preview.fields,
        summary=preview.summary,
        default_merged_text=default_merged_text,
        var_warnings=preview.var_warnings,
    )
