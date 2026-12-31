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
    "common/agreement_deals",
    "common/agreement_presets",
    "common/agreement_resources",
    "common/agreement_term_values",
    "common/agreement_terms",
    "common/ai_budget",
    "common/ai_espionage",
    "common/alert_icons",
    "common/anomalies",
    "common/archaeological_site_types",
    "common/armies",
    "common/artifact_actions",
    "common/ascension_perk_categories",
    "common/ascension_perks",
    "common/asteroid_belts",
    "common/astral_actions",
    "common/astral_rifts",
    "common/attitudes",
    "common/autonomous_states",
    "common/bombardment_stances",
    "common/buildable_pops",
    "common/buildings",
    "common/button_effects",
    "common/bypass",
    "common/casus_belli",
    "common/cloaking_strength_levels",
    "common/colony_automation",
    "common/colony_automation_categories",
    "common/colony_automation_exceptions",
    "common/colony_types",
    "common/component_slot_templates",
    "common/component_tags",
    "common/council_agendas",
    "common/council_positions",
    "common/country_container",
    "common/country_customization",
    "common/country_focus",
    "common/country_limits",
    "common/country_limits/ship_of_size_limits",
    "common/country_types",
    "common/councilor_types",
    "common/crisis_levels",
    "common/crisis_objectives",
    "common/crisis_paths",
    "common/crisis_types",
    "common/decisions",
    "common/defines",
    "common/deposit_categories",
    "common/deposits",
    "common/diplomacy_economy",
    "common/diplomatic_actions",
    "common/districts",
    "common/dust_clouds",
    "common/dynamic_text",
    "common/economic_categories",
    "common/economic_plans",
    "common/edicts",
    "common/empire_specs",
    "common/endgame_crisis",
    "common/espionage_assets",
    "common/espionage_operation_categories",
    "common/espionage_operation_types",
    "common/espionage_roles",
    "common/ethic_categories",
    "common/ethics",
    "common/event_chains",  # Probed 4.6.2 (9281): "already exists, using the one at ... zz_" -> LIOS; not version-gated
    "common/event_targets",
    "common/fallen_empires",
    "common/federation_law_categories",
    "common/federation_laws",
    "common/federation_perks",
    "common/federation_types",
    "common/first_contact",
    "common/fleet_names",
    "common/frontend_backgrounds",
    "common/galactic_community_actions",
    "common/galactic_focuses",
    "common/game_concept_categories",
    "common/game_concepts",
    "common/game_rules",
    "common/gamesetup_settings",
    "common/global_event_targets",
    "common/governments",
    "common/governments/civics",
    "common/governments/councilors",
    "common/greeting_overlay_sounds",
    "common/holdings",
    "common/intel_categories",
    "common/intel_levels",
    "common/job_tags",
    "common/lawsuits",
    "common/leader_classes",
    "common/leader_tiers",
    "common/mandates",
    "common/map_modes",
    "common/megastructure_overclock_types",
    "common/megastructures",
    "common/menace_perks",
    "common/message_types",
    "common/micro_actions",
    "common/missions",
    "common/modifier_categories",
    "common/mutations",
    "common/named_colors",
    "common/notification_modifiers",
    "common/orbital_bombardment",
    "common/paragon_leaders",
    "common/patrons",
    "common/personalities",
    "common/planet_modifiers",
    "common/policies",
    "common/policy_categories",
    "common/pop_categories",
    "common/pop_faction_types",
    "common/pop_jobs",
    "common/portrait_categories",
    "common/portrait_sets",
    "common/pre_communications_modifiers",
    "common/precursor_civilizations",
    "common/prescripted_flags",
    "common/religions",
    "common/relics",
    "common/resolution_categories",
    "common/resolution_groups",
    "common/resolutions",
    "common/resource_converters",
    "common/resource_regions",
    "common/script_values",
    "common/scripted_actions",
    "common/scripted_effects",
    "common/scripted_lists",
    "common/scripted_modifiers",
    "common/scripted_triggers",
    "common/sector_focuses",
    "common/sector_types",
    "common/ship_categories",
    "common/ship_classes",
    "common/ship_sets",
    "common/ship_sizes",
    "common/situation_log",
    "common/situation_log/categories",
    "common/situations",
    "common/solar_system_types",
    "common/spaceport_modules",
    "common/special_resources",
    "common/specialist_subject_perks",
    "common/specialist_subject_types",
    "common/species_archetypes",
    "common/species_classes",
    "common/species_rights",
    "common/specimens",
    "common/spy_networks",
    "common/star_classes",
    "common/starbase_buildings",
    "common/starbase_levels",
    "common/starbase_modules",
    "common/starbase_types",
    "common/static_modifiers",
    "common/storm_types",
    "common/subjects",
    "common/system_tooltips",
    "common/system_types",
    "common/target_types",
    "common/technology/category",
    "common/technology/tier",
    "common/technology_ages",
    "common/technology_categories",
    "common/technology_tiers",
    "common/timeline_events",
    "common/tradable_actions",
    "common/trade_conversions",
    "common/tradition_categories",
    "common/traditions",
    "common/trait_tags",
    "common/triggered_modifiers",
    "common/tutorial_lessons",
    "common/war_demand_types",
    "common/war_goals",
    "common/zone_slots",
    "common/zones",
    "missions",
    "situation_log/categories",
    "interface/resource_groups",
    "interface",
    "fonts",
)

FIRST_WINS_RULES: frozenset[str] = frozenset({"FIOS", "FIOS_TRUNCATE"})
TRUNCATION_FOLDERS: frozenset[str] = frozenset({"common/solar_system_initializers"})

