-- Generated from live offline observations by project.py.
import Refinement
namespace Runtime.Project
inductive Kind where
  | read | write | localQuery | recovery | external | group | probe | ack | status
  deriving DecidableEq

structure Contract where
  name : String
  kind : Kind
  readOnly : Bool
  gameIO : Bool
  allowed : Nat
  expected : Nat

def entries : List Contract := [
  ⟨"ack_runtime_result", .ack, false, false, 0, 0⟩,
  ⟨"add_belief", .write, false, true, 0, 0⟩,
  ⟨"appoint_governor", .write, false, true, 0, 0⟩,
  ⟨"assign_governor", .write, false, true, 0, 0⟩,
  ⟨"begin_hotseat_turn", .group, false, true, 1, 1⟩,
  ⟨"change_government", .write, false, true, 0, 0⟩,
  ⟨"choose_artifact", .write, false, true, 0, 0⟩,
  ⟨"choose_dedication", .write, false, true, 0, 0⟩,
  ⟨"choose_pantheon", .write, false, true, 0, 0⟩,
  ⟨"city_action/attack", .write, false, true, 0, 0⟩,
  ⟨"city_action/keep", .write, false, true, 0, 0⟩,
  ⟨"city_action/liberate_founder", .write, false, true, 0, 0⟩,
  ⟨"city_action/liberate_previous", .write, false, true, 0, 0⟩,
  ⟨"city_action/raze", .write, false, true, 0, 0⟩,
  ⟨"city_action/reject", .write, false, true, 0, 0⟩,
  ⟨"close_diplomacy_session", .write, false, true, 0, 0⟩,
  ⟨"dismiss_popup", .write, false, true, 248, 248⟩,
  ⟨"end_hotseat_turn", .group, false, true, 1, 1⟩,
  ⟨"end_turn", .write, false, true, 224, 224⟩,
  ⟨"form_alliance", .write, false, true, 0, 0⟩,
  ⟨"found_religion", .write, false, true, 0, 0⟩,
  ⟨"get_air_targets", .read, true, true, 255, 255⟩,
  ⟨"get_artifact_choices", .read, true, true, 255, 255⟩,
  ⟨"get_builder_tasks", .read, true, true, 255, 255⟩,
  ⟨"get_cities", .read, true, true, 255, 255⟩,
  ⟨"get_city_growth", .read, true, true, 255, 255⟩,
  ⟨"get_city_production", .read, true, true, 255, 255⟩,
  ⟨"get_city_states", .read, true, true, 255, 255⟩,
  ⟨"get_city_workforce", .read, true, true, 255, 255⟩,
  ⟨"get_city_yields", .read, true, true, 255, 255⟩,
  ⟨"get_coastal_raid_targets", .read, true, true, 255, 255⟩,
  ⟨"get_combat_preview", .read, true, true, 255, 255⟩,
  ⟨"get_decision_context", .read, true, true, 255, 255⟩,
  ⟨"get_dedications", .read, true, true, 255, 255⟩,
  ⟨"get_diplomacy", .read, true, true, 255, 255⟩,
  ⟨"get_district_advisor", .read, true, true, 255, 255⟩,
  ⟨"get_empire_resources", .read, true, true, 255, 255⟩,
  ⟨"get_formation_production", .read, true, true, 255, 255⟩,
  ⟨"get_game_overview", .read, true, true, 255, 255⟩,
  ⟨"get_game_snapshot", .read, true, true, 255, 255⟩,
  ⟨"get_global_settle_advisor", .read, true, true, 255, 255⟩,
  ⟨"get_governors", .read, true, true, 255, 255⟩,
  ⟨"get_gp_advisor", .read, true, true, 255, 255⟩,
  ⟨"get_great_people", .read, true, true, 255, 255⟩,
  ⟨"get_heroes", .read, true, true, 255, 255⟩,
  ⟨"get_knowledge", .localQuery, true, false, 255, 255⟩,
  ⟨"get_map_area", .read, true, true, 255, 255⟩,
  ⟨"get_mode_actions", .read, true, true, 255, 255⟩,
  ⟨"get_notifications", .read, true, true, 255, 255⟩,
  ⟨"get_pantheon_beliefs", .read, true, true, 255, 255⟩,
  ⟨"get_pathing_estimate", .read, true, true, 255, 255⟩,
  ⟨"get_pending_diplomacy", .read, true, true, 255, 255⟩,
  ⟨"get_pending_trades", .read, true, true, 255, 255⟩,
  ⟨"get_policies", .read, true, true, 255, 255⟩,
  ⟨"get_public_report", .read, true, true, 255, 255⟩,
  ⟨"get_purchasable_tiles", .read, true, true, 255, 255⟩,
  ⟨"get_religion_beliefs", .read, true, true, 255, 255⟩,
  ⟨"get_religion_defense", .read, true, true, 255, 255⟩,
  ⟨"get_religion_spread", .read, true, true, 255, 255⟩,
  ⟨"get_rock_band_status", .read, true, true, 255, 255⟩,
  ⟨"get_runtime_status", .status, true, false, 255, 255⟩,
  ⟨"get_scenario_unit_actions", .read, true, true, 255, 255⟩,
  ⟨"get_settle_advisor", .read, true, true, 255, 255⟩,
  ⟨"get_spies", .read, true, true, 255, 255⟩,
  ⟨"get_strategic_map", .read, true, true, 255, 255⟩,
  ⟨"get_tech_civics", .read, true, true, 255, 255⟩,
  ⟨"get_trade_destinations", .read, true, true, 255, 255⟩,
  ⟨"get_trade_options", .read, true, true, 255, 255⟩,
  ⟨"get_trade_origins", .read, true, true, 255, 255⟩,
  ⟨"get_trade_routes", .read, true, true, 255, 255⟩,
  ⟨"get_turn_status", .read, true, true, 255, 255⟩,
  ⟨"get_unit_formations", .read, true, true, 255, 255⟩,
  ⟨"get_unit_naming", .read, true, true, 255, 255⟩,
  ⟨"get_unit_promotions", .read, true, true, 255, 255⟩,
  ⟨"get_unit_status", .read, true, true, 255, 255⟩,
  ⟨"get_units", .read, true, true, 255, 255⟩,
  ⟨"get_victory_progress", .read, true, true, 255, 255⟩,
  ⟨"get_wmd_status", .read, true, true, 255, 255⟩,
  ⟨"get_wonder_advisor", .read, true, true, 255, 255⟩,
  ⟨"get_world_congress", .read, true, true, 255, 255⟩,
  ⟨"hotseat_actions", .group, false, true, 0, 0⟩,
  ⟨"keep_envoys", .write, false, true, 0, 0⟩,
  ⟨"kill_game", .write, false, true, 0, 0⟩,
  ⟨"launch_game", .write, false, true, 0, 0⟩,
  ⟨"list_saves", .read, true, true, 255, 255⟩,
  ⟨"load_game_save", .write, false, true, 0, 0⟩,
  ⟨"load_save", .write, false, true, 0, 0⟩,
  ⟨"load_save_from_menu", .write, false, true, 0, 0⟩,
  ⟨"name_rock_band", .write, false, true, 0, 0⟩,
  ⟨"name_unit", .write, false, true, 0, 0⟩,
  ⟨"negotiate_incoming_trade", .write, false, true, 192, 192⟩,
  ⟨"open_world_congress", .write, false, true, 96, 96⟩,
  ⟨"patronize_great_person", .write, false, true, 0, 0⟩,
  ⟨"probe_runtime_action", .probe, true, true, 255, 255⟩,
  ⟨"promote_governor", .write, false, true, 0, 0⟩,
  ⟨"promote_unit", .write, false, true, 0, 0⟩,
  ⟨"propose_peace", .write, false, true, 0, 0⟩,
  ⟨"propose_trade/send", .write, false, true, 128, 128⟩,
  ⟨"propose_trade/test", .write, false, true, 128, 128⟩,
  ⟨"purchase_item/BUILDING", .write, false, true, 0, 0⟩,
  ⟨"purchase_item/UNIT", .write, false, true, 0, 0⟩,
  ⟨"purchase_tile", .write, false, true, 0, 0⟩,
  ⟨"queue_wc_votes", .write, false, true, 96, 96⟩,
  ⟨"recruit_great_person", .write, false, true, 0, 0⟩,
  ⟨"reject_great_person", .write, false, true, 0, 0⟩,
  ⟨"reload_game_save", .write, false, true, 0, 0⟩,
  ⟨"respond_to_diplomacy", .write, false, true, 192, 192⟩,
  ⟨"respond_to_trade/accept", .write, false, true, 192, 192⟩,
  ⟨"respond_to_trade/reject", .write, false, true, 192, 192⟩,
  ⟨"restart_and_load", .recovery, false, true, 254, 254⟩,
  ⟨"restart_run", .recovery, false, true, 254, 254⟩,
  ⟨"return_to_main_menu", .write, false, true, 0, 0⟩,
  ⟨"review_governor_idle", .write, false, true, 0, 0⟩,
  ⟨"run_lua", .external, false, true, 0, 0⟩,
  ⟨"save_game", .write, false, true, 0, 0⟩,
  ⟨"search_knowledge", .localQuery, true, false, 255, 255⟩,
  ⟨"search_research", .localQuery, true, false, 255, 255⟩,
  ⟨"send_diplomatic_action/OPEN_BORDERS", .write, false, true, 128, 128⟩,
  ⟨"send_diplomatic_action/direct", .write, false, true, 0, 0⟩,
  ⟨"send_envoy", .write, false, true, 0, 0⟩,
  ⟨"set_city_focus", .write, false, true, 0, 0⟩,
  ⟨"set_city_production/BUILDING", .write, false, true, 0, 0⟩,
  ⟨"set_city_production/DISTRICT", .write, false, true, 0, 0⟩,
  ⟨"set_city_production/PROJECT", .write, false, true, 0, 0⟩,
  ⟨"set_city_production/UNIT", .write, false, true, 0, 0⟩,
  ⟨"set_policies", .write, false, true, 0, 0⟩,
  ⟨"set_research/civic", .write, false, true, 0, 0⟩,
  ⟨"set_research/tech", .write, false, true, 0, 0⟩,
  ⟨"set_unit_formation", .write, false, true, 0, 0⟩,
  ⟨"silo_strike", .write, false, true, 0, 0⟩,
  ⟨"skip_remaining_units", .write, false, true, 0, 0⟩,
  ⟨"spy_action/escape", .write, false, true, 0, 0⟩,
  ⟨"spy_action/mission", .write, false, true, 0, 0⟩,
  ⟨"spy_action/travel", .write, false, true, 0, 0⟩,
  ⟨"train_formation", .write, false, true, 0, 0⟩,
  ⟨"unit_action/activate", .write, false, true, 0, 0⟩,
  ⟨"unit_action/air_patrol", .write, false, true, 0, 0⟩,
  ⟨"unit_action/air_pillage", .write, false, true, 0, 0⟩,
  ⟨"unit_action/airlift", .write, false, true, 0, 0⟩,
  ⟨"unit_action/alert", .write, false, true, 0, 0⟩,
  ⟨"unit_action/attack", .write, false, true, 0, 0⟩,
  ⟨"unit_action/automate", .write, false, true, 0, 0⟩,
  ⟨"unit_action/beowulf_challenge", .write, false, true, 0, 0⟩,
  ⟨"unit_action/build_route", .write, false, true, 0, 0⟩,
  ⟨"unit_action/building_production", .write, false, true, 0, 0⟩,
  ⟨"unit_action/bury_treasure", .write, false, true, 0, 0⟩,
  ⟨"unit_action/cancel_explore", .write, false, true, 0, 0⟩,
  ⟨"unit_action/cancel_move", .write, false, true, 0, 0⟩,
  ⟨"unit_action/capture_boat", .write, false, true, 0, 0⟩,
  ⟨"unit_action/careening", .write, false, true, 0, 0⟩,
  ⟨"unit_action/cause_disaster", .write, false, true, 0, 0⟩,
  ⟨"unit_action/clear_contamination", .write, false, true, 0, 0⟩,
  ⟨"unit_action/coastal_raid", .write, false, true, 0, 0⟩,
  ⟨"unit_action/complete_district", .write, false, true, 0, 0⟩,
  ⟨"unit_action/concert", .write, false, true, 0, 0⟩,
  ⟨"unit_action/condemn_heretic", .write, false, true, 0, 0⟩,
  ⟨"unit_action/convert_barbarians", .write, false, true, 0, 0⟩,
  ⟨"unit_action/create_random_resource", .write, false, true, 0, 0⟩,
  ⟨"unit_action/crippled_gdr_melee", .write, false, true, 0, 0⟩,
  ⟨"unit_action/delete", .write, false, true, 0, 0⟩,
  ⟨"unit_action/deploy", .write, false, true, 0, 0⟩,
  ⟨"unit_action/designate_park", .write, false, true, 0, 0⟩,
  ⟨"unit_action/destroy_development", .write, false, true, 0, 0⟩,
  ⟨"unit_action/district_production", .write, false, true, 0, 0⟩,
  ⟨"unit_action/dread_pirate_active", .write, false, true, 0, 0⟩,
  ⟨"unit_action/evangelize_belief", .write, false, true, 0, 0⟩,
  ⟨"unit_action/excavate", .write, false, true, 0, 0⟩,
  ⟨"unit_action/force_levy_military", .write, false, true, 0, 0⟩,
  ⟨"unit_action/fortify", .write, false, true, 0, 0⟩,
  ⟨"unit_action/found_city", .write, false, true, 0, 0⟩,
  ⟨"unit_action/grant_envoy", .write, false, true, 0, 0⟩,
  ⟨"unit_action/harvest_resource", .write, false, true, 0, 0⟩,
  ⟨"unit_action/heal", .write, false, true, 0, 0⟩,
  ⟨"unit_action/hoarder_active", .write, false, true, 0, 0⟩,
  ⟨"unit_action/holy_fervor", .write, false, true, 0, 0⟩,
  ⟨"unit_action/immortal_melee", .write, false, true, 0, 0⟩,
  ⟨"unit_action/improve", .write, false, true, 0, 0⟩,
  ⟨"unit_action/launch_inquisition", .write, false, true, 0, 0⟩,
  ⟨"unit_action/minister", .write, false, true, 0, 0⟩,
  ⟨"unit_action/move", .write, false, true, 0, 0⟩,
  ⟨"unit_action/move_jump", .write, false, true, 0, 0⟩,
  ⟨"unit_action/naval_gold_raid", .write, false, true, 0, 0⟩,
  ⟨"unit_action/nuclear_strike", .write, false, true, 0, 0⟩,
  ⟨"unit_action/oya_storm", .write, false, true, 0, 0⟩,
  ⟨"unit_action/pacify", .write, false, true, 0, 0⟩,
  ⟨"unit_action/paradrop", .write, false, true, 0, 0⟩,
  ⟨"unit_action/pillage", .write, false, true, 0, 0⟩,
  ⟨"unit_action/pillage_route", .write, false, true, 0, 0⟩,
  ⟨"unit_action/place_trap", .write, false, true, 0, 0⟩,
  ⟨"unit_action/plant_forest", .write, false, true, 0, 0⟩,
  ⟨"unit_action/priority_target", .write, false, true, 0, 0⟩,
  ⟨"unit_action/privateer_active", .write, false, true, 0, 0⟩,
  ⟨"unit_action/purge", .write, false, true, 0, 0⟩,
  ⟨"unit_action/rebase", .write, false, true, 0, 0⟩,
  ⟨"unit_action/recruit_followers", .write, false, true, 0, 0⟩,
  ⟨"unit_action/release_levy", .write, false, true, 0, 0⟩,
  ⟨"unit_action/religious_attack", .write, false, true, 0, 0⟩,
  ⟨"unit_action/religious_heal", .write, false, true, 0, 0⟩,
  ⟨"unit_action/remove_feature", .write, false, true, 0, 0⟩,
  ⟨"unit_action/remove_heresy", .write, false, true, 0, 0⟩,
  ⟨"unit_action/remove_improvement", .write, false, true, 0, 0⟩,
  ⟨"unit_action/repair", .write, false, true, 0, 0⟩,
  ⟨"unit_action/repair_route", .write, false, true, 0, 0⟩,
  ⟨"unit_action/resource_inspire", .write, false, true, 0, 0⟩,
  ⟨"unit_action/restore_unit_moves", .write, false, true, 0, 0⟩,
  ⟨"unit_action/return_to_base", .write, false, true, 0, 0⟩,
  ⟨"unit_action/sacrifice_charges", .write, false, true, 0, 0⟩,
  ⟨"unit_action/sacrifice_to_gdr", .write, false, true, 0, 0⟩,
  ⟨"unit_action/shore_party", .write, false, true, 0, 0⟩,
  ⟨"unit_action/shore_party_embark", .write, false, true, 0, 0⟩,
  ⟨"unit_action/skip", .write, false, true, 0, 0⟩,
  ⟨"unit_action/sleep", .write, false, true, 0, 0⟩,
  ⟨"unit_action/soothsayer_sacrifice", .write, false, true, 0, 0⟩,
  ⟨"unit_action/spread_religion", .write, false, true, 0, 0⟩,
  ⟨"unit_action/study", .write, false, true, 0, 0⟩,
  ⟨"unit_action/swashbuckler_active", .write, false, true, 0, 0⟩,
  ⟨"unit_action/teleport", .write, false, true, 0, 0⟩,
  ⟨"unit_action/thermonuclear_strike", .write, false, true, 0, 0⟩,
  ⟨"unit_action/trade_route", .write, false, true, 0, 0⟩,
  ⟨"unit_action/transform_unit", .write, false, true, 0, 0⟩,
  ⟨"unit_action/unit_cloak", .write, false, true, 0, 0⟩,
  ⟨"unit_action/unit_rad_spread", .write, false, true, 0, 0⟩,
  ⟨"unit_action/unit_shield", .write, false, true, 0, 0⟩,
  ⟨"unit_action/visit_tavern", .write, false, true, 0, 0⟩,
  ⟨"unit_action/wake", .write, false, true, 0, 0⟩,
  ⟨"unit_action/wonder_production", .write, false, true, 0, 0⟩,
  ⟨"upgrade_unit", .write, false, true, 0, 0⟩]

