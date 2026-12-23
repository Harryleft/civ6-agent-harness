from __future__ import annotations

import json
import re

from civ_mcp.lua._helpers import SENTINEL, _bail, _bail_lua
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, decode_versioned_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_CITY_CENTER, LUA_CIV_IDS, LUA_DENSE_LEN, LUA_INT, LUA_READ_SAFE, end_lua
from civ_mcp.lua.installments import LUA_INSTALLMENTS, installments
from civ_mcp.lua.models import (AgendaInfo, CivInfo, DealItem, DealOptions, DiplomacyContext,
                                DiplomacyModifier, DiplomacySession, PendingDeal, TestTradeItem,
                                TestTradeResult, TradeableCity, VisibleCity)
from civ_mcp.lua.trade import mutual_borders_query

_LUA_READ = LUA_JSON + "local rows,emit=rowSink()\n"
WAR_ACTIONS = (
    "DECLARE_SURPRISE_WAR", "DECLARE_FORMAL_WAR", "DECLARE_HOLY_WAR", "DECLARE_LIBERATION_WAR",
    "DECLARE_RECONQUEST_WAR", "DECLARE_PROTECTORATE_WAR", "DECLARE_COLONIAL_WAR", "DECLARE_TERRITORIAL_WAR",
)
_LUA_WAR_ACTIONS = "local warActions={" + ",".join(map(json.dumps, WAR_ACTIONS)) + "}\n"
ALLIANCE_ACTIONS = ("ALLIANCE_RESEARCH", "ALLIANCE_CULTURAL", "ALLIANCE_ECONOMIC",
                    "ALLIANCE_MILITARY", "ALLIANCE_RELIGIOUS")
_LUA_ALLIANCE_ELIGIBILITY = '''
local function nativeAllianceEligibility(diplo,target,key)
 local ok,valid,reason=pcall(function()
  local a=GameInfo.Alliances and GameInfo.Alliances[key]
  if not a or a.AllianceType~=key or not integer(a.Index) or a.Index<0 then return nil,"UNKNOWN_ALLIANCE_TYPE" end
  local at="DIPLOACTION_"..key; local act=GameInfo.DiplomaticActions and GameInfo.DiplomaticActions[at]; local b=GameInfo.DiplomaticActions_XP1 and GameInfo.DiplomaticActions_XP1[at]
  if not act or act.DiplomaticActionType~=at or not integer(act.Hash) or not b or b.DiplomaticActionType~=at or b.AllianceType~=key then return nil,"ALLIANCE_ACTION_UNAVAILABLE" end
  local el=diplo:IsDiplomaticActionValid(at,target,true); if type(el)~="boolean" then return nil,"ALLIANCE_ELIGIBILITY_UNKNOWN" end
  return el,el and "" or "ALLIANCE_NOT_ELIGIBLE"
 end); if not ok then return nil,"ALLIANCE_ELIGIBILITY_UNKNOWN" end; return valid,reason
end
local function currentAlliance(diplo,target,rel)
 if not rel or rel.StateType~="DIPLO_STATE_ALLIED" then return nil end
 local ok,kind=pcall(function()
  local index=diplo:GetAllianceType(target)
  local row=integer(index) and GameInfo.Alliances[index]
  if row and row.Index==index then return row.AllianceType:match("^ALLIANCE_(.+)$") end
 end)
 if ok then return kind end
end
local function eligibleAlliances(diplo,owner,target)
 local ok,eligible=pcall(function()
  local valid={}
  if diplo:IsAtWarWith(target)~=false or matchesRelationship(nativeRelationship(target,owner),"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates and DiplomaticStates.DECLARED_FRIEND)~=true then return valid end
  for _,key in ipairs({''' + ",".join(map(json.dumps, ALLIANCE_ACTIONS)) + '''}) do
   if nativeAllianceEligibility(diplo,target,key)==true then valid[#valid+1]=key end
  end
  return valid
 end); return ok and eligible or {}
end
'''


def _native_relationship_lua() -> str:
    return LUA_INT + (
        'local function nativeRelationship(player,other) local ok,row=pcall(function() '
        'local idx=Players[player]:GetDiplomaticAI():GetDiplomaticStateIndex(other); if not integer(idx) then return nil end; '
        'local r=GameInfo.DiplomaticStates[idx]; if not r or type(r.StateType)~="string" or not integer(r.Hash) then return nil end; return r end); '
        'return ok and row or nil end\n'
        'local function matchesRelationship(row,st,sh) if not row or not integer(sh) then return nil end; '
        'if row.StateType==st and row.Hash==sh then return true end; if row.StateType==st or row.Hash==sh then return nil end; return false end\n'
    )


