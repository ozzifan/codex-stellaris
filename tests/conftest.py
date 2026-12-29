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


@pytest.fixture(autouse=True)
def _no_first_run_backup_from_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    """The CLI and tray make a real first-run backup in the data folder, which for many tests is the
    repository checkout. Tests of that backup call `stellaris_codex.backups` directly instead."""
    from stellaris_codex import cli, tray

    def _skip(**_kwargs):
        return {"status": "skipped-in-tests", "path": None}

    monkeypatch.setattr(cli, "run_first_run_backup", _skip)
    monkeypatch.setattr(tray, "run_first_run_backup", _skip)
