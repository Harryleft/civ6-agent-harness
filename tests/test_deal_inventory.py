"""Compare allowed, directed deal terms with the roster and treasury."""
import asyncio
import json

import pytest

from civ_api import GameState, lua, narrate
from test_alliance_eligibility import EligibleAllianceConn


def egypt():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
DealDirection={OUTGOING=1}
DealItemTypes.RESOURCES=3; DealItemTypes.CITIES=4
DealManager.GetWorkingDeal=function() return {} end
GameInfo.Resources={[3]={Index=3,Name="Niter",ResourceType="RESOURCE_NITER",ResourceClassType="RESOURCECLASS_STRATEGIC"}}
ours={Type=3,ForType=3,IsValid=true,MaxAmount=25,Duration=0}
theirs={Type=3,ForType=3,IsValid=false,MaxAmount=12,Duration=0}
town={Type=4,ForType=131073,ForTypeName="Town",IsValid=true,MaxAmount=0}
DealManager.GetPossibleDealItems=function(source,dest,kind)
 if kind==3 then return {source==0 and ours or theirs} end
 if kind==4 then return {town} end
 return {}
end
PlayersVisibility={[0]={IsRevealed=function() return false end}}
for _,id in ipairs({0,2}) do
 local function city(n)
  return {GetOwner=function() return id end,GetID=function() return n end,GetName=function() return n==65536 and "Capital" or "Town" end,
    GetPopulation=function() return 14 end,IsCapital=function() return n==65536 end,
    GetX=function()return 10 end,GetY=function()return 10 end}
 end
 Players[id].GetCities=function()return {Members=function()return ipairs({city(65536),city(131073)}) end} end