def build_diplomacy_query() -> str:
    return end_lua(_native_relationship_lua() + _LUA_ALLIANCE_ELIGIBILITY + LUA_READ_SAFE + LUA_CIV_IDS + LUA_CITY_CENTER + _LUA_READ + _LUA_WAR_ACTIONS + mutual_borders_query() + """
local me=Game.GetLocalPlayer(); local pDiplo=Players[me]:GetDiplomacy(); local pVis=PlayersVisibility[me]
local contacts={}
local checkActions={"DIPLOACTION_DIPLOMATIC_DELEGATION","DIPLOACTION_DECLARE_FRIENDSHIP","DIPLOACTION_DENOUNCE","DIPLOACTION_RESIDENT_EMBASSY","DIPLOACTION_OPEN_BORDERS"}
for i=0,62 do
 if i~=me and Players[i] and Players[i]:IsAlive()==true and Players[i]:IsMajor()==true then
  if pDiplo:HasMet(i)==true then
   contacts[i]=true
   local cfg=PlayerConfigurations[i]; local civName=Locale.Lookup(cfg:GetCivilizationShortDescription()); local leaderName=Locale.Lookup(cfg:GetLeaderName())
   local civType,leaderType=_civIds(cfg); emit("IDENTITY",i,civType,leaderType)
   local ai=Players[i]:GetDiplomaticAI(); local rel=nativeRelationship(i,me); local vis=pDiplo:GetVisibilityOn(i)
   emit("CIV",i,civName,leaderName,true,pDiplo:IsAtWarWith(i),rel and rel.StateType:match("^DIPLO_STATE_(.+)$") or "UNKNOWN",pDiplo:GetGrievancesAgainst(i),vis,
    pDiplo:HasDelegationAt(i),pDiplo:HasEmbassyAt(i),Players[i]:GetDiplomacy():HasDelegationAt(me),Players[i]:GetDiplomacy():HasEmbassyAt(me))
   local m1,m2=observed(function() return Players[i]:GetStats():GetMilitaryStrength() end),observed(function() return Players[me]:GetStats():GetMilitaryStrength() end)
   if m1 and m2 then emit("MILITARY",i,m1,m2) end
   local nCities=0
   for _,ec in Players[i]:GetCities():Members() do
    nCities=nCities+1; local ecx,ecy=ec:GetX(),ec:GetY()
    if pVis:IsRevealed(ecx,ecy)==true then
     local ecCult=ec:GetCulturalIdentity(); local ecLoy,ecLoyPT=(ecCult and ecCult:GetLoyalty() or 100),(ecCult and ecCult:GetLoyaltyPerTurn() or 0)
     local ecWalls,ecDef=0,0
     pcall(function() local d=_cityCenter(ec); if d then ecWalls=d:GetMaxDamage(DefenseTypes.DISTRICT_OUTER) or 0; ecDef=ec:GetStrengthValue() or 0 end end)
     emit("ECITY",i,Locale.Lookup(ec:GetName()):gsub("|","/"),ecx,ecy,ec:GetPopulation(),ecLoy,ecLoyPT,ecWalls,ecDef)
    end
   end
   emit("CIVCITIES",i,nCities)
   local mods=ai:GetDiplomaticModifiers(me); if mods then for _,m in ipairs(mods) do emit("MOD",i,m.Score,tostring(m.Text):gsub("|","/")) end end
   local alliance=currentAlliance(pDiplo,i,rel); if alliance then emit("ALLIANCE",i,alliance,observed(function() return pDiplo:GetAllianceLevel(i) end) or 0) end
   local avail={}
   for _,an in ipairs(checkActions) do
    if observed(function() return pDiplo:IsDiplomaticActionValid(an,i,false) end)==true and
       (an~="DIPLOACTION_OPEN_BORDERS" or (pDiplo:IsAtWarWith(i)==false and observed(function() return mutualBorders(me,i) end)==true)) then
     avail[#avail+1]=an:gsub("DIPLOACTION_","")
    end
   end
   for _,key in ipairs(eligibleAlliances(pDiplo,me,i)) do avail[#avail+1]=key end
   if pDiplo:IsAtWarWith(i)==false and observed(function() return pDiplo:CanDeclareWarOn(i) end)==true then
    for _,action in ipairs(warActions) do
     if observed(function() return pDiplo:IsDiplomaticActionValid("DIPLOACTION_"..action,i,true) end)==true then
      avail[#avail+1]=action
     end
    end
   end
   if #avail>0 then emit("ACTIONS",i,A(avail)) end
   local agendas=observed(function() return Players[i]:GetAgendaTypes() end)
   if agendas then
    local hist={}; for ha in GameInfo.HistoricalAgendas() do if ha.LeaderType==leaderType then local a=GameInfo.Agendas[ha.AgendaType]; if a then hist[a.Index]=true end end end
    for _,agIdx in ipairs(agendas) do local a=GameInfo.Agendas[agIdx]; if a then
     if hist[agIdx] then emit("AGENDA",i,"HISTORICAL",Locale.Lookup(a.Name),Locale.Lookup(a.Description))
     elseif vis>=3 then emit("AGENDA",i,"HIDDEN",Locale.Lookup(a.Name),Locale.Lookup(a.Description))
     else emit("AGENDA",i,"HIDDEN","???","Requires Secret diplomatic visibility (spy or alliance)") end
    end end
   end
   if observed(function() return Players[i]:GetDiplomacy():HasDefensivePact(me) end)==true then emit("PACT",i,"DEFENSIVE") end
  else emit("CIV",i,"Unmet Civilization","Unknown Leader",false,pDiplo:IsAtWarWith(i),"UNKNOWN",0,0,false,false,false,false) end
 end
end
for i=0,62 do if contacts[i] then
 for j=i+1,62 do if contacts[j]
  and observed(function() return Players[i]:GetDiplomacy():HasDefensivePact(j) end)==true then emit("PACT",i,j,"DEFENSIVE") end end
end end
print("DIPLOMACY_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))""")


_LUA_DIPLOMACY_CONTEXT = """
local me=Game.GetLocalPlayer()
local function readDiplomacyContext()
 local c={status="UNKNOWN",reason="SESSION_READ_FAILED",sessions={}}; local seen,cands={},{}
 local okScan=pcall(function() for i=0,62 do if i~=me and Players[i] then local sid=DiplomacyManager.FindOpenSessionID(me,i)
  if sid~=nil then if type(sid)~="number" then error("invalid session id") end
   if sid>=0 then if not seen[sid] then seen[sid]={sid=sid,players={}}; cands[#cands+1]=seen[sid] end; seen[sid].players[i]=true end
  end
 end end end)
 if not okScan then return c end
 if #cands==0 then c.status="NONE"; c.reason="NO_OPEN_SESSION"; return c end
 local badPair=false
 for _,cand in ipairs(cands) do
  local ok,other,inc=pcall(function()
   local info=DiplomacyManager.GetSessionInfo(cand.sid); local f,t=info.FromPlayer,info.ToPlayer
   if type(f)~="number" or type(t)~="number" then return nil end
   local o=f==me and t or (t==me and f or nil); if o==me or not cand.players[o] then return nil end; return o,f==o and t==me
  end)
  if ok and other~=nil then c.sessions[#c.sessions+1]={sid=cand.sid,other=other,incoming=inc} else badPair=true end
 end
 if #cands~=1 then
  local ok,sel=pcall(function() if ContextPtr:GetID()~="DiplomacyActionView" then return nil end; return GetSelectedPlayerID() end); local act=nil
  if ok and type(sel)=="number" and not badPair then for _,it in ipairs(c.sessions) do if it.other==sel then if act then c.reason="MULTIPLE_SESSIONS"; return c end; act=it end end end
  if not act then c.reason="MULTIPLE_SESSIONS"; return c end; c.sessions={act}
 end
 if badPair then c.reason="SESSION_PARTICIPANTS_UNKNOWN"; return c end
 local sess=c.sessions[1]; c.other=sess.other
 local function vis(path)
  local ok,hid=pcall(function() local ctrl=ContextPtr:LookUpControl(path); if not ctrl then return nil end; return ctrl:IsHidden() end)
  if not ok or type(hid)~="boolean" then return nil end; return not hid
 end
 local dV,aV,cV=vis("/InGame/DiplomacyDealView"),vis("/InGame/DiplomacyActionView"),vis("/InGame/DiplomacyActionView/ConversationContainer")
 if dV==nil or aV==nil or cV==nil then c.reason="VIEW_UNAVAILABLE"; return c end
 if dV then
  if aV and cV then c.reason="CONFLICTING_VIEWS"; return c end
  if not sess.incoming then c.reason="OUTGOING_SESSION"; return c end
  local ok,deal=pcall(function()
   local d=DealManager.GetWorkingDeal(DealDirection.INCOMING,me,c.other); if not d or d:IsValid()~=true then return nil end
   local cnt=d:GetItemCount(); if type(cnt)~="number" or cnt<=0 then return nil end; return d
  end)
  if not ok or not deal then c.reason="INCOMING_UNAVAILABLE"; return c end
  c.status="INCOMING"; c.reason="CURRENT_INCOMING_VIEW"; c.deal=deal
 elseif aV and cV then c.status="DIALOGUE"; c.reason="CURRENT_DIALOGUE_VIEW"
 else c.reason="NO_CURRENT_VIEW" end; return c
end
local context=readDiplomacyContext()
"""