TRUNCATION_ADVICE = (
    "The game stops reading a file at the first system that an earlier file already defines, "
    "so a new file here can remove other systems. To restore lost systems without changing any "
    "winner, copy them into a file whose name sorts last "
    "(e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, "
    "use full-file overrides under the original paths: put the version you want in the "
    "earliest file that defines the system, and remove that system from every later file."
)


def is_truncation_folder(category_or_path: str) -> bool:
    """Return True if the category or relative path is inside a truncation folder."""
    norm = category_or_path.replace("\\", "/").strip("/").lower()
    return any(norm == folder or norm.startswith(f"{folder}/") for folder in TRUNCATION_FOLDERS)


_FIOS_FOLDERS: tuple[str, ...] = (
    "events",
    "common/component_sets",
    "common/component_templates",
    "common/global_ship_designs",
    "common/scripted_loc",  # Probed 4.6.2 (9281): only the 00_ copy was validated -> FIOS confirmed
    "common/scripted_variables",
    "common/ship_behaviors",
    "common/special_projects",
)

_MERGE_FOLDERS: tuple[str, ...] = (
    "common/on_actions",
    "common/country_limits/ownership_limits",
    "common/random_names/base",
)

_DUPL_FOLDERS: tuple[str, ...] = (
    "common/name_lists",
    "common/diplo_phrases",
    "common/inline_scripts",
    "common/strategic_resources",
    "common/terraform",
    "common/start_screen_messages",  # Probed 4.6.2 (9281): both `part` blocks load, no identity -> DUPL; not version-gated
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
# Probed 4.6.2 (9281): the last file wins per field, omitted fields survive, and
# advanced_authority_swap blocks from every file are kept. Swaps do not stack: the
# first one whose trigger passes applies, so a later file cannot change an earlier swap.
_BASE_RULES["common/governments/authorities"] = RuleSpec(
    "LIOS", "LIOS with partial field merge for matching authority keys."
)
_BASE_RULES["prescripted_countries"] = RuleSpec("LIOS", "Prescripted empires")
for _p in _FIOS_FOLDERS:
    _BASE_RULES[_p] = RuleSpec("FIOS")
_BASE_RULES["common/solar_system_initializers"] = RuleSpec(
    "FIOS_TRUNCATE",
    "FIOS with file truncation: hitting a duplicate initializer stops reading the rest of the file. "
    "Truncation on identical copies and intra-file duplicates are not yet live-probed.",
)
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
_BASE_RULES["localisation/english/replace"] = RuleSpec(
    "LOCA_REPLACE", "Overrides ordinary localisation using LIOS."
)
_BASE_RULES["localisation/english"] = RuleSpec(
    "LOCA_ORDINARY",
    "Ordinary localisation collisions do not follow reliable filename LIOS (smallest UTF-8 byte sequence wins).",
)
for _p in _FILE_ONLY_FOLDERS:
    _BASE_RULES[_p] = RuleSpec("FILE_ONLY", "Asset folder; only Tier 1 file collisions apply.")

# Wiki-aligned overrides & DUPL/LIOS, DUPL/FIOS, MERGE/DUPL annotations
for _p in (
    "common/graphical_culture",
    "common/observation_station_missions",
    "common/opinion_modifiers",
    "common/planet_classes",
):
    _BASE_RULES[_p] = RuleSpec("LIOS", "DUPL/LIOS: duplicate keys resolve by LIOS.")
for _p in (
    "common/ambient_objects",
    "common/random_names",
    "common/section_templates",
):
    _BASE_RULES[_p] = RuleSpec("FIOS", "DUPL/FIOS: duplicate keys resolve by FIOS.")
_BASE_RULES["common/species_names"] = RuleSpec(
    "DUPL", "MERGE/DUPL: multiple definitions coexist without overwriting."
)
_BASE_RULES["common/colors"] = RuleSpec(
    "FILE_ONLY", "NO in Stellaris Wiki: only Tier 1 file collisions apply."
)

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
                if ver is None:
                    return prefix, RuleSpec(
                        "LIOS", "Game version unknown: assuming the Stellaris 4.6+ rule (LIOS)."
                    )
                if ver >= (4, 6):
                    return prefix, RuleSpec(
                        "LIOS", "Stellaris 4.6+ uses LIOS for common/traits."
                    )
                return prefix, RuleSpec(
                    "FIOS", "Pre-4.6 Stellaris uses FIOS for common/traits."
                )
            return prefix, _BASE_RULES[prefix]

    if norm.startswith("localisation/") and norm.endswith(".yml") and "_l_english" in posixpath.basename(norm):
        return "localisation/english", _BASE_RULES["localisation/english"]

    folder = posixpath.dirname(norm) or norm
    if norm.startswith("common/"):
        return folder, RuleSpec(
            "UNKNOWN_DEFAULT",
            "Undocumented common/* folder; engine precedence is unverified.",
        )

    return folder, RuleSpec("FILE_ONLY", "Non-object asset or unmapped top-level folder.")


def english_localisation_rule(relpath: str) -> str | None:
    """Return `LOCA_ORDINARY` or `LOCA_REPLACE` for an English `.yml` file, else None.

    A replace file without a language in its name is English only if its header says so too:
    see `is_english_localisation_text`.
    """
    norm = relpath.replace("\\", "/").strip("/").lower()
    if not norm.endswith(".yml"):
        return None
    rule = lookup_folder_rule(norm)[1].rule
    if rule in ("LOCA_REPLACE", "LOCA_ORDINARY"):
        base = posixpath.basename(norm)
        return rule if "_l_english" in base or "_l_" not in base else None
    return None
