"""Shared fixtures: keep the developer's own configuration out of every test."""

from __future__ import annotations

import pytest

from stellaris_codex import env


@pytest.fixture(autouse=True)
def _isolate_from_developer_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("STELLARIS_GAME", "STELLARIS_USER", "STELLARIS_WORKSHOP", "STELLARIS_DATA_ROOT"):
        monkeypatch.delenv(name, raising=False)
    load_config = env._load_config
    monkeypatch.setattr(
        env,
        "_load_config",
        lambda path, errors, data_root=None: load_config(path, errors) if path is not None else {},
    )