def build_diplomacy_session_query() -> str:
    return end_lua(_LUA_DIPLOMACY_CONTEXT + _LUA_READ + r"""
local function text(path)
 local ok,v=pcall(function() local c=ContextPtr:LookUpControl(path); if not c or c:IsHidden() then return "" end; return c:GetText() end)
 return ok and type(v)=="string" and v:gsub("[|\r\n]"," ") or ""
end
local function agreementName(item,st,vt)
 local k=DealAgreementTypes or {}
 if k.OPEN_BORDERS~=nil and st==k.OPEN_BORDERS then return "Open Borders" end
 if (k.JOINT_WAR~=nil and st==k.JOINT_WAR) or (k.THIRD_PARTY_WAR~=nil and st==k.THIRD_PARTY_WAR) then
  local label=st==k.JOINT_WAR and "Joint War" or "Third-party War"
  if type(vt)~="number" or vt~=math.floor(vt) or vt<0 or vt>63 then return label.." (target unknown)" end
  local id="player "..vt
  local ok,name=pcall(function()
   if vt==me or Players[me]:GetDiplomacy():HasMet(vt)==true then return Locale.Lookup(PlayerConfigurations[vt]:GetCivilizationShortDescription()) end
  end)
  return label.." against "..(ok and type(name)=="string" and name~="" and (name.." ["..id.."]") or id)
 end
 if k.ALLIANCE~=nil and st==k.ALLIANCE then return (({"Research","Cultural","Economic","Military","Religious"})[vt+1] or "Unknown").." Alliance" end
 local function loc(fn) local ok,key=pcall(fn); if not ok or type(key)~="string" or key=="" then return nil end; local okL,lb=pcall(Locale.Lookup,key); if okL and type(lb)=="string" and lb~="" then return lb end end
 return loc(function() return item:GetSubTypeNameID() end) or loc(function() return GameInfo.DiplomaticActions[st].Name end) or ("Unknown Agreement (subtype:"..tostring(st)..", value:"..tostring(vt)..")")
end
local dialogue,reason,buttons="","",{}
if context.status=="DIALOGUE" then
 dialogue,reason=text("/InGame/DiplomacyActionView/LeaderResponseText"),text("/InGame/DiplomacyActionView/LeaderReasonText")
 for _,p in ipairs({"/InGame/DiplomacyActionView/SelectionStack/Selection1Button/SelectionText","/InGame/DiplomacyActionView/SelectionStack/Selection2Button/SelectionText"}) do
  local ok,v=pcall(function() local c=ContextPtr:LookUpControl(p); return c and not c:GetParent():IsHidden() end)
  if ok and v then local val=text(p); if val~="" then buttons[#buttons+1]=val end end
 end
 local ok,gb=pcall(function() local c=ContextPtr:LookUpControl("/InGame/DiplomacyActionView/GoodbyeButton"); return c and not c:IsHidden() end)
 if ok and gb then buttons[#buttons+1]="GOODBYE" end
elseif context.status=="INCOMING" then dialogue=text("/InGame/DiplomacyDealView/LeaderResponseText") end
emit("CONTEXT",context.status,context.reason)
for _,s in ipairs(context.sessions) do
 local cfg=PlayerConfigurations[s.other]
 local cn,ln=Locale.Lookup(cfg:GetCivilizationShortDescription()):gsub("[|\r\n]"," "),Locale.Lookup(cfg:GetLeaderName()):gsub("[|\r\n]"," ")
 emit("SESSION",s.sid,s.other,cn,ln,dialogue,reason,table.concat(buttons,";"),Players[me]:GetDiplomacy():IsAtWarWith(s.other))
 if context.status=="INCOMING" then
  emit("DEAL",s.other,cn,ln)
  for it in context.deal:Items() do
   local owner=it:GetFromPlayerID(); local ft=owner==me and "US" or (owner==s.other and "THEM" or "UNKNOWN")
   local iT,sT,amt,dur,vT=it:GetType(),it:GetSubType(),it:GetAmount(),it:GetDuration(),it:GetValueType() or -1
   local tn,nm="UNKNOWN","Unrecognized item"
   if iT==DealItemTypes.GOLD then tn,nm="GOLD",(dur>0 and "Gold per turn" or "Gold (lump sum)")
   elseif iT==DealItemTypes.RESOURCES then tn="RESOURCE"; local r=GameInfo.Resources[vT]; nm=r and Locale.Lookup(r.Name) or ("Resource#"..tostring(vT))
   elseif iT==DealItemTypes.AGREEMENTS then tn,nm="AGREEMENT",agreementName(it,sT,vT)
   elseif iT==DealItemTypes.FAVOR then tn,nm="FAVOR","Diplomatic Favor"
   elseif iT==DealItemTypes.CITIES then tn,nm="CITY","City (id="..vT..")"
   elseif iT==DealItemTypes.GREATWORK then tn,nm="GREAT_WORK","Great Work (id="..vT..")"
   elseif DealItemTypes.CAPTIVE and iT==DealItemTypes.CAPTIVE then tn,nm="CAPTIVE","Captive (value="..vT..", subtype="..sT..")" end
   emit("ITEM",s.other,ft,tn,nm:gsub("[|\r\n]"," "),amt,dur)
  end
 end
end
emit("CONTEXT_COMPLETE"); print("CONTEXT_COMPLETE"); print("DIPLOMACY_SESSION_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))""")


def _relationship_availability() -> str:
    return f"""
for player=0,63 do
 if player~=me and Players[player] then
  local sid=DiplomacyManager.FindOpenSessionID(me,player)
  if sid~=nil and (not integer(sid) or sid < -1) then {_bail("ERR:DIPLOMACY_SESSION_UNKNOWN|Cannot verify open sessions; run diplomacy pending")} end
  if sid and sid>=0 then {_bail("ERR:DIPLOMACY_SESSION_OPEN|Existing session preserved; run diplomacy pending before starting another request")} end
 end
end
local queued=DiplomacyManager.HasQueuedSession(me)
if type(queued)~="boolean" then {_bail("ERR:DIPLOMACY_SESSION_UNKNOWN|Cannot verify queued sessions; run diplomacy pending")} end
if queued then {_bail("ERR:DIPLOMACY_SESSION_QUEUED|Queued session preserved; run diplomacy pending before starting another request")} end
"""


def _build_send_diplo_action(other_player_id: int, action_name: str) -> str:
    is_war = action_name in WAR_ACTIONS
    session_str = "DECLARE_FRIEND" if action_name == "DECLARE_FRIENDSHIP" else action_name
    access_precheck = ""
    if action_name in {"DIPLOMATIC_DELEGATION", "RESIDENT_EMBASSY"}:
        method = "HasDelegationAt" if action_name == "DIPLOMATIC_DELEGATION" else "HasEmbassyAt"
        access_precheck = f"""
local idOk,seed,civ=pcall(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),PlayerConfigurations[me]:GetCivilizationTypeName() end)
if not idOk or type(seed)~="number" or seed~=seed or math.abs(seed)==math.huge or seed~=math.floor(seed) or type(civ)~="string" or not civ:match("^CIVILIZATION_[%w_]+$") then {_bail("ERR:IDENTITY_UNKNOWN|Cannot scope diplomatic access request to this game")} end
local accessScope=action.."_SCOPE|"..me.."|"..target.."|"..string.format("%.0f",seed).."|"..civ
if pDiplo:{method}(target)~=false then {_bail("ERR:ACCESS_CHANGED|Access changed before submission")} end"""
    if is_war:
        validation = f"""if pDiplo:IsAtWarWith(target) then {_bail("ERR:ALREADY_AT_WAR|Already at war with this player")} end
local ok,canWar=pcall(function()
 return pDiplo:CanDeclareWarOn(target)==true and pDiplo:IsDiplomaticActionValid("DIPLOACTION_"..action,target,true)
end)
if not ok or canWar~=true then {_bail("ERR:CANNOT_DECLARE_WAR|Specific declaration unavailable or unverified for this target.")} end"""
    else:
        validation = f"""{access_precheck}
local valid,results=pDiplo:IsDiplomaticActionValid("DIPLOACTION_"..action,target,true)
if valid~=true then
 local reasons="unknown"
 if results and results.FailureReasons then
  local parts={{}}
  for _,r in ipairs(results.FailureReasons) do local s=tostring(r or "")
   if s:find("OBSOLETE_CIVIC") or s:find("ObsoleteCivic") then parts[#parts+1]="obsolete (Diplomatic Service civic researched — use embassy instead)"
   else local loc=Locale.Lookup(s); parts[#parts+1]=(loc and loc~="") and loc or s end
  end; if #parts>0 then reasons=table.concat(parts,"; ") end
 end
 if reasons=="unknown" and action=="DIPLOMATIC_DELEGATION" then local dc=GameInfo.Civics["CIVIC_DIPLOMATIC_SERVICE"]
  if dc then local hc=false; pcall(function() hc=Players[me]:GetCulture():HasCivic(dc.Index) end); if hc then reasons="obsolete (Diplomatic Service civic researched — use embassy instead)" end end
 end; {_bail_lua('"ERR:INVALID|"..reasons')}
end"""
    close_s = "" if is_war else ' _rel_step("close",function() return DiplomacyManager.CloseSession(sid) end)'
    return end_lua(f"""
local me=Game.GetLocalPlayer(); local pDiplo=Players[me]:GetDiplomacy(); local target={other_player_id}; local action="{action_name}"
if pDiplo:HasMet(target)~=true then {_bail("ERR:NOT_MET|No verified contact with this civilization")} end
{validation}
{_relationship_availability()}
_rel_step("request",function() return DiplomacyManager.RequestSession(me,target,"{session_str}") end)
local sid=DiplomacyManager.FindOpenSessionID(me,target)
if sid and sid>=0 then
 _rel_session(sid); _rel_step("response1",function() return DiplomacyManager.AddResponse(sid,me,"POSITIVE") end); _rel_step("response2",function() return DiplomacyManager.AddResponse(sid,me,"POSITIVE") end)
{close_s}
end
local name=Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
if action:find("_WAR") then
 if pDiplo:IsAtWarWith(target) then print("OK:WAR_DECLARED|"..action.." on "..name.." — now at war")
 else print("WARN:WAR_UNCERTAIN|"..action.." session completed but war state not yet confirmed for "..name..". Check next turn.") end
elseif action=="DIPLOMATIC_DELEGATION" or action=="RESIDENT_EMBASSY" then print("OK:PROPOSED|"..name); print(accessScope)
elseif action=="DECLARE_FRIENDSHIP" then print("OK:PROPOSED|"..name); print("FRIENDSHIP_SCOPE|"..me.."|"..target)
elseif action=="DENOUNCE" then print("OK:SENT|Denounced "..name)
else print("OK:SENT|"..action.." sent to "..name) end""")


