from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.governance import _LUA_POLICY_PAYMENT
from civ_mcp.results import ResultText


def _fail(message: str) -> str: return f'error({j(message)},0)'
def _fail_lua(expression: str) -> str: return f'error({expression},0)'


_FACTS = W_CORE + """
local function integer(v) return wInt(v,nil,"POLICY_FACT_UNKNOWN") end
local function boolean(v) return wBool(v,"POLICY_FACT_UNKNOWN") end
local function government(v) integer(v);assert(v==-1 or GameInfo.Governments[v]~=nil,"GOVERNMENT_UNKNOWN");return v end
local function slotCount(v) return wInt(v,0,"POLICY_SLOT_COUNT_UNKNOWN") end
local function slotType(v) integer(v);assert(GameInfo.GovernmentSlots[v]~=nil,"UNKNOWN_SLOT_TYPE");return v end
"""


def build_policy_plan(assignments: dict[int, str], token: str) -> str:
    entries = ", ".join(f"[{slot}]={j(policy)}" for slot, policy in assignments.items())
    return emit(f'''
local ok,r=pcall(function()
assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
local me=Game.GetLocalPlayer();local pCulture=Players[me]:GetCulture();local numSlots=slotCount(pCulture:GetNumPolicySlots())
if numSlots<=0 then {_fail("ERR:NO_GOVERNMENT|No government selected")} end
local requested,current,final,origins={{{entries}}},{{}},{{}},{{}}
for slot=0,numSlots-1 do
 local index=integer(pCulture:GetSlotPolicy(slot));assert(index>=-1,"POLICY_SLOT_UNKNOWN")
 current[slot],final[slot]=index,index;if index>=0 then origins[index]=slot end
end
for slot,policyType in pairs(requested) do
 if type(slot)~="number" or slot%1~=0 or slot<0 or slot>=numSlots then {_fail_lua('"ERR:INVALID_POLICY_SLOT|" .. tostring(slot)')} end
 if string.upper(policyType)=="NONE" then final[slot]=-1
 else local p=GameInfo.Policies[policyType];if not p then {_fail_lua('"ERR:POLICY_NOT_FOUND|" .. policyType')} end;final[slot]=p.Index end
end
local seen={{}}
for slot=0,numSlots-1 do local i=final[slot];if i>=0 then if seen[i]~=nil then {_fail_lua('"ERR:DUPLICATE_POLICY|" .. GameInfo.Policies[i].PolicyType')} end;seen[i]=slot end end
local clearList,addList,types={{}},{{}},{{}}
for slot=0,numSlots-1 do
 types[slot]=slotType(pCulture:GetSlotType(slot));local index=final[slot]
 if index>=0 then
  local policy=GameInfo.Policies[index];if not policy then {_fail_lua('"ERR:POLICY_NOT_FOUND|" .. tostring(index)')} end
  local st=GameInfo.GovernmentSlots[pCulture:GetSlotType(slot)];if not st then {_fail_lua('"ERR:UNKNOWN_SLOT_TYPE|" .. slot')} end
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
local r=wScope(me,{{token={j(token)},government=government(pCulture:GetCurrentGovernment()),count=numSlots,types=types,
 current=current,final=final,origins=origins,requested=requested,clear=clearList,add=addList,noop=not changed}})
assert(r.government>=0,"NO_GOVERNMENT");if r.noop then return r end
{_LUA_POLICY_PAYMENT}
if policyCost==nil then {_fail('ERR:POLICY_UNLOCK_UNKNOWN|Policy unlock cost unavailable; no submission.')} end
if policyCost>0 then
 if policyCurrency==nil or policyBalance==nil then {_fail_lua('"ERR:POLICY_UNLOCK_UNKNOWN|required=" .. policyCost .. "|currency=" .. (policyCurrency or "UNKNOWN") .. "|balance=" .. tostring(policyBalance or "UNKNOWN") .. "|No submission."')} end
 if policyBalance<policyCost then {_fail_lua('"ERR:POLICY_UNLOCK_UNAFFORDABLE|required=" .. policyCost .. "|balance=" .. policyBalance .. "|currency=" .. policyCurrency .. "|No submission."')} end
end
r.cost,r.currency,r.balance=policyCost,policyCurrency,policyBalance;assert(type(pCulture.RequestPolicyChanges)=="function","POLICY_OPERATION_UNAVAILABLE")
if r.cost==0 then assert(boolean(pCulture:PolicyChangeMade())==false,"POLICIES_ALREADY_CHANGED")
else assert(type(UI.RequestPlayerOperation)=="function" and PlayerOperations.UNLOCK_POLICIES~=nil,"UNLOCK_OPERATION_UNAVAILABLE") end
return r
end)
if not ok then print("ERR:POLICY_PLAN_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpPolicyPlan=r
if not r.noop then
 if r.cost>0 then r.unlockEntered=true;UI.RequestPlayerOperation(r.owner,PlayerOperations.UNLOCK_POLICIES,{{}});r.unlockReturned=true
 else r.paid=true;r.policyEntered=true;Players[r.owner]:GetCulture():RequestPolicyChanges(r.clear,r.add);r.policyReturned=true end
end
print("OK:POLICY_PLAN_REQUESTED|"..r.token)''', _FACTS)


