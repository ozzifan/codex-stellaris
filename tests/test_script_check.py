from __future__ import annotations

import ast
import json
import os
import zipfile
from pathlib import Path

import pytest

from stellaris_codex.index.cache import build_or_load_layer_manifest
from stellaris_codex.index.resolver import VfsLayerInput, resolve_world_index
from stellaris_codex.validate import (
    analyze_playset_script_docs,
    check_mod_script_docs,
    ensure_vanilla_context,
    learn_vanilla_context,
    load_script_docs,
)
from stellaris_codex.validate.script_check import (
    MAX_REPORT_FINDINGS,
    _check_mod_files,
    build_script_tree,
)
from stellaris_codex.validate.script_docs import ScriptDocEntry, ScriptDocs

_EFFECTS_LOG = """[12:00:00][effects.cpp:1]:
== EFFECT DOCUMENTATION ==

add_resource - Adds resources
Supported Scopes: country

add_modifier - Adds a modifier
Supported Scopes: all

set_country_flag - Sets a flag
Supported Scopes: country

country_event - Fires a country event
Supported Scopes: country

every_owned_planet - Iterates owned planets
Supported Scopes: country

random_list - Picks a random branch
Supported Scopes: all

custom_tooltip - Custom tooltip wrapper
Supported Scopes: all

hidden_effect - Hidden effect wrapper
Supported Scopes: all

switch - Switch effect
Supported Scopes: all
"""

_TRIGGERS_LOG = """[12:00:00][triggers.cpp:1]:
== TRIGGER DOCUMENTATION ==

has_ethic - Checks country ethic
Supported Scopes: country

has_country_flag - Checks country flag
Supported Scopes: country

is_ai - Checks if country is AI
Supported Scopes: country

any_owned_planet - Checks any owned planet
Supported Scopes: country

custom_tooltip - Custom tooltip trigger wrapper
Supported Scopes: all

hidden_trigger - Hidden trigger wrapper
Supported Scopes: all

switch - Switch trigger
Supported Scopes: all
"""

_SCOPES_LOG = """[12:00:00][scopes.cpp:1]:
== SCOPE DOCUMENTATION ==

capital_scope - Capital planet
Output Scope: planet
"""


def _write_docs(user_dir: Path, *, effects: str = _EFFECTS_LOG, triggers: str = _TRIGGERS_LOG) -> Path:
    docs_dir = user_dir / "logs" / "script_documentation"
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "effects.log").write_text(effects, encoding="utf-8")
    (docs_dir / "triggers.log").write_text(triggers, encoding="utf-8")
    (docs_dir / "scopes.log").write_text(_SCOPES_LOG, encoding="utf-8")
    return docs_dir


