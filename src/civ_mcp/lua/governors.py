import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._query_lib import LUA_GOVERNOR_COUNTDOWN
from civ_mcp.lua._witness import confirmed_effect, SENTINEL, W_CORE, emit, j, one_row


_CONTEXT = W_CORE + LUA_GAME_TERMINAL + '''
local integer=wInt
local function live(r)
 assert(not gameTerminal(r.owner) and UI.IsGameCoreBusy()==false and sameScope(r),"GOVERNOR_SCOPE_CHANGED")
end
local function localControl(r)
 assert(GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true,"LOCAL_TURN_REQUIRED")
 live(r)
end
local function checkTypes(r)
 local gov=GameInfo.Governors[r.governor]
 assert(gov.GovernorType==r.governor and gov.Index==r.index and gov.Hash==r.hash,"GOVERNOR_CHANGED")
 if r.promotion then
  local p=GameInfo.GovernorPromotions[r.promotion]
  assert(p.GovernorPromotionType==r.promotion and p.Index==r.promotionIndex and p.Hash==r.promotionHash,"PROMOTION_CHANGED")
  for row in GameInfo.GovernorPromotionSets() do
   if row.GovernorType==r.governor and row.GovernorPromotion==r.promotion then return end
  end
  error("PROMOTION_NOT_IN_TREE")
 end
end
local function post(city)
 if city==nil then return "unassigned" end
 local owner,id=integer(city:GetOwner(),0),integer(city:GetID(),0)
 local x,y=integer(city:GetX(),0),integer(city:GetY(),0)
 assert(owner<=63,"CITY_OWNER_UNKNOWN")
 return owner..":"..id.."@"..x..","..y
end
-- Check the actor separately. The other governor is identified by the destination,
-- never by city ID alone (our capital and a city-state can share the same ID).
local function otherOccupant(pg,r)
 local occupant
 for gov in GameInfo.Governors() do
  if gov.GovernorType~=r.governor and gov.TransitionStrength and gov.TransitionStrength>0
    and wBool(pg:HasGovernor(gov.Hash)) then
   local city=pg:GetGovernor(gov.Hash):GetAssignedCity()
   if city~=nil and city:GetOwner()==r.targetOwner and city:GetID()==r.city then
    assert(not occupant and post(city)==r.destination,"AMBIGUOUS_GOVERNOR_POST")
    occupant=gov.GovernorType
   end
  end
 end
 return occupant
end
local function verifyPost(pg,r)
 local city=wCity(r.targetOwner,r.city)
 assert(post(city)==r.destination and city:GetX()==r.cityX and city:GetY()==r.cityY,"CITY_POSITION_CHANGED")
 assert(pg:HasGovernor(r.hash)==true and post(pg:GetGovernor(r.hash):GetAssignedCity())==r.destination
  and not otherOccupant(pg,r),"ASSIGNMENT_UNCONFIRMED")
end
'''


