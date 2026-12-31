"""Conflicts whose winning mod declares a dependency on every mod it overrides are marked "expected"."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from stellaris_codex.api.app import create_app
from stellaris_codex.env import discover_paths
from stellaris_codex.validate.rules import match_dependency_name, same_bracket_words

# "Star Map Extra" is not installed; a mod with a similar name must not stand in for it.
# Load order. Each "zz_/90_/50_/10_" file name makes the later mod win its objects.
MODS = {
    "base": ("Big Overhaul", []),
    "other": ("Other Mod", []),
    "similar": ("Star Map Extra Fix", []),
    "patch": ("Big Overhaul (Compatibility Patch)", []),
    "sub": ("Submod", ["Big Overhaul (4.6)", "Star Map Extra"]),
}


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    game, user = tmp_path / "game", tmp_path / "user"
    (game / "common" / "buildings").mkdir(parents=True)
    (game / "common" / "buildings" / "00_vanilla.txt").write_text("b_vanilla = { cost = 1 }\n", encoding="utf-8")
    (user / "mod").mkdir(parents=True)
    objects = {
        "base": ["b_expected", "b_partly", "b_vanilla", "b_reversed"],
        "other": ["b_partly", "b_unrelated"],
        "similar": ["b_similar_name"],
        "patch": ["b_bracket_name"],
        "sub": ["b_expected", "b_partly", "b_unrelated", "b_similar_name", "b_bracket_name"],
    }
    for number, (slug, (name, deps)) in enumerate(MODS.items(), start=1):
        root = tmp_path / "mods" / slug
        (root / "common" / "buildings").mkdir(parents=True)
        (root / "common" / "buildings" / f"{number}0_{slug}.txt").write_text(
            "".join(f"{key} = {{ cost = {number}0 }}\n" for key in objects[slug]), encoding="utf-8"
        )
        dep_lines = "".join(f'\t"{dep}"\n' for dep in deps)
        (user / "mod" / f"{slug}.mod").write_text(
            f'name="{name}"\npath="{root.as_posix()}"\ndependencies={{\n{dep_lines}}}\n', encoding="utf-8"
        )
    # The submod's own object loses to the base mod: the dependency points the wrong way for a hint.
    sub_buildings = tmp_path / "mods" / "sub" / "common" / "buildings"
    (sub_buildings / "05_early.txt").write_text("b_reversed = { cost = 5 }\n", encoding="utf-8")
    # One whole file replaced by the submod.
    for slug in ("base", "sub"):
        (tmp_path / "mods" / slug / "interface").mkdir()
        (tmp_path / "mods" / slug / "interface" / "same.gui").write_text(f"guiTypes = {{ name = {slug} }}\n", encoding="utf-8")

    app = create_app(paths=discover_paths(game_dir=game, user_dir=user), data_root=tmp_path / "data")
    client = TestClient(app, base_url="http://127.0.0.1:8765", headers={"X-Codex-Request": "1"})
    client.post("/api/playsets", json={"name": "Pack", "slug": "pack"})
    items = [{"type": "mod", "registry_id": f"mod/{slug}.mod", "enabled": True} for slug in MODS]
    assert client.put("/api/playsets/pack", json={"items": items}).status_code == 200
    assert client.post("/api/playsets/pack/activate").status_code == 200
    return client


EXPECTED = {"b_expected", "interface/same.gui"}


def test_the_similar_name_would_match_loosely():
    names = {name: [slug] for slug, (name, _) in MODS.items()}
    assert match_dependency_name("Star Map Extra", names) == ("jaccard", ["similar"])


def test_normalized_match_keeps_letters_of_every_script():
    assert match_dependency_name("行星视图 UI", {"星际地图 UI": ["a"]}) == ("missing", [])
    assert match_dependency_name("行星视图 4.6", {"行星视图": ["a"]}) == ("normalized", ["a"])


@pytest.mark.parametrize(
    ("dependency", "mod", "same"),
    [
        ("Big Overhaul (4.6)", "Big Overhaul", True),
        ("Big Overhaul [v4.4+]", "Big Overhaul (4.6)", True),
        ("Big Overhaul (Legacy)", "Big Overhaul [legacy] 4.6", True),
        ("Big Overhaul (4.6)", "Big Overhaul (Compatibility Patch)", False),
        ("行星视图", "行星视图 (补丁)", False),
    ],
)
def test_only_version_brackets_are_ignored(dependency: str, mod: str, same: bool):
    assert same_bracket_words(dependency, mod) is same


def test_only_conflicts_with_every_loser_declared_are_expected(client: TestClient):
    items = client.get("/api/conflicts").json()["items"]
    keys = {c["key"] for c in items}
    assert keys == EXPECTED | {"b_partly", "b_unrelated", "b_similar_name", "b_bracket_name", "b_vanilla", "b_reversed"}
    assert {c["key"] for c in items if c["expected"]} == EXPECTED


def test_expected_only_filter(client: TestClient):
    body = client.get("/api/conflicts", params={"expected_only": True}).json()
    assert {c["key"] for c in body["items"]} == EXPECTED
    assert body["total"] == body["unaccepted_count"] == len(EXPECTED)
    assert sum(c["count"] for c in body["category_counts"]) == len(EXPECTED)


def test_bulk_accept_and_undo_touch_only_expected_conflicts(client: TestClient):
    filters = {"expected_only": True}
    body = client.post("/api/conflicts/accept", json={"accept_filtered": True, "filters": filters}).json()
    assert body["accepted_added"] == len(EXPECTED)
    items = client.get("/api/conflicts", params={"include_accepted": True}).json()["items"]
    assert {c["key"] for c in items if c["accepted"]} == EXPECTED

    other = next(c["conflict_id"] for c in items if c["key"] == "b_unrelated")
    client.post("/api/conflicts/accept", json={"conflict_ids": [other]})
    body = client.post("/api/conflicts/unaccept", json={"unaccept_filtered": True, "filters": filters}).json()
    assert (body["unaccepted_removed"], body["total_accepted"]) == (len(EXPECTED), 1)


def test_conflicts_router_ignores_truncated_entries_in_losers_and_expected():
    from stellaris_codex.api.routers.conflicts import _is_expected, _winner_and_loser_tokens
    from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry

    c = ConflictRecord(
        conflict_id="c_trunc",
        tier="object",
        scope="mod_conflict",
        rule="FIOS_TRUNCATE",
        category="common/solar_system_initializers",
        key="sys_x",
        resolution_reason="FIOS_TRUNCATE",
        identical=False,
        winner_layer=1,
        losing_layers=(2,),
        timeline=[
            ProvenanceEntry(
                layer_index=1,
                mod_name="Winner",
                registry_id="mod/win.mod",
                relpath="common/solar_system_initializers/00_w.txt",
                start_line=1,
                end_line=1,
                status="winner",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Loser",
                registry_id="mod/lose.mod",
                relpath="common/solar_system_initializers/01_l.txt",
                start_line=1,
                end_line=1,
                status="overridden",
            ),
            ProvenanceEntry(
                layer_index=3,
                mod_name="Truncated",
                registry_id="mod/trunc.mod",
                relpath="common/solar_system_initializers/02_t.txt",
                start_line=2,
                end_line=2,
                status="truncated",
            ),
        ],
    )
    _, winner_tokens, loser_tokens = _winner_and_loser_tokens(
        c,
        {1: "mod/win.mod", 2: "mod/lose.mod", 3: "mod/trunc.mod"},
        {1: "Winner", 2: "Loser", 3: "Truncated"},
    )
    assert "mod/win.mod" in winner_tokens
    assert "mod/lose.mod" in loser_tokens
    assert "mod/trunc.mod" not in loser_tokens
    # Winner declares dependency only on layer 2 (not truncated layer 3) -> still expected
    assert _is_expected(c, {1: {2}}) is True


def test_entry_by_layer_prefers_winner_then_non_truncated():
    from stellaris_codex.api.routers.conflicts import _entry_by_layer
    from stellaris_codex.model.types import ConflictRecord, ProvenanceEntry

    c = ConflictRecord(
        conflict_id="c_same_layer",
        tier="object",
        scope="mod_conflict",
        rule="FIOS_TRUNCATE",
        category="common/solar_system_initializers",
        key="sys_dup",
        resolution_reason="FIOS_TRUNCATE",
        identical=False,
        winner_layer=1,
        losing_layers=(2,),
        timeline=[
            ProvenanceEntry(
                layer_index=1,
                mod_name="Winner",
                registry_id="mod/win.mod",
                relpath="common/solar_system_initializers/00_w.txt",
                start_line=1,
                end_line=1,
                status="winner",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Loser",
                registry_id="mod/lose.mod",
                relpath="common/solar_system_initializers/01_truncated.txt",
                start_line=5,
                end_line=8,
                status="truncated",
            ),
            ProvenanceEntry(
                layer_index=2,
                mod_name="Loser",
                registry_id="mod/lose.mod",
                relpath="common/solar_system_initializers/02_loaded.txt",
                start_line=1,
                end_line=4,
                status="overridden",
            ),
        ],
    )
    by_layer = _entry_by_layer(c)
    assert by_layer[1].status == "winner"
    assert by_layer[2].status == "overridden"
    assert by_layer[2].relpath == "common/solar_system_initializers/02_loaded.txt"
