from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.governance import _LUA_POLICY_PAYMENT, _LUA_POLICY_WINDOW
from civ_mcp.results import ResultText


def _fail(message: str) -> str: return f'error({j(message)},0)'
def _fail_lua(expression: str) -> str: return f'error({expression},0)'


_FACTS = W_CORE + LUA_GAME_TERMINAL + _LUA_POLICY_WINDOW + """
local function integer(v) return wInt(v,nil,"POLICY_FACT_UNKNOWN") end
local function boolean(v) return wBool(v,"POLICY_FACT_UNKNOWN") end
local function government(v) integer(v);assert(v==-1 or GameInfo.Governments[v]~=nil,"GOVERNMENT_UNKNOWN");return v end
local function slotCount(v) return wInt(v,0,"POLICY_SLOT_COUNT_UNKNOWN") end
local function slotType(v) integer(v);assert(GameInfo.GovernmentSlots[v]~=nil,"UNKNOWN_SLOT_TYPE");return v end
local function policyIdentity(index,requested)
 assert(scopeIndex(index),"POLICY_INDEX_UNKNOWN")
 local card=GameInfo.Policies[index]
 assert(card and card.Index==index and scopeInteger(card.Hash) and type(card.PolicyType)=="string"
  and card.PolicyType:match("^POLICY_[A-Z0-9_]+$") and (not requested or requested==card.PolicyType)
  and type(card.GovernmentSlotType)=="string","POLICY_IDENTITY_CHANGED")
 for _,key in ipairs({card.Hash,card.PolicyType}) do
  local other=GameInfo.Policies[key]
  assert(other and other.Index==index and other.Hash==card.Hash and other.PolicyType==card.PolicyType
   and other.GovernmentSlotType==card.GovernmentSlotType,"POLICY_IDENTITY_CHANGED")
 end
 return card
end
local function checkCards(r)
 for slot=0,r.count-1 do
  local st=GameInfo.GovernmentSlots[r.types[slot]]
  assert(st.GovernmentSlotType==r.slotNames[slot] and st.AllowsAnyPolicy==r.wildcards[slot],"POLICY_LAYOUT_CHANGED")
  for _,index in ipairs({r.current[slot],r.final[slot]}) do
   if index>=0 then
    local card=policyIdentity(index,r.names[index])
    assert(card.Hash==r.hashes[index] and card.GovernmentSlotType==r.kinds[index],"POLICY_IDENTITY_CHANGED")
   end
  end
 end
end
local function checkLayout(r,culture)
 if government(culture:GetCurrentGovernment())~=r.government or slotCount(culture:GetNumPolicySlots())~=r.count then r.invalid="POLICY_LAYOUT_CHANGED" end
 for slot=0,r.count-1 do if slotType(culture:GetSlotType(slot))~=r.types[slot] then r.invalid="POLICY_LAYOUT_CHANGED" end end
 assert(not r.invalid,r.invalid)
end
local function checkPlan(r,culture)
 -- Native clears are a dense array of zero-based slots. Additions are keyed by slot.
 local clearCount,addCount=0,0
 for k in pairs(r.clear) do assert(scopeIndex(k) and k>=1 and k<=r.count,"POLICY_CLEAR_CHANGED");clearCount=clearCount+1 end
 for k in pairs(r.add) do assert(scopeIndex(k) and k<r.count,"POLICY_ADD_CHANGED");addCount=addCount+1 end
 assert(clearCount==r.count and addCount==r.count,"POLICY_PLAN_CHANGED")
 for slot=0,r.count-1 do
  assert(r.clear[slot+1]==slot,"POLICY_CLEAR_CHANGED")
  local index=r.final[slot];local policy=GameInfo.Policies[index]
  assert(policy and policy.Index==index and policy.Hash==r.add[slot] and GameInfo.Policies[policy.Hash].Index==index
   and (not r.requested[slot] or policy.PolicyType==r.requested[slot]),"POLICY_IDENTITY_CHANGED")
  assert(boolean(culture:IsPolicyUnlocked(policy.Hash)) and not boolean(culture:IsPolicyObsolete(policy.Hash)),"POLICY_ELIGIBILITY_CHANGED")
  local origin=r.origins[index];local relocating=origin~=nil and origin~=slot and r.requested[origin]~=nil and r.final[origin]~=index
  assert(boolean(culture:CanSlotPolicy(index,slot)) or r.current[slot]==index or relocating,"POLICY_CANNOT_SLOT")
 end
end
local function checkSlots(r,culture,expected,reason)
 checkLayout(r,culture)
 checkCards(r)
 -- A getter for a later slot can invalidate one already read.
 for pass=1,2 do
  for slot=0,r.count-1 do assert(culture:GetSlotPolicy(slot)==expected[slot],reason..slot) end
  checkLayout(r,culture)
 end
 checkCards(r)
end
local function checkSend(r,culture,unlock)
 checkSlots(r,culture,r.current,"POLICY_BASELINE_CHANGED:")
 local reason=policyWindow(r.owner,culture,unlock)
 assert(not reason,reason)
 assert(not gameTerminal(r.owner),"GAME_OVER")
 assert(sameScope(r),"POLICY_SCOPE_CHANGED")
end
local function sendPolicies(r,culture)
 __civmcpPolicyCheck(r,"policyEntered")
 local response=culture:RequestPolicyChanges(r.clear,r.add)
 if response==nil or response==true then __civmcpPolicyCheck(r,"policyReturned") end
end
"""


