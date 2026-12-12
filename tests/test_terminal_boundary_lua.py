"""Terminal outcome and save boundaries through real GameState and Lua 5.1."""

import asyncio
import json
import sys

import pytest

from lupa.lua51 import LuaRuntime

from civ_api import GameState


class TerminalConn:
    def __init__(self):
        self.lua=LuaRuntime()
        self.rows=[]
        self.calls=[]
        self.fail_ingame=False
        self.extra_rows=[]
        self.lua.globals().print=lambda row:self.rows.append(str(row))
        self.lua.execute('''
winner,selector=17,-77
teams={[0]=3,[1]=1,[2]=17}
alive=true
Game={GetLocalPlayer=function() return 0 end,
      GetCurrentGameTurn=function() return 244 end,GetGameEndTurn=function() return 0 end,
      GetWinningTeam=function() return winner,selector end}
GameInfo={Victories={[-77]={VictoryType="VICTORY_TECHNOLOGY"}}}
Locale={Lookup=function(value) return value end}
Players,PlayerConfigurations={},{}
for id=0,2 do
    local owner=id
    Players[id]={IsMajor=function() return true end,IsAlive=function() return owner~=0 or alive end,
        GetTeam=function() return teams[owner] end,
        GetStats=function() return {
            GetTourism=function() return 9999 end,
            GetScienceVictoryPoints=function() return 36 end,
            GetScienceVictoryPointsTotalNeeded=function() return 33.5 end,
            GetDiplomaticVictoryPoints=function() return 20 end,
        } end,
        GetCulture=function() return {GetStaycationers=function() return 1 end} end,
    }
    local name=owner==2 and "Sweden" or "Sumeria"
    PlayerConfigurations[id]={GetCivilizationShortDescription=function() return name end,
                              GetLeaderName=function() return owner==2 and "Kristina" or "Gilgamesh" end}
end
ContextPtr={LookUpControl=function() return {IsHidden=function() return true end} end}
''')

    def execute(self,context,source):
        self.calls.append(context)
        if context=='write' and self.fail_ingame:
            raise ConnectionError('InGame unavailable')
        self.rows.clear()
        self.lua.execute(source)
        return [row for row in self.rows if row!='---END---']+self.extra_rows

    async def execute_write(self,source,**kwargs):
        return self.execute('write',source)

    async def execute_read(self,source,**kwargs):
        return self.execute('read',source)


def run(awaitable):
    return asyncio.run(awaitable)


class SaveBoundaryConn(TerminalConn):
    def __init__(self,directory):
        super().__init__()
        self.terminal_after_overview=False
        self.lua.globals().write_save=lambda name:(directory/(name+'.Civ6Save')).write_bytes(b'native completed checkpoint')
        self.lua.execute('''
GameConfiguration={GetValue=function() return 719665280 end}
PlayerConfigurations[0].GetCivilizationTypeName=function() return "CIVILIZATION_SUMERIA" end
save_requests,save_adds=0,0
UI={GetInterfaceMode=function() return 1 end}
InterfaceModeTypes={SELECTION=1,CINEMATIC=2}
finish_save=true
local listeners={}
Events={SaveComplete={
    Add=function(handler) save_adds=save_adds+1; listeners[handler]=true end,
    Remove=function(handler) listeners[handler]=nil end,
}}
function emit_save_complete()
    local callbacks={}
    for handler in pairs(listeners) do table.insert(callbacks,handler) end
    for _,handler in ipairs(callbacks) do handler() end
end
Network={SaveGame=function(file)
    save_requests=save_requests+1
    if finish_save then
        write_save(file.Name)
        emit_save_complete()
    end
    return true
end}
SaveLocations={LOCAL_STORAGE=1}
SaveTypes={SINGLE_PLAYER=2}
''')

    def execute(self,context,source):
        from civ_api import lua as lq
        if source==lq.build_overview_query():
            self.calls.append(context)
            if self.terminal_after_overview:
                self.lua.execute('winner=17')
            rows = [["OVERVIEW", 244, 0, "Sumeria", "Gilgamesh", 822, 72, 123.6, 54.2,
                     1394, "Refining", "Mobilization", 2, 7, 326, 287, 6, 27, 119, 47]]
            return ["OVERVIEW_JSON|" + json.dumps({"schema_version": 1, "rows": rows})]
        return super().execute(context,source)


