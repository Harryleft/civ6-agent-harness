"""Research selection through GameState and the native Lua 5.1 boundary."""
from civ_api import patch_runtime

import asyncio

import pytest
from lupa.lua51 import LuaError as NativeLuaError

from civ_api import server
from civ_api import GameState
from test_server import make_ctx
from civ_api import LuaError
from test_civic_progress import CivicConn


class SelectionConn(CivicConn):
    """Native facts plus a forbidden GameCore setter counter."""

    def __init__(self):
        super().__init__()
        self.contexts = []
        self.lose_reply = False
        self.cancel_reply = False
        self.lua.execute('''
context="InGame"
ui_allowed=true; gc_allowed=true; completed=false
ui_requests=0; gc_requests=0; progress_writes=0; accept_ui=true
current_tech=-1; current_civic=0
turn,seed=41,719665280
Game.GetCurrentGameTurn=function() return turn end
GameConfiguration={GetValue=function() return seed end}
PlayerConfigurations={[0]={GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end}}
for row in GameInfo.Civics() do row.Hash=300+row.Index end
local tech={Index=0,Hash=200,TechnologyType="TECH_POTTERY",Name="Pottery"}
GameInfo.Technologies=setmetatable({[0]=tech,TECH_POTTERY=tech},{__call=function()
    local delivered=false
    return function() if not delivered then delivered=true; return tech end end
end})
local function allowed()
    if context=="InGame" then return ui_allowed end
    return gc_allowed
end
techs={
    HasTech=function() return completed end,
    CanResearch=allowed,
    GetResearchingTech=function() return current_tech end,
    GetResearchCost=function() return 25 end,
    GetResearchProgress=function() return 0 end,
    GetTurnsToResearch=function() return 3 end,
    HasBoostBeenTriggered=function() return false end,
    SetResearchingTech=function(_,idx) gc_requests=gc_requests+1; current_tech=idx end,
    SetResearchProgress=function() progress_writes=progress_writes+1 end,
    ChangeResearchProgress=function() progress_writes=progress_writes+1 end,
}
Players[0].GetTechs=function() return techs end
culture.HasCivic=function() return completed end
culture.CanProgress=allowed
culture.GetProgressingCivic=function() return current_civic end
culture.SetProgressingCivic=function(_,idx) gc_requests=gc_requests+1; current_civic=idx end
culture.SetCulturalProgress=function() progress_writes=progress_writes+1 end
culture.ChangeCurrentCulturalProgress=function() progress_writes=progress_writes+1 end
PlayerOperations={PARAM_TECH_TYPE="tech",PARAM_CIVIC_TYPE="civic",
                  PARAM_INSERT_MODE="mode",VALUE_EXCLUSIVE=1,RESEARCH="research",PROGRESS_CIVIC="culture"}
UI={IsGameCoreBusy=function() return false end,RequestPlayerOperation=function(_,operation,params)
    assert(params.mode==1)
    ui_requests=ui_requests+1
    if operation=="research" then assert(params.tech==200) else assert(params.civic==301) end
    if accept_ui then
        if operation=="research" then current_tech=0
        else current_civic=1 end
    end
    if fail_request then error('native selection failed after entry') end
end}
NotificationManager={GetList=function() return {} end}
''')

    async def execute_read(self, source):
        self.contexts.append("GameCore")
        self.lua.globals().context = "GameCore"
        return await super().execute_read(source)

    async def execute_write(self, source):
        self.contexts.append("InGame")
        self.lua.globals().context = "InGame"
        before = self.lua.globals().ui_requests
        try:
            result = await super().execute_read(source)
        except NativeLuaError as exc:
            raise LuaError(str(exc)) from exc
        if self.lua.globals().ui_requests > before:
            if self.cancel_reply:
                raise asyncio.CancelledError()
            if self.lose_reply:
                self.lose_reply = False
                raise OSError('native selection ran; response lost')
        return result

    def select(self, category):
        state = GameState(self)
        operation = state.set_research("TECH_POTTERY") if category == "tech" else state.set_civic("CIVIC_PARTIAL")
        return asyncio.run(operation)

    @property
    def writes(self):
        native = self.lua.globals()
        return native.ui_requests, native.gc_requests, native.progress_writes


