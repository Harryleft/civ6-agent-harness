"""Native park operations through the public unit action and isolated Lua 5.1."""
import asyncio

import pytest

from civ_api import GameState, narrate, server
from test_server import make_ctx
from test_unit_readiness import ReadyConn

pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


class ParkConn(ReadyConn):
    def __init__(self, mountie=False):
        super().__init__()
        self.lose_reply = False
        self.lua.execute("""
function event()
 local listeners={}
 return {Add=function(f) listeners[f]=true end,Remove=function(f) listeners[f]=nil end,
 Fire=function(...) for f in pairs(listeners) do f(...) end end}
end
Events={UnitOperationStarted=event(),UnitRemovedFromMap=event()}
u=units[196608];u.kind=7;u.charges=1;u.position=1
u.GetType=function(self) return self.kind end
u.GetParkCharges=function(self) return self.charges end
u.GetActionCharges=function() return 99 end
u.GetX=function() return plots[u.position].x end
u.GetY=function() return plots[u.position].y end
u.GetName=function()return 'Park actor' end
u.GetMaxMoves=function()return 5 end
u.GetDamage=function()return 0 end
u.GetMaxDamage=function()return 100 end
u.GetGreatPerson=function()return nil end
u.GetBuildCharges=function()return 0 end
Locale={Lookup=function(s)return s end}
GameInfo.Units={[7]={UnitType='UNIT_NATURALIST',ParkCharges=1},
 [8]={UnitType='UNIT_CANADA_MOUNTIE',ParkCharges=2},[9]={UnitType='UNIT_BUILDER'}}
GameInfo.UnitOperations.UNITOPERATION_DESIGNATE_PARK={Hash=77,Index=5}
OperationResultsTypes={NO_TARGETS=0}
parks={};plots={};candidates={4,2,3,1,8,5,6,7}
for i,xy in ipairs({{19,17},{20,17},{20,18},{20,16},{25,17},{26,17},{26,18},{26,16}}) do
 local p={index=i,x=xy[1],y=xy[2],owner=0,city=65537,park=false,improvement=-1,district=-1}
 p.GetIndex=function(self)return self.index end
 p.GetX=function(self)return self.x end
 p.GetY=function(self)return self.y end
 p.GetOwner=function(self)return self.owner end
 p.IsNationalPark=function(self)return self.park end
 p.GetImprovementType=function(self)return self.improvement end
 p.GetDistrictType=function(self)return self.district end
 plots[i]=p
end
DirectionTypes={DIRECTION_EAST=1,DIRECTION_NORTHEAST=2,DIRECTION_SOUTHEAST=3}
Map={GetPlot=function(x,y)for _,p in ipairs(plots)do if p.x==x and p.y==y then return p end end end,
 GetPlotByIndex=function(i)return plots[i] end,
 GetAdjacentPlot=function(x,y,d)
  if d==1 then return Map.GetPlot(x+1,y) end
  return Map.GetPlot(x+y%2,y+(d==2 and 1 or -1))
 end}
Cities={GetPlotPurchaseCity=function(p)return {GetOwner=function()return p.owner end,GetID=function()return p.city end} end}
PlayersVisibility={[0]={IsRevealed=function()return true end}}
Game.GetNationalParks=function()return {
 GetPossibleParkTiles=function(_,owner)assert(owner==0);return candidates end,
 EnumerateNationalParks=function()return parks end} end
UnitManager.CanStartOperation=function(actor,op,excluded,loose,results)
 assert(actor==u and op==77 and excluded==nil and loose==false and results==0)
 return actor.allowed
end
function applyPark()
 local group=u.position<=4 and {4,2,1,3} or {7,5,6,8}
 parks[#parks+1]={Plots=group}
 for _,i in ipairs(group)do plots[i].park=true end
 Events.UnitOperationStarted.Fire(0,u.id,77)
 u.charges=u.charges-1
 if u.kind==7 and u.charges==0 then units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,u.id) end
end
UnitManager.RequestOperation=function(actor,op,params)
 assert(actor==u and op==77 and params==nil)
 table.insert(submissions,op)
 if not deferred then applyPark() end
 if fail_request then error('interrupted') end
end
""")
        if mountie:
            self.lua.execute("u.kind=8;u.charges=2")
        self.state = GameState(self)
        self.ctx = make_ctx(game=self.state)

    async def execute_write(self, code):
        before = self.lua.eval('#submissions')
        rows = await super().execute_write(code)
        if self.lose_reply and self.lua.eval('#submissions') > before:
            self.lose_reply = False
            raise OSError('reply lost')
        return rows

    def act(self, uid=196608, **kw):
        return asyncio.run(server.unit_action(self.ctx, uid, 'designate_park', **kw))

    def unit(self):
        return asyncio.run(self.state.get_units())[0]