def _check_state_query(prefix: str, other_player_id: int, owner_id: int, body: str, preamble: str = "") -> str:
    return end_lua(preamble + f"""
local me=Game.GetLocalPlayer(); local target={other_player_id}; local status="UNKNOWN"
local ok,result=pcall(function() if me~={owner_id} or me==target or not Players[me] or not Players[target] then return "UNKNOWN" end; {body} end)
if ok then status=result end; print("{prefix}|"..me.."|"..target.."|"..status)""")


def build_check_diplomatic_access(other_player_id: int, owner_id: int, action: str, seed: int, civilization: str) -> str:
    m = "HasDelegationAt" if action == "DIPLOMATIC_DELEGATION" else "HasEmbassyAt"
    return _check_state_query(action, other_player_id, owner_id, (
        f'if GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~={seed} or PlayerConfigurations[me]:GetCivilizationTypeName()~={json.dumps(civilization)} then return "UNKNOWN" end; '
        f'local p=Players[me]:GetDiplomacy():{m}(target); if type(p)~="boolean" then return "UNKNOWN" end; return p and "PRESENT" or "ABSENT"'))


def build_check_friendship_state(other_player_id: int, owner_id: int) -> str:
    return _check_state_query("FRIENDSHIP", other_player_id, owner_id, (
        'local o=matchesRelationship(nativeRelationship(me,target),"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND); '
        'local t=matchesRelationship(nativeRelationship(target,me),"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates.DECLARED_FRIEND); '
        'if o==nil or t==nil then return "UNKNOWN" end; return o and t and "DECLARED_FRIEND" or "NOT_DECLARED_FRIEND"'), _native_relationship_lua())


def build_check_alliance_state(other_player_id: int, owner_id: int, alliance_type: str) -> str:
    ak = json.dumps(f"ALLIANCE_{alliance_type.upper()}", ensure_ascii=False)
    return _check_state_query("ALLIANCE", other_player_id, owner_id, (
        'local o=matchesRelationship(nativeRelationship(me,target),"DIPLO_STATE_ALLIED",DiplomaticStates.ALLIED); '
        'local t=matchesRelationship(nativeRelationship(target,me),"DIPLO_STATE_ALLIED",DiplomaticStates.ALLIED); '
        'if o==nil or t==nil then return "UNKNOWN" end; if not o or not t then return "NOT_ALLIED" end; '
        'local i=Players[me]:GetDiplomacy():GetAllianceType(target); if not integer(i) or i<0 then return "UNKNOWN" end; '
        f'local r=GameInfo.Alliances[i]; if not r or type(r.AllianceType)~="string" then return "UNKNOWN" end; return r.AllianceType=={ak} and {ak} or "TYPE_MISMATCH"'), _native_relationship_lua())