@pytest.fixture(autouse=True)
def quick_confirmation(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT', .01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL', .001)


@pytest.mark.parametrize("value", ["nil", "1", '"true"'])
def test_public_query_rejects_unknown_native_technology_eligibility(value):
    conn = SelectionConn()
    conn.lua.execute(f'ui_allowed={value}')
    with pytest.raises(ValueError, match="ELIGIBILITY_UNKNOWN.*TECH_POTTERY"):
        conn.query()


@pytest.mark.parametrize('category,target,label', [
    ('tech', 'TECH_POTTERY', 'RESEARCHING'),
    ('civic', 'CIVIC_PARTIAL', 'PROGRESSING'),
])
@pytest.mark.parametrize('boundary', ['lost', 'cancelled', 'throw'])
def test_mcp_selection_uncertain_transport_keeps_one_native_submission(category,target,label,boundary):
    conn = SelectionConn(); state = GameState(conn); ctx = make_ctx(game=state)
    if boundary == 'lost': conn.lose_reply = True
    if boundary == 'cancelled': conn.cancel_reply = True
    if boundary == 'throw': conn.lua.execute('fail_request=true')
    if boundary == 'cancelled':
        with pytest.raises(asyncio.CancelledError): asyncio.run(server.set_research(ctx,target,category))
    else:
        assert 'OUTCOME_UNKNOWN' in asyncio.run(server.set_research(ctx,target,category))
    result = asyncio.run(server.set_research(ctx,target,category))
    assert (label if boundary != 'throw' else 'OUTCOME_UNKNOWN') in result
    assert conn.writes == (1,0,0)


@pytest.mark.parametrize('category,label',[('tech','RESEARCHING'),('civic','PROGRESSING')])
def test_completed_repeatable_research_can_be_selected_again(category,label):
    conn=SelectionConn();state=GameState(conn)
    conn.lua.execute("""
completed=true
local tech=GameInfo.Technologies.TECH_POTTERY
tech.Repeatable=true;tech.TechnologyType='TECH_FUTURE_TECH'
GameInfo.Technologies.TECH_FUTURE_TECH=tech
local civic=GameInfo.Civics.CIVIC_PARTIAL
civic.Repeatable=true;civic.CivicType='CIVIC_FUTURE_CIVIC';GameInfo.Civics.CIVIC_FUTURE_CIVIC=civic
""")
    options=conn.query()
    assert options.available_techs and options.available_civics
    target='TECH_FUTURE_TECH' if category=='tech' else 'CIVIC_FUTURE_CIVIC'
    result=asyncio.run(server.set_research(make_ctx(game=state),target,category))
    assert result.startswith(label+'|') and conn.writes==(1,0,0)


def test_era_window_for_locked_previews_keeps_native_eligible_far_ahead_civic():
    conn=SelectionConn()
    conn.lua.execute("""
local era={Index=4,EraType='ERA_INDUSTRIAL'};local old=GameInfo.Eras
GameInfo.Eras=setmetatable({[4]=era},{__call=function()
 local entries={old[0],era};local i=0;return function() i=i+1;return entries[i] end end})
GameInfo.Civics.CIVIC_PARTIAL.EraType='ERA_INDUSTRIAL'
""")
    assert any(c.civic_type=='CIVIC_PARTIAL' for c in conn.query().available_civics)


