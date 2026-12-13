"""Stellaris Wiki folder precedence rules with longest-prefix matching and version awareness."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass


@dataclass(frozen=True)
class RuleSpec:
    rule: str
    notes: str = ""


_LIOS_COMMON_FOLDERS: tuple[str, ...] = (
    "common/achievements",
    "common/action_slots",
    "common/agendas",
    "common/ai_budget",
    "common/alert_icons",
    "common/ambient_objects",
    "common/anomalies",
    "common/archaeological_site_types",
    "common/armies",
    "common/artifact_actions",
    "common/ascension_perks",
    "common/asteroid_belts",
    "common/astral_rifts",
    "common/attitudes",
    "common/autonomous_states",
    "common/bombardment_stances",
    "common/buildable_pops",
    "common/buildings",
    "common/button_effects",
    "common/bypass",
    "common/casus_belli",
    "common/colony_automation",
    "common/colony_automation_categories",
    "common/colony_automation_exceptions",
    "common/colony_types",
    "common/colors",
    "common/component_slot_templates",
    "common/component_tags",
    "common/country_customization",
    "common/country_limits",
    "common/country_limits/ship_of_size_limits",
    "common/country_types",
    "common/councilor_types",
    "common/crisis_types",
    "common/decisions",
    "common/defines",
    "common/deposits",
    "common/diplomatic_actions",
    "common/districts",
    "common/economic_categories",
    "common/economic_plans",
    "common/edicts",
    "common/empire_specs",
    "common/endgame_crisis",
    "common/espionage_operation_types",
    "common/espionage_roles",
    "common/ethics",
    "common/event_targets",
    "common/fallen_empires",
    "common/federation_law_categories",
    "common/federation_laws",
    "common/federation_perks",
    "common/federation_types",
    "common/first_contact",
    "common/fleet_names",
    "common/galactic_focuses",
    "common/game_concepts",
    "common/game_rules",
    "common/global_event_targets",
    "common/governments",
    "common/governments/civics",
    "common/governments/councilors",
    "common/graphical_culture",
    "common/holdings",
    "common/inline_scripts",
    "common/intel_categories",
    "common/leader_classes",
    "common/leader_tiers",
    "common/mandates",
    "common/map_modes",
    "common/megastructures",
    "common/menace_perks",
    "common/message_types",
    "common/micro_actions",
    "common/modifier_categories",
    "common/notification_modifiers",
    "common/observation_station_missions",
    "common/opinion_modifiers",
    "common/orbital_bombardment",
    "common/paragon_leaders",
    "common/patrons",
    "common/personalities",
    "common/planet_classes",
    "common/planet_modifiers",
    "common/policies",
    "common/pop_categories",
    "common/pop_faction_types",
    "common/pop_jobs",
    "common/pre_communications_modifiers",
    "common/precursor_civilizations",
    "common/random_names",
    "common/religions",
    "common/relics",
    "common/resolution_categories",
    "common/resolutions",
    "common/script_values",
    "common/scripted_effects",
    "common/scripted_lists",
    "common/scripted_modifiers",
    "common/scripted_triggers",
    "common/section_templates",
    "common/sector_focuses",
    "common/sector_types",
    "common/ship_classes",
    "common/ship_sizes",
    "common/situations",
    "common/solar_system_types",
    "common/spaceport_modules",
    "common/special_resources",
    "common/species_archetypes",
    "common/species_classes",
    "common/species_names",
    "common/species_rights",
    "common/spy_networks",
    "common/star_classes",
    "common/starbase_buildings",
    "common/starbase_levels",
    "common/starbase_modules",
    "common/starbase_types",
    "common/static_modifiers",
    "common/subjects",
    "common/system_types",
    "common/technology_categories",
    "common/technology_tiers",
    "common/trade_conversions",
    "common/tradition_categories",
    "common/traditions",
    "common/triggered_modifiers",
    "common/tutorial_lessons",
    "common/war_demand_types",
    "common/war_goals",
    "common/zone_slots",
    "common/zones",
    "missions",
    "situation_log/categories",
    "interface",
    "fonts",
)

_FIOS_FOLDERS: tuple[str, ...] = (
    "events",
    "common/component_sets",
    "common/component_templates",
    "common/event_chains",
    "common/global_ship_designs",
    "common/governments/authorities",
    "common/scripted_loc",
    "common/scripted_variables",
    "common/ship_behaviors",
    "common/solar_system_initializers",
    "common/special_projects",
    "common/start_screen_messages",
)

_MERGE_FOLDERS: tuple[str, ...] = (
    "common/on_actions",
    "common/country_limits/ownership_limits",
    "common/random_names/base",
)

_DUPL_FOLDERS: tuple[str, ...] = (
    "common/name_lists",
    "common/diplo_phrases",
    "common/strategic_resources",
    "common/terraform",
)

_FILE_ONLY_FOLDERS: tuple[str, ...] = (
    "gfx",
    "map",
    "music",
    "sound",
)

_BASE_RULES: dict[str, RuleSpec] = {}
for _p in _LIOS_COMMON_FOLDERS:
    _BASE_RULES[_p] = RuleSpec("LIOS")
_BASE_RULES["common/technology"] = RuleSpec(
    "LIOS", "LIOS with partial field merge for matching technology keys."
)
for _p in _FIOS_FOLDERS:
    _BASE_RULES[_p] = RuleSpec("FIOS")
for _p in _MERGE_FOLDERS:
    _BASE_RULES[_p] = RuleSpec(
        "MERGE", "Additive merge: matching blocks combine rather than overwrite."
    )
for _p in _DUPL_FOLDERS:
    _BASE_RULES[_p] = RuleSpec(
        "DUPL", "Duplicates kept: multiple definitions coexist without overwriting."
    )
_BASE_RULES["localisation/replace"] = RuleSpec(
    "LOCA_REPLACE", "Overrides ordinary localisation using LIOS."
)
_BASE_RULES["localisation/english"] = RuleSpec(
    "LOCA_ORDINARY",
    "Ordinary localisation collisions do not follow reliable filename LIOS (smallest UTF-8 byte sequence wins).",
)
_BASE_RULES["localisation"] = RuleSpec(
    "LOCA_ORDINARY",
    "Ordinary localisation collisions do not follow reliable filename LIOS (smallest UTF-8 byte sequence wins).",
)
for _p in _FILE_ONLY_FOLDERS:
    _BASE_RULES[_p] = RuleSpec("FILE_ONLY", "Asset folder; only Tier 1 file collisions apply.")

_SORTED_PREFIXES: tuple[str, ...] = tuple(
    sorted((*_BASE_RULES.keys(), "common/traits"), key=len, reverse=True)
)


def _parse_compat_version(compat_version: str | None) -> tuple[int, int] | None:
    if not compat_version:
        return None
    cleaned = compat_version.strip().lstrip("vV")
    parts = cleaned.split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return (major, minor)
    except (ValueError, IndexError):
        return None


def lookup_folder_rule(relpath: str, compat_version: str | None = None) -> tuple[str, RuleSpec]:
    """Return `(matched_category, RuleSpec)` using longest-prefix matching."""
    norm = relpath.replace("\\", "/").strip("/").lower()

    for prefix in _SORTED_PREFIXES:
        if norm == prefix or norm.startswith(prefix + "/"):
            if prefix == "common/traits":
                ver = _parse_compat_version(compat_version)
                if ver is not None and ver >= (4, 6):
                    return prefix, RuleSpec(
                        "LIOS", "Stellaris 4.6+ uses LIOS for common/traits."
                    )
                return prefix, RuleSpec(
                    "FIOS", "Pre-4.6 Stellaris uses FIOS for common/traits."
                )
            return prefix, _BASE_RULES[prefix]

    folder = posixpath.dirname(norm) or norm
    if norm.startswith("common/"):
        return folder, RuleSpec(
            "UNKNOWN_DEFAULT",
            "Undocumented common/* folder; engine precedence is unverified.",
        )

    return folder, RuleSpec("FILE_ONLY", "Non-object asset or unmapped top-level folder.")
