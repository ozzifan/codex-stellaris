"""Read-only validation, disabled-mod triage, and What-If simulation."""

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

__all__ = [
    "AuditFinding",
    "RiskTier",
    "Severity",
    "VersionSignal",
    "analyze_version_signals",
    "classify_version_detail",
    "extract_game_codename",
    "is_asset_path",
    "is_gameplay_path",
    "is_ignored_metadata_path",
    "make_finding_id",
    "match_dependency_name",
]
