"""The Pirates scenario restores defenses after a sack."""
import asyncio

import pytest

from civ_api import GameState
from test_attack_mode_lua import AttackConn, state_for
from test_unit_attack_city import SiegeConn
from test_unit_promotion_candidates import PromotionReadConn, observe

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


def test_sloop_promotion_chain_and_native_second_shot_at_extended_range():
    result, _ = observe(PromotionReadConn("""
GameInfo.Units[7].UnitType='UNIT_SLOOP'
GameInfo.UnitPromotions[14].UnitPromotionType='PROMOTION_SILENT_RUNNING_SLOOP'
GameInfo.UnitPromotions[15].UnitPromotionType='PROMOTION_WOLFPACK_SLOOP'
has[14]=true;uiChoices={14,15};currentChoices={15}
"""))
    assert result.unit_type == "UNIT_SLOOP" and result.current_candidates == [15]
    conn = AttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_SLOOP';unitInfo.Domain='DOMAIN_SEA';unitInfo.Range=1
unit.GetRange=function()return 2 end
allowed.range=true;distance=2;moves=4;attacks=2;enemyHP=22
""")
    state = state_for(conn)
    for _ in range(2):
        result = asyncio.run(state.attack_unit(1245192, 19, 16))
        assert "damage dealt:5" in result, result
    asyncio.run(state.attack_unit(1245192, 19, 16))
    assert [op for op, _ in conn.operations] == ["range", "range"]


@pytest.mark.parametrize("change,expected", [
    ("last=113", "completion:city_sacked"),
    ("", "completion:city_defenses_reset"),
    ("last=113;wallHP=55", "OUTCOME_UNKNOWN"),
    ("last=113;attacks=1", "OUTCOME_UNKNOWN"),
    ("last=113;cityID=7", "OUTCOME_UNKNOWN"),
    ("last=113;unitInfo.UnitType='UNIT_FRIGATE'", "OUTCOME_UNKNOWN"),
])
@pytest.mark.parametrize("hull", ["UNIT_SLOOP", "UNIT_BRIGANTINE", "UNIT_GALLEON"])
def test_sack_resets_walls_and_does_not_imply_city_capture(change, expected, hull):
    conn = SiegeConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_SLOOP';unitInfo.Domain='DOMAIN_SEA'
PlayerConfigurations[0].GetCivilizationTypeName=function()return 'CIVILIZATION_PIRATES_SCENARIO_HOARDER' end
last=112;wallHP=10
city.GetProperty=function(_,k)if k=='LastSackedTurn' then return last end end
local fire=UnitManager.RequestOperation
UnitManager.RequestOperation=function(...)
 fire(...);wallHP=100
 """ + change + """
end
""")
    conn.lua.globals().unitInfo.UnitType = hull
    if hull == "UNIT_GALLEON":
        conn.lua.execute("unitInfo.RangedCombat=0;unitInfo.Range=0")
    if change.startswith("last=113"):
        conn.lua.execute("last=nil")
    state = state_for(conn)
    result = asyncio.run(state.attack_unit(1245192, 19, 16))
    assert expected in result, result
    if expected == "OUTCOME_UNKNOWN":
        assert expected in asyncio.run(state.attack_unit(1245192, 19, 16))
    assert len(conn.operations) == 1


@pytest.mark.parametrize("setup,ok", [
    ("", True), ("treasure_owner=1", True),
    ("treasure_owner=0", False), ("treasure_owner=nil", False),
    ("improvement=9", False), ("GameInfo.Units[1].UnitType='UNIT_WARRIOR'", False),
    ("pillage_allowed=false", False), ("improvement_pillaged=true", False),
    ("local check=UnitManager.CanStartOperation; UnitManager.CanStartOperation=function(...) treasure_owner=1;return check(...) end", False),
])
def test_buried_treasure_on_unclaimed_land_uses_improvement_owner(setup, ok):
    from test_pillage import PillageConn

    conn = PillageConn()
    conn.lua.execute("""
plot_owner,treasure_owner=-1,-1
Cities.GetPlotPurchaseCity=function() return nil end
GameInfo.Units={[1]={UnitType="UNIT_PIRATES"}}
GameInfo.Improvements={IMPROVEMENT_BURIED_TREASURE={Index=4}}
plot.GetImprovementOwner=function() return treasure_owner end
""" + setup)
    result = asyncio.run(GameState(conn).pillage_unit(196608))
    assert ("PILLAGED|" if ok else "PILLAGE_REFUSED") in result
    assert conn.lua.eval("#submissions") == int(ok)