inductive Arg where | free | spread | coords | improve | noTarget | coordsOnly | optionalPair deriving DecidableEq
def observedArgs : Arg → Bool → Bool → Bool → Bool
  | .coords, false, false, false => false
  | .coords, false, false, true => false
  | .coords, false, true, false => false
  | .coords, false, true, true => false
  | .coords, true, false, false => false
  | .coords, true, false, true => false
  | .coords, true, true, false => true
  | .coords, true, true, true => true
  | .coordsOnly, false, false, false => false
  | .coordsOnly, false, false, true => false
  | .coordsOnly, false, true, false => false
  | .coordsOnly, false, true, true => false
  | .coordsOnly, true, false, false => false
  | .coordsOnly, true, false, true => false
  | .coordsOnly, true, true, false => true
  | .coordsOnly, true, true, true => false
  | .free, false, false, false => true
  | .free, false, false, true => true
  | .free, false, true, false => true
  | .free, false, true, true => true
  | .free, true, false, false => true
  | .free, true, false, true => true
  | .free, true, true, false => true
  | .free, true, true, true => true
  | .improve, false, false, false => false
  | .improve, false, false, true => true
  | .improve, false, true, false => false
  | .improve, false, true, true => false
  | .improve, true, false, false => false
  | .improve, true, false, true => false
  | .improve, true, true, false => false
  | .improve, true, true, true => true
  | .noTarget, false, false, false => true
  | .noTarget, false, false, true => false
  | .noTarget, false, true, false => false
  | .noTarget, false, true, true => false
  | .noTarget, true, false, false => false
  | .noTarget, true, false, true => false
  | .noTarget, true, true, false => false
  | .noTarget, true, true, true => false
  | .optionalPair, false, false, false => true
  | .optionalPair, false, false, true => false
  | .optionalPair, false, true, false => false
  | .optionalPair, false, true, true => false
  | .optionalPair, true, false, false => false
  | .optionalPair, true, false, true => false
  | .optionalPair, true, true, false => true
  | .optionalPair, true, true, true => false
  | .spread, false, false, false => true
  | .spread, false, false, true => true
  | .spread, false, true, false => false
  | .spread, false, true, true => false
  | .spread, true, false, false => false
  | .spread, true, false, true => false
  | .spread, true, true, false => true
  | .spread, true, true, true => true

