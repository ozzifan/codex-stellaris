"""Parser for Paradox `.mod` and `descriptor.mod` files."""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath

from stellaris_codex.env import classify_supported_version
from stellaris_codex.model.types import ModDescriptor


# Keys whose quoted values are filesystem paths. Their backslashes are kept literally
# (Windows paths such as C:\mods\x\ or UNC \\server\share), and the value ends at
# the first double quote, because a path can never contain one.
_LITERAL_PATH_KEYS = frozenset({"path", "archive", "replace_path"})


def _read_literal_string(text: str, i: int) -> tuple[str, int, bool]:
    """Read a path value starting just after its opening quote; backslashes are literal."""
    end = text.find('"', i)
    if end == -1:
        return text[i:], len(text), False
    return text[i:end], end + 1, True


def _read_escaped_string(text: str, i: int) -> tuple[str, int, bool]:
    """Read a text value starting just after its opening quote.

    ``\\"`` becomes ``"`` and ``\\\\`` becomes ``\\``; any other backslash is kept as written.
    """
    n = len(text)
    buf: list[str] = []
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n and text[i + 1] in ('"', "\\"):
            buf.append(text[i + 1])
            i += 2
        elif c == '"':
            return "".join(buf), i + 1, True
        else:
            buf.append(c)
            i += 1
    return "".join(buf), n, False


