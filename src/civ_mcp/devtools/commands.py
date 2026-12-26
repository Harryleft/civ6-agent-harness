from __future__ import annotations

import argparse
from dataclasses import dataclass
import shlex

from civ_mcp.scenario import COMMANDS as SCENARIO_COMMANDS
from civ_mcp.devtools.evidence import CommandError
from civ_mcp.operations import AIR_ACTIONS, CITY_ACTIONS, MODE_ACTIONS, UNIT_ACTIONS, WMD_TYPES, operation, parse_policy_assignments, validate_arguments

GROUPS = {
    "unit": "List units or explicitly issue one unit command.", "city": "Inspect owned cities, per-city religion, workforce and production.",
    "research": "Inspect technologies/civics or choose research.", "turn": "Inspect or explicitly submit/confirm one end-turn request.",
    "save": "List, create or load saves through existing lifecycle tools.", "knowledge": "Search static rules and inspect one entry at a chosen depth.",
    "map": "Inspect known terrain and GameCore plot yields; city-worked yields use city workforce.", "victory": "Read current victory progress and known rival progress.",
    "policy": "Inspect government slots or explicitly assign policy cards.", "city-state": "Inspect known city-states or explicitly send one envoy.",
    "governor": "Inspect, appoint, assign or promote governors.", "congress": "Read World Congress phase, resolutions and voting options.",
    "notifications": "Read current notifications without dismissing them.", "government": "Inspect government/policy slots or explicitly change government.",
    "religion": "Inspect religion/pantheon beliefs or explicitly choose a pantheon.", "great-person": "Inspect candidates, recruit with points or patronize with gold/faith.",
    "empire": "Inspect empire yields, resource stocks and city status.", "era": "Inspect current era score, thresholds and dedication choices.",
    "ranking": "Inspect public score and all enabled victory rankings.", "civilization": "List encountered civilizations or inspect cached civilization/leader rules.",
    "technology": "Inspect live research, search cached technology unlocks/effects or select research.", "civic": "Inspect live civics, search cached unlocks/effects or select a civic.",
    "climate": "Read public native climate overview and known event history.", "history": "Read the local civilization's native historical timeline.",
    "resources": "Read the native global resource panel's public/tradable resources.", "session": "Read the owned Runtime identity and pending facts without game I/O.",
    "game": "Inspect current facts, optionally compare choices with game plan, or explicitly manage the game.", "diplomacy": "Inspect and explicitly respond to native diplomatic sessions.",
    "trade": "Inspect routes/deals or explicitly evaluate and respond to a deal.", "spy": "Inspect spies and explicitly select a mission or destination.",
    "popup": "Explicitly close an information popup or finished session view.", "developer": "Advanced diagnostics; requires civ6 debug --developer.",
    "hotseat": "Native two-human-seat experiment; requires --hotseat-seat and --hotseat-run.",
}

_EC = "Ordinary unit/city reads may confirm an existing action. Inspect pending afterwards: use the exact original action only while it remains pending; after confirmation another action call is a new intent."
_CF = "Includes each owned city's majority religion ID/name from InGame: -1=none, 0=valid ID, null/unknown=unknown. An unknown name does not erase a known ID. GameCore freshness is unverified; player majority/global religion-city statistics do not replace per-city facts. For pressure/followers or visible religious threats use religion show."
_GW = "can_change_at_all is a general switch; can_change_now and each can_select_now/refusal_reasons describe the current window. Keep-current ACK confirms continued adoption, separately from choosing a new government. Paid policy unlock and its gold cost are separate; enough gold does not create a government-change window."
_RC = "Normal restores use confirmed registered checkpoints from the current run; preserve the original baseline and retained saves. Save verification results separately before restoring. After confirmed loading read state overview, unit list, city list, then pending; check transport_unknown too before dependent writes or exit. Do not end another turn just to clear a restored queue."

SHORT_HELP = {
    ("game", "plan"): "Example: game plan --focus tech --nodes 2000. Reads fresh facts (research by default). See the plan field for model-relative bounds, exclusions and warnings. By default earlier completion scores higher. No win guarantee. A blocked or empty comparison is not a recommendation.",
    ("city", "list"): f"{_CF} {_EC}", ("empire", "cities"): f"{_CF} {_EC}",
    ("unit", "list"): _EC, ("unit", "move"): _EC,
    ("map", "area"): "Yields are GameCore_Tuner Plot:GetYield, retaining native decimals and negative values. InGame city workforce is a different context; causes of integer differences, modifier completeness and native data age are unverified. Within a yield block F/P zeros are explicit and omitted G/S/C/Fa=0; no yield block=unknown.",
    ("government", "list"): _GW, ("government", "change"): _GW,
    ("unit", "combat-preview"): "Native strength and damage estimates for melee, ranged, bombard and eligible AIR attacks. AIR requires native target eligibility. Theological combat is unsupported. Runtime preflight may refuse before CanStartOperation: refusal is not proof the engine forbids combat. Missing data stays unknown; estimates do not guarantee actual damage or survival. No attack or pending confirmation is submitted. For a read-only comparison check public HP/MP/positions, resources, queues and pending before/after; hidden state/RNG is not proven unchanged.",
    ("save", "reload"): f"Responsive active-game reload returns through the menu; it discards unsaved changes. {_RC}",
    ("save", "load"): f"Menu-only load does not leave an active game. Explicit --source-run/--sha256 is the authorized historical-test exception and creates a new run. {_RC}",
    ("save", "menu-load"): f"Menu-only confirmed-checkpoint load. {_RC}",
    ("save", "load-index"): f"Index must identify a confirmed checkpoint in the latest save listing. {_RC}",
    ("game", "restart-run"): "Defaults to a static preview. Use --execute only with explicit current-task authorization to abandon the old run. The new run starts after verified loading; old effects remain unknown.",
    ("game", "recover"): f"Only explicit authorized fault recovery restarts the game; a slow turn alone is not authorization. {_RC}",
}


