"""Optional game modes share one action lifecycle, with effect-specific witnesses."""
from civ_mcp.lua import (
    anansi, arthur, beowulf, cultist, hercules, hero_maui, himiko, hippolyta,
    oya_storm, sinbad, soothsayer, zombie_levy,
)
from civ_mcp.lua.mode_common import Request as Request

HANDLERS = {
    "resource_inspire": (anansi, "HERO"),
    "transform_unit": (arthur, "TRANSFORM"),
    "beowulf_challenge": (beowulf, "BEOWULF"),
    "complete_district": (hercules, "HERCULES"),
    "destroy_development": (hercules, "HERCULES"),
    "restore_unit_moves": (hippolyta, "RESTORE_UNIT_MOVES"),
    "create_random_resource": (hero_maui, "MAUI"),
    "oya_storm": (oya_storm, "OYA_STORM"),
    "naval_gold_raid": (sinbad, "NAVAL_GOLD_RAID"),
    "grant_envoy": (himiko, "HIMIKO"),
    "force_levy_military": (himiko, "HIMIKO"),
    "recruit_followers": (cultist, "RECRUIT_FOLLOWERS"),
    "cause_disaster": (soothsayer, "CAUSE_DISASTER"),
    "soothsayer_sacrifice": (soothsayer, "SOOTHSAYER_SACRIFICE"),
    "release_levy": (zombie_levy, "ZOMBIE_RELEASE"),
}