def test_can_distinguish_multiple_diamonds_from_flat_highlights():
    c = ParkConn(True)
    unit = c.unit()
    assert unit.action_charges == 2 and unit.build_charges == 0
    assert unit.can_designate_park is True
    assert len(unit.park_candidates) == 2
    text = narrate.narrate_units([unit])
    assert 'park charges:2' in text and 'designate_park' in text
    assert '(19,17)' in text and '(26,18)' in text
    c.lua.execute('plots[2].city=65538')
    assert len(c.unit().park_candidates) == 1 and c.unit().can_designate_park is False
    c.lua.execute('candidates={}')
    assert c.unit().park_candidates == []
    c.lua.execute('candidates=nil')
    assert c.unit().park_candidates is None and c.unit().can_designate_park is None
    assert c.lua.eval('#submissions') == 0


def test_naturalist_consumed_and_new_park_confirmed():
    c = ParkConn()
    c.lua.execute('u.position=3')
    result = c.act()
    assert result.startswith('NATIONAL_PARK_CREATED|unit:196608|')
    assert 'city:65537|plots:1,2,3,4' in result and 'consumed:true' in result
    assert result.outcome['status'] == 'confirmed'
    assert asyncio.run(c.state.get_units()) == []
    assert c.act().outcome['status'] == 'not_submitted'
    assert c.lua.eval('#submissions') == 1


def test_mountie_survives_both_parks_with_next_turn_readback():
    c = ParkConn(True)
    first = c.act()
    assert 'consumed:false' in first and 'charges:2->1' in first
    assert c.unit().action_charges == 1 and c.unit().can_designate_park is False
    c.lua.execute('turn=42;u.position=5')
    second = c.act()
    assert 'plots:5,6,7,8' in second and 'charges:1->0' in second and 'consumed:false' in second
    assert c.unit().action_charges == 0 and c.unit().can_designate_park is False
    assert 'NO_PARK_CHARGES' in c.act()
    assert c.lua.eval('#submissions') == 2


@pytest.mark.parametrize("change,reason", [
    ("u.kind=9", "NOT_PARK_ACTOR"),
    ("u.id=262144", "UNIT_ID_CHANGED"),
    ("u.GetOwner=function()return 1 end", "UNIT_ID_CHANGED"),
    ("u.charges=0", "NO_PARK_CHARGES"),
    ("u.charges=nil", "PARK_CHARGES_UNKNOWN"),
    ("u.moves=0", "NO_MOVES"),
    ("u.allowed=false", "CANNOT_DESIGNATE_PARK"),
    ("u.allowed=nil", "PARK_ELIGIBILITY_UNKNOWN"),
    ("busy=true", "PARK_SCOPE_OR_CORE_UNKNOWN"),
    ("candidates=nil", "PARK_CANDIDATES_UNKNOWN"),
    ("candidates={1,1,3,4}", "NO_CURRENT_PARK_DIAMOND"),
    ("candidates={1,2,3,5}", "NO_CURRENT_PARK_DIAMOND"),
    ("plots[4].owner=1", "NO_CURRENT_PARK_DIAMOND"),
    ("plots[3].city=65538", "NO_CURRENT_PARK_DIAMOND"),
    ("plots[3].city=nil", "PARK_DATA_UNKNOWN"),
    ("plots[4].district=3", "NO_CURRENT_PARK_DIAMOND"),
    ("plots[4].improvement=2", "NO_CURRENT_PARK_DIAMOND"),
    ("plots[3].park=true", "NO_CURRENT_PARK_DIAMOND"),
    ("parks[1]={Plots={4,3,2,1}}", "PARK_ALREADY_EXISTS"),
    ("Events.UnitOperationStarted=nil", "PARK_OBSERVER_UNAVAILABLE"),
    ("Events.UnitOperationStarted.Add=function()u.charges=0 end", "NO_PARK_CHARGES"),
    ("Events.UnitOperationStarted.Add=function()plots[4].owner=1 end", "NO_CURRENT_PARK_DIAMOND"),
])
def test_preflight_refuses_without_spending_actor(change, reason):
    c = ParkConn()
    c.lua.execute(change)
    result = c.act()
    assert reason in result and result.outcome['status'] == 'not_submitted'
    assert c.lua.eval('#submissions') == 0 and c.state.pending_action_summary is None


