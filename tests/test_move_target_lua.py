"""Move target decisions through GameState and real Lua, with an isolated engine."""
from civ_api import patch_runtime

import asyncio

import pytest

from civ_api import GameState
from test_action_lua_execution import MovementConn


class TargetMovementConn(MovementConn):
    def __init__(self):
        super().__init__()
        self.lose_observation = False
        self.lua.execute('''
can_target, war, perform_move = false, false, true
checks, target_checks = {}, 0
UnitOperationTypes.PARAM_MODIFIERS=4
UnitOperationMoveModifiers={NONE=0, ATTACK=16,MOVE_IGNORE_UNEXPLORED_DESTINATION=16384}
unit.GetMovesRemaining=function() return 3 end
unit.GetMovementMovesRemaining=function() return 3 end
Players[0].GetDiplomacy=function() return {
    IsAtWarWith=function(_, owner) return war end,
} end
UnitManager.CanStartOperation=function(u, operation, exclusions, params)
    assert(u==unit and operation==UnitOperationTypes.MOVE_TO and exclusions==nil)
    if type(params)~="table" then return true end
    target_checks=target_checks+1
    checked_params=params
    table.insert(checks,{x=params[2],y=params[3],modifiers=params[4]})
    return can_target
end
UnitManager.RequestOperation=function(u, operation, params)
    submissions=submissions+1
    submitted_params=params
    if perform_move then
        x,y=params[2],params[3]
        Events.UnitOperationSegmentComplete.Fire(0,u:GetID())
    end
end
''')


def run(awaitable):
    return asyncio.run(awaitable)


@pytest.fixture
def short_confirmation(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", 0.015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", 0.001)


@pytest.mark.parametrize("allowed", [True, False])
def test_naval_move_to_land_escort_requires_native_path_and_target_permission(allowed):
    conn = TargetMovementConn()
    conn.lua.globals().can_target = allowed
    conn.lua.execute("""
GameInfo.Units[1]={UnitType='UNIT_GALLEY',Domain='DOMAIN_SEA',FormationClass='FORMATION_CLASS_NAVAL'}
GameInfo.Units[2]={UnitType='UNIT_WARRIOR',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_LAND_COMBAT'}
local other={GetOwner=function() return 0 end,GetType=function() return 2 end}
Map.GetUnitsAt=function() return {Units=function()
 local seen=false;return function() if not seen then seen=true;return other end end
end} end
""")
    result = run(GameState(conn).move_unit(6, 20, 17))
    assert ("now_at:20,17" if allowed else "CANNOT_MOVE_TARGET") in result
    assert conn.lua.eval("submissions") == int(allowed)


def test_terrain_alone_does_not_explain_an_unconfirmed_naval_move(short_confirmation):
    conn = TargetMovementConn()
    conn.lua.execute("""
GameInfo.Units[1].Domain='DOMAIN_SEA';can_target=true;perform_move=false
local get=Map.GetPlot
Map.GetPlot=function(x,y) local p=get(x,y);p.IsWater=function()return true end;return p end
""")
    state = GameState(conn)
    result = run(state.move_unit(6, 20, 17))
    assert "OUTCOME_UNKNOWN" in result and state.pending_action_summary is not None
    assert "water tile" in result and "Shipbuilding" not in result and "can embark" not in result
    assert conn.lua.eval("submissions") == 1


@pytest.mark.parametrize("owner, at_war, modifier", [(0, False, 16384), (3, False, 16384), (2, True, 16400)])
def test_only_a_native_war_target_adds_attack_and_the_final_parameters_are_validated(owner, at_war, modifier):
    conn = TargetMovementConn()
    conn.lua.globals().war = at_war
    conn.lua.globals().occupant_owner = owner
    conn.lua.execute('''
can_target=true
PlayersVisibility[0].IsUnitVisible=function() return true end
GameInfo.Units[2]={UnitType="UNIT_BUILDER",FormationClass="FORMATION_CLASS_CIVILIAN"}
local occupant={GetOwner=function() return occupant_owner end,GetType=function() return 2 end}
Map.GetUnitsAt=function() return {Units=function()
    local used=false
    return function() if not used then used=true; return occupant end end
end} end
''')
    result = run(GameState(conn).move_unit(6, 20, 17))
    native = conn.lua.globals()
    assert "now_at:20,17" in result
    assert native.target_checks == native.submissions == 1
    check = native.checks[1]
    assert (check.x, check.y, check.modifiers) == (20, 17, modifier)
    assert conn.lua.eval("checked_params==submitted_params")
    assert ("CAPTURE_MOVE" in result) == at_war