end
""")
    return conn


def read(conn):
    return asyncio.run(GameState(conn).get_deal_options(2))


def test_egypt_di65_positive_maximum_does_not_override_directional_refusal():
    conn = egypt()
    opts = read(conn)
    assert opts.our_strategics == ["Niter x25"] and opts.their_strategics == []
    assert opts.their_resource_offers_known
    conn.lua.execute("ours.IsValid=false;theirs.IsValid=true")
    opts = read(conn)
    assert opts.their_strategics == ["Niter x12"] and opts.our_strategics == []


@pytest.mark.parametrize("change", ["ours.IsValid=nil", "ours.Type=4", "ours.IsValid=1", "ours.MaxAmount=0"])
def test_unverified_resource_is_never_advertised(change):
    conn = egypt()
    conn.lua.execute(change)
    opts = read(conn)
    assert not opts.our_resource_offers_known and not opts.our_strategics
    assert opts.their_resource_offers_known


def test_city_offers_come_from_the_chooser_even_when_max_amount_is_zero():
    conn = egypt()
    opts = read(conn)
    assert [c.city_id for c in opts.our_cities] == [131073]
    assert [c.city_id for c in opts.their_cities] == [131073]
    assert opts.our_cities[0].population == 14
    assert opts.their_cities[0].population is None
    conn.lua.execute("town.IsValid=false")
    assert read(conn).their_cities == []
    conn.lua.execute("town.IsValid=true;town.ForType=262147")
    assert "Their city eligibility unknown" in narrate.narrate_deal_options(read(conn))


@pytest.mark.parametrize("expr", ["nil", "false", "0/0", "-1", "3.75"])
def test_unobservable_favor_is_not_zero_or_rounded(expr):
    conn = egypt()
    conn.lua.execute("Players[2].GetFavor=function() return " + expr + " end")
    opts = read(conn)
    assert opts.our_favor == 0 and opts.their_favor is None
    assert "Favor: unknown" in narrate.narrate_deal_options(opts)


def frame(records):
    return ["DEAL_OPTIONS_JSON|" + json.dumps(dict(schema_version=2, row_count=len(records), rows=records))]


ROWS = [
    ["CIV", 2, "Brazil"], ["ECON", 112.33203125, -11.359375, 88, 388.625, 90.6796875, 84],
    ["RES", "Niter", "RESOURCE_NITER", "RESOURCECLASS_STRATEGIC", 25, 0],
    ["OB", False], ["ALLIANCE", False, ""],
    *[[tag, side, value] for tag, value in (("RES_KNOWN", True), ("CAPTIVES", []), ("CITY_KNOWN", True))
      for side in ("OURS", "THEIRS")],
    ["CITY", "OURS", 131073, "Town", 9, False], ["CITY", "THEIRS", 131073, "Town", 5, False],
]


@pytest.mark.parametrize("tag,index,bad", [
    ("CIV",1,True), ("CIV",1,63), ("CIV",2,False), ("ECON",1,True), ("ECON",2,"0"),
    ("ECON",3,-1), ("ECON",6,4.5), ("RES",4,0.5), ("RES",4,-2), ("RES",5,4),
    ("RES",3,"NOT_LUXURY"), ("RES_KNOWN",1,"LOCAL"), ("RES_KNOWN",2,1),
    ("CAPTIVES",2,["A","A"]), ("CITY",1,"OTHER"), ("CITY",2,1.5), ("CITY",4,0), ("CITY",5,1),
    ("OB",1,"false"), ("ALLIANCE",1,1), ("ALLIANCE",2,True),
])
def test_trade_corruption_at_constant_size(tag, index, bad):
    rows = [list(r) for r in ROWS]
    next(row for row in rows if row[0] == tag)[index] = bad
    with pytest.raises(ValueError):
        lua.parse_deal_options_response(frame(rows))


def test_each_directed_identity_is_unique_and_summary_is_mandatory():
    forward = lua.parse_deal_options_response(frame(ROWS))
    assert forward == lua.parse_deal_options_response(frame(ROWS[::-1]))
    for i, row in enumerate(ROWS):
        with pytest.raises(ValueError):
            lua.parse_deal_options_response(frame([*ROWS, row]))
        if row[0] not in ("CITY", "RES"):
            with pytest.raises(ValueError):
                lua.parse_deal_options_response(frame([*ROWS[:i], *ROWS[i+1:]]))


def test_public_query_rejects_a_complete_response_for_a_different_civilization():
    conn = egypt()
    async def wrong(*args, **kwargs):
        return frame([["CIV", 1, "China"], *ROWS[1:]])
    conn.execute_write = wrong
    with pytest.raises(ValueError):
        read(conn)


@pytest.mark.parametrize("change", [
    "town.GetOwner=function()return 0 end",
    "table.insert(roster,town)",
    "town.GetName=function()return 'Another City' end",
])
def test_trade_preview_does_not_attach_a_name_to_the_wrong_city(change):
    conn = egypt()
    conn.lua.execute("""
local _,roster=Players[2]:GetCities():Members()
local town=roster[2]
Players[2].GetCities=function()return {Members=function()return ipairs(roster) end} end
""" + change)
    opts = read(conn)
    assert not opts.their_city_offers_known and not opts.their_cities
    assert opts.our_city_offers_known and opts.our_cities[0].name == "Town"


def test_trade_resource_index_must_match_the_native_deal():
    conn = egypt()
    conn.lua.execute("GameInfo.Resources[3].Index=5")
    opts = read(conn)
    assert not opts.our_resource_offers_known and not opts.our_strategics
    assert opts.their_resource_offers_known and opts.their_city_offers_known


@pytest.mark.parametrize("major", ["false", "0", "nil"])
def test_city_state_or_unknown_role_cannot_supply_trade_options(major):
    conn = egypt()
    conn.lua.execute(f"Players[2].IsMajor=function() return {major} end")
    with pytest.raises(ValueError, match="MAJOR"):
        read(conn)


def test_localized_resource_quote_names_an_executable_identifier_per_direction():
    conn = egypt()
    conn.lua.execute("""