def observedPurchase : Bool → Bool → Bool → Bool → Bool → Bool → Bool
  | false, false, false, false, false, false => false
  | false, false, false, false, false, true => false
  | false, false, false, false, true, false => false
  | false, false, false, false, true, true => false
  | false, false, false, true, false, false => false
  | false, false, false, true, false, true => false
  | false, false, false, true, true, false => false
  | false, false, false, true, true, true => false
  | false, false, true, false, false, false => false
  | false, false, true, false, false, true => false
  | false, false, true, false, true, false => false
  | false, false, true, false, true, true => false
  | false, false, true, true, false, false => false
  | false, false, true, true, false, true => false
  | false, false, true, true, true, false => false
  | false, false, true, true, true, true => false
  | false, true, false, false, false, false => false
  | false, true, false, false, false, true => false
  | false, true, false, false, true, false => false
  | false, true, false, false, true, true => false
  | false, true, false, true, false, false => false
  | false, true, false, true, false, true => false
  | false, true, false, true, true, false => false
  | false, true, false, true, true, true => false
  | false, true, true, false, false, false => false
  | false, true, true, false, false, true => false
  | false, true, true, false, true, false => false
  | false, true, true, false, true, true => false
  | false, true, true, true, false, false => false
  | false, true, true, true, false, true => false
  | false, true, true, true, true, false => false
  | false, true, true, true, true, true => false
  | true, false, false, false, false, false => false
  | true, false, false, false, false, true => false
  | true, false, false, false, true, false => false
  | true, false, false, false, true, true => false
  | true, false, false, true, false, false => false
  | true, false, false, true, false, true => false
  | true, false, false, true, true, false => false
  | true, false, false, true, true, true => false
  | true, false, true, false, false, false => false
  | true, false, true, false, false, true => false
  | true, false, true, false, true, false => false
  | true, false, true, false, true, true => false
  | true, false, true, true, false, false => false
  | true, false, true, true, false, true => false
  | true, false, true, true, true, false => false
  | true, false, true, true, true, true => false
  | true, true, false, false, false, false => false
  | true, true, false, false, false, true => false
  | true, true, false, false, true, false => false
  | true, true, false, false, true, true => false
  | true, true, false, true, false, false => false
  | true, true, false, true, false, true => false
  | true, true, false, true, true, false => false
  | true, true, false, true, true, true => false
  | true, true, true, false, false, false => false
  | true, true, true, false, false, true => false
  | true, true, true, false, true, false => false
  | true, true, true, false, true, true => false
  | true, true, true, true, false, false => false
  | true, true, true, true, false, true => false
  | true, true, true, true, true, false => false
  | true, true, true, true, true, true => true

