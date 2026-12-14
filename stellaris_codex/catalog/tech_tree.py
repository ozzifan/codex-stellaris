"""Modded Stellaris technology tree graph builder, subgraph query, and surgical rewriter."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any

from stellaris_codex.catalog.loca import LocaStore
from stellaris_codex.catalog.parser import (
    _extract_list,
    _resolve_scalar,
    _to_bool,
    parse_clausewitz_block,
)
from stellaris_codex.formats.clausewitz import (
    _ONE_CHAR_OPS,
    _TWO_CHAR_OPS,
    _find_matching_rbrace,
    _tokenize_clausewitz,
)
from stellaris_codex.index.resolver import WinningObject, WorldIndex, read_layer_lines

_LOGIC_KEYWORDS: frozenset[str] = frozenset({"OR", "NOR", "AND", "NOT"})


@dataclass
class TechNode:
    """Single winning technology node in the modded tech tree."""

    tech_id: str
    name: str
    description: str
    area: str | None = None
    tier: int | None = None
    raw_tier: str | None = None
    cost: int | float | None = None
    raw_cost: str | None = None
    category: list[str] = field(default_factory=list)
    is_rare: bool = False
    is_dangerous: bool = False
    levels: int | str | None = None
    winner_layer: int = 0
    winner_mod: str = ""
    relpath: str = ""
    prerequisites: list[str] = field(default_factory=list)
    has_complex_prerequisites: bool = False
    unlocks: list[str] = field(default_factory=list)


@dataclass
class TechGraph:
    """Full modded technology dependency graph."""

    nodes: dict[str, TechNode] = field(default_factory=dict)
    areas: list[str] = field(default_factory=list)
    max_tier: int = 0


@dataclass(frozen=True)
class _SpanToken:
    kind: str
    value: str
    start: int
    end: int


def _extract_top_vars(text: str) -> dict[str, str]:
    """Extract top-level (depth 0) `@var = value` definitions from Clausewitz text."""
    tokens, _ = _tokenize_clausewitz(text)
    vars_map: dict[str, str] = {}
    depth = 0
    i = 0
    n = len(tokens)

    while i < n:
        tok = tokens[i]
        if tok.kind == "LBRACE":
            depth += 1
            i += 1
            continue
        if tok.kind == "RBRACE":
            depth = max(0, depth - 1)
            i += 1
            continue
        if (
            depth == 0
            and tok.kind == "ATOM"
            and tok.value.startswith("@")
            and i + 2 < n
            and tokens[i + 1].kind == "OP"
            and tokens[i + 1].value == "="
        ):
            val_tok = tokens[i + 2]
            if val_tok.kind == "LBRACE":
                rbrace_idx, _ = _find_matching_rbrace(tokens, i + 2)
                i = rbrace_idx + 1
                continue
            if val_tok.kind in ("ATOM", "QSTR"):
                vars_map[tok.value] = val_tok.value
                i += 3
                continue
        i += 1

    return vars_map


def _raw_scalar_str(val: Any) -> str | None:
    if isinstance(val, list) and val:
        val = val[-1]
    if val is None or isinstance(val, (dict, list)):
        return None
    return str(val)


def _extract_prerequisites(raw_prereqs: Any) -> tuple[list[str], bool]:
    """Extract inner tech IDs from `prerequisites`, flagging nested logic blocks."""
    if raw_prereqs is None or raw_prereqs == {}:
        return [], False

    items: list[str] = []
    seen: set[str] = set()
    has_complex = False

    def walk(val: Any) -> None:
        nonlocal has_complex
        if isinstance(val, str):
            if val not in _LOGIC_KEYWORDS and val not in seen:
                seen.add(val)
                items.append(val)
            return
        if isinstance(val, list):
            for elem in val:
                walk(elem)
            return
        if isinstance(val, dict):
            if "_items" in val:
                walk(val["_items"])
            for k, sub_val in val.items():
                if k != "_items":
                    has_complex = True
                    walk(sub_val)

    walk(raw_prereqs)
    return items, has_complex


def build_tech_graph(world_index: WorldIndex, loca: LocaStore) -> TechGraph:
    """Build the modded technology dependency graph from `WorldIndex` and `LocaStore`."""
    layer_by_idx = {layer.layer_index: layer for layer in world_index.layers}

    # 1. Resolve winning global scripted variables
    global_var_groups: dict[tuple[int, str], list[WinningObject]] = {}
    tech_groups: dict[tuple[int, str], list[WinningObject]] = {}

    for wo in world_index.winning_objects.values():
        if wo.category == "common/scripted_variables":
            global_var_groups.setdefault((wo.winner_layer, wo.relpath), []).append(wo)
        elif wo.category == "common/technology":
            tech_groups.setdefault((wo.winner_layer, wo.relpath), []).append(wo)

    global_vars: dict[str, str] = {}
    for (layer_idx, relpath), var_objs in global_var_groups.items():
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        file_text = read_layer_lines(layer, relpath, None, None)
        file_vars = _extract_top_vars(file_text)
        for wo in var_objs:
            if wo.object_id in file_vars:
                global_vars[wo.object_id] = file_vars[wo.object_id]

    # 2. Read each winning technology file once and parse its winning tech blocks
    nodes: dict[str, TechNode] = {}
    for (layer_idx, relpath), tech_objs in tech_groups.items():
        layer = layer_by_idx.get(layer_idx)
        if layer is None:
            continue
        file_text = read_layer_lines(layer, relpath, None, None)
        file_vars = _extract_top_vars(file_text)
        var_map = {**global_vars, **file_vars}
        lines = file_text.splitlines(keepends=True)

        for wo in tech_objs:
            s = max(0, wo.start_line - 1)
            e = wo.end_line
            block_text = "".join(lines[s:e])
            parsed = parse_clausewitz_block(block_text)
            if len(parsed) == 1 and isinstance(next(iter(parsed.values())), dict):
                body: dict[str, Any] = next(iter(parsed.values()))
            else:
                body = parsed

            raw_tier = _raw_scalar_str(body.get("tier"))
            resolved_tier = _resolve_scalar(body.get("tier"), var_map)
            if isinstance(resolved_tier, bool):
                tier: int | None = None
            elif isinstance(resolved_tier, int):
                tier = resolved_tier
            elif isinstance(resolved_tier, float) and resolved_tier.is_integer():
                tier = int(resolved_tier)
            else:
                tier = None

            raw_cost = _raw_scalar_str(body.get("cost"))
            resolved_cost = _resolve_scalar(body.get("cost"), var_map)
            if isinstance(resolved_cost, (int, float)) and not isinstance(resolved_cost, bool):
                cost: int | float | None = resolved_cost
            else:
                cost = None

            area_val = _resolve_scalar(body.get("area"), var_map)
            area = str(area_val) if area_val is not None else None

            prereqs, has_complex = _extract_prerequisites(body.get("prerequisites"))
            loc = loca.resolve_entity_loca("common/technology", wo.object_id)

            nodes[wo.object_id] = TechNode(
                tech_id=wo.object_id,
                name=loc["name"],
                description=loc["description"],
                area=area,
                tier=tier,
                raw_tier=raw_tier,
                cost=cost,
                raw_cost=raw_cost,
                category=_extract_list(body.get("category")),
                is_rare=_to_bool(body.get("is_rare")),
                is_dangerous=_to_bool(body.get("is_dangerous")),
                levels=_resolve_scalar(body.get("levels"), var_map),
                winner_layer=wo.winner_layer,
                winner_mod=wo.winner_mod,
                relpath=wo.relpath,
                prerequisites=prereqs,
                has_complex_prerequisites=has_complex,
            )

    # 3. Compute reverse `unlocks`
    for tech_id, node in nodes.items():
        for prereq_id in node.prerequisites:
            parent = nodes.get(prereq_id)
            if parent is not None and tech_id not in parent.unlocks:
                parent.unlocks.append(tech_id)

    areas = sorted({n.area for n in nodes.values() if n.area})
    max_tier = max((n.tier for n in nodes.values() if n.tier is not None), default=0)
    return TechGraph(nodes=nodes, areas=areas, max_tier=max_tier)


def get_tech_subgraph(
    graph: TechGraph,
    tech_id: str,
    max_depth: int = 4,
) -> dict[str, Any]:
    """Return cycle-guarded ancestor/descendant subgraph around `tech_id`."""
    if tech_id not in graph.nodes:
        return {
            "root": tech_id,
            "nodes": [],
            "edges": [],
            "missing_prerequisites": [],
        }

    visited_up: set[str] = {tech_id}
    up_queue: deque[tuple[str, int]] = deque([(tech_id, 0)])
    while up_queue:
        cur_id, depth = up_queue.popleft()
        if depth >= max_depth:
            continue
        for p_id in graph.nodes[cur_id].prerequisites:
            if p_id in graph.nodes and p_id not in visited_up:
                visited_up.add(p_id)
                up_queue.append((p_id, depth + 1))

    visited_down: set[str] = {tech_id}
    down_queue: deque[tuple[str, int]] = deque([(tech_id, 0)])
    while down_queue:
        cur_id, depth = down_queue.popleft()
        if depth >= max_depth:
            continue
        for u_id in graph.nodes[cur_id].unlocks:
            if u_id in graph.nodes and u_id not in visited_down:
                visited_down.add(u_id)
                down_queue.append((u_id, depth + 1))

    subgraph_ids = visited_up | visited_down
    ordered_ids = [tech_id] + sorted(nid for nid in subgraph_ids if nid != tech_id)

    edges: list[dict[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    missing_prereqs: list[str] = []
    seen_missing: set[str] = set()

    for nid in ordered_ids:
        node = graph.nodes[nid]
        for p_id in node.prerequisites:
            if p_id in subgraph_ids:
                pair = (p_id, nid)
                if pair not in seen_edges:
                    seen_edges.add(pair)
                    edges.append({"source": p_id, "target": nid})
            elif p_id not in graph.nodes and p_id not in seen_missing:
                seen_missing.add(p_id)
                missing_prereqs.append(p_id)

    return {
        "root": tech_id,
        "nodes": [asdict(graph.nodes[nid]) for nid in ordered_ids],
        "edges": edges,
        "missing_prerequisites": missing_prereqs,
    }


def detect_cycle_from_nodes(
    adj: dict[str, list[str]],
    start_nodes: set[str],
) -> list[str] | None:
    """Return a cycle path reachable from `start_nodes` in `adj`, or `None`."""
    state: dict[str, int] = {}  # 0/absent=unvisited, 1=visiting, 2=done
    path: list[str] = []
    pos_in_path: dict[str, int] = {}

    def dfs(node: str) -> list[str] | None:
        state[node] = 1
        pos_in_path[node] = len(path)
        path.append(node)

        for nxt in adj.get(node, ()):
            st = state.get(nxt, 0)
            if st == 1:
                idx = pos_in_path[nxt]
                return path[idx:] + [nxt]
            if st == 0:
                cyc = dfs(nxt)
                if cyc is not None:
                    return cyc

        path.pop()
        pos_in_path.pop(node, None)
        state[node] = 2
        return None

    for start in sorted(start_nodes):
        if state.get(start, 0) == 0:
            cyc = dfs(start)
            if cyc is not None:
                return cyc
    return None


def _scan_span_tokens(text: str) -> list[_SpanToken]:
    tokens: list[_SpanToken] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "{":
            tokens.append(_SpanToken("LBRACE", "{", i, i + 1))
            i += 1
            continue
        if ch == "}":
            tokens.append(_SpanToken("RBRACE", "}", i, i + 1))
            i += 1
            continue
        if i + 1 < n and text[i : i + 2] in _TWO_CHAR_OPS:
            tokens.append(_SpanToken("OP", text[i : i + 2], i, i + 2))
            i += 2
            continue
        if ch in _ONE_CHAR_OPS:
            tokens.append(_SpanToken("OP", ch, i, i + 1))
            i += 1
            continue
        if ch == '"':
            start = i
            i += 1
            buf: list[str] = []
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            tokens.append(_SpanToken("QSTR", "".join(buf), start, i))
            continue

        start = i
        while (
            i < n
            and not text[i].isspace()
            and text[i] not in ("{", "}", "#", '"', "=", "<", ">")
            and not (i + 1 < n and text[i : i + 2] in _TWO_CHAR_OPS)
        ):
            i += 1
        tokens.append(_SpanToken("ATOM", text[start:i], start, i))

    return tokens


def _expand_line_deletion_span(text: str, start: int, end: int) -> tuple[int, int]:
    """Expand `(start, end)` to consume surrounding line indentation and trailing newline."""
    line_start = start
    while line_start > 0 and text[line_start - 1] in (" ", "\t"):
        line_start -= 1
    is_at_line_start = line_start == 0 or text[line_start - 1] == "\n"

    after = end
    while after < len(text) and text[after] in (" ", "\t"):
        after += 1

    if is_at_line_start and after < len(text) and text[after : after + 2] == "\r\n":
        return line_start, after + 2
    if is_at_line_start and after < len(text) and text[after] == "\n":
        return line_start, after + 1
    if is_at_line_start and after == len(text):
        return line_start, after
    return start, end


def _detect_indent(text: str, stmt_start: int | None) -> str:
    if stmt_start is None:
        return "\t"
    line_start = text.rfind("\n", 0, stmt_start) + 1
    ws = text[line_start:stmt_start]
    return ws if ws and all(c in (" ", "\t") for c in ws) else "\t"


def rewrite_tech_block(
    block_text: str,
    new_tier: int | str | None = None,
    new_prerequisites: list[str] | None = None,
) -> str:
    """Surgically update `tier` and/or `prerequisites` at depth 1 inside a tech block."""
    if new_tier is None and new_prerequisites is None:
        return block_text

    tokens = _scan_span_tokens(block_text)
    lbrace_idx = next((idx for idx, tok in enumerate(tokens) if tok.kind == "LBRACE"), None)
    if lbrace_idx is None:
        return block_text

    rbrace_idx, closed = _find_matching_rbrace(tokens, lbrace_idx)
    limit = rbrace_idx if closed else len(tokens)

    tier_spans: list[tuple[int, int]] = []
    prereq_spans: list[tuple[int, int]] = []
    first_stmt_start: int | None = None

    i = lbrace_idx + 1
    while i < limit:
        tok = tokens[i]
        if tok.kind == "LBRACE":
            sub_end, _ = _find_matching_rbrace(tokens, i)
            i = sub_end + 1
            continue
        if tok.kind in ("ATOM", "QSTR") and i + 2 < limit and tokens[i + 1].kind == "OP":
            if first_stmt_start is None:
                first_stmt_start = tok.start
            key = tok.value
            op = tokens[i + 1].value
            val_tok = tokens[i + 2]
            if val_tok.kind == "LBRACE":
                sub_end, _ = _find_matching_rbrace(tokens, i + 2)
                stmt_end_char = tokens[min(sub_end, limit - 1)].end
                next_i = sub_end + 1
            else:
                stmt_end_char = val_tok.end
                next_i = i + 3

            if op == "=":
                if key == "tier":
                    tier_spans.append((tok.start, stmt_end_char))
                elif key == "prerequisites":
                    prereq_spans.append((tok.start, stmt_end_char))
            i = next_i
            continue
        i += 1

    indent = _detect_indent(block_text, first_stmt_start)
    nl = "\r\n" if "\r\n" in block_text else "\n"
    edits: list[tuple[int, int, str]] = []

    open_brace_end = tokens[lbrace_idx].end
    first_nl = block_text.find("\n", open_brace_end)
    top_insert_pos = (first_nl + 1) if first_nl != -1 else open_brace_end
    top_insert_prefix = "" if first_nl != -1 else nl

    if new_tier is not None:
        tier_line = f"tier = {new_tier}"
        if tier_spans:
            edits.append((tier_spans[0][0], tier_spans[0][1], tier_line))
            for extra_s, extra_e in tier_spans[1:]:
                ds, de = _expand_line_deletion_span(block_text, extra_s, extra_e)
                edits.append((ds, de, ""))
        else:
            edits.append((top_insert_pos, top_insert_pos, f"{top_insert_prefix}{indent}{tier_line}{nl}"))

    if new_prerequisites is not None:
        if len(new_prerequisites) == 0:
            for ps, pe in prereq_spans:
                ds, de = _expand_line_deletion_span(block_text, ps, pe)
                edits.append((ds, de, ""))
        else:
            quoted = " ".join(f'"{p}"' for p in new_prerequisites)
            prereq_line = f"prerequisites = {{ {quoted} }}"
            if prereq_spans:
                edits.append((prereq_spans[0][0], prereq_spans[0][1], prereq_line))
                for extra_s, extra_e in prereq_spans[1:]:
                    ds, de = _expand_line_deletion_span(block_text, extra_s, extra_e)
                    edits.append((ds, de, ""))
            else:
                edits.append(
                    (top_insert_pos, top_insert_pos, f"{top_insert_prefix}{indent}{prereq_line}{nl}")
                )

    result = block_text
    for s, e, rep in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
        result = result[:s] + rep + result[e:]
    return result
