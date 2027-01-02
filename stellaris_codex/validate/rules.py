"""Shared validation models, version signals, dependency matching, and path classifiers."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from stellaris_codex.env import _COMPAT_RE, _SUPPORTED_RE
from stellaris_codex.model.types import GameVersionInfo, ModDescriptor

Severity = Literal["error", "warning", "info"]
RiskTier = Literal["Blocked", "Conflict", "Caution", "Clean"]
VersionDetail = Literal["major_older", "minor_older", "compatible", "newer", "invalid", "unknown"]
DependencyMatchKind = Literal["exact", "normalized", "jaccard", "missing"]

_TITLE_WARNING_RE = re.compile(r"\b(OBSOLETE|DISCONTINUED|ABANDONED|DO NOT USE)\b", re.IGNORECASE)
_DESC_WARNING_PATTERNS = (
    re.compile(r"\bthis mod is (?:obsolete|discontinued|abandoned|broken(?!\s+(?:down|up|into)))\b", re.IGNORECASE),
    re.compile(r"\bno longer (?:maintained|supported|updated)\b", re.IGNORECASE),
    re.compile(r"\bdeprecated\s*[-—:]\s*use\b", re.IGNORECASE),
)

_TRAILING_BRACKET_RE = re.compile(r"\s*(?:\[[^\]]*\]|\([^)]*\))\s*$")
_TRAILING_VERSION_RE = re.compile(
    r"(?:\s*[-—:|]+\s*|\s+)v?\d+(?:\.\d+)*(?:\.\*|\+)?(?:\s+(?:playable|wip|hotfix|update|updated|edition|beta))*\s*$",
    re.IGNORECASE,
)
_PUNCT_RE = re.compile(r"[\W_]+")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]|\(([^)]*)\)")

_GENERIC_TOKENS = frozenset(
    {
        "mod",
        "mods",
        "patch",
        "patches",
        "fix",
        "fixes",
        "addon",
        "addons",
        "dlc",
        "version",
        "for",
        "and",
        "the",
        "of",
        "in",
        "to",
        "a",
        "an",
        "with",
        "edition",
        "stellaris",
    }
)

_IGNORED_PREFIXES = ("thumbnails/", ".idea/", ".cwtools/", ".git/")
_IGNORED_BASENAME_PREFIXES = ("readme", "license", "changelog")
_GAMEPLAY_PREFIXES = ("common/", "events/", "interface/", "localisation/replace/")


@dataclass(frozen=True)
class AuditFinding:
    finding_id: str
    code: str
    severity: Severity
    category: str
    title: str
    detail: str
    registry_ids: tuple[str, ...]
    suggested_action: str = ""
    evidence_hash: str = ""


@dataclass(frozen=True)
class VersionSignal:
    version_detail: VersionDetail
    confirmed_for_game: bool = False
    confirmed_snippet: str = ""
    confirmed_match: str = ""
    author_warning: bool = False
    warning_snippet: str = ""
    steam_delisted: bool = False
    steam_updated_at: int | None = None


def make_finding_id(
    code: str,
    registry_ids: tuple[str, ...] | list[str],
    *,
    directed: bool = False,
    discriminator: str | None = None,
) -> str:
    """Compute a deterministic 16-char finding ID from code and registry IDs."""
    payload = f"{code}:{'|'.join(registry_ids if directed else sorted(registry_ids))}"
    if discriminator is not None:
        payload = f"{payload}:{discriminator}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def make_evidence_hash(*parts: Any) -> str:
    """Compute a deterministic 16-char SHA-256 digest of canonical JSON-serialized evidence parts."""
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def extract_game_codename(game_version: GameVersionInfo | None) -> str | None:
    """Extract the release codename token (e.g. 'Cygnus') from `GameVersionInfo.version`."""
    if game_version is None or not game_version.version:
        return None
    for raw_tok in game_version.version.split():
        tok = raw_tok.strip("()[],:;-")
        if not tok:
            continue
        low = tok.lower()
        if low in {"stellaris", "version", "patch", "beta", "target"}:
            continue
        if re.match(r"^v?\d", tok, re.IGNORECASE):
            continue
        if re.match(r"^[A-Za-z][A-Za-z0-9_-]*$", tok):
            return tok
    return None


def classify_version_detail(supported_version: str | None, compat_version: str | None) -> VersionDetail:
    """Classify a mod's `supported_version` with major vs. minor older granularity."""
    if not supported_version or not supported_version.strip():
        return "unknown"
    if not compat_version or not compat_version.strip():
        return "unknown"

    compat_match = _COMPAT_RE.match(compat_version.strip())
    if not compat_match:
        return "unknown"
    c_major, c_minor = int(compat_match.group(1)), int(compat_match.group(2))

    sv_match = _SUPPORTED_RE.match(supported_version.strip())
    if not sv_match:
        return "invalid"
    # A wildcard part matches whatever the game has
    sv_major = int(sv_match.group(1) or c_major)
    sv_minor = int(sv_match.group(2) or c_minor)

    if (sv_major, sv_minor) == (c_major, c_minor):
        return "compatible"
    if sv_major < c_major:
        return "major_older"
    if sv_major == c_major and sv_minor < c_minor:
        return "minor_older"
    return "newer"