def build_governor_action(operation: str, governor_type: str, token: str,
                          *, promotion_type: str | None = None, city_id: int | None = None,
                          target_owner: int | None = None) -> str:
    return emit(f'''
local function verifyCommand(r)
 local ops=PlayerOperations
 local command=({{appoint_governor="APPOINT_GOVERNOR",promote_governor="PROMOTE_GOVERNOR",assign_governor="ASSIGN_GOVERNOR"}})[r.operation]
 assert(type(UI.RequestPlayerOperation)=="function" and scopeInteger(r.op) and ops[command]==r.op,"OPERATION_UNAVAILABLE")
 for _,key in ipairs({{"APPOINT_GOVERNOR","PROMOTE_GOVERNOR","ASSIGN_GOVERNOR"}}) do
  assert(key==command or ops[key]~=r.op,"AMBIGUOUS_GOVERNOR_COMMAND")
 end
 local fields={{PARAM_GOVERNOR_TYPE=r.index,PARAM_GOVERNOR_PROMOTION_TYPE=r.promotionIndex,
               PARAM_CITY_DEST=r.city,PARAM_PLAYER_ONE=r.targetOwner}}
 local seen={{}}
 for name,value in pairs(fields) do
  local key=ops[name]
  assert((scopeInteger(key) or (type(key)=="string" and key~="")) and not seen[key] and r.params[key]==value,"GOVERNOR_PARAMETER_CHANGED")
  seen[key]=true
 end
end
local token={j(token)}
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local r=wScope(owner,{{token=token,operation={j(operation)},governor={j(governor_type)}}})
 local pg=Players[owner]:GetGovernors()
 local gov=GameInfo.Governors[{j(governor_type)}]
 assert(gov and integer(gov.Index)>=0 and integer(gov.Hash),"GOVERNOR_NOT_FOUND")
 local has=pg:HasGovernor(gov.Hash)
 assert(type(has)=="boolean","GOVERNOR_STATUS_UNAVAILABLE")
 r.hash,r.index=gov.Hash,gov.Index
 if r.operation~="assign_governor" then
  r.spent=integer(pg:GetGovernorPointsSpent());assert(r.spent>=0,"TITLE_BASELINE_UNAVAILABLE")
 end
 if r.operation=="appoint_governor" then
  r.noop=has
  if not r.noop then
   assert(pg:CanAppoint()==true and pg:CanEverAppointGovernor(gov.Hash)==true,"CANNOT_APPOINT")
  end
  r.op=PlayerOperations.APPOINT_GOVERNOR
  r.params={{[PlayerOperations.PARAM_GOVERNOR_TYPE]=gov.Index}}
 elseif r.operation=="promote_governor" then
  assert(has,"GOVERNOR_NOT_APPOINTED")
  local promo=GameInfo.GovernorPromotions[{j(promotion_type) if promotion_type is not None else 'nil'}]
  assert(promo and integer(promo.Index)>=0 and integer(promo.Hash),"PROMOTION_NOT_FOUND")
  r.promotion={j(promotion_type) if promotion_type is not None else 'nil'}
  r.promotionHash,r.promotionIndex=promo.Hash,promo.Index
  r.noop=pg:GetGovernor(gov.Hash):HasPromotion(promo.Hash)
  assert(type(r.noop)=="boolean","PROMOTION_STATUS_UNAVAILABLE")
  if not r.noop then assert(pg:CanEarnPromotion(gov.Hash,promo.Hash)==true,"CANNOT_PROMOTE") end
  r.op=PlayerOperations.PROMOTE_GOVERNOR
  r.params={{[PlayerOperations.PARAM_GOVERNOR_TYPE]=gov.Index,[PlayerOperations.PARAM_GOVERNOR_PROMOTION_TYPE]=promo.Index}}
 elseif r.operation=="assign_governor" then
  assert(has,"GOVERNOR_NOT_APPOINTED")
  r.targetOwner=integer({j(target_owner) if target_owner is not None else 'owner'})
  assert(r.targetOwner>=0 and r.targetOwner<=63,"TARGET_OWNER_UNAVAILABLE")
  local city=wCity(r.targetOwner,{city_id if city_id is not None else 'nil'})
  local assigned=pg:GetGovernor(gov.Hash):GetAssignedCity()
  r.city=city:GetID();r.cityX=integer(city:GetX());r.cityY=integer(city:GetY())
  assert(r.cityX>=0 and r.cityY>=0,"CITY_POSITION_UNAVAILABLE")
  r.source,r.destination=post(assigned),post(city)
  r.displaced=otherOccupant(pg,r)
  r.noop=r.source==r.destination
  assert(not r.noop or not r.displaced,"AMBIGUOUS_GOVERNOR_POST")
  if not r.noop then assert(pg:CanAssignGovernor(gov.Hash,city,true)==true,"CANNOT_ASSIGN") end
  r.op=PlayerOperations.ASSIGN_GOVERNOR
  r.params={{[PlayerOperations.PARAM_GOVERNOR_TYPE]=gov.Index,
   [PlayerOperations.PARAM_CITY_DEST]=r.city,[PlayerOperations.PARAM_PLAYER_ONE]=r.targetOwner}}
  assert(sameScope(r),"ASSIGNMENT_SCOPE_CHANGED")
 end
 -- A permission callback may change eligibility before the request is built.
 if not r.noop then
  if r.operation=="assign_governor" then
   assert(pg:CanAssignGovernor(r.hash,wCity(r.targetOwner,r.city),true)==true,"CANNOT_ASSIGN")
  elseif r.operation=="promote_governor" then
   assert(pg:CanEarnPromotion(r.hash,r.promotionHash)==true,"CANNOT_PROMOTE")
   assert(pg:GetGovernor(r.hash):HasPromotion(r.promotionHash)==false,"PROMOTION_STATUS_CHANGED")
  else
   assert(pg:CanAppoint()==true and pg:CanEverAppointGovernor(r.hash)==true,"CANNOT_APPOINT")
  end
  assert(pg:HasGovernor(r.hash)==has,"APPOINTMENT_CHANGED")
 end
 if r.operation=="assign_governor" then
  local target=wCity(r.targetOwner,r.city)
  assert(target:GetX()==r.cityX and target:GetY()==r.cityY,"CITY_POSITION_CHANGED")
  assert(post(pg:GetGovernor(r.hash):GetAssignedCity())==r.source and otherOccupant(pg,r)==r.displaced,
    "GOVERNOR_POST_CHANGED")
 else
  local total=integer(pg:GetGovernorPoints(),0)
  assert(total>=r.spent and (r.noop or total>r.spent),"NO_GOVERNOR_TITLES")
  assert(pg:GetGovernorPointsSpent()==r.spent,"TITLE_BASELINE_CHANGED")
 end
 checkTypes(r)
 if r.noop then live(r) else localControl(r); verifyCommand(r) end
 return r
end)
if not ok then print("ERR:GOVERNOR_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpGovernor and __civmcpGovernor.token==token) then
 __civmcpGovernor=r
 if not r.noop then
  r.entered=true
  local result=UI.RequestPlayerOperation(r.owner,r.op,r.params)
  r.returned=result==nil or result==true
 end
end
print("OK:GOVERNOR_REQUESTED|"..r.operation.."|"..r.governor)
''', _CONTEXT)