GameInfo.Resources[3].Name='硝石';ours.Duration=0
theirs.IsValid=true;theirs.Duration=30
""")
    text = narrate.narrate_deal_options(read(conn))
    ours, theirs = text.split("Their tradeable resources")
    assert "硝石 x25" in ours and "RESOURCE_NITER" in ours and "one-time" in ours
    assert "硝石 x12" in theirs and "RESOURCE_NITER" in theirs and "30 turns" in theirs


@pytest.mark.parametrize("change", [
    "ours.Duration=-1", "ours.Duration=1.5",
    "local a=DealManager.GetPossibleDealItems;DealManager.GetPossibleDealItems=function(s,d,k,w) "
    "if s==0 and k==3 then return {ours,theirs} end;return a(s,d,k,w) end",
])
def test_unusable_or_conflicting_native_quote_stays_local_to_its_direction(change):
    conn = egypt()
    conn.lua.execute(change)
    value = read(conn)
    assert not value.our_resource_offers_known and not value.our_strategics
    assert value.their_resource_offers_known and value.our_city_offers_known


@pytest.mark.parametrize("tag,index,bad", [
    ("CIV", 2, " "), ("RES", 1, " "), ("RES", 2, "RESOURCE_"),
    ("RES", 2, "RESOURCE_oil"), ("RES", 2, "RESOURCE_OIL,RESOURCE_JADE"),
    ("CITY", 3, " "), ("CITY", 2, 4294967296),
])
def test_trade_labels_and_keys_are_usable_in_an_order(tag, index, bad):
    rows = [list(row) for row in ROWS]
    next(r for r in rows if r[0] == tag)[index] = bad
    with pytest.raises(ValueError):
        lua.parse_deal_options_response(frame(rows))


@pytest.mark.parametrize("extra", [
    ["RES", "Iron", "RESOURCE_NITER", "RESOURCECLASS_STRATEGIC", 0, 2],
    ["RES", "Niter", "RESOURCE_NITER", "RESOURCECLASS_LUXURY", 0, 2],
    ["CITY", "OURS", 196609, "Other", 6, False],
])
def test_resource_definition_and_city_slot_cannot_disagree(extra):
    with pytest.raises(ValueError):
        lua.parse_deal_options_response(frame(ROWS + [extra]))


@pytest.mark.parametrize("damage", ["", "duplicate", "fraction", "unreadable", "wrong_kind", "invalid_permission"])
def test_native_payment_limits_do_not_follow_the_income_line(damage):
    conn = egypt()
    conn.lua.execute("""
DealItemTypes.GOLD=10; DealItemTypes.FAVOR=11
local items=DealManager.GetPossibleDealItems
cash={Type=10,Duration=0,IsValid=true,MaxAmount=8}
installment={Type=10,Duration=30,IsValid=false,MaxAmount=4}
quotes={cash,installment}
DealManager.GetPossibleDealItems=function(from,to,kind,deal)
 if kind==10 and from==0 then return quotes end
 if kind==10 then return {{Type=10,Duration=30,IsValid=true,MaxAmount=7}} end
 if kind==11 then return {{Type=11,Duration=0,IsValid=true,MaxAmount=0}} end
 return items(from,to,kind,deal)
end
""")
    conn.lua.execute({"": "", "duplicate": "quotes[3]=cash", "fraction": "cash.MaxAmount=1.5",
                      "unreadable": "quotes=nil", "wrong_kind": "cash.Type=11",
                      "invalid_permission": "cash.IsValid=1"}[damage])
    text = narrate.narrate_deal_options(read(conn))
    assert "Their offer limits: gold unavailable, gold/turn (30 turns) 7, favor 0" in text
    if damage:
        assert "Our offer limits: gold unknown, gold/turn (30 turns) unknown, favor 0" in text
    else:
        assert "Our offer limits: gold 8, gold/turn (30 turns) unavailable, favor 0" in text
    assert "Niter x25" in text
