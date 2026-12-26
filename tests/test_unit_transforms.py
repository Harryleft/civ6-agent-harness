"""Public mutations with real Lua; only native unit/transport APIs are simulated."""
from civ_api import patch_runtime
import asyncio
import pytest
from civ_api import server
from civ_api import GameState
from test_server import make_ctx, app_of
from test_unit_readiness import ReadyConn


class TransformConn(ReadyConn):
    def __init__(self):
        super().__init__()
        self.lose_reply = False
        self.lua.execute('''
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
balance,cost,targetType=100,25,2
u=units[196608];u.type=1;u.damage=30
u.GetType=function(self) return self.type end
u.GetName=function() return 'Warrior' end
u.GetDamage=function(self) return self.damage end
u.GetUpgradeCost=function() return cost end
u.GetUpgradeResourceCost=function() return -1,0 end
Players[0].GetTreasury=function() return {GetGoldBalance=function() return balance end} end
UnitCommandTypes={UPGRADE=21,DELETE=22}
UnitCommandResults={UNIT_TYPE='type'}
GameInfo.Units={[1]={UnitType='UNIT_WARRIOR'},[2]={UnitType='UNIT_SWORDSMAN'}}
UnitManager.CanStartCommand=function(unit,command,visible,check)
 assert(visible==false and check==true)
 return unit.allowed,{type=targetType}
end
-- The in-place engine exposes the event API but never replaces this unit.
Events={}
for _,key in ipairs({'UnitCommandStarted','UnitRemovedFromMap','UnitAddedToMap','UnitUpgraded'}) do
 local listeners={}
 Events[key]={Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end}
end
function applyUpgrade() u.type=targetType;balance=balance-cost end
UnitManager.RequestCommand=function(unit,command)
 table.insert(submissions,{id=unit.id,command=command})
 if not deferred then applyUpgrade() end
 if fail_request then error('native threw after entry') end
end
''')

    async def execute_write(self,code):
        before=self.lua.eval('#submissions')
        rows=await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions')>before:
            self.lose_reply=False
            raise OSError('executed but reply lost')
        return rows


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_TIMEOUT',.01)
    patch_runtime(monkeypatch, 'game_state.ACTION_CONFIRM_INTERVAL',.001)


def test_upgrade_requires_strategic_resource_cost_as_reported_by_native_engine():
    conn=TransformConn();state=GameState(conn)
    conn.lua.execute('''
GameInfo.Units_XP2={};stock=20
u.GetUpgradeResourceCost=function() return 3,10 end
Players[0].GetResources=function() return {GetResourceAmount=function(self,id) assert(id==3);return stock end} end
''')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.upgrade_unit(196608))
    conn.lua.execute('stock=10')
    assert asyncio.run(state.upgrade_unit(196608)).startswith('UPGRADED|')
    assert conn.lua.eval('#submissions')==1


class DeleteConn(TransformConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitRemovedFromMap=event()}
function applyDelete()
 local id=u.id
 units[id]=nil
 u.GetName=function() error('consumed userdata') end
 u.GetX=function() error('consumed userdata') end
 Events.UnitRemovedFromMap.Fire(0,id)
end
UnitManager.RequestCommand=function(unit,command)
 assert(command==22)
 table.insert(submissions,{id=unit.id,command=command})
 if not deferred then applyDelete() end
 if fail_request then error('delete threw after entry') end
end
''')


class PromotionConn(TransformConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
GameConfiguration.IsPaused=function()return false end
Players[0].IsTurnActive=function()return true end
promotions,stored,xp,heals,clears={},2,100,0,0
options={14,15};eligibilityCalls=0
UnitCommandTypes.PROMOTE=-1259482049
UnitCommandTypes.PARAM_PROMOTION_TYPE=-927495623
UnitCommandResults.PROMOTIONS='promotions'
UnitManager.CanStartCommand=function(unit,command,visible,check)
 assert(check==true)
 if command==-1259482049 then
  assert(visible==false)
  eligibilityCalls=eligibilityCalls+1
  return unit.allowed and (not promotions[14] or unit.id~=196608),{promotions=options}
 end
 assert(visible==false)
 return unit.allowed,{type=targetType}
end
Locale={Lookup=function(s) return s end}
local promo={Index=14,Hash=664752614,UnitPromotionType='PROMOTION_VOLLEY',Name='Volley'}
GameInfo.UnitPromotions={PROMOTION_VOLLEY=promo,[14]=promo,
 [15]={Index=15,UnitPromotionType='PROMOTION_BARRAGE'}}
exp={HasPromotion=function(self,id) return promotions[id]==true end,
 GetStoredPromotions=function() return stored end,
 SetPromotion=function() error('direct promotion forbidden') end,
 ChangeStoredPromotions=function() clears=clears+1;error('direct XP write forbidden') end}
u.GetExperience=function() return exp end
u.SetDamage=function() heals=heals+1;error('direct healing forbidden') end
function applyPromotion()
 promotions[14]=true;stored=1;u.damage=10;u.moves=0
end
UnitManager.RequestCommand=function(unit,command,parameters)
 assert(nativeContext=='ingame','native command belongs in InGame')
 assert(command==-1259482049 and parameters[-927495623]==14,'exact native index required')
 table.insert(submissions,{id=unit.id,command=command,promotion=parameters[-927495623]})
 if not deferred then applyPromotion() end
 if fail_request then error('native threw after entry') end
end
Players[0].GetUnits=function() return {
 Members=function() return pairs(units) end,
 FindID=function(self,id) return UnitManager.GetUnit(0,id) end}
end
''')

    async def execute_write(self,code):
        self.lua.execute("nativeContext='ingame'")
        return await super().execute_write(code)

    async def execute_read(self,code):
        self.lua.execute("nativeContext='gamecore'")
        return await ReadyConn.execute_write(self,code)


