import asyncio

import pytest

from civ_api import GameState
from test_air_defence import AirDefenseTurn, raid
from test_end_turn import clock


def sam_turn(event):
    conn = AirDefenseTurn(event)
    conn.native.lua.execute("""
ReportingStatusTypes={DEFAULT=0,GOSSIP=1}
text="localised interception"
Locale={Lookup=function(key) if key=="LOC_COMBAT_ICBM_DESTROYED" then return text end return key end}
PlayersVisibility={[0]={IsVisible=function(_,x,y) return x==35 and y==18 end}}
Events.StatusMessage={Add=function(f) status=f end,Remove=function(f) if status==f then status=nil end end}
Events.WMDDetonated={Add=function(f) blast=f end,Remove=function(f) if blast==f then blast=nil end end}
function notify(message,kind) if status then status(message,5,kind) end end
function detonate(...) if blast then blast(...) end end
""")
    return conn


def test_interception_message_and_visible_detonation_do_not_credit_same_turn_sam(clock):
    conn = sam_turn("""
combat({[5]=aa})
notify(text,0);notify(text,0)
detonate(35,18,1,0);detonate(35,18,1,0)
""")
    conn.send_error = ConnectionError("lost reply")
    state = GameState(conn)
    assert "result unknown" in asyncio.run(state.end_turn())
    report = asyncio.run(state.end_turn())
    assert "participated in anti-air defense" in report and "damage unknown" in report
    assert report.count("Combat message: ICBM intercepted and destroyed. Intercepting unit unknown.") == 1
    assert report.count("Visible WMD detonation at (35,18).") == 1
    assert conn.native.lua.eval("requests==1 and status==nil and blast==nil")


@pytest.mark.parametrize("event,message,detonation", [
    ("notify(text,0)", True, False),
    ("detonate(35,18,1,1)", False, True),
    ("notify(text,1);notify(text..'!',0);notify('LOC_COMBAT_ICBM_DESTROYED',0)", False, False),
    ("text='LOC_COMBAT_ICBM_DESTROYED';notify(text,0)", False, False),
    ("Locale=nil;notify(text,0);detonate(35,18,1,0)", False, True),
    ("detonate(35,19,1,0);detonate(35,18,1,nil);detonate(35,18,-1,0)", False, False),
    ("PlayersVisibility=nil;detonate(35,18,1,0);notify(text,0)", True, False),
    ("seed=9;notify(text,0);detonate(35,18,1,0);seed=-1896272000", False, False),
    ("notify(text,0);detonate(35,18,1,0);Events.LocalPlayerChanged.Fire()", False, False),
    ("notify(text,0);detonate(35,18,1,0);__civmcpProduction.token='other'", False, False),
])
def test_nuclear_observations_are_independent_scoped_and_do_not_infer_participation(event, message, detonation, clock):
    conn = sam_turn(event)
    report = asyncio.run(GameState(conn).end_turn())
    assert "Turn 57 -> 58" in report and "anti-air defense" not in report
    assert ("ICBM" in report) is message
    assert ("WMD detonation" in report) is detonation


def test_incomplete_nuclear_receipts_do_not_obscure_sam_participation(clock):
    conn = sam_turn("combat({[5]=aa});notify(text,0);detonate(35,18,1,0)")
    execute = conn.execute_write

    async def truncated(source):
        rows = await execute(source)
        return [row.rsplit("|", 1)[0] if row.startswith(("ICBM_NOTICE|", "VISIBLE_WMD|")) else row for row in rows]

    conn.execute_write = truncated
    report = asyncio.run(GameState(conn).end_turn())
    assert "participated in anti-air defense" in report and "damage unknown" in report
    assert "ICBM" not in report and "WMD detonation" not in report


def test_missing_interception_channel_does_not_turn_a_blast_into_a_sam_failure(clock):
    conn = sam_turn("combat({[5]=aa});detonate(35,18,1,0);gone=true")
    conn.native.lua.execute("Events.StatusMessage=nil")
    report = asyncio.run(GameState(conn).end_turn())
    assert "participated in anti-air defense" in report and "cause unknown" in report
    assert "Visible WMD detonation at (35,18)." in report
    assert "ICBM" not in report and "killed in combat" not in report


@pytest.mark.parametrize("vehicle", [True, False])
def test_normal_air_raid_neither_proves_nuclear_interception_nor_credits_nearby_sam(vehicle, clock):
    conn = raid("""
local battery=vehicle and aa or {playerID=0,componentType=7,componentID=327689}
local data={[1]=attacker,[5]=battery,wmdType=-1,x=34,y=18}
begin(data)
damage(2,589832,33,0)
data.wmdType=0
data.x=-9999
data.y=-9999
combat(data)
""", "UNIT_MOBILE_SAM")
    conn.native.lua.globals().vehicle = vehicle
    report = asyncio.run(GameState(conn).end_turn())
    assert ("UNIT_MOBILE_SAM, id:262146) participated in anti-air defense" in report) is vehicle
    assert ("took 33 damage" in report) is vehicle
    assert "ICBM" not in report and "WMD" not in report
