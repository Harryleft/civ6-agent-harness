"""A district queue, a legal resume, and a suggested new site are different decisions."""
import pytest

from civ_api import planning, lua
from test_decision_domains import Egypt
from test_purchase_quotes import QuoteConn, options

HARBOR = "DISTRICT_HARBOR"
SITE = HARBOR + "@16,11"
PREFS = dict(values={HARBOR: 25}, replan=True)


def paused():
    frame = Egypt().read()
    city = frame["sections"]["cities"]["data"]["cities"][0]
    city["districts"].append(SITE)
    row = next(p for p in frame["sections"]["production_65536"]["data"] if p["item_name"] == HARBOR)
    row.update(turns=1, can_produce=True, resume_site="16,11")
    return frame, city, row


def test_only_a_verified_resume_enters_the_budget():
    frame, city, row = paused()
    plan = planning.optimize(frame, preferences=PREFS)
    assert plan["first_decisions"][0]["choice"] == "produce:DISTRICT:DISTRICT_HARBOR:resume@16,11"
    assert "65536" not in plan["context"]["district_sites_to_verify"]
    assert plan["upper"] == 25
    row["resume_site"] = None
    assert not planning.optimize(frame, preferences=PREFS)["first_decisions"]


def test_current_district_does_not_need_a_second_site():
    frame, city, row = paused()
    city.update(currently_building=HARBOR, production_turns_left=1)
    row["resume_site"] = None
    plan = planning.optimize(frame, preferences=PREFS)
    assert plan["first_decisions"][0]["choice"] == "keep:" + HARBOR
    assert "65536" not in plan["context"]["district_sites_to_verify"]


@pytest.mark.parametrize("damage", ["complete", "missing", "moved", "active", "unknown", "repair", "denied", "alias"])
def test_replayed_resume_must_match_a_paused_site(damage):
    frame, city, row = paused()
    if damage == "complete":
        city["completed_districts"].append(SITE)
    elif damage == "unknown":
        city["completed_districts"] = None
    elif damage == "missing":
        city["districts"].remove(SITE)
    elif damage == "moved":
        row["resume_site"] = "16,10"
    elif damage == "active":
        city["currently_building"] = HARBOR
    elif damage == "repair":
        row.update(is_repair=True, repair_x=16, repair_y=11)
    elif damage == "denied":
        row.update(can_produce=False, turns=None)
    else:
        city["districts"].append("DISTRICT_THEATER@16,11")
    with pytest.raises(ValueError):
        planning.optimize(frame, preferences=PREFS)


@pytest.mark.parametrize("setup", ["", "allowed=false", "allowed=1", "complete=true", "active=9001",
                                   "owner=1", "x=11.5", "complete=nil", "after=true"])
def test_quote_uses_native_build_permission_at_the_existing_tile(setup):
    conn = QuoteConn()
    conn.lua.execute("""
local district={Index=9,Hash=9001,DistrictType='DISTRICT_HARBOR',OnePerCity=true}
GameInfo.Districts=rows({district}); GameInfo.Districts[9]=district
local op=CityOperationTypes
op.PARAM_DISTRICT_TYPE='district';op.PARAM_X='x';op.PARAM_Y='y'
op.PARAM_INSERT_MODE='mode';op.VALUE_EXCLUSIVE=7
local q=city:GetBuildQueue()
active=1; owner=0; x=16; complete=false; allowed=true
q.GetCurrentProductionTypeHash=function()return active end
city.GetBuildQueue=function()return q end
local d={IsPillaged=function()return false end,GetType=function()return 9 end,
 GetOwner=function()return owner end, IsComplete=function()return complete end,
 GetX=function()return x end,GetY=function()return 11 end}
city.GetDistricts=function()return{Members=function()return ipairs({d}) end}end
local other=CityManager.CanStartOperation
CityManager.CanStartOperation=function(c,op,p,test)
 if not p.district then return other(c,op,p,test) end
 if after then complete=true end
 return c==city and op==8 and p.district==9001 and p.mode==7 and p.x==16 and p.y==11 and test and allowed
end
""" + setup)
    row, = [p for p in options(conn) if p.item_name == HARBOR]
    assert row.resume_site == ("16,11" if not setup else None)
    assert conn.lua.eval("#submissions") == 0


@pytest.mark.parametrize("detail", ["RESUME@-1,11", "RESUME@11,0.1", "RESUME@01,2", "RESUME@11,2|x"])
def test_noncanonical_site_cannot_name_a_production_action(detail):
    with pytest.raises(ValueError):
        lua.parse_city_production_response(["DISTRICT|DISTRICT_HARBOR|1|1|-1",
            "PRODUCTION_FACTS|DISTRICT|DISTRICT_HARBOR|1|0|" + detail,
            "PRODUCIBLE|DISTRICT|DISTRICT_HARBOR|true", "PRODUCTION_COUNT|65537|1"], expected_city=65537)