def build_deal_options_query(other_player_id: int) -> str:
    hdr = (f'\nlocal me=Game.GetLocalPlayer(); local target={other_player_id}; local pDiplo=Players[me]:GetDiplomacy()\n'
           f'if target==me then {_bail("ERR:SELF_TARGET|Choose another player")} end\n'
           f'if not Players[target] or Players[target]:IsAlive()~=true then {_bail(f"ERR:INVALID_PLAYER|Player {other_player_id} not found")} end\n'
           f'if pDiplo:HasMet(target)~=true then {_bail(f"ERR:NOT_MET|Have not met player {other_player_id}")} end\n'
           f'if observed(function() return Players[target]:IsMajor() end)~=true then {_bail("ERR:TARGET_NOT_MAJOR|Choose a major civilization from diplomacy list")} end\n'
           'local war=observed(function() return pDiplo:IsAtWarWith(target) end)\n'
           f'if type(war)~="boolean" then {_bail("ERR:RELATIONSHIP_UNKNOWN|Cannot verify peace for trade")} end')
    return end_lua(_native_relationship_lua() + _LUA_ALLIANCE_ELIGIBILITY + LUA_READ_SAFE + _LUA_READ + LUA_INSTALLMENTS + hdr + """
emit(war and "CIV_AT_WAR" or "CIV",target,(Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription()):gsub("|","/")))
local function econ(p)
 local t=Players[p]:GetTreasury()
 local favor=observed(function() return Players[p]:GetFavor() end)
 if not integer(favor) or favor<0 then favor=nil end
 return t:GetGoldBalance(),t:GetGoldYield()-t:GetTotalMaintenance(),favor
end
local og,ogpt,ofav=econ(me); local tg,tgpt,tfav=econ(target); emit("ECON",og,ogpt,ofav,tg,tgpt,tfav)
-- A wartime working deal can contain peace terms that ordinary trade cannot submit.
if not war then
local turn=observed(function() return Game.GetCurrentGameTurn() end)
emit("ACTIVE_TERMS",turn,activeTerms(me,target,turn,false),activeTerms(me,target,turn,true))
local deal=observed(function()
 if type(DealManager.GetPossibleDealItems)=="function" then return DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target) end
end)
-- MaxAmount is a limit, not eligibility. A valid city or captive can have a zero limit.
local function choices(source,dest,kind)
 if not deal or not kind then return nil end
 local items=DealManager.GetPossibleDealItems(source,dest,kind,deal)
 local n=_denseLen(items)
 if not n then return nil end
 local result,seen={},{}
 for i=1,n do
  local item=items[i]
  if type(item)~="table" or item.Type~=kind or type(item.IsValid)~="boolean" then return nil end
  if kind==DealItemTypes.RESOURCES or item.IsValid then
   if not integer(item.ForType) or item.ForType<0 or seen[item.ForType] then return nil end
   seen[item.ForType]=true
  end
  if item.IsValid then
   result[#result+1]=item
  end
 end
 return result
end
-- Treasury income is not the amount this partner can be promised. Missing
-- terms in a readable quote are unavailable, unreadable terms stay unknown.
local function limits(source,dest,kind)
 return observed(function()
  if not deal or kind==nil then return nil end
  local items=DealManager.GetPossibleDealItems(source,dest,kind,deal)
  if not _denseLen(items) then return nil end
  local seen,result={},{[0]=false,[30]=false}
  for _,entry in ipairs(items) do
   local turns=entry.Duration
   if entry.Type~=kind or not integer(turns) or turns<0 or seen[turns] or type(entry.IsValid)~="boolean" then return nil end
   seen[turns]=true
   if entry.IsValid then
    if not integer(entry.MaxAmount) or entry.MaxAmount<0 then return nil end
    result[turns]=entry.MaxAmount
   end
  end
  return result
 end)
end
for _,source in ipairs({me,target}) do
 local ours=source==me; local dest=ours and target or me; local side=ours and "OURS" or "THEIRS"
 local gold,favor=limits(source,dest,DealItemTypes.GOLD),limits(source,dest,DealItemTypes.FAVOR)
 emit("LIMITS",side,gold and gold[0],gold and gold[30],favor and favor[0])
 local offers=observed(function()
  local result={}
  local items=choices(source,dest,DealItemTypes.RESOURCES)
  if not items then return nil end
  for _,item in ipairs(items) do
   local row=GameInfo.Resources[item.ForType]
   if not row or row.Index~=item.ForType or not integer(item.MaxAmount) or item.MaxAmount<=0 then return nil end
   if not integer(item.Duration) or item.Duration<0 then return nil end
   result[#result+1]={Locale.Lookup(row.Name),row.ResourceType,row.ResourceClassType,item.MaxAmount,item.Duration}
  end
  return result
 end)
 emit("RES_KNOWN",side,offers~=nil)
 for _,r in ipairs(offers or {}) do emit("RES",r[1],r[2],r[3],ours and r[4] or 0,ours and 0 or r[4],r[5]) end
 local towns=observed(function()
  local items=choices(source,dest,DealItemTypes.CITIES)
  if not items then return nil end
  local byId,result={},{}
  for _,c in Players[source]:GetCities():Members() do
   local id=c:GetID()
   if not integer(id) or id<0 or byId[id] or c:GetOwner()~=source then return nil end
   byId[id]=c
  end
  for _,item in ipairs(items) do
   local city=byId[item.ForType]
   if not city or city:IsCapital()~=false or type(item.ForTypeName)~="string" or item.ForTypeName=="" then return nil end
   if Locale.Lookup(city:GetName())~=item.ForTypeName then return nil end
   local population=nil
   if ours or PlayersVisibility[me]:IsRevealed(city:GetX(),city:GetY())==true then population=city:GetPopulation() end
   result[#result+1]={item.ForType,item.ForTypeName,population}
  end
  return result
 end)
 emit("CITY_KNOWN",side,towns~=nil)
 for _,town in ipairs(towns or {}) do emit("CITY",side,town[1],town[2],town[3],false) end
 local captives=deal and observed(function()
  local names=A()
  local items=choices(source,dest,DealItemTypes.CAPTIVE)
  if not items then return nil end
  for _,item in ipairs(items) do
   if item.ForType<0 or type(item.ForTypeName)~="string" or item.ForTypeName=="" then return nil end
   names[#names+1]=Locale.Lookup(item.ForTypeName).." (name index "..item.ForType..")"
  end
  return names
 end)
 emit("CAPTIVES",side,captives or nil)
end
local borders=observed(function() return pDiplo:HasOpenBordersFrom(target) end)
local granted=observed(function() return Players[target]:GetDiplomacy():HasOpenBordersFrom(me) end)
if type(borders)~="boolean" then borders=nil end
if type(granted)~="boolean" then granted=nil end
emit("OB",borders,granted)
local curA=currentAlliance(pDiplo,target,nativeRelationship(target,me)) or ""
emit("ALLIANCE",#eligibleAlliances(pDiplo,me,target)>0,curA)
end
print("DEAL_OPTIONS_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))""")


def parse_deal_options_response(lines: list[str], *, expected_player: int | None = None) -> DealOptions:
    singles, directional, limits = {}, {}, {}
    terms = None
    offers, towns, definitions, city_slots = {}, {}, {}, set()
    for tag, *fields in decode_rows(lines, "DEAL_OPTIONS_JSON"):
        if tag in ("CIV", "CIV_AT_WAR", "ECON", "OB", "ALLIANCE"):
            if tag in singles:
                raise ValueError("Repeated trade header")
            singles[tag] = fields
        elif tag == "ACTIVE_TERMS":
            if terms is not None or len(fields) != 3:
                raise ValueError("Invalid active payments")
            terms = fields
        elif tag == "LIMITS":
            if (len(fields) != 4 or fields[0] not in ("OURS", "THEIRS") or fields[0] in limits
                    or any(v is not None and v is not False and (type(v) is not int or v < 0) for v in fields[1:])):
                raise ValueError("Invalid trade limits")
            limits[fields[0]] = tuple(fields[1:])
        elif tag in ("CAPTIVES", "RES_KNOWN", "CITY_KNOWN"):
            if len(fields) != 2 or fields[0] not in ("OURS", "THEIRS") or (tag, fields[0]) in directional:
                raise ValueError("Invalid trade direction or repeated summary")
            side, value = fields
            if tag == "CAPTIVES":
                if value is not None:
                    if not isinstance(value, list):
                        raise ValueError("Invalid captive trade offers")
                    # The native deal identifies a captive by ForType within this direction.
                    indices = set()
                    for label in value:
                        match = isinstance(label, str) and re.fullmatch(r"(.+) \(name index (0|[1-9][0-9]*)\)", label)
                        if not match or not match[1].strip() or match[2] in indices:
                            raise ValueError("Invalid captive trade identity")
                        indices.add(match[2])
            elif type(value) is not bool:
                raise ValueError("Invalid trade eligibility")
            directional[tag, side] = value
        elif tag == "RES":
            if not (valid_cells(fields, "sssii") or valid_cells(fields, "sssiii")):
                raise ValueError("Malformed trade resource")
            name, resource, kind, ours, theirs = fields[:5]
            duration = fields[5] if len(fields) == 6 else None
            side = "OURS" if ours else "THEIRS"
            if (not name.strip() or not re.fullmatch(r"RESOURCE_[A-Z0-9_]+", resource) or (side, resource) in offers
                    or (duration is not None and duration < 0)
                    or definitions.setdefault(resource, (name, kind)) != (name, kind)
                    or kind not in ("RESOURCECLASS_LUXURY", "RESOURCECLASS_STRATEGIC")
                    or min(ours, theirs) != 0 or max(ours, theirs) <= 0):
                raise ValueError("Invalid directional resource offer")
            offers[side, resource] = name, kind, max(ours, theirs), duration
        elif tag == "CITY":
            if not valid_cells(fields[:3], "sis") or len(fields) != 5:
                raise ValueError("Malformed trade city")
            side, city, name, pop, capital = fields
            if (side not in ("OURS", "THEIRS") or not 0 <= city <= 0xFFFFFFFF or not name.strip() or (side, city % 65536) in city_slots
                    or capital is not False or (pop is not None and (type(pop) is not int or pop < 1))):
                raise ValueError("Invalid trade city identity or population")
            city_slots.add((side, city % 65536))
            towns[side, city] = TradeableCity(city, name, pop, capital)
        else:
            raise ValueError("Unknown trade option")
    war = "CIV_AT_WAR" in singles
    if war:
        if set(singles) != {"CIV_AT_WAR", "ECON"} or directional or offers or towns or limits or terms is not None:
            raise ValueError("Unexpected wartime trade options")
    elif len(singles) != 4 or len(directional) != 6 or len(limits) == 1:
        raise ValueError("Incomplete trade summaries")
    civ, econ = singles["CIV_AT_WAR" if war else "CIV"], singles["ECON"]
    if (not valid_cells(civ, "is") or not 0 <= civ[0] <= 62 or not civ[1].strip()
            or (expected_player is not None and civ[0] != expected_player)):
        raise ValueError("Wrong trade partner")
    if (len(econ) != 6 or not valid_cells(econ[:2] + econ[3:5], "nnnn")
            or any(v is not None and (type(v) is not int or v < 0) for v in econ[2::3])):
        raise ValueError("Invalid trade economy")
    if war:
        return DealOptions(*civ, *econ, is_at_war=True)
    borders = singles["OB"]
    # Older recorded observations only contain the right granted by the other player.
    if not (valid_cells(borders, "B") or valid_cells(borders, "BB")) or not valid_cells(singles["ALLIANCE"], "bs"):
        raise ValueError("Invalid agreement state")
    opts = DealOptions(*civ, *econ, has_open_borders=borders[0], currency_limits=limits,
                       grants_open_borders=borders[1] if len(borders) == 2 else None,
                       alliance_eligible=singles["ALLIANCE"][0], current_alliance=singles["ALLIANCE"][1] or None,
                       our_resource_offers_known=directional["RES_KNOWN", "OURS"],
                       their_resource_offers_known=directional["RES_KNOWN", "THEIRS"],
                       our_city_offers_known=directional["CITY_KNOWN", "OURS"],
                       their_city_offers_known=directional["CITY_KNOWN", "THEIRS"],
                       our_captive_offers=directional["CAPTIVES", "OURS"], their_captive_offers=directional["CAPTIVES", "THEIRS"])
    if terms is not None:
        opts.gold_installments = installments(terms[1], terms[0], partner=civ[0])
        opts.resource_contracts = installments(terms[2], terms[0], partner=civ[0], resources=True)
    for (side, resource), (name, kind, amount, duration) in offers.items():
        if not directional["RES_KNOWN", side]:
            raise ValueError("Unverified resource offers")
        opts.resource_terms.setdefault(side, []).append((name, resource, duration))
        lux, strat = (opts.our_luxuries, opts.our_strategics) if side == "OURS" else (opts.their_luxuries, opts.their_strategics)
        (lux if kind == "RESOURCECLASS_LUXURY" else strat).append(f"{name} x{amount}" if amount > 1 else name)
    for (side, _), town in towns.items():
        if not directional["CITY_KNOWN", side]:
            raise ValueError("Unverified city offers")
        (opts.our_cities if side == "OURS" else opts.their_cities).append(town)
    return opts


