"""Rock band commands against the real Lua 5.1 submit and observation packets."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_unit_transforms import PromotionConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")
BAND = 196608
NAME = '青空 "Live" \\ 巡演'


def band(patch=""):
    conn = PromotionConn()
    conn.lua.execute("""
GameInfo.Units[1].UnitType='UNIT_ROCK_BAND'
local promo=GameInfo.UnitPromotions[14]
promo.UnitPromotionType='PROMOTION_GOES_TO'
GameInfo.UnitPromotions.PROMOTION_GOES_TO=promo
GameInfo.UnitPromotions.PROMOTION_VOLLEY=nil
stored,xp=1,0
function applyPromotion() promotions[14]=true;stored=0 end
bandName='LOC_UNIT_ROCK_BAND_NAME'
u.GetName=function()return bandName end
GameCapabilities={HasCapability=function(key)assert(key=='CAPABILITY_RENAME');return true end}
UnitCommandTypes.NAME_UNIT=31;UnitCommandTypes.PARAM_NAME=32
local check,submit=UnitManager.CanStartCommand,UnitManager.RequestCommand
UnitManager.CanStartCommand=function(actor,cmd,visible,details)
 if cmd~=31 then return check(actor,cmd,visible,details) end
 assert(actor==u and visible==false)
 return actor.allowed
end
UnitManager.RequestCommand=function(actor,cmd,params)
 if cmd~=31 then return submit(actor,cmd,params) end
 assert(actor==u and nativeContext=='ingame' and type(params[32])=='string')
 table.insert(submissions,{id=actor.id,command=cmd,name=params[32]})
 if not deferred then bandName=params[32] end
 return reply