def build_governor_confirmation(operation: str, governor_type: str, token: str,
                               *, promotion_type: str | None = None, city_id: int | None = None,
                               target_owner: int | None = None) -> str:
    return emit(f'''
local r=__civmcpGovernor
local ok,detail=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.operation=={j(operation)}
  and r.governor=={j(governor_type)},"RECEIPT_MISSING_OR_MISMATCHED")
 assert(type(r.noop)=="boolean" and (r.noop and not r.entered or not r.noop and r.entered==true and r.returned==true),"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local pg=Players[r.owner]:GetGovernors()
 assert(pg:HasGovernor(r.hash)==true and pg:GetGovernor(r.hash)~=nil,"GOVERNOR_UNCONFIRMED")
 local spent
 if r.operation~="assign_governor" then
  spent=integer(pg:GetGovernorPointsSpent())
  assert(spent==r.spent+(r.noop and 0 or 1) and integer(pg:GetGovernorPoints(),0)>=spent,"TITLE_DELTA_UNCONFIRMED")
 end
 if r.operation=="promote_governor" then
  assert(r.promotion=={j(promotion_type) if promotion_type is not None else 'nil'},"PROMOTION_CHANGED")
  assert(pg:GetGovernor(r.hash):HasPromotion(r.promotionHash)==true,"PROMOTION_UNCONFIRMED")
  assert(pg:HasGovernor(r.hash)==true and pg:GetGovernorPointsSpent()==spent and pg:GetGovernorPoints()>=spent,
   "PROMOTION_BASELINE_CHANGED")
  return "promotion:"..r.promotion..",spent:"..spent
 end
 if r.operation=="assign_governor" then
  assert(sameScope(r),"ASSIGNMENT_SCOPE_CHANGED")
  assert(r.city=={city_id if city_id is not None else 'nil'}
   and r.targetOwner=={j(target_owner) if target_owner is not None else 'r.owner'},"CITY_TARGET_CHANGED")
  verifyPost(pg,r)
  local governor=pg:GetGovernor(r.hash)
  local reportOK,established,turns=pcall(function()
   local established=governor:IsEstablished()
   assert(type(established)=="boolean")
   return established,established and 0 or governorCountdown(governor)
  end)
  local displacement=""
  if r.displaced then
   local previous=GameInfo.Governors[r.displaced]
   assert(previous.GovernorType==r.displaced and pg:HasGovernor(previous.Hash)==true,"INCUMBENT_UNKNOWN")
   local now=post(pg:GetGovernor(previous.Hash):GetAssignedCity())
   assert(now~=r.destination,"INCUMBENT_STILL_ASSIGNED")
   displacement=",displaced:"..r.displaced..",now:"..now
  end
  verifyPost(pg,r)
  assert(sameScope(r),"ASSIGNMENT_SCOPE_CHANGED")
  return "target_owner:"..r.targetOwner..",city:"..r.city..",established:"..(reportOK and tostring(established) or "unknown")
   ..",turns:"..(reportOK and turns~=nil and tostring(turns) or "unknown")..displacement
 end
 return "spent:"..spent
end)
if ok and pcall(function()
 checkTypes(r);live(r)
 assert(__civmcpGovernor==r and r.token=={j(token)} and (r.noop or r.returned==true))
end) then print("GOVERNOR_CONFIRMED|"..r.token.."|"..r.operation.."|"..r.governor.."|"..tostring(r.noop).."|"..detail)
else print("GOVERNOR_OBSERVED|{token}|"..tostring(detail)) end
''', _CONTEXT + LUA_GOVERNOR_COUNTDOWN)


