import json
from civ_mcp.lua import diplomacy
from civ_mcp.results import ResultText
from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL
from civ_mcp.lua._witness import W_CORE

_PARTICIPANTS = W_CORE + '''
local function checkParticipants(r)
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 assert(Players[r.target] and Players[r.target]:IsAlive()==true,"INVALID_PLAYER")
 assert(Players[r.owner]:GetDiplomacy():HasMet(r.target)==true,"NOT_MET")
 if r.action~="MAKE_PEACE" and not r.action:find("^DECLARE_.+_WAR$") then
  assert(Players[r.target]:IsMajor()==true,"MAJOR_CIV_REQUIRED")
 end
 local civ=PlayerConfigurations[r.target]:GetCivilizationTypeName()
 assert(type(civ)=="string" and civ:match("^CIVILIZATION_[A-Z0-9_]+$"),"TARGET_UNKNOWN")
 if civ~=r.targetCiv then r.invalid=true end
 assert(sameScope(r) and __civmcpRelationship==r,"PARTICIPANTS_CHANGED")
end
'''

_ACTIONS = {
    'DECLARE_FRIENDSHIP', 'DIPLOMATIC_DELEGATION', 'RESIDENT_EMBASSY', 'DENOUNCE',
    *diplomacy.WAR_ACTIONS, 'MAKE_PEACE',
    *diplomacy.ALLIANCE_ACTIONS,
}

# Additional participants can enter via a defensive pact or their suzerain.
# Observe both endpoints. Do not infer an unobserved player's prior war status.
_WAR_CONTACTS = '''
local function warContacts(r)
 local d=Players[r.owner]:GetDiplomacy()
 local contacts,partial={},false
 for id=0,62 do
  if id~=r.owner and id~=r.target and Players[id] then
   local ok,state=pcall(function()
    local p=Players[id]
    local alive=p:IsAlive()
    if alive==false then return "inactive" end
    if alive~=true then return nil end
    local met=d:HasMet(id)
    if met==false then return "unmet" end
    if met~=true then return nil end
    local ours=d:IsAtWarWith(id)
    if type(ours)~="boolean" or p:GetDiplomacy():IsAtWarWith(r.owner)~=ours then return nil end
    if d:HasMet(id)~=true or p:IsAlive()~=true then return nil end
    return ours and "war" or "peace"
   end)
   if ok and state then contacts[id]=state else partial=true end
  end
 end
 return contacts,partial
end
'''

_WAR_RESULT = '''
if not r.noop then
 local after,partial=warContacts(r)
 local joined,met={},{}
 for id=0,62 do
  if after[id]=="war" then
   local before=r.warBefore and r.warBefore[id]
   if before=="peace" then joined[#joined+1]=id
   elseif before=="unmet" then met[#met+1]=id
   elseif before~="war" then partial=true end
  end
 end
 local ok,open=pcall(function()
  local sid=DiplomacyManager.FindOpenSessionID(r.owner,r.target)
  if sid==nil or sid==-1 then return "-" end
  if sid~=r.sid or DiplomacyManager.IsSessionIDOpen(sid)~=true then return "?" end
  local info=DiplomacyManager.GetSessionInfo(sid)
  if info and info.FromPlayer==r.owner and info.ToPlayer==r.target then return tostring(sid) end
  return "?"
 end)
 warDetails=table.concat({table.concat(joined,","),table.concat(met,","),
     (partial or r.warPartial) and "partial" or "observed",ok and open or "?"},"|")
end
'''

def supported(action: str) -> bool:
    return action in _ACTIONS