def test_unknown_move_in_allied_territory_does_not_invent_a_missing_open_borders_reason(short_confirmation):
    conn = TargetMovementConn()
    conn.lua.execute('''
can_target,perform_move=true,false
Players[3]={IsMajor=function() return true end}
Players[0].GetDiplomacy=function() return {
    IsAtWarWith=function() return false end,
    HasOpenBordersFrom=function() return true end,
} end
plot_owner=3
''')
    state = GameState(conn)
    result = run(state.move_unit(6, 23, 20))
    assert "OUTCOME_UNKNOWN" in result
    assert "foreign territory" in result
    assert "need Open Borders" not in result and "need suzerainty" not in result
    assert state.pending_action_summary is not None
    assert conn.lua.globals().submissions == 1


@pytest.mark.parametrize("setup", [
    'UnitManager.GetMoveToPathEx=nil',
    'UnitManager.GetMoveToPathEx=function() error("path unavailable") end',
    'UnitManager.GetMoveToPathEx=function() return nil end',
    'UnitManager.GetMoveToPathEx=function() return false end',
    'UnitManager.GetMoveToPathEx=function() return {} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={},turns={1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots="unknown",turns={}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={[1]=17019,[3]=17020},turns={[1]=1,[3]=1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={[0]=17019,[1]=17020},turns={[0]=1,[1]=1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020,extra=17021},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17021},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019},turns={1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020.5},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,math.huge},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={1,"2"}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={1,0/0}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={1,math.huge}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={2,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={2,2}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17019,17020},turns={1,1,2}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17019},turns={1,1}} end',
    'UnitManager.GetMoveToPathEx=function() return {plots={17019,17020},turns={1,0}} end',
    'Map.GetPlot=function() return nil end',
    'Map.GetPlotByIndex=function() return nil end',
    'Map.GetPlotByIndex=function() error("missing native plot") end',
    'UI.IsGameCoreBusy=function() return true end',
    'UI.IsGameCoreBusy=function() return nil end',
    'UI.IsGameCoreBusy=function() error("busy state unknown") end',
])
def test_unavailable_or_malformed_native_paths_are_unknown_and_never_submit(setup):
    conn = TargetMovementConn()
    conn.lua.execute('can_target=true; '+setup)
    state = GameState(conn)
    result = run(state.move_unit(6, 20, 17))
    assert result.startswith("Error: PATH_UNKNOWN|"), result
    assert state.pending_action_summary is None
    native=conn.lua.globals()
    assert native.submissions == 0 and native.listenerCount() == 1