def parse_governor_confirmation(lines: list[str], operation: str, governor_type: str, token: str,
                                *, promotion_type: str | None = None, city_id: int | None = None,
                                target_owner: int | None = None) -> str | None:
    row = one_row(lines, 'GOVERNOR_CONFIRMED|', 6, forbidden=('GOVERNOR_OBSERVED|', 'ERR:'))
    if row is None:
        return None
    if row[1:4] != [token, operation, governor_type] or row[4] not in ('true', 'false'):
        return None
    if operation == "assign_governor":
        prefix = f"target_owner:{target_owner},city:{city_id},"
        progress = r"established:(?:true,turns:0|false,turns:(?:[0-9]+|unknown)|unknown,turns:unknown)"
        displacement = r"(?:,displaced:(GOVERNOR_[A-Z0-9_]+),now:(unassigned|[0-9]+:[0-9]+@[0-9]+,[0-9]+))?"
        match = re.fullmatch(prefix + progress + displacement, row[5])
        if city_id is None or target_owner is None or not match:
            return None
        if match[1] and (row[4] == "true" or match[1] == governor_type
                         or match[2].startswith(f"{target_owner}:{city_id}@")):
            return None
    elif operation in ("appoint_governor", "promote_governor"):
        if operation == "promote_governor" and not promotion_type:
            return None
        prefix = f"promotion:{re.escape(promotion_type)}," if promotion_type else ""
        if not re.fullmatch(prefix + r"spent:[0-9]+", row[5]):
            return None
    else:
        return None
    label = 'GOVERNOR_UNCHANGED' if row[4] == 'true' else {
        'appoint_governor': 'APPOINTED', 'promote_governor': 'PROMOTED',
        'assign_governor': 'ASSIGNED',
    }[operation]
    return confirmed_effect(f'{label}|{governor_type}|{row[5]}', noop=row[4] == 'true')