@dataclass(frozen=True)
class Intent: tool: str; arguments: dict; dry_run: bool = False; execute: bool = False; changes: bool = False; since: str | None = None; preferences: dict | None = None; spy_view: str | None = None
class HelpRequested(Exception):
    def __init__(self, document): self.document = document

S, _COORDS = argparse.SUPPRESS, ("__coords__",)
def _A(*names, **kwargs): return names, kwargs
def _E(name): return _A(name, type=int, help="Native ID from this session's current state query")
def _XOR(*specs, required=True): return ("__xor__", required, specs)
def _ACT(tool, action): return ("__act__", tool, action)
def _R(section, **kw): return ("__report__", section, kw)
def _ua(name, desc=None):
    act = name.replace("-", "_")
    return (name, "unit_action", desc or f"Explicitly {name} with one unit through the existing Runtime.", (_E("unit_id"), _ACT("unit_action", act)), {"action": act})
def _map_search_args():
    from civ_mcp.lua.public_reports import MAP_KINDS
    return (_A("search_kind", choices=sorted(MAP_KINDS)), _A("--query", default="", help="Localized name or native resource type fragment"),
            _A("--view", choices=("brief", "structured"), default="brief", help="brief shares repeated scope once; structured retains the full native report"))
def _research_search_args():
    from civ_mcp.research_catalog import ALIASES, FILTERS
    return (_A("query", nargs="?", default=""), _A("--filter", dest="filters", choices=tuple(FILTERS) + tuple(ALIASES), action="append", default=None),
            _A("--match", choices=("any", "all"), default="any"), _A("--limit", type=int, default=20), _A("--offset", type=int, default=0))
def _research_cmds(group):
    return (("status", "get_tech_civics", "Read current research, civic progress and available live choices."),
            ("set", "set_research", "Select one currently available research target.", (_A("tech_or_civic"),), {"category": "tech" if group == "technology" else "civic"}),
            ("search", "search_research", "Search cached names, unlocks and positive effect associations; no live eligibility claim.", _research_search_args, {"kind": group}))


_EU, _ECID, _EP = _E("unit_id"), _E("city_id"), _E("other_player_id")
_VIEW3, _LEVEL4 = ("brief", "structured", "evidence"), ("summary", "brief", "rule", "evidence")
_SAVE_HELP = "Exact save name; keep baselines and retained checkpoints unchanged"
_EXTRA_ACTS = ("cancel-move", "pillage", "excavate", "found-city", "repair", "remove-improvement", "remove-feature", "build-route",
               "repair-route", "clear-contamination", "district-production", "building-production", "wonder-production", "harvest-resource", "plant-forest",
               "automate", "alert", "sleep", "wake", "delete", "activate", "sacrifice-charges", "spread-religion", "launch-inquisition",
               "condemn-heretic", "remove-heresy", "trade-route", "teleport", "religious-attack")
_DISTRICT_PURCHASE_ARGS = (_ECID, _A("district_type", help="Native DISTRICT_* type"), _A("--x", type=int, required=True),
                           _A("--y", type=int, required=True), _A("--yield", dest="yield_type", choices=("YIELD_GOLD", "YIELD_FAITH"), default="YIELD_GOLD"))
_TRADE_PROPOSE_ARGS = (_EP, _A("--mode", choices=("test", "send"), action="append", default=S, help="Required for captive trades. Other trades default to send."),
    *(x for side in ("offer", "request") for x in (
        _A(f"--{side}-captive", type=int, action="append", default=S, metavar="NAME_INDEX",
           help=("Return their spy" if side == "offer" else "Ask for our spy back") + " by name index from trade options (one per side)."),
        *(_A(f"--{side}-{f.replace('_', '-')}", dest=f"{side}_{f}", type=int, default=0) for f in ("gold", "gold_per_turn", "favor")),
        _A(f"--{side}-resources", dest=f"{side}_resources", default="", help="Comma-separated resources with optional quantity, e.g. RESOURCE_OIL:5,RESOURCE_JADE. Defaults to one each. Check trade options for limits."), _A(f"--{side}-open-borders", dest=f"{side}_open_borders", action="store_true"))),
    _A("--joint-war-target", type=int, default=S), _A("--joint-war-type", type=int, default=S))

_DECISION_INPUTS = (
    _A("--include", nargs="+", choices=("research", "diplomacy", "trade", "spies", "envoys", "congress"), default=S),
    _A("--city", dest="city_ids", nargs="+", type=int, default=S, help="Native owned city IDs whose production choices to include"),
)
_PLAN_ARGS = (*_DECISION_INPUTS,
    _A("--focus", default=S, help="Compare one group: tech, civic, city:ID or unit:ID. A focused city is included automatically."),
    _A("--option", dest="options", action="append", default=S, help="Restrict --focus to an exact choice ID (repeatable)."),
    _A("--nodes", type=int, default=S, help="Shared search budget in edges (default 20000)."),
    _A("--preferences", default="{}", help="Inline JSON object with horizon, values, reserve or other turn preferences."),
)

