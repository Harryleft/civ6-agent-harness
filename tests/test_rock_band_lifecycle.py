"""Rock band observations and witnessed actions with the native engine simulated.

These tests exercise real generated Lua, not concert RNG or live game mechanics.
"""
import asyncio
import pytest
from civ_api import GameState, narrate
from test_notification_details import NotificationConn
from test_unit_promotion_candidates import PromotionReadConn, observe
from test_unit_upgrade_hint import UpgradeHintConn


PROMOTION = "PROMOTION_GOES_TO"


def band_roster(patch=""):
    return UpgradeHintConn('''
unit.GetName=function()return 'Rock Band' end
allowed=false
GameInfo.Units[21]={UnitType='UNIT_ROCK_BAND',Domain='DOMAIN_LAND',Combat=0,RangedCombat=0,Bombard=0,Range=0}
UnitCommandTypes.PROMOTE=9;UnitCommandResults.PROMOTIONS='promotions'
GameInfo.UnitPromotions={[14]={Index=14,UnitPromotionType='PROMOTION_GOES_TO'},
 [15]={Index=15,UnitPromotionType='PROMOTION_ALBUM_COVER_ART'}}
owned,choices={}, {14,15}
unit.GetExperience=function()return {HasPromotion=function(_,i)return owned[i]==true end}end
local base=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(u,cmd,loose,details)
 if cmd==9 then return true,{promotions=choices}end
 return base(u,cmd,loose,details)
end
''' + patch)


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize("setup,expected", [
    ("", True),
    ("owned[14]=true", True),
    ("owned[14]=true;owned[15]=true", False),
    ("choices={}", False),
    ("unit.GetExperience=function()return nil end", None),
    ("unit.GetExperience=function()return {HasPromotion=function()return nil end}end", None),
    ("unit.GetExperience=function()return {HasPromotion=function()return 1 end}end", None),
    ("unit.GetExperience=function()error('experience unavailable')end", None),
    ("unit.GetExperience=function()return {HasPromotion=function(_,i)if i==14 then return false end end}end", None),
])
def test_roster_promotion_hint_requires_an_unowned_native_choice(setup, expected):
    conn = band_roster(setup)
    unit, = asyncio.run(GameState(conn).get_units())
    assert unit.unit_type == "UNIT_ROCK_BAND" and unit.unit_id == 131073
    assert unit.needs_promotion is expected
    assert ("NEEDS PROMOTION" in narrate.narrate_units([unit])) is (expected is True)
    assert conn.lua.eval("requests") == 0


def test_owned_only_roster_agrees_with_detailed_native_choices():
    conn = band_roster("owned[14]=true;owned[15]=true")
    unit, = asyncio.run(GameState(conn).get_units())
    detailed, _ = observe(PromotionReadConn("""
GameInfo.Units[7].UnitType='UNIT_ROCK_BAND'
uiChoices,currentChoices={14,15},{14,15};has[14]=true;has[15]=true
"""))
    assert detailed.unit_type == unit.unit_type
    assert all(option.can_select_now is False for option in detailed.promotions)
    assert unit.needs_promotion is False


@pytest.mark.parametrize("owned,expected", [("true", False), ("false", True), ("nil", None)])
def test_band_promotion_notification_uses_current_ownership(owned, expected):
    conn = NotificationConn()
    conn.lua.execute('''
PlayerComponentTypes={UNIT=1};EndTurnBlockingTypes={NO_ENDTURN_BLOCKING=0}
entry.GetTypeName=function()return 'NOTIFICATION_UNIT_PROMOTION_AVAILABLE'end
entry.GetMessage=function()return 'Rock Band can promote'end
entry.IsTargetValid=function()return true end
entry.GetTarget=function()return 0,196608,1 end
entry.GetEndTurnBlocking=function()return 0 end
local band={GetID=function()return 196608 end,GetOwner=function()return 0 end,
 GetExperience=function()return {HasPromotion=function()return OWNED end}end}
Players[0].GetUnits=function()return {FindID=function()return band end}end
UnitCommandTypes={PROMOTE=2};UnitCommandResults={PROMOTIONS=4}
GameInfo={UnitPromotions={[14]={Index=14,UnitPromotionType='PROMOTION_GOES_TO'}}}
UnitManager={CanStartCommand=function()return true,{[4]={14}}end}
'''.replace("OWNED", owned))
    notice, = asyncio.run(GameState(conn).get_notifications())
    assert notice.promotion_unit_present is True
    assert notice.promotion_available is expected