def test_deleted_without_matching_event_cannot_be_attributed_to_our_request():
    conn=DeleteConn();state=GameState(conn);conn.lua.execute('deferred=true')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.delete_unit(196608))
    conn.lua.execute('units[196608]=nil;Events.UnitRemovedFromMap.Fire(1,196608);Events.UnitRemovedFromMap.Fire(0,262144)')
    assert 'OUTCOME_UNKNOWN' in asyncio.run(state.delete_unit(196608))
    assert conn.lua.eval('#submissions')==1


class PromotionPopupConn(PromotionConn):
    def __init__(self):
        super().__init__()
        self.lua_states={}
        self.lua.execute('''
notificationDismissed=false;notificationDismissCalls=0
EndTurnBlockingTypes={ENDTURN_BLOCKING_UNIT_PROMOTION=41}
NotificationManager={GetList=function() return {9} end,
 Find=function() return {IsDismissed=function() return notificationDismissed end,
 GetEndTurnBlocking=function() return 41 end,GetTypeName=function() return 'NOTIFICATION_UNIT_PROMOTION_AVAILABLE' end} end,
 Dismiss=function(owner,id) assert(owner==0 and id==9);notificationDismissCalls=notificationDismissCalls+1;notificationDismissed=true end}
ContextPtr={LookUpControl=function() end}
InterfaceModeTypes={CINEMATIC=7,SELECTION=0}
UI.GetInterfaceMode=function() return 0 end
PlayerOperations={}
''')


def test_explicit_popup_cleanup_resolves_stale_promotion_notification_without_rehealing(monkeypatch):
    from civ_api import game_launcher
    async def no_dialogs(): return []
    monkeypatch.setattr(game_launcher,'dismiss_crash_dialogs',no_dialogs)
    conn=PromotionPopupConn();state=GameState(conn)
    assert asyncio.run(state.promote_unit(196608,'PROMOTION_VOLLEY')).startswith('PROMOTED|')
    assert 'UnitPromotion' in asyncio.run(state.dismiss_popup())
    assert conn.lua.eval('notificationDismissed')
    asyncio.run(state.dismiss_popup())
    assert conn.lua.eval('notificationDismissCalls')==1
    assert conn.lua.eval('heals')==0
    assert conn.lua.eval('clears')==0


@pytest.mark.parametrize('setup',[
    'addUnit(196609,true,0,0)',
    'UnitManager.CanStartCommand=function() return nil end',
    'UnitManager.CanStartCommand=nil',
    'UnitManager.CanStartCommand=function() error("unavailable") end',
])
def test_popup_cleanup_preserves_real_or_unknown_promotion_choices(monkeypatch,setup):
    from civ_api import game_launcher
    async def no_dialogs(): return []
    monkeypatch.setattr(game_launcher,'dismiss_crash_dialogs',no_dialogs)
    conn=PromotionPopupConn();state=GameState(conn)
    assert asyncio.run(state.promote_unit(196608,'PROMOTION_VOLLEY')).startswith('PROMOTED|')
    conn.lua.execute(setup)
    assert 'Promotion notification retained' in asyncio.run(state.dismiss_popup())
    assert not conn.lua.eval('notificationDismissed')
    assert conn.lua.eval('notificationDismissCalls')==0
    assert conn.lua.eval('clears')==0
    assert conn.lua.eval('heals')==0