inductive State where | ready | interrupted | conflict | delivered deriving DecidableEq
inductive Probe where | missing | busy | foreignId | mismatch | lost | storage | positive deriving DecidableEq

def observedNext : State → Probe → State
  | .ready, .missing => .ready
  | .ready, .busy => .ready
  | .ready, .foreignId => .ready
  | .ready, .mismatch => .conflict
  | .ready, .lost => .interrupted
  | .ready, .storage => .interrupted
  | .ready, .positive => .delivered
  | .interrupted, .missing => .interrupted
  | .interrupted, .busy => .interrupted
  | .interrupted, .foreignId => .interrupted
  | .interrupted, .mismatch => .interrupted
  | .interrupted, .lost => .interrupted
  | .interrupted, .storage => .interrupted
  | .interrupted, .positive => .interrupted
  | .conflict, .missing => .conflict
  | .conflict, .busy => .conflict
  | .conflict, .foreignId => .conflict
  | .conflict, .mismatch => .conflict
  | .conflict, .lost => .conflict
  | .conflict, .storage => .conflict
  | .conflict, .positive => .conflict
  | .delivered, .missing => .delivered
  | .delivered, .busy => .delivered
  | .delivered, .foreignId => .delivered
  | .delivered, .mismatch => .delivered
  | .delivered, .lost => .delivered
  | .delivered, .storage => .delivered
  | .delivered, .positive => .delivered

def extensionCount : Nat := 2
end Runtime.Project
