"""Local payments can start a turn before the treasury reports the expense."""
import json

import pytest

from civ_api import narrate, public_reports
from test_deal_inventory import egypt, read
from test_public_reports import execute


DEAL = """
DealItemTypes=DealItemTypes or {}; DealItemTypes.GOLD=10;DealItemTypes.RESOURCES=3
DealItemSubTypes={NONE=-1}
DealManager=DealManager or {}
now=231;Game.GetCurrentGameTurn=function()return now end
local function payment(owner,amount,turn,duration)
 return {GetType=function()return 10 end,GetFromPlayerID=function()return owner end,
 GetAmount=function()return amount end,GetDuration=function()return duration end,
 GetEnactedTurn=function()return turn end}
end
outgoing=payment(0,4,231,30)
function DealManager.GetPlayerDeals(me,id)
 assert(me==0 and id==partner)
 return {{FindItemsByType=function(_,kind,sub,source)
  if kind==3 then return nil end
  assert(kind==10 and sub==-1)
  if source==0 then return {outgoing,payment(0,13,231,0)} end
  if incoming then return {payment(id,2,230,5)} end
 end}}
end
"""
EMPIRE = DEAL + """
partner=1
for i=0,2 do Players[i].IsAlive=function()return true end end
local p=Players[0]
p.GetTreasury=function()return {GetGoldBalance=function()return 225.50390625 end,
 GetGoldYield=function()return 57.87109375 end,GetTotalMaintenance=function()return now==231 and 53 or 57 end}end
p.GetTechs=function()return {GetScienceYield=function()return 2 end}end
p.GetCulture=function()return {GetCultureYield=function()return 2 end}end
p.GetReligion=function()return {GetFaithBalance=function()return 5 end,GetFaithYield=function()return 0 end}end
p.GetFavor=function()return 86 end;p.GetFavorPerTurn=function()return 4 end
p.GetInfluence=function()return {GetTokensToGive=function()return 9 end}end
"""


def test_contract_shows_both_directions_and_ignores_cash():
    conn = egypt()
    conn.lua.execute(DEAL + "partner=2;incoming=true")
    view = narrate.narrate_deal_options(read(conn))
    assert "Pay player 2: 4 gold/turn" in view and "30 turns left" in view
    assert "Receive from player 2: 2 gold/turn" in view and "4 turns left" in view
    assert "13 gold/turn" not in view


@pytest.mark.parametrize("change,remaining", [("", 30), ("now=232", 29), ("now=261", 0)])
def test_native_net_is_preserved_across_first_installment_and_expiry(change, remaining):
    report, _ = execute("empire", EMPIRE + change)
    assert report["status"] == "ready"
    data = report["data"]
    assert data["gold"]["per_turn"] == (4.87109375 if not change else .87109375)
    assert data["gold_installments"] == ([dict(partner_id=1, direction="pay", amount=4, enacted_turn=231,
                                               duration=30, remaining_turns=remaining)] if remaining else [])


@pytest.mark.parametrize("change", ["DealManager.GetPlayerDeals=nil", "now=230",
                                    "outgoing.GetFromPlayerID=function()return 2 end",
                                    "outgoing.GetAmount=function()return false end",
                                    "DealManager.GetPlayerDeals=function()return {[2]={}} end"])
def test_unknown_installments_are_not_empty(change):
    report, _ = execute("empire", EMPIRE + change)
    assert report["status"] == "partial" and "gold_installments" in report["unknown_fields"]
    assert report["data"]["gold_installments"] is None


def test_native_nil_means_no_deal():
    result, _ = execute("empire", EMPIRE + "DealManager.GetPlayerDeals=function()return nil end")
    assert result["data"]["gold_installments"] == []


@pytest.mark.parametrize("change,field", [
    ("Players[0].GetFavor=function()return false end", "favor.balance"),
    ("Players[0].GetInfluence=function()return {GetTokensToGive=function()return 1.5 end} end", "envoys.available"),
    ("Players[0].GetTechs=function()return {GetScienceYield=function()return '2' end} end", "science.per_turn"),
    ("Players[0].GetTreasury=function()return {GetGoldBalance=function()return true end,"
     "GetGoldYield=function()return '20' end,GetTotalMaintenance=function()return 8 end}end", "gold.per_turn"),
])
def test_untyped_or_fractional_stock_does_not_become_spendable(change, field):
    report, _ = execute("empire", EMPIRE + change)
    assert report["status"] == "partial" and field in report["unknown_fields"]


@pytest.mark.parametrize("change", ["boolean", "stock", "turn", "disclosure", "partner", "period"])
def test_empire_wire_corruption(change):
    report, _ = execute("empire", EMPIRE)
    data = report["data"]
    if change == "boolean":
        data["gold"]["balance"] = True
    elif change == "stock":
        data["envoys_available"] = -1
    elif change == "turn":
        report["identity"]["turn"] = False
    elif change == "disclosure":
        report["unknown_fields"] = ["gold.per_turn"]
    elif change == "partner":
        data["gold_installments"][0]["partner_id"] = 0
    else:
        data["gold_installments"][0]["remaining_turns"] = 29
    with pytest.raises(ValueError):
        public_reports.parse(["PUBLIC_REPORT|" + json.dumps(report)], section="empire")
