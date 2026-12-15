"""Export the FastAPI OpenAPI schema for codex; Stellaris without indexing a game folder."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from stellaris_codex.api.app import create_app
from stellaris_codex.model.types import StellarisPaths


def build_openapi_schema() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        app = create_app(
            paths=StellarisPaths(game_dir=None, user_dir=None, workshop_dir=None),
            data_root=root,
            defer_index=False,
        )
        return app.openapi()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export OpenAPI JSON schema")
    parser.add_argument("--out", type=Path, default=None, help="Output file path (default: stdout)")
    args = parser.parse_args(argv)
    schema = build_openapi_schema()
    rendered = json.dumps(schema, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