def build_governor_idle_review(token: str, expected_titles: int | None = None) -> str:
    reminder = "IDLE" if expected_titles is None else "OPPORTUNITY"
    return emit(f'''
local ok,r=pcall(function()
 local owner=Game.GetLocalPlayer()
 local r=wScope(owner,{{token={j(token)},expected={expected_titles if expected_titles is not None else 'nil'}}})
 local pg=Players[owner]:GetGovernors()
 r.blocker=integer(EndTurnBlockingTypes.ENDTURN_BLOCKING_GOVERNOR_{reminder})
 assert(NotificationManager.GetFirstEndTurnBlocking(owner)==r.blocker,"NO_CURRENT_{reminder}_REMINDER")
 assert(pg:HasTitleBeenConsidered()==false and type(pg.SetTitleConsidered)=="function","REVIEW_UNAVAILABLE")
 r.earned,r.spent=integer(pg:GetGovernorPoints(),0),integer(pg:GetGovernorPointsSpent(),0)
 assert(r.spent<=r.earned and (not r.expected or r.earned-r.spent==r.expected),"TITLE_BALANCE_CHANGED")
 assert(pg:GetGovernorPointsSpent()==r.spent and pg:GetGovernorPoints()==r.earned
  and pg:HasTitleBeenConsidered()==false and NotificationManager.GetFirstEndTurnBlocking(owner)==r.blocker,
  "GOVERNOR_REMINDER_CHANGED")
 localControl(r)
 return r
end)
if not ok then print("ERR:GOVERNOR_IDLE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpIdleReview and __civmcpIdleReview.token==r.token) then
 __civmcpIdleReview=r
 local result=Players[r.owner]:GetGovernors():SetTitleConsidered(true)
 r.returned=result==nil or result==true
end
print("OK:GOVERNOR_IDLE_REQUESTED|{token}")
''', _CONTEXT)


def build_governor_idle_query(token: str, expected_titles: int | None = None) -> str:
    reminder = "IDLE" if expected_titles is None else "OPPORTUNITY"
    return emit(f'''
local r=__civmcpIdleReview
local ok=pcall(function()
 assert(r and r.token=={j(token)} and r.returned==true and sameScope(r))
 assert(UI.IsGameCoreBusy()==false)
 local pg=Players[r.owner]:GetGovernors()
 local nextBlocker=NotificationManager.GetFirstEndTurnBlocking(r.owner)
 assert(r.expected=={expected_titles if expected_titles is not None else 'nil'} and (not r.expected or r.earned-r.spent==r.expected))
 assert(scopeInteger(nextBlocker) and scopeInteger(r.blocker) and nextBlocker~=r.blocker
  and r.blocker==EndTurnBlockingTypes.ENDTURN_BLOCKING_GOVERNOR_{reminder})
 assert(pg:HasTitleBeenConsidered()==true and pg:GetGovernorPoints()==r.earned and pg:GetGovernorPointsSpent()==r.spent)
 assert(pg:HasTitleBeenConsidered()==true and NotificationManager.GetFirstEndTurnBlocking(r.owner)==nextBlocker)
 live(r)
 assert(__civmcpIdleReview==r and r.returned==true and r.token=={j(token)})
end)
if ok then print("GOVERNOR_IDLE_REVIEWED|{token}|"..r.owner.."|"..tostring(r.expected))
else print("GOVERNOR_IDLE_UNVERIFIED|{token}") end
''', _CONTEXT)


def confirm_governor_idle(rows: list[str], owner: int, token: str, expected_titles: int | None = None) -> str | None:
    row = one_row(rows, "GOVERNOR_IDLE_REVIEWED|", 4, forbidden=("ERR:", "GOVERNOR_IDLE_UNVERIFIED|"))
    if row and row[1:] == [token, str(owner), "nil" if expected_titles is None else str(expected_titles)]:
        if expected_titles is not None:
            return f"GOVERNOR_TITLES_KEPT|remaining:{expected_titles}|titles_spent:0"
        return "GOVERNOR_IDLE_REVIEWED|titles_spent:0"
    return None