_SPECS: dict[str, tuple] = {
    "unit": (("list", "get_units", "List current units and native IDs."),
             ("combat-preview", "get_combat_preview", "Read native strength/damage estimates and Runtime current-turn preflight; never attack or confirm pending.",
              (_EU, _A("target_x", type=int), _A("target_y", type=int),
               _A("--immortal-melee", action="store_true", default=S, help="Preview a Persian Immortal's melee order instead of its shot"),
               _A("--dry-run", action="store_true", help="Validate schema only; do not query native eligibility or simulate combat"))),
             _ua("move", "Move one unit to a queried coordinate."), _ua("rebase", "Rebase one aircraft to a native eligible city, airfield or carrier."),
             ("air-targets", "get_air_targets", "Read current native destinations, per-plot permissions and intercept activity.",
              (_EU, _A("action", choices=(*AIR_ACTIONS, "rebase"), type=lambda v: v.replace("-", "_")))),
             _ua("airlift", "Airlift a land unit to an eligible plot."),
             _ua("paradrop", "Paradrop a unit onto an eligible plot."),
             _ua("move-jump", "Jump a Giant Death Robot to an eligible plot."),
             _ua("deploy", "Deploy an aircraft and confirm interception on the target plot."),
             _ua("air-patrol", "Deploy an aircraft on intercept patrol. Uses the same native operation as deploy."),
             _ua("return-to-base", "Return a patrolling aircraft to the selected eligible base and confirm stationing."),
             *(_ua(key.replace("_", "-"), "Sacrifice an adjacent owned combat unit during Appease the Gods." if key == "soothsayer_sacrifice" else None)
               for key in MODE_ACTIONS),
             ("action", "unit_action", "Issue one explicit native unit action; prefer a specific unit subcommand when available.",
              (_EU, _A("action", help="Native action name; specific unit subcommands cover the common supported actions"), _COORDS, _A("--improvement", default=S, help="Improvement ID for construction"))),
             ("wmd-status", "get_wmd_status", "Read owned device counts, supported units and silo plots. Target permission is checked on submission."),
             *(_ua(action.replace("_", "-"), f"Explicit {action} on a visible plot. Consumes one device. No new wars.") for action in WMD_TYPES),
             _ua("religious-heal", "Spend a Guru charge to heal self and adjacent friendly religious units. No target coordinates."),
             ("coastal-raid-targets", "get_coastal_raid_targets", "List visible native raid targets for this unit without starting a war.", (_EU,)),
             _ua("coastal-raid", "Raid a visible target from coastal-raid-targets. Confirm the effect before another order."),
             _ua("pillage-route", "Pillage the enemy road on the current tile and confirm road damage."),
             _ua("air-pillage", "Strike a visible, unoccupied hostile improvement or district listed for air_pillage."),
             _ua("priority-target", "Use the native priority command to attack a visible support unit on a native priority target tile."),
             _ua("immortal-melee", "Order a Persian Immortal to attack in melee. Use attack to shoot."),
             _ua("attack", "Attack a visible hostile unit or city; city combat confirms defense damage or capture."),
             *((n, "unit_action", f"{n.capitalize()} one unit." if n != "heal" else "Fortify one unit until healed.", (_EU, _ACT("unit_action", n)), {"action": n}) for n in ("skip", "fortify", "heal")),
             _ua("improve", "Build on the unit's tile, or supply --x and --y for adjacent construction such as a mountain tunnel."),
             _ua("cancel-explore", "Stop a Scout's verified auto-exploration without a queued destination. Use the full unit ID."),
             _ua("designate-park", "Designate a National Park from a current legal candidate on this tile."),
             ("skip-remaining", "skip_remaining_units", "Skip current ready units; preserve standing orders and inspect each native outcome."),
             ("status", "get_unit_status", "Read active abilities, charges, lifespan, combat and movement for one unit.", (_EU,)),
             _ua("convert-barbarians", "Spend one Apostle charge with Heathen Conversion to convert adjacent barbarians."),
             ("promotions", "get_unit_promotions", "Read this unit's native promotion options.", (_EU,)),
             ("promote", "promote_unit", "Choose one promotion returned by unit promotions.", (_EU, _A("promotion_type", help="Native promotion type from unit promotions"))),
             ("naming", "get_unit_naming", "Read a military unit's current name, level and native naming permission.", (_EU,)),
             ("name", "name_unit", "Name or rename a military unit if permitted. Check unit naming first. An exact match does not submit a command.",
              (_EU, _A("name", help="Up to 48 printable characters. Quote names containing spaces."))),
             ("name-rock-band", "name_rock_band", "Give a rock band a custom name when permitted. Promotion is separate.",
              (_EU, _A("band_name", help="Up to 48 characters. Quote names containing spaces."))),
             ("upgrade", "upgrade_unit", "Upgrade this unit; costs gold/resources and movement.", (_EU,)),
             ("path", "get_pathing_estimate", "Estimate a path to a queried coordinate; does not move the unit.", (_EU, _A("target_x", type=int), _A("target_y", type=int))),
             ("tasks", "get_builder_tasks", "Read builder tasks and current improvements."),
             *(_ua(n, "Permanently disband this unit; native removal must be confirmed." if n == "delete" else None) for n in _EXTRA_ACTS),
             ("rock-band", "get_rock_band_status", "Read level, album sales, native venue hints and current concert permission.", (_EU,)),
             _ua("evangelize-belief", "Consume an Apostle to earn one belief slot. Choose the belief separately."),
             _ua("concert", "Perform here with a Rock Band. The band can disband."),
             _ua("sacrifice-to-gdr","Consume the selected donor to grant a promotion to the specified crippled robot."),
             _ua("crippled-gdr-melee","Make a melee attack with a crippled robot."),
             ("scenario-actions", "get_scenario_unit_actions", "Read native scenario commands and their permitted targets.", (_EU,)),
             *(_ua(n.replace("_", "-"), f"Run {n} in its scenario. Inspect unit scenario-actions first.") for n in SCENARIO_COMMANDS),
             ("artifact-choices", "get_artifact_choices", "Read the next choice, archaeologists, home museum capacity, current excavation eligibility and revealed highlights. No submission or confirmation."),
             ("choose-artifact", "choose_artifact", "Choose a player for the pending artifact or heroic symbol. Checks the new museum or monument slot.", (_EU, _A("artifact_index", type=int), _A("player_id", type=int))),
             ("mode-actions", "get_mode_actions", "Read native special commands and targets for this unit. Submission rechecks the actor, target and mode conditions.", (_EU,)),
             ("formations", "get_unit_formations", "Read escort/military formation state and native eligible target IDs.", (_EU,)),
             *((n, "set_unit_formation", "Merge two eligible units into a corps/army; consumes one unit." if n in {"corps", "army"} else "Link or unlink an escort formation; preserves the units.",
                (_EU, *(() if n == "unlink" else (_E("target_unit_id"),))), {"action": n}) for n in ("link", "unlink", "corps", "army"))),
    "city": (("list", "get_cities", "Read owned city IDs/status and each city's native majority religion; pressure is separate."),
             ("heroes", "get_heroes", "Read discovered Heroes, devotion projects and origin-city faith recalls. Use city set-production for PROJECT and city buy for UNIT with --yield YIELD_FAITH.", (_ECID,)),
             ("workforce", "get_city_workforce", "Read native working/locked citizens, plot capacity and yields for one city; no assignments.", (_ECID, _A("--view", choices=_VIEW3, default=S))),
             *((n, t, d, (_A("city_id", nargs="?", type=int), _A("--view", choices=_VIEW3, default=S))) for n, t, d in (
                 ("growth", "get_city_growth", "Explain native growth turns, housing/amenities and modifier units; no city ID reads all owned cities."),
                 ("yields", "get_city_yields", "Read native district and building yields, power bonuses and current Rationalism conditions; no city ID reads all owned cities."))),
             ("production", "get_city_production", "Read production, project limits, purchase quotes and eligibility. Filter by type and ID for rule prerequisites.", (_ECID, _A("--item-type", choices=("UNIT", "BUILDING", "DISTRICT", "PROJECT"), default=S), _A("--item", dest="item_name", default=S, help="Inspect this exact item, including currently unavailable items; pair with --item-type"), _A("--view", choices=("brief", "structured"), default=S))),
             ("formation-production", "get_formation_production", "Read native training and purchase quotes for one UNIT_* and its formations.", (_ECID, _A("unit_type"))),
             ("train-formation", "train_formation", "Replace the queue head for production, or spend gold or faith immediately.", (_ECID, _A("unit_type"), _A("formation", choices=("corps", "army", "fleet", "armada")), _A("method", choices=("production", "gold", "faith")))),
             ("queue", "get_city_queue", "Read this city's orders with one-based positions and a revision.", (_ECID,)),
             *(("queue-"+action, "edit_city_queue", hint, (_ECID, *args, _A("--expect", dest="expected", required=True,
                help="Exact revision from city queue before this edit")), {"action": action}) for action, hint, args in (
                 ("append", "Add one order at the end.", (_A("item_name"), _COORDS)),
                 ("replace", "Replace exactly one order by position.", (_A("position", type=int), _A("item_name"), _COORDS)),
                 ("move", "Move an order to its final position.", (_A("position", type=int), _A("destination", type=int))),
                 ("swap", "Exchange two positions.", (_A("position", type=int), _A("destination", type=int))),
                 ("remove", "Remove exactly one order by position.", (_A("position", type=int),)))),
             ("set-production", "set_city_production", "Choose one item for an empty or single-order queue. For longer queues use city queue-replace.", (_ECID, _A("item_type", choices=("UNIT", "BUILDING", "DISTRICT", "PROJECT")), _A("item_name", help="Native item ID from city production"), _COORDS)),
             ("attack", "city_action", "Fire once at a visible target; requires eligible city defenses.", (_ECID, _ACT("city_action", "attack")), {"action": "attack"}),
             ("silo-strike", "silo_strike", "Use the specified city and silo plot for one explicit strike. No new wars.",
              (_ECID, _A("source_x", type=int), _A("source_y", type=int), _A("action", choices=tuple(WMD_TYPES)), _A("target_x", type=int), _A("target_y", type=int))),
             ("decision", "city_action", "Explicitly keep, reject, raze or liberate a city with a current native decision.", (_ECID, _A("action", choices=tuple(n for n in CITY_ACTIONS if n != "attack")))),
             ("district", "get_district_advisor", "Read native district placement candidates and adjacency.", (_ECID, _A("district_type", help="Native district type, for example DISTRICT_CAMPUS"))),
             ("district-quote", "get_district_purchase_quote", "Check a district's plot, prerequisites, currency, native permission and cost.", _DISTRICT_PURCHASE_ARGS),
             ("district-purchase", "purchase_district", "Spend gold or faith on a district at this city's exact plot. Repeat only while pending to confirm.", _DISTRICT_PURCHASE_ARGS),
             ("focus", "set_city_focus", "Change citizen yield priority; default clears focus.", (_ECID, _A("focus", choices=("food", "production", "gold", "science", "culture", "faith", "default")))),
             ("buy", "purchase_item", "Purchase an item immediately; spends gold or faith.", (_ECID, _A("item_type", choices=("UNIT", "BUILDING")), _A("item_name", help="Native item ID from city production"), _A("--yield", dest="yield_type", choices=("YIELD_GOLD", "YIELD_FAITH"), default="YIELD_GOLD"))),
             ("wonder", "get_wonder_advisor", "Read native placement candidates for one wonder.", (_ECID, _A("wonder_name"))),
             ("tiles", "get_purchasable_tiles", "Read purchasable tiles and native gold costs.", (_ECID,)),
             ("buy-tile", "purchase_tile", "Buy a currently purchasable tile with gold.", (_ECID, _A("x", type=int), _A("y", type=int)))),
    "research": (("show", "get_tech_civics", "Read available and current technologies/civics."), ("set", "set_research", "Choose a technology or civic.", (_A("tech_or_civic", help="Native technology/civic ID from research show"), _A("--category", choices=("tech", "civic"), default="tech")))),
    "turn": (("status", "get_turn_status", "Read native turn phase and pending diagnostics."), ("end", "end_turn", "Submit or confirm exactly one turn request; no blocker auto-resolution.")),
    "save": (("list", "list_saves", "List saves; the filesystem fallback currently scans Single, not Hotseat."),
             ("create", "save_game", "Save to an independent name; existing ordinary files may be overwritten.", (_A("save_name", help=_SAVE_HELP),)),
             ("reload", "reload_game_save", "Return to menu and load a verified save; discards unsaved changes.", (_A("save_name", help=_SAVE_HELP),)),
             ("load", "load_game_save", "Load a verified save from the main menu; does not exit an active game.", (_A("save_name", help=_SAVE_HELP), _A("--source-run", dest="source_run_id", default=S, help="Explicit authorized historical test: original registered run ID; requires --sha256"), _A("--sha256", dest="expected_sha256", default=S, help="Exact historical checkpoint fingerprint; requires --source-run; starts a new test run"))),
             ("load-index", "load_save", "Load a confirmed checkpoint from the latest save listing.", (_A("save_index", type=int),)), ("menu-load", "load_save_from_menu", "Load an explicit confirmed checkpoint through native FrontEnd.", (_A("save_name"),))),
    "knowledge": (("search", "search_knowledge", "Search rules by name or native ID; quote queries containing spaces.", (_A("query"), _A("--topic", default=S, help="Knowledge topic; validated against the real tool schema"), _A("--limit", type=int, default=5, help="Maximum results (1..20); default 5"), _A("--view", choices=("brief", "evidence"), default="brief", help="brief retains results and references environment catalogs; evidence expands the full profile"))), ("show", "get_knowledge", "Read one static entry; does not establish game eligibility.", (_A("entry_id"), _A("--level", choices=_LEVEL4, default="summary"))),
                  ("read", "get_knowledge", "Read the rule field directory or one complete field, e.g. traits or prerequisites.", (_A("entry_id"), _A("section", nargs="?", default="*")), {"level": "rule"})),
    "map": (("strategic", "get_strategic_map", "Read the visible strategic map; hidden information stays unknown."), ("area", "get_map_area", "Read known terrain and GameCore plot yields; decimals/unknown stay distinct. Radius 1..4.", (_A("center_x", type=int), _A("center_y", type=int), _A("--radius", type=int, choices=range(1, 5), default=2))),
            ("settle", "get_settle_advisor", "Read settlement candidates for a currently queried settler.", (_EU,)), ("settle-global", "get_global_settle_advisor", "Read unranked settlement terrain candidates with explicit pages and optional region.", tuple(_A(f, type=int, default=S) for f in ("--limit", "--offset", "--center-x", "--center-y", "--radius"))),
            ("search", _R("map-search"), "Locate visible villages and revealed, resource-visible deposits/sites.", _map_search_args)),
    "victory": (("show", "get_victory_progress", "Read victory progress; hidden rival facts remain unknown."),),
    "policy": (("show", "get_policies", "Read policy change restrictions and current candidates; inspect one unavailable card with --policy.", (_A("--policy", dest="policy_type", default=S),)), ("set", "set_policies", "Assign explicit SLOT=POLICY_ID pairs; a changed plan must fill every final slot. Omitted slots stay unchanged.", (_A("assignments", nargs="+", help="Use current slot numbers and eligible cards from policy show. Separate pairs by spaces or commas. NONE may not leave an empty changed plan."),))),
    "city-state": (("list", "get_city_states", "Read known city-states, player IDs, revealed capital city IDs, envoys and suzerains. Use governor assign TYPE CITY_ID --owner PLAYER_ID for Amani."), ("envoy", "send_envoy", "Send one envoy; consumes one available token when confirmed.", (_A("player_id", type=int, help="City-state player ID from city-state list"),)),
        ("keep", "keep_envoys", "Acknowledge the current envoy reminder and retain all remaining tokens.", (_A("expected_tokens", type=int, help="Remaining balance from city-state list"),))),
    "governor": (("list", "get_governors", "Read native eligible governor appointments/promotions; expand blocked choices explicitly.", (_A("--include-ineligible", action="store_true", default=S),)),
        ("review", "review_governor_idle", "Acknowledge an idle reminder, or explicitly keep available titles during a governor opportunity.", (_A("--keep-titles", dest="expected_titles", type=int, default=S, help="Available title balance from governor list. Only for the opportunity reminder."),)),
        ("appoint", "appoint_governor", "Appoint one governor; spends an available title.", (_A("governor_type", help="Native governor type from governor list"),)),
                 ("assign", "assign_governor", "Reassign one appointed governor to an identified city.", (_A("governor_type", help="Native governor type from governor list"), _ECID, _A("--owner", dest="target_owner", type=int, default=S, help="Destination player ID (0..63); omit for the local player"))), ("promote", "promote_governor", "Choose one promotion; spends an available title.", (_A("governor_type", help="Native governor type from governor list"), _A("promotion_type", help="Native governor promotion from governor list")))),
    "congress": (("show", "get_world_congress", "Read native stage and choices; never opens voting or submits votes."), ("open", "open_world_congress", "Explicitly enter a verified native voting stage."), ("votes", "queue_wc_votes", "Register or submit a complete explicit JSON vote plan; unknown never replays.", (_A("votes", help="One quoted JSON array; inspect congress show for native identifiers and costs"),))),
    "notifications": (("show", "get_notifications", "Read notifications; never dismisses popups or chooses responses."),),
    "government": (("show", "get_policies", "Read current government and policy slots."), ("list", _R("governments"), "Read unlocked governments, general permission and current per-target window/refusal reasons."), ("change", "change_government", "Choose an unlocked government explicitly.", (_A("government_type"),))),
    "religion": (("show", "get_religion_defense", "Read religion majority, pressure and visible religious threats."), ("pantheon", "get_pantheon_beliefs", "Read current pantheon, faith threshold and available bonuses."), ("beliefs", "get_religion_beliefs", "Read founded religion and available belief choices."), ("spread", "get_religion_spread", "Read religion breakdown across currently visible cities."), ("choose-pantheon", "choose_pantheon", "Choose one available pantheon bonus; native eligibility required.", (_A("belief_type"),)), ("add-belief", "add_belief", "Fill one earned slot with an explicitly selected belief.", (_A("belief_type"),)), ("found", "found_religion", "Found a religion using explicitly selected native religion and belief IDs.", (_A("religion_type"), _A("follower_belief"), _A("founder_belief", help="Founder, Enhancer or Worship belief"), _A("--custom-name", default=S, help="Name for a custom religion icon")))),
    "great-person": (("history", _R("great-people-history", player=True), "Read native past recruitment; currency/payment may be unknown."), ("list", "get_great_people", "Read current Great People; optionally inspect one individual/class with complete timeline coverage.", (_A("--individual", dest="individual_id", type=int, default=S), _A("--class", dest="class_type", default=S))),
                     ("advisor", "get_gp_advisor", "Read native activation-city suggestions for a Great Person unit.", (_E("unit_index"),)), *((n, t, "Explicitly select one current Great Person; Runtime retains unknown outcomes.", (_E("individual_id"), *(_A("--currency", choices=("gold", "faith"), default="gold"),)) if n == "buy" else (_E("individual_id"),)) for n, t in (("recruit", "recruit_great_person"), ("buy", "patronize_great_person"), ("reject", "reject_great_person")))),
    "empire": (("resources", "get_empire_resources", "Read known resource stocks, accumulation and consumption."), ("cities", "get_cities", "Read owned city status and each city's native majority religion; alias of city list."), ("show", _R("empire", pagination=False), "Read per-turn science/culture/faith/gold, favor and available envoys."), ("gossip", _R("gossip", since=True, player=True), "Read only native visible gossip about encountered civilizations.")),
    "era": (("show", "get_game_overview", "Read current era, age, era score and next-era thresholds."), ("dedications", "get_dedications", "Read current selectable dedication bonuses."), ("choose", "choose_dedication", "Choose an index returned by era dedications.", (_A("dedication_index", type=int),))),
    "ranking": (("show", "get_victory_progress", "Read public score, science, culture, domination, religion and diplomacy progress."),),
    "civilization": (("list", "get_diplomacy", "Read encountered civilizations, leaders and current relationships."), ("abilities", "get_knowledge", "Read a cached civilization/leader rule; current activation remains unverified.", (_A("entry_id", help="Civilization/leader ID from current civilization list and knowledge search"), _A("--level", choices=_LEVEL4, default="brief"))), ("show", _R("encountered", pagination=False), "Read an encountered civilization/leader with cached ability rules.", (_E("target_player"),), {"include_rules": True})),
    "technology": _research_cmds("technology"), "civic": _research_cmds("civic"),
    "climate": (("show", _R("climate", pagination=False), "Read native carbon footprint and climate; no physical ppm inference."), ("history", _R("climate-history", since=True), "Read global or revealed-location events, as in the native climate UI.")),
    "history": (("show", _R("history", since=True), "Read local historic moments, descriptions, turns and era score."),),
    "resources": (("global", _R("world-resources", player=True), "Read own stocks and known civilizations' native tradable resources."),),
    "session": (("status", "get_runtime_status", "Read this owner's in-memory pending and process identity; no game access."),),
    "game": (("snapshot", "get_game_snapshot", "Read a consistent current-player snapshot; refuses any pending."), ("launch", "launch_game", "Explicitly launch Civ6; does not choose or load a save."), ("menu", "return_to_main_menu", "Return to the native main menu; keeps the process, never loads or saves."), ("stop", "kill_game", "Explicitly stop Civ6; pending lifecycle gates still apply."),
             ("decision", "get_decision_context", "Read current decision facts in one request; refuses pending and never chooses actions.", (*_DECISION_INPUTS, _A("--view", choices=("brief", "compact", "structured", "changes"), default=S, help="brief: existing reports; compact: shared headings; structured: parsed data; changes: freshly read compact facts with explicit lossless display baseline"), _A("--since", default=S, help="With --view changes only: exact token from the previous decoded display; omitted/mismatched tokens return full current facts"))),
             ("plan", "get_decision_context", "Optionally compare current choices with local mathematical bounds. Read-only, never submits actions.", _PLAN_ARGS, {"view": "structured"}),
             ("recover", "restart_and_load", "Explicit fault recovery: restart Civ6 and load a confirmed checkpoint.", (_A("save_name"),)), ("restart-run", "restart_run", "Start a new run on an original baseline and abandon the old run, including unresolved intents.", (_A("baseline", help="Exact original baseline authorized by the user for this task"),))),
    "diplomacy": (("list", "get_diplomacy", "Read encountered civilizations and native diplomatic actions."), ("pending", "get_pending_diplomacy", "Read current statements and verified response choices."),
                  *((n, t, "Explicit native diplomacy; inspect current options, then retain any unknown request.", (_EP, *extra)) for n, t, extra in (("respond", "respond_to_diplomacy", (_A("response", help="Exact current native choice from diplomacy pending"),)), ("close", "close_diplomacy_session", ()), ("action", "send_diplomatic_action", (_A("action", help="Native action from diplomacy list or trade options"),)), ("peace", "propose_peace", ()), ("alliance", "form_alliance", (_A("--type", dest="alliance_type", choices=("MILITARY", "RESEARCH", "CULTURAL", "ECONOMIC", "RELIGIOUS"), default="MILITARY"),))))),
    "trade": (("pending", "get_pending_trades", "Read incoming terms and their native fingerprint before evaluating/responding."), ("routes", "get_trade_routes", "Read active routes and current route capacity."), ("origins", "get_trade_origins", "List owned cities this trader can transfer to with unit teleport. Recheck destinations after transfer.", (_EU,)), ("destinations", "get_trade_destinations", "Read this trader's currently valid destination coordinates.", (_EU,)), ("options", "get_trade_options", "Read native deal/relationship options for an encountered civilization.", (_EP,)),
              ("respond", "respond_to_trade", "Explicitly accept or reject current verified terms; unknown retains the original terms.", (_EP, _XOR(_A("--accept", dest="accept", action="store_true"), _A("--reject", dest="accept", action="store_false")), _A("--fingerprint", dest="expected_fingerprint", default=S, help="Reviewed fingerprint from trade pending, required with --accept"))),
              ("negotiate", "negotiate_incoming_trade", "Evaluate/edit existing incoming gold entries; never concludes a deal.", (_EP, _A("--fingerprint", dest="expected_fingerprint", required=True), _A("--mode", choices=("inspect", "equalize"), default="inspect"), *(_A(f"--{n.replace('_', '-')}", dest=n, type=int, default=S) for n in ("our_gold", "their_gold", "our_gpt", "their_gpt")))),
              ("propose", "propose_trade", "Explicitly preview or send a complete AI-country deal; human seats are unsupported.", _TRADE_PROPOSE_ARGS)),
    "spy": (("list", "get_spies", "Read spies and their current missions. Use spy status for tracking."),
            ("status", "get_decision_context", "Read the current roster, capacity and latest assignment per spy.",
             (), {"include": ["spies"], "view": "structured", "spy_view": "status"}),
            ("history", "get_decision_context", "Refresh the roster and show observed transitions in this game branch.",
             (), {"include": ["spies"], "view": "structured", "spy_view": "history"}),
            ("plan", "get_decision_context", "Compare listed spy assignments with your estimates. No orders submitted.",
             (_A("--preferences", default="{}", help="JSON keyed by operation with value, success_pct, loss, loss_pct integers"),),
             {"include": ["spies"], "view": "structured", "spy_view": "plan"}),
            ("action", "spy_action", "Explicitly assign a native spy action and destination.", (_EU, _A("action", help="Native mission/action from spy list"), _A("target_x", type=int), _A("target_y", type=int)))),
    "popup": (("dismiss", "dismiss_popup", "Close a verified popup, or read the original close receipt when pending."),),
    "developer": (("lua", "run_lua", "Run arbitrary diagnostic Lua only in an explicitly enabled developer session.", (_A("code"), _A("--context", choices=("gamecore", "ingame", "mainmenu"), default="gamecore"))),),
    "hotseat": (("begin", "begin_hotseat_turn", "Explicitly confirm the bound native human seat's PlayerChange."), ("end", "end_hotseat_turn", "Submit/confirm native handoff for the bound seat; does not use normal end_turn."), ("actions", "hotseat_actions", "Execute a quoted JSON list of independent explicit actions; inspect every receipt.", (_A("actions_json"),))),
}

