"""Research facts through GameState with only the native Lua 5.1 API faked."""

import asyncio

from lupa.lua51 import LuaRuntime
import pytest

from civ_api import GameState
from civ_api import narrate_tech_civics


class CivicConn:
    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
local function rows(items)
    local lookup={}
    for _,row in ipairs(items) do
        if row.Index~=nil then lookup[row.Index]=row end
        if row.CivicType then lookup[row.CivicType]=row end
    end
    return setmetatable(lookup,{__call=function()
        local i=0
        return function() i=i+1; return items[i] end
    end})
end
Game={GetWinningTeam=function() return -1 end,GetLocalPlayer=function() return 0 end,
      GetEras=function() return {GetCurrentEra=function() return 0 end} end}
Locale={Lookup=function(text) return text end}
GameInfo={Civics=rows({
    {Index=0,CivicType="CIVIC_CURRENT",Name="Current civic",EraType="ERA_ANCIENT"},
    {Index=1,CivicType="CIVIC_PARTIAL",Name="Partial civic",EraType="ERA_ANCIENT"}
}),Eras=rows({{Index=0,EraType="ERA_ANCIENT"}})}
for _,name in ipairs({"Technologies","Boosts","TechnologyPrereqs","CivicPrereqs",
                     "Units","Buildings","Districts","Improvements","Resources","Projects"}) do
    GameInfo[name]=rows({})
end
culture={
    GetProgressingCivic=function() return 0 end,
    HasCivic=function() return false end,
    CanProgress=function() return true end,
    GetCultureCost=function() return 100 end,
    GetCulturalProgress=function(_,idx) return idx==0 and 65 or 25 end,
    GetCultureYield=function() return 10 end,
    HasBoostBeenTriggered=function(_,idx) return idx==0 end,
    -- The installed native UI uses these two APIs; the old query calls neither.
    GetTurnsLeft=function() return 3 end,
    GetTurnsToProgressCivic=function(_,idx) return idx==0 and 4 or 8 end,
}
Players={[0]={IsAlive=function() return true end,GetCulture=function() return culture end,
              GetTechs=function() return {
                  GetResearchingTech=function() return -1 end,
                  HasTech=function() return false end} end}}
''')

    async def execute_read(self, source):
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row != "---END---"]

    async def execute_write(self, source):
        # This fixture supplies the native UI API set for read-only queries.
        return await self.execute_read(source)

    async def disconnect(self):
        pass

    def query(self):
        return asyncio.run(GameState(self).get_tech_civics())


def test_satisfied_static_prerequisites_do_not_override_native_denial():
    conn = CivicConn()
    conn.lua.execute('''
culture.HasCivic=function(_,idx) return idx==0 end
culture.CanProgress=function() return false end
GameInfo.CivicPrereqs=function()
    local delivered=false
    return function()
        if not delivered then
            delivered=true
            return {Civic="CIVIC_PARTIAL",PrereqCivic="CIVIC_CURRENT"}
        end
    end
end
''')
    assert conn.query().available_civics == []


def test_unavailable_native_turns_estimate_only_the_remaining_cost():
    conn = CivicConn()
    conn.lua.execute('culture.GetTurnsLeft=nil; culture.GetTurnsToProgressCivic=nil')
    status = conn.query()
    current, partial = status.available_civics
    assert status.current_civic_turns == current.turns == 4
    assert partial.turns == 8
    assert current.turns_source == partial.turns_source == "remaining_cost_estimate"
    assert "4 turns (estimate)" in narrate_tech_civics(status)


@pytest.mark.parametrize("progress_expr", ["nil", "-1", "0/0", "math.huge", '"65"'])
def test_invalid_progress_is_unknown_not_fabricated_zero(progress_expr):
    conn = CivicConn()
    conn.lua.execute(f'culture.GetCulturalProgress=function() return {progress_expr} end')
    status = conn.query()
    assert status.current_civic_progress_pct is None
    assert status.current_civic_turns is None
    assert all(c.progress_pct is None and c.turns is None for c in status.available_civics)
    assert "progress unknown" in narrate_tech_civics(status)


@pytest.mark.parametrize("method", ["GetCulturalProgress", "GetCultureCost", "GetCultureYield"])
def test_missing_native_fact_does_not_abort_other_candidates(method):
    conn = CivicConn()
    conn.lua.execute(f'culture.{method}=nil')
    status = conn.query()
    assert len(status.available_civics) == 2
    assert status.current_civic_turns is None
    assert all(c.turns is None for c in status.available_civics)
    if method != "GetCultureYield":
        assert status.current_civic_progress_pct is None
        assert all(c.progress_pct is None for c in status.available_civics)


class ContextCivicConn:
    """Separate native APIs as observed in GameCore and the InGame UI."""

    def __init__(self):
        self.gamecore = CivicConn()
        self.ingame = CivicConn()
        for engine in (self.gamecore, self.ingame):
            engine.lua.execute('''
