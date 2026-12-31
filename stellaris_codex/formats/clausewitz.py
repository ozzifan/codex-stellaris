"""Pure-Python Clausewitz `.txt` tokenizer and top-level block extractor."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from stellaris_codex.model.types import ObjectDef


@dataclass(frozen=True)
class _Token:
    kind: str  # "ATOM", "QSTR", "OP", "LBRACE", "RBRACE"
    value: str
    line: int
    start: int = 0
    end: int = 0


_TWO_CHAR_OPS = (">=", "<=", "!=", "?=")
_ONE_CHAR_OPS = ("=", "<", ">")

TEMPLATE_IDENTITY_FIELDS: dict[str, tuple[frozenset[str] | None, str]] = {
    "common/component_templates": (
        frozenset(
            {
                "utility_component_template",
                "weapon_component_template",
                "strike_craft_component_template",
            }
        ),
        "key",
    ),
    "common/component_sets": (frozenset({"component_set"}), "key"),
    "common/section_templates": (frozenset({"ship_section_template"}), "key"),
    "common/message_types": (frozenset({"message_type"}), "key"),
    "common/special_projects": (frozenset({"special_project"}), "key"),
    "common/global_ship_designs": (frozenset({"ship_design"}), "name"),
    "common/ship_behaviors": (frozenset({"ship_behavior"}), "name"),
    "common/scripted_loc": (None, "name"),
    "common/ambient_objects": (frozenset({"ambient_object"}), "name"),
    "common/random_names": (None, "key"),
}

BLOCK_TYPE_IDENTITY_FIELDS: dict[str, dict[str, str]] = {
    "common/planet_classes": {"random_list": "name"},
}

UNIDENTIFIED_BLOCKS_NOTE = "not indexed:"


def starts_with_clausewitz_assignment(text: str, pos: int = 0) -> bool:
    """Return True if ``text[pos:]`` begins (after horizontal whitespace) with ``key =`` or ``@var =``."""
    n = len(text)
    k = pos
    while k < n and text[k] in (" ", "\t"):
        k += 1
    if k >= n:
        return False
    if text[k] == '"':
        k += 1
        closed = False
        while k < n and text[k] not in ("\r", "\n"):
            if text[k] == "\\" and k + 1 < n:
                k += 2
                continue
            if text[k] == '"':
                k += 1
                closed = True
                break
            k += 1
        if not closed:
            return False
    elif text[k] == "@":
        k += 1
        name_start = k
        while k < n and (text[k].isalnum() or text[k] == "_"):
            k += 1
        if k == name_start:
            return False
    elif text[k].isalnum() or text[k] == "_":
        while k < n and (text[k].isalnum() or text[k] in ("_", ".", ":", "-")):
            k += 1
    else:
        return False
    while k < n and text[k] in (" ", "\t"):
        k += 1
    return k < n and text[k] == "=" and (k + 1 >= n or text[k + 1] != "=")


def _tokenize_clausewitz(text: str) -> tuple[list[_Token], list[str]]:
    tokens: list[_Token] = []
    warnings: list[str] = []
    i = 0
    n = len(text)
    line = 1

    while i < n:
        ch = text[i]

        if ch == "\n":
            line += 1
            i += 1
            continue

        if ch.isspace():
            i += 1
            continue

        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue

        if ch == "{":
            tokens.append(_Token("LBRACE", "{", line, i, i + 1))
            i += 1
            continue

        if ch == "}":
            tokens.append(_Token("RBRACE", "}", line, i, i + 1))
            i += 1
            continue

        if i + 1 < n and text[i : i + 2] in _TWO_CHAR_OPS:
            tokens.append(_Token("OP", text[i : i + 2], line, i, i + 2))
            i += 2
            continue

        if ch in _ONE_CHAR_OPS:
            tokens.append(_Token("OP", ch, line, i, i + 1))
            i += 1
            continue

        if ch == '"':
            start_line = line
            str_start = i
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\n":
                    line += 1
                    buf.append(c)
                    i += 1
                elif c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt == "n":
                        buf.append("\n")
                    elif nxt == "t":
                        buf.append("\t")
                    elif nxt == "r":
                        buf.append("\r")
                    else:
                        buf.append(nxt)
                    i += 2
                elif c == '"':
                    closed = True
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            if not closed:
                warnings.append(f"Line {start_line}: Unterminated quoted string")
            tokens.append(_Token("QSTR", "".join(buf), start_line, str_start, i))
            continue

        if ch == "@" and i + 1 < n and text[i + 1] == "[":
            start = i
            start_line = line
            depth = 1
            j = i + 2
            closed = False
            while j < n:
                c = text[j]
                if c == "#":
                    while j < n and text[j] != "\n":
                        j += 1
                    continue
                if c == "\n":
                    if starts_with_clausewitz_assignment(text, j + 1):
                        break
                    line += 1
                    j += 1
                    continue
                if c == "\r":
                    j += 1
                    continue
                if c in ("{", "}"):
                    break
                if c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        closed = True
                        break
                j += 1
            if not closed:
                warnings.append(f"Line {start_line}: Unterminated inline math '@['")
            i = j
            tokens.append(_Token("ATOM", text[start:i], start_line, start, i))
            continue

        start = i
        while (
            i < n
            and not text[i].isspace()
            and text[i] not in ("{", "}", "#", '"', "=", "<", ">")
            and not (i + 1 < n and text[i : i + 2] in _TWO_CHAR_OPS)
        ):
            i += 1
        tokens.append(_Token("ATOM", text[start:i], line, start, i))

    return tokens, warnings


def _hash_tokens(tokens: list[_Token], start: int, end: int) -> str:
    h = hashlib.sha256()
    for tok in tokens[start:end]:
        h.update(tok.kind.encode("ascii"))
        h.update(b":")
        h.update(tok.value.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def _find_matching_rbrace(tokens: list[_Token], lbrace_idx: int) -> tuple[int, bool]:
    """Return (rbrace_idx_inclusive_or_eof, was_closed)."""
    depth = 1
    i = lbrace_idx + 1
    n = len(tokens)
    while i < n:
        if tokens[i].kind == "LBRACE":
            depth += 1
        elif tokens[i].kind == "RBRACE":
            depth -= 1
            if depth == 0:
                return i, True
        i += 1
    return n - 1, False


def _extract_direct_child_value(
    tokens: list[_Token],
    lbrace_idx: int,
    rbrace_idx: int,
    field: str,
    *,
    ignore_case: bool = False,
) -> str | None:
    """Scan direct children of a `{ ... }` block for `<field> = <value>`."""
    target = field.lower() if ignore_case else field
    depth = 0
    i = lbrace_idx + 1
    while i < rbrace_idx:
        tok = tokens[i]
        if tok.kind == "LBRACE":
            depth += 1
            i += 1
            continue
        if tok.kind == "RBRACE":
            depth -= 1
            i += 1
            continue
        tok_name = tok.value.lower() if ignore_case else tok.value
        if (
            depth == 0
            and tok.kind in ("ATOM", "QSTR")
            and tok_name == target
            and i + 2 < rbrace_idx
            and tokens[i + 1].kind == "OP"
            and tokens[i + 2].kind in ("ATOM", "QSTR")
        ):
            return tokens[i + 2].value
        i += 1
    return None


def _extract_defines(
    tokens: list[_Token],
    relpath: str,
    warnings: list[str],
) -> list[ObjectDef]:
    objects: list[ObjectDef] = []
    i = 0
    n = len(tokens)

    while i < n:
        tok = tokens[i]
        if tok.kind in ("ATOM", "QSTR") and i + 2 < n and tokens[i + 1].kind == "OP":
            group_name = tok.value
            if tokens[i + 2].kind == "LBRACE":
                rbrace_idx, closed = _find_matching_rbrace(tokens, i + 2)
                if not closed:
                    warnings.append(f"{relpath}:{tok.line}: Unclosed block '{group_name}'")
                j = i + 3
                limit = rbrace_idx if closed else rbrace_idx + 1
                while j < limit:
                    inner = tokens[j]
                    if inner.kind in ("ATOM", "QSTR") and j + 2 < limit and tokens[j + 1].kind == "OP":
                        key_name = inner.value
                        if tokens[j + 2].kind == "LBRACE":
                            inner_end, inner_closed = _find_matching_rbrace(tokens, j + 2)
                            end_idx = min(inner_end, limit - 1) if not inner_closed else inner_end
                            objects.append(
                                ObjectDef(
                                    object_id=f"{group_name}.{key_name}",
                                    kind=group_name,
                                    start_line=inner.line,
                                    end_line=tokens[end_idx].line,
                                    normalized_hash=_hash_tokens(tokens, j, end_idx + 1),
                                )
                            )
                            j = end_idx + 1
                            continue
                        val_tok = tokens[j + 2]
                        if (
                            val_tok.kind == "ATOM"
                            and val_tok.value.lower() in ("rgb", "hsv", "hsv360")
                            and j + 3 < limit
                            and tokens[j + 3].kind == "LBRACE"
                        ):
                            inner_end, inner_closed = _find_matching_rbrace(tokens, j + 3)
                            end_idx = min(inner_end, limit - 1) if not inner_closed else inner_end
                            objects.append(
                                ObjectDef(
                                    object_id=f"{group_name}.{key_name}",
                                    kind=group_name,
                                    start_line=inner.line,
                                    end_line=tokens[end_idx].line,
                                    normalized_hash=_hash_tokens(tokens, j, end_idx + 1),
                                )
                            )
                            j = end_idx + 1
                            continue
                        objects.append(
                            ObjectDef(
                                object_id=f"{group_name}.{key_name}",
                                kind=group_name,
                                start_line=inner.line,
                                end_line=val_tok.line,
                                normalized_hash=_hash_tokens(tokens, j, j + 3),
                            )
                        )
                        j += 3
                        continue
                    j += 1
                i = rbrace_idx + 1
                continue
        i += 1

    return objects


def extract_clausewitz_objects(text: str, relpath: str) -> tuple[list[ObjectDef], list[str]]:
    """Extract top-level Clausewitz objects from `text` according to `relpath` rules."""
    norm_rel = relpath.replace("\\", "/").lstrip("/").lower()
    tokens, warnings = _tokenize_clausewitz(text)

    if norm_rel.startswith("common/defines/"):
        return _extract_defines(tokens, relpath, warnings), warnings

    is_events = norm_rel.startswith("events/")
    is_scripted_vars = norm_rel.startswith("common/scripted_variables/")
    is_name_list = norm_rel.startswith("common/random_names/")
    # `base` holds plain word lists, identified by their block name.
    is_name_base = norm_rel.startswith("common/random_names/base/")
    template_spec = None if is_name_base else next(
        (
            spec
            for folder, spec in TEMPLATE_IDENTITY_FIELDS.items()
            if norm_rel.startswith(f"{folder}/")
        ),
        None,
    )
    block_type_identities: dict[str, str] | None = next(
        (
            mapping
            for folder, mapping in BLOCK_TYPE_IDENTITY_FIELDS.items()
            if norm_rel.startswith(f"{folder}/")
        ),
        None,
    )
    missing_id_count = 0
    unlisted_type_count = 0
    first_unlisted_type: str | None = None
    first_skipped_line: int | None = None

    objects: list[ObjectDef] = []
    i = 0
    n = len(tokens)

    while i < n:
        tok = tokens[i]
        if tok.kind == "RBRACE":
            warnings.append(f"{relpath}:{tok.line}: Unexpected '}}' at top level")
            i += 1
            continue

        if tok.kind in ("ATOM", "QSTR") and i + 2 < n and tokens[i + 1].kind == "OP":
            key = tok.value
            val_tok = tokens[i + 2]

            if val_tok.kind == "LBRACE":
                rbrace_idx, closed = _find_matching_rbrace(tokens, i + 2)
                if not closed:
                    warnings.append(f"{relpath}:{tok.line}: Unclosed block '{key}'")
                end_line = tokens[rbrace_idx].line
                stmt_end = rbrace_idx + 1

                if is_events:
                    if key in ("namespace", "inline_script"):
                        i = stmt_end
                        continue
                    if key == "event" or key.endswith("_event"):
                        event_id = _extract_direct_child_value(
                            tokens, i + 2, rbrace_idx if closed else n, "id"
                        )
                        if event_id is None:
                            warnings.append(f"{relpath}:{tok.line}: {key} block missing 'id' field")
                        else:
                            objects.append(
                                ObjectDef(
                                    object_id=event_id,
                                    kind=key,
                                    start_line=tok.line,
                                    end_line=end_line,
                                    normalized_hash=_hash_tokens(tokens, i, stmt_end),
                                )
                            )
                elif not key.startswith("@") and key != "inline_script":
                    if is_name_list and not is_name_base and key.endswith("_name_format"):
                        pass  # Weighted alternatives without an identity: all of them load.
                    elif template_spec is not None:
                        allowed_types, id_field = template_spec
                        if allowed_types is not None and key not in allowed_types:
                            unlisted_type_count += 1
                            if first_unlisted_type is None:
                                first_unlisted_type = key
                            if first_skipped_line is None:
                                first_skipped_line = tok.line
                        else:
                            ident = _extract_direct_child_value(
                                tokens,
                                i + 2,
                                rbrace_idx if closed else n,
                                id_field,
                                ignore_case=True,
                            )
                            if ident:
                                objects.append(
                                    ObjectDef(
                                        object_id=ident,
                                        kind=key,
                                        start_line=tok.line,
                                        end_line=end_line,
                                        normalized_hash=_hash_tokens(tokens, i, stmt_end),
                                    )
                                )
                            else:
                                missing_id_count += 1
                                if first_skipped_line is None:
                                    first_skipped_line = tok.line
                    elif block_type_identities is not None and key in block_type_identities:
                        ident = _extract_direct_child_value(
                            tokens,
                            i + 2,
                            rbrace_idx if closed else n,
                            block_type_identities[key],
                            ignore_case=True,
                        )
                        if ident:
                            objects.append(
                                ObjectDef(
                                    object_id=ident,
                                    kind=key,
                                    start_line=tok.line,
                                    end_line=end_line,
                                    normalized_hash=_hash_tokens(tokens, i, stmt_end),
                                )
                            )
                        else:
                            missing_id_count += 1
                            if first_skipped_line is None:
                                first_skipped_line = tok.line
                    else:
                        objects.append(
                            ObjectDef(
                                object_id=key,
                                kind="entry",
                                start_line=tok.line,
                                end_line=end_line,
                                normalized_hash=_hash_tokens(tokens, i, stmt_end),
                            )
                        )
                i = stmt_end
                continue

            # Color expression `key = hsv { ... }` / `rgb { ... }` / `hsv360 { ... }`
            if (
                val_tok.kind == "ATOM"
                and val_tok.value.lower() in ("rgb", "hsv", "hsv360")
                and i + 3 < n
                and tokens[i + 3].kind == "LBRACE"
            ):
                rbrace_idx, closed = _find_matching_rbrace(tokens, i + 3)
                if not closed:
                    warnings.append(f"{relpath}:{tok.line}: Unclosed color block '{key}'")
                stmt_end = rbrace_idx + 1
                if not is_events and not key.startswith("@") and key != "inline_script":
                    if template_spec is None:
                        objects.append(
                            ObjectDef(
                                object_id=key,
                                kind="entry",
                                start_line=tok.line,
                                end_line=tokens[rbrace_idx].line,
                                normalized_hash=_hash_tokens(tokens, i, stmt_end),
                            )
                        )
                i = stmt_end
                continue

            # Scalar top-level assignment `key = value`
            if is_scripted_vars and key.startswith("@"):
                objects.append(
                    ObjectDef(
                        object_id=key,
                        kind="scripted_variable",
                        start_line=tok.line,
                        end_line=val_tok.line,
                        normalized_hash=_hash_tokens(tokens, i, i + 3),
                    )
                )
            i += 3
            continue

        i += 1

    if (missing_id_count > 0 or unlisted_type_count > 0) and first_skipped_line is not None:
        parts: list[str] = []
        if missing_id_count > 0:
            parts.append(f"{missing_id_count} missing identity")
        if unlisted_type_count > 0:
            parts.append(f"{unlisted_type_count} unlisted type `{first_unlisted_type}`")
        warnings.append(
            f"{relpath}: {UNIDENTIFIED_BLOCKS_NOTE} {', '.join(parts)} (first at line {first_skipped_line})"
        )

    return objects, warnings