def _extract_snippet(text: str, start: int, end: int, radius: int = 30) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    snippet = " ".join(text[lo:hi].split())
    if lo > 0:
        snippet = "..." + snippet
    if hi < len(text):
        snippet = snippet + "..."
    return snippet


def analyze_version_signals(
    desc: ModDescriptor,
    game_version: GameVersionInfo | None,
    steam_entry: dict[str, Any] | None,
) -> VersionSignal:
    """Combine `.mod` version classification with cached Steam Workshop confirmation/warning signals."""
    compat_version = game_version.mods_compatibility_version if game_version else None
    version_detail = classify_version_detail(desc.supported_version, compat_version)

    confirmed_for_game = False
    confirmed_snippet = ""
    confirmed_match = ""
    author_warning = False
    warning_snippet = ""
    steam_delisted = bool(steam_entry and steam_entry.get("result") == 9)

    raw_updated = steam_entry.get("time_updated") if steam_entry else None
    steam_updated_at = int(raw_updated) if raw_updated is not None else None

    steam_title = str(steam_entry.get("title") or "") if steam_entry else ""
    steam_desc = str(steam_entry.get("description") or "") if steam_entry else ""

    # Check author deprecation warnings in title/name first, then explicit description phrases
    for candidate_title in (steam_title, desc.name):
        if not candidate_title:
            continue
        m = _TITLE_WARNING_RE.search(candidate_title)
        if m:
            author_warning = True
            warning_snippet = _extract_snippet(candidate_title, m.start(), m.end())
            break

    if not author_warning and steam_desc:
        for pat in _DESC_WARNING_PATTERNS:
            m = pat.search(steam_desc)
            if m:
                author_warning = True
                warning_snippet = _extract_snippet(steam_desc, m.start(), m.end())
                break

    # Check Steam description confirmation for current game major.minor or codename
    if steam_desc:
        compat_match = _COMPAT_RE.match(compat_version.strip()) if compat_version else None
        if compat_match:
            g_major, g_minor = compat_match.group(1), compat_match.group(2)
            ver_pat = re.compile(rf"(?<![0-9.]){re.escape(g_major)}\.{re.escape(g_minor)}(?![0-9])")
            m = ver_pat.search(steam_desc)
            if m:
                confirmed_for_game = True
                confirmed_snippet = _extract_snippet(steam_desc, m.start(), m.end())
                confirmed_match = f"{g_major}.{g_minor}"

        if not confirmed_for_game:
            codename = extract_game_codename(game_version)
            if codename:
                code_pat = re.compile(rf"\b{re.escape(codename)}\b", re.IGNORECASE)
                m = code_pat.search(steam_desc)
                if m:
                    confirmed_for_game = True
                    confirmed_snippet = _extract_snippet(steam_desc, m.start(), m.end())
                    confirmed_match = codename

    return VersionSignal(
        version_detail=version_detail,
        confirmed_for_game=confirmed_for_game,
        confirmed_snippet=confirmed_snippet,
        confirmed_match=confirmed_match,
        author_warning=author_warning,
        warning_snippet=warning_snippet,
        steam_delisted=steam_delisted,
        steam_updated_at=steam_updated_at,
    )