def build_request(target: int, action: str, token: str) -> str:
    body = (diplomacy._build_form_alliance(target, action.removeprefix('ALLIANCE_'))
            if action.startswith('ALLIANCE_') else diplomacy._build_propose_peace(target)
            if action == 'MAKE_PEACE' else diplomacy._build_send_diplo_action(target, action))
    watch_war = action in diplomacy.WAR_ACTIONS
    return _PARTICIPANTS + (_WAR_CONTACTS if watch_war else "") + LUA_GAME_TERMINAL + diplomacy._native_relationship_lua() + f'''
local token={json.dumps(token)}
if __civmcpRelationship and __civmcpRelationship.token==token then
 print("OK:RELATIONSHIP_REQUESTED|"..token);print("{SENTINEL}");return
end
local previous=__civmcpRelationship
if previous and previous.dispose then previous.dispose() end
local r={{token=token,target={target},action={json.dumps(action)},owner=Game.GetLocalPlayer(),steps={{}}}}
__civmcpRelationship=r
local function checkSession(sid)
 assert(integer(sid) and sid>=0 and DiplomacyManager.FindOpenSessionID(r.owner,r.target)==sid
  and DiplomacyManager.IsSessionIDOpen(sid)==true,"SESSION_CHANGED")
 local info=DiplomacyManager.GetSessionInfo(sid)
 assert(info and info.FromPlayer==r.owner and info.ToPlayer==r.target,"SESSION_PAIR_UNKNOWN")
end
local function _rel_step(name, fn)
 if r.sid then checkSession(r.sid) end
 if name=="request" then
  local diplo=Players[r.owner]:GetDiplomacy()
  {"r.warBefore,r.warPartial=warContacts(r)" if watch_war else ""}
  if r.action:find("^DECLARE_.+_WAR$") then
   assert(diplo:CanDeclareWarOn(r.target)==true,"CANNOT_DECLARE_WAR")
  end
  if r.action~="MAKE_PEACE" and not r.action:find("^ALLIANCE_") then
   assert(diplo:IsDiplomaticActionValid("DIPLOACTION_"..r.action,r.target,true)==true,"DIPLOMATIC_PERMISSION_CHANGED")
  end
  if r.cost~=nil then
   local present
   if r.action=="DIPLOMATIC_DELEGATION" then present=diplo:HasDelegationAt(r.target)
   else present=diplo:HasEmbassyAt(r.target) end
   assert(present==false and diplo:GetDiplomaticActionCost("DIPLOACTION_"..r.action)==r.cost
    and Players[r.owner]:GetTreasury():GetGoldBalance()==r.gold,"ACCESS_QUOTE_CHANGED")
  end
  if r.action=="MAKE_PEACE" or r.action:find("^DECLARE_.+_WAR$") then
   local atWar=r.action=="MAKE_PEACE"
   assert(diplo:IsAtWarWith(r.target)==atWar and Players[r.target]:GetDiplomacy():IsAtWarWith(r.owner)==atWar,"WAR_STATE_CHANGED")
  end
  -- The first session scan and the permission callbacks can themselves
  -- observe new diplomacy. Leave any intervening conversation untouched.
  assert(DiplomacyManager.HasQueuedSession(r.owner)==false,"DIPLOMACY_SESSION_QUEUED")
  for id=0,63 do
   if id~=r.owner and Players[id] then
    local sid=DiplomacyManager.FindOpenSessionID(r.owner,id)
    assert(sid==nil or sid==-1,"DIPLOMACY_SESSION_OPEN")
   end
  end
 end
 if not r.entered or name=="request" then
  assert(not gameTerminal(r.owner) and GameConfiguration.IsPaused()==false and Players[r.owner]:IsTurnActive()==true,"INACTIVE_TURN")
 end
 checkParticipants(r)
 assert(r.token==token and r.target=={target} and r.action=={json.dumps(action)},"REQUEST_CHANGED")
 assert(not r.steps[name],"RELATIONSHIP_STAGE_ALREADY_ENTERED")
 r.entered=true;r.steps[name]={{entered=true}}
 local result=fn()
 r.steps[name].returned=true
 assert(result~=false,"NATIVE_REFUSED_AFTER_ENTRY")
 return result
end
local function _rel_session(sid)
 checkSession(sid)
 r.sid=sid
end
local output={{}}
local function submit()
 local print=function(row) table.insert(output,row) end
 assert(r.owner~=r.target and Players[r.target] and Players[r.target]:IsAlive()==true,"INVALID_PLAYER")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 assert(Players[r.owner]:GetDiplomacy():HasMet(r.target)==true,"NOT_MET")
 wScope(r.owner,r)
 r.targetCiv=PlayerConfigurations[r.target]:GetCivilizationTypeName()
 checkParticipants(r)
 r.name=Locale.Lookup(PlayerConfigurations[r.target]:GetCivilizationShortDescription())
 if r.action=="DIPLOMATIC_DELEGATION" or r.action=="RESIDENT_EMBASSY" then
  local diplo=Players[r.owner]:GetDiplomacy()
  local present
  if r.action=="DIPLOMATIC_DELEGATION" then present=diplo:HasDelegationAt(r.target)
  else present=diplo:HasEmbassyAt(r.target) end
  assert(type(present)=="boolean","ACCESS_BASELINE_UNKNOWN")
  if present then r.noop=true;return end
  r.cost=diplo:GetDiplomaticActionCost("DIPLOACTION_"..r.action)
  r.gold=Players[r.owner]:GetTreasury():GetGoldBalance()
  assert(type(r.cost)=="number" and r.cost==r.cost and r.cost<math.huge and r.cost>=0 and type(r.gold)=="number" and r.gold==r.gold and r.gold<math.huge and r.gold>=r.cost,"ACCESS_COST_UNKNOWN_OR_UNAFFORDABLE")
 end
 if r.action=="DIPLOMATIC_DELEGATION" or r.action=="RESIDENT_EMBASSY" or r.action=="DECLARE_FRIENDSHIP" then
  local turn=Game.GetCurrentGameTurn()
  local seed=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
  local civ=PlayerConfigurations[r.owner]:GetCivilizationTypeName()
  local handler=function(from,to,k)
   if __civmcpRelationship~=r or Game.GetLocalPlayer()~=r.owner or Game.GetCurrentGameTurn()~=turn
    or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~=seed
    or PlayerConfigurations[r.owner]:GetCivilizationTypeName()~=civ then return end
   if not scopeIndex(r.sid) or from~=r.target or to~=r.owner or type(k)~="table"
    or k.FromPlayer~=from or k.SessionID~=r.sid then return end
   local ok,refused=pcall(function()
    local statement=r.action=="DECLARE_FRIENDSHIP" and "DECLARE_FRIEND" or r.action
    return DiplomacyManager.GetKeyName(k.StatementType)==statement
     and DiplomacyManager.GetKeyName(k.StatementSubType)=="AI_REFUSE_DEAL"
     and DiplomacyManager.GetKeyName(k.ResponseType)=="NEGATIVE"
   end)
   if ok and refused then r.refused=true end
  end
  pcall(function()
   Events.DiplomacyStatement.Add(handler)
   r.dispose=function() Events.DiplomacyStatement.Remove(handler) end
  end)
 end
 if r.action=="DECLARE_FRIENDSHIP" then
  local ourState=nativeRelationship(r.owner,r.target)
  local theirState=nativeRelationship(r.target,r.owner)
  local ours=matchesRelationship(ourState,"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND)
  local theirs=matchesRelationship(theirState,"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND)
  assert(ours~=nil and theirs~=nil,"RELATIONSHIP_UNKNOWN")
  r.ourStateType=ourState.StateType;r.ourStateHash=ourState.Hash
  r.theirStateType=theirState.StateType;r.theirStateHash=theirState.Hash
  if ours and theirs then r.noop=true;return end
 end
 if r.action=="MAKE_PEACE" or r.action:find("^DECLARE_.+_WAR$") then
  local ours=Players[r.owner]:GetDiplomacy():IsAtWarWith(r.target)
  local theirs=Players[r.target]:GetDiplomacy():IsAtWarWith(r.owner)
  assert(type(ours)=="boolean" and type(theirs)=="boolean" and ours==theirs,"WAR_STATE_UNKNOWN")
  if ours==(r.action~="MAKE_PEACE") then r.noop=true;return end
 end
 if r.action:find("^ALLIANCE_") then
  local ours=matchesRelationship(nativeRelationship(r.owner,r.target),"DIPLO_STATE_ALLIED",DiplomaticStates.ALLIED)
  local theirs=matchesRelationship(nativeRelationship(r.target,r.owner),"DIPLO_STATE_ALLIED",DiplomaticStates.ALLIED)
  if ours and theirs then
   local index=Players[r.owner]:GetDiplomacy():GetAllianceType(r.target)
   local row=integer(index) and GameInfo.Alliances[index]
   if row and row.AllianceType==r.action then r.noop=true;return end
  end
 end
 if r.action=="DENOUNCE" then
  r.denounceTurn=Players[r.owner]:GetDiplomacy():GetDenounceTurn(r.target)
  assert(integer(r.denounceTurn),"DENOUNCE_BASELINE_UNKNOWN")
  if r.denounceTurn==r.turn and matchesRelationship(nativeRelationship(r.owner,r.target),"DIPLO_STATE_DENOUNCED",DiplomaticStates.DENOUNCED)==true then r.noop=true;return end
 end
 {body}
end
local ok,err=pcall(submit)
if not ok then
 if r.entered then error(err) end
 print("ERR:RELATIONSHIP_REFUSED|"..tostring(err));print("{SENTINEL}");return
end
for _,row in ipairs(output) do
 if row:find("^ERR:") and not r.entered then
  print("ERR:RELATIONSHIP_REFUSED|"..row:sub(5));print("{SENTINEL}");return
 end
end
r.returned=true
print("OK:RELATIONSHIP_REQUESTED|"..token)
print("{SENTINEL}")
'''