def _tokenize_descriptor(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    tokens: list[tuple[str, str]] = []
    warnings: list[str] = []
    # Key that owns each open ``{`` block, so ``replace_path = { "a\\b" }`` is read as a path too.
    block_keys: list[str | None] = []
    i = 0
    n = len(text)

    def _assigned_key() -> str | None:
        if len(tokens) >= 2 and tokens[-1][0] == "=" and tokens[-2][0] in ("ATOM", "STR"):
            return tokens[-2][1].lower()
        return None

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
            block_keys.append(_assigned_key())
            tokens.append((ch, ch))
            i += 1
            continue
        if ch == "}":
            if block_keys:
                block_keys.pop()
            tokens.append((ch, ch))
            i += 1
            continue
        if ch == "=":
            tokens.append((ch, ch))
            i += 1
            continue
        if ch == '"':
            key = _assigned_key()
            if key is None and block_keys:
                key = block_keys[-1]
            reader = _read_literal_string if key in _LITERAL_PATH_KEYS else _read_escaped_string
            value, i, closed = reader(text, i + 1)
            if not closed:
                warnings.append("Unterminated quoted string in .mod descriptor")
            tokens.append(("STR", value))
            continue

        start = i
        while i < n and not text[i].isspace() and text[i] not in ("{", "}", "=", "#", '"'):
            i += 1
        tokens.append(("ATOM", text[start:i]))

    return tokens, warnings


def _normalize_replace_path(raw: str) -> str:
    return raw.replace("\\", "/").strip().strip("/").lower()


def _resolve_mod_target(raw: str, user_dir: Path | None) -> Path:
    """Turn a descriptor ``path``/``archive`` value into a Path.

    Windows absolute paths (``C:\\...``) and UNC paths (``\\\\server\\share``) are recognised on every OS,
    so they are never joined onto ``user_dir``. Relative values are resolved against ``user_dir``.
    """
    raw = raw.strip()
    if raw.startswith("\\\\"):
        # UNC: keep the leading double backslash, collapse any doubled separators after it.
        return Path("\\\\" + re.sub(r"[\\/]+", r"\\", raw[2:]))
    norm = raw.replace("\\", "/")
    p = Path(norm)
    if p.is_absolute() or PureWindowsPath(raw).is_absolute():
        return p
    if user_dir is not None:
        return user_dir / p
    return p


def parse_descriptor_text(
    text: str,
    *,
    registry_id: str,
    source_name: str,
    user_dir: Path | None = None,
    compat_version: str | None = None,
    check_targets_on_disk: bool = True,
) -> ModDescriptor:
    """Parse `.mod` descriptor text into a `ModDescriptor`."""
    if text.startswith("\ufeff"):
        text = text[1:]
    tokens, warnings = _tokenize_descriptor(text)

    name: str | None = None
    supported_version = ""
    remote_file_id: str | None = None
    picture: str | None = None
    version: str | None = None
    mod_path: Path | None = None
    archive_path: Path | None = None
    replace_paths: list[str] = []
    dependencies: list[str] = []
    tags: list[str] = []

    idx = 0
    total = len(tokens)
    while idx < total:
        tok_kind, tok_val = tokens[idx]
        if tok_kind not in ("ATOM", "STR"):
            idx += 1
            continue

        key = tok_val.lower()
        if idx + 1 >= total or tokens[idx + 1][0] != "=":
            idx += 1
            continue

        idx += 2
        if idx >= total:
            warnings.append(f"Missing value for key '{key}' in {source_name}")
            break

        val_kind, val_str = tokens[idx]
        if val_kind == "{":
            items: list[str] = []
            idx += 1
            depth = 1
            while idx < total and depth > 0:
                k, v = tokens[idx]
                if k == "{":
                    depth += 1
                elif k == "}":
                    depth -= 1
                elif depth == 1 and k in ("STR", "ATOM"):
                    items.append(v)
                idx += 1
            if depth > 0:
                warnings.append(f"Unclosed block for '{key}' in {source_name}")

            if key == "tags":
                tags.extend(items)
            elif key == "dependencies":
                dependencies.extend(items)
            elif key == "replace_path":
                replace_paths.extend(norm for item in items if (norm := _normalize_replace_path(item)))
            continue

        idx += 1
        if key == "name":
            name = val_str
        elif key == "supported_version":
            supported_version = val_str
        elif key == "remote_file_id":
            remote_file_id = val_str
        elif key == "picture":
            picture = val_str
        elif key == "version":
            version = val_str
        elif key == "path":
            mod_path = _resolve_mod_target(val_str, user_dir)
        elif key == "archive":
            archive_path = _resolve_mod_target(val_str, user_dir)
        elif key == "replace_path":
            norm = _normalize_replace_path(val_str)
            if norm:
                replace_paths.append(norm)

    if not name:
        name = Path(source_name).stem
        warnings.append(f"Missing 'name' field in {source_name}")

    if check_targets_on_disk:
        if archive_path is not None and not archive_path.is_file():
            warnings.append(f"Mod archive is missing on disk: {archive_path}")
        elif mod_path is not None and not mod_path.is_dir():
            warnings.append(f"Mod directory is missing on disk: {mod_path}")

    version_status = classify_supported_version(supported_version, compat_version)

    return ModDescriptor(
        registry_id=registry_id,
        name=name,
        supported_version=supported_version,
        remote_file_id=remote_file_id,
        tags=tags,
        picture=picture,
        version=version,
        path=mod_path,
        archive=archive_path,
        replace_path=replace_paths,
        dependencies=dependencies,
        parse_warnings=warnings,
        version_status=version_status,
    )


def parse_descriptor_file(
    mod_file: Path,
    user_dir: Path | None = None,
    compat_version: str | None = None,
) -> ModDescriptor:
    """Parse a `.mod` descriptor file into a `ModDescriptor`."""
    read_warnings: list[str] = []
    try:
        text = mod_file.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = mod_file.read_text(encoding="utf-8", errors="replace")
        read_warnings.append(f"Invalid UTF-8 bytes replaced while reading {mod_file.name}")
    except OSError as exc:
        read_warnings.append(f"Failed to read descriptor {mod_file}: {exc}")
        text = ""

    if user_dir is not None:
        try:
            registry_id = mod_file.relative_to(user_dir).as_posix()
        except ValueError:
            registry_id = f"mod/{mod_file.name}"
    else:
        registry_id = f"mod/{mod_file.name}"

    desc = parse_descriptor_text(
        text,
        registry_id=registry_id,
        source_name=mod_file.name,
        user_dir=user_dir,
        compat_version=compat_version,
        check_targets_on_disk=True,
    )
    if read_warnings:
        desc.parse_warnings = [*read_warnings, *desc.parse_warnings]
    return desc


FROZEN_DESCRIPTOR_PREFIX = "codex_frozen_"


def discover_descriptors(
    user_dir: Path,
    compat_version: str | None = None,
) -> list[ModDescriptor]:
    """Discover and parse all `<user_dir>/mod/*.mod` descriptors, skipping frozen descriptors."""
    mod_dir = user_dir / "mod"
    if not mod_dir.is_dir():
        return []
    return [
        parse_descriptor_file(mod_file, user_dir=user_dir, compat_version=compat_version)
        for mod_file in sorted(mod_dir.glob("*.mod"))
        if not mod_file.name.lower().startswith(FROZEN_DESCRIPTOR_PREFIX)
    ]
