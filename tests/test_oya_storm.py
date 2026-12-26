"""Oya's adjacent damage and healing through public actions and Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, parse_command, server
from test_server import make_ctx
from test_unit_effect_confirmation import EffectConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class OyaConn(EffectConn):
    def __init__(self):
        super().__init__()
        self.lua.execute("""
GameConfiguration.IsPaused=function() return false end
Players[0].IsTurnActive=function() return true end
GameInfo.Units[1]={UnitType="UNIT_HERO_OYA"}
GameInfo.UnitCommands.UNITCOMMAND_AREA_DAMAGE_HEAL={Hash=-81}
UnitPropertyKeys={LifespanRemaining="life"}
u.life=8
u.GetProperty=function(self,k) return self[k] end
u.GetActionCharges=function(self) return self.charges end
Events.UnitCommandStarted=event()
strength=23
DB={Query=function(sql)
 assert(sql:find("TypeProperties") and sql:find("UNITCOMMAND_AREA_DAMAGE_HEAL") and sql:find("STRENGTH"))
 return {{Value=tostring(strength)}}
end}
Players[0].GetDiplomacy=function() return {IsAtWarWith=function(_,owner) return owner==1 end} end
for i=1,2 do
 Players[i]={IsBarbarian=function() return false end,GetUnits=Players[0].GetUnits}
end
function neighbor(id,owner,damage,x)
 local t=addUnit(id,true,0)
 t.owner,t.kind,t.damage,t.x,t.y=owner,4,damage,x,17
 t.GetOwner,t.GetType,t.GetX,t.GetY=u.GetOwner,u.GetType,u.GetX,u.GetY
 t.GetMaxDamage=function() return 100 end
 t.GetDamage=function(self) return self.damage end
 return t
end
friend=neighbor(196609,0,12,18)
enemy=neighbor(196610,1,15,20)
neutral=neighbor(196611,2,32,20)
hidden=neighbor(196612,1,55,20)
PlayersVisibility={[0]={IsVisible=function() return true end,IsUnitVisible=function(_,v) return v~=hidden end}}
DirectionTypes={NUM_DIRECTION_TYPES=6};MapLayers={ANY=-1}
Map.GetAdjacentPlot=function(x,y,d)
 assert(x==19 and y==17)
 if d==0 or d==3 then return {GetX=function() return d==0 and 18 or 20 end,GetY=function() return 17 end} end
end
Units={GetUnitsInPlotLayerID=function(x,y,layer)
 assert(layer==-1 and y==17)
 if x==18 then return {friend} end
 if x==20 then return {enemy,neutral,hidden} end
 error("unexpected plot")
end}
UnitManager.CanStartCommand=function(actor,op,visible,results)
 assert(actor==u and op==-81 and visible==false and results==true)
 if changeWar and checked then Players[0].GetDiplomacy=function() return {IsAtWarWith=function() return false end} end end
 checked=true
 return u.allowed
end
function applyStorm()
 Events.UnitCommandStarted.Fire(0,u.id,command or -81)
 u.charges=u.charges-1;u.moves=0
 friend.damage=math.max(0,friend.damage-strength)
 enemy.damage=enemy.damage+strength
 if enemy.damage>=100 then
  units[enemy.id]=nil
  if not missingEvent then Events.UnitRemovedFromMap.Fire(1,enemy.id) end
 end
end
UnitManager.RequestCommand=function(actor,op,...)
 assert(actor==u and op==-81 and select("#",...)==0)
 table.insert(submissions,op)
 if not deferred then applyStorm() end
 if fail_request then return false end
end
""")


def storm(state):
    return asyncio.run(server.unit_action(make_ctx(game=state), 196608, "oya_storm"))


def test_storm_reads_actual_strength_caps_healing_and_preserves_hero_on_last_charge():
    cmd = parse_command("unit oya-storm 196608 --dry-run")
    assert cmd.tool == "unit_action" and cmd.arguments == {"unit_id": 196608, "action": "oya_storm"}
    conn = OyaConn()
    state = GameState(conn)
    result = storm(state)
    assert result.startswith("OYA_STORM|unit:196608|charges_remaining:1|"), result
    assert "damage:23|healing:12|kills:0" in result
    assert storm(state).outcome["status"] == "not_submitted"
    conn.lua.execute("turn=turn+1;u.life=7;u.moves=3;strength=17;enemy.damage=90")
    result = storm(state)
    assert "charges_remaining:0" in result and "damage:10|healing:0|kills:1" in result, result
    assert conn.lua.eval("units[196608]==u and #submissions==2 and Events.UnitCommandStarted.Count()==0")


@pytest.mark.parametrize("change", [
    "changeWar=true", "u.id=262144", "u.owner=1", 'GameInfo.Units[1].UnitType="UNIT_HERO_MAUI"',
    "u.charges=0", "u.life=0", "u.allowed=false", "u.allowed=nil", "strength=nil",
    "PlayersVisibility[0].IsUnitVisible=function() return false end;friend.damage=0",
])
def test_ineligible_or_unobservable_storm_does_not_spend(change):
    conn = OyaConn()
    conn.lua.execute(change)
    assert storm(GameState(conn)).outcome["status"] == "not_submitted"
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("change", [
    "friend.damage=12", "enemy.damage=36", "enemy.id=262146", "u.id=262144",
    "u.moves=1", "u.charges=2", "turn=turn+1", "units[196608]=nil",
])
def test_incomplete_or_changed_effect_never_confirms_or_recasts(change):
    conn = OyaConn()
    state = GameState(conn)
    conn.lua.execute("deferred=true")
    assert "OUTCOME_UNKNOWN" in storm(state)
    conn.lua.execute("applyStorm();" + change)
    assert "OUTCOME_UNKNOWN" in storm(state)
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.end_turn())
    assert conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", ["missingEvent=true;enemy.damage=90", "command=-80", "fail_request=true"])
def test_missing_or_wrong_event_or_rejected_response_is_not_evidence(change):
    conn = OyaConn()
    conn.lua.execute(change)
    assert "OUTCOME_UNKNOWN" in storm(GameState(conn))


def test_lost_reply_delayed_heal_only_needs_readback():
    conn = OyaConn()
    state = GameState(conn)
    conn.lose_reply = True
    conn.lua.execute("deferred=true;Players[0].GetDiplomacy=function() return {IsAtWarWith=function() return false end} end")
    assert "OUTCOME_UNKNOWN" in storm(state)
    conn.lua.execute("Events.UnitCommandStarted.Fire(0,u.id,-81);u.moves=0;u.charges=1;friend.damage=0")
    assert "damage:0|healing:12|kills:0" in storm(state)
    assert conn.lua.eval("#submissions") == 1