# Keep a private copy across Lua calls. The public receipt and the tables
# passed to native code must never become the authority for the next stage.
_SEAL = """
local function seal(r)
 local saved={}
 for k,v in pairs(r) do
  if type(v)=="table" then
   saved[k]={}
   for i,value in pairs(v) do saved[k][i]=value end
  else saved[k]=v end
 end
 local function same(a,b)
  for k,v in pairs(a) do
   if type(v)=="table" then
    if type(b[k])~="table" or not same(v,b[k]) then return false end
   elseif v~=b[k] then return false end
  end
  for k in pairs(b) do if a[k]==nil then return false end end
  return true
 end
 local mode=r.noop and "NOOP" or r.cost>0 and "PAID" or "FREE"
 local steps={unlockEntered="unlockReturned",unlockReturned="paid",paid="policyEntered",
              policyEntered="policyReturned",policyReturned="readback"}
 local nextStep=mode=="PAID" and "unlockEntered" or mode=="FREE" and "paid" or "readback"
 local invalid=false
 return function(record,step)
  assert(not r.invalid,r.invalid==true and "POLICY_SCOPE_CHANGED" or r.invalid)
  if record~=r or __civmcpPolicyPlan~=r or not same(saved,r) then invalid=true end
  assert(not invalid,"POLICY_RECEIPT_CHANGED")
  if step then
   assert(nextStep==step and steps[step],"POLICY_PHASE_CHANGED")
   saved[step],r[step]=true,true
   nextStep=steps[step]
  end
  return mode,nextStep
 end
end
"""