@pytest.mark.parametrize("args", [{"target_x": 25, "target_y": 17}, {"improvement": "IMPROVEMENT_FARM"}])
def test_designation_never_silently_ignores_a_requested_target(args):
    c = ParkConn()
    assert c.act(**args).outcome['status'] == 'not_submitted'
    assert c.lua.eval('#submissions') == 0


@pytest.mark.parametrize("change,allowed", [
    ("u.charges=nil", None), ("u.charges=0", False), ("u.moves=0", False),
    ("u.allowed=nil", None), ("u.allowed=false", False), ("busy=true", None),
    ("plots[2].city=65538", False), ("Game.GetWinningTeam=function()return 2 end", False),
])
def test_park_readback_distinguishes_unknown_from_ineligible(change, allowed):
    c = ParkConn(True)
    c.lua.execute(change)
    observed = c.unit()
    assert observed.can_designate_park is allowed
    if observed.game_over:
        assert not observed.park_candidates and 'designate_park' not in narrate.narrate_units([observed])
    if change == "u.charges=nil":
        assert observed.action_charges is None and 'park charges:unknown' in narrate.narrate_units([observed])
    assert c.lua.eval('#submissions') == 0


@pytest.mark.parametrize("mountie,change", [
    (False, "parks={}"), (False, "parks[1].Plots={1,2,3}"), (False, "parks[1].Plots={1,2,2,4}"),
    (False, "parks[1].Plots={1,2,3,5}"), (False, "parks[1].Plots={5,6,7,8}"),
    (False, "parks[2]={Plots={1,2,3,4}}"), (False, "plots[3].city=65538"),
    (False, "plots[4].owner=1"), (False, "plots[2].park=false"),
    (False, "units[196608]=u"), (False, "addUnit(262144,true,0)"),
    (False, "turn=42"), (False, "seed=3"), (False, "busy=true"),
    (True, "u.charges=2"), (True, "u.charges=0"), (True, "u.charges=nil"),
    (True, "units[196608]=nil;Events.UnitRemovedFromMap.Fire(0,u.id)"),
    (True, "u.id=262144"), (True, "u.position=2"), (True, "u.kind=7"),
])
def test_unproven_creation_or_actor_cost_never_replays(mountie, change):
    c = ParkConn(mountie)
    c.lua.execute("original=applyPark;function applyPark()original();"+change+" end")
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert c.state.pending_action_summary and c.lua.eval('#submissions') == 1


@pytest.mark.parametrize("change", [
    "Events.UnitOperationStarted.Fire=function()end",
    "Events.UnitRemovedFromMap.Fire=function()end",
    "fail_request=true",
])
def test_missing_actor_events_or_interruption_after_entry_keep_outcome_unknown(change):
    c = ParkConn()
    c.lua.execute(change)
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert c.lua.eval('#submissions') == 1


@pytest.mark.parametrize("mountie", [False, True])
def test_delayed_completion_confirms_only_the_original_request(mountie):
    c = ParkConn(mountie)
    c.lua.execute("deferred=true")
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert c.state.pending_recovery_facts['action']['next_command'] == 'unit action 196608 designate_park'
    c.lua.execute("Events.UnitOperationStarted.Fire(0,262144,77);Events.UnitRemovedFromMap.Fire(1,u.id)")
    assert 'OUTCOME_UNKNOWN' in c.act(262144)
    assert 'OUTCOME_UNKNOWN' in asyncio.run(c.state.skip_unit(196608))
    c.lua.execute("applyPark()")
    assert c.act().outcome['status'] == 'confirmed'
    assert c.lua.eval('#submissions') == 1 and c.state.pending_action_summary is None


