from decimal import Decimal, InvalidOperation, localcontext
import re

from civ_mcp.lua.congress_review import parse_ballot_review, parse_review_facts
from civ_mcp.lua.models import CongressReviewFact

_METRICS = {"diplomatic_victory_points", "outgoing_trade_capacity", "wildcard_slots",
            "city_loyalty_per_turn", "great_person_points_per_turn"}

CONGRESS_METRICS_LUA = r'''
local numericRules={
 WC_RES_DIPLOVICTORY={metric="diplomatic_victory_points",{"APPLY_INCREASED_DIPLO_VP_TO_PLAYER","ADD_DIPLOMATIC_VICTORY_POINTS"},{"APPLY_DECREASED_DIPLO_VP_TO_PLAYER","SUBTRACT_DIPLOMATIC_VICTORY_POINTS"}},
 WC_RES_TRADE_TREATY={metric="outgoing_trade_capacity",{"APPLY_TARGET_FREE_TRADE_ROUTE","TARGET_ADD_TRADE_ROUTE"}},
 WC_RES_WORLD_IDEOLOGY={metric="wildcard_slots",{"GOVT_ADD_WILDCARD_SLOT"},{"GOVT_LOSE_WILDCARD_SLOT"}},
 WC_RES_PATRONAGE={metric="great_person_points_per_turn",[2]={"NO_GREAT_PERSON_POINTS"}},
 WC_RES_MIGRATION_TREATY={metric="city_loyalty_per_turn",{"APPLY_LOYALTY_PENALTY_TO_PLAYER","WC_RES_CITY_LOYALTY_PENALTY"},{"APPLY_LOYALTY_BONUS_TO_PLAYER","WC_RES_CITY_LOYALTY_BONUS"}},
}
local function metricNumber(n) assert(type(n)=="number" and n==n and math.abs(n)<=2147483647); return n end
local function congressMetricSample(ruleType,owner)
 if not numericRules[ruleType] then return nil end
 local ok,result=pcall(function()
  assert(Game.GetLocalPlayer()==owner and UI.IsGameCoreBusy()==false)
  local pl=Players[owner]
  if ruleType=="WC_RES_DIPLOVICTORY" then return {player=metricNumber(pl:GetStats():GetDiplomaticVictoryPoints())}
  elseif ruleType=="WC_RES_TRADE_TREATY" then return {player=metricNumber(pl:GetTrade():GetOutgoingRouteCapacity())}
  elseif ruleType=="WC_RES_WORLD_IDEOLOGY" then
   local cu=pl:GetCulture(); local gov,slots=GameInfo.Governments[cu:GetCurrentGovernment()],metricNumber(cu:GetNumPolicySlots())
   assert(gov and type(gov.GovernmentType)=="string" and type(gov.Name)=="string" and slots>=0 and slots<=128 and slots==math.floor(slots))
   local cnt=0
   for i=0,slots-1 do
    local s=GameInfo.GovernmentSlots[cu:GetSlotType(i)]; assert(s and type(s.GovernmentSlotType)=="string")
    if s.GovernmentSlotType=="SLOT_WILDCARD" then cnt=cnt+1 end
   end
   return {player=cnt,government=gov.GovernmentType,governmentName=gov.Name}
  elseif ruleType=="WC_RES_PATRONAGE" then
   local classes,names={},{}
   for row in GameInfo.GreatPersonClasses() do
    local k,n=row.GreatPersonClassType,row.Name
    assert(type(k)=="string" and k:match("^GREAT_PERSON_CLASS_[A-Z0-9_]+$") and not classes[k] and type(n)=="string" and not names[n])
    names[n],classes[k]=k,metricNumber(pl:GetGreatPeoplePoints():GetPointsPerTurn(row.Index))
   end
   return {classes=classes,names=names}
  else
   local cities={}
   for _,c in pl:GetCities():Members() do
    local id,x,y=metricNumber(c:GetID()),metricNumber(c:GetX()),metricNumber(c:GetY())
    assert(c:GetOwner()==owner and not cities[id] and id>=0 and id==math.floor(id))
    cities[id]={x=x,y=y,value=metricNumber(c:GetCulturalIdentity():GetLoyaltyPerTurn())}
   end
   return {cities=cities}
  end
 end)
 if ok then return result end
end
local function congressMetricAmount(ruleType,option,def)
 local ok,amount=pcall(function()
  local root,leaf,found=def[1],def[2],false
  for row in GameInfo.ResolutionEffects() do
   if row.ResolutionType==ruleType and row.WhichEffect==option and row.ModifierId==root then assert(not found); found=true end
  end
  assert(found)
  if ruleType=="WC_RES_PATRONAGE" and option==2 then
   local row=GameInfo.Modifiers[root]; assert(row and row.ModifierType=="MODIFIER_MAJOR_PLAYERS_ADJUST_NO_GREAT_PERSON_POINTS"); return true
  end
  local linked,val=false,nil
  for row in GameInfo.ModifierArguments() do
   if leaf and row.ModifierId==root and row.Name=="ModifierId" then assert(not linked and row.Value==leaf); linked=true
   elseif row.ModifierId==(leaf or root) and row.Name=="Amount" then assert(val==nil); val=metricNumber(tonumber(row.Value)) end
  end
  assert((not leaf or linked) and val~=nil and val==math.floor(val) and val~=0); return val
 end)
 if ok then return amount end
end
local function printCongressMetrics(q,stage,ballot,rule,owner,stable)
 local tn=ballot.ruleType; local spec=numericRules[tn]
 if not spec or not spec[rule.option] then return end
 local before=ballot.metrics
 if tn~="WC_RES_WORLD_IDEOLOGY" and tn~="WC_RES_PATRONAGE" and rule.target~="P:"..owner then return end
 local after,amount=congressMetricSample(tn,owner),congressMetricAmount(tn,rule.option,spec[rule.option])
 if not stable() then return end
 local function emit(obj,a,b,exp)
  local function v(n) return n==nil and "?" or string.format("%.17g",n) end
  print("WC_NUMERIC|"..q.token.."|"..stage.."|"..ballot.key.."|"..spec.metric.."|"..obj.."|"..v(a).."|"..v(b).."|"..v(exp))
 end
 if tn=="WC_RES_WORLD_IDEOLOGY" then
  local sel=before and ("K:"..tostring(before.government)==rule.target or "K:"..tostring(before.governmentName)==rule.target)
  if not sel or not after or before.government~=after.government then emit("player",nil,nil,amount); return end
 end
 if tn=="WC_RES_MIGRATION_TREATY" then
  if not before or not after then emit("cities",nil,nil,amount); return end
  for id,a in pairs(before.cities) do
   local b=after.cities[id]
   emit("city:"..id,a.value,(b and a.x==b.x and a.y==b.y) and b.value or nil,amount)
  end
 elseif tn=="WC_RES_PATRONAGE" then
  local tgt=rule.target:match("^K:(.+)$"); local k=before and (before.names[tgt] or tgt)
  if not k or not before.classes[k] then return end
  local a,b=before.classes[k],after and after.classes[k]
  if after and after.names[tgt] and after.names[tgt]~=k then b=nil end
  emit("class:"..k,a,b,amount==true and a>0 and -a or nil)
 else emit("player",before and before.player,after and after.player,amount) end
end
'''