def build_policy_plan(assignments: dict[int, str], token: str) -> str:
    entries = ", ".join(f"[{slot}]={j(policy)}" for slot, policy in assignments.items())
    return emit(f'''
local ok,r=pcall(function()
assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
local me=Game.GetLocalPlayer();local pCulture=Players[me]:GetCulture()
local scope=wScope(me);scope.government=government(pCulture:GetCurrentGovernment())
local numSlots=slotCount(pCulture:GetNumPolicySlots())
if numSlots<=0 then {_fail("ERR:NO_GOVERNMENT|No government selected")} end
local requested,current,final,origins={{{entries}}},{{}},{{}},{{}}
local names,hashes,kinds,slotNames,wildcards={{}},{{}},{{}},{{}},{{}}
local function remember(index,key)
 local card=policyIdentity(index,key)
 names[index],hashes[index],kinds[index]=card.PolicyType,card.Hash,card.GovernmentSlotType
end
for slot=0,numSlots-1 do
 local index=integer(pCulture:GetSlotPolicy(slot));assert(index>=-1,"POLICY_SLOT_UNKNOWN")
 current[slot],final[slot]=index,index
 if index>=0 then remember(index);assert(origins[index]==nil,"DUPLICATE_ACTIVE_POLICY");origins[index]=slot end
end
for slot,policyType in pairs(requested) do
 if type(slot)~="number" or slot%1~=0 or slot<0 or slot>=numSlots then {_fail_lua('"ERR:INVALID_POLICY_SLOT|" .. tostring(slot)')} end
 if string.upper(policyType)=="NONE" then final[slot]=-1
 else local p=GameInfo.Policies[policyType];if not p then {_fail_lua('"ERR:POLICY_NOT_FOUND|" .. policyType')} end
  remember(p.Index,policyType);final[slot]=p.Index
 end
end
local seen={{}}
for slot=0,numSlots-1 do local i=final[slot];if i>=0 then if seen[i]~=nil then {_fail_lua('"ERR:DUPLICATE_POLICY|" .. GameInfo.Policies[i].PolicyType')} end;seen[i]=slot end end
local clearList,addList,types={{}},{{}},{{}}
for slot=0,numSlots-1 do
 types[slot]=slotType(pCulture:GetSlotType(slot));local index=final[slot]
 local st=GameInfo.GovernmentSlots[types[slot]]
 slotNames[slot],wildcards[slot]=st.GovernmentSlotType,st.AllowsAnyPolicy
 if index>=0 then
  local policy=GameInfo.Policies[index];if not policy then {_fail_lua('"ERR:POLICY_NOT_FOUND|" .. tostring(index)')} end
  if not (st.AllowsAnyPolicy==true or st.AllowsAnyPolicy==1) and st.GovernmentSlotType~=policy.GovernmentSlotType then {_fail_lua('"ERR:SLOT_MISMATCH|" .. policy.PolicyType .. " cannot go in slot " .. slot .. " (" .. st.GovernmentSlotType .. ")"')} end
  if not boolean(pCulture:IsPolicyUnlocked(policy.Hash)) then {_fail_lua('"ERR:POLICY_LOCKED|" .. policy.PolicyType')} end
  if boolean(pCulture:IsPolicyObsolete(policy.Hash)) then {_fail_lua('"ERR:POLICY_OBSOLETE|" .. policy.PolicyType')} end
  local origin=origins[index];local relocating=origin~=nil and origin~=slot and requested[origin]~=nil and final[origin]~=index
  if not boolean(pCulture:CanSlotPolicy(index,slot)) and current[slot]~=index and not relocating then {_fail_lua('"ERR:CANNOT_SLOT|" .. policy.PolicyType .. " rejected for slot " .. slot')} end
  addList[slot]=integer(policy.Hash)
 end
 table.insert(clearList,slot)
end
local changed=false;for slot=0,numSlots-1 do if current[slot]~=final[slot] then changed=true end end
if changed then
 local empty={{}};for slot=0,numSlots-1 do if final[slot]<0 then table.insert(empty,tostring(slot)) end end
 if #empty>0 then {_fail_lua('"ERR:POLICY_PLAN_INCOMPLETE|Empty final slots: "..table.concat(empty,",")..". Assign all empty slots in one policy set command; no payment or policy submission."')} end
end
local r=scope
r.token,r.count,r.types={j(token)},numSlots,types
r.current,r.final,r.origins,r.requested=current,final,origins,requested
r.names,r.hashes,r.kinds,r.slotNames,r.wildcards=names,hashes,kinds,slotNames,wildcards
r.clear,r.add,r.noop=clearList,addList,not changed
assert(r.government>=0,"NO_GOVERNMENT");if r.noop then return r end
{_LUA_POLICY_PAYMENT}
if policyCost==nil then {_fail('ERR:POLICY_UNLOCK_UNKNOWN|Policy unlock cost unavailable; no submission.')} end
if policyCost>0 then
 if policyCurrency==nil or policyBalance==nil then {_fail_lua('"ERR:POLICY_UNLOCK_UNKNOWN|required=" .. policyCost .. "|currency=" .. (policyCurrency or "UNKNOWN") .. "|balance=" .. tostring(policyBalance or "UNKNOWN") .. "|No submission."')} end
 if policyBalance<policyCost then {_fail_lua('"ERR:POLICY_UNLOCK_UNAFFORDABLE|required=" .. policyCost .. "|balance=" .. policyBalance .. "|currency=" .. policyCurrency .. "|No submission."')} end
end
r.cost,r.currency,r.balance=policyCost,policyCurrency,policyBalance
checkPlan(r,pCulture)
{_LUA_POLICY_PAYMENT}
assert(policyCost==r.cost,"POLICY_COST_CHANGED")
if r.cost==0 then assert(boolean(pCulture:PolicyChangeMade())==false,"POLICIES_ALREADY_CHANGED")
else assert(policyCurrency==r.currency and policyBalance==r.balance,"POLICY_FUNDS_CHANGED") end
checkSend(r,pCulture,r.cost>0)
return r
end)
if not ok then print("ERR:POLICY_PLAN_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpPolicyPlan=r
__civmcpPolicyCheck=seal(r)
if not r.noop then
 if r.cost>0 then
  __civmcpPolicyCheck(r,"unlockEntered")
  local response=UI.RequestPlayerOperation(r.owner,PlayerOperations.UNLOCK_POLICIES,{{}})
  if response==nil or response==true then __civmcpPolicyCheck(r,"unlockReturned") end
 else __civmcpPolicyCheck(r,"paid");sendPolicies(r,Players[r.owner]:GetCulture()) end
end
print("OK:POLICY_PLAN_REQUESTED|"..r.token)''', _FACTS, _SEAL)


