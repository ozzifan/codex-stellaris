"""Build the Steam Workshop update kit for a release.

Used by .github/workflows/release-draft.yml. It can also be run locally:

    python tools/release/build_workshop_kit.py 0.1.0-beta.11 kit-folder

The kit folder gets:
    codex_stellaris_workshop/        descriptor.mod (this version), README.md, thumbnail.png
    codex_stellaris_workshop.mod     the launcher's copy of the descriptor
    STEAM_CHANGE_NOTES.txt           this version's note from docs/steam-changenotes.md
    STEAM_PAGE_DESCRIPTION.txt       the Workshop page text from workshop/page-description.txt
    UPDATE_STEPS.txt                 how to upload it
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from draft_release_notes import ROOT, ReleaseError, steam_note  # noqa: E402

MOD_DIR = "codex_stellaris_workshop"
PAGE_DESCRIPTION_MAX = 8000  # Steam's limit for a Workshop description


def _descriptor(version: str, root: Path) -> str:
    text = (root / "workshop" / "descriptor.mod").read_text(encoding="utf-8").replace("\r\n", "\n")
    new, count = re.subn(r'^version="[^"]*"$', f'version="{version}"', text, flags=re.M)
    if count != 1:
        raise ReleaseError("workshop/descriptor.mod needs exactly one version=\"...\" line.")
    if not re.search(r'^remote_file_id="\d+"$', new, re.M):
        raise ReleaseError(
            "workshop/descriptor.mod has no remote_file_id line, so an upload would not update the Workshop item."
        )
    return new


def _page_description(root: Path) -> str:
    path = root / "workshop" / "page-description.txt"
    text = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    if not text:
        raise ReleaseError("workshop/page-description.txt is missing or empty.")
    if not text.isascii():
        raise ReleaseError("workshop/page-description.txt must be plain ASCII (for example ' instead of \u2019).")
    # Steam counts a line break as two characters, as in the text it returns.
    if len(text.replace("\n", "\r\n")) > PAGE_DESCRIPTION_MAX:
        raise ReleaseError(f"workshop/page-description.txt is longer than {PAGE_DESCRIPTION_MAX} characters.")
    return text


def _crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii")


def build_kit(version: str, out_dir: Path, root: Path = ROOT) -> Path:
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ReleaseError(f"{out_dir} is not empty.")
    descriptor = _descriptor(version, root)
    note = steam_note(version, root)
    page = _page_description(root)
    steps = (root / "workshop" / "UPDATE_STEPS.txt").read_text(encoding="utf-8").replace("{{VERSION}}", version)

    mod = out_dir / MOD_DIR
    mod.mkdir(parents=True)
    (mod / "descriptor.mod").write_text(descriptor, encoding="utf-8", newline="\n")
    shutil.copyfile(root / "README.md", mod / "README.md")
    shutil.copyfile(root / "workshop" / "thumbnail.png", mod / "thumbnail.png")
    (out_dir / f"{MOD_DIR}.mod").write_text(
        descriptor.rstrip("\n") + f'\npath="mod/{MOD_DIR}"\n', encoding="utf-8", newline="\n"
    )
    (out_dir / "STEAM_CHANGE_NOTES.txt").write_bytes(_crlf(note + "\n"))
    (out_dir / "STEAM_PAGE_DESCRIPTION.txt").write_bytes(_crlf(page + "\n"))
    (out_dir / "UPDATE_STEPS.txt").write_bytes(_crlf(steps))
    return out_dir


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("Usage: build_workshop_kit.py VERSION OUTPUT_FOLDER", file=sys.stderr)
        return 2
    version = argv[1].removeprefix("v")
    try:
        build_kit(version, Path(argv[2]))
    except ReleaseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Built the Steam Workshop kit for v{version} in {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
