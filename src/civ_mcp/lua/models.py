from __future__ import annotations

import ast
from dataclasses import dataclass, field, make_dataclass

_FACTORIES = {"[]": list, "{}": dict, "set()": set}


def _dto(name: str, spec: str, *, methods: dict | None = None):
    fields = []
    for raw in spec.split(";"):
        item = raw.strip()
        if not item:
            continue
        fname, rest = (p.strip() for p in item.split(":", 1))
        if "=" in rest:
            typ, default_s = (p.strip() for p in rest.split("=", 1))
            fdef = field(default_factory=_FACTORIES[default_s]) if default_s in _FACTORIES else field(default=ast.literal_eval(default_s))
            fields.append((fname, typ, fdef))
        else:
            fields.append((fname, rest))
    return make_dataclass(name, fields, namespace=methods, module=__name__)


def _score_category_total(self) -> int | None:
    return None if self.score_categories is None else sum(c.score for c in self.score_categories)


def _choice_keys(self) -> list[str]:
    return [c.key for c in self.choices]


def _writer_remaining(self) -> int | None:
    return len(self.writer_preview) if self.writer_preview else None


def _writer_next_work(self) -> str | None:
    return self.writer_preview[0] if self.writer_remaining == 1 else None


def _writer_next_candidate(self) -> str | None:
    return self.writer_preview[0] if self.writer_preview and len(self.writer_preview) > 1 else None


def _no_current_match(self) -> bool | None:
    return self.matched == 0 if self.scan_complete else None