end
""" + patch)
    return conn


def test_optional_name_and_free_promotion_are_independent_native_commands():
    conn = band()
    game = GameState(conn)
    intent = parse_command('unit name-rock-band 196608 \'青空 "Live" \\ 巡演\'')
    assert intent.tool == "name_rock_band" and intent.arguments == {"unit_id": BAND, "band_name": NAME}
    result = asyncio.run(server.name_rock_band(make_ctx(game=game), **intent.arguments))
    assert result.outcome["status"] == "confirmed" and result.outcome["data"]["submitted"]
    assert conn.lua.eval("bandName") == NAME and conn.lua.eval("not promotions[14]")
    assert conn.lua.eval("submissions[1].command==31 and #submissions==1")
    promoted = asyncio.run(game.promote_unit(BAND, "PROMOTION_GOES_TO"))
    assert promoted.outcome["status"] == "confirmed"
    assert conn.lua.eval("bandName") == NAME and conn.lua.eval("promotions[14] and #submissions==2")


def test_promotion_without_naming_needs_ownership_readback():
    conn = band("deferred=true")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.promote_unit(BAND, "PROMOTION_GOES_TO"))
    conn.lua.execute("applyPromotion()")
    assert asyncio.run(game.promote_unit(BAND, "PROMOTION_GOES_TO")).startswith("PROMOTED|")
    assert conn.lua.eval("#submissions==1 and bandName=='LOC_UNIT_ROCK_BAND_NAME'")


@pytest.mark.parametrize("patch", [
    "u.id=262144", "u.type=2", "u.GetOwner=function()return 1 end", "u.GetX=function()return -9999 end",
    "GameCapabilities.HasCapability=function()return false end", "u.allowed=false", "u.allowed=nil",
    "busy=true", "Game.GetWinningTeam=function()return 0 end", "Players[0].IsTurnActive=function()return false end",
    "UnitManager.CanStartCommand=function()u.id=262144;return true end",
    "UnitManager.CanStartCommand=function()bandName='changed';return true end",
])
def test_name_cannot_target_replaced_or_ineligible_band(patch):
    conn = band(patch)
    result = asyncio.run(GameState(conn).name_rock_band(BAND, NAME))
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("name", ["", " ", "a\nb", "a\0b", "名" * 49])
def test_reject_invalid_custom_name(name):
    conn = band()
    result = asyncio.run(GameState(conn).name_rock_band(BAND, name))
    assert result.outcome["status"] == "not_submitted" and conn.lua.eval("#submissions") == 0


def test_lost_name_ack_recovers_and_existing_name_is_a_noop():
    conn = band()
    conn.lose_reply = True
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.name_rock_band(BAND, NAME))
    assert asyncio.run(game.name_rock_band(BAND, NAME)).outcome["status"] == "confirmed"
    noop = asyncio.run(game.name_rock_band(BAND, NAME))
    assert noop.outcome["data"]["noop"] and not noop.outcome["data"]["submitted"]
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "turn=turn+1", "seed=seed+1", "units[196608]=nil", "u.id=262144", "u.type=2", "busy=true",
    "bandName='other'",
])
def test_interrupted_name_readback_stays_unknown(change):
    conn = band("deferred=true")
    game = GameState(conn)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.name_rock_band(BAND, NAME))
    conn.lua.execute("bandName=submissions[1].name;" + change)
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.name_rock_band(BAND, NAME))
    assert game.pending_action_summary and conn.lua.eval("#submissions") == 1


def test_delayed_name_uses_only_original_request_and_exact_name():
    conn = band("deferred=true")
    game = GameState(conn)
    first = asyncio.run(game.name_rock_band(BAND, NAME))
    assert "OUTCOME_UNKNOWN" in first
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.name_rock_band(BAND, "different"))
    conn.lua.execute("bandName=submissions[1].name")
    # The engine caught up, but a different intent must not settle this one and rename twice.
    blocked = asyncio.run(game.name_rock_band(BAND, "different"))
    assert blocked.outcome["data"]["submitted"] is False
    final = asyncio.run(game.name_rock_band(BAND, NAME))
    assert final.outcome["status"] == "confirmed"
    assert first.outcome["data"]["request_id"] == final.outcome["data"]["request_id"]
    assert conn.lua.eval("#submissions") == 1


def test_negative_return_cannot_acknowledge_a_name_request():
    conn = band("reply=false")
    result = asyncio.run(GameState(conn).name_rock_band(BAND, NAME))
    assert "OUTCOME_UNKNOWN" in result and result.outcome["data"]["acknowledged"] is False


def test_band_promotion_choice_count_can_exceed_random_draw():
    from test_unit_promotion_candidates import PromotionReadConn, observe

    result, _ = observe(PromotionReadConn("""
GameInfo.Units[7].UnitType='UNIT_ROCK_BAND'
uiChoices={14,15,16,17,18};currentChoices={14,15,16,17}
has[14]=true;xp=0
GameInfo.UnitPromotions[17].UnitPromotionType='PROMOTION_MUSIC_FESTIVAL'
"""))
    assert result.status == "ready" and result.current_candidates == [14, 15, 16, 17]
    choices = {p.index: p.can_select_now for p in result.promotions}
    assert choices == {14: False, 15: True, 16: True, 17: True, 18: False}


@pytest.mark.parametrize("allowed", [False, True])
def test_band_foreign_travel_defers_to_native_permission(allowed):
    from test_move_target_lua import TargetMovementConn

    conn = TargetMovementConn()
    conn.lua.globals().can_target = allowed
    conn.lua.execute("""
GameInfo.Units[1]={UnitType='UNIT_ROCK_BAND',Domain='DOMAIN_LAND',FormationClass='FORMATION_CLASS_CIVILIAN'}
plot_owner=3;Players[3]={IsMajor=function()return true end}
""")
    result = asyncio.run(GameState(conn).move_unit(851974, 20, 17))
    assert result.outcome["status"] == ("confirmed" if allowed else "not_submitted")
    assert ("now_at:20,17" in result) == allowed
    assert "need Open Borders" not in result and conn.lua.eval("submissions") == int(allowed)
