"""Upgrade hints must use the target already returned by the native command."""
import asyncio
from lupa.lua51 import LuaRuntime
from civ_api import GameState, narrate, server
from test_server import make_ctx


class UpgradeHintConn:
    def __init__(self, patch=""):
        self.lua = LuaRuntime()
        self.rows = []
        self.queries = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
checks,costReads,requests=0,0,0
allowed,target=true,94
unit={GetID=function()return 131073 end,GetType=function()return 21 end,
 GetX=function()return 20 end,GetY=function()return 16 end,GetName=function()return 'Warrior'end,
 GetMovesRemaining=function()return 2 end,GetMaxMoves=function()return 2 end,
 GetMaxDamage=function()return 100 end,GetDamage=function()return 0 end,
 GetBuildCharges=function()return 0 end,GetGreatPerson=function()return nil end,
 GetSpreadCharges=function()return 0 end,GetReligionType=function()return -1 end,
 GetUpgradeCost=function()costReads=costReads+1;return 80 end}
Game={GetWinningTeam=function()return -1 end,GetLocalPlayer=function()return 0 end}
GameInfo={Units={
 [21]={UnitType='UNIT_WARRIOR',Combat=20,UpgradeUnitCollection={{UpgradeUnit='UNIT_SWORDSMAN'}}},
 [94]={UnitType='UNIT_MAN_AT_ARMS'},[0]={UnitType='UNIT_NATIVE_ZERO'}}}
Players={[0]={IsAlive=function()return true end,GetUnits=function()return{Members=function()local done=false;return function()if not done then done=true;return 1,unit end end end}end}}
Locale={Lookup=function(value)return value end}
Map={GetPlotDistance=function()return 99 end}
UnitCommandTypes={UPGRADE=7};UnitCommandResults={UNIT_TYPE=8}
UnitManager={CanStartCommand=function(u,command,ui,results)
 assert(u==unit and command==7 and ui==false and results==true)
 checks=checks+1;return allowed,{[8]=target}
 end,RequestCommand=function()requests=requests+1;error('hint must not submit')end}
''' + patch)

    async def execute_write(self, query, **kwargs):
        self.queries.append(query)
        self.rows.clear()
        self.lua.execute(query)
        return [row for row in self.rows if row != "---END---"]


def read(conn):
    result = asyncio.run(GameState(conn).get_units())
    assert len(result) == 1 and len(conn.queries) == 1
    assert conn.lua.eval("checks") == 1 and conn.lua.eval("requests") == 0
    assert conn.lua.eval("costReads") == 1
    return result[0]


def test_unknown_upgrade_quote_is_distinct_from_explicit_refusal():
    for patch, expected in [("allowed=nil", None), ("unit.GetUpgradeCost=nil", None), ("allowed=false", False)]:
        conn = UpgradeHintConn(patch)
        unit, = asyncio.run(GameState(conn).get_units())
        assert unit.can_upgrade is expected
        for compact in (True, False):
            assert ("upgrade:unknown" in narrate.narrate_units([unit], compact=compact)) == (expected is None)
        assert conn.lua.eval("requests") == 0


def test_roster_distinguishes_passive_anti_air_from_active_offense():
    conn = UpgradeHintConn("GameInfo.Units[21]={UnitType='UNIT_ANTIAIR_GUN',AntiAirCombat=65}")
    unit = read(conn)
    assert unit.base_anti_air_strength == 65 and unit.targets == []
    for compact in (True, False):
        assert "base AA:65" in narrate.narrate_units([unit], compact=compact)


def test_native_zero_reference_is_not_treated_as_absent():
    value = read(UpgradeHintConn("target=0"))
    assert value.upgrade_target == "UNIT_NATIVE_ZERO"


def test_unit_roster_reports_only_native_promotions_available_now():
    conn=UpgradeHintConn("""
UnitCommandTypes.PROMOTE=8;UnitCommandResults.PROMOTIONS='promotions'
GameInfo.UnitPromotions={[3]={Index=3,UnitPromotionType='PROMOTION_BATTLECRY'}}
unit.GetExperience=function()return {HasPromotion=function()return false end}end
local base=UnitManager.CanStartCommand
choices={3};available=true
UnitManager.CanStartCommand=function(u,command,loose,details)
 if command==8 then
  assert(u==unit and loose==false and details==true)
  return available,{promotions=choices}
 end
 return base(u,command,loose,details)
end
""")
    state=GameState(conn)
    assert asyncio.run(state.get_units())[0].needs_promotion is True
    assert "NEEDS PROMOTION" in asyncio.run(server.get_units(make_ctx(game=state)))
    conn.lua.execute('available=false')
    assert asyncio.run(state.get_units())[0].needs_promotion is False
    conn.lua.execute('available=true;choices={}')
    assert asyncio.run(state.get_units())[0].needs_promotion is False
    for choices in ("{3,3}", "{3,77}", "{77}", "{false,3}", "{3,2.5}"):
        conn.lua.execute("choices="+choices)
        assert asyncio.run(state.get_units())[0].needs_promotion is None, choices
        assert "NEEDS PROMOTION" not in asyncio.run(server.get_units(make_ctx(game=state)))
    conn.lua.execute("choices={3};GameInfo.UnitPromotions[3].UnitPromotionType=''")
    assert asyncio.run(state.get_units())[0].needs_promotion is None
    conn.lua.execute('choices=nil')
    assert asyncio.run(state.get_units())[0].needs_promotion is None
    assert conn.lua.eval('requests')==0


def test_spent_great_person_has_zero_remaining_charges_even_when_starting_total_is_three():
    conn=UpgradeHintConn("""
GameInfo.Units[21]={UnitType='UNIT_GREAT_ARTIST'}
local artist={Index=5,ActionCharges=3}
GameInfo.GreatPersonIndividuals=function()
 local seen=false;return function() if not seen then seen=true;return artist end end end
remaining=0
unit.GetGreatPerson=function() return {
 GetIndividual=function() return 5 end,GetActionCharges=function() return remaining end} end
""")
    state=GameState(conn)
    assert asyncio.run(state.get_units())[0].build_charges==0
    assert 'charges:3' not in asyncio.run(server.get_units(make_ctx(game=state)))
    conn.lua.execute('remaining=1')
    assert asyncio.run(state.get_units())[0].build_charges==1
    assert conn.lua.eval('requests')==0


def test_action_charges_are_independent_of_build_charges():
    conn = UpgradeHintConn("""
GameInfo.Units[21].UnitType='UNIT_CULTIST'
remaining=3
unit.GetActionCharges=function() return remaining end
""")
    state = GameState(conn)
    for count in (3, 2, 0):
        conn.lua.globals().remaining = count
        unit, = asyncio.run(state.get_units())
        assert unit.action_charges == count and unit.build_charges == 0
        report = asyncio.run(server.get_units(make_ctx(game=state)))
        assert (f'action charges:{count}' in report) == (count > 0)


def test_terminal_unit_keeps_position_and_health_without_upgrade_or_ready_hint():
    conn = UpgradeHintConn('Game.GetWinningTeam=function()return 0 end')
    unit, = asyncio.run(GameState(conn).get_units())
    assert (unit.unit_id, unit.x, unit.y, unit.health) == (131073, 20, 16, 100)
    assert unit.game_over and unit.ready_to_move is False and not unit.can_upgrade