def test_lost_reply_confirms_without_spending_another_charge():
    c = ParkConn(True)
    c.lose_reply = True
    assert 'OUTCOME_UNKNOWN' in c.act()
    assert 'charges:2->1' in c.act()
    assert c.lua.eval('#submissions') == 1


def test_nonstandard_higher_charge_count_is_observed_and_decremented():
    c = ParkConn(True)
    c.lua.execute("u.charges=4")
    assert c.unit().action_charges == 4
    assert 'charges:4->3' in c.act()


def test_native_acknowledgement_is_visible_before_final_effect():
    c = ParkConn()
    c.lua.execute("deferred=true")
    receipt = c.act().outcome
    assert receipt["status"] == "unknown"
    assert receipt["data"]["acknowledged"] is True and receipt["data"]["submitted"] is True
    assert c.lua.eval("#submissions") == 1


@pytest.mark.parametrize("change", [
    "plots[3].improvement=nil", "plots[1].owner=nil", "plots[4].park=nil", "plots[2].district=nil",
])
def test_unreadable_current_site_is_not_misreported_as_excluded(change):
    c = ParkConn()
    c.lua.execute(change)
    assert c.unit().can_designate_park is None
    assert c.act().outcome["status"] == "not_submitted"
    assert c.lua.eval("#submissions") == 0


@pytest.mark.parametrize("fault", ["token", "actor", "consumption", "charges", "duplicate", "contradiction"])
def test_corrupt_park_receipt_cannot_confirm(monkeypatch, fault):
    c = ParkConn()
    original = c.execute_write

    async def damaged(code):
        rows = await original(code)
        for index, row in enumerate(rows):
            if row.startswith("PARK_CONFIRMED|"):
                if fault == "duplicate":
                    rows.append(row)
                elif fault == "contradiction":
                    rows.append("PARK_PENDING|UNKNOWN")
                else:
                    fields = row.split("|")
                    pos, value = {"token": (1, "stale"), "actor": (2, "262144"),
                                  "consumption": (8, "false"), "charges": (7, "1")}[fault]
                    fields[pos] = value
                    rows[index] = "|".join(fields)
                break
        return rows

    monkeypatch.setattr(c, "execute_write", damaged)
    assert "OUTCOME_UNKNOWN" in c.act()
    assert c.state.pending_action_summary and c.lua.eval("#submissions") == 1


def test_naturalist_purchase_needs_both_faith_spend_and_new_owned_actor():
    from test_item_purchase_confirmation import PurchaseConn

    c = PurchaseConn()
    c.lua.execute("""
units={};deferred=true
GameInfo.Units.UNIT_NATURALIST={Hash=1002,Index=12,UnitType='UNIT_NATURALIST',PurchaseYield='YIELD_FAITH'}
GameInfo.Units.UNIT_ARCHER=nil
""")
    state = GameState(c)

    def buy():
        return asyncio.run(state.purchase_item(65537, 'UNIT', 'UNIT_NATURALIST', 'YIELD_FAITH'))

    assert 'OUTCOME_UNKNOWN' in buy()
    c.lua.execute("faith=faith-cost")
    assert 'OUTCOME_UNKNOWN' in buy()
    c.lua.execute("newUnit(262144,12,10,10)")
    assert "unit:262144" in buy()
    assert c.lua.eval("#submissions==1 and submissions[1].yield==5")


@pytest.mark.parametrize("final", [False, True])
def test_park_choices_in_structured_and_brief_decisions(final):
    from test_decision_context import read, response
    from test_server import _json_frame

    c = ParkConn()
    c.unit()
    sections = {"units": [row for row in c.rows if row.startswith("UNITS_JSON|")]}
    if final:
        sections["outcome"] = _json_frame("GAME_OVER", [
            ["GAME_OVER", "DEFEAT", "Maya", "VICTORY_SCORE", "alive", "Lady Six Sky", 2]])
    rows = response(sections)
    data = read(rows, view="structured")[0]["sections"]["units"]["data"][0]
    assert data["can_designate_park"] is not final
    assert len(data["park_candidates"]) == (0 if final else 2)
    text = read(rows)[0]["sections"]["units"]["data"]
    assert ("designate_park here: yes" in text) is not final