_REPORT_ROUTES = {
    target[1]: (group, name, target[2])
    for group, commands in _SPECS.items()
    for name, target, *_ in commands
    if isinstance(target, tuple) and target[0] == "__report__"
}


def domain_parser(group: str):
    from civ_mcp.cli import Parser

    class SessionParser(Parser):
        def print_help(self, file=None): raise HelpRequested(self.help_document())
        def error(self, message): raise CommandError("INVALID_DEBUG_ARGUMENT", message, hint=f"In this debug session run {self.prog} --help, then correct the reported argument.")

    root = SessionParser(prog=group, description=GROUPS[group], epilog="Foreground session command; retains the same MCP process. Use help TOPIC COMMAND or TOPIC COMMAND --help.")
    sub = root.add_subparsers(required=True)

    def add_specs(target, specs):
        for item in specs:
            if item[0] == "__coords__":
                add_specs(target, (_A("--x", dest="target_x", type=int, default=S, help="Target X; requires --y"), _A("--y", dest="target_y", type=int, default=S, help="Target Y; requires --x")))
            elif item[0] == "__xor__": add_specs(target.add_mutually_exclusive_group(required=item[1]), item[2])
            elif item[0] == "__act__":
                spec = (UNIT_ACTIONS if item[1] == "unit_action" else CITY_ACTIONS)[item[2]]
                for f in spec.required: target.add_argument(f, **({"type": int} if f.startswith("target_") else {}))
                if item[2] == "improve": add_specs(target, (_COORDS,))
                elif spec.optional_coordinates:
                    for f in ("target_x", "target_y"): target.add_argument(f, type=int, nargs="?", help="Expected visible city coordinate; supply both coordinates")
            else: target.add_argument(*item[0], **item[1])

    for name, target, desc, *rest in _SPECS[group]:
        args_spec = rest[0]() if rest and callable(rest[0]) else (rest[0] if rest else ())
        is_report = isinstance(target, tuple) and target[0] == "__report__"
        tool = "get_public_report" if is_report else target
        mutation = not operation(tool).readonly
        notes = ("Query current state first. Preview with --dry-run; actual execution sends once through Runtime. Unknown outcomes require inspection of pending, never automatic replay."
                 if mutation else "Returns a JSONL tool_result event; explicit CLI display options may losslessly project its text. The original MCP response remains in evidence.")
        child = sub.add_parser(name, help=desc, description=desc, epilog=" ".join(filter(None, (notes, SHORT_HELP.get((group, name))))))
        child.set_defaults(tool=tool, **(rest[1] if len(rest) > 1 else {}))
        if mutation:
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--dry-run", action="store_true", help="Validate schema and emit a plan; never send the target tool")
            mode.add_argument("--execute", action="store_true", help="Explicitly authorize static preview followed by one call; Runtime still checks pending and game rules, never retries")
        if is_report:
            _, section, kw = target; child.set_defaults(section=section)
            if kw.get("pagination", True): child.add_argument("--limit", type=int, default=50); child.add_argument("--offset", type=int, default=0)
            if kw.get("since"): child.add_argument("--since-turn", dest="since_turn", type=int, default=0)
            if kw.get("player"): child.add_argument("--player", dest="target_player", type=int, default=-1)
        add_specs(child, args_spec)
    return root


