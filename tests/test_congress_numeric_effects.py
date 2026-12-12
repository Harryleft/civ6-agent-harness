"""Numeric readback from original vote, engine review, and exact entities."""

from decimal import Decimal

import pytest

from civ_api import GameState
from test_congress_ballot_review import after_review
from test_congress_proposals_lua import PROP_VOTE, RES_VOTE, ProposalConn, run


@pytest.mark.parametrize(("resolution", "option", "metric", "root", "leaf", "before", "after", "change"), [
    ("WC_RES_DIPLOVICTORY", 1, "diplomatic_victory_points", "APPLY_INCREASED_DIPLO_VP_TO_PLAYER",
     "ADD_DIPLOMATIC_VICTORY_POINTS", 8, 10, 2),
    ("WC_RES_DIPLOVICTORY", 2, "diplomatic_victory_points", "APPLY_DECREASED_DIPLO_VP_TO_PLAYER",
     "SUBTRACT_DIPLOMATIC_VICTORY_POINTS", 8, 6, -2),
    ("WC_RES_TRADE_TREATY", 1, "outgoing_trade_capacity", "APPLY_TARGET_FREE_TRADE_ROUTE",
     "TARGET_ADD_TRADE_ROUTE", 4, 5, 1),
    ("WC_RES_WORLD_IDEOLOGY", 1, "wildcard_slots", "GOVT_ADD_WILDCARD_SLOT",
     None, 2, 3, 1),
    ("WC_RES_WORLD_IDEOLOGY", 2, "wildcard_slots", "GOVT_LOSE_WILDCARD_SLOT",
     None, 2, 1, -1),
    ("WC_RES_PATRONAGE", 2, "great_person_points_per_turn", "NO_GREAT_PERSON_POINTS",
     None, 6, 0, -6),
    ("WC_RES_MIGRATION_TREATY", 1, "city_loyalty_per_turn", "APPLY_LOYALTY_PENALTY_TO_PLAYER",
     "WC_RES_CITY_LOYALTY_PENALTY", 2.5, -2.5, -5),
    ("WC_RES_MIGRATION_TREATY", 2, "city_loyalty_per_turn", "APPLY_LOYALTY_BONUS_TO_PLAYER",
     "WC_RES_CITY_LOYALTY_BONUS", 2.5, 7.5, 5),
])
@pytest.mark.parametrize("fault", [None, "wrong_change", "bad_rule_link", "stale", "unknown_read", "wrong_object"])
def test_personal_and_city_values_are_read_and_compared_to_exact_rule(
    fault, resolution, option, metric, root, leaf, before, after, change,
):
    conn = ProposalConn()
    conn.lua.globals().sample = before
    conn.lua.globals().fault = fault
    conn.lua.globals().rule = resolution
    conn.lua.globals().chosen = option
    conn.lua.globals().root = root
    conn.lua.globals().leaf = leaf
    conn.lua.globals().amount = change
    conn.lua.execute(r'''
local wc=Game.GetWorldCongress()
local nativeRule=GameInfo.Resolutions[13]
nativeRule.ResolutionType=rule
nativeRule.Effect1Description="LOC_A"
nativeRule.Effect2Description="LOC_B"
local ideology=rule=="WC_RES_WORLD_IDEOLOGY"
local patronage=rule=="WC_RES_PATRONAGE"
local target=ideology and "LOC_GOVT_NAME" or patronage and "LOC_CLASS_NAME" or "0"
local targetType=ideology and "GovernmentType" or patronage and "GreatPersonClassType" or "PlayerType"
local picked=chosen==1 and "LOC_A" or "LOC_B"
PlayerConfigurations[0].GetCivilizationShortDescription=function() return "SUMERIA" end
local function row()
 return {Type=13,TargetType=targetType,PossibleTargets={target},ChosenThing=target,ChosenOption=picked,
  -- A vote for the losing option isolates the rule's direct change.
  IsNew=fault~="stale",PlayerSelections={{PlayerID=0,ResolutionTarget=target,OptionChosen=3-chosen,Votes=3}}}
end
local function iterator(values)
 local i=0;return function() i=i+1;return values[i] end
end
wc.GetResolutions=function() return {row()} end
wc.GetReview=function()
 return {Resolutions=observing and {row()} or {},Discussions={}}
end
wc.GetMeetingStatus=function() return {TurnsLeft=10} end
UI.IsGameCoreBusy=function() return observing and fault=="unknown_read" or false end
GameInfo.ResolutionEffects=function()
 return iterator({{ResolutionType=rule,WhichEffect=chosen,ModifierId=fault=="bad_rule_link" and "BAD" or root}})
end
GameInfo.ModifierArguments=function()
 local values={{ModifierId=leaf or root,Name="Amount",Value=tostring(amount)}}
 if leaf then table.insert(values,{ModifierId=root,Name="ModifierId",Value=leaf}) end
 return iterator(values)
end
GameInfo.Modifiers={NO_GREAT_PERSON_POINTS={ModifierType="MODIFIER_MAJOR_PLAYERS_ADJUST_NO_GREAT_PERSON_POINTS"}}
GameInfo.GreatPersonClasses=function()
 local key=observing and fault=="wrong_object" and "GREAT_PERSON_CLASS_ADMIRAL" or "GREAT_PERSON_CLASS_SCIENTIST"
 return iterator({{Index=9,GreatPersonClassType=key,Name="LOC_CLASS_NAME"}})
end
local p=Players[0]
p.GetGreatPeoplePoints=function() return {GetPointsPerTurn=function() return sample end} end
p.GetStats=function() return {GetDiplomaticVictoryPoints=function()return sample end} end
p.GetTrade=function() return {GetOutgoingRouteCapacity=function()return sample end} end
p.GetCulture=function()return {
 GetCurrentGovernment=function() return observing and fault=="wrong_object" and 2 or 1 end,
 GetNumPolicySlots=function()return sample+1 end,
 GetSlotType=function(_,i)return i==0 and 1 or 2 end,
} end
GameInfo.Governments={[1]={GovernmentType="GOVERNMENT_ONE",Name="LOC_GOVT_NAME"},
 [2]={GovernmentType="GOVERNMENT_TWO",Name="LOC_GOVT_TWO"}}
GameInfo.GovernmentSlots={[1]={GovernmentSlotType="SLOT_ECONOMIC"},[2]={GovernmentSlotType="SLOT_WILDCARD"}}
local city={GetID=function()return 65537 end,GetOwner=function()return 0 end,GetY=function()return 12 end,
 GetX=function() return observing and fault=="wrong_object" and 4 or 6 end,
 GetCulturalIdentity=function()return {GetLoyaltyPerTurn=function()return sample end} end}
p.GetCities=function() return {Members=function() return ipairs({city}) end} end
''')
    game = GameState(conn)
    assert "WC_STAGE_CONTINUE_REQUESTED" in run(game.queue_wc_votes([RES_VOTE | {"option": option}, PROP_VOTE]))
    conn.lua.globals().sample = after + 1 if fault == "wrong_change" else after
    conn.lua.execute("observing=true")
    facts = [f for f in after_review(game, conn).review_facts if f.kind == "numeric"]
    if fault == "stale":
        assert facts == []
        return
    fact, = facts
    assert fact.data["metric"] == metric
    if fault in {"unknown_read", "bad_rule_link"} or fault == "wrong_object" and metric in {
        "wildcard_slots", "city_loyalty_per_turn", "great_person_points_per_turn",
    }:
        assert fact.status == "UNKNOWN"
    elif fault == "wrong_change":
        assert fact.status == "MISMATCH"
    else:
        assert fact.status == "MATCH"
        assert Decimal(fact.data["observed_change"]) == change
    assert [operation[1] for operation in conn.operations] == ["vote", "discussion", "submit"]
