"""Public concert read and action with real Lua 5.1 and a scripted game core."""
import asyncio

import pytest

from civ_api import GameState, patch_runtime, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn


@pytest.fixture
def band(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .015)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)
    conn = EffectConn()
    conn.lua.execute("""
u.kind=6;u.sales=50;u.level=1
GameInfo.Units[6]={UnitType="UNIT_ROCK_BAND"}
GameInfo.UnitOperations.UNITOPERATION_TOURISM_BOMB={OperationType="UNITOPERATION_TOURISM_BOMB",Hash=-85}
GameInfo.Unit_RockbandResults_XP2={
 [0]={ResultType="RESULT_A",Dies=false,PerformanceStars=5,AlbumSales=150,GainsLevel=true,ExtraPromotion=true},
 [1]={ResultType="RESULT_B",Dies=true,PerformanceStars=1,AlbumSales=0,GainsLevel=false,ExtraPromotion=false}}
Events.PostTourismBomb=event()
rock={GetAlbumSales=function()return u.sales end,GetRockBandLevel=function()return u.level end,
 IsMaxLevel=function()return false end,IsMaxPromotions=function()return false end,
 GetActivationHighlightPlots=function()return {300} end}
u.GetRockBand=function()return rock end
UnitManager.CanStartOperation=function(actor,op,unused,params,resultType)
 assert(actor==u and op==-85 and unused==nil and params==false and resultType==0)
 if onCheck then onCheck() end
 return actor.allowed
end
function perform()
 Events.UnitOperationStarted.Fire(0,196608,-85)
 Events.PostTourismBomb.Fire(0,196608,19,17,dies and 1 or 0,2170)
 if dies then removeUnit() else u.sales=200;u.level=2;u.moves=0 end
end
UnitManager.RequestOperation=function(actor,op,...)
 assert(actor==u and op==-85 and select('#',...)==0)
 table.insert(submissions,{id=actor.id,op=op})
 if not deferred then perform() end
end
""")
    return conn, make_ctx(game=GameState(conn))


def concert(ctx, unit=196608, **kw):
    return asyncio.run(server.unit_action(ctx, unit, "concert", **kw))


def test_status_reads_native_permission_and_highlights(band):
    conn, ctx = band
    status = asyncio.run(server.get_rock_band_status(ctx, 196608)).outcome
    assert status["status"] == "observed"
    data = status["data"]
    assert data["can_perform"] is True and data["venues"] == [[20, 17]]
    assert (data["level"], data["album_sales"], data["x"], data["y"]) == (1, 50, 19, 17)
    conn.lua.execute("u.allowed=false;rock.GetActivationHighlightPlots=nil")
    status = asyncio.run(server.get_rock_band_status(ctx, 196608)).outcome
    assert status["status"] == "partial" and status["data"]["can_perform"] is False
    assert status["data"]["venues"] is None
    assert asyncio.run(server.get_rock_band_status(ctx, 0)).outcome["status"] == "unknown"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("dies", [True, False])
def test_concert_reports_actual_tourism_and_distinguishes_disbanding(band, dies):
    conn, ctx = band
    conn.lua.globals().dies = dies
    result = concert(ctx)
    assert result.startswith("CONCERT_PERFORMED|unit:196608|")
    assert "tourism:2170" in result and "venue:19,17" in result
    if dies:
        assert "disbanded:true" in result and "stars:1" in result
    else:
        assert "disbanded:false" in result and "stars:5" in result
        assert "album_sales:50->200" in result and "level:1->2" in result
    assert conn.lua.eval("#submissions==1 and Events.PostTourismBomb.Count()==0")


@pytest.mark.parametrize("patch", [
    "u.kind=1", "u.allowed=false", "u.allowed=nil", "rock.GetAlbumSales=nil", "u.moves=0",
    "u.owner=1", "Events.PostTourismBomb=nil", "Events.UnitRemovedFromMap.Add=function()return false end",
    "Players[0].GetUnits=function()return {FindID=function()end}end",
    "onCheck=function()u.id=262144 end", "onCheck=function()u.x=20 end",
    "onCheck=function()u.sales=123 end", "onCheck=function()seed=7 end",
])
def test_concert_requires_stable_actor_and_permission_before_submission(band, patch):
    conn, ctx = band
    conn.lua.execute(patch)
    assert concert(ctx).startswith("Error:")
    assert conn.lua.eval("#submissions==0")
    if conn.lua.eval("Events.PostTourismBomb~=nil"):
        assert conn.lua.eval("Events.PostTourismBomb.Count()") == 0


def test_no_coordinate_override_or_slot_alias(band):
    conn, ctx = band
    assert concert(ctx, 0).startswith("Error:")
    assert concert(ctx, target_x=20, target_y=17).startswith("Error:")
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("patch", [
    "perform();u.id=262144", "perform();u.level=1", "perform();u.sales=50", "perform();u.x=0",
    "perform();turn=42", "perform();seed=1", "perform();busy=true",
    "perform();removeUnit()", "perform();Events.PostTourismBomb.Fire(0,196608,19,17,1,0)",
    "Events.UnitOperationStarted.Fire(0,196608,-85);removeUnit()",
    "Events.PostTourismBomb.Fire(0,196608,19,17,1,200);removeUnit()",
    *["Events.UnitOperationStarted.Fire(0,196608,-85);Events.PostTourismBomb.Fire(" + args + ");removeUnit()"
      for args in ("1,196608,19,17,1,200", "0,0,19,17,1,200", "0,196608,20,17,1,200",
                   "0,196608,19,17,1,-1", "0,196608,19,17,2,200")],
])
def test_no_confirmation_on_missing_or_contradictory_effects(band, patch):
    conn, ctx = band
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in concert(ctx)
    conn.lua.execute(patch)
    assert "OUTCOME_UNKNOWN" in concert(ctx)
    assert conn.lua.eval("#submissions") == 1


def test_pending_retry_only_reads_and_does_not_use_consumed_userdata(band):
    conn, ctx = band
    conn.lose_reply = True
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in concert(ctx)
    assert "OUTCOME_UNKNOWN" in concert(ctx, 262144)
    assert "OUTCOME_UNKNOWN" in asyncio.run(server.unit_action(ctx, 196608, "skip"))
    assert asyncio.run(server.get_rock_band_status(ctx, 196608)).outcome["data"]["level"] == 1
    conn.lua.execute("""
removeUnit()
Events.PostTourismBomb.Fire(0,196608,19,17,1,0)
Events.UnitOperationStarted.Fire(0,196608,-85)
""")
    assert "tourism:0" in concert(ctx)
    assert conn.lua.eval("#submissions") == 1