def public_report_retry_command(section: str, *, target_player: int, limit: int, offset: int, since_turn: int, search_kind: str, query: str, view: str) -> str:
    if section == "encountered" and target_player < 0:
        return "civilization list"
    route = _REPORT_ROUTES.get(section)
    if route is None:
        return "help"
    group, name, options = route
    words = [group, name]
    if section == "map-search": words += [search_kind, f"--query={query}", "--view", view]
    elif section == "encountered": words.append(str(target_player))
    if options.get("pagination", True): words += ["--limit", str(limit), "--offset", str(offset)]
    if options.get("since") and since_turn: words += ["--since-turn", str(since_turn)]
    if options.get("player") and target_player >= 0: words += ["--player", str(target_player)]
    return shlex.join(words)


def _plan_inputs(values: dict) -> dict:
    """Keep solver controls local. Collect the facts needed by each requested group."""
    from civ_mcp.devtools.debug import strict_json

    config = strict_json(values.pop("preferences"))
    for key, flag in (("focus", "--focus"), ("options", "--option"), ("nodes", "--nodes")):
        if key in config:
            raise CommandError("INVALID_DEBUG_ARGUMENT", f"Use {flag} outside --preferences")
        if key in values:
            config[key] = values.pop(key)
    focus = config.get("focus")
    if "options" in config and not focus:
        raise CommandError("INVALID_DEBUG_ARGUMENT", "--option requires --focus")
    if config.get("nodes", 1) < 1:
        raise CommandError("INVALID_DEBUG_ARGUMENT", "--nodes must be positive")
    include = values.setdefault("include", ["research"])
    if focus in ("tech", "civic"):
        if "research" not in include:
            include.append("research")
    elif focus is not None:
        kind, _, raw_id = focus.partition(":")
        try:
            entity_id = int(raw_id)
        except ValueError:
            entity_id = -1
        if kind not in ("city", "unit") or entity_id < 0 or str(entity_id) != raw_id:
            raise CommandError("INVALID_DEBUG_ARGUMENT", "Use --focus tech, civic, city:ID or unit:ID")
        if kind == "city" and entity_id not in values.setdefault("city_ids", []):
            values["city_ids"].append(entity_id)
    if values.get("city_ids"):
        for roster in ("trade", "spies"):
            if roster not in include:
                include.append(roster)
    return config