@pytest.mark.parametrize("baseline_available", [True, False])
def test_first_move_uses_its_own_visibility_baseline(baseline_available):
    class ExplorationConn(TargetMovementConn):
        async def execute_write(self, code):
            if "MAP_RESOURCE_TYPES|" in code:
                return ["MAP_RESOURCE_TYPES|CIVILIZATION_TEST|42|0|1|2"]
            return await super().execute_write(code)

        async def execute_read(self, code):
            assert 'MOVE_SIGHTINGS_JSON|' in code
            assert self.lua.globals().submissions in (1, 2)
            from test_server import _json_frame
            tiles = [
                ["TILE", 19, 17, "TERRAIN_GRASS", None, None, None, False, False, None, None],
                ["TILE", 20, 17, "TERRAIN_PLAINS", None, "RESOURCE_HORSES", "RESOURCECLASS_STRATEGIC", False, False, None, None],
            ]
            if self.lua.globals().submissions == 2:
                tiles.append(["TILE", 21, 17, "TERRAIN_GRASS", None, None, None, False, False, None, None])
            return _json_frame("MOVE_SIGHTINGS_JSON", tiles) + ["MAP_SCOPE_OK"]

    conn = ExplorationConn()
    conn.lua.globals().baseline_available = baseline_available
    conn.lua.execute("""
can_target=true
baseline_reads=0
Map.GetPlotCount=function()
    baseline_reads=baseline_reads+1
    assert(submissions==0 and baseline_available)
    return 2
end
local getPlot=Map.GetPlotByIndex
Map.GetPlotByIndex=function(index)
    if index<2 then return Map.GetPlot(19+index,17) end
    return getPlot(index)
end
PlayersVisibility[0].IsRevealed=function(_,px,py) return px==19 and py==17 end
""")
    state = GameState(conn)

    result = run(state.move_unit(6, 20, 17))

    assert result.outcome["status"] == "confirmed"
    assert ("Revealed 1 new tiles" in result) is baseline_available
    assert ("Plains [Horses*]" in result) is baseline_available
    assert conn.lua.globals().baseline_reads == 1
    assert conn.lua.globals().submissions == 1

    if baseline_available:
        # Diplomacy revealed a further tile between the two movement commands.
        conn.lua.execute("""
            Map.GetPlotCount=function() baseline_reads=baseline_reads+1; return 3 end
            local old=Map.GetPlotByIndex
            Map.GetPlotByIndex=function(i) if i==2 then return Map.GetPlot(21,17) end return old(i) end
            PlayersVisibility[0].IsRevealed=function() return true end
        """)
        second = run(state.move_unit(6, 19, 17))
        assert second.outcome["status"] == "confirmed" and "Revealed" not in second
        assert conn.lua.globals().baseline_reads == 2


@pytest.mark.parametrize("mover", ["UNIT_ROCK_BAND", "UNIT_BUILDER", "UNIT_RANGER"])
def test_occupied_destination_does_not_recommend_an_impossible_move_or_attack(mover):
    conn = TargetMovementConn()
    conn.lua.globals().mover = mover
    conn.lua.execute("""
can_target=true
GameInfo.Units[1]={UnitType=mover,FormationClass=mover=="UNIT_RANGER" and "FORMATION_CLASS_RECON" or "FORMATION_CLASS_CIVILIAN"}
GameInfo.Units[2]={UnitType='UNIT_RANGER',FormationClass='FORMATION_CLASS_RECON'}
PlayersVisibility[0].IsUnitVisible=function()return true end
local enemy={GetOwner=function()return 63 end,GetType=function()return 2 end}
Map.GetUnitsAt=function()return{Units=function()
 local done=false;return function()if not done then done=true;return enemy end end
end}end
""")
    game = GameState(conn)
    result = run(game.move_unit(6, 20, 17))
    assert 'ENEMY_UNIT_MOVE' in result
    assert "use unit attack" not in result
    async def preview(source):
        conn.rows.clear()
        conn.lua.execute(source)
        return [line for line in conn.rows if line != "---END---"]

    conn.execute_write = preview
    with pytest.raises(ValueError, match="ENEMY_UNIT_MOVE") as error:
        run(game.get_pathing_estimate(6, 20, 17))
    assert "use unit attack" not in str(error.value)
    assert game.pending_action_summary is None and conn.lua.eval('submissions') == 0


@pytest.mark.parametrize("formation_count", [1, 2])
def test_exhausted_escort_member_retains_other_members_movement_option(formation_count):
    conn = TargetMovementConn()
    conn.lua.globals().formation_count = formation_count
    conn.lua.execute("""
unit.GetFormationUnitCount=function() return formation_count end
unit.GetMovesRemaining=function() return 0 end
""")
    message = run(GameState(conn).move_unit(6, 23, 20))
    assert "NO_MOVES" in message
    assert ("another member" in message) == (formation_count > 1)
    assert conn.lua.eval("submissions") == 0
