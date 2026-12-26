"""An engine-granted promotion can be spent once, even with no visible XP."""
import asyncio

import pytest

from civ_api import GameState
from test_unit_transforms import PromotionConn


class FreePromotionConn(PromotionConn):
    async def execute_in_named_state(self, context, source):
        assert context == "InGame"
        return await self.execute_write(source)


@pytest.mark.parametrize("unit,civ,eligible,unavailable", [
    ("UNIT_CREE_OKIHTCITAW", "CIVILIZATION_CREE", "PROMOTION_ALPINE", "PROMOTION_RANGER"),
    ("UNIT_MACEDONIAN_HETAIROI", "CIVILIZATION_MACEDON", "PROMOTION_CHARGE", "PROMOTION_BARDING"),
])
def test_free_choice_survives_delayed_confirmation(fast_action_confirmation, unit, civ, eligible, unavailable):
    conn = FreePromotionConn()
    conn.lua.globals().kind = unit
    conn.lua.globals().civilization = civ
    conn.lua.globals().choices = conn.lua.table_from([eligible, unavailable])
    conn.lua.execute("""
PlayerConfigurations[0].GetCivilizationTypeName=function() return civilization end
GameInfo.Units[1].UnitType=kind
deferred=true
stored=1
freshMoves=u.moves
exp.GetExperiencePoints=function() return 0 end
exp.GetExperienceForNextLevel=function() return 25 end
exp.GetPromotions=function() return promotions[14] and {14} or {} end
GameInfo.UnitPromotions={}
for i,name in ipairs(choices) do
 local p={Index=i+13,UnitPromotionType=name,Name=name,Description=name}
 GameInfo.UnitPromotions[p.Index]=p
 GameInfo.UnitPromotions[name]=p
end
UnitManager.CanStartCommand=function(unit,cmd,visible)
 assert(unit==u and cmd==UnitCommandTypes.PROMOTE)
 return stored>0,{promotions=stored>0 and (visible and {14,15} or {14}) or {}}
end
function applyPromotion() promotions[14]=true; stored=0; u.moves=0 end
""")
    game = GameState(conn)
    before = asyncio.run(game.get_unit_promotions(196608))
    assert before.unit_type == unit and before.xp == 0
    assert [p.promotion_type for p in before.promotions if p.can_select_now] == [eligible]
    refused = asyncio.run(game.promote_unit(196608, unavailable))
    assert refused.outcome["status"] == "not_submitted"
    assert "OUTCOME_UNKNOWN" in asyncio.run(game.promote_unit(196608, eligible))
    assert conn.lua.eval("#submissions == 1 and submissions[1].promotion == 14")
    conn.lua.execute("applyPromotion()")
    result = asyncio.run(game.promote_unit(196608, eligible))
    assert result.startswith(f"PROMOTED|unit:196608|{eligible},")
    assert "stored_promotions:0" in result
    conn.lua.execute("turn=turn+1; u.moves=freshMoves")
    after = asyncio.run(game.get_unit_promotions(196608))
    assert after.owned_promotions == [eligible] and after.can_promote_now is False
    assert conn.lua.eval("#submissions") == 1
