"""Apostle Heathen Conversion through the public action and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class ConversionConn(EffectConn):
    def __init__(self):
        super().__init__('spread')
        self.lua.execute("""
GameInfo.Units[3].UnitType="UNIT_APOSTLE"
GameInfo.UnitPromotions={PROMOTION_HEATHEN_CONVERSION={Index=19,UnitPromotionType="PROMOTION_HEATHEN_CONVERSION"}}
GameInfo.UnitOperations.UNITOPERATION_CONVERT_BARBARIANS={Hash=82,OperationType="UNITOPERATION_CONVERT_BARBARIANS"}
promoted=true
u.GetExperience=function() return {HasPromotion=function(_,id) assert(id==19);return promoted end} end
Players[7]={IsBarbarian=function() return true end}
PlayersVisibility={[0]={IsVisible=function() return true end,IsUnitVisible=function(_,v) return not v.hidden end}}
MapLayers={ANY=9}
Map.GetAdjacentPlot=function(x,y,d)
 assert(x==19 and y==17)
 local p=({{20,17},{20,18},{19,18},{18,17},{19,16},{20,16}})[d+1]
 return {GetX=function() return p[1] end,GetY=function() return p[2] end}
end
function localUnit(owner,id,kind,x,y)
 local v={owner=owner,id=id,kind=kind,x=x,y=y}
 for _,k in ipairs({"GetID","GetOwner","GetX","GetY","GetType"}) do v[k]=u[k] end
 return v
end
barbs={localUnit(7,111,5,20,17),localUnit(7,112,6,19,18)}
Units={GetUnitsInPlotLayerID=function(x,y,layer)
 assert(layer==9)
 local list={}
 for _,pool in ipairs({barbs,units}) do
  for _,v in pairs(pool) do if v.x==x and v.y==y then table.insert(list,v) end end
 end
 return list
end}
function applyConversion()
 Events.UnitOperationStarted.Fire(0,196608,operation or 82)
 for i,b in ipairs(barbs) do
  units[70000+i]=localUnit(0,70000+i,b.kind,b.x,b.y)
 end
 barbs={}
 u.spreads=u.spreads-1
 if u.spreads==0 then removeUnit() end
end
UnitManager.CanStartOperation=function(actor,op,target,visible,mode)
 assert(actor==u and op==82 and target==nil and visible==false and mode==OperationResultsTypes.NO_TARGETS)
 return u.allowed
end
UnitManager.RequestOperation=function(actor,op,...)
 assert(actor==u and op==82 and select('#',...)==0)
 table.insert(submissions,{id=actor.id,op=op})
 if not deferred then applyConversion() end
 if fail_request then error('interrupted') end
end
""")


@pytest.mark.parametrize("charges", [1, 3])
def test_public_conversion_spends_one_charge_for_all_visible_adjacent_barbarians(charges):
    conn = ConversionConn()
    conn.lua.execute(f"u.spreads={charges}")
    state = GameState(conn)
    result = asyncio.run(server.unit_action(make_ctx(game=state), 196608, "convert_barbarians"))
    assert result.startswith("BARBARIANS_CONVERTED|unit:196608|")
    assert "new_unit_ids:70001,70002" in result
    assert f"charges_remaining:{charges-1}" in result
    assert conn.lua.eval("#submissions") == 1
    assert state.pending_action_summary is None
    assert conn.lua.eval("units[196608]==nil") == (charges == 1)


def test_conversion_command_takes_only_the_apostle_id():
    intent = parse_command("unit convert-barbarians 196608 --dry-run")
    assert intent.tool == "unit_action"
    assert intent.arguments == {"unit_id": 196608, "action": "convert_barbarians"}


@pytest.mark.parametrize("patch", [
    "promoted=false", "promoted=nil", "u.spreads=0", "u.religion=-1", "u.allowed=false",
    "u.allowed=nil", "u.id=262144", "u.owner=1", "GameInfo.Units[3].UnitType='UNIT_MISSIONARY'",
    "barbs={}", "barbs[1].hidden=true;barbs[2].hidden=true",
    "Players[7].IsBarbarian=function() return false end",
    "UnitManager.CanStartOperation=function() barbs[1].id=42;return true end",
    "UnitManager.CanStartOperation=function() u.spreads=1;return true end",
    "Events.UnitRemovedFromMap=nil",
])
def test_non_apostle_or_unverified_promotion_targets_or_permission_never_spend(patch):
    conn = ConversionConn()
    conn.lua.execute(patch)
    state = GameState(conn)
    result = asyncio.run(state.convert_barbarians(196608))
    assert result.startswith("Error: CONVERT_BARBARIANS_REFUSED|")
    assert conn.lua.eval("#submissions") == 0
    assert state.pending_action_summary is None


@pytest.mark.parametrize("patch", [
    "operation=81;applyConversion()", "applyConversion();units[70001]=nil",
    "applyConversion();units[70002].kind=3", "applyConversion();units[70002].y=17",
    "applyConversion();u.spreads=2", "applyConversion();u.id=262144",
    "local old=barbs;applyConversion();barbs=old", "turn=42;applyConversion()",
    "applyConversion();Events.UnitRemovedFromMap.Fire(0,196608)",
])
def test_partial_or_conflicting_conversion_is_unknown_without_replay(patch):
    conn = ConversionConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.convert_barbarians(196608))
    conn.lua.execute(patch)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.convert_barbarians(196608))
    assert conn.lua.eval("#submissions") == 1


def test_lost_reply_recovers_original_effect_and_blocks_other_actions():
    conn = ConversionConn()
    conn.lose_reply = True
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.convert_barbarians(196608))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.launch_inquisition(196608))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.spread_religion(196608))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.promote_unit(196608, "PROMOTION_DEBATER"))
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.end_turn())
    conn.lua.execute("applyConversion()")
    assert asyncio.run(state.convert_barbarians(196608)).startswith("BARBARIANS_CONVERTED|")
    assert conn.lua.eval("#submissions") == 1


def test_cannot_target_a_single_tile_with_area_conversion():
    conn = ConversionConn()
    ctx = make_ctx(game=GameState(conn))
    result = asyncio.run(server.unit_action(ctx, 196608, "convert_barbarians", 20, 17))
    assert result.outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


def test_preexisting_owned_unit_cannot_prove_conversion():
    conn = ConversionConn()
    conn.lua.execute("units[70001]=localUnit(0,70001,5,20,17)")
    assert "OUTCOME_UNKNOWN" in asyncio.run(GameState(conn).convert_barbarians(196608))
    assert conn.lua.eval("#submissions") == 1


def test_missing_last_charge_removal_event_cannot_prove_consumption():
    conn = ConversionConn()
    conn.lua.execute("u.spreads=1;Events.UnitRemovedFromMap.Fire=function() end")
    assert "OUTCOME_UNKNOWN" in asyncio.run(GameState(conn).convert_barbarians(196608))
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("patch", [
    "PlayersVisibility[0].IsVisible=function() return false end",
    "Units.GetUnitsInPlotLayerID=function() return {} end",
])
def test_roster_matches_without_observable_target_tiles_are_inconclusive(patch):
    conn = ConversionConn()
    conn.lua.execute("deferred=true")
    state = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.convert_barbarians(196608))
    conn.lua.execute("applyConversion();" + patch)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.convert_barbarians(196608))
    assert conn.lua.eval("#submissions") == 1