_OBSERVE = _FACTS + '''
local function observe(r,token)
 assert(type(r)=="table" and r.token==token,"POLICY_RECEIPT_UNAVAILABLE")
 assert(sameScope(r),r.invalid==true and "POLICY_SCOPE_CHANGED" or r.invalid or "POLICY_SCOPE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local me=r.owner;local pCulture=Players[me]:GetCulture()
 if government(pCulture:GetCurrentGovernment())~=r.government or slotCount(pCulture:GetNumPolicySlots())~=r.count then r.invalid="POLICY_LAYOUT_CHANGED" end
 for slot=0,r.count-1 do if slotType(pCulture:GetSlotType(slot))~=r.types[slot] then r.invalid="POLICY_LAYOUT_CHANGED" end end
 assert(not r.invalid,r.invalid)
 if r.noop or r.policyEntered then
  assert(r.noop or r.policyReturned==true and r.paid==true,"POLICY_REQUEST_NOT_RETURNED")
  for slot=0,r.count-1 do assert(pCulture:GetSlotPolicy(slot)==r.final[slot],"POLICY_SLOT_UNCONFIRMED:"..slot) end
  return r.noop and "UNCHANGED" or "SET"
 end
 if not r.paid then
  assert(r.unlockEntered==true and r.unlockReturned==true,"UNLOCK_REQUEST_NOT_RETURNED")
  {PAYMENT}
  assert(policyCost==0 and policyCurrency==r.currency and policyBalance~=nil and math.abs(policyBalance-(r.balance-r.cost))<0.000001,"UNLOCK_PAYMENT_UNCONFIRMED")
  assert(boolean(pCulture:PolicyChangeMade())==false,"POLICY_UNLOCK_NOT_AVAILABLE");r.paid=true
 end
 assert(pCulture:GetCostToUnlockPolicies()==0 and boolean(pCulture:PolicyChangeMade())==false,"POLICY_SUBMISSION_NOT_AVAILABLE")
 for slot=0,r.count-1 do
  assert(pCulture:GetSlotPolicy(slot)==r.current[slot],"POLICY_BASELINE_CHANGED:"..slot);local index=r.final[slot]
  if index>=0 then
   local policy=GameInfo.Policies[index];assert(policy and boolean(pCulture:IsPolicyUnlocked(policy.Hash)) and not boolean(pCulture:IsPolicyObsolete(policy.Hash)),"POLICY_ELIGIBILITY_CHANGED")
   local origin=r.origins[index];local relocating=origin~=nil and origin~=slot and r.requested[origin]~=nil and r.final[origin]~=index
   assert(boolean(pCulture:CanSlotPolicy(index,slot)) or r.current[slot]==index or relocating,"POLICY_CANNOT_SLOT")
  end
 end
 assert(type(pCulture.RequestPolicyChanges)=="function","POLICY_OPERATION_UNAVAILABLE");return "READY"
end
'''.replace('{PAYMENT}', _LUA_POLICY_PAYMENT)


def build_policy_confirmation(token: str) -> str:
    return emit(f'''
local r=__civmcpPolicyPlan;local ok,status=pcall(observe,r,{j(token)})
if type(r)=="table" and r.token=={j(token)} then
 print("POLICY_PROGRESS|"..r.token.."|unlock_entered:"..tostring(r.unlockEntered==true).."|unlock_returned:"..tostring(r.unlockReturned==true).."|paid:"..tostring(r.paid==true).."|policy_entered:"..tostring(r.policyEntered==true).."|policy_returned:"..tostring(r.policyReturned==true))
end
if ok and status=="READY" then print("POLICY_READY|"..r.token) elseif ok then print("POLICY_CONFIRMED|"..r.token.."|"..status)
else print("POLICY_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def build_policy_continuation(token: str) -> str:
    return emit(f'''
local r=__civmcpPolicyPlan;local ok,status=pcall(observe,r,{j(token)})
if ok and status=="READY" then r.policyEntered=true;Players[r.owner]:GetCulture():RequestPolicyChanges(r.clear,r.add);r.policyReturned=true;print("OK:POLICY_CONTINUED|"..r.token)
else print("POLICY_OBSERVED|{token}|"..tostring(status)) end''', _OBSERVE)


def policy_plan_ready(lines: list[str], token: str) -> bool:
    return one_row(lines, 'POLICY_READY|') == ['POLICY_READY', token]


def parse_policy_confirmation(lines: list[str], token: str) -> str | None:
    row = one_row(lines, 'POLICY_CONFIRMED|', 3)
    if not row or row[1] != token:
        return None
    if row[2] == 'SET':
        return 'POLICIES_SET|Complete original policy plan confirmed.'
    if row[2] == 'UNCHANGED':
        return ResultText('POLICIES_UNCHANGED|Requested slots unchanged. No payment or submission. Card effects unverified.',
                          kind="action", status="confirmed", data={"submitted": False, "noop": True})
    return None