native_requests=0
function record_request() native_requests=native_requests+1 end
UI={RequestPlayerOperation=record_request}
UnitManager={RequestOperation=record_request,RequestCommand=record_request}
PlayerManager={RequestOperation=record_request}
culture.SetProgressingCivic=record_request
culture.GetCultureCost=function() return 26 end
''')
        self.gamecore.lua.execute('''
culture.GetCulturalProgress=nil
culture.GetTurnsLeft=nil
culture.GetTurnsToProgressCivic=nil
culture.GetTurnsLeftOnCurrentCivic=function() return 1 end
''')
        self.ingame.lua.execute('''
culture.GetCulturalProgress=function() return 22.44140625 end
culture.GetTurnsLeft=function() return 1 end
culture.GetTurnsToProgressCivic=function() return 1 end
''')

    async def execute_read(self, source):
        return await self.gamecore.execute_read(source)

    async def execute_write(self, source):
        # The transport name selects InGame; only native request functions mutate.
        return await self.ingame.execute_read(source)

    async def disconnect(self):
        pass

    @property
    def native_requests(self):
        return sum(engine.lua.globals().native_requests
                   for engine in (self.gamecore, self.ingame))


def test_ingame_query_keeps_technology_research_facts_without_native_requests():
    conn = ContextCivicConn()
    conn.ingame.lua.execute('''
local tech={Index=0,TechnologyType="TECH_POTTERY",Name="Pottery",EraType="ERA_ANCIENT"}
GameInfo.Technologies=setmetatable({[0]=tech,TECH_POTTERY=tech},{__call=function()
    local delivered=false
    return function() if not delivered then delivered=true; return tech end end
end})
Players[0].GetTechs=function() return {
    GetResearchingTech=function() return 0 end,
    CanResearch=function() return true end,
    HasTech=function() return false end,
    GetResearchCost=function() return 25 end,
    GetResearchProgress=function() return 15 end,
    GetTurnsToResearch=function() return 2 end,
    HasBoostBeenTriggered=function() return false end,
    SetResearchingTech=record_request,
} end
''')
    status = asyncio.run(GameState(conn).get_tech_civics())
    tech = status.available_techs[0]
    assert status.current_research == tech.name == "Pottery"
    assert status.current_research_turns == tech.turns == 2
    assert tech.progress_pct == 60
    assert status.current_civic_progress_pct == 86
    assert conn.native_requests == 0


@pytest.mark.parametrize("repeatable", [False, True])
def test_instant_completion_clears_stale_selection_except_repeatable_civics(repeatable):
    conn = CivicConn()
    conn.lua.globals().repeatable = repeatable
    conn.lua.execute("""
GameInfo.Civics[0].Repeatable=repeatable
culture.HasCivic=function(_,index) return index==0 end
culture.CanProgress=function(_,index) return repeatable or index~=0 end
culture.GetCulturalProgress=function()return 0 end
""")
    status = conn.query()
    assert status.current_civic == ("Current civic" if repeatable else "None")
    assert status.current_civic_turns == (3 if repeatable else None)


def test_final_research_snapshot_keeps_progress_but_closes_choices_in_both_views():
    from test_decision_context import read, response, _json_frame

    conn = CivicConn()
    assert conn.query().available_civics
    conn.lua.execute("Game.GetWinningTeam=function() return 2 end")
    result = conn.query()
    assert result.game_over and not result.available_civics and not result.available_techs
    assert result.current_civic_progress_pct == 65
    report = narrate_tech_civics(result)
    assert "GAME OVER" in report and "Available" not in report and "65%" in report
    rows = response({
        "research": [line for line in conn.rows if line not in ("---END---", "GAMEPLAY_FINAL")],
        "outcome": _json_frame("GAME_OVER", [["GAME_OVER", "DEFEAT", "Maya", "VICTORY_SCORE", "alive", "Lady Six Sky", 2]]),
    })
    data, _, _ = read(rows, include=["research"], view="structured")
    assert data["sections"]["research"]["data"]["game_over"]
    assert not data["sections"]["research"]["data"]["available_civics"]
