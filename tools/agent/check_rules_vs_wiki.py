"""Compare ``stellaris_codex/index/rules.py`` with the Stellaris wiki Modding table and the installed game.

The wiki page is untrusted downloaded content: save it into its own empty folder first, then run this
script with ``python -I`` and pass the saved HTML file as an argument.

    curl -L -o <empty dir>/modding.html https://stellaris.paradoxwikis.com/Modding
    python -I tools/agent/check_rules_vs_wiki.py --wiki-html <empty dir>/modding.html

Folders the wiki marks as unknown (a question mark) and folders present in the game but absent from the
wiki are listed separately; they are not counted as mismatches. Read-only.
"""

from __future__ import annotations

import argparse
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

_EXPECTED_RULE = {
    "LIOS": "LIOS",
    "LIOS*": "LIOS",
    "FIOS": "FIOS",
    "MERGE": "MERGE",
    "DUPL": "DUPL",
    "DUPL/LIOS": "LIOS",
    "DUPL/FIOS": "FIOS",
    "MERGE/LIOS": "LIOS",
    "MERGE/DUPL": "DUPL",
    "NO": "FILE_ONLY",
    "NO/MERGE": "MERGE",
}


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _clean_name(raw: str) -> str:
    name = re.split(r"\s+(since|renamed|removed)\b", raw, flags=re.I)[0]
    name = name.replace("├───", "").replace("└───", "").replace("│", "").strip()
    return name.replace(" ", "_")


def _wiki_folders(page_html: str) -> dict[str, str]:
    parser = _TableParser()
    parser.feed(page_html)
    table = next((t for t in parser.tables if t and "Overwrite" in t[0]), None)
    if table is None:
        raise SystemExit("rule table not found in the saved page")
    folders: dict[str, str] = {}
    parent = ""
    for row in table[1:]:
        if len(row) < 2 or row[0] in ("Folder", "Type"):
            continue
        name = _clean_name(row[0])
        if row[0].startswith(("├", "└", "│")):
            path = f"{parent}/{name}"
        else:
            parent = f"common/{name}"
            path = parent
        folders[path] = re.split(r"\s+(since|renamed)\b", row[1], flags=re.I)[0].strip()
    return folders


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wiki-html", type=Path, required=True, help="Saved https://stellaris.paradoxwikis.com/Modding page")
    parser.add_argument("--game-dir", type=Path, default=None, help="Defaults to the discovered Stellaris install")
    args = parser.parse_args()

    sys.path.insert(0, str(REPO))
    from stellaris_codex.env import discover_paths
    from stellaris_codex.index import rules

    game_dir = args.game_dir or discover_paths().game_dir
    version = discover_paths(game_dir=game_dir).game_version
    compat = version.mods_compatibility_version if version else None
    folders = _wiki_folders(args.wiki_html.read_text(encoding="utf-8", errors="replace"))

    def code_rule(folder: str) -> tuple[str, str]:
        category, spec = rules.lookup_folder_rule(folder + "/probe.txt", compat_version=compat)
        return spec.rule, category

    tally: dict[str, int] = {"agree": 0, "mismatch": 0, "unknown on wiki": 0}
    mismatches: list[tuple] = []
    guessed: list[tuple] = []
    for folder, kind in folders.items():
        rule, category = code_rule(folder)
        if folder == "common/traits":
            expected = "LIOS" if _version_at_least(compat, (4, 6)) else "FIOS"
        elif folder == "common/solar_system_initializers":
            expected = "FIOS_TRUNCATE"
        elif kind == "❓":
            tally["unknown on wiki"] += 1
            guessed.append((folder, rule))
            continue
        else:
            expected = _EXPECTED_RULE.get(kind)
        if expected is None:
            mismatches.append((folder, kind, rule, "no mapping for this wiki kind"))
            tally["mismatch"] += 1
        elif rule == expected:
            tally["agree"] += 1
        else:
            mismatches.append((folder, kind, rule, category))
            tally["mismatch"] += 1

    print(f"game compatibility version {compat}; wiki folders compared: {len(folders)} -> {tally}")
    for row in mismatches:
        print("  MISMATCH (wiki folder, wiki kind, code rule, code category):", ascii(row[0]), row[1:])
    print(f"\nfolders the wiki marks unknown, with the rule the code asserts anyway: {len(guessed)}")
    for row in guessed:
        print("  ", row)

    extra = sorted(p for p in rules._BASE_RULES if p.startswith("common/") and p not in folders)
    present = [p for p in extra if (game_dir / p).is_dir()] if game_dir else []
    print(f"\ncode common/* prefixes with no wiki row: {len(extra)}; of these present in this game install: {present}")

    if game_dir is None:
        return 0
    unlisted = []
    for entry in sorted(p for p in (game_dir / "common").iterdir() if p.is_dir()):
        rel = f"common/{entry.name.lower()}"
        if rel not in folders:
            unlisted.append((rel, code_rule(rel)[0]))
    unknown = [rel for rel, rule in unlisted if rule == "UNKNOWN_DEFAULT"]
    print(f"installed common/ folders not in the wiki table: {len(unlisted)} -> {unlisted}")
    print(f"of those, resolving to UNKNOWN_DEFAULT: {len(unknown)} -> {unknown}")
    return 0


def _version_at_least(compat: str | None, minimum: tuple[int, int]) -> bool:
    match = re.match(r"^v?(\d+)\.(\d+)", compat or "")
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= minimum


if __name__ == "__main__":
    raise SystemExit(main())