@pytest.fixture
def save_environment(monkeypatch,tmp_path):
    from civ_api import checkpoints, game_launcher, game_lifecycle
    monkeypatch.setattr(game_launcher,'SINGLE_SAVE_DIR',str(tmp_path))
    monkeypatch.setattr(checkpoints,'CHECKPOINT_DIR',tmp_path/'metadata')
    # 文件与事件双证据测试保留 Windows 调度余量，不改变运行层实际超时。
    monkeypatch.setattr(game_lifecycle,'SAVE_CONFIRM_TIMEOUT',0.2 if sys.platform == 'win32' else 0.03)
    monkeypatch.setattr(game_lifecycle,'SAVE_POLL_INTERVAL',0.001)
    assert checkpoints.begin_baseline_run() is None
    return tmp_path


def test_confirmed_terminal_rejects_save_without_native_request_listener_or_new_pending(save_environment):
    conn=SaveBoundaryConn(save_environment)
    state=GameState(conn)
    result=run(state.save_game('terminal'))
    assert result.startswith('Error: GAME_OVER|'),result
    assert not state.save_pending
    assert conn.lua.globals().save_requests==conn.lua.globals().save_adds==0
    assert not (save_environment/'terminal.Civ6Save').exists()


@pytest.mark.parametrize('setup',[
    'selector=nil',
    'selector=999',
    'selector=1.5; GameInfo.Victories[1.5]=GameInfo.Victories[-77]',
    'selector=math.huge; GameInfo.Victories[math.huge]=GameInfo.Victories[-77]',
    'selector=true; GameInfo.Victories[true]=GameInfo.Victories[-77]',
    'GameInfo.Victories=nil',
    'GameInfo.Victories[-77].VictoryType=nil',
    'GameInfo.Victories[-77].VictoryType=12',
    'GameInfo.Victories[-77].VictoryType=""',
    'GameInfo.Victories=setmetatable({},{__index=function() error("type unavailable") end})',
])
def test_missing_or_malformed_type_stays_unknown_despite_high_progress(setup):
    conn=TerminalConn()
    conn.lua.execute(setup)
    status=run(GameState(conn).check_game_over())
    assert status is not None and status.is_defeat
    assert status.victory_type=='Unknown'
    assert conn.calls==['write']


@pytest.mark.parametrize('fallback',[False,True])
def test_player_elimination_remains_terminal_without_a_formal_winning_team(fallback):
    conn=TerminalConn()
    conn.fail_ingame=fallback
    conn.lua.execute('winner=nil; alive=false')
    status=run(GameState(conn).check_game_over())
    assert status is not None and status.is_defeat and not status.player_alive
    assert status.victory_type=='Elimination'


def test_end_turn_does_not_override_native_victory_type():
    conn = TerminalConn()
    conn.lua.execute('Game.GetGameEndTurn=function() return 244 end')
    status = run(GameState(conn).check_game_over())
    assert status.is_defeat and status.victory_type == "VICTORY_TECHNOLOGY"


def test_unreadable_winner_or_liveness_does_not_report_active_game():
    conn = TerminalConn()
    conn.lua.execute('Game.GetWinningTeam=function() error("winner unavailable") end')
    with pytest.raises(ValueError, match="outcome unknown"):
        run(GameState(conn).check_game_over())
    assert conn.calls == ['write', 'read']
    conn.lua.execute('Game.GetWinningTeam=function() return -1 end; Players[0].IsAlive=function() return nil end')
    with pytest.raises(ValueError, match="outcome unknown"):
        run(GameState(conn).check_game_over())


@pytest.mark.parametrize("patch", [
    "winner=-2",
    "teams[0]=nil",
    "teams[0]=false",
    "teams[0]='17'",
    "teams[0]=-1",
])
def test_invalid_team_identity_cannot_determine_victory_or_defeat(patch):
    conn = TerminalConn()
    conn.lua.execute(patch)
    with pytest.raises(ValueError, match="outcome unknown"):
        run(GameState(conn).check_game_over())


def test_exclusive_native_end_is_not_the_last_playable_turn():
    conn = TerminalConn()
    conn.lua.execute('winner=nil; Game.GetMaxTurns=nil; Game.GetGameEndTurn=function() return 245 end')
    assert run(GameState(conn).check_game_over()) is None
    conn.lua.execute('Game.GetCurrentGameTurn=function() return 245 end')
    with pytest.raises(ValueError, match="outcome unknown"):
        run(GameState(conn).check_game_over())