def parse_command(line: str) -> Intent:
    try: words = shlex.split(line)
    except ValueError as exc: raise CommandError("INVALID_DEBUG_ARGUMENT", str(exc), hint="Close the quoted argument; use double quotes around names with spaces. No shell expansion is performed.") from exc
    # 可选位置参数用 None 表示缺省，避免 argparse 把字符串哨兵交给 int 转换。
    values = vars(domain_parser(words[0]).parse_args(words[1:]))
    for key in ("city_id", "target_x", "target_y"):
        if key in values and values[key] is None:
            del values[key]
    tool, dry_run, execute = values.pop("tool"), values.pop("dry_run", False), values.pop("execute", False)
    if tool == "restart_run": dry_run, values["abandon_current_run"] = not execute, True
    spy_view = values.pop("spy_view", None)
    changes, since, preferences = False, None, None
    if tool == "get_decision_context":
        changes, since = values.get("view") == "changes", values.pop("since", None)
        if since is not None and not changes: raise CommandError("INVALID_DEBUG_ARGUMENT", "--since requires --view changes")
        if changes: values["view"] = "compact"
        if spy_view == "plan":
            from civ_mcp.devtools.debug import strict_json
            from civ_mcp.spy_advice import validate_preferences
            preferences = strict_json(values.pop("preferences"))
            try:
                validate_preferences(preferences)
            except ValueError as exc:
                raise CommandError("INVALID_DEBUG_ARGUMENT", str(exc)) from exc
        elif "preferences" in values:
            preferences = _plan_inputs(values)
    if tool == "propose_trade":
        captives = ("offer_captive", "request_captive")
        if any(key in values for key in captives):
            for key in (*captives, "mode"):
                if key in values:
                    if len(values[key]) != 1:
                        raise CommandError("INVALID_DEBUG_ARGUMENT", f"Specify --{key.replace('_', '-')} at most once.")
                    values[key] = values[key][0]
        else:
            values["mode"] = values.get("mode", ["send"])[-1]
    if issues := validate_arguments(tool, values):
        raise CommandError("INVALID_DEBUG_ARGUMENT", issues[0]["message"], hint=f"Use {words[0]} COMMAND --help and correct the fields in details.issues.", details={"tool": tool, "issues": issues})
    if ("target_x" in values) != ("target_y" in values):
        raise CommandError("INVALID_DEBUG_ARGUMENT", "Target coordinates must include both --x and --y", hint=f"Use {words[0]} COMMAND --help and supply both coordinates or neither.")
    if tool == "set_policies":
        try:
            assignments = parse_policy_assignments(" ".join(values["assignments"]))
        except ValueError as exc:
            raise CommandError("INVALID_DEBUG_ARGUMENT", str(exc), hint="Assign each policy slot only once using SLOT=POLICY_ID.") from exc
        values["assignments"] = ",".join(f"{slot}={policy}" for slot, policy in assignments.items())
    if tool == "patronize_great_person": values["yield_type"] = "YIELD_" + values.pop("currency").upper()
    return Intent(tool, values, dry_run, execute, changes, since, preferences, spy_view)