def test_legacy_low_id_delete_retry_cannot_confirm_then_delete_replacement():
    conn=DeleteConn();state=GameState(conn);ctx=make_ctx();app_of(ctx).game=state
    conn.lose_reply=True
    assert 'OUTCOME_UNKNOWN' in asyncio.run(server.unit_action(ctx,0,'delete'))
    conn.lua.execute('addUnit(262144,true,0,0)')
    assert asyncio.run(server.unit_action(ctx,0,'delete')).startswith('DELETED|unit:196608')
    assert conn.lua.eval('#submissions')==1
    assert conn.lua.eval('units[262144]~=nil')


@pytest.mark.parametrize("factory,method,args,old,new", [
    (PromotionConn, "promote_unit", (196608, "PROMOTION_VOLLEY"), "|PROMOTED|196608|", "|PROMOTED|262144|"),
    (PromotionConn, "promote_unit", (196608, "PROMOTION_VOLLEY"), "PROMOTION_VOLLEY", "PROMOTION_THRUST"),
    (PromotionConn, "promote_unit", (196608, "PROMOTION_VOLLEY"), "damage:10", "damage:-1"),
    (TransformConn, "upgrade_unit", (196608,), "type:1->2", "type:1->1"),
    (TransformConn, "upgrade_unit", (196608,), "|UPGRADED|196608|", "|UPGRADED|196609|"),
    (DeleteConn, "delete_unit", (0,), "|DELETED|196608|", "|DELETED|196609|"),
    (DeleteConn, "delete_unit", (196608,), "removal:confirmed", "removal:unknown"),
])
def test_transform_readback_keeps_original_identity_and_intent(factory, method, args, old, new):
    class Damaged(factory):
        corrupt = True

        async def execute_write(self, code):
            rows = await super().execute_write(code)
            if self.corrupt and any(r.startswith("UNIT_TRANSFORM_CONFIRMED|") for r in rows):
                assert any(old in r for r in rows)
                return [r.replace(old, new) for r in rows]
            return rows

    conn = Damaged()
    game = GameState(conn)
    request = getattr(game, method)
    first = asyncio.run(request(*args))
    assert "OUTCOME_UNKNOWN" in first
    assert game.pending_action_kind == method
    conn.corrupt = False
    recovered = asyncio.run(request(*args))
    assert recovered.outcome["status"] == "confirmed"
    assert recovered.outcome["data"]["request_id"] == first.outcome["data"]["request_id"]
    assert game.pending_action_kind is None and conn.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "busy=true", "Players[0].IsAlive=function() return false end",
    "GameConfiguration.IsPaused=function() return true end",
    "Players[0].IsTurnActive=function() return false end",
    "u.GetX=function()return -9999 end", "u.type=2",
    "GameInfo.UnitPromotions.PROMOTION_VOLLEY.UnitPromotionType='PROMOTION_BARRAGE'",
    "GameInfo.UnitPromotions[14]=GameInfo.UnitPromotions[15]",
    "UnitCommandTypes.PARAM_PROMOTION_TYPE=-1",
    "UnitCommandTypes.PROMOTE=22",
    "options={14,15,15}", "options={14,999}",
])
def test_promotion_final_permission_cannot_change_actor_or_options(change):
    conn = PromotionConn()
    conn.lua.execute("""
local check=UnitManager.CanStartCommand
UnitManager.CanStartCommand=function(...)
 local allowed,results=check(...)
 if eligibilityCalls==2 then """+change+""" end
 return allowed,{promotions=options}
end
local submit=UnitManager.RequestCommand
UnitManager.RequestCommand=function(...)
 attempts=(attempts or 0)+1
 return submit(...)
end""")
    game = GameState(conn)
    reply = asyncio.run(game.promote_unit(196608, "PROMOTION_VOLLEY"))
    assert conn.lua.eval("attempts==nil and #submissions==0"), reply
    assert reply.outcome["status"] == "not_submitted" and not game.pending_action_summary


@pytest.mark.parametrize("change", [
    "return false", "return 0",
    "u.GetDamage=function() busy=true;return 10 end",
    "u.GetMovesRemaining=function() turn=42;return 0 end",
    "u.GetMovesRemaining=function() u.id=262144;return 0 end",
    "GameInfo.UnitPromotions[14].UnitPromotionType='PROMOTION_BARRAGE'",
])
def test_promotion_requires_consistent_readback_even_after_xp_changes(change):
    conn = PromotionConn()
    conn.lua.execute("local submit=UnitManager.RequestCommand; UnitManager.RequestCommand=function(...) submit(...);"+change+" end")
    game = GameState(conn)
    reply = asyncio.run(game.promote_unit(196608, "PROMOTION_VOLLEY"))
    assert "OUTCOME_UNKNOWN" in reply and game.pending_action_summary
    assert conn.lua.eval("#submissions") == 1
