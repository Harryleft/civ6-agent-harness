"""Trader lifecycle at the real GameState/generated Lua boundary, offline only."""
import pytest
from test_trade_destinations import TradeConn


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('change', [
    "allowed['20,20']=false",
    "paths['20,20']={}",
    "paths['20,20']=nil",
    "paths['20,20']={1,3}",
])
def test_preview_rejects_earlier_destination_revoked_while_reading_later_city(change):
    conn = TradeConn()
    conn.lua.execute("""
local check=UnitManager.CanStartOperation
UnitManager.CanStartOperation=function(u,op,vis,p)
 if p.dx==21 then """ + change + """ end
 return check(u,op,vis,p)
end
""")
    with pytest.raises(ValueError, match='TRADE_DESTINATIONS_UNKNOWN'):
        conn.query()
    assert conn.lua.eval('writes') == 0