def _lua_deal_item(from_var: str, item: dict) -> str:
    t, amt, dur = item["type"].upper(), item.get("amount", 0), item.get("duration", 0)
    if t == "GOLD":
        return f"do local gi = deal:AddItemOfType(DealItemTypes.GOLD, {from_var}) if gi then gi:SetAmount({amt}) gi:SetDuration({dur}) end end"
    if t == "FAVOR":
        return f"do local fi = deal:AddItemOfType(DealItemTypes.FAVOR, {from_var}) if fi then fi:SetAmount({amt}) end end"
    if t == "AGREEMENT":
        sub = item["subtype"]
        if sub in {"JOINT_WAR", "THIRD_PARTY_WAR"}:
            return 'error("WAR_AGREEMENT_REQUIRES_EXPLICIT_TARGET_AND_NATIVE_OPTION")'
        return f"do local ai = deal:AddItemOfType(DealItemTypes.AGREEMENTS, {from_var}) if ai then ai:SetSubType(DealAgreementTypes.{sub}) end end"
    if t == "CITY":
        return f"do local ci = deal:AddItemOfType(DealItemTypes.CITIES, {from_var}) if ci then ci:SetValueType({item['city_id']}) end end"
    return f"-- unsupported deal item type: {t}"


def parse_test_trade_response(lines: list[str]) -> TestTradeResult:
    result, section = TestTradeResult(0, "", [], [], False), ""
    for line in lines:
        if line.startswith("CIV|") and len(p := line.split("|")) >= 3:
            result.other_player_id, result.other_civ_name = int(p[1]), p[2]
        elif line in ("PROPOSED_ITEMS", "AI_COUNTER"):
            section = "proposed" if line == "PROPOSED_ITEMS" else "counter"
        elif line == "REJECTED":
            result.rejected = True
        elif line.startswith("ITEM|") and section and len(p := line.split("|")) >= 7:
            (result.proposed if section == "proposed" else result.counter).append(
                TestTradeItem(p[1], p[2], int(p[3]), int(p[4]), p[5], p[6]))
    return result


def _build_form_alliance(other_player_id: int, alliance_type: str) -> str:
    ak = json.dumps(f"ALLIANCE_{alliance_type.upper()}", ensure_ascii=False)
    return end_lua(_native_relationship_lua() + _LUA_ALLIANCE_ELIGIBILITY + f"""
local me=Game.GetLocalPlayer(); local target={other_player_id}; local allianceKey={ak}; local row=GameInfo.Alliances and GameInfo.Alliances[allianceKey]
if not row or row.AllianceType~=allianceKey or not integer(row.Index) or row.Index<0 then {_bail("ERR:UNKNOWN_ALLIANCE_TYPE|Requested native alliance type unavailable; no proposal submitted")} end
local pDiplo=Players[me]:GetDiplomacy()
if not Players[target] or Players[target]:IsAlive()~=true then {_bail("ERR:INVALID_PLAYER|Player not found")} end
if pDiplo:HasMet(target)~=true then {_bail("ERR:NOT_MET|Have not met this civilization")} end
local war=pDiplo:IsAtWarWith(target)
if type(war)~="boolean" then {_bail("ERR:RELATIONSHIP_UNKNOWN|Cannot confirm peace")} end
if war then {_bail("ERR:AT_WAR|Cannot ally while at war")} end
local rel=nativeRelationship(target,me)
local allied=matchesRelationship(rel,"DIPLO_STATE_ALLIED",DiplomaticStates and DiplomaticStates.ALLIED)
local friends=matchesRelationship(rel,"DIPLO_STATE_DECLARED_FRIEND",DiplomaticStates and DiplomaticStates.DECLARED_FRIEND)
if allied==nil or friends==nil then {_bail("ERR:RELATIONSHIP_UNKNOWN|Native relationship unavailable; no proposal submitted")} end
if allied then {_bail("ERR:ALREADY_ALLIED|Already in an alliance")} end
if not friends then {_bail("ERR:NOT_FRIENDS|Must be declared friends first")} end
local el,reason=nativeAllianceEligibility(pDiplo,target,allianceKey)
if el~=true then {_bail_lua('"ERR:"..reason.."|Requested native alliance action unavailable or refused; no proposal submitted"')} end
{_relationship_availability()}
local name=Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
if DealManager.HasPendingDeal(me,target)~=false then {_bail("ERR:PENDING_DEAL|Existing or unknown pending deal; no alliance proposal submitted")} end
_rel_step("clear_deal",function() return DealManager.ClearWorkingDeal(DealDirection.OUTGOING,me,target) end)
local deal=DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target); if not deal then {_bail("ERR:NO_DEAL_OBJECT|Failed to get working deal")} end
local ai_item=_rel_step("add_item",function() return deal:AddItemOfType(DealItemTypes.AGREEMENTS,me) end); assert(ai_item,"ALLIANCE_ITEM_MISSING")
_rel_step("subtype",function() return ai_item:SetSubType(DealAgreementTypes.ALLIANCE) end); _rel_step("alliance_type",function() return ai_item:SetValueType(row.Index) end)
_rel_step("request",function() return DiplomacyManager.RequestSession(me,target,"MAKE_DEAL") end)
local sid=DiplomacyManager.FindOpenSessionID(me,target)
_rel_session(sid)
_rel_step("proposed",function() return DealManager.SendWorkingDeal(DealProposalAction.PROPOSED,me,target) end)
do
 local ok,rd=pcall(function() return DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target) end)
 if ok and rd then local cnt=0; pcall(function() cnt=rd:GetItemCount() or 0 end)
  if cnt>0 and DealManager.AreWorkingDealsEqual(me,target)==true then _rel_step("accepted",function() return DealManager.SendWorkingDeal(DealProposalAction.ACCEPTED,me,target) end) end
 end; _rel_step("close",function() return DiplomacyManager.CloseSession(sid) end)
end; print("OK:PROPOSED|"..name); print("ALLIANCE_SCOPE|"..me.."|"..target.."|"..allianceKey)""")