def _strip_quotes_ws(value: str) -> str:
    return value.strip().strip("\"'").strip()


def _normalize_mod_name(value: str) -> str:
    text = _strip_quotes_ws(value)
    while True:
        updated = _TRAILING_BRACKET_RE.sub("", text).strip()
        updated = _TRAILING_VERSION_RE.sub("", updated).strip()
        if updated == text:
            break
        text = updated
    cleaned = _PUNCT_RE.sub(" ", text.lower())
    return " ".join(cleaned.split())


def same_bracket_words(first: str, second: str) -> bool:
    """True when two names differ in their brackets by version numbers at most."""

    def words(name: str) -> set[str]:
        text = " ".join(a or b for a, b in _BRACKET_RE.findall(name.lower()))
        return set(re.findall(r"[^\W\d_]+", text)) - {"v"}

    return words(first) == words(second)


def match_dependency_name(
    dep_name: str,
    installed_names: dict[str, list[str]],
) -> tuple[DependencyMatchKind, list[str]]:
    """Match a `.mod` dependency name against installed mod names using exact, normalized, or Jaccard matching."""
    cleaned_dep = _strip_quotes_ws(dep_name)
    if not cleaned_dep:
        return "missing", []

    dep_lower = cleaned_dep.lower()
    exact_hits: list[str] = []
    for name, reg_ids in installed_names.items():
        if _strip_quotes_ws(name).lower() == dep_lower:
            exact_hits.extend(reg_ids)
    if exact_hits:
        return "exact", list(dict.fromkeys(exact_hits))

    dep_norm = _normalize_mod_name(cleaned_dep)
    if not dep_norm:
        return "missing", []

    norm_map: dict[str, list[str]] = {}
    for name, reg_ids in installed_names.items():
        norm_name = _normalize_mod_name(name)
        if not norm_name:
            continue
        norm_map.setdefault(norm_name, []).extend(reg_ids)

    if dep_norm in norm_map:
        return "normalized", list(dict.fromkeys(norm_map[dep_norm]))

    dep_tokens = set(dep_norm.split())
    best_score = 0.0
    best_ids: list[str] = []
    for cand_norm, reg_ids in sorted(norm_map.items()):
        cand_tokens = set(cand_norm.split())
        if not cand_tokens:
            continue
        inter = dep_tokens & cand_tokens
        if not inter:
            continue
        if len(inter) < 2 and not any(tok not in _GENERIC_TOKENS for tok in inter):
            continue
        union = dep_tokens | cand_tokens
        score = len(inter) / len(union)
        if score >= 0.65 and score > best_score:
            best_score = score
            best_ids = list(dict.fromkeys(reg_ids))

    if best_ids:
        return "jaccard", best_ids
    return "missing", []


def _norm_relpath(relpath: str) -> str:
    return relpath.replace("\\", "/").lstrip("/").lower()


def is_ignored_metadata_path(relpath: str) -> bool:
    """Return True for non-gameplay metadata, docs, and IDE/VCS files excluded from conflict scoring."""
    p = _norm_relpath(relpath)
    if not p:
        return True
    if p == "descriptor.mod" or p == "description.md":
        return True
    if p == "thumbnail" or p.startswith("thumbnail."):
        return True
    if p == ".ds_store" or p.endswith("/.ds_store"):
        return True
    for prefix in _IGNORED_PREFIXES:
        if p.startswith(prefix) or f"/{prefix}" in p:
            return True
    basename = p.rsplit("/", 1)[-1]
    if basename.startswith(_IGNORED_BASENAME_PREFIXES):
        return True
    return False


def is_gameplay_path(relpath: str) -> bool:
    """Return True for gameplay-affecting script/UI/replace-localisation paths."""
    if is_ignored_metadata_path(relpath):
        return False
    p = _norm_relpath(relpath)
    return p.startswith(_GAMEPLAY_PREFIXES)


def is_asset_path(relpath: str) -> bool:
    """Return True for non-ignored asset or standard localisation paths."""
    if is_ignored_metadata_path(relpath):
        return False
    return not is_gameplay_path(relpath)
