"""On-demand Clausewitz block parser, stat extractor, and modifier formatter."""

from __future__ import annotations

from typing import Any

from stellaris_codex.catalog.loca import LocaStore, format_loca_text
from stellaris_codex.formats.clausewitz import (
    _Token,
    _find_matching_rbrace,
    _tokenize_clausewitz,
)
from stellaris_codex.patch.materializer import extract_referenced_local_vars

_MODIFIER_BLOCK_KEYS: tuple[str, ...] = (
    "modifier",
    "ship_modifier",
    "planet_modifier",
    "country_modifier",
    "pop_modifier",
    "army_modifier",
    "leader_modifier",
    "station_modifier",
    "system_modifier",
)

_STATIC_MODIFIER_META_KEYS: frozenset[str] = frozenset(
    {
        "icon",
        "icon_frame",
        "important",
        "hide_from_country_view",
        "show_only_custom_tooltip",
        "apply_modifier_to_other_planets",
    }
)


def _parse_token_range(
    tokens: list[_Token],
    start: int,
    end: int,
    *,
    top_level: bool,
) -> dict[str, Any] | list[Any]:
    kv_pairs: list[tuple[str, Any]] = []
    bare_items: list[Any] = []
    i = start

    while i < end:
        tok = tokens[i]
        if tok.kind in ("ATOM", "QSTR") and i + 1 < end and tokens[i + 1].kind == "OP":
            key = tok.value
            op = tokens[i + 1].value
            val_idx = i + 2
            if val_idx >= end:
                break
            if tokens[val_idx].kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, val_idx)
                rbrace_idx = min(rbrace_idx, end - 1)
                val: Any = _parse_token_range(tokens, val_idx + 1, rbrace_idx, top_level=False)
                i = rbrace_idx + 1
            else:
                val = tokens[val_idx].value
                i = val_idx + 1

            if op != "=" and isinstance(val, str):
                val = f"{op} {val}"
            kv_pairs.append((key, val))
            continue

        if tok.kind == "LBRACE":
            rbrace_idx, _ = _find_matching_rbrace(tokens, i)
            rbrace_idx = min(rbrace_idx, end - 1)
            bare_items.append(_parse_token_range(tokens, i + 1, rbrace_idx, top_level=False))
            i = rbrace_idx + 1
            continue

        if tok.kind in ("ATOM", "QSTR"):
            bare_items.append(tok.value)
        i += 1

    if not top_level and not kv_pairs and bare_items:
        return bare_items

    out: dict[str, Any] = {}
    key_counts: dict[str, int] = {}
    for key, val in kv_pairs:
        count = key_counts.get(key, 0)
        if count == 0:
            out[key] = val
        elif count == 1:
            out[key] = [out[key], val]
        else:
            out[key].append(val)
        key_counts[key] = count + 1

    if bare_items:
        out["_items"] = bare_items
    return out


def parse_clausewitz_block(block_text: str) -> dict[str, Any]:
    """Parse a Clausewitz `.txt` block into nested dicts/lists, preserving repeated keys."""
    tokens, _ = _tokenize_clausewitz(block_text)
    if tokens and tokens[0].kind == "LBRACE":
        rbrace_idx, closed = _find_matching_rbrace(tokens, 0)
        if closed and rbrace_idx == len(tokens) - 1:
            result = _parse_token_range(tokens, 1, rbrace_idx, top_level=True)
            return result if isinstance(result, dict) else {"_items": result}
    result = _parse_token_range(tokens, 0, len(tokens), top_level=True)
    return result if isinstance(result, dict) else {"_items": result}


def _resolve_var(val: Any, var_map: dict[str, str], max_depth: int = 8) -> Any:
    if not isinstance(val, str) or not val.startswith("@"):
        return val
    cur = val
    visited: set[str] = set()
    for _ in range(max_depth):
        if not isinstance(cur, str) or not cur.startswith("@") or cur in visited:
            break
        visited.add(cur)
        nxt = var_map.get(cur)
        if nxt is None:
            nxt = var_map.get(cur[1:])
        if nxt is None:
            break
        cur = nxt
    return cur


def _to_number(val: Any) -> Any:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s:
        return val
    try:
        if "." not in s and "e" not in s.lower():
            return int(s)
        f = float(s)
        return int(f) if f.is_integer() and "." not in s else f
    except ValueError:
        return val


def _resolve_scalar(val: Any, var_map: dict[str, str]) -> Any:
    if isinstance(val, list) and val:
        val = val[-1]
    if isinstance(val, (dict, list)):
        return None
    return _to_number(_resolve_var(val, var_map))


