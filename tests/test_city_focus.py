"""Explicit citizen yield targets through GameState and a Lua 5.1 native seam."""
import asyncio
import pytest
from test_unit_readiness import ReadyConn
from civ_api import GameState

run = asyncio.run


class FocusConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
favored,ignored,commands,focus_queue={},{},{},{}
focus_deferred=false;city_missing=false
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
local names={"YIELD_FOOD","YIELD_PRODUCTION","YIELD_GOLD","YIELD_SCIENCE","YIELD_CULTURE","YIELD_FAITH"}
local yieldRows={}
GameInfo.Yields=setmetatable({}, {__call=function()
 local i=0;return function() i=i+1;return yieldRows[i] end
end})
for i,name in ipairs(names) do
 local row={Index=i-1,YieldType=name};yieldRows[i]=row;GameInfo.Yields[name]=row
 favored[i-1]=false;ignored[i-1]=false
end
citizens={IsFavoredYield=function(_,i) return favored[i] end,
 IsDisfavoredYield=function(_,i) return ignored[i] end}
city={id=262147,owner=0,x=26,y=17,GetID=function(self) return self.id end,
 GetOwner=function(self) return self.owner end,GetX=function(self) return self.x end,
 GetY=function(self) return self.y end,GetCitizens=function() return citizens end}
CityCommandTypes={SET_FOCUS=12,PARAM_FLAGS=1,PARAM_YIELD_TYPE=2,PARAM_DATA0=3}
function applyFocus(command)
 if command.flag==0 then favored[command.yield]=command.value==1
 elseif command.flag==1 then ignored[command.yield]=command.value==1 end
end
CityManager={GetCity=function(owner,id) if not city_missing and owner==city.owner and id==city.id%65536 then return city end end,
 RequestCommand=function(c,kind,params)
  if kind~=12 or (params[3]~=0 and params[3]~=1) then error("official SET_FOCUS requires PARAM_DATA0") end
  local command={flag=params[1],yield=params[2],value=params[3]}
  table.insert(commands,command)
  if focus_deferred then table.insert(focus_queue,command) else applyFocus(command) end
 end}