def _build_vanilla(game_dir: Path, *, version: str = "4.6.2") -> None:
    (game_dir / "common" / "scripted_effects").mkdir(parents=True, exist_ok=True)
    (game_dir / "common" / "scripted_triggers").mkdir(parents=True, exist_ok=True)
    (game_dir / "common" / "inline_scripts").mkdir(parents=True, exist_ok=True)
    (game_dir / "common" / "decisions").mkdir(parents=True, exist_ok=True)
    (game_dir / "events").mkdir(parents=True, exist_ok=True)

    (game_dir / "launcher-settings.json").write_text(
        json.dumps({"version": version, "rawVersion": f"v{version}", "modsCompatibilityVersion": "4.6"}),
        encoding="utf-8",
    )
    (game_dir / "common" / "scripted_effects" / "00_vanilla_fx.txt").write_text(
        "vanilla_grant_bonus = {\n\tadd_resource = { minerals = 10 }\n}\n",
        encoding="utf-8",
    )
    (game_dir / "common" / "scripted_triggers" / "00_vanilla_trig.txt").write_text(
        "vanilla_is_ready = {\n\thas_ethic = ethic_materialist\n}\n",
        encoding="utf-8",
    )
    (game_dir / "common" / "inline_scripts" / "vanilla_helper.txt").write_text(
        "add_resource = { minerals = $AMT|5$ }\n",
        encoding="utf-8",
    )
    # Learned effect block (>=8 children, >=85% effects): `on_custom_action`
    # Non-learned block (only 7 children): `too_small_block`
    # Non-learned block (<85% match): `mixed_block`
    (game_dir / "common" / "decisions" / "00_decisions.txt").write_text(
        """decision_test = {
    on_custom_action = {
        add_resource = { minerals = 1 }
        add_resource = { minerals = 2 }
        add_resource = { minerals = 3 }
        add_resource = { minerals = 4 }
        add_modifier = { modifier = test_mod }
        set_country_flag = f1
        set_country_flag = f2
        vanilla_grant_bonus = yes
        custom_plain_setting = 10
    }
    too_small_block = {
        add_resource = { minerals = 1 }
        add_resource = { minerals = 2 }
        add_resource = { minerals = 3 }
        add_resource = { minerals = 4 }
        add_resource = { minerals = 5 }
        add_resource = { minerals = 6 }
        add_resource = { minerals = 7 }
    }
    mixed_block = {
        add_resource = { minerals = 1 }
        add_resource = { minerals = 2 }
        add_resource = { minerals = 3 }
        add_resource = { minerals = 4 }
        plain_a = 1
        plain_b = 2
        plain_c = 3
        plain_d = 4
    }
    tied_dual_block = {
        custom_tooltip = "t1"
        custom_tooltip = "t2"
        custom_tooltip = "t3"
        custom_tooltip = "t4"
        switch = { trigger = is_ai }
        switch = { trigger = is_ai }
        switch = { trigger = is_ai }
        switch = { trigger = is_ai }
    }
    vanilla_seen_anywhere = 42
}
""",
        encoding="utf-8",
    )
    (game_dir / "events" / "00_vanilla_events.txt").write_text(
        """namespace = vanilla
country_event = {
    id = vanilla.1
    trigger = {
        has_ethic = ethic_materialist
        vanilla_is_ready = yes
    }
    immediate = {
        add_resource = { minerals = 5 }
        inline_script = vanilla_helper
    }
}
""",
        encoding="utf-8",
    )