def _to_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, list) and val:
        val = val[-1]
    return isinstance(val, str) and val.strip().lower() == "yes"


def _extract_list(val: Any) -> list[str]:
    if val is None or val == {}:
        return []
    items: list[str] = []
    if isinstance(val, str):
        items.append(val)
    elif isinstance(val, list):
        for elem in val:
            items.extend(_extract_list(elem))
    elif isinstance(val, dict):
        for sub_val in val.values():
            items.extend(_extract_list(sub_val))
    return items


def _extract_resources(raw_resources: Any, var_map: dict[str, str]) -> dict[str, dict[str, Any]]:
    if isinstance(raw_resources, list) and raw_resources:
        raw_resources = raw_resources[-1]
    if not isinstance(raw_resources, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for bucket in ("cost", "upkeep", "produces"):
        sub = raw_resources.get(bucket)
        if isinstance(sub, list) and sub:
            sub = sub[-1]
        if isinstance(sub, dict):
            parsed_bucket: dict[str, Any] = {}
            for res_name, res_val in sub.items():
                if isinstance(res_val, (dict, list)):
                    continue
                parsed_bucket[res_name] = _resolve_scalar(res_val, var_map)
            if parsed_bucket:
                out[bucket] = parsed_bucket
    return out


def format_modifier(key: str, value: Any, loca: LocaStore) -> dict[str, str]:
    """Format a Stellaris modifier key/value using `LocaStore` case-insensitive lookup."""
    raw_label = loca.lookup_case_insensitive(f"mod_{key}")
    if raw_label is None:
        raw_label = loca.lookup_case_insensitive(key)
    if raw_label is not None:
        expanded = loca._expand(raw_label, 6, frozenset())
        label = format_loca_text(expanded)
    else:
        label = key.replace("_", " ").title()

    formatted_val: str
    try:
        num = float(value)
    except (TypeError, ValueError):
        formatted_val = str(value)
    else:
        if key.lower().endswith("_mult"):
            pct = num * 100.0
            if abs(pct - round(pct)) < 1e-6:
                formatted_val = f"{round(pct):+d}%"
            else:
                formatted_val = f"{pct:+.2f}".rstrip("0").rstrip(".") + "%"
        else:
            if abs(num - round(num)) < 1e-6:
                formatted_val = f"{round(num):+d}"
            else:
                formatted_val = f"{num:+.2f}".rstrip("0").rstrip(".")

    return {
        "key": key,
        "label": label,
        "value": formatted_val,
    }


def _extract_depth1_modifiers(
    body: dict[str, Any],
    var_map: dict[str, str],
    loca: LocaStore,
) -> list[dict[str, str]]:
    """Extract modifiers only from depth-1 modifier blocks (ignoring nested triggers)."""
    modifiers: list[dict[str, str]] = []
    for mod_key in _MODIFIER_BLOCK_KEYS:
        raw_blocks = body.get(mod_key)
        if raw_blocks is None:
            continue
        blocks = raw_blocks if isinstance(raw_blocks, list) else [raw_blocks]
        for blk in blocks:
            if not isinstance(blk, dict):
                continue
            for k, v in blk.items():
                if isinstance(v, (dict, list)):
                    continue
                resolved_v = _to_number(_resolve_var(v, var_map))
                modifiers.append(format_modifier(k, resolved_v, loca))
    return modifiers


def _normalize_category(category: str) -> str:
    norm = category.strip().lower().replace("\\", "/").strip("/")
    mapping = {
        "technology": "technology",
        "common/technology": "technology",
        "buildings": "buildings",
        "common/buildings": "buildings",
        "districts": "districts",
        "common/districts": "districts",
        "civics": "civics",
        "common/governments/civics": "civics",
        "traits": "traits",
        "common/traits": "traits",
        "traditions": "traditions",
        "common/traditions": "traditions",
        "common/tradition_categories": "traditions",
        "ascension_perks": "ascension_perks",
        "common/ascension_perks": "ascension_perks",
        "edicts_decisions": "edicts_decisions",
        "edicts": "edicts_decisions",
        "decisions": "edicts_decisions",
        "common/edicts": "edicts_decisions",
        "common/decisions": "edicts_decisions",
        "ships": "ship_sizes",
        "ship_sizes": "ship_sizes",
        "common/ship_sizes": "ship_sizes",
        "relics_modifiers": "relics_modifiers",
        "relics": "relics_modifiers",
        "common/relics": "relics_modifiers",
        "static_modifiers": "static_modifiers",
        "common/static_modifiers": "static_modifiers",
    }
    return mapping.get(norm, "generic")


def extract_entity_stats(
    category: str,
    block_text: str,
    full_file_text: str,
    global_vars: dict[str, str],
    loca: LocaStore,
) -> dict[str, Any]:
    """Extract category-specific stats, resources, and depth-1 modifiers for an entity."""
    local_vars = extract_referenced_local_vars(full_file_text, block_text)
    var_map: dict[str, str] = {**global_vars, **local_vars}

    parsed = parse_clausewitz_block(block_text)
    if len(parsed) == 1 and isinstance(next(iter(parsed.values())), dict):
        body: dict[str, Any] = next(iter(parsed.values()))
    else:
        body = parsed

    modifiers = _extract_depth1_modifiers(body, var_map, loca)
    cat = _normalize_category(category)

    if cat == "technology":
        return {
            "area": _resolve_scalar(body.get("area"), var_map),
            "tier": _resolve_scalar(body.get("tier"), var_map),
            "cost": _resolve_scalar(body.get("cost"), var_map),
            "category": _extract_list(body.get("category")),
            "is_rare": _to_bool(body.get("is_rare")),
            "is_dangerous": _to_bool(body.get("is_dangerous")),
            "levels": _resolve_scalar(body.get("levels"), var_map),
            "prerequisites": _extract_list(body.get("prerequisites")),
            "modifiers": modifiers,
        }

    if cat == "ship_sizes":
        return {
            "max_hitpoints": _resolve_scalar(body.get("max_hitpoints"), var_map),
            "class": _resolve_scalar(body.get("class"), var_map),
            "fleet_slot_size": _resolve_scalar(body.get("fleet_slot_size"), var_map),
            "max_speed": _resolve_scalar(body.get("max_speed"), var_map),
            "size_multiplier": _resolve_scalar(body.get("size_multiplier"), var_map),
            "base_buildtime": _resolve_scalar(body.get("base_buildtime"), var_map),
            "resources": _extract_resources(body.get("resources"), var_map),
            "prerequisites": _extract_list(body.get("prerequisites")),
            "modifiers": modifiers,
        }

    if cat in ("buildings", "districts"):
        return {
            "base_buildtime": _resolve_scalar(body.get("base_buildtime"), var_map),
            "category": _resolve_scalar(body.get("category"), var_map),
            "resources": _extract_resources(body.get("resources"), var_map),
            "prerequisites": _extract_list(body.get("prerequisites")),
            "modifiers": modifiers,
        }

    if cat == "civics":
        return {
            "is_origin": _to_bool(body.get("is_origin")),
            "description": _resolve_scalar(body.get("description"), var_map),
            "modifiers": modifiers,
        }

    if cat == "traits":
        return {
            "cost": _resolve_scalar(body.get("cost"), var_map),
            "allowed_archetypes": _extract_list(body.get("allowed_archetypes")),
            "opposites": _extract_list(body.get("opposites")),
            "modifiers": modifiers,
        }

    if cat in ("traditions", "ascension_perks"):
        return {
            "prerequisites": _extract_list(body.get("prerequisites")),
            "modifiers": modifiers,
        }

    if cat == "edicts_decisions":
        return {
            "length": _resolve_scalar(body.get("length"), var_map),
            "resources": _extract_resources(body.get("resources"), var_map),
            "prerequisites": _extract_list(body.get("prerequisites")),
            "modifiers": modifiers,
        }

    if cat in ("relics_modifiers", "static_modifiers"):
        if cat == "static_modifiers" or (not modifiers and "resources" not in body):
            for k, v in body.items():
                if k in _STATIC_MODIFIER_META_KEYS or k in _MODIFIER_BLOCK_KEYS:
                    continue
                if isinstance(v, (dict, list)):
                    continue
                resolved_v = _to_number(_resolve_var(v, var_map))
                if isinstance(resolved_v, (int, float)):
                    modifiers.append(format_modifier(k, resolved_v, loca))
        return {
            "resources": _extract_resources(body.get("resources"), var_map),
            "modifiers": modifiers,
        }

    scalars: dict[str, Any] = {}
    for k, v in body.items():
        if k in _MODIFIER_BLOCK_KEYS or k == "resources" or isinstance(v, (dict, list)):
            continue
        scalars[k] = _resolve_scalar(v, var_map)
    return {
        "scalars": scalars,
        "resources": _extract_resources(body.get("resources"), var_map),
        "modifiers": modifiers,
    }
