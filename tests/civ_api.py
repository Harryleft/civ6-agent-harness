"""Single test-facing boundary shielding tests/ from civ_mcp internal layout."""
from __future__ import annotations

from __future__ import annotations
from civ_mcp import (
    __version__,
    autosave,
    planning,
    checkpoints,
    pending,
    cli,
    decision,
    diplomacy,
    end_turn,
    game_launcher,
    game_lifecycle,
    game_state,
    knowledge,
    lua,
    narrate,
    platform_paths,
    research_catalog,
    server,
    tuner_client,
    version,
)
from civ_mcp.planning.observations import changes as observation_changes
from civ_mcp.spy_advice import advise as advise_spies
from civ_mcp.spy_evidence import mission_evidence
from civ_mcp.spy_lifecycle import SpyTimeline
from civ_mcp.devtools.spy_history import read_spy_log
from civ_mcp.actions import (
    ActionIntent,
    ActionLifecycle,
    _ActionEvidence,
    _ActionScope,
    _PendingAction,
    _SCOPE_REFUSAL,
    _native_refusal_code,
    _submission_receipt,
    preparation_refusal,
)
from civ_mcp.city_workforce import read_context
from civ_mcp.lua.cities import LUA_PRODUCTION_ELIGIBILITY
from civ_mcp.lua.purchase_facts import LUA_TRADER_CAPACITY
from civ_mcp.cli import main
from civ_mcp.congress import (
    CongressProgress,
    CongressRequest,
)
from civ_mcp.connection import (
    GameConnection,
    LuaError,
    LuaStateUnavailable,
    _parse_output,
)
from civ_mcp.crash_effects import NativeEffectWitness
from civ_mcp.devtools import (
    debug as devtools_debug,
    knowledge as devtools_knowledge,
    testing as devtools_testing,
    tuner as devtools_tuner,
)
from civ_mcp.devtools.commands import (
    GROUPS,
    HelpRequested,
    domain_parser,
    parse_command,
)
from civ_mcp.devtools.debug import (
    DebugSession,
    _matches_action_confirmation,
    compact_result,
    hotseat_server,
    serve,
    tool_error,
)
from civ_mcp.devtools.decision_display import (
    DecisionDisplay,
    project_result,
    restore_display,
)
from civ_mcp.devtools.evidence import (
    CommandError,
    Evidence,
)
from civ_mcp.devtools.turn_timing import (
    TurnTiming,
    decision_identity,
    read_relay,
)
from civ_mcp.diplomacy import (
    DiplomacyProgress,
    TradeAttempt,
)
from civ_mcp.end_turn import (
    TurnProgress,
    TurnStatus,
    _TURN_REFUSAL_REASONS,
    _native_turn_refusal,
)
from civ_mcp.file_lock import acquire
from civ_mcp.game_lifecycle import (
    DiplomacyViewCleanup,
    execute_lua,
)
from civ_mcp.game_state import (
    GameState,
    _AUDITED_GAME_METHODS,
    _action_result,
    _guard_pending_mutation,
)
from civ_mcp.logger import GameLogger
from civ_mcp.lua import (
    GameOverStatus,
    GameOverview,
    SENTINEL,
    TechCivicStatus,
    TechOption,
    TileInfo,
    TurnSnapshot,
    archaeology,
    cities,
    combat_preview,
    envoys,
    great_people,
    parse_policies_response,
    pillage,
    public_reports,
    purchase_facts,
    query_support,
    religion_defense,
    spread_followers,
    tile_actions,
    tile_facts,
    unit_promotions,
)
from civ_mcp.lua._helpers import _LUA_ACTION_SCOPE
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame, decode_rows
from civ_mcp.lua.cities import (
    build_city_attack,
    parse_cities_response,
    parse_city_production_response,
)
from civ_mcp.lua.combat_evidence import (
    _extract_city_defense,
    _extract_post_hp,
    _extract_pre_hp,
    _format_attack_followup,
)
from civ_mcp.lua.congress import (
    build_congress_phase_query,
    build_register_wc_voter,
    parse_congress_phase,
    parse_world_congress_response,
)
from civ_mcp.lua.congress_metrics import parse_numeric_review
from civ_mcp.lua.diplomacy import (
    build_deal_options_query,
    build_diplomacy_query,
    build_diplomacy_session_query,
    parse_deal_options_response,
    parse_diplomacy_response,
    parse_diplomacy_sessions,
)
from civ_mcp.lua.congress_review import (
    parse_ballot_review,
    parse_review_facts,
)
from civ_mcp.lua.governance import (
    build_city_states_query,
    parse_city_states_response,
)
from civ_mcp.lua.map import parse_map_response
from civ_mcp.lua.models import (
    CityInfo,
    PathingEstimate,
    UnitInfo,
    VictoryPlayerProgress,
    VictoryProgress,
)
from civ_mcp.lua.notifications import (
    build_end_turn,
    build_interturn_receipts_query,
    build_notifications_query,
    observe_end_turn_blocking,
    observe_notifications_response,
    parse_end_turn_blocking,
    parse_notifications_response,
)
from civ_mcp.lua.overview import (
    observe_gameover_response,
    parse_gameover_response,
    parse_overview_response,
)
from civ_mcp.lua.trade import build_observer_install, build_trade_deal_receipt
from civ_mcp.lua.trader_actions import parse_trader_confirmation
from civ_mcp.lua.turn_readiness import build_turn_readiness_query
from civ_mcp.lua.units import (
    build_fortify_unit,
    build_unit_readiness_query,
    observe_threat_scan_response,
    observe_units_response,
    parse_combat_estimate,
    parse_threat_scan_response,
    parse_units_response,
)
from civ_mcp.lua.victory import (
    build_victory_progress_query,
    build_victory_proximity_query,
    observe_victory_progress_response,
    parse_victory_progress_response,
)
from civ_mcp.narrate import (
    narrate_builder_tasks,
    narrate_cities,
    narrate_city_production,
    narrate_city_states,
    narrate_diplomacy,
    narrate_district_advisor,
    narrate_empire_resources,
    narrate_governors,
    narrate_gp_advisor,
    narrate_great_people,
    narrate_map,
    narrate_notifications,
    narrate_overview,
    narrate_pathing_estimate,
    narrate_policies,
    narrate_purchasable_tiles,
    narrate_score_comparison,
    narrate_settle_candidates,
    narrate_spies,
    narrate_tech_civics,
    narrate_trade_destinations,
    narrate_units,
    narrate_victory_progress,
    narrate_victory_warnings,
    narrate_wonder_advisor,
    narrate_world_congress,
)
from civ_mcp.native_action_recovery import NativePurchaseWitness
from civ_mcp.observation import Observation
from civ_mcp.operations import (
    CITY_ACTIONS,
    OFFLINE_TOOLS,
    OPERATIONS,
    UNIT_ACTIONS,
    operation,
    tool_annotations,
    validate_arguments,
)
from civ_mcp.research_catalog import search
from civ_mcp.resource_search import brief
from civ_mcp.results import (
    ResultText,
    command_disposition,
    confirmed_advance,
    explicit_outcome,
    observed_turn,
    query_result,
    result_error,
    result_tool,
)
from civ_mcp.runtime_journal import RuntimeJournal
from civ_mcp.server import (
    AppContext,
    _logged,
)
from civ_mcp.snapshot import pending_facts
from civ_mcp.submission import (
    SubmissionTracker,
    begin_preparation,
    enter_submission,
    track_submission,
)

_RUNTIME_MODULES = {
    "game_state": game_state,
    "diplomacy": diplomacy,
    "end_turn": end_turn,
}


def patch_runtime(monkeypatch, target: str, value) -> None:
    """Patch a runtime attribute by logical path without importing civ_mcp internals."""
    parts = target.split(".")
    obj = _RUNTIME_MODULES[parts[0]]
    for attr in parts[1:-1]:
        obj = getattr(obj, attr)
    monkeypatch.setattr(obj, parts[-1], value)
