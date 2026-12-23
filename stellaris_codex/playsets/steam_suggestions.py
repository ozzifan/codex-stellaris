"""Server-free heuristic parser extracting load-order suggestions from Steam descriptions."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from stellaris_codex.model.types import ModDescriptor
from stellaris_codex.playsets.mod_records import LoadedModRecords, _find_cycle_path

MAX_DISPLAY_QUOTE_LENGTH = 300
MAX_ADVICE_PER_MOD = 5
MIN_NAME_LENGTH = 4

INITIALS_STOP_WORDS = frozenset(
    {
        "add",
        "all",
        "and",
        "any",
        "are",
        "big",
        "bit",
        "box",
        "but",
        "buy",
        "can",
        "day",
        "did",
        "end",
        "few",
        "for",
        "get",
        "got",
        "had",
        "has",
        "her",
        "him",
        "his",
        "how",
        "its",
        "let",
        "lot",
        "low",
        "man",
        "max",
        "may",
        "men",
        "min",
        "mod",
        "new",
        "not",
        "now",
        "off",
        "old",
        "one",
        "our",
        "out",
        "own",
        "per",
        "pro",
        "put",
        "run",
        "saw",
        "say",
        "see",
        "set",
        "she",
        "the",
        "too",
        "top",
        "two",
        "use",
        "via",
        "was",
        "way",
        "who",
        "win",
        "yes",
        "yet",
        "you",
    }
)


@dataclass(frozen=True)
class SteamLinkSuggestion:
    mod_registry_id: str
    mod_name: str
    target_registry_id: str
    target_name: str
    source_mod_id: str
    source_mod_name: str
    quote: str
    kind: Literal["olist", "sentence"]
    conflict_cycle: tuple[str, ...] = ()
    conflict_cycle_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class SteamAdviceItem:
    source_mod_id: str
    source_mod_name: str
    quote: str


@dataclass(frozen=True)
class ModSuggestionsBundle:
    suggestions: list[SteamLinkSuggestion]
    conflicts: list[SteamLinkSuggestion]
    advice: list[SteamAdviceItem]


# Shared verb stems across triggers and direction rules (longer phrases before bare copulas).
_VERB_STEM = (
    r"(?:be\s+(?:loaded|placed|put)"
    r"|(?:is|are|was|were)\s+(?:loaded|placed|put)"
    r"|loads?|load(?:ed|ing)?"
    r"|places?|placed"
    r"|puts?"
    r"|go(?:es|ing)?"
    r"|being|be|is|are|was|were)"
)

_TRIGGER_RE = re.compile(
    rf"(?:\bload\s*order\b"
    rf"|\b{_VERB_STEM}\s+(?:\w+\s+){{0,3}}?(?:after|below|under|above|before|last|at\s+the\s+bottom)\b"
    rf"|\bbottom\s+of\s+(?:the\s+|your\s+)?load\s*order\b"
    rf"|\bprioriti[sz](?:e|ed|es)\s+over\b"
    rf"|\b(?:below|above|after|before)\s+this\b)",
    re.IGNORECASE,
)

_EXPLICIT_PLACEMENT_RE = re.compile(
    rf"(?:\bload\s*order\b"
    rf"|\bprioriti[sz](?:e|ed|es)\s+over\b"
    rf"|\b{_VERB_STEM}\s+(?:\w+\s+){{0,3}}?(?:after|below|under|above|before|last|bottom)\b)",
    re.IGNORECASE,
)

_GENERAL_ADVICE_RE = re.compile(
    r"\b(?:load(?:ed)?\s+last"
    r"|place[ds]?\s+(?:last|(?:at|near)\s+the\s+bottom)"
    r"|put\s+(?:last|at\s+the\s+bottom)"
    r"|bottom\s+of\s+(?:the\s+|your\s+)?load\s*order)\b",
    re.IGNORECASE,
)

_LOAD_ORDER_NEGATION_RE = re.compile(
    r"\b(?:load\s*order\s+(?:generally\s+)?(?:does\s+not|doesn'?t|doesnt)\s+matter"
    r"|any\s+order"
    r"|order\s+(?:does\s+not|doesn'?t|doesnt)\s+matter"
    r"|no\s+specific\s+load\s*order)\b",
    re.IGNORECASE,
)

_CONTRAST_CLAUSE_RE = re.compile(
    r"\b(?:outside\s+of|except|unless|however|but)\b\s*(.+)",
    re.IGNORECASE,
)

_NEGATED_DIRECTIVE_RES = (
    re.compile(
        r"\b(?:do(?:es)?\s*not|do(?:es)?n'?t|never|cannot|can'?t|won'?t|will\s+not"
        r"|no\s+need\s+to|not\s+(?:necessary|required)\s+to)"
        r"\s+(?:\w+\s+){0,3}?(?:load(?:ed|ing)?|place[ds]?|puts?|go(?:es|ing)?|be\s+(?:loaded|placed|put))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:should|must|needs?\s+to|has\s+to|have\s+to)"
        r"\s*(?:not|never|n'?t)"
        r"\s+(?:\w+\s+){0,3}?(?:load(?:ed|ing)?|place[ds]?|puts?|go(?:es|ing)?|be\s+(?:loaded|placed|put))\b",
        re.IGNORECASE,
    ),
)

_CLAUSE_START = r"(?:^|[,;:\-\u2013\u2014]|\b(?:please|just|always|then|and|so)\b)\s*"
_MODAL = r"(?:(?:must|should|needs?\s+to|has\s+to|have\s+to|will|can)\s+)?"
_SELF_SUBJ = r"(?:«SELF»|this(?:\s+(?:mod|patch|fix|hotfix|submod))?)"
_SELF_OBJ = r"(?:«SELF»|this(?:\s+(?:mod|patch|fix|hotfix|submod))?|it)"
_OTHER_FILLER = (
    r"(?:\s*\([^)]{1,20}\))?"
    r"(?:\s*,?\s*then)?"
    r"(?:\s+(?:that|it|they))?"
    r"(?:\s+and\s+(?:(?:related|its)\s+)?(?:compatibility\s+)?patch(?:es)?)?\s*"
)

# Direction patterns evaluated against token-normalized sentence text (containing «OTHER» and «SELF»).
_PAT_1_SELF_AFTER = re.compile(
    rf"{_CLAUSE_START}(?:{_SELF_SUBJ}\s+{_MODAL})?{_VERB_STEM}"
    rf"(?:\s+{_SELF_OBJ})?\s+(?:(?:immediately|directly|right)\s+)?(?:after|below|under)\s+«OTHER»",
    re.IGNORECASE,
)
_PAT_2_SELF_PRIO = re.compile(
    rf"{_CLAUSE_START}(?:{_SELF_SUBJ}\s+)?(?:(?:should|must)\s+be\s+|be\s+)?prioriti[sz](?:e|ed|es)\s+over\s+«OTHER»",
    re.IGNORECASE,
)
_PAT_3_OTHER_ABOVE_SELF = re.compile(
    rf"«OTHER»{_OTHER_FILLER}{_MODAL}{_VERB_STEM}\s+(?:above|before)\s+{_SELF_OBJ}",
    re.IGNORECASE,
)
_PAT_4_OTHER_BELOW_SELF = re.compile(
    rf"«OTHER»{_OTHER_FILLER}{_MODAL}{_VERB_STEM}\s+(?:below|after|under)\s+{_SELF_OBJ}",
    re.IGNORECASE,
)
_PAT_5_IMP_OTHER_REL_SELF = re.compile(
    rf"{_CLAUSE_START}(?:load|place|put)\s+«OTHER»\s+(below|after|under|above|before)\s+{_SELF_OBJ}",
    re.IGNORECASE,
)
_PAT_6_SELF_ABOVE_OTHER = re.compile(
    rf"{_CLAUSE_START}(?:{_SELF_SUBJ}\s+{_MODAL})?{_VERB_STEM}"
    rf"(?:\s+{_SELF_OBJ})?\s+(?:above|before)\s+«OTHER»",
    re.IGNORECASE,
)

# Workshop URLs and BBCode tags
_BBCODE_URL_RE = re.compile(r"\[url=([^\]]+)\](.*?)\[/url\]", re.IGNORECASE | re.DOTALL)
_BARE_WORKSHOP_URL_RE = re.compile(
    r"https?://(?:www\.)?steamcommunity\.com/(?:sharedfiles|workshop)/filedetails/\S*",
    re.IGNORECASE,
)
_WORKSHOP_ITEM_ID_RE = re.compile(
    r"steamcommunity\.com/(?:sharedfiles|workshop)/filedetails/?\?[^\]\s]*?\bid=(\d+)",
    re.IGNORECASE,
)
_BLOCK_BBCODE_RE = re.compile(
    r"\[(?:\*|/?list(?:=[^\]]*)?|/?olist(?:=[^\]]*)?|/?h[1-6]|/?quote(?:=[^\]]*)?|/?code)\]",
    re.IGNORECASE,
)
_INLINE_BBCODE_RE = re.compile(r"\[/?[a-zA-Z][a-zA-Z0-9]*(?:=[^\]]*)?\]")
_RAW_URL_LABEL_RE = re.compile(r"^\s*https?://\S+\s*$", re.IGNORECASE)
_WS_RE = re.compile(r"[ \t\f\v]+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

# Pass A heading and list patterns
_OLIST_BLOCK_RE = re.compile(r"\[olist(?:=[^\]]*)?\](.*?)\[/olist\]", re.IGNORECASE | re.DOTALL)
_HEADING_BBCODE_RE = re.compile(r"\[h[1-6]\](.*?)\[/h[1-6]\]", re.IGNORECASE | re.DOTALL)
_BOLD_HEADING_RE = re.compile(r"^\s*\[b\](.*?)\[/b\]\s*:?\s*$", re.IGNORECASE)
_PLAIN_LOAD_ORDER_HEADING_RE = re.compile(r"^[^a-zA-Z]*load\s*order[^a-zA-Z]*:?$", re.IGNORECASE)
_NUMBERED_ITEM_RE = re.compile(r"^\s*(\d+)[.)]\s+(.+)$")
_BULLET_ITEM_RE = re.compile(r"^\s*(?:[-*\u2022]|\[\*\])\s+")
_OPEN_UNORDERED_LIST_RE = re.compile(r"\[list(?:=[^\]]*)?\]", re.IGNORECASE)
_OPEN_ORDERED_LIST_RE = re.compile(r"\[olist(?:=[^\]]*)?\]", re.IGNORECASE)
_CLOSE_ORDERED_LIST_RE = re.compile(r"\[/olist\]", re.IGNORECASE)
_ALPHA_TOKEN_RE = re.compile(r"[A-Za-z]+")

_TOKEN_RE = re.compile(r"«REF_(\d+)»")


def _truncate_quote(text: str) -> str:
    collapsed = _WS_RE.sub(" ", text).strip()
    if len(collapsed) <= MAX_DISPLAY_QUOTE_LENGTH:
        return collapsed
    return collapsed[: MAX_DISPLAY_QUOTE_LENGTH - 3].rstrip() + "..."


def _display_name(registry_id: str, descriptors: Mapping[str, ModDescriptor]) -> str:
    desc = descriptors.get(registry_id)
    return desc.name if desc is not None else registry_id


def _is_discussion_url(url: str) -> bool:
    low = url.casefold()
    return "/discussion/" in low or "/discussions/" in low


def _extract_workshop_id(url: str) -> str | None:
    if _is_discussion_url(url):
        return None
    m = _WORKSHOP_ITEM_ID_RE.search(url)
    return m.group(1) if m else None


def _build_initials_alias(name: str) -> str | None:
    tokens = _ALPHA_TOKEN_RE.findall(name)
    if len(tokens) < 3:
        return None
    initials = "".join(t[0] for t in tokens)
    if len(initials) < 3 or initials.casefold() in INITIALS_STOP_WORDS:
        return None
    return initials


def _build_self_regex(
    desc: ModDescriptor,
    steam_title: str | None,
) -> re.Pattern[str]:
    aliases: list[str] = ["this mod", "this patch"]
    seen_cf: set[str] = {a.casefold() for a in aliases}

    for candidate in (desc.name, steam_title):
        if not candidate:
            continue
        clean = candidate.strip()
        if clean and clean.casefold() not in seen_cf:
            seen_cf.add(clean.casefold())
            aliases.append(clean)
        initials = _build_initials_alias(clean)
        if initials and initials.casefold() not in seen_cf:
            seen_cf.add(initials.casefold())
            aliases.append(initials)

    aliases.sort(key=len, reverse=True)
    return re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(a) for a in aliases) + r")(?!\w)",
        re.IGNORECASE,
    )


def _strip_bbcode_keep_text(text: str) -> str:
    text = _BLOCK_BBCODE_RE.sub("\n", text)
    text = _INLINE_BBCODE_RE.sub("", text)
    return text


def _build_lookups(
    descriptors: Mapping[str, ModDescriptor],
    steam_items: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, set[str]], dict[str, set[str]], re.Pattern[str] | None]:
    wid_to_regs: dict[str, set[str]] = defaultdict(set)
    name_to_regs: dict[str, set[str]] = defaultdict(set)

    for reg_id, desc in descriptors.items():
        wid = (desc.remote_file_id or "").strip()
        if wid:
            wid_to_regs[wid].add(reg_id)
        name = (desc.name or "").strip()
        if len(name) >= MIN_NAME_LENGTH:
            name_to_regs[name.casefold()].add(reg_id)
        if wid:
            raw_item = steam_items.get(wid)
            if not isinstance(raw_item, Mapping):
                continue
            title = raw_item.get("title")
            if isinstance(title, str):
                clean_title = title.strip()
                if len(clean_title) >= MIN_NAME_LENGTH:
                    name_to_regs[clean_title.casefold()].add(reg_id)

    sorted_names = sorted(name_to_regs.keys(), key=len, reverse=True)
    name_re: re.Pattern[str] | None = None
    if sorted_names:
        name_re = re.compile(
            r"(?<!\w)(?:" + "|".join(re.escape(n) for n in sorted_names) + r")(?!\w)",
            re.IGNORECASE,
        )
    return wid_to_regs, name_to_regs, name_re


def _resolve_wid(wid: str, wid_to_regs: Mapping[str, set[str]]) -> str | None:
    regs = wid_to_regs.get(wid)
    if regs and len(regs) == 1:
        return next(iter(regs))
    return None


def _replace_urls_with_tokens(
    raw_text: str,
    current_reg_id: str,
    current_wid: str,
    descriptors: Mapping[str, ModDescriptor],
    wid_to_regs: Mapping[str, set[str]],
    token_map: list[tuple[str | None, str]],
) -> str:
    """Replace BBCode and bare Workshop URLs with opaque `«REF_i»` tokens for unambiguous mods."""

    def add_token(reg_id: str | None, display: str) -> str:
        idx = len(token_map)
        token_map.append((reg_id, display))
        return f"«REF_{idx}»"

    def sub_bbcode_url(match: re.Match[str]) -> str:
        url = match.group(1).strip()
        label = match.group(2).strip()
        if _is_discussion_url(url):
            return label if label and not _RAW_URL_LABEL_RE.match(label) else ""
        wid = _extract_workshop_id(url)
        if wid is None:
            return label if label and not _RAW_URL_LABEL_RE.match(label) else ""
        if wid == current_wid:
            disp = (
                _display_name(current_reg_id, descriptors)
                if not label or _RAW_URL_LABEL_RE.match(label)
                else _strip_bbcode_keep_text(label)
            )
            return add_token(current_reg_id, disp)
        resolved = _resolve_wid(wid, wid_to_regs)
        if resolved is not None:
            disp = (
                _display_name(resolved, descriptors)
                if not label or _RAW_URL_LABEL_RE.match(label)
                else _strip_bbcode_keep_text(label)
            )
            return add_token(resolved, disp)
        return label if label and not _RAW_URL_LABEL_RE.match(label) else ""

    def sub_bare_url(match: re.Match[str]) -> str:
        url = match.group(0)
        if _is_discussion_url(url):
            return ""
        wid = _extract_workshop_id(url)
        if wid is None:
            return ""
        if wid == current_wid:
            return add_token(current_reg_id, _display_name(current_reg_id, descriptors))
        resolved = _resolve_wid(wid, wid_to_regs)
        if resolved is not None:
            return add_token(resolved, _display_name(resolved, descriptors))
        return ""

    out = _BBCODE_URL_RE.sub(sub_bbcode_url, raw_text)
    out = _BARE_WORKSHOP_URL_RE.sub(sub_bare_url, out)
    return out


def _render_tokens(text: str, token_map: list[tuple[str | None, str]]) -> str:
    return _TOKEN_RE.sub(lambda m: token_map[int(m.group(1))][1], text)


_EXCLUDED_LOAD_ORDER_HEADING_RE = re.compile(
    r"\b(?:bottom\s+to\s+top|reverse|changelog)\b",
    re.IGNORECASE,
)


def _is_load_order_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    heading_text: str | None = None
    hm = _HEADING_BBCODE_RE.search(stripped)
    if hm:
        heading_text = _INLINE_BBCODE_RE.sub("", hm.group(1))
    else:
        bm = _BOLD_HEADING_RE.match(stripped)
        if bm:
            heading_text = _INLINE_BBCODE_RE.sub("", bm.group(1))
        else:
            plain = _INLINE_BBCODE_RE.sub("", stripped).strip()
            if _PLAIN_LOAD_ORDER_HEADING_RE.match(plain):
                heading_text = plain
    if heading_text is None:
        return False
    folded = heading_text.casefold()
    if "load order" not in folded:
        return False
    return _EXCLUDED_LOAD_ORDER_HEADING_RE.search(heading_text) is None


def _resolve_olist_item_mod(
    item_text: str,
    current_reg_id: str,
    token_map: list[tuple[str | None, str]],
    name_re: re.Pattern[str] | None,
    name_to_regs: Mapping[str, set[str]],
    self_re: re.Pattern[str],
) -> str | None:
    """Resolve a single ordered-list item to one installed mod ID, or None if 0/ambiguous."""
    plain = _INLINE_BBCODE_RE.sub("", item_text).strip()
    if not plain:
        return None

    found_ids: set[str] = set()
    ambiguous = False

    # 1. URL tokens (already resolved before stripping BBCode)
    for m in _TOKEN_RE.finditer(plain):
        reg_id, _ = token_map[int(m.group(1))]
        if reg_id is not None:
            found_ids.add(reg_id)

    # Remove URL tokens before running name/self scans so labels don't double-count.
    text_wo_tokens = _TOKEN_RE.sub(" ", plain)

    # 2. Installed mod names (longest-first). Note: own name is also matched as Self.
    if name_re is not None:
        for m in name_re.finditer(text_wo_tokens):
            regs = name_to_regs.get(m.group(0).casefold())
            if not regs:
                continue
            if len(regs) > 1:
                ambiguous = True
            else:
                found_ids.add(next(iter(regs)))

    # 3. <Self> aliases (including "this mod", "this patch", own initials)
    if self_re.search(text_wo_tokens):
        found_ids.add(current_reg_id)

    if ambiguous or len(found_ids) != 1:
        return None
    return next(iter(found_ids))


def _extract_pass_a_olist(
    tokenized_raw: str,
    current_reg_id: str,
    descriptors: Mapping[str, ModDescriptor],
    token_map: list[tuple[str | None, str]],
    name_re: re.Pattern[str] | None,
    name_to_regs: Mapping[str, set[str]],
    self_re: re.Pattern[str],
) -> list[tuple[str, str, str]]:
    """Return list of `(mod_id, target_id, quote)` pairs from ordered lists under 'Load Order'."""
    normalized = tokenized_raw.replace("\r\n", "\n").replace("\r", "\n")
    # Put [h1..h6], [olist], [/olist], [list], [/list] on their own lines for reliable scanning.
    structured = re.sub(
        r"(?i)(\[olist(?:=[^\]]*)?\]|\[/olist\]|\[list(?:=[^\]]*)?\]|\[/list\]|\[h[1-6]\]|\[/h[1-6]\])",
        lambda m: (
            f"\n{m.group(1)}"
            if m.group(1).lower().startswith(("[olist", "[list", "[h"))
            else f"{m.group(1)}\n"
        ),
        normalized,
    )
    lines = structured.split("\n")
    results: list[tuple[str, str, str]] = []

    i = 0
    n = len(lines)
    while i < n:
        if not _is_load_order_heading(lines[i]):
            i += 1
            continue

        # Scan up to 2 short non-heading intro lines after the heading.
        j = i + 1
        intro_lines = 0
        raw_items: list[str] = []
        while j < n:
            line = lines[j].strip()
            if not line:
                j += 1
                continue
            if _OPEN_UNORDERED_LIST_RE.search(line) or _BULLET_ITEM_RE.match(line):
                # Never treat unordered lists as ordered.
                break
            if _OPEN_ORDERED_LIST_RE.search(line):
                block_parts = [lines[j]]
                k = j + 1
                while k < n and not _CLOSE_ORDERED_LIST_RE.search(block_parts[-1]):
                    block_parts.append(lines[k])
                    k += 1
                block_text = "\n".join(block_parts)
                om = _OLIST_BLOCK_RE.search(block_text)
                if om:
                    raw_items = [
                        part.strip()
                        for part in re.split(r"\[\*\]", om.group(1))
                        if part.strip()
                    ]
                j = k
                break
            nm = _NUMBERED_ITEM_RE.match(_INLINE_BBCODE_RE.sub("", line))
            if nm:
                expected_num = int(nm.group(1))
                collected: list[str] = [nm.group(2).strip()]
                k = j + 1
                while k < n:
                    nxt = lines[k].strip()
                    if not nxt:
                        k += 1
                        continue
                    nxt_m = _NUMBERED_ITEM_RE.match(_INLINE_BBCODE_RE.sub("", nxt))
                    if nxt_m and int(nxt_m.group(1)) == expected_num + 1:
                        expected_num += 1
                        collected.append(nxt_m.group(2).strip())
                        k += 1
                    else:
                        break
                if len(collected) >= 2:
                    raw_items = collected
                j = k
                break
            if _is_load_order_heading(line) or _HEADING_BBCODE_RE.search(line):
                break
            if intro_lines >= 2 or len(line) > 120:
                break
            intro_lines += 1
            j += 1

        if len(raw_items) >= 2:
            resolved_mods: list[tuple[int, str]] = []
            for item_num, item in enumerate(raw_items, start=1):
                mod_id = _resolve_olist_item_mod(
                    item, current_reg_id, token_map, name_re, name_to_regs, self_re
                )
                if mod_id is not None and (not resolved_mods or resolved_mods[-1][1] != mod_id):
                    resolved_mods.append((item_num, mod_id))
            for idx in range(1, len(resolved_mods)):
                prev_num, prev_id = resolved_mods[idx - 1]
                cur_num, cur_id = resolved_mods[idx]
                if prev_id == cur_id:
                    continue
                quote = _truncate_quote(
                    f"Load Order list: {prev_num}. {_display_name(prev_id, descriptors)}"
                    f" -> {cur_num}. {_display_name(cur_id, descriptors)}"
                )
                results.append((cur_id, prev_id, quote))

        i = max(j, i + 1)

    return results


def _evaluate_direction(
    sentence: str,
    other_span: tuple[int, int],
    self_re: re.Pattern[str],
) -> Literal["self_after_other", "other_after_self", "unclear"]:
    """Evaluate the 6 direction patterns on a single sentence with exactly one `Other` span."""
    o_start, o_end = other_span
    marked = sentence[:o_start] + "«OTHER»" + sentence[o_end:]

    # Replace <Self> aliases outside «OTHER» with «SELF».
    marked = self_re.sub("«SELF»", marked)

    self_after = bool(
        _PAT_1_SELF_AFTER.search(marked)
        or _PAT_2_SELF_PRIO.search(marked)
        or _PAT_3_OTHER_ABOVE_SELF.search(marked)
    )
    other_after = bool(
        _PAT_4_OTHER_BELOW_SELF.search(marked)
        or _PAT_6_SELF_ABOVE_OTHER.search(marked)
    )

    m5 = _PAT_5_IMP_OTHER_REL_SELF.search(marked)
    if m5:
        prep = m5.group(1).casefold()
        if prep in ("above", "before"):
            # "Put Beta Mod above this" => Beta loads BEFORE Self => Self loads AFTER Beta.
            self_after = True
        else:
            # "Put Beta Mod below/after/under this" => Beta loads AFTER Self.
            other_after = True

    if self_after and not other_after:
        return "self_after_other"
    if other_after and not self_after:
        return "other_after_self"
    return "unclear"


def _extract_pass_b_sentences(
    tokenized_raw: str,
    current_reg_id: str,
    token_map: list[tuple[str | None, str]],
    name_re: re.Pattern[str] | None,
    name_to_regs: Mapping[str, set[str]],
    self_re: re.Pattern[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Return `(suggestions, advice_quotes)` from prose sentences."""
    plain_text = _strip_bbcode_keep_text(tokenized_raw.replace("\r\n", "\n").replace("\r", "\n"))
    suggestions: list[tuple[str, str, str]] = []
    advice_quotes: list[str] = []

    for raw_line in plain_text.split("\n"):
        line = _WS_RE.sub(" ", raw_line).strip()
        if not line:
            continue
        for raw_sentence in _SENTENCE_SPLIT_RE.split(line):
            sentence = raw_sentence.strip()
            if not sentence:
                continue
            if not _TRIGGER_RE.search(sentence):
                continue

            # Sentence-scoped load-order negation with contrast-clause rescue.
            if _LOAD_ORDER_NEGATION_RE.search(sentence):
                cm = _CONTRAST_CLAUSE_RE.search(sentence)
                if cm and cm.group(1).strip():
                    sentence = cm.group(1).strip()
                else:
                    continue

            # Negated directive skip.
            if any(pat.search(sentence) for pat in _NEGATED_DIRECTIVE_RES):
                continue

            display_quote = _truncate_quote(_render_tokens(sentence, token_map))

            # Collect non-self installed mod references (preserving spans for direction matching).
            other_refs: list[tuple[int, int, str]] = []
            ambiguous = False

            for m in _TOKEN_RE.finditer(sentence):
                reg_id, _ = token_map[int(m.group(1))]
                if reg_id is not None and reg_id != current_reg_id:
                    other_refs.append((m.start(), m.end(), reg_id))

            if name_re is not None:
                token_spans = [(m.start(), m.end()) for m in _TOKEN_RE.finditer(sentence)]
                for m in name_re.finditer(sentence):
                    ms, me = m.start(), m.end()
                    if any(ms < te and me > ts for ts, te in token_spans):
                        continue
                    regs = name_to_regs.get(m.group(0).casefold())
                    if not regs:
                        continue
                    if len(regs) > 1:
                        ambiguous = True
                    else:
                        reg_id = next(iter(regs))
                        if reg_id != current_reg_id:
                            other_refs.append((ms, me, reg_id))

            distinct_other_ids = {r[2] for r in other_refs}

            if ambiguous or len(distinct_other_ids) >= 2:
                if _EXPLICIT_PLACEMENT_RE.search(sentence):
                    advice_quotes.append(display_quote)
                continue

            if not distinct_other_ids:
                if _GENERAL_ADVICE_RE.search(sentence):
                    advice_quotes.append(display_quote)
                continue

            # Exactly one other installed mod.
            other_id = next(iter(distinct_other_ids))
            # Pick first span of other_id in the sentence.
            other_span = next((s, e) for s, e, rid in sorted(other_refs) if rid == other_id)
            direction = _evaluate_direction(sentence, other_span, self_re)

            if direction == "self_after_other":
                suggestions.append((current_reg_id, other_id, display_quote))
            elif direction == "other_after_self":
                suggestions.append((other_id, current_reg_id, display_quote))
            elif _EXPLICIT_PLACEMENT_RE.search(sentence):
                advice_quotes.append(display_quote)

    return suggestions, advice_quotes