def build_confirmation(target: int, action: str, token: str, scope) -> str:
    if action == 'DECLARE_FRIENDSHIP':
        query = diplomacy.build_check_friendship_state(target, scope.owner)
        expected = f'FRIENDSHIP|{scope.owner}|{target}|DECLARED_FRIEND'
        label = '"Friendship established with "..r.name'
    elif action.startswith('ALLIANCE_'):
        kind=action.removeprefix('ALLIANCE_')
        query=diplomacy.build_check_alliance_state(target, scope.owner, kind)
        expected=f'ALLIANCE|{scope.owner}|{target}|{action}'
        label=json.dumps(kind+' alliance formed with ')+'..r.name'
    elif action in {'DIPLOMATIC_DELEGATION','RESIDENT_EMBASSY'}:
        name='Delegation' if action=='DIPLOMATIC_DELEGATION' else 'Embassy'
        query=diplomacy.build_check_diplomatic_access(target, scope.owner, action, scope.seed, scope.civilization)
        expected=f'{action}|{scope.owner}|{target}|PRESENT'
        label=f'(r.noop and "{name} already established with "..r.name or r.name.." accepted your {name.lower()}")'
    else:
        expected='RELATIONSHIP_EFFECT'
        if action=='DENOUNCE':
            query=diplomacy._native_relationship_lua()+'''
local value=Players[r.owner]:GetDiplomacy():GetDenounceTurn(r.target)
local state=nativeRelationship(r.owner,r.target)
if value==r.turn and (r.noop or value~=r.denounceTurn) and matchesRelationship(state,"DIPLO_STATE_DENOUNCED",DiplomaticStates.DENOUNCED)==true then print("RELATIONSHIP_EFFECT") end
'''
            label='"Denounced "..r.name'
        else:
            at_war='false' if action=='MAKE_PEACE' else 'true'
            query=f'''
if Players[r.owner]:GetDiplomacy():IsAtWarWith(r.target)=={at_war}
 and Players[r.target]:GetDiplomacy():IsAtWarWith(r.owner)=={at_war} then print("RELATIONSHIP_EFFECT") end
'''
            label='"Peace established with "..r.name' if action=='MAKE_PEACE' else '"War declared on "..r.name'
    watch_war = action in diplomacy.WAR_ACTIONS
    return _PARTICIPANTS + (_WAR_CONTACTS if watch_war else "") + f'''
local r=__civmcpRelationship
local warDetails
local ok,result=pcall(function()
 assert(r and r.token=={json.dumps(token)} and r.owner=={scope.owner} and r.target=={target} and r.action=={json.dumps(action)},"RECEIPT_MISMATCH")
 assert(r.returned==true and (r.refused==nil or r.refused==true),"REQUEST_NOT_RETURNED")
 if r.noop==true then
  assert(r.entered==nil and r.sid==nil and next(r.steps)==nil and not r.refused,"CONFLICTING_NOOP")
 else
  assert(r.noop==nil and r.entered==true and scopeIndex(r.sid),"REQUEST_NOT_RETURNED")
  local function requireStep(name)
   local step=r.steps[name]
   assert(step and step.entered==true and step.returned==true,"INCOMPLETE_STAGE_"..name)
  end
  requireStep("request")
  if r.action=="MAKE_PEACE" or r.action:find("^ALLIANCE_") then
   requireStep("clear_deal");requireStep("proposed")
   if r.action~="MAKE_PEACE" then
    requireStep("add_item");requireStep("subtype");requireStep("alliance_type")
    if r.steps.accepted then requireStep("accepted") end
   end
  else
   requireStep("response1");requireStep("response2")
  end
  if not r.action:find("^DECLARE_.+_WAR$") then requireStep("close") end
 end
 checkParticipants(r)
 if r.refused then
  assert(r.steps.close and r.steps.close.returned and DiplomacyManager.IsSessionIDOpen(r.sid)==false,"REFUSAL_SESSION_UNCONFIRMED")
  if r.action=="DECLARE_FRIENDSHIP" then
   {diplomacy._native_relationship_lua()}
   local ours=nativeRelationship(r.owner,r.target)
   local theirs=nativeRelationship(r.target,r.owner)
   assert(ours and theirs and ours.StateType==r.ourStateType and ours.Hash==r.ourStateHash
    and theirs.StateType==r.theirStateType and theirs.Hash==r.theirStateHash,"REFUSAL_RELATIONSHIP_CHANGED")
   assert(matchesRelationship(ours,"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND)==false
    and matchesRelationship(theirs,"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND)==false,"REFUSAL_EFFECT_UNCONFIRMED")
   checkParticipants(r);if r.dispose then r.dispose();r.dispose=nil end
   return r.name.." refused your friendship"
  end
  assert(r.cost~=nil,"REFUSAL_ACTION_UNKNOWN")
  local diplo=Players[r.owner]:GetDiplomacy()
  local present
  if r.action=="DIPLOMATIC_DELEGATION" then present=diplo:HasDelegationAt(r.target)
  else present=diplo:HasEmbassyAt(r.target) end
  assert(present==false and Players[r.owner]:GetTreasury():GetGoldBalance()==r.gold,"REFUSAL_EFFECT_UNCONFIRMED")
  checkParticipants(r);if r.dispose then r.dispose();r.dispose=nil end
  return r.name.." refused your "..(r.action=="DIPLOMATIC_DELEGATION" and "delegation" or "embassy")
 end
 {_WAR_RESULT if watch_war else ""}
 local matched=false
 local function read()
  local print=function(row) if row=={json.dumps(expected)} then matched=true end end
  {query}
 end
 read()
 if r.cost~=nil then
  assert(Players[r.owner]:GetTreasury():GetGoldBalance()==r.gold-r.cost,"ACCESS_SPEND_UNCONFIRMED")
 end
 assert(matched,"RELATIONSHIP_UNCONFIRMED")
 checkParticipants(r);if r.dispose then r.dispose();r.dispose=nil end
 if r.noop and not r.entered then
  if r.action:find("^DECLARE_.+_WAR$") then
   return "No new request submitted. Already at war with "..r.name..". Original declaration type not verified."
  end
  return "No new request submitted. Existing relationship with "..r.name.." already satisfies "..r.action
 end
 return {label}
end)
if ok and warDetails then print("WAR_CONFIRMED|{token}|"..result.."|"..warDetails)
elseif ok then print((r.refused and "RELATIONSHIP_REJECTED|" or r.noop and not r.entered and "RELATIONSHIP_UNCHANGED|" or "RELATIONSHIP_CONFIRMED|").."{token}|"..result)
else print("RELATIONSHIP_OBSERVED|{token}|"..tostring(result)) end
print("{SENTINEL}")
'''