def _build_propose_peace(other_player_id: int) -> str:
    return end_lua(f"""
local me=Game.GetLocalPlayer(); local target={other_player_id}; local pDiplo=Players[me]:GetDiplomacy()
if not pDiplo:IsAtWarWith(target) then {_bail("ERR:NOT_AT_WAR|Not at war with player " + str(other_player_id))} end
if pDiplo:CanMakePeaceWith(target)~=true then {_bail("ERR:CANNOT_MAKE_PEACE|10-turn war cooldown or other restriction")} end
local name=Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription())
{_relationship_availability()}
if DealManager.HasPendingDeal(me,target)~=false then {_bail("ERR:PENDING_DEAL|Existing or unknown pending deal; no peace proposal submitted")} end
_rel_step("request",function() return DiplomacyManager.RequestSession(me,target,"MAKE_PEACE") end)
local sid=DiplomacyManager.FindOpenSessionID(me,target); if sid and sid>=0 then _rel_session(sid) end
if not sid or sid<0 then {_bail("ERR:NO_SESSION|Failed to open peace deal session")} end
_rel_step("clear_deal",function() return DealManager.ClearWorkingDeal(DealDirection.OUTGOING,me,target) end)
_rel_step("proposed",function() return DealManager.SendWorkingDeal(DealProposalAction.PROPOSED,me,target) end)
_rel_step("close",function() return DiplomacyManager.CloseSession(sid) end); print("OK:PROPOSED|"..name)""")


_REPORT_ACTIONS = frozenset({
    "DIPLOMATIC_DELEGATION", "DECLARE_FRIENDSHIP", "DENOUNCE", "RESIDENT_EMBASSY",
    "Open Borders (via propose_trade)", "MAKE_ALLIANCE", "DECLARE_WAR",
    "OPEN_BORDERS", *ALLIANCE_ACTIONS, *WAR_ACTIONS,
})


def parse_diplomacy_response(lines: list[str]) -> list[CivInfo]:
    civs: dict[int, CivInfo] = {}
    identities: dict[int, tuple[str | None, str | None]] = {}
    singletons, centers = set(), set()
    our_strength = None
    # Bind children by player, even if the provider groups rows by record type.
    version, records = decode_versioned_rows(lines, "DIPLOMACY_JSON")
    for parts in sorted(records, key=lambda row: row[0] != "CIV"):
        tag = parts[0]
        if tag not in ("CIV", "IDENTITY") and (
                len(parts) < 2 or type(parts[1]) is not int or parts[1] not in civs or not civs[parts[1]].has_met):
            raise ValueError("Unidentified diplomatic participant")
        if tag in ("ALLIANCE", "MILITARY", "CIVCITIES", "ACTIONS") or (tag == "PACT" and len(parts) == 3):
            key = tag, parts[1]
            if key in singletons:
                raise ValueError("Conflicting diplomatic evidence")
            singletons.add(key)
        if tag == "IDENTITY":
            if len(parts) != 4 or type(parts[1]) is not int or parts[1] < 0:
                continue
            pid = parts[1]
            identities[pid] = (None, None) if pid in identities else (
                parts[2] if isinstance(parts[2], str) and re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", parts[2]) else None,
                parts[3] if isinstance(parts[3], str) and re.fullmatch(r"LEADER_[A-Z0-9_]+", parts[3]) else None)
        elif tag == "CIV":
            if len(parts) != 13 or type(parts[1]) is not int or not 0 <= parts[1] <= 62 or parts[1] in civs:
                raise ValueError("Invalid or duplicate diplomatic player")
            if not valid_cells(parts[2:], "ssbbsiibbbb") or parts[8] < 0 or not all(parts[i].strip() for i in (2, 3, 6)):
                raise ValueError("Unknown diplomatic relationship flag")
            # War is read separately even before contact. Other values are redacted.
            if not parts[4] and (parts[2:4] != ["Unmet Civilization", "Unknown Leader"]
                                 or parts[6:] != ["UNKNOWN", 0, 0, False, False, False, False]):
                raise ValueError("Unverified diplomatic information before contact")
            pid = parts[1]
            civs[pid] = CivInfo(
                player_id=pid, civ_name=parts[2], leader_name=parts[3], has_met=parts[4] is True, is_at_war=parts[5] is True,
                diplomatic_state=parts[6], grievances=int(parts[7]), access_level=int(parts[8]),
                has_delegation=parts[9] is True, has_embassy=parts[10] is True,
                they_have_delegation=parts[11] is True, they_have_embassy=parts[12] is True, modifiers=[], available_actions=[])
        elif tag == "PACT":
            a = parts[1]
            if len(parts) not in (3, 4) or parts[-1] != "DEFENSIVE":
                raise ValueError("Unknown pact type")
            if len(parts) == 3:
                civs[a].defensive_pact_with_us = True
            else:
                b = parts[2]
                if type(b) is not int or b == a or b not in civs or not civs[b].has_met or b in civs[a].defensive_pacts:
                    raise ValueError("Invalid defensive pact counterpart")
                civs[a].defensive_pacts.append(b)
                civs[b].defensive_pacts.append(a)
        else:
            civ = civs[parts[1]]
            if tag == "MOD":
                # Lua gsub may append its replacement count after the text.
                if (not valid_cells(parts[2:4], "is") or len(parts) not in (4, 5)
                        or (len(parts) == 5 and (type(parts[4]) is not int or parts[4] < 0))):
                    raise ValueError("Invalid diplomatic modifier")
                civ.modifiers.append(DiplomacyModifier(score=parts[2], text=parts[3]))
                civ.relationship_score += parts[2]
            elif tag == "ALLIANCE":
                if (not valid_cells(parts[2:], "si") or not parts[2].strip() or parts[3] < 0
                        or civ.diplomatic_state != "ALLIED" or civ.is_at_war):
                    raise ValueError("Invalid alliance details")
                civ.alliance_type, civ.alliance_level = parts[2:]
            elif tag == "MILITARY":
                if not valid_cells(parts[2:], "ii") or min(parts[2:]) < 0:
                    raise ValueError("Invalid military strength")
                if our_strength is not None and parts[3] != our_strength:
                    raise ValueError("Local military strength changed within one read")
                our_strength = parts[3]
                civ.military_strength, civ._our_military = parts[2:]
            elif tag == "ECITY":
                if (not valid_cells(parts[2:], "siiinnii") or not parts[2].strip()
                        or min(*parts[3:5], *parts[8:10]) < 0 or parts[5] < 1):
                    raise ValueError("Invalid city observation")
                center = tuple(parts[3:5])
                if center in centers:
                    raise ValueError("Repeated visible city center")
                centers.add(center)
                civ.visible_cities.append(VisibleCity(*parts[2:8], parts[8] > 0, parts[9]))
            elif tag == "CIVCITIES":
                if not valid_cells(parts[2:], "i"):
                    raise ValueError("Invalid city count")
                civ.num_cities = parts[2]
            elif tag == "ACTIONS":
                if (len(parts) != 3 or not isinstance(parts[2], list)
                        or any(not isinstance(a, str) or a not in _REPORT_ACTIONS for a in parts[2])
                        or (civ.is_at_war and any(a == "DECLARE_WAR" or a in WAR_ACTIONS for a in parts[2]))
                        or len(set(parts[2])) != len(parts[2])):
                    raise ValueError("Invalid diplomatic action list")
                # Generic flags in old recordings imply no specific action type.
                civ.available_actions = ["OPEN_BORDERS" if a == "Open Borders (via propose_trade)" else a
                                         for a in parts[2] if a not in ("DECLARE_WAR", "MAKE_ALLIANCE")]
                if len(civ.available_actions) != len(set(civ.available_actions)):
                    raise ValueError("Duplicate diplomatic action")
            elif tag == "AGENDA":
                if not valid_cells(parts[2:], "sss") or parts[2] not in ("HISTORICAL", "HIDDEN"):
                    raise ValueError("Invalid agenda")
                if (parts[2] == "HIDDEN" and civ.access_level < 3 and
                        parts[3:] != ["???", "Requires Secret diplomatic visibility (spy or alliance)"]):
                    raise ValueError("Hidden agenda below the required visibility")
                civ.agendas.append(AgendaInfo(*parts[2:]))
            else:
                raise ValueError("Unknown diplomatic detail")
    for pid, civ in civs.items():
        if version == 2 and civ.has_met and ("CIVCITIES", pid) not in singletons:
            raise ValueError("Missing diplomatic city count")
        if ("CIVCITIES", pid) in singletons and civ.num_cities < len(civ.visible_cities):
            raise ValueError("Visible cities exceed the reported total")
        if civ.diplomatic_state == "WAR" and not civ.is_at_war:
            raise ValueError("War relation without matching war status")
        if civ.is_at_war and civ.defensive_pact_with_us:
            raise ValueError("Local defensive pact with a wartime opponent")
        actions = set(civ.available_actions)
        if civ.is_at_war and (actions or civ.diplomatic_state in ("ALLIED", "DECLARED_FRIEND")):
            raise ValueError("Wartime contact cannot be an ally, declared friend or offer peacetime actions")
        if (civ.has_embassy and "RESIDENT_EMBASSY" in actions
                or civ.has_delegation and "DIPLOMATIC_DELEGATION" in actions):
            raise ValueError("Diplomatic access already established")
        if actions.intersection(ALLIANCE_ACTIONS) and (civ.diplomatic_state != "DECLARED_FRIEND" or civ.is_at_war):
            raise ValueError("Alliance requires a declared friendship at peace")
        if actions.intersection(WAR_ACTIONS) and civ.diplomatic_state in ("DECLARED_FRIEND", "ALLIED"):
            raise ValueError("Declaration against a friend or ally")
        if civ.has_met and pid in identities: civ.civilization_type, civ.leader_type = identities[pid]
    return list(civs.values())


