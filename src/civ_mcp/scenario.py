"""Allowlisted unit-panel commands. Never forward a caller's script name."""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class ScenarioCommand:
    scenario: str
    event: str
    targeted: bool = False
    activation: str | None = None


COMMANDS = MappingProxyType({
    "study": ScenarioCommand("BLACKDEATH", "Study", activation="STUDY"),
    "minister": ScenarioCommand("BLACKDEATH", "Minister", activation="MINISTER"),
    "pacify": ScenarioCommand("BLACKDEATH", "Pacify", activation="PACIFY"),
    "purge": ScenarioCommand("BLACKDEATH", "Purge", activation="PURGE"),
    "holy_fervor": ScenarioCommand("BLACKDEATH", "HolyFervor", activation="HOLY_FERVOR"),
    "visit_tavern": ScenarioCommand("PIRATES", "VisitTavern", activation="VISIT_TAVERN"),
    "careening": ScenarioCommand("PIRATES", "Careening", activation="CAREENING"),
    "capture_boat": ScenarioCommand("PIRATES", "CaptureBoat", True, "CAPTURED"),
    "shore_party": ScenarioCommand("PIRATES", "ShoreParty", True, "DISEMBARK"),
    "shore_party_embark": ScenarioCommand("PIRATES", "ShorePartyEmbark", True),
    "bury_treasure": ScenarioCommand("PIRATES", "BuryTreasure"),
    "dread_pirate_active": ScenarioCommand("PIRATES", "DreadPirateActive", True, "WALK_THE_PLANK"),
    "privateer_active": ScenarioCommand("PIRATES", "PrivateerActive", True, "BRING_HER_HOME"),
    "swashbuckler_active": ScenarioCommand("PIRATES", "SwashbucklerActive", activation="TACK_INTO_WIND"),
    "hoarder_active": ScenarioCommand("PIRATES", "HoarderActive", True, "CHAIN_SHOT"),
    "unit_shield": ScenarioCommand("CIV_ROYALE", "UnitShield"),
    "place_trap": ScenarioCommand("CIV_ROYALE", "PlaceTrap"),
    "unit_cloak": ScenarioCommand("CIV_ROYALE", "UnitCloak"),
    "unit_rad_spread": ScenarioCommand("CIV_ROYALE", "UnitRadSpread"),
})
