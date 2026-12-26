"""Australia scenario grazier observations through the offline Lua roster."""
import asyncio

from civ_api import GameState, lua, observe_units_response
from test_improvement_candidates_lua import builder_conn


def test_grazier_rechecks_live_charges_and_native_pastoral_choices():
    conn = builder_conn("UNIT_GRAZIER")
    conn.lua.execute("""
unitInfo.BuildCharges=3
unit.GetBuildCharges=function() return remaining end
GameInfo.Improvements=function()
 local options={{Hash=201,ImprovementType='IMPROVEMENT_PASTURE'},
                {Hash=202,ImprovementType='IMPROVEMENT_OUTBACK_STATION'}}
 local i=0
 return function() i=i+1;return options[i] end
end
UnitManager.CanStartOperation=function(_,op,_,params)
 return op=='improvement' and params.improvement_type==permitted
end
""")
    report = observe_units_response(asyncio.run(conn.execute_write(lua.build_units_query())))
    assert not report.complete and report.value == []

    state = GameState(conn)
    conn.lua.execute("remaining=4;permitted=201")
    grazier, = asyncio.run(state.get_units())
    assert grazier.unit_type == "UNIT_GRAZIER" and grazier.build_charges == 4
    assert grazier.valid_improvements == ["IMPROVEMENT_PASTURE"]
    conn.lua.execute("moves=0;remaining=3;permitted=202")
    assert asyncio.run(state.get_units())[0].valid_improvements == []
    conn.lua.execute("Game.GetCurrentGameTurn=function() return 114 end;moves=2;x=21")
    moved, = asyncio.run(state.get_units())
    assert moved.unit_id == grazier.unit_id and moved.build_charges == 3
    assert moved.valid_improvements == ["IMPROVEMENT_OUTBACK_STATION"]
    assert conn.operations == []