''')


@pytest.fixture
def quick_focus(monkeypatch):
    from civ_api import game_state as module
    monkeypatch.setattr(module, "ACTION_CONFIRM_TIMEOUT", .015)
    monkeypatch.setattr(module, "ACTION_CONFIRM_INTERVAL", .001)


def test_default_clears_all_favored_and_ignored_then_is_noop():
    conn = FocusConn();state = GameState(conn)
    conn.lua.execute('favored[0]=true;favored[1]=true;ignored[5]=true')
    assert run(state.set_city_focus(262147, "default")).startswith("FOCUS_CLEARED|")
    assert conn.lua.eval('not favored[0] and not favored[1] and not ignored[5]') is True
    assert conn.lua.eval('#commands') == 3
    assert all(command.value == 0 for command in conn.lua.globals().commands.values())
    assert run(state.set_city_focus(262147, "default")).startswith("NO_CHANGE|")
    assert conn.lua.eval('#commands') == 3


@pytest.mark.parametrize('change', [
    'seed=99', 'turn=42', 'city.id=327683', 'city.owner=1', 'city.x=27',
    'city_missing=true', 'favored[0]=nil', '__civmcpCityFocus[3].token="other"',
])
def test_unknown_confirmation_preserves_gate_after_world_city_or_receipt_changes(change, quick_focus):
    conn = FocusConn();state = GameState(conn)
    conn.lua.execute('focus_deferred=true')
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    assert state.pending_action_summary
    assert conn.lua.eval('#commands') == 1


def test_no_change_is_a_verified_read_without_an_engine_submission():
    conn = FocusConn()
    state = GameState(conn)
    for focus, changed in (("default", False), ("gold", True), ("gold", False), ("default", True)):
        outcome = run(state.set_city_focus(262147, focus)).outcome
        assert outcome["status"] == "confirmed"
        assert outcome["data"]["submitted"] is changed
        assert outcome["data"]["entity"] == ["city", 262147]
        assert outcome["data"]["focus"] == ("YIELD_GOLD" if focus == "gold" else "DEFAULT")
    assert conn.lua.eval("#commands") == 2


@pytest.mark.parametrize("city", [3, 327683, -1, True, 2**54])
def test_invalid_or_reused_city_number_refuses_locally_or_during_read(city):
    conn = FocusConn()
    outcome = run(GameState(conn).set_city_focus(city, "food")).outcome
    assert outcome["status"] == "not_submitted" and outcome["data"]["submitted"] is False
    assert outcome["code"] in {"CITY_ID_CHANGED", "FOCUS_INVALID"}
    assert conn.lua.eval("#commands") == 0


@pytest.mark.parametrize("setup", [
    "busy=true", "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "city.y=-1", "city.x=nil",
    "favored[2]=true;ignored[2]=true",
    "GameInfo.Yields.YIELD_FOOD.Index=8",
    """local iter=getmetatable(GameInfo.Yields).__call
       getmetatable(GameInfo.Yields).__call=function()
        local nextRow=iter()
        return function()local row=nextRow();if row and row.Index<5 then return row end end
       end""",
])
def test_unavailable_city_or_incomplete_preferences_cannot_authorize_focus(setup, quick_focus):
    conn = FocusConn()
    conn.lua.execute(setup)
    result = run(GameState(conn).set_city_focus(262147, "production"))
    assert conn.lua.eval("#commands") == 0
    assert result.outcome["status"] == "not_submitted"


@pytest.mark.parametrize("fault", ["wrong city", "conflicting focus", "false goal", "truncated", "extra error"])
def test_corrupt_preparation_cannot_manufacture_a_no_change_result(fault):
    class Corrupt(FocusConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if any(s.startswith("CITY_FOCUS_GOAL|") for s in rows):
                if fault == "wrong city":
                    rows[0] = rows[0].replace("262147", "327683")
                elif fault == "conflicting focus":
                    rows.append("FOCUS|YIELD_GOLD|favored")
                elif fault == "false goal":
                    rows[2] = rows[1].replace("CURRENT", "GOAL")
                elif fault == "truncated":
                    rows.pop()
                else:
                    rows.append("ERR:FOCUS_STATE_UNKNOWN")
            return rows
    conn = Corrupt()
    result = run(GameState(conn).set_city_focus(262147, "food" if fault == "false goal" else "default"))
    assert not result.startswith("NO_CHANGE")
    assert result.outcome["status"] == "not_submitted" and not conn.lua.eval("#commands")


@pytest.mark.parametrize("after_first", [
    "city.owner=1", "city.id=327683", "city.x=20", "city_missing=true", "busy=true",
    "turn=42", "seed=10", "Game.GetWinningTeam=function()return 1 end",
    "GameConfiguration.IsPaused=function()return true end",
    "Players[0].IsTurnActive=function()return false end",
    "return false", "return 0",
])
def test_partial_focus_change_does_not_continue_or_repeat(after_first, quick_focus):
    conn = FocusConn()
    conn.lua.execute(f"""
    favored[0]=true
    local send=CityManager.RequestCommand
    CityManager.RequestCommand=function(...)
     send(...)
     if #commands==1 then {after_first} end
    end
    """)
    state = GameState(conn)
    for _ in range(2):
        result = run(state.set_city_focus(262147, "production"))
        assert conn.lua.eval("#commands") == 1
        assert "OUTCOME_UNKNOWN" in result and state.pending_action_summary


@pytest.mark.parametrize("damage", ["mixed", "busy", "city", "world"])
def test_focus_confirmation_checks_the_whole_read_and_recovers_without_replay(damage, quick_focus):
    class ReadBack(FocusConn):
        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if damage == "mixed" and any(s.startswith("CITY_FOCUS_CONFIRMED|") for s in rows):
                rows.append("CITY_FOCUS_OBSERVED|262147|unknown")
            return rows

    conn = ReadBack()
    state = GameState(conn)
    conn.lua.execute("focus_deferred=true")
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    conn.lua.execute("applyFocus(focus_queue[1])")
    if damage == "busy":
        conn.lua.execute("busy=true")
    if damage in ("city", "world"):
        change = "city.owner=1" if damage == "city" else "turn=42"
        conn.lua.execute(f"citizens.IsDisfavoredYield=function(_,i) if i==5 then {change} end;return false end")
    assert "OUTCOME_UNKNOWN" in run(state.set_city_focus(262147, "food"))
    assert state.pending_action_summary and conn.lua.eval("#commands") == 1
    if damage in ("busy", "mixed"):
        damage = None
        conn.lua.execute("busy=false")
        assert run(state.set_city_focus(262147, "food")).startswith("FOCUS_SET|")
        assert conn.lua.eval("#commands") == 1
