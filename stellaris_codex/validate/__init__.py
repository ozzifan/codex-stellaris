"""Read-only validation, disabled-mod triage, script doc checks, and What-If simulation."""

from stellaris_codex.validate.baseline import extract_error_log_path
from stellaris_codex.validate.rules import (
    AuditFinding,
    RiskTier,
    Severity,
    VersionSignal,
    analyze_version_signals,
    classify_version_detail,
    extract_game_codename,
    is_asset_path,
    is_gameplay_path,
    is_ignored_metadata_path,
    make_finding_id,
    match_dependency_name,
)
from stellaris_codex.validate.script_check import (
    KnownNames,
    LearnedVanillaContext,
    ScriptDocFinding,
    ScriptDocReport,
    analyze_playset_script_docs,
    check_mod_script_docs,
    ensure_vanilla_context,
    learn_vanilla_context,
)
from stellaris_codex.validate.script_docs import (
    ScriptDocEntry,
    ScriptDocs,
    load_script_docs,
)

__all__ = [
    "AuditFinding",
    "KnownNames",
    "LearnedVanillaContext",
    "RiskTier",
    "ScriptDocEntry",
    "ScriptDocFinding",
    "ScriptDocReport",
    "ScriptDocs",
    "Severity",
    "VersionSignal",
    "analyze_playset_script_docs",
    "analyze_version_signals",
    "check_mod_script_docs",
    "classify_version_detail",
    "ensure_vanilla_context",
    "extract_error_log_path",
    "extract_game_codename",
    "is_asset_path",
    "is_gameplay_path",
    "is_ignored_metadata_path",
    "learn_vanilla_context",
    "load_script_docs",
    "make_finding_id",
    "match_dependency_name",
]