def parse_diplomacy_sessions(lines: list[str]) -> DiplomacyContext:
    result = DiplomacyContext(reason="INCOMPLETE_RESPONSE")
    try: records = decode_rows([line for line in lines if line != "CONTEXT_COMPLETE"], "DIPLOMACY_SESSION_JSON")
    except (ValueError, TypeError): return result
    if (len(records) < 2 or records[0][0] != "CONTEXT" or len(records[0]) != 3
            or not all(isinstance(x, str) for x in records[0][1:])
            or records[0][1] not in {"NONE", "DIALOGUE", "INCOMING", "UNKNOWN"}
            or records[-1] != ["CONTEXT_COMPLETE"]):
        return result
    result.status, result.reason = records[0][1:]
    sessions, deals = {}, {}

    def natural(value):
        return type(value) is int and value >= 0

    try:
        for parts in records[1:-1]:
            if parts[0] == "SESSION" and len(parts) == 9:
                pid = parts[2]
                if (not natural(pid) or not natural(parts[1]) or pid in sessions
                        or not all(isinstance(x, str) for x in parts[3:8]) or type(parts[8]) is not bool):
                    return DiplomacyContext(reason="MALFORMED_RESPONSE")
                sessions[pid] = DiplomacySession(
                    session_id=parts[1], other_player_id=pid, other_civ_name=parts[3], other_leader_name=parts[4],
                    choices=[], dialogue_text=parts[5], reason_text=parts[6], buttons=parts[7], is_at_war=parts[8])
            elif parts[0] == "DEAL" and len(parts) == 4:
                pid = parts[1]
                if (not natural(pid) or pid not in sessions or pid in deals
                        or parts[2:] != [sessions[pid].other_civ_name, sessions[pid].other_leader_name]):
                    return DiplomacyContext(reason="MALFORMED_RESPONSE")
                deals[pid] = PendingDeal(pid, parts[2], parts[3])
            elif parts[0] == "ITEM" and len(parts) == 7:
                pid = parts[1]
                if (not natural(pid) or pid not in deals or parts[2] not in ("US", "THEM")
                        or not all(isinstance(x, str) and x.strip() for x in parts[3:5])
                        or not natural(parts[5]) or not natural(parts[6])):
                    return DiplomacyContext(reason="MALFORMED_ITEMS")
                from_us = parts[2] == "US"
                item = DealItem(-1 if from_us else pid, "Us" if from_us else deals[pid].other_player_name,
                                parts[3], parts[4], parts[5], parts[6], from_us)
                (deals[pid].items_from_us if from_us else deals[pid].items_from_them).append(item)
                entry = f"{'You offer' if from_us else 'They offer'}: {item.name}" + (f" x{item.amount}" if item.amount > 0 else "") + (f" ({item.duration} turns)" if item.duration > 0 else "")
                sessions[pid].deal_summary = f"{sessions[pid].deal_summary}; {entry}" if sessions[pid].deal_summary else entry
            else: return DiplomacyContext(reason="MALFORMED_RESPONSE")
    except (ValueError, TypeError, IndexError): return DiplomacyContext(reason="MALFORMED_RESPONSE")
    if ((result.status == "NONE" and (sessions or deals)) or (result.status in {"DIALOGUE", "INCOMING"} and len(sessions) != 1)
            or (result.status == "INCOMING" and (len(deals) != 1 or set(deals) != set(sessions)
                or not any(d.items_from_us or d.items_from_them for d in deals.values())))
            or (result.status != "INCOMING" and deals)):
        return DiplomacyContext(reason="INCONSISTENT_RESPONSE")
    result.sessions, result.deals = list(sessions.values()), list(deals.values())
    if result.status == "UNKNOWN":
        for s in result.sessions: s.dialogue_text = s.reason_text = s.buttons = ""
    return result
