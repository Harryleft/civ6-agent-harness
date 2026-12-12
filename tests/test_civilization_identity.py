"""Stable identity through real queries, with an isolated Lua 5.1 native API."""

import asyncio
import json

from lupa.lua51 import LuaRuntime
import pytest

from civ_api import LuaError
from civ_api import GameState
from civ_api import narrate_overview


def _json_frame(prefix, *rows):
    payload = json.dumps({"schema_version": 1, "rows": list(rows)}, separators=(",", ":"))
    return [f"{prefix}|{payload}"]


def _civ_row(player_id=1, *, has_met=True):
    return [
        "CIV", player_id, "Egypt" if has_met else "Unmet Civilization",
        "Cleopatra" if has_met else "Unknown Leader", has_met, False,
        "NEUTRAL" if has_met else "UNKNOWN", 0, 1 if has_met else 0,
        has_met, False, False, False,
    ]


class IdentityConn:
    """Only the native boundary is fake; builders and parsers run unchanged."""

    def __init__(self):
        self.lua = LuaRuntime()
        self.rows = []
        self.calls = []
        self.lua.globals().print = lambda row: self.rows.append(str(row))
        self.lua.execute('''
local function empty() return ipairs({}) end
local collection={Members=empty}
local diplo={
    HasMet=function(_,other) return other~=3 end,
    IsAtWarWith=function() return false end,
    GetGrievancesAgainst=function() return 0 end,
    GetVisibilityOn=function() return 1 end,
    HasDelegationAt=function() return false end,
    HasEmbassyAt=function() return false end,
}
Game={GetWinningTeam=function() return -1 end, GetLocalPlayer=function() return 0 end,
      GetCurrentGameTurn=function() return 1 end,
      GetEras=function() return {
          GetCurrentEra=function() return 0 end,
          GetPlayerCurrentScore=function() return 0 end,
          GetPlayerDarkAgeThreshold=function() return 0 end,
          GetPlayerGoldenAgeThreshold=function() return 0 end} end}
GameConfiguration={GetValue=function() return 0 end}
Locale={Lookup=function(text) return text end}
GameInfo={Technologies={},Civics={},Units={},Governments={},Religions={},
          DiplomaticStates={[3]={StateType="DIPLO_STATE_NEUTRAL",Hash=1234}},
          Eras={[0]={Name="Ancient"}},Victories={}}
Map={GetPlotCount=function() return 0 end}
PlayersVisibility={[0]={IsRevealed=function() return false end}}
Players,PlayerConfigurations={},{}
identity_reads={}
for owner=0,3 do
    local id=owner
    local civs={[0]="CIVILIZATION_BABYLON_STK",[1]="CIVILIZATION_EGYPT",
                [2]="CIVILIZATION_EGYPT",[3]="CIVILIZATION_HIDDEN"}
    local leaders={[0]="LEADER_HAMMURABI",[1]="LEADER_CLEOPATRA",
                   [2]="LEADER_CLEOPATRA_ALT",[3]="LEADER_HIDDEN"}
    PlayerConfigurations[id]={
        GetCivilizationShortDescription=function() return id==0 and "巴比伦" or "Egypt" end,
        GetLeaderName=function() return id==0 and "汉谟拉比" or "Cleopatra" end,
        GetCivilizationTypeName=function()
            identity_reads[#identity_reads+1]="civ:"..id
            assert(id~=3,"unmet civilization type must not be read")
            return civs[id]
        end,
        GetLeaderTypeName=function()
            identity_reads[#identity_reads+1]="leader:"..id
            assert(id~=3,"unmet leader type must not be read")
            return leaders[id]
        end,
    }
    Players[id]={
        IsAlive=function() return true end,IsMajor=function() return true end,
        GetDiplomacy=function() return diplo end,
        GetDiplomaticAI=function() return {
            GetDiplomaticStateIndex=function() return 3 end,
            GetDiplomaticModifiers=function() return {} end} end,
        GetCities=function() return collection end,GetUnits=function() return collection end,
        GetScore=function() return 10 end,GetFavor=function() return 0 end,
        GetFavorPerTurn=function() return 0 end,
        GetTreasury=function() return {
            GetGoldBalance=function() return 30 end,GetGoldYield=function() return 5 end,
            GetTotalMaintenance=function() return 1 end} end,
        GetTechs=function() return {
            GetResearchingTech=function() return -1 end,
            GetScienceYield=function() return 2 end} end,
        GetCulture=function() return {
            GetProgressingCivic=function() return -1 end,
            GetCultureYield=function() return 1 end,
            GetCurrentGovernment=function() return -1 end} end,
        GetReligion=function() return {
            GetFaithBalance=function() return 0 end,
            GetReligionTypeCreated=function() return -1 end} end,
    }
end
''')

    async def execute_write(self, source):
        self.calls.append(source)
        self.rows.clear()
        try:
            self.lua.execute(source)
        except Exception as error:
            raise LuaError(str(error)) from error
        return [row for row in self.rows if row != "---END---"]

    async def execute_read(self, source):
        return await self.execute_write(source)

    async def disconnect(self):
        pass