_OBSERVE = _FACTS + '''
local function observe(r,token)
 assert(type(r)=="table" and r.token==token,"POLICY_RECEIPT_UNAVAILABLE")
 local mode,step=__civmcpPolicyCheck(r)
 assert(sameScope(r),r.invalid==true and "POLICY_SCOPE_CHANGED" or r.invalid or "POLICY_SCOPE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local me=r.owner;local pCulture=Players[me]:GetCulture()
 if step=="readback" then
  checkSlots(r,pCulture,r.final,"POLICY_SLOT_UNCONFIRMED:")
  assert(sameScope(r) and UI.IsGameCoreBusy()==false,"POLICY_CONFIRMATION_CHANGED")
  __civmcpPolicyCheck(r)
  return mode=="NOOP" and "UNCHANGED" or "SET",mode
 end
 assert(mode=="PAID" and (step=="paid" or step=="policyEntered"),"POLICY_REQUEST_NOT_RETURNED")
 checkLayout(r,pCulture)
 checkPlan(r,pCulture)
 {PAYMENT}
 assert(policyCost==0 and policyCurrency==r.currency and policyBalance~=nil and math.abs(policyBalance-(r.balance-r.cost))<0.000001,"UNLOCK_PAYMENT_UNCONFIRMED")
 assert(boolean(pCulture:PolicyChangeMade())==false,"POLICY_UNLOCK_NOT_AVAILABLE")
 checkSend(r,pCulture,false)
 __civmcpPolicyCheck(r,step=="paid" and "paid" or nil)
 return "READY",mode,pCulture
end
'''.replace('{PAYMENT}', _LUA_POLICY_PAYMENT)


def build_policy_confirmation(token: str) -> str:
    return emit(f'''
local r=__civmcpPolicyPlan;local ok,status,mode=pcall(observe,r,{j(token)})
if ok then print("POLICY_MODE|"..r.token.."|"..mode) end
if type(r)=="table" and r.token=={j(token)} then
 print("POLICY_PROGRESS|"..r.token.."|unlock_entered:"..tostring(r.unlockEntered==true).."|unlock_returned:"..tostring(r.unlockReturned==true).."|paid:"..tostring(r.paid==true).."|policy_entered:"..tostring(r.policyEntered==true).."|policy_returned:"..tostring(r.policyReturned==true))
end
if ok and status=="READY" then print("POLICY_READY|"..r.token) elseif ok then print("POLICY_CONFIRMED|"..r.token.."|"..status)
else print("POLICY_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def build_policy_continuation(token: str) -> str:
    return emit(f'''
local r=__civmcpPolicyPlan;local ok,status,mode,culture=pcall(observe,r,{j(token)})
if ok and status=="READY" then sendPolicies(r,culture);print("OK:POLICY_CONTINUED|"..r.token)
else print("POLICY_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def _policy_stage(lines: list[str], token: str) -> str | None:
    # No-op, paid unlock, free application and paid application have different
    # native footprints. A status label by itself cannot authorize another write.
    row = one_row(lines, ("POLICY_READY|", "POLICY_CONFIRMED|"),
                  forbidden=("POLICY_OBSERVED|", "ERR:", "MAYBE:"))
    progress = one_row(lines, "POLICY_PROGRESS|", 7)
    mode = one_row(lines, "POLICY_MODE|", 3)
    if not row or not progress or progress[1] != token or not mode or mode[1] != token:
        return None
    fields = ("unlock_entered", "unlock_returned", "paid", "policy_entered", "policy_returned")
    stages = {
        (False, False, False, False, False): ["POLICY_CONFIRMED", token, "UNCHANGED"],
        (True, True, True, False, False): ["POLICY_READY", token],
        (False, False, True, True, True): ["POLICY_CONFIRMED", token, "SET"],
        (True, True, True, True, True): ["POLICY_CONFIRMED", token, "SET"],
    }
    for flags, expected in stages.items():
        if mode[2] != ("PAID" if flags[0] else "FREE" if flags[3] else "NOOP"):
            continue
        if row == expected and progress[2:] == [f"{name}:{str(value).lower()}" for name, value in zip(fields, flags)]:
            return "READY" if len(row) == 2 else row[2]
    return None


def policy_plan_ready(lines: list[str], token: str) -> bool:
    return _policy_stage(lines, token) == "READY"


def parse_policy_confirmation(lines: list[str], token: str) -> str | None:
    status = _policy_stage(lines, token)
    if status == 'SET':
        return 'POLICIES_SET|Complete original policy plan confirmed.'
    if status == 'UNCHANGED':
        return ResultText('POLICIES_UNCHANGED|Requested slots unchanged. No payment or submission. Card effects unverified.',
                          kind="action", status="confirmed", data={"submitted": False, "noop": True})
    return None