def _winning_vote_points(lines, token, stage, resolutions):
    # Gathering Storm grants one point per winning target AND option, regardless
    # of vote quantity. Use observed local votes only, never the requested plan.
    votes = {v.key: v.observed for v in parse_ballot_review(lines, {token})
             if v.stage == stage and v.kind == "resolution"}
    if set(votes) != {str(key) for key in resolutions}:
        return None
    facts = {(f.kind, f.key): f.data for f in parse_review_facts(lines, {token})
             if f.stage == stage and f.status != "UNKNOWN"}
    points = 0
    for key, observed in votes.items():
        winner = facts.get(("rule", key))
        target = facts.get(("target", key))
        if not winner or not observed or observed[1] <= 0 or not target:
            return None
        if winner["option"] == observed[0] and winner["target"] == target["observed"]:
            points += 1
    return points


def parse_numeric_review(lines: list[str], tokens: set[str], *, resolutions=None) -> list[CongressReviewFact]:
    facts, seen = {}, set()
    for line in lines:
        fields = line.split("|")
        if len(fields) < 6 or fields[0] != "WC_NUMERIC" or fields[1] not in tokens:
            continue
        _, token, stage, key, metric, obj = fields[:6]
        if (stage not in {"STAGE1", "STAGE2"} or not re.fullmatch(r"-?[0-9]+", key) or metric not in _METRICS
                or not re.fullmatch(r"(player|cities|city:[0-9]+|class:GREAT_PERSON_CLASS_[A-Z0-9_]+)", obj)
                or (metric == "city_loyalty_per_turn") != obj.startswith("cit")
                or (metric == "great_person_points_per_turn") != obj.startswith("class:")):
            continue
        slot = token, stage, key, metric, obj
        if slot in seen:
            facts.pop(slot, None)
            continue
        seen.add(slot)
        if len(fields) != 9:
            continue
        a, b, exp = fields[6:]
        try:
            if any(v != "?" and not re.fullmatch(r"-?\d{1,10}(?:\.\d{1,20})?(?:e[+-]\d{1,3})?", v) for v in (a, b, exp)):
                continue
            before, after, wanted = [None if v == "?" else Decimal(v) for v in (a, b, exp)]
            if any(v is not None and abs(v) > 2147483647 for v in (before, after, wanted)):
                continue
            with localcontext() as ctx:
                ctx.prec = 1100
                diff = None if None in (before, after) else after - before
        except InvalidOperation:
            continue
        breakdown = {}
        if metric == "diplomatic_victory_points" and resolutions is not None:
            bonus = _winning_vote_points(lines, token, stage, resolutions) if int(key) in resolutions else None
            breakdown = {"resolution_change": exp, "winning_vote_points": bonus}
            wanted = None if wanted is None or bonus is None else wanted + bonus
            exp = "?" if wanted is None else str(wanted)
        status = "UNKNOWN" if diff is None or wanted is None else "MATCH" if diff == wanted else "MISMATCH"
        facts[slot] = CongressReviewFact(stage, "numeric", key, status, {
            **breakdown, "metric": metric, "object": obj, "before": a, "after": b,
            "expected_change": exp, "observed_change": None if diff is None else str(diff),
        })
    return list(facts.values())