def parse_confirmation(rows: list[str], token: str, action: str, owner: int, target: int) -> str | None:
    evidence = [row for row in rows if row != SENTINEL and not row.startswith("ACTION_IDENTITY|")]
    if len(evidence) != 1:
        return None
    parts = evidence[0].split("|")
    if action in diplomacy.WAR_ACTIONS and parts[0] != "RELATIONSHIP_UNCHANGED":
        if len(parts) != 7 or parts[:2] != ["WAR_CONFIRMED", token] or not parts[2].strip():
            return None
        _, _, message, joined, new, coverage, sid = parts
        ids = set()
        data = dict(relationship_result="war_declared", submitted=True, war_observation=coverage)
        if coverage not in ("partial", "observed"):
            return None
        for field, raw, label in (("additional_war_opponents", joined, "Additional opponents previously at peace"),
                                  ("newly_met_war_opponents", new, "New contacts already at war with us")):
            values = []
            for item in raw.split(",") if raw else ():
                if not item.isascii() or not item.isdecimal() or len(item) > 2:
                    return None
                pid = int(item)
                if pid > 62 or pid in (owner, target) or pid in ids or str(pid) != item:
                    return None
                ids.add(pid)
                values.append(pid)
            data[field] = values
            if values:
                message += f". {label} (player IDs): {raw}"
        if coverage == "partial":
            message += ". Other war participants incompletely observed"
        if sid != "-":
            if sid != "?":
                if not sid.isascii() or not sid.isdecimal() or len(sid) > 10 or int(sid) > 0xFFFFFFFF:
                    return None
                data["open_session_id"] = int(sid)
            message += ". Check diplomacy pending for remaining dialogue"
            data["next_command"] = "diplomacy pending"
        return ResultText("ACCEPTED|" + message, kind="action", status="confirmed", data=data)
    if len(parts) != 3 or parts[1] != token or not parts[2].strip():
        return None
    tag, _, message = parts
    if tag not in ("RELATIONSHIP_CONFIRMED", "RELATIONSHIP_REJECTED", "RELATIONSHIP_UNCHANGED"):
        return None
    outcome = "REJECTED" if tag == "RELATIONSHIP_REJECTED" else "ACCEPTED"
    effect = {"RELATIONSHIP_CONFIRMED": "accepted", "RELATIONSHIP_REJECTED": "rejected",
              "RELATIONSHIP_UNCHANGED": "unchanged"}[tag]
    data = {"relationship_result": effect, "submitted": effect != "unchanged"}
    if effect == "unchanged":
        data["noop"] = True
    return ResultText(outcome + "|" + message, kind="action", status="confirmed", data=data)
