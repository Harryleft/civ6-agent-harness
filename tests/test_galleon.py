"""Pirates scenario. Run the public unit action and scan against Lua 5.1 fakes."""
import asyncio

import pytest

from civ_api import GameState, narrate
from test_attack_mode_lua import CandidateAttackConn, state_for
from test_unit_promotion_candidates import PromotionReadConn, observe

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class BoatConn(CandidateAttackConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = self.no_panel = False
        self.lua.execute("""
unitInfo.UnitType='UNIT_GALLEON';unitInfo.Domain='DOMAIN_SEA';unitInfo.RangedCombat=0;unitInfo.Range=0
enemyInfo.UnitType='UNIT_GALLEON';enemyInfo.Domain='DOMAIN_SEA'
Players[2].IsMajor=function() return true end
Players[0].IsTurnActive=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Colony' end}
props={TreasureFleetGoldShip=1,TreasureFleetID=0}
propertyReads=0
enemy.GetProperty=function(_,k) propertyReads=propertyReads+1;return props[k] end
turn=113;Game.GetCurrentGameTurn=function() return turn end
GameConfiguration.IsPaused=function() return false end
crew,submissions=6,0
unit.GetProperty=function(_,k) if k=='Crew' then return crew end end
unit.IsReadyToMove=function()return moves>0 end
""")


@pytest.mark.parametrize("setup,label", [
    ("", "treasure fleet #0"),
    ("props={InfamousPirateID=2,KillInfamyPoints=37}", "infamous pirate #2 (37 infamy)"),
    ("enemy.GetProperty=nil", "role unknown"),
    ("props={TreasureFleetGoldShip=1}", "role unknown"),
    ("props={TreasureFleetGoldShip=1,TreasureFleetID=3,InfamousPirateID=2,KillInfamyPoints=37}", "role unknown"),
    ("props={}", "unmarked"),
])
def test_visible_galleon_role_is_not_inferred_from_hull_or_health(setup, label):
    conn = BoatConn()
    conn.lua.execute(setup)
    state = state_for(conn)
    units = asyncio.run(state.get_units())
    report = narrate.narrate_units(units, asyncio.run(state.get_threat_scan()))
    assert label in report
    assert "5111813" in report
    assert not conn.operations and not conn.lua.globals().submissions


def test_hidden_galleon_properties_are_not_queried():
    conn = BoatConn()
    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function()return false end")
    assert asyncio.run(GameState(conn).get_threat_scan()) == []
    assert not conn.lua.globals().propertyReads


def test_wolfpack_uses_remaining_melee_attacks_and_native_promotion_choices():
    result, _ = observe(PromotionReadConn("""
GameInfo.Units[7]={UnitType='UNIT_GALLEON'}
GameInfo.UnitPromotions[14].UnitPromotionType='PROMOTION_SILENT_RUNNING_GALLEON'
GameInfo.UnitPromotions[15].UnitPromotionType='PROMOTION_WOLFPACK_GALLEON'
has[14]=true;uiChoices={14,15};currentChoices={15}
"""))
    assert result.current_candidates == [15] and result.unit_type == "UNIT_GALLEON"
    conn = BoatConn()
    conn.lua.execute("moves=3;attacks=2;enemyHP=90")
    state = state_for(conn)
    for _ in range(2):
        assert asyncio.run(state.get_units())[0].targets
        assert asyncio.run(state.attack_unit(1245192, 19, 16)).outcome["status"] == "confirmed"
    ship, = asyncio.run(state.get_units())
    assert ship.unit_id == 1245192 and ship.ready_to_move and ship.moves_remaining == 1 and not ship.targets
    conn.lua.execute("turn=turn+1;moves=3;attacks=2")
    assert asyncio.run(state.get_units())[0].targets
    assert [op for op, params in conn.operations] == ["move", "move"]