@pytest.mark.parametrize("trait,expected", [
    ("CIV", {"Unique district", "Basic building", "Basic unit", "Hacienda"}),
    ("LEADER", {"Basic district", "Unique building", "Basic unit"}),
    ("OTHER", {"Basic district", "Basic building", "Foreign unit"}),
    ("LATER", {"Basic building"}),
])
def test_unlocks_use_player_traits_and_global_replacements(trait, expected):
    conn = SelectionConn()
    conn.lua.globals().who = trait
    conn.lua.execute("""
local function rows(list)
    return function()
        local i=0
        return function() i=i+1;return list[i] end
    end
end
PlayerConfigurations[0].GetLeaderTypeName=function() return "LEADER_TEST" end
GameInfo.CivilizationTraits=rows({{CivilizationType="CIVILIZATION_SUMERIA",TraitType=who}})
GameInfo.LeaderTraits=rows({{LeaderType="LEADER_TEST",TraitType="SHARED"}})
GameInfo.Units=rows({
    {UnitType="BASE",Name="Basic unit",PrereqTech="TECH_POTTERY"},
    {UnitType="OTHER",Name="Foreign unit",PrereqTech="TECH_POTTERY",TraitType="OTHER"},
    {UnitType="LATER",Name="Later unit",PrereqTech="TECH_OTHER",TraitType="LATER"}})
GameInfo.UnitReplaces=rows({{CivUniqueUnitType="OTHER",ReplacesUnitType="BASE"},
                           {CivUniqueUnitType="LATER",ReplacesUnitType="BASE"}})
GameInfo.Districts=rows({{DistrictType="D",Name="Basic district",PrereqTech="TECH_POTTERY"},
    {DistrictType="UD",Name="Unique district",PrereqTech="TECH_POTTERY",TraitType="CIV"}})
GameInfo.DistrictReplaces=rows({{CivUniqueDistrictType="UD",ReplacesDistrictType="D"}})
GameInfo.ExcludedDistricts=rows({{TraitType="LATER",DistrictType="D"}})
GameInfo.Buildings=rows({{BuildingType="B",Name="Basic building",PrereqTech="TECH_POTTERY"},
    {BuildingType="UB",Name="Unique building",PrereqTech="TECH_POTTERY",TraitType="LEADER"}})
GameInfo.BuildingReplaces=rows({{CivUniqueBuildingType="UB",ReplacesBuildingType="B"}})
GameInfo.Improvements=rows({{ImprovementType="H",Name="Hacienda",TraitType="CIV",PrereqTech="TECH_POTTERY"}})
GameInfo.DiplomaticActions=rows({{DiplomaticActionType="DIPLO",Name="Access",TraitType="SHARED",InitiatorPrereqTech="TECH_POTTERY"}})
""")
    tech, = conn.query().available_techs
    assert set(tech.unlocks.split(", ")) == expected | {"Access"}


@pytest.mark.parametrize("field", ["target", "domain", "noop"])
def test_selected_research_must_match_receipt_details_and_submission(field):
    class Changed(SelectionConn):
        damaged = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            before, after = {"target": ("|RESEARCHING|TECH_POTTERY", "|RESEARCHING|TECH_WRITING"),
                             "domain": ("|RESEARCHING|", "|PROGRESSING|"),
                             "noop": ("|RESEARCHING|", "|ALREADY_SELECTED|")}[field]
            return [r.replace(before, after) if self.damaged and r.startswith('CHOICE_CONFIRMED|') else r for r in rows]

    conn = Changed()
    state = GameState(conn)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.set_research("TECH_POTTERY"))
    conn.damaged = False
    assert asyncio.run(state.set_research("TECH_POTTERY")) == 'RESEARCHING|TECH_POTTERY'
    assert conn.writes == (1, 0, 0)


@pytest.mark.parametrize("category,table,target,field", [
    ("tech", "Technologies", "TECH_POTTERY", "TechnologyType"),
    ("civic", "Civics", "CIVIC_PARTIAL", "CivicType"),
])
@pytest.mark.parametrize("damage", ["sentinel", "name", "hash_after_submit"])
def test_selection_requires_stable_research_identity(category, table, target, field, damage):
    conn = SelectionConn()
    state = GameState(conn)
    ctx = make_ctx(game=state)
    row = conn.lua.globals().GameInfo[table][target]
    if damage == "hash_after_submit":
        conn.lose_reply = True
        assert "OUTCOME_UNKNOWN" in asyncio.run(server.set_research(ctx, target, category))
        row.Hash += 1
    elif damage == "sentinel":
        row.Index = -1
        conn.lua.execute("current_tech=-1;current_civic=-1")
    else:
        row[field] = "DIFFERENT"
    result = asyncio.run(server.set_research(ctx, target, category))
    if damage == "hash_after_submit":
        assert "OUTCOME_UNKNOWN" in result and conn.writes == (1, 0, 0)
        row.Hash -= 1
        assert asyncio.run(server.set_research(ctx, target, category)).outcome["status"] == "confirmed"
        assert conn.writes == (1, 0, 0)
    else:
        assert "CHOICE_REFUSED" in result and conn.writes == (0, 0, 0)