ScoreEntry = _dto('ScoreEntry', 'player_id: int; civ_name: str; score: int')
ScoreCategory = _dto('ScoreCategory', 'category_type: str; name: str; multiplier: int; score: int')
ReligionInfo = _dto('ReligionInfo', 'player_id: int; civ_name: str; religion_name: str')
GameOverview = _dto('GameOverview', (
    'turn: int; player_id: int; civ_name: str; leader_name: str; gold: float; gold_per_turn: float; science_yield: float; '
    'culture_yield: float; faith: float; current_research: str; current_civic: str; num_cities: int; num_units: int; score: int = 0; '
    'diplomatic_favor: int = 0; favor_per_turn: int = 0; explored_land: int = 0; total_land: int = 0; '
    'rankings: list[ScoreEntry] | None = None; religions_founded: int | None = None; religions_max: int | None = None; our_religion: str | None = None; '
    "founded_religions: list[ReligionInfo] | None = None; total_population: int = 0; era_name: str = ''; era_score: int = 0; "
    "era_dark_threshold: int = 0; era_golden_threshold: int = 0; max_turns: int = 0; difficulty: str = ''; gold_income: float = 0.0; "
    "total_maintenance: float = 0.0; unit_maintenance: float | None = None; unit_breakdown: dict[str, int] | None = None; game_speed: str = ''; "
    "game_speed_name: str = ''; speed_cost_multiplier: int = 100; enabled_victories: set[str] = set(); "
    'score_categories: list[ScoreCategory] | None = None; civilization_type: str | None = None; leader_type: str | None = None; '
    'current_age: str | None = None; spy_capacity: int | None = None; gold_installments: list[dict] | None = None'
), methods={"score_category_total": property(_score_category_total)})
UnitInfo = _dto('UnitInfo', (
    'unit_id: int; unit_index: int; name: str; unit_type: str; x: int; y: int; moves_remaining: float; max_moves: float; health: int; '
    'max_health: int; combat_strength: int | None = 0; ranged_strength: int | None = 0; build_charges: int = 0; targets: list[str] = []; '
    "needs_promotion: bool | None = None; can_upgrade: bool | None = False; upgrade_target: str = ''; upgrade_cost: int = 0; "
    "valid_improvements: list[str] = []; religion: str = ''; ready_to_move: bool | None = None; action_charges: int | None = None; game_over: bool = False; upgrade_resource: dict | None = None; "
    "religious_heal_charges: int | None = None; base_anti_air_strength: int | None = None; spread_charges: int | None = None; native_can_spread: bool | None = None; priority_targets: list[dict] | None = None; air_status: dict | None = None; siege: dict | None = None; upgrade_reasons: list[str] = []; "
    "park_candidates: list[dict] | None = None; can_designate_park: bool | None = None; "
    "rebase_targets: list[list[int]] = []; rebase_targets_known: bool | None = None; "
    "naval_raider_passives: dict[str, bool | None] | None = None; movement_passives: dict | None = None; embarked: bool | None = None; "
    "lifespan_remaining: int | None = None; "
    "advanced_coastal_raid_cost: int | None = None; adjacent_levied_units: int | None = None; "
    "activity: str | None = None; fortify_turns: int | None = None; attacks_remaining: int | None = None; "
    "ranged_attack: dict | None = None; base_resource_upkeep: dict | None = None; "
    "anti_air_strength: int | None = None; air_cover_listed: bool | None = None; has_see_hidden: bool | None = None; "
    "support_abilities: list[str] | None = None; support_base_sight: int | None = None; "
    "support_candidates: dict[str, list[dict] | None] | None = None; "
    "air_slots: int | None = None; carried_aircraft: list[tuple[int, int]] | None = None; "
    "air_base: str | None = None"
))
CapturedSpy = _dto('CapturedSpy', 'owner: int; holder: int; name: str; name_index: int; rank: int; local_player_id: int; game_over: bool = False')
SpyInfo = _dto('SpyInfo', (
    'unit_id: int | None; unit_index: int | None; name: str; x: int; y: int; rank: int | None; xp: int | None; moves: int | None; '
    "city_name: str; city_owner: int; available_ops: list[str]; current_mission: str = 'none'; is_escaping: bool = False; "
    "status: str = 'idle'; escape_routes: list[str] = []; return_turn: int | None = None; local_player_id: int | None = None; unknown_ops: list[str] = []; mission_targets: dict[str, list[list[int]]] = {}; mission_end_turn: int | None = None; game_over: bool = False; needs_promotion: bool | None = None"
))
CityPower = _dto('CityPower', 'free: float; temporary: float; required: float; fully_powered: bool; by_project: bool')
CityInfo = _dto('CityInfo', (
    'city_id: int; name: str; x: int; y: int; population: int; food: float; production: float; gold: float; science: float; '
    'culture: float; faith: float; housing: float; amenities: int; turns_to_grow: int; food_surplus: float = 0.0; '
    "food_stored: float = 0.0; growth_threshold: int = 0; currently_building: str = 'NONE'; production_turns_left: int = 0; "
    'defense_strength: float = 0.0; garrison_hp: int = 0; garrison_max_hp: int = 0; wall_hp: int = 0; wall_max_hp: int = 0; '
    'attack_targets: list[str] = []; attack_targets_known: bool | None = None; pillaged_districts: list[str] = []; '
    'pillaged_buildings: list[str] = []; districts: list[str] = []; loyalty: float | None = None; loyalty_max: float | None = None; '
    "loyalty_per_turn: float | None = None; turns_to_loyalty_flip: int | None = None; garrison_unit: str = ''; unimproved_resources: list[str] = []; "
    'pillaged_improvements: list[str] = []; occupied_repairs: list[str] = []; buildings: list[str] | None = None; owner_id: int | None = None; '
    'game_identity: tuple[str, int] | None = None; completed_districts: list[str] | None = None; '
    'resource_visibility_known: bool | None = None; archaeology_sites: list[str] = []; religion_majority_id: int | None = None; '
    'religion_majority_name: str | None = None; religion_majority_source: str | None = None; turns_to_starvation: int | None = None; '
    'building_damage_known: bool = False; project_conversion: tuple[str, str] | None = None; growth_multiplier: float | None = None; '
    'damaged_district_sites: list[str] | None = None; power: CityPower | None = None; game_over: bool = False; queue_size: int | None = None'
))
PurchaseQuote = _dto('PurchaseQuote', (
    'currency: str; cost: float | None; balance: float | None; can_purchase: bool | None; visible: bool | None; reasons: list[str] = []'
))
ProductionOption = _dto('ProductionOption', (
    'category: str; item_name: str; cost: float | None; turns: int | None = None; gold_cost: float = -1; is_repair: bool = False; '
    'repair_x: int | None = None; repair_y: int | None = None; can_produce: bool | None = True; purchases: list[PurchaseQuote] = []; '
    'base_cost: float | None = None; production_progress: float | None = None; production_reasons: list[str] = []; '
    'building_placement: str | None = None; purchase_cost_model: str | None = None; resume_site: str | None = None; '
    'strategic_cost: dict | None = None; resource_upkeep: dict | None = None; population_rule: dict | None = None; '
    'max_player_instances: int | None = None; production_rules: dict | None = None'
))
TileInfo = _dto('TileInfo', (
    'x: int; y: int; terrain: str; feature: str | None; resource: str | None; is_hills: bool; is_river: bool; is_coastal: bool; '
    "improvement: str | None; owner_id: int | None; visibility: str = 'visible'; is_fresh_water: bool | None = False; "
    'yields: tuple[float, ...] | None = None; units: list[str] | None = None; own_units: list[str] | None = None; '
    'resource_class: str | None = None; is_pillaged: bool | None = False; district: str | None = None; owner_name: str | None = None; '
    'route_type: int | None = -1; movement_cost: int | None = 1; is_route_pillaged: bool | None = None'
))
DiplomacyModifier = _dto('DiplomacyModifier', 'score: int; text: str')
VisibleCity = _dto('VisibleCity', (
    'name: str; x: int; y: int; population: int; loyalty: float = 100.0; loyalty_per_turn: float = 0.0; has_walls: bool = False; '
    'defense_strength: int = 0'
))
AgendaInfo = _dto('AgendaInfo', 'category: str; name: str; description: str')
CivInfo = _dto('CivInfo', (
    "player_id: int; civ_name: str; leader_name: str; has_met: bool; is_at_war: bool; diplomatic_state: str = 'UNKNOWN'; "
    'relationship_score: int = 0; modifiers: list[DiplomacyModifier] | None = None; grievances: int = 0; access_level: int = 0; '
    'has_delegation: bool = False; has_embassy: bool = False; they_have_delegation: bool = False; they_have_embassy: bool = False; '
    'available_actions: list[str] | None = None; alliance_type: str | None = None; alliance_level: int = 0; '
    'defensive_pacts: list[int] = []; military_strength: int = 0; num_cities: int = 0; visible_cities: list[VisibleCity] = []; '
    'agendas: list[AgendaInfo] = []; civilization_type: str | None = None; leader_type: str | None = None; defensive_pact_with_us: bool = False; game_over: bool = False'
))
LockedCivic = _dto('LockedCivic', (
    "name: str; civic_type: str; missing_prereqs: list[str]; era: str = ''; boosted: bool = False; boost_desc: str = ''"
))
LockedTech = _dto('LockedTech', (
    "name: str; tech_type: str; missing_prereqs: list[str]; era: str = ''; boosted: bool = False; boost_desc: str = ''"
))
TechOption = _dto('TechOption', (
    'name: str; tech_type: str; cost: int; progress_pct: int; turns: int; boosted: bool; boost_desc: str; unlocks: str; '
    "prereqs: str = ''; era: str = ''"
))
CivicOption = _dto('CivicOption', (
    'name: str; civic_type: str; cost: int | None; progress_pct: int | None; turns: int | None; boosted: bool; boost_desc: str; '
    "prereqs: str = ''; era: str = ''; turns_source: str | None = None"
))
TechCivicStatus = _dto('TechCivicStatus', (
    'current_research: str; current_research_turns: int; current_civic: str; current_civic_turns: int | None; '
    'available_techs: list[TechOption]; available_civics: list[CivicOption]; completed_tech_count: int = 0; '
    'completed_civic_count: int = 0; locked_civics: list[LockedCivic] | None = None; locked_techs: list[LockedTech] | None = None; '
    'current_civic_progress_pct: int | None = None; current_civic_turns_source: str | None = None; game_over: bool = False'
))
DiplomacyChoice = _dto('DiplomacyChoice', 'key: str; text: str; tooltip: str | None = None; diplomatic_action_type: str | None = None')
DiplomacySession = _dto('DiplomacySession', (
    'session_id: int; other_player_id: int; other_civ_name: str; other_leader_name: str; choices: list[DiplomacyChoice]; '
    "dialogue_text: str = ''; reason_text: str = ''; buttons: str = ''; deal_summary: str = ''; is_at_war: bool = False; "
    "choice_status: str = 'UNKNOWN'"
), methods={"choice_keys": property(_choice_keys)})
CitySnapshot = _dto('CitySnapshot', (
    'city_id: int; name: str; population: int; currently_building: str; food_surplus: float = 0.0; turns_to_grow: int = 0; '
    'loyalty: float | None = None; loyalty_per_turn: float | None = None; x: int | None = None; y: int | None = None; owner_id: int | None = None; '
    'game_identity: tuple[str, int] | None = None; buildings: list[str] | None = None; completed_districts: list[str] | None = None; '
    'pillaged_buildings: list[str] | None = None; project_conversion: tuple[str, str] | None = None; growth_multiplier: float | None = None; '
    'damaged_district_sites: list[str] | None = None'
))
AirDefenseResult = _dto('AirDefenseResult', 'owner: int; aircraft_id: int; old_damage: int | None; new_damage: int | None; shot_down: bool; anti_air_damage: int | None = None; interceptor_damage: int | None = None; defender_id: int | None = None; defender_damage: int | None = None')
TurnSnapshot = _dto('TurnSnapshot', (
    'turn: int; units: dict[int, UnitInfo]; cities: dict[int, CitySnapshot]; current_research: str; current_civic: str; '
    'stockpiles: list[ResourceStockpile] = []; '
    'completed_after: dict[int, str] = {}; '
    'captured_after: dict[int, int] = {}; '
    'plundered_after: list[int] = []; '
    'combat_deaths_after: list[int] = []; '
    'deck_removals_after: dict[int, int] = {}; deck_notices_after: dict[int, set[str]] = {}; '
    'air_defense_after: list[int] = []; '
    'interceptors_after: list[int] = []; '
    'local_player_id: int | None = None; '
    'cruiser_defense_after: dict[int, list[tuple[int | None, int | None]]] = {}; '
    'naval_defenders_after: dict[int, set[int]] = {}; '
    'icbm_notice_after: bool = False; sam_interceptions: list[tuple[int, int, int, str, str, int, int | None]] = []; '
    'visible_wmd_after: list[tuple[int, int]] = []; '
    'air_defense_results: dict[int, list[AirDefenseResult]] = {}; '
    'exploration_after: dict[int, str] = {}'
))
TurnEvent = _dto('TurnEvent', 'priority: int; category: str; message: str')
GameNotification = _dto('GameNotification', (
    'type_name: str; message: str; turn: int; x: int; y: int; is_action_required: bool = False; resolution_hint: str | None = None; '
    "summary: str = ''; promotion_unit_present: bool | None = None; game_over: bool = False; "
    "promotion_available: bool | None = None; production_head_unknown: bool | None = None"
))
CombatEstimate = _dto('CombatEstimate', (
    'attacker_type: str; defender_type: str; attacker_cs: int | float; defender_cs: int | float; is_ranged: bool; modifiers: list[str]; '
    'est_damage_to_defender: int | float; est_damage_to_attacker: int | float; defender_hp: int | float; attacker_hp: int | float'
))
PathingEstimate = _dto('PathingEstimate', (
    "turns: int | None; total_tiles: int; reachable_this_turn: int; waypoints: list[str] = []; source: str = 'legacy_heuristic'; "
    'path_turns: list[int] = []; moves_remaining: float | None = None; movement_moves_remaining: float | None = None; '
    'moved_into_zoc: bool | None = None; game_core_busy: bool | None = None; can_start_target: bool | None = None; '
    "move_flags: int | None = None; observation_reason: str = ''"
))
SettleCandidate = _dto('SettleCandidate', (
    'x: int; y: int; score: float; total_food: float | None; total_prod: float | None; water_type: str; resources: list[str]; '
    'defense_score: int = 0; luxury_count: int = 0; strategic_count: int = 0; loyalty_pressure: float | None = None; '
    'resource_visibility_known: bool | None = None; owner_id: int | None = None; visible_now: bool | None = None; '
    'dynamic_tiles_total: int | None = None; current_visible_tiles: int | None = None; food_observed_tiles: int | None = None; '
    'production_observed_tiles: int | None = None; resource_observed_tiles: int | None = None; '
    'observed_food_subtotal: float | None = None; observed_prod_subtotal: float | None = None'
))
FogBoundary = _dto('FogBoundary', 'city_name: str; city_x: int; city_y: int; fog_distances: list[int]')
UnclaimedResource = _dto('UnclaimedResource', 'resource_type: str; x: int; y: int; resource_class: str')
StrategicMapData = _dto('StrategicMapData', 'fog_boundaries: list[FogBoundary]; unclaimed_resources: list[UnclaimedResource]')
ResourceStockpile = _dto('ResourceStockpile', 'name: str; amount: int; cap: int; per_turn: int; demand: int; imported: int; reserved: int | None = None')
OwnedResource = _dto('OwnedResource', (
    'name: str; resource_class: str; improved: bool | None; x: int; y: int; owner_id: int | None = None; '
    'visible_now: bool | None = None; improvement_type: str | None = None; pillaged: bool | None = None; work_unit: str | None = None'
))
NearbyResource = _dto('NearbyResource', (
    'name: str; resource_class: str; x: int; y: int; nearest_city: str; distance: int; owner_id: int | None = None; '
    'visible_now: bool | None = None; improvement_type: str | None = None; pillaged: bool | None = None; work_unit: str | None = None'
))
ThreatInfo = _dto('ThreatInfo', (
    'unit_type: str; x: int; y: int; hp: int; max_hp: int; combat_strength: int | None; ranged_strength: int | None; distance: int; '
    "owner_id: int = 63; owner_name: str = 'Barbarian'; is_city_state: bool = False; unit_id: int = 0; galleon_role: str | None = None; "
    "base_anti_air_strength: int | None = None; anti_air_strength: int | None = None"
))
VictoryPlayerProgress = _dto('VictoryPlayerProgress', (
    'player_id: int; name: str; score: int; science_vp: float | None; science_vp_needed: float | None; diplomatic_vp: float | None; '
    'tourism: int; military_strength: int; techs_researched: int; civics_completed: int; religion_cities: int; '
    'staycationers: float | None = 0; has_religion: bool | None = False; num_cities: int = 0; science_yield: float = 0.0; '
    "culture_yield: float = 0.0; gold_yield: float = 0.0; spaceports: float | None = 0; space_progress: str = ''; "
    'science_rate: float | None = None; completed_space_projects: float | None = None; culture_visiting: float | None = None; '
    'culture_required: float | None = None; religion_civilizations: float | None = None; '
    'religion_civilizations_required: float | None = None; spaceports_verified: float = 0'
))
DemographicEntry = _dto('DemographicEntry', 'rank: int; value: float; best: float; average: float; worst: float')
VictoryProgress = _dto('VictoryProgress', (
    'players: list[VictoryPlayerProgress]; our_tourists_from: dict[str, float | None] = {}; '
    'their_staycationers: dict[str, float | None] = {}; capitals_held: dict[str, bool | None] = {}; religion_majority: dict[str, str] = {}; '
    'religion_founded_names: dict[str, str] = {}; religions_founded: float | None = None; religions_max: int | None = None; '
    'demographics: dict[str, DemographicEntry] = {}; space_projects: list[SpaceProject] = []; enabled_victories: set[str] = set(); '
    'enabled_known: bool = False; turn: float | None = None; local_player_id: float | None = None; complete: bool = False; '
    'diplomatic_vp_needed: float | None = None; contacts_known: bool = False; culture_turns_until_victory: dict[int, float | None] = {}; '
    'culture_dominance: dict[int, dict[int, bool | None]] = {}'
))
SpaceProject = _dto('SpaceProject', (
    'project_type: str; name: str; status: str; progress_pct: float | None = 0; turns_remaining: float | None = 0; '
    "cost: float | None = 0; tech_prereq: str = ''; has_tech: bool | None = False; city_name: str = ''; can_produce: bool | None = None; "
    "completed_count: float | None = None; missing_projects: str = ''"
))
DealItem = _dto('DealItem', (
    'from_player_id: int; from_player_name: str; item_type: str; name: str; amount: int; duration: int; is_from_us: bool'
))
PendingDeal = _dto('PendingDeal', (
    'other_player_id: int; other_player_name: str; other_leader_name: str; items_from_them: list[DealItem] = []; '
    'items_from_us: list[DealItem] = []'
))
DiplomacyContext = _dto('DiplomacyContext', (
    "status: str = 'UNKNOWN'; reason: str = ''; sessions: list[DiplomacySession] = []; deals: list[PendingDeal] = []; "
    "outgoing_summary: str = ''; negotiation_fingerprint: str = ''; negotiation_phase: str = 'UNKNOWN'; negotiation_summary: str = ''"
))
TradeableCity = _dto('TradeableCity', 'city_id: int; name: str; population: int | None; is_capital: bool')
DealOptions = _dto('DealOptions', (
    'other_player_id: int; other_civ_name: str; our_gold: float = 0; our_gpt: float = 0; our_favor: int | None = None; their_gold: float = 0; '
    'their_gpt: float = 0; their_favor: int | None = None; our_luxuries: list[str] = []; our_strategics: list[str] = []; '
    'their_luxuries: list[str] = []; their_strategics: list[str] = []; our_cities: list[TradeableCity] = []; '
    'their_cities: list[TradeableCity] = []; has_open_borders: bool | None = None; alliance_eligible: bool = False; '
    'current_alliance: str | None = None; our_resource_offers_known: bool = False; their_resource_offers_known: bool = False; '
    'our_captive_offers: list[str] | None = None; their_captive_offers: list[str] | None = None; '
    'our_city_offers_known: bool = False; their_city_offers_known: bool = False; is_at_war: bool = False; game_over: bool = False; grants_open_borders: bool | None = None; '
    'resource_terms: dict[str, list[tuple[str, str, int | None]]] = {}; '
    'currency_limits: dict[str, tuple[int | bool | None, ...]] = {}; gold_installments: list[dict] | None = None; '
    'resource_contracts: list[dict] | None = None'
))
TestTradeItem = _dto('TestTradeItem', 'side: str; item_type: str; amount: int; duration: int; value_id: str; subtype_id: str')
TestTradeResult = _dto('TestTradeResult', (
    'other_player_id: int; other_civ_name: str; proposed: list[TestTradeItem] = []; counter: list[TestTradeItem] = []; '
    'rejected: bool = False'
))
PolicySlot = _dto('PolicySlot', 'slot_index: int; slot_type: str; current_policy: str | None; current_policy_name: str | None')
PolicyInfo = _dto('PolicyInfo', (
    'policy_type: str; name: str; description: str; slot_type: str; obsolete: bool | None = None; can_use_now: bool | None = None; '
    "reason: str = 'OBSERVATION_UNAVAILABLE'"
))
GovernmentStatus = _dto('GovernmentStatus', (
    'government_name: str; government_type: str; slots: list[PolicySlot] = []; available_policies: list[PolicyInfo] = []; '
    'policy_unlock_cost: float | None = None; policy_unlock_currency: str | None = None; policy_unlock_balance: float | None = None; '
    "can_change_now: bool | None = None; change_reason: str = 'OBSERVATION_UNAVAILABLE'; changed_this_turn: bool | None = None; "
    'coverage: dict[str, int] = {}'
))
GovernorInfo = _dto('GovernorInfo', (
    "governor_type: str; name: str; title: str; description: str = ''; base_ability: str = ''; base_ability_desc: str = ''; "
    "promotions: list['GovernorPromotion'] = []; can_appoint: bool | None = None"
))
GovernorPromotion = _dto('GovernorPromotion', (
    'promotion_type: str; name: str; description: str; level: int = 0; column: int = 0; can_earn: bool | None = None'
))
AppointedGovernor = _dto('AppointedGovernor', (
    'governor_type: str; name: str; assigned_city_id: int; assigned_city_name: str; is_established: bool | None; turns_to_establish: int | None = 0; '
    'available_promotions: list[GovernorPromotion] = []; neutralized_turns: int | None = None; cannot_assign: bool | None = None; '
    'assigned_city_owner: int | None = None; acquired_promotions: list[GovernorPromotion] = []'
))
GovernorStatus = _dto('GovernorStatus', (
    'points_available: int; points_spent: int; can_appoint: bool; appointed: list[AppointedGovernor] = []; '
    'available_to_appoint: list[GovernorInfo] = []; omitted_promotions: int = 0; omitted_appointments: int = 0; game_over: bool = False'
))
PromotionOption = _dto('PromotionOption', (
    'promotion_type: str; name: str | None; description: str | None; index: int | None = None; ui_candidate: bool | None = None; '
    'current_candidate: bool | None = None; has_promotion: bool | None = None; can_select_now: bool | None = None'
))
UnitPromotionStatus = _dto('UnitPromotionStatus', (
    'unit_id: int; unit_index: int; unit_type: str; promotions: list[PromotionOption] | None = None; xp: float | None = None; '
    "xp_needed: float | None = None; promotion_count: int | None = None; status: str = 'unknown'; identity: dict | None = None; "
    'can_offer_promotions: bool | None = None; can_promote_now: bool | None = None; ui_candidates: list[int] | None = None; '
    'current_candidates: list[int] | None = None; moves: float | None = None; core_busy: bool | None = None; '
    'unknown_fields: list[str] = []; error: str | None = None; owned_promotions: list[str] | None = None; '
    'nihang_strength_abilities: list[str] | None = None'
))
CityStateInfo = _dto('CityStateInfo', (
    'player_id: int; name: str; city_state_type: str; effective_envoys: int; suzerain_id: int | None; suzerain_name: str; can_send_envoy: bool | None; '
    'capital_city_id: int | None = None; known_rival_envoys: dict[str, int] | None = None; is_at_war: bool | None = None'
))
EnvoyStatus = _dto('EnvoyStatus', (
    'tokens_available: int; city_states: list[CityStateInfo] = []; game_over: bool = False; '
    'can_keep_envoys: bool | None = None'
))
BeliefInfo = _dto('BeliefInfo', 'belief_type: str; name: str; description: str')
PantheonStatus = _dto('PantheonStatus', (
    'has_pantheon: bool; current_belief: str | None; current_belief_name: str | None; faith_balance: float; '
    'available_beliefs: list[BeliefInfo] = []'
))
UnitUpgradeInfo = _dto('UnitUpgradeInfo', (
    "unit_id: int; current_type: str; upgrade_type: str; upgrade_name: str; gold_cost: int; can_upgrade: bool; reason: str = ''"
))
DedicationChoice = _dto('DedicationChoice', 'index: int; name: str; normal_desc: str; golden_desc: str; dark_desc: str')
DedicationStatus = _dto('DedicationStatus', (
    'age_type: str; era: int; era_score: int; dark_threshold: int; golden_threshold: int; selections_allowed: int; '
    'active: list[str] = []; choices: list[DedicationChoice] = []; era_name: str | None = None'
))
DistrictPlacement = _dto('DistrictPlacement', (
    'x: int; y: int; adjacency: dict[str, float | None]; total_adjacency: float | None; terrain_desc: str; '
    "resource: str = 'unknown'; improvement: str = 'unknown'; resume: bool = False; repair: bool = False; active: bool = False"
))
PlacedWonder = _dto('PlacedWonder', 'active: bool')
WonderPlacement = _dto('WonderPlacement', (
    'x: int; y: int; terrain: str; feature: str; has_river: bool; is_coastal: bool; resource: str; improvement: str; '
    'displacement_score: int'
))
PurchasableTile = _dto('PurchasableTile', (
    'x: int; y: int; cost: float | None; terrain: str; resource: str | None; resource_class: str | None; balance: float | None = None; '
    "can_purchase: bool | None = None; reason: str = 'OBSERVATION_UNAVAILABLE'"
))
StaticMapTile = _dto('StaticMapTile', 'terrain: int; feature: int; hills: bool; river: bool; coastal: bool; resource: int')
StaticMapDump = _dto('StaticMapDump', (
    'grid_w: int; grid_h: int; tiles: list[StaticMapTile]; initial_owners: list[int]; initial_routes: list[int]; '
    'initial_cities: list[tuple[int, int, int, int, str]]; players: list[tuple[int, str, str | None]]'
))
OwnershipDelta = _dto('OwnershipDelta', (
    'owner_changes: list[tuple[int, int]]; road_changes: list[tuple[int, int]]; cities: list[tuple[int, int, int, int, str]]'
))
GreatPersonInfo = _dto('GreatPersonInfo', (
    'class_name: str; individual_name: str; era_name: str; cost: float | None; claimant: str; player_points: float | None; '
    "ability: str = ''; gold_cost: float | None = None; faith_cost: float | None = None; can_recruit: bool | None = None; "
    'individual_id: int = 0; can_patronize_gold: bool | None = None; can_patronize_faith: bool | None = None; '
    'gold_balance: float | None = None; faith_balance: float | None = None; class_type: str | None = None'
))
GreatPeopleReport = _dto('GreatPeopleReport', (
    'people: list[GreatPersonInfo]; native_total: int | None = None; matched: int | None = None; shown: int = 0; '
    'scan_complete: bool = False; individual_id: int | None = None; class_type: str | None = None; errors: list[str] = []; '
    'exhausted_count: int = 0; exhausted_classes: list[str] = []'
), methods={"no_current_match": property(_no_current_match)})
GPAdvisorCity = _dto('GPAdvisorCity', (
    'city_name: str; city_id: int; district_x: int; district_y: int; can_activate: bool | None; distance: int; '
    'city_yield: float | None = None; slots_free: int = -1; slots_total: int = -1; city_center_reference: bool = False; same_artist_slots_free: int = -1'
))
GeneralAdvice = _dto("GeneralAdvice", (
    "unit_id: int; individual_id: int | None; individual_type: str | None; passive: str | None; "
    "can_retire: bool | None; action: str | None; failure: str | None; highlights: bool | None; "
    "creates_work: bool; required_district: str | None; area: list[tuple[int, int]] | None; abilities: list[tuple[int, bool | None, bool | None]] | None"
))
GPAdvisorResult = _dto('GPAdvisorResult', (
    'gp_name: str; gp_class: str; target_district: str; gp_x: int; gp_y: int; charges: int; cities: list[GPAdvisorCity]; '
    'cities_known: bool | None = None; activation_plots: list[tuple[int, int]] | None = None; '
    'individual_id: int | None = None; action_usage: str | None = None; action_effect: str | None = None; '
    'has_passive: bool | None = None; passive_effect: str | None = None; can_activate_here: bool | None = None; '
    'activation_site: str | None = None; general: GeneralAdvice | None = None; '
    'admiral_individual: int | None = None; admiral_passive: str | None = None; admiral_can_retire: bool | None = None; '
    'admiral_area: list[tuple[int, int]] | None = None; transfer_plots: list[tuple[int, int]] | None = None; '
    'can_retire: bool | None = None; retirement_effect: str | None = None; can_create_now: bool | None = None; '
    'writer_works: dict[str, tuple[int, int] | None] | None = None; writer_preview: tuple[str, ...] | None = None'
), methods={
    "writer_remaining": property(_writer_remaining),
    "writer_next_work": property(_writer_next_work),
    "writer_next_candidate": property(_writer_next_candidate),
})
TradeDestination = _dto('TradeDestination', (
    'city_name: str; owner_name: str; x: int; y: int; is_domestic: bool; is_city_state: bool | None = False; has_quest: bool | None = False; '
    "has_trading_post: bool | None = False; origin_yields: str | None = ''; dest_yields: str | None = ''; pressure_out: float | None = None; religion_out: str = ''; "
    "pressure_in: float | None = None; religion_in: str = ''; repeat_route: bool | None = None"
))
TraderInfo = _dto('TraderInfo', (
    "unit_id: int; x: int; y: int; has_moves: bool; on_route: bool = False; route_origin: str = ''; route_dest: str = ''; "
    "route_owner: str = ''; is_domestic: bool = False; origin_yields: str | None = ''; dest_yields: str | None = ''; pressure_out: float | None = None; "
    "religion_out: str = ''; pressure_in: float | None = None; religion_in: str = ''; has_quest: bool | None = False; is_city_state: bool | None = False; has_trading_post: bool | None = False; "
    "plunder_protection: str | None = None"
))
TradeRouteStatus = _dto('TradeRouteStatus', 'capacity: int; active_count: int; traders: list[TraderInfo] = []; ghost_count: int = 0; occupied_slots: int | None = None; game_over: bool = False')
CongressResolution = _dto('CongressResolution', (
    'resolution_type: str; resolution_hash: int; name: str; target_kind: str; effect_a: str; effect_b: str; possible_targets: list[str]; '
    "is_passed: bool = False; winner: int = -1; chosen_thing: str = ''; chosen_label: str = ''"
))
CongressProposal = _dto('CongressProposal', (
    'sender_id: int | None; sender_name: str; target_id: int; target_name: str; proposal_type: int | None; description: str; '
    "proposal_key: str = ''; category: str = ''; category_name: str = ''; proposal_blocker_type: str = ''; type_name: str = ''; "
    "name: str = ''; emergency_type: str = ''; disabled: bool = False; eligible: bool = False; can_upvote: bool = False; "
    "can_downvote: bool = False; voting_restriction: str = ''; restriction_reason: str = ''; max_votes: int = 0; "
    'favor_costs: list[int] = []'
))
CongressVoteEvidence = _dto('CongressVoteEvidence', (
    'stage: str; kind: str; key: str; expected: tuple[int, int]; observed: tuple[int, int] | None; status: str; '
    'requested_votes: int | None = None'
))
CongressReviewFact = _dto('CongressReviewFact', 'stage: str; kind: str; key: str; status: str; data: dict')
WorldCongressStatus = _dto('WorldCongressStatus', (
    'is_in_session: bool; turns_until_next: int; favor: int; max_votes: int; favor_costs: list[int]; '
    "resolutions: list[CongressResolution]; proposals: list[CongressProposal]; native_stage: str = 'UNKNOWN'; "
    "local_request: str = 'UNKNOWN'; proposal_status: str = 'UNKNOWN'; proposal_error: str = ''; vote_cost_status: str = 'UNKNOWN'; "
    "vote_allocation: str = ''; vote_review: list[CongressVoteEvidence] = []; review_facts: list[CongressReviewFact] = []; game_over: bool = False"
))
GameOverStatus = _dto('GameOverStatus', (
    'is_game_over: bool; is_defeat: bool; winner_name: str; winner_leader: str; victory_type: str; player_alive: bool'
))
ReligionBeliefOption = _dto('ReligionBeliefOption', 'belief_class: str; belief_type: str; name: str; description: str')
ReligionFoundingStatus = _dto('ReligionFoundingStatus', (
    'has_religion: bool; religion_type: str | None; religion_name: str | None; pantheon_index: int; faith_balance: float; '
    'available_religions: list[tuple[str, str]] = []; beliefs_by_class: dict[str, list[ReligionBeliefOption]] = {}; '
    'unspent_slots: int | None = None; beliefs_earned: int | None = None; has_founding_unit: bool | None = None; custom_name_required: list[str] = []'
))
CityReligionInfo = _dto('CityReligionInfo', (
    'player_id: int; civ_name: str; city_name: str; majority_religion: str; population: int; followers: dict[str, int]'
))
ReligionSummary = _dto('ReligionSummary', 'religion_name: str; civs_with_majority: int; total_majors: int')
ReligionStatus = _dto('ReligionStatus', 'cities: list[CityReligionInfo]; summary: list[ReligionSummary]')
BuilderTask = _dto('BuilderTask', (
    'priority: str; x: int; y: int; improvement: str; resource: str; resource_class: str; city_name: str; nearest_builder_id: int = -1; '
    "distance: int = 999; eligibility_note: str = 'NATIVE_ELIGIBILITY_UNCHECKED'"
))
BuilderInfo = _dto('BuilderInfo', 'unit_id: int; unit_index: int; x: int; y: int; charges: int; moves: float; ready: bool | None = None')
BuilderTaskReport = _dto('BuilderTaskReport', (
    'tasks: list[BuilderTask]; builders: list[BuilderInfo]; resource_visibility_known: bool | None = None; rows_complete: bool = True'
))