def extract_steam_suggestions(
    descriptors: Mapping[str, ModDescriptor],
    steam_items: Mapping[str, Mapping[str, Any]],
    loaded_records: LoadedModRecords,
) -> dict[str, ModSuggestionsBundle]:
    """Parse cached Steam descriptions into per-mod suggestions, conflicts, and advice."""
    wid_to_regs, name_to_regs, name_re = _build_lookups(descriptors, steam_items)

    # Deduplicate candidate links by (mod_id, target_id), preferring "olist" over "sentence".
    best_by_pair: dict[tuple[str, str], SteamLinkSuggestion] = {}
    advice_by_mod: dict[str, list[SteamAdviceItem]] = defaultdict(list)
    seen_advice_by_mod: dict[str, set[str]] = defaultdict(set)

    def record_candidate(
        mod_id: str,
        target_id: str,
        source_mod_id: str,
        quote: str,
        kind: Literal["olist", "sentence"],
    ) -> None:
        if mod_id == target_id:
            return
        if mod_id not in descriptors or target_id not in descriptors:
            return
        rec = loaded_records.records.get(mod_id)
        if rec is not None:
            if any(lnk.target == target_id for lnk in rec.load_after):
                return
            if target_id in rec.dismissed:
                return

        key = (mod_id, target_id)
        existing = best_by_pair.get(key)
        if existing is not None:
            if existing.kind == "olist" or kind == "sentence":
                return

        best_by_pair[key] = SteamLinkSuggestion(
            mod_registry_id=mod_id,
            mod_name=_display_name(mod_id, descriptors),
            target_registry_id=target_id,
            target_name=_display_name(target_id, descriptors),
            source_mod_id=source_mod_id,
            source_mod_name=_display_name(source_mod_id, descriptors),
            quote=quote,
            kind=kind,
        )

    def record_advice(source_mod_id: str, quote: str) -> None:
        items = advice_by_mod[source_mod_id]
        if len(items) >= MAX_ADVICE_PER_MOD:
            return
        key = quote.casefold()
        if key in seen_advice_by_mod[source_mod_id]:
            return
        seen_advice_by_mod[source_mod_id].add(key)
        items.append(
            SteamAdviceItem(
                source_mod_id=source_mod_id,
                source_mod_name=_display_name(source_mod_id, descriptors),
                quote=quote,
            )
        )

    for reg_id, desc in descriptors.items():
        wid = (desc.remote_file_id or "").strip()
        if not wid:
            continue
        item = steam_items.get(wid)
        if not isinstance(item, Mapping):
            continue
        raw_desc = item.get("description")
        if not isinstance(raw_desc, str) or not raw_desc.strip():
            continue

        raw_title = item.get("title")
        steam_title = raw_title if isinstance(raw_title, str) else None
        self_re = _build_self_regex(desc, steam_title)

        token_map: list[tuple[str | None, str]] = []
        tokenized_raw = _replace_urls_with_tokens(
            raw_desc, reg_id, wid, descriptors, wid_to_regs, token_map
        )

        for mod_id, target_id, quote in _extract_pass_a_olist(
            tokenized_raw, reg_id, descriptors, token_map, name_re, name_to_regs, self_re
        ):
            record_candidate(mod_id, target_id, reg_id, quote, "olist")

        sent_suggestions, sent_advice = _extract_pass_b_sentences(
            tokenized_raw, reg_id, token_map, name_re, name_to_regs, self_re
        )
        for mod_id, target_id, quote in sent_suggestions:
            record_candidate(mod_id, target_id, reg_id, quote, "sentence")
        for quote in sent_advice:
            record_advice(reg_id, quote)

    suggestions_by_mod: dict[str, list[SteamLinkSuggestion]] = defaultdict(list)
    conflicts_by_mod: dict[str, list[SteamLinkSuggestion]] = defaultdict(list)

    for (mod_id, target_id), sugg in best_by_pair.items():
        cycle_path = _find_cycle_path(loaded_records.records, mod_id, target_id)
        if cycle_path is not None:
            cycle_names = tuple(_display_name(cid, descriptors) for cid in cycle_path)
            conflict_sugg = SteamLinkSuggestion(
                mod_registry_id=sugg.mod_registry_id,
                mod_name=sugg.mod_name,
                target_registry_id=sugg.target_registry_id,
                target_name=sugg.target_name,
                source_mod_id=sugg.source_mod_id,
                source_mod_name=sugg.source_mod_name,
                quote=sugg.quote,
                kind=sugg.kind,
                conflict_cycle=tuple(cycle_path),
                conflict_cycle_names=cycle_names,
            )
            conflicts_by_mod[mod_id].append(conflict_sugg)
        else:
            suggestions_by_mod[mod_id].append(sugg)

    all_mod_ids = set(suggestions_by_mod) | set(conflicts_by_mod) | set(advice_by_mod)
    return {
        mod_id: ModSuggestionsBundle(
            suggestions=suggestions_by_mod.get(mod_id, []),
            conflicts=conflicts_by_mod.get(mod_id, []),
            advice=advice_by_mod.get(mod_id, []),
        )
        for mod_id in sorted(all_mod_ids)
    }