@pytest.mark.parametrize("native_value", ["nil", "42", '"Babylon"', '"LEADER_BAD|injected"', 'error("API unavailable")'])
def test_unavailable_or_invalid_native_identity_does_not_break_other_facts(native_value):
    from civ_api import narrate_diplomacy

    conn = IdentityConn()
    conn.lua.execute(f'''
for i=0,2 do
    PlayerConfigurations[i].GetCivilizationTypeName=function() return {native_value} end
    PlayerConfigurations[i].GetLeaderTypeName=nil
end
''')
    game = GameState(conn)
    overview = asyncio.run(game.get_game_overview())
    rivals = asyncio.run(game.get_diplomacy())
    assert overview.civilization_type is None and overview.leader_type is None
    assert overview.civ_name == "巴比伦" and overview.gold == 30
    assert all(c.civilization_type is None and c.leader_type is None for c in rivals)
    assert rivals[0].diplomatic_state == "NEUTRAL"
    assert "civilization_type=unknown | leader_type=unknown" in narrate_overview(overview)
    assert "civilization_type=unknown | leader_type=unknown" in narrate_diplomacy(rivals)


class ResponseConn:
    """A recorded native response; subsequent optional bootstrap is unavailable."""

    def __init__(self, rows):
        self.rows = rows

    async def execute_write(self, source):
        if self.rows is None:
            raise LuaError("optional query unavailable")
        rows, self.rows = self.rows, None
        return rows


@pytest.mark.parametrize("marker", [
    None,
    ["IDENTITY", 9, "CIVILIZATION_WRONG", "LEADER_WRONG"],
    ["IDENTITY", "²", "CIVILIZATION_WRONG", "LEADER_WRONG"],
])
def test_missing_or_wrong_player_diplomacy_record_preserves_unknown_identity(marker):
    rows = _json_frame("DIPLOMACY_JSON", _civ_row(), *([marker] if marker else []))
    rival, = asyncio.run(GameState(ResponseConn(rows)).get_diplomacy())
    assert rival.civilization_type is None and rival.leader_type is None


def test_native_identity_does_not_reveal_random_agenda_below_required_visibility():
    conn = IdentityConn()
    conn.lua.execute('''
Players[1].GetAgendaTypes=function() return {11,12} end
GameInfo.Agendas={
    [11]={Index=11,Name="Historical agenda",Description="Known preferences"},
    [12]={Index=12,Name="Secret random agenda",Description="Hidden preferences"},
    AGENDA_HISTORY={Index=11},
}
GameInfo.HistoricalAgendas=function()
    local done=false
    return function()
        if done then return nil end
        done=true
        return {LeaderType="LEADER_CLEOPATRA",AgendaType="AGENDA_HISTORY"}
    end
end
''')
    first, _, _ = asyncio.run(GameState(conn).get_diplomacy())
    assert first.leader_type == "LEADER_CLEOPATRA"
    assert [(agenda.category, agenda.name) for agenda in first.agendas] == [
        ("HISTORICAL", "Historical agenda"), ("HIDDEN", "???")]
    from civ_api import narrate_diplomacy
    text = narrate_diplomacy([first])
    assert "Secret random agenda" not in text and "Hidden preferences" not in text


def test_overview_uses_treasury_unit_upkeep_and_keeps_native_score_labels():
    conn = IdentityConn()
    conn.lua.execute("""
local treasury=Players[0]:GetTreasury()
treasury.GetUnitMaintenance=function()return 2 end
Players[0].GetTreasury=function()return treasury end
local unit={GetType=function()return 7 end}
Players[0].GetUnits=function()return{Members=function()return ipairs({unit})end}end
GameInfo.Units[7]={Name='Army',Maintenance=6}
GameInfo.ScoringCategories=function()
 local row={Index=0,CategoryType='CATEGORY_EMPIRE',Name='International|Ranking',Multiplier=1}
 return function()local result=row;row=nil;return result end
end
Players[0].GetCategoryScore=function()return 3 end
""")
    overview = asyncio.run(GameState(conn).get_game_overview())
    assert overview.unit_maintenance == 2
    assert overview.score_categories[0].name == 'International|Ranking'


def test_overview_excludes_already_completed_nonrepeatable_research():
    conn = IdentityConn()
    conn.lua.execute("""
GameInfo.Civics={[48]={Name="Globalization",Repeatable=false}}
GameInfo.Technologies={[12]={Name="Future Tech",Repeatable=true}}
local culture,techs=Players[0]:GetCulture(),Players[0]:GetTechs()
culture.GetProgressingCivic=function() return 48 end
culture.HasCivic=function(_,idx) return idx==48 end
techs.GetResearchingTech=function() return 12 end
techs.HasTech=function() return true end
Players[0].GetCulture=function()return culture end
Players[0].GetTechs=function()return techs end
""")
    overview = asyncio.run(GameState(conn).get_game_overview())
    assert overview.current_civic == "None"
    assert overview.current_research == "Future Tech"


def test_missing_diplomatic_state_definition_never_guesses_by_index():
    conn = IdentityConn()
    conn.lua.execute("GameInfo.DiplomaticStates=nil")
    assert asyncio.run(GameState(conn).get_diplomacy())[0].diplomatic_state == "UNKNOWN"
