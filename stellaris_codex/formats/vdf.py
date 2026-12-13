"""Minimal recursive-descent parser for Valve KeyValues (VDF/ACF) text files."""

from __future__ import annotations

from typing import Any


_ESCAPE_MAP = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "\\": "\\",
    '"': '"',
}


def _tokenize_vdf(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    i = 0
    n = len(text)

    while i < n:
        ch = text[i]

        if ch.isspace():
            i += 1
            continue

        # Line comment // ...
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue

        if ch in ("{", "}"):
            tokens.append((ch, ch))
            i += 1
            continue

        if ch == '"':
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\":
                    i += 1
                    if i >= n:
                        raise ValueError("Unterminated escape sequence in VDF string")
                    esc = text[i]
                    buf.append(_ESCAPE_MAP.get(esc, esc))
                    i += 1
                elif c == '"':
                    closed = True
                    i += 1
                    break
                else:
                    buf.append(c)
                    i += 1
            if not closed:
                raise ValueError("Unterminated quoted string in VDF")
            tokens.append(("STR", "".join(buf)))
            continue

        # Unquoted token
        start = i
        while i < n and not text[i].isspace() and text[i] not in ('{', '}', '"'):
            if text[i] == "/" and i + 1 < n and text[i + 1] == "/":
                break
            i += 1
        tokens.append(("STR", text[start:i]))

    return tokens


def _parse_block(tokens: list[tuple[str, str]], pos: int, expect_closing_brace: bool) -> tuple[dict[str, Any], int]:
    result: dict[str, Any] = {}
    n = len(tokens)

    while pos < n:
        tok_type, tok_val = tokens[pos]
        if tok_type == "}":
            if not expect_closing_brace:
                raise ValueError("Unexpected '}' in VDF")
            return result, pos + 1

        if tok_type != "STR":
            raise ValueError(f"Expected key string in VDF, got {tok_type!r}")

        key = tok_val
        pos += 1
        if pos >= n:
            raise ValueError(f"Unexpected end of VDF after key {key!r}")

        val_type, val_str = tokens[pos]
        if val_type == "{":
            sub_dict, pos = _parse_block(tokens, pos + 1, expect_closing_brace=True)
            result[key] = sub_dict
        elif val_type == "STR":
            result[key] = val_str
            pos += 1
        else:
            raise ValueError(f"Expected value or '{{' after key {key!r}, got {val_type!r}")

    if expect_closing_brace:
        raise ValueError("Unclosed '{' block in VDF")

    return result, pos


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve KeyValues (VDF/ACF) text into nested Python dictionaries."""
    if text.startswith("\ufeff"):
        text = text[1:]
    tokens = _tokenize_vdf(text)
    parsed, _ = _parse_block(tokens, 0, expect_closing_brace=False)
    return parsed