def test_ast_import_isolation() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    for rel in (
        "stellaris_codex/validate/script_docs.py",
        "stellaris_codex/validate/script_check.py",
    ):
        tree = ast.parse((repo_root / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("stellaris_codex.api")
                    assert alias.name != "fastapi" and not alias.name.startswith("fastapi.")
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("stellaris_codex.api")
                assert node.module != "fastapi" and not node.module.startswith("fastapi.")


def test_build_script_tree_corpus_operators_and_recovery() -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "clausewitz" / "tricky_buildings.txt"
    text = fixture.read_text(encoding="utf-8-sig")
    nodes = build_script_tree(text)
    keys = [n.key for n in nodes if n.key is not None]
    assert len(keys) >= 2

    sample = """
    trigger = {
        count >= 2
        weight <= 0.5
        owner? = { is_ai = no }
        a != b
    }
    }
    immediate = { add_resource = { minerals = 1 } }
    """
    parsed = build_script_tree(sample)
    trig = next(n for n in parsed if n.key == "trigger")
    assert trig.kids is not None
    by_key = {k.key: k for k in trig.kids if k.key is not None}
    assert by_key["count"].op == ">=" and by_key["count"].value == "2"
    assert by_key["weight"].op == "<=" and by_key["weight"].value == "0.5"
    assert by_key["owner?"].op == "=" and by_key["owner?"].kids is not None
    assert by_key["a"].op == "!=" and by_key["a"].value == "b"
    # Recovery after stray closing brace still parses following block
    assert any(n.key == "immediate" for n in parsed)


def test_vanilla_learning_thresholds_and_self_scan_invariant(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    _build_vanilla(game_dir)
    _write_docs(user_dir)

    docs = load_script_docs(user_dir=user_dir, game_dir=game_dir)
    assert docs is not None
    ctx = learn_vanilla_context(docs, game_dir=game_dir, version="4.6.2")

    assert ctx.anchors.get("on_custom_action") == "effect"
    assert "too_small_block" not in ctx.anchors
    assert "mixed_block" not in ctx.anchors
    assert "tied_dual_block" not in ctx.anchors
    assert "custom_plain_setting" in ctx.allowed[("on_custom_action", "effect")]

    # Self-scan invariant: scanning vanilla against its own learned context has 0 certain findings
    self_findings = check_mod_script_docs(game_dir, context=ctx, docs=docs)
    assert [f for f in self_findings if not f.uncertain] == []

    # Negative control: mutating one effect in vanilla produces 1 certain unknown finding
    mutated = tmp_path / "game_mutated"
    _build_vanilla(mutated)
    ev = mutated / "events" / "00_vanilla_events.txt"
    ev.write_text(
        ev.read_text(encoding="utf-8").replace("add_resource = { minerals = 5 }", "totally_broken_fx = { a = { b = 1 } }"),
        encoding="utf-8",
    )
    neg_findings = check_mod_script_docs(mutated, context=ctx, docs=docs)
    certain = [f for f in neg_findings if not f.uncertain]
    assert len(certain) == 1
    assert certain[0].name == "totally_broken_fx"
    assert certain[0].kind == "unknown"


def test_checked_mod_own_scripted_defs_and_negative_control(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    mod_dir = tmp_path / "mod_a"
    _build_vanilla(game_dir)
    _write_docs(user_dir)

    (mod_dir / "common" / "scripted_effects").mkdir(parents=True)
    (mod_dir / "events").mkdir(parents=True)
    (mod_dir / "common" / "scripted_effects" / "my_fx.txt").write_text(
        "my_fx = {\n\tadd_resource = { minerals = 10 }\n}\n",
        encoding="utf-8",
    )
    (mod_dir / "events" / "my_events.txt").write_text(
        "country_event = {\n\tid = x.1\n\timmediate = {\n\t\tmy_fx = yes\n\t}\n}\n",
        encoding="utf-8",
    )

    findings = check_mod_script_docs(mod_dir, game_dir=game_dir, user_dir=user_dir)
    assert findings == []

    # Negative control: typo in call
    (mod_dir / "events" / "my_events.txt").write_text(
        "country_event = {\n\tid = x.1\n\timmediate = {\n\t\tmy_fx_typo = { nested = { x = 1 } }\n\t}\n}\n",
        encoding="utf-8",
    )
    findings_typo = check_mod_script_docs(mod_dir, game_dir=game_dir, user_dir=user_dir)
    assert len(findings_typo) == 1
    assert findings_typo[0].name == "my_fx_typo"
    assert findings_typo[0].kind == "unknown"


def test_dual_log_random_list_and_bidirectional_custom_tooltip(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    mod_dir = tmp_path / "mod_dual"
    _build_vanilla(game_dir)
    dual_triggers = _TRIGGERS_LOG + "\nrandom_list - Trigger random list\nSupported Scopes: all\n"
    _write_docs(user_dir, triggers=dual_triggers)

    (mod_dir / "events").mkdir(parents=True)
    (mod_dir / "events" / "dual.txt").write_text(
        """country_event = {
    id = dual.1
    trigger = {
        random_list = {
            50 = {
                has_ethic = ethic_materialist
            }
        }
        custom_tooltip = {
            text = "tip"
            bad_trig_in_tip = { a = { b = 1 } }
        }
    }
    immediate = {
        custom_tooltip = {
            text = "tip"
            bad_eff_in_tip = { a = { b = 1 } }
        }
    }
}
""",
        encoding="utf-8",
    )

    findings = check_mod_script_docs(mod_dir, game_dir=game_dir, user_dir=user_dir)
    names_kinds = {(f.name, f.kind, f.ctx) for f in findings}
    assert ("has_ethic", "wrong_kind", "effect") not in names_kinds
    assert ("bad_trig_in_tip", "unknown", "trigger") in names_kinds
    assert ("bad_eff_in_tip", "unknown", "effect") in names_kinds


def test_all_six_problem_kinds_and_cp1252(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    mod_dir = tmp_path / "mod_kinds"
    _build_vanilla(game_dir)
    _write_docs(user_dir)

    (mod_dir / "events").mkdir(parents=True)
    # File with UTF-8 BOM + unknown, wrong_kind, capitalisation, unsure, elsewhere (empty block & scalar block)
    content = """country_event = {
    id = k.1
    immediate = {
        real_unknown = { deep = { x = 1 } }
        has_ethic = ethic_materialist
        Add_Resource = { minerals = 1 }
        vanilla_seen_anywhere = 5
        other_mod_empty = {}
        other_mod_scalar = { who = root }
    }
}
"""
    (mod_dir / "events" / "Kinds.txt").write_bytes(b"\xef\xbb\xbf" + content.encode("utf-8"))

    # cp1252-encoded comment (0x93 / 0x94 smart quotes) with an unknown effect
    cp1252_bytes = (
        b"# smart quote \x93hello\x94\n"
        b"country_event = {\n\tid = k.2\n\timmediate = { cp1252_unknown = { a = { b = 1 } } }\n}\n"
    )
    (mod_dir / "events" / "cp1252.txt").write_bytes(cp1252_bytes)

    findings = check_mod_script_docs(mod_dir, game_dir=game_dir, user_dir=user_dir)
    by_name = {f.name: f for f in findings}

    assert by_name["events/Kinds.txt"].kind == "bom"
    assert by_name["events/Kinds.txt"].uncertain is False
    assert by_name["events/Kinds.txt"].line == 1

    assert by_name["real_unknown"].kind == "unknown"
    assert by_name["real_unknown"].uncertain is False

    assert by_name["has_ethic"].kind == "wrong_kind"
    assert by_name["has_ethic"].uncertain is False

    assert by_name["Add_Resource"].kind == "capitalisation"
    assert by_name["Add_Resource"].uncertain is True

    assert by_name["vanilla_seen_anywhere"].kind == "unsure"
    assert by_name["vanilla_seen_anywhere"].uncertain is True

    assert by_name["other_mod_empty"].kind == "elsewhere"
    assert by_name["other_mod_empty"].uncertain is True

    assert by_name["other_mod_scalar"].kind == "elsewhere"
    assert by_name["other_mod_scalar"].uncertain is True

    assert by_name["cp1252_unknown"].kind == "unknown"
    assert by_name["cp1252_unknown"].uncertain is False


def test_inline_script_expansion_default_param_cycle_and_per_file_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    mod_dir = tmp_path / "mod_inline"
    _build_vanilla(game_dir)
    _write_docs(user_dir)

    (mod_dir / "common" / "inline_scripts").mkdir(parents=True)
    (mod_dir / "events").mkdir(parents=True)

    # Parameterized inline script with $EFF|fallback_broken$
    (mod_dir / "common" / "inline_scripts" / "my_helper.txt").write_text(
        "$EFF|default_broken_fx$ = { nested = { x = 1 } }\n",
        encoding="utf-8",
    )
    # Self-recursive inline script (cycle guard)
    (mod_dir / "common" / "inline_scripts" / "cycle_a.txt").write_text(
        "inline_script = cycle_a\n",
        encoding="utf-8",
    )
    (mod_dir / "events" / "inline_test.txt").write_text(
        """country_event = {
    id = inl.1
    immediate = {
        inline_script = {
            script = "common/inline_scripts/My_Helper.txt"
        }
        inline_script = cycle_a
    }
}
""",
        encoding="utf-8",
    )

    findings = check_mod_script_docs(mod_dir, game_dir=game_dir, user_dir=user_dir)
    assert len(findings) == 1
    assert findings[0].name == "default_broken_fx"
    assert findings[0].line == 4  # call-site line of inline_script

    # Per-file budget isolation: shrink MAX_EXPANDED_NODES_PER_FILE so file A exhausts it,
    # and verify file B still expands its inline script.
    import stellaris_codex.validate.script_check as sc

    monkeypatch.setattr(sc, "MAX_EXPANDED_NODES_PER_FILE", 5)
    (mod_dir / "common" / "inline_scripts" / "big.txt").write_text(
        "\n".join(f"add_resource = {{ minerals = {i} }}" for i in range(10)) + "\n",
        encoding="utf-8",
    )
    (mod_dir / "common" / "inline_scripts" / "tiny.txt").write_text(
        "tiny_broken = { a = { b = 1 } }\n",
        encoding="utf-8",
    )
    file_a = ("events/a_exhaust.txt", b"country_event = { id = a.1 immediate = { inline_script = big } }\n")
    file_b = ("events/b_ok.txt", b"country_event = { id = b.1 immediate = { inline_script = tiny } }\n")

    docs = load_script_docs(user_dir=user_dir, game_dir=game_dir)
    assert docs is not None
    ctx = learn_vanilla_context(docs, game_dir=game_dir, version="4.6.2")
    known = sc._build_known_names(docs, ctx.vanilla_scripted_effects, ctx.vanilla_scripted_triggers)
    inlines = {
        "big": (mod_dir / "common" / "inline_scripts" / "big.txt").read_text(encoding="utf-8"),
        "tiny": (mod_dir / "common" / "inline_scripts" / "tiny.txt").read_text(encoding="utf-8"),
    }
    f_list, _, _ = _check_mod_files([file_a, file_b], context=ctx, known=known, inline_scripts=inlines)
    assert any(f.file == "events/b_ok.txt" and f.name == "tiny_broken" for f in f_list)


def test_standalone_snapshot_zip_extra_mods_cache_parity_and_errors(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    _build_vanilla(game_dir)
    _write_docs(user_dir)

    # Package vanilla + script_documentation into a snapshot zip
    snap_zip = tmp_path / "4.6.2-9281.zip"
    with zipfile.ZipFile(snap_zip, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"game_version": "Corona Borealis v4.6.2 (9281)"}))
        for p in game_dir.rglob("*"):
            if p.is_file():
                zf.write(p, f"game/{p.relative_to(game_dir).as_posix()}")
        for p in (user_dir / "logs" / "script_documentation").rglob("*"):
            if p.is_file():
                zf.write(p, f"script_documentation/{p.name}")

    dep_mod = tmp_path / "dep_mod"
    (dep_mod / "common" / "scripted_effects").mkdir(parents=True)
    (dep_mod / "common" / "scripted_effects" / "dep.txt").write_text(
        "dep_effect = { add_resource = { minerals = 1 } }\n", encoding="utf-8"
    )

    mod_dir = tmp_path / "my_mod"
    (mod_dir / "events").mkdir(parents=True)
    (mod_dir / "events" / "ev.txt").write_text(
        "country_event = {\n\tid = m.1\n\timmediate = {\n\t\tvanilla_grant_bonus = yes\n\t\tdep_effect = yes\n\t}\n}\n",
        encoding="utf-8",
    )

    cache_dir = tmp_path / "brand_new_cache_dir"
    # Cold run (auto-creates cache_dir)
    cold = check_mod_script_docs(
        mod_dir,
        snapshot_zip=snap_zip,
        extra_mod_dirs=[dep_mod, tmp_path / "missing_dep_dir"],
        cache_dir=cache_dir,
    )
    assert cold == []
    assert list(cache_dir.glob("script-doc-context-*.json"))

    # Warm run from cache must produce identical findings (vanilla_grant_bonus still known!)
    warm = check_mod_script_docs(
        mod_dir,
        snapshot_zip=snap_zip,
        extra_mod_dirs=[dep_mod],
        cache_dir=cache_dir,
    )
    assert warm == cold

    # Corrupt / wrong-shape cache recovers cleanly
    for cf in cache_dir.glob("script-doc-context-*.json"):
        cf.write_text('{"version": "Corona Borealis v4.6.2 (9281)", "rules_version": 2, "anchors": []}', encoding="utf-8")
    recovered = check_mod_script_docs(
        mod_dir, snapshot_zip=snap_zip, extra_mod_dirs=[dep_mod], cache_dir=cache_dir
    )
    assert recovered == []

    # read_only=True skips cache writes
    ro_cache = tmp_path / "ro_cache"
    docs = load_script_docs(snapshot_zip=snap_zip)
    assert docs is not None
    ensure_vanilla_context(docs, snapshot_zip=snap_zip, cache_dir=ro_cache, read_only=True)
    assert not ro_cache.exists()

    # Error contracts
    with pytest.raises(FileNotFoundError):
        check_mod_script_docs(tmp_path / "nope", snapshot_zip=snap_zip)
    with pytest.raises(ValueError):
        check_mod_script_docs(mod_dir)
    with pytest.raises(ValueError):
        check_mod_script_docs(mod_dir, docs=docs)


def test_playset_scan_zip_mod_deleted_zip_stale_docs_and_500_cap(tmp_path: Path) -> None:
    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    cache_dir = tmp_path / "cache"
    _build_vanilla(game_dir)
    docs_dir = _write_docs(user_dir)

    # Make effects.log older than fake stellaris.exe so docs_stale=True
    exe_path = game_dir / "stellaris.exe"
    exe_path.write_bytes(b"MZ")
    os.utime(docs_dir / "effects.log", (1000.0, 1000.0))
    os.utime(exe_path, (2000.0, 2000.0))

    # Build a .zip mod archive with BOM + mixed-case path + 505 unknown findings
    mod_zip = tmp_path / "zip_mod.zip"
    many_bad = "\n".join(f"\tbad_fx_{i} = {{ a = {{ b = 1 }} }}" for i in range(505))
    ev_text = f"country_event = {{\n\tid = z.1\n\timmediate = {{\n{many_bad}\n\t}}\n}}\n"
    with zipfile.ZipFile(mod_zip, "w") as zf:
        zf.writestr("events/MixedCase.txt", b"\xef\xbb\xbf" + ev_text.encode("utf-8"))

    v_manifest, _ = build_or_load_layer_manifest(cache_dir, "vanilla", game_dir, None)
    m_manifest, _ = build_or_load_layer_manifest(cache_dir, "mod/zip_mod.mod", None, mod_zip)
    world_index = resolve_world_index(
        [
            VfsLayerInput(0, "vanilla", "Vanilla", game_dir, None, (), v_manifest),
            VfsLayerInput(1, "mod/zip_mod.mod", "Zip Mod", None, mod_zip, (), m_manifest),
        ]
    )

    report = analyze_playset_script_docs(
        world_index,
        playset_slug="test",
        game_dir=game_dir,
        user_dir=user_dir,
        cache_dir=cache_dir,
        read_only=False,
        display_game_version="4.6",
        installed_game_version=None,
    )
    assert report.scanned is True
    assert report.docs_stale is True
    assert report.vanilla_available is True
    assert report.total_findings == 506  # 1 BOM + 505 unknown
    assert report.truncated is True
    assert len(report.findings) == MAX_REPORT_FINDINGS
    assert report.summary["total"] == 506
    assert report.summary["bom"] == 1
    assert report.summary["unknown"] == 505
    assert report.findings[0].file == "events/MixedCase.txt"

    # Delete the zip after indexing -> scan still succeeds with skipped_file_count == 1
    mod_zip.unlink()
    report_missing = analyze_playset_script_docs(
        world_index,
        playset_slug="test",
        game_dir=game_dir,
        user_dir=user_dir,
        cache_dir=cache_dir,
        read_only=False,
        display_game_version="4.6",
        installed_game_version="v4.6.2",
    )
    assert report_missing.scanned is True
    assert report_missing.skipped_file_count == 1


def test_cached_context_is_relearned_when_docs_change(tmp_path: Path) -> None:
    """A context learned from stale docs must not be reused after the docs are regenerated."""
    import dataclasses

    game_dir = tmp_path / "game"
    user_dir = tmp_path / "user"
    _build_vanilla(game_dir)
    _write_docs(user_dir)
    cache_dir = tmp_path / "cache"

    new_docs = load_script_docs(user_dir)
    assert new_docs is not None
    # Old docs: the same logs, but from before `add_resource` was documented.
    old_effects = {k: v for k, v in new_docs.effects.items() if k != "add_resource"}
    old_docs = dataclasses.replace(new_docs, effects=old_effects)

    stale_ctx = ensure_vanilla_context(old_docs, game_dir=game_dir, cache_dir=cache_dir)
    fresh_ctx = learn_vanilla_context(new_docs, game_dir=game_dir)
    assert stale_ctx != fresh_ctx  # the docs really do change what is learned

    # Same game version, regenerated docs: the stale cache must be ignored.
    after_regen = ensure_vanilla_context(new_docs, game_dir=game_dir, cache_dir=cache_dir)
    assert after_regen == fresh_ctx

    # And the cache now holds the fresh context, reused on the next run.
    assert ensure_vanilla_context(new_docs, game_dir=game_dir, cache_dir=cache_dir) == fresh_ctx
    assert len(list(cache_dir.glob("script-doc-context-*.json"))) == 1


def test_report_cap_keeps_findings_shown_by_default() -> None:
    """Hidden-by-default uncertain findings must not crowd `elsewhere` out of a capped report."""
    from stellaris_codex.validate.script_check import ScriptDocFinding, _cap_findings, _sort_findings

    def make(kind: str, n: int, uncertain: bool) -> list[ScriptDocFinding]:
        return [
            ScriptDocFinding(
                file=f"events/{kind}.txt", line=i + 1, name=f"{kind}_{i}", kind=kind,  # type: ignore[arg-type]
                ctx="effect", uncertain=uncertain, mod_name="Mod",
            )
            for i in range(n)
        ]

    findings = _sort_findings(
        make("unknown", 300, False) + make("unsure", 250, True) + make("elsewhere", 40, True)
    )
    capped = _cap_findings(findings, 500)
    assert len(capped) == 500
    kinds = [f.kind for f in capped]
    assert kinds.count("unknown") == 300
    assert kinds.count("elsewhere") == 40
    assert kinds.count("unsure") == 160
    assert capped == _sort_findings(capped)  # still in report order

    # Under the cap nothing changes
    small = _sort_findings(make("unsure", 3, True) + make("elsewhere", 2, True))
    assert _cap_findings(small, 500) == small


def test_policy_option_holds_settings_but_event_option_holds_effects(tmp_path: Path):
    def entries(*names):
        return {n: ScriptDocEntry(name=n, text=n) for n in names}

    docs = ScriptDocs(
        effects=entries("add_energy"),
        triggers=entries("in_breach_of", "is_at_war"),
        scopes=frozenset(),
        source_label="test",
        effects_mtime=None,
        game_binary_mtime=None,
        is_stale=False,
    )
    game, mod = tmp_path / "game", tmp_path / "mod"
    policy = "p = { option = { name = a in_breach_of = { { key = r } } %s } }\n"
    for root, extra in ((game, ""), (mod, "potential = { bogus_trigger > 5 }")):
        (root / "common/policies").mkdir(parents=True)
        (root / "common/policies/p.txt").write_text(policy % extra, encoding="utf-8")
    (mod / "events").mkdir()
    (mod / "events/e.txt").write_text(
        "country_event = { id = t.1 option = { is_at_war = yes } }\n", encoding="utf-8"
    )
    found = {(f.file, f.name, f.kind) for f in check_mod_script_docs(mod, docs=docs, game_dir=game)}
    assert found == {
        ("common/policies/p.txt", "bogus_trigger", "unknown"),
        ("events/e.txt", "is_at_war", "wrong_kind"),
    }


def test_count_trigger_settings_are_not_reported(tmp_path: Path) -> None:
    game, user, mod = tmp_path / "game", tmp_path / "user", tmp_path / "mod"
    _build_vanilla(game)
    vanilla = game / "common" / "scripted_triggers" / "01_vanilla_count.txt"
    vanilla.write_text(
        "vanilla_counts = {\n"
        "\tcalc_true_if = { amount = 1 is_ai = yes }\n"
        "\tcount_starbase_modules = { type = shipyard count > 0 }\n"
        "}\n"
        "vanilla_other = { some_block = { include_being_constructed = yes } }\n",
        encoding="utf-8",
    )
    triggers = _TRIGGERS_LOG + (
        "\ncount_starbase_modules - Checks the number of starbase modules\nSupported Scopes: country\n"
        "\ncalc_true_if - True if enough triggers are true\nSupported Scopes: all\n"
    )
    docs = load_script_docs(_write_docs(user, triggers=triggers).parent.parent)
    context = learn_vanilla_context(docs, game_dir=game)
    path = mod / "common" / "scripted_triggers" / "mod_triggers.txt"
    path.parent.mkdir(parents=True)
    path.write_text(
        "mod_counts = {\n"
        "\tcalc_true_if = { amount = 2 is_ai = yes no_such_trigger = 1 }\n"
        "\tcount_starbase_modules = {\n"
        "\t\ttype = shipyard\n"
        "\t\tinclude_being_constructed = yes\n"
        "\t\tcount > 1\n"
        "\t\tlimit = { no_such_trigger_either = 1 }\n"
        "\t}\n"
        "}\n",
        encoding="utf-8",
    )
    findings = check_mod_script_docs(mod, docs=docs, context=context)
    assert [f.name for f in findings] == ["no_such_trigger", "no_such_trigger_either"]
