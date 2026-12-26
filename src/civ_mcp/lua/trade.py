from __future__ import annotations

import json

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL
from civ_mcp.lua._query_lib import (
    LUA_DENSE_LEN, LUA_INT, LUA_LOCALIZED, LUA_PLAYER_SCOPE, LUA_READ_SAFE, LUA_TOKEN_RECEIPT, LUA_TRADE_EXIT,
)

_PAIR = 'local function samePair(i,a,b) return i and ((i.FromPlayer==a and i.ToPlayer==b) or (i.FromPlayer==b and i.ToPlayer==a)) end\n'


def _refuse_final(tag: str) -> str:
    # ActionView and DealView are separate Lua contexts. Check again after
    # crossing a view boundary, leaving receipts and owned-view cleanup alone.
    return f"""do
{LUA_GAME_TERMINAL}
local known,finished=pcall(gameTerminal,Game.GetLocalPlayer())
if not known or finished then
 print("{tag}|NOT_SUBMITTED|"..(known and "GAME_OVER" or "GAME_OUTCOME_UNKNOWN"))
 return
end
end
"""


def _scope(*, safe: bool = False) -> str:
    return LUA_PLAYER_SCOPE + (LUA_READ_SAFE if safe else "")


def build_observer_install(nonce: str) -> str:
    return _scope(safe=True) + _PAIR + f'''local nonce,scope={json.dumps(nonce)},observed(currentScope)
if not scope then print("DIPLO_OBSERVER|UNKNOWN|WORLD"); return end
if ContextPtr:GetID()~="DiplomacyActionView" then print("DIPLO_OBSERVER|UNKNOWN|CONTEXT"); return end
local old=__civmcp_diplomacy
if old and old.nonce==nonce then
 if old.scope~=scope then print("DIPLO_OBSERVER|UNKNOWN|WORLD_CHANGED"); return end; print("DIPLO_OBSERVER|READY"); print("DIPLO_SCOPE|"..scope); return
end
if old and old.trade and not old.trade.finished then print("DIPLO_OBSERVER|UNKNOWN|OLDER_TRADE"); return end
if old then Events.DiplomacyStatement.Remove(old.statementHandler); Events.DiplomacySessionClosed.Remove(old.closedHandler); if old.incomingHandler and Events.DiplomacyIncomingDeal then Events.DiplomacyIncomingDeal.Remove(old.incomingHandler) end end
local observer={{nonce=nonce,scope=scope,seq=0,diagnosticSeq=0,records={{}}}}
local function boundTrade(sid)
 local now,me,trade=observed(currentScope),Game.GetLocalPlayer(),observer.trade
 if now~=observer.scope or not trade or trade.finished or type(sid)~="number" or trade.sid~=sid or not samePair(DiplomacyManager.GetSessionInfo(sid),me,trade.target) then return nil end; return trade
end
observer.statementHandler=function(from,to,k)
 local diagnostic
 if type(k)=="table" then local trade=boundTrade(k.SessionID); if trade then
  observer.diagnosticSeq=observer.diagnosticSeq+1; diagnostic={{seq=observer.diagnosticSeq,from=from,to=to,expected=trade.action,variant={{}},filter="UNKNOWN"}}
  for _,key in ipairs({{"SessionID","StatementType","StatementSubType","FromPlayer","RespondingToDealAction","DealAction","ResponseType"}}) do local v=k[key]; if type(v)=="number" or type(v)=="string" then diagnostic.variant[key]=v end end
  if not ((from==Game.GetLocalPlayer() and to==trade.target) or (from==trade.target and to==Game.GetLocalPlayer())) then diagnostic.filter="EVENT_PAIR_MISMATCH"
  elseif k.FromPlayer~=from then diagnostic.filter="FROM_PLAYER_MISMATCH" elseif trade.action==nil then diagnostic.filter="NO_EXPECTED_ACTION"
  elseif k.RespondingToDealAction~=trade.action then diagnostic.filter="RESPONDING_ACTION_MISMATCH" else diagnostic.filter="ACCEPTED_EVENT" end
  trade.latestEvent=diagnostic
 end end
 local now,me=observed(currentScope),Game.GetLocalPlayer()
 if now~=observer.scope or (from~=me and to~=me) or type(k)~="table" or type(k.SessionID)~="number" or k.FromPlayer~=from then return end
 local other,sid=from==me and to or from,k.SessionID; if not samePair(DiplomacyManager.GetSessionInfo(sid),me,other) then return end
 local copy={{}}; for _,key in ipairs({{"SessionID","StatementType","StatementSubType","FromPlayer","FromPlayerMood","Initiator","RespondingToDealAction","DealAction","ResponseType"}}) do local v=k[key]; if type(v)=="number" or type(v)=="string" then copy[key]=v end end
 observer.seq=observer.seq+1; local record={{seq=observer.seq,sid=sid,other=other,from=from,to=to,variant=copy}}; observer.records[sid]=record
 if diagnostic then diagnostic.acceptedSeq=record.seq end
 local trade=observer.trade; if trade and trade.sid==sid and trade.target==other and trade.action~=nil and copy.RespondingToDealAction==trade.action and record.seq>trade.afterSeq then trade.response=record end
end
observer.closedHandler=function(sid)
 if observed(currentScope)~=observer.scope then return end; observer.seq=observer.seq+1
 if observer.records[sid] then observer.records[sid].closed=true end; if observer.trade and observer.trade.sid==sid then observer.trade.closed=true end
end
observer.incomingHandler=function(from,to,action)
 local trade,me=observer.trade,Game.GetLocalPlayer()
 if not trade or not ((from==me and to==trade.target) or (from==trade.target and to==me)) or boundTrade(trade.sid)~=trade or DiplomacyManager.FindOpenSessionID(me,trade.target)~=trade.sid then return end
 observer.diagnosticSeq=observer.diagnosticSeq+1; trade.latestIncoming={{seq=observer.diagnosticSeq,from=from,to=to,action=action,sid=trade.sid}}
end
Events.DiplomacyStatement.Add(observer.statementHandler); Events.DiplomacySessionClosed.Add(observer.closedHandler)
if Events.DiplomacyIncomingDeal then Events.DiplomacyIncomingDeal.Add(observer.incomingHandler) end
__civmcp_diplomacy=observer; print("DIPLO_OBSERVER|READY"); print("DIPLO_SCOPE|"..scope); print("{SENTINEL}")
'''


def _observer(nonce: str, *, incoming: bool = False) -> str:
    inc = 'print("INCOMING_WORLD|"..(scope or "UNKNOWN"))\n' if incoming else ""
    return _scope(safe=True) + f'local observer,scope=__civmcp_diplomacy,observed(currentScope)\n{inc}if ContextPtr:GetID()~="DiplomacyActionView" or not scope or not observer or observer.nonce~={json.dumps(nonce)} or observer.scope~=scope then print("DIPLO_OBSERVER|UNKNOWN|SCOPE"); return end\n'


def _choices(sid: int, target: int) -> str:
    return _PAIR + LUA_DENSE_LEN + f'''local sid,target={int(sid)},{int(target)}
local function currentConversation(me,record)
 if not record or record.closed or record.other~=target or record.sid~=sid then return false end
 if DiplomacyManager.FindOpenSessionID(me,target)~=sid or not samePair(DiplomacyManager.GetSessionInfo(sid),me,target) then return false end
 local conv=ContextPtr:LookUpControl("/InGame/DiplomacyActionView/ConversationContainer")
 if ContextPtr:IsHidden()~=false or not conv or conv:IsHidden()~=false then return false end
 if type(GetSelectedPlayerID)=="function" and GetSelectedPlayerID()~=target then return false end
 return observed(currentScope)==scope and __civmcp_diplomacy==observer and observer.records[sid]==record
end
local function readChoices()
 local me,record=Game.GetLocalPlayer(),observer.records[sid]
 if not currentConversation(me,record) then return nil,"NO_CURRENT_STATEMENT" end
 local seq=record.seq
 local k=record.variant; local kind,subtype=DiplomacyManager.GetKeyName(k.StatementType),DiplomacyManager.GetKeyName(k.StatementSubType)
 if type(kind)~="string" or type(subtype)~="string" or k.FromPlayer==nil or k.Initiator==nil then return nil,"STATEMENT_UNKNOWN" end
 local handler,mood=GetStatementHandler(kind),GetStatementMood(k.FromPlayer,k.FromPlayerMood)
 local parsed=handler.ExtractStatement(handler,kind,subtype,k.FromPlayer,mood,k.Initiator); handler.RemoveInvalidSelections(parsed,me,target)
 local choices,descriptions,seen={{}},{{}},{{}}
 if not _denseLen(parsed.Selections) then return nil,"SELECTION_UNKNOWN" end
 for _,sel in ipairs(parsed.Selections) do
  if type(sel.Key)~="string" or not sel.Key:match("^CHOICE_[A-Z0-9_]+$") or seen[sel.Key] then return nil,"SELECTION_UNKNOWN" end
  seen[sel.Key]=true
  if sel.IsDisabled==nil or sel.IsDisabled==false then choices[#choices+1]=sel.Key; descriptions[sel.Key]=sel end
 end
 -- ExtractStatement and RemoveInvalidSelections can synchronously advance the dialogue.
 if not currentConversation(me,record) or record.seq~=seq then return nil,"STATEMENT_CHANGED" end
 return choices,record,handler,descriptions
end
'''


def build_choices_query(nonce: str, sid: int, target: int) -> str:
    return _observer(nonce) + LUA_LOCALIZED + _choices(sid, target) + f'''local ok,choices,record,handler,descriptions=pcall(readChoices); if not ok or not choices then print("DIPLO_CHOICES|UNKNOWN"); return end
local function hex(v) if type(v)~="string" then return "" end; return (v:gsub(".",function(c) return string.format("%02x",string.byte(c)) end)) end
print("DIPLO_CHOICES|KNOWN|"..record.seq)
for _,key in ipairs(choices) do local s=descriptions[key]; print("DIPLO_CHOICE|"..key.."|"..hex(localized(s.Text)).."|"..hex(localized(s.Tooltip or s.ToolTip)).."|"..hex(s.DiplomaticActionType)) end
print("{SENTINEL}")
'''


def build_native_response(nonce: str, token: str, sid: int, target: int, seq: int, key: str) -> str:
    return _observer(nonce) + ("" if key == "CHOICE_EXIT" else _refuse_final("DIPLO_RESPONSE")) + _choices(sid, target) + f'''local ok,choices,record,handler=pcall(readChoices); local key={json.dumps(key)}
if not ok or not choices or record.seq~={int(seq)} then print("DIPLO_RESPONSE|NOT_SUBMITTED|STATEMENT_CHANGED"); return end
local allowed=false; for _,c in ipairs(choices) do if c==key then allowed=true end end; if not allowed then print("DIPLO_RESPONSE|NOT_SUBMITTED|NOT_AVAILABLE"); return end
local request={{token={json.dumps(token)},sid=sid,target=target,seq=record.seq,key=key,done=false}}
observer.response=request
local reply=handler.OnSelectionButtonClicked(key)
request.done=reply==nil or reply==true
print("DIPLO_RESPONSE|REQUESTED"); print("{SENTINEL}")
'''


def build_response_query(nonce: str, token: str, sid: int, target: int, seq: int) -> str:
    return _observer(nonce) + _PAIR + f'''local r=observer.response
local sid,target={int(sid)},{int(target)}
local function matches()
 return observed(currentScope)==scope and __civmcp_diplomacy==observer and r and observer.response==r
    and r.token=={json.dumps(token)} and r.sid==sid and r.seq=={int(seq)} and r.target==target and r.done==true
end
local state="UNKNOWN"
if matches() then
 local active=DiplomacyManager.IsSessionIDOpen(sid)
 local rec=observer.records[sid]
 if active==false then state="CLOSED"
 elseif active==true and rec and not rec.closed and rec.sid==sid and rec.other==target
     and samePair(DiplomacyManager.GetSessionInfo(sid),Game.GetLocalPlayer(),target) then
  state=rec.seq>{int(seq)} and "CONTINUES" or "WAITING"
 end
end
print("DIPLO_RESPONSE|"..(matches() and state or "UNKNOWN")); print("{SENTINEL}")
'''


def _trade(nonce: str, token: str, *, incoming: bool = False) -> str:
    return _observer(nonce, incoming=incoming) + f'local trade=observer.trade; if not trade or trade.token~={json.dumps(token)} then print("TRADE|UNKNOWN|TOKEN"); return end; local me,target=Game.GetLocalPlayer(),trade.target\n'


def build_trade_open(nonce: str, token: str, target: int, *, ai_only: bool = False) -> str:
    ai_chk = 'if Players[target]:IsHuman()~=false then return "TARGET_NOT_AI" end; ' if ai_only else ""
    return _observer(nonce) + _refuse_final("TRADE") + f'''local me,target=Game.GetLocalPlayer(),{int(target)}
local function blocked()
 local diplo=Players[me]:GetDiplomacy()
 if target==me or not Players[target] or Players[target]:IsAlive()~=true or diplo:HasMet(target)~=true or diplo:IsAtWarWith(target)~=false then return "TARGET" end
 if Players[target]:IsMajor()~=true then return "TARGET_NOT_MAJOR" end
 {ai_chk}local q=DiplomacyManager.HasQueuedSession(me); if type(q)~="boolean" then return "QUEUED_UNKNOWN" end; if q then return "QUEUED_SESSION" end
 for o=0,63 do if o~=me and Players[o] then local sid,p=DiplomacyManager.FindOpenSessionID(me,o),DealManager.HasPendingDeal(me,o)
  if (sid~=nil and type(sid)~="number") or type(p)~="boolean" then return "SESSION_UNKNOWN" end; if sid and sid>=0 then return "OPEN_SESSION" end; if p then return "PENDING_DEAL" end
 end end
end
local ok,reason=pcall(blocked); if not ok or reason then print("TRADE|NOT_SUBMITTED|"..tostring(reason or "UNKNOWN")); return end
local count=observed(function() return DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target):GetItemCount() end)
if count~=0 then print(type(count)=="number" and count>0 and "TRADE|NOT_SUBMITTED|EXISTING_DRAFT" or "TRADE|NOT_SUBMITTED|EMPTY_DEAL_UNKNOWN"); return end
if observed(currentScope)~=scope then print("TRADE|NOT_SUBMITTED|SCOPE_CHANGED"); return end
observer.trade={{token={json.dumps(token)},target=target,stage="OPEN_ENTERED",afterSeq=observer.seq}}
DiplomacyManager.RequestSession(me,target,"MAKE_DEAL"); observer.trade.stage="OPEN_REQUESTED"; print("TRADE|OPEN_REQUESTED")
'''

def build_trade_session(nonce: str, token: str) -> str:
    return _trade(nonce, token) + 'local sid=DiplomacyManager.FindOpenSessionID(me,target); if sid==nil or sid<0 then print(trade.closed and "TRADE_SESSION|CLOSED" or "TRADE_SESSION|WAITING"); return end\nlocal info=DiplomacyManager.GetSessionInfo(sid); if not info or info.FromPlayer~=me or info.ToPlayer~=target or (trade.sid and trade.sid~=sid) then print("TRADE_SESSION|UNKNOWN"); return end\ntrade.sid=sid; print("TRADE_SESSION|BOUND|"..sid)\n'

def _fingerprint() -> str:
    return '''local function fingerprint(deal,goldAmounts,describe)
 local count=deal and deal:GetItemCount(); if type(count)~="number" then return nil end; local rows={}
 for item in deal:Items() do
  local v={item:GetFromPlayerID(),item:GetType(),item:GetValueType(),item:GetSubType(),item:GetAmount(),item:GetDuration()}
  if goldAmounts and v[2]==DealItemTypes.GOLD then if type(v[6])~="number" then return nil end; local amts=goldAmounts[v[1]]; if amts and amts[v[6]>0]~=nil then v[5]=amts[v[6]>0] end end
  local war=DealAgreementTypes and v[2]==DealItemTypes.AGREEMENTS and v[4]~=nil and (v[4]==DealAgreementTypes.JOINT_WAR or v[4]==DealAgreementTypes.THIRD_PARTY_WAR)
  if describe and not describe(v) then return nil end
  for i=1,6 do v[i]=v[i]==nil and "?" or tostring(v[i]) end; local entry=table.concat(v,",")
  if war then
   local ok,wt=pcall(function() return item:GetParameterValue("WarType") end); if not ok or (wt~=nil and type(wt)~="number") then return nil end; entry=entry..",WarType="..tostring(wt)
  end; rows[#rows+1]=entry
 end
 if #rows~=count then return nil end; table.sort(rows); return table.concat(rows,";")
end
'''

def _deal_guard(scope: str, target: int, sid: int) -> str:
    return _scope() + f'''local me,target,sid=Game.GetLocalPlayer(),{int(target)},{int(sid)}
local function ready()
 if currentScope()~={json.dumps(scope)} or ContextPtr:GetID()~="DiplomacyDealView" or ContextPtr:IsHidden() or ms_OtherPlayerID~=target or ms_InitiatedByPlayerID~=me or not g_LocalPlayer or g_LocalPlayer:GetID()~=me or not g_OtherPlayer or g_OtherPlayer:GetID()~=target or DiplomacyManager.FindOpenSessionID(me,target)~=sid then return false end
 local info=DiplomacyManager.GetSessionInfo(sid); return info and info.FromPlayer==me and info.ToPlayer==target and DiplomacyManager.HasQueuedSession(me)==false and DealManager.HasPendingDeal(me,target)==false
end
local ok,isReady=pcall(ready); if not ok or not isReady then print("TRADE_DEAL|NOT_READY"); return end
'''

def build_trade_deal_ready(scope: str, target: int, sid: int) -> str:
    return _deal_guard(scope, target, sid) + 'local deal=DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target); print((deal and deal:GetItemCount()==0) and "TRADE_DEAL|READY" or "TRADE_DEAL|UNKNOWN|NOT_EMPTY")\n'

def build_trade_arm_action(nonce: str, token: str, action: str) -> str:
    return _trade(nonce, token) + f'''if not trade.sid or DiplomacyManager.FindOpenSessionID(me,target)~=trade.sid then print("TRADE|UNKNOWN|SESSION"); return end
if type(DealProposalAction.{action})~="number" then print("TRADE|UNKNOWN|ACTION"); return end
if trade.action==DealProposalAction.{action} then if DealProposalAction.{action}==DealProposalAction.ACCEPTED and (not trade.evaluation or trade.evaluation.action~=DealProposalAction.INSPECT or not trade.evaluation.response) then print("TRADE|UNKNOWN|EVALUATION"); return end; print("TRADE|ARMED"); return end
if DealProposalAction.{action}==DealProposalAction.ACCEPTED then trade.evaluation={{action=trade.action,afterSeq=trade.afterSeq,response=trade.response}} end
trade.action,trade.afterSeq,trade.response=DealProposalAction.{action},observer.seq,nil; print("TRADE|ARMED")
'''

def build_trade_restore_evaluation(nonce: str, token: str) -> str:
    return _trade(nonce, token) + '''local ev=trade.evaluation; if not ev or not ev.response or DiplomacyManager.FindOpenSessionID(me,target)~=trade.sid then print("TRADE|UNKNOWN|EVALUATION"); return end
if trade.action==ev.action and trade.response==ev.response and trade.afterSeq==ev.afterSeq then print("TRADE|EVALUATION_RESTORED"); return end
if trade.action~=DealProposalAction.ACCEPTED or trade.response~=nil then print("TRADE|UNKNOWN|ACTION_CHANGED"); return end
trade.action,trade.afterSeq,trade.response=ev.action,ev.afterSeq,ev.response; print("TRADE|EVALUATION_RESTORED")
'''


def _native_items() -> str:
    return LUA_INT + 'local function nativeDealItems(reason,...) local ok,e=pcall(DealManager.GetPossibleDealItems,...); assert(ok and type(e)=="table",reason); local c=0; for k in pairs(e) do assert(integer(k) and k>0,reason); c=c+1 end; for i=1,c do assert(type(e[i])=="table",reason) end; return e end\n'


def _money_items() -> str:
    return """local amounts={}
local function moneyKey(owner,kind,turns) return owner..":"..kind..":"..turns end
local function checkLimit(owner,kind,amount,turns)
 assert(integer(amount) and amount>0 and integer(turns) and turns>=0,"INVALID_AMOUNT")
 local key=moneyKey(owner,kind,turns)
 assert(not amounts[key],"DUPLICATE_CURRENCY")
 local selected=nil
 for _,v in ipairs(nativeDealItems("CURRENCY_UNREADABLE",owner,owner==me and target or me,kind,deal)) do
  assert(v.Type==kind and integer(v.Duration) and v.Duration>=0,"CURRENCY_UNREADABLE")
  if v.Duration==turns then assert(not selected,"CURRENCY_AMBIGUOUS"); selected=v end
 end
 assert(selected and selected.IsValid==true and integer(selected.MaxAmount) and selected.MaxAmount>=0,"CURRENCY_UNAVAILABLE")
 if amount>selected.MaxAmount then
  local name=kind==DealItemTypes.GOLD and "GOLD" or "FAVOR"
  error("CURRENCY_LIMIT owner="..owner.." type="..name.." turns="..turns.." max="..selected.MaxAmount.." requested="..amount,0)
 end
 amounts[key]=amount
end
local function checkAmounts()
 for item in deal:Items() do
  local kind=item:GetType()
  if kind==DealItemTypes.GOLD or kind==DealItemTypes.FAVOR then
   local key=moneyKey(item:GetFromPlayerID(),kind,item:GetDuration())
   assert(amounts[key] and item:GetAmount()==amounts[key],"CURRENCY_CHANGED")
   amounts[key]=nil
  end
 end
 assert(next(amounts)==nil,"CURRENCY_MISSING")
end
"""


def _partner_check() -> str:
    return LUA_GAME_TERMINAL + """local function eligible()
 local diplo=Players[me]:GetDiplomacy()
 return not gameTerminal(me) and Players[target]:IsAlive()==true and Players[target]:IsMajor()==true
  and Players[target]:IsHuman()==false and diplo:HasMet(target)==true and diplo:IsAtWarWith(target)==false
end
"""


def _resource_items() -> str:
    return '''local supplies={}
local function resourceIndex(name)
 local ref=GameInfo.Resources[name]
 assert(ref and ref.ResourceType==name and integer(ref.Index) and ref.Index>=0,"RESOURCE_UNKNOWN")
 local byIndex=GameInfo.Resources[ref.Index]
 assert(byIndex and byIndex.Index==ref.Index and byIndex.ResourceType==name,"RESOURCE_INDEX_CHANGED")
 return ref.Index
end
local function quoteResource(owner,name,amount,duration)
 local idx,other,sel=resourceIndex(name),owner==me and target or me,nil
 local key=owner..":"..idx; assert(not supplies[key],"RESOURCE_DUPLICATE")
 for _,e in ipairs(nativeDealItems("RESOURCE_OPTIONS_UNREADABLE",owner,other,DealItemTypes.RESOURCES,deal)) do
  assert(e.Type==DealItemTypes.RESOURCES and integer(e.ForType),"RESOURCE_OPTIONS_UNREADABLE")
  if e.ForType==idx then assert(not sel,"RESOURCE_AMBIGUOUS"); sel=e end
 end
 assert(integer(amount) and amount>0 and amount<=2147483647,"INVALID_RESOURCE_AMOUNT")
 local detail=" owner="..owner.." type="..name
 if not sel or sel.IsValid~=true then error("RESOURCE_NOT_ELIGIBLE"..detail.." requested="..amount,0) end
 assert(integer(sel.MaxAmount) and sel.MaxAmount>=0,"RESOURCE_OPTIONS_UNREADABLE")
 local turns=sel.Duration
 assert(integer(turns) and turns>=0 and (duration==nil or duration==turns),"RESOURCE_DURATION_UNAVAILABLE")
 if amount>sel.MaxAmount then
  error("RESOURCE_LIMIT"..detail.." turns="..turns.." max="..sel.MaxAmount.." requested="..amount,0)
 end
 supplies[key]={name=name,amount=amount,turns=turns}
 return function()
  local item=deal:AddItemOfType(DealItemTypes.RESOURCES,owner)
  item:SetValueType(idx); item:SetAmount(amount); item:SetDuration(turns)
  return 1
 end
end
local function checkResources()
 for item in deal:Items() do
  if item:GetType()==DealItemTypes.RESOURCES then
   local idx=item:GetValueType()
   local key=item:GetFromPlayerID()..":"..idx
   local expected=supplies[key]
   assert(expected and resourceIndex(expected.name)==idx and item:GetAmount()==expected.amount
    and item:GetDuration()==expected.turns,"RESOURCE_ITEM_UNCONFIRMED")
   supplies[key]=nil
  end
 end
 assert(next(supplies)==nil,"RESOURCE_ITEM_MISSING")
end
'''


_OPEN_BORDERS_QUOTE = '''local function openBordersQuote(from,to,deal)
 assert(type(DealManager.GetPossibleDealItems)=="function" and DealAgreementTypes and integer(DealAgreementTypes.OPEN_BORDERS),"OPEN_BORDERS_OPTIONS_UNAVAILABLE")
 local subtype,other,sel,cnt=DealAgreementTypes.OPEN_BORDERS,to,nil,0
 for _,e in ipairs(nativeDealItems("OPEN_BORDERS_OPTIONS_UNREADABLE",from,other,DealItemTypes.AGREEMENTS,deal)) do assert(integer(e.SubType),"OPEN_BORDERS_OPTIONS_UNREADABLE"); if e.SubType==subtype then sel,cnt=e,cnt+1 end end
 assert(cnt==1,"OPEN_BORDERS_OPTIONS_MISSING_OR_AMBIGUOUS"); assert(type(sel.IsValid)=="boolean" and integer(sel.Duration) and sel.Duration>=0,"OPEN_BORDERS_OPTIONS_UNREADABLE"); assert(sel.IsValid==true,"OPEN_BORDERS_NOT_ELIGIBLE")
 local dur,val=sel.Duration,sel.ForType; assert(val==nil or integer(val),"OPEN_BORDERS_OPTIONS_UNREADABLE")
 return subtype,dur,val
end
'''


def mutual_borders_query() -> str:
    return _native_items() + _OPEN_BORDERS_QUOTE + '''local function mutualBorders(me,target)
 local deal=DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
 if not deal then return false end
 openBordersQuote(me,target,deal)
 openBordersQuote(target,me,deal)
 return true
end
'''


def _open_borders() -> str:
    return _OPEN_BORDERS_QUOTE + '''local openBordersTerms={}
local function checkOpenBorders()
 local seen={}; for item in deal:Items() do if item:GetType()==DealItemTypes.AGREEMENTS and item:GetSubType()==DealAgreementTypes.OPEN_BORDERS then
  local owner=item:GetFromPlayerID(); local exp=openBordersTerms[owner]; assert(exp and not seen[owner] and item:GetDuration()==exp.duration and item:GetValueType()==exp.value,"OPEN_BORDERS_ITEM_UNCONFIRMED"); seen[owner]=true
 end end; for owner in pairs(openBordersTerms) do assert(seen[owner],"OPEN_BORDERS_ITEM_UNCONFIRMED") end
end
local function quoteOpenBorders(from)
 assert(openBordersTerms[from]==nil,"OPEN_BORDERS_DUPLICATE");
 local subtype,dur,val=openBordersQuote(from,from==me and target or me,deal)
 openBordersTerms[from]={duration=dur}
 return function()
  local item=deal:AddItemOfType(DealItemTypes.AGREEMENTS,from); assert(item,"OPEN_BORDERS_ITEM_UNAVAILABLE"); item:SetSubType(subtype); item:SetDuration(dur)
  local actualVal=item:GetValueType(); assert(integer(actualVal) and (val==nil or actualVal==val),"OPEN_BORDERS_ITEM_UNCONFIRMED")
  assert(item:GetFromPlayerID()==from and item:GetType()==DealItemTypes.AGREEMENTS and item:GetSubType()==subtype and item:GetDuration()==dur,"OPEN_BORDERS_ITEM_UNCONFIRMED")
  openBordersTerms[from].value=actualVal; return 1
 end
end
'''


_CAPTIVE_CHECK = '''local function heldBy(holder,owner,idx)
 local dip=Players[holder]:GetDiplomacy()
 local n,found=dip:GetNumSpiesCaptured(),false
 if not integer(n) or n<0 then return false end
 for j=0,n-1 do
  local spy=dip:GetNthCapturedSpy(holder,j)
  local original=spy and spy.OwningPlayer
  if not integer(original) or original<0 or original>=64 or original==holder then return false end
  -- EspionageOverview filters by owner first. Other players' name indices
  -- are private and may overlap with a name in this bilateral deal.
  if original==owner then
   local nameIndex=spy.NameIndex
   if not integer(nameIndex) or nameIndex<0 then return false end
   if nameIndex==idx then
    if found then return false end
    found=true
   end
  end
 end
 return found and dip:GetNumSpiesCaptured()==n
end
local function checkCustody(holder,idx)
 local owner=holder==me and target or me
 assert((holder==me or holder==target) and holder~=owner,"CAPTIVE_HOLDER_UNKNOWN")
 assert(integer(idx) and idx>=0 and idx<=2147483647,"CAPTIVE_INDEX_INVALID")
 local ok,held=pcall(heldBy,holder,owner,idx)
 if not ok or not held then error("CAPTIVE_CUSTODY_UNCONFIRMED",0) end
 return owner
end
local function checkCaptives(deal,terms)
 local seen={}
 assert(integer(DealItemTypes.CAPTIVE) and type(terms)=="table" and next(terms),"CAPTIVE_TERMS_UNKNOWN")
 for item in deal:Items() do
  if item:GetType()==DealItemTypes.CAPTIVE then
   local holder,idx=item:GetFromPlayerID(),item:GetValueType()
   assert(not seen[holder] and terms[holder]==idx and item:IsValid()==true,"CAPTIVE_ITEM_UNCONFIRMED")
   checkCustody(holder,idx)
   seen[holder]=true
  end
 end
 for holder in pairs(terms) do assert(seen[holder],"CAPTIVE_ITEM_MISSING") end
end
'''

_CAPTIVE_QUOTE = _CAPTIVE_CHECK + '''local captiveTerms={}
local function quoteCaptive(holder,idx)
 local kind=DealItemTypes.CAPTIVE
 assert(integer(kind) and not captiveTerms[holder],"CAPTIVE_KIND_UNKNOWN_OR_DUPLICATE")
 local owner=checkCustody(holder,idx)
 local selected
 for _,v in ipairs(nativeDealItems("CAPTIVE_OPTIONS_UNKNOWN",holder,owner,kind,deal)) do
  assert(v.Type==kind and integer(v.ForType) and v.ForType>=0 and type(v.IsValid)=="boolean","CAPTIVE_OPTIONS_UNKNOWN")
  if v.ForType==idx then
   assert(not selected,"CAPTIVE_OPTIONS_AMBIGUOUS")
   selected=v
  end
 end
 assert(selected and selected.IsValid==true,"CAPTIVE_NOT_TRADABLE")
 captiveTerms[holder]=idx
 return function()
  local item=deal:AddItemOfType(kind,holder)
  assert(item,"CAPTIVE_ITEM_UNAVAILABLE")
  item:SetValueType(idx)
  return 1
 end
end
'''


def _war_agreements() -> str:
    return '''local function nativeWarItems(...) return nativeDealItems("WAR_OPTIONS_UNREADABLE",...) end
local function quoteWarAgreement(from,enemy,selectedType)
 assert(from==target and integer(enemy) and enemy>=0 and enemy<=63 and enemy~=me and enemy~=target,"WAR_TARGET_UNAVAILABLE"); assert(selectedType==nil or integer(selectedType),"WAR_TYPE_UNAVAILABLE")
 assert(type(DealManager.GetPossibleDealItems)=="function" and DealAgreementTypes and integer(DealAgreementTypes.JOINT_WAR) and integer(DealAgreementTypes.THIRD_PARTY_WAR),"WAR_OPTIONS_UNAVAILABLE")
 local function options(owner,subtype)
  local other,matching=owner==me and target or me,{}
  for _,e in ipairs(nativeWarItems(owner,other,DealItemTypes.AGREEMENTS,subtype,deal)) do assert(e.SubType==subtype and integer(e.ForType) and type(e.Parameters)=="table" and integer(e.Parameters.WarType),"WAR_OPTIONS_UNREADABLE"); if e.ForType==enemy then matching[#matching+1]=e end end
  if #matching==0 then return {} end; local dur,found=nil,0
  for _,e in ipairs(nativeWarItems(owner,other,DealItemTypes.AGREEMENTS,deal)) do if e.SubType==subtype then
   found=found+1; assert(integer(e.Duration) and e.Duration>=0 and type(e.IsValid)=="boolean","WAR_OPTIONS_UNREADABLE")
   if e.IsValid or (DealValidationResult.MISSING_DEPENDENCY~=nil and e.ValidationResult==DealValidationResult.MISSING_DEPENDENCY) then dur=e.Duration end
  end end; assert(found==1,"WAR_OPTIONS_UNREADABLE"); if dur==nil then return {} end
  local res={}; for _,e in ipairs(matching) do res[#res+1]={owner=owner,subtype=subtype,enemy=enemy,warType=e.Parameters.WarType,duration=dur} end; return res
 end
 local cands,eligible,descs={},{},{}
 for _,e in ipairs(options(target,DealAgreementTypes.THIRD_PARTY_WAR)) do cands[#cands+1]={name="THIRD_PARTY_WAR",warType=e.warType,items={e}} end
 for _,own in ipairs(options(me,DealAgreementTypes.JOINT_WAR)) do for _,other in ipairs(options(target,DealAgreementTypes.JOINT_WAR)) do if own.warType==other.warType then cands[#cands+1]={name="JOINT_WAR",warType=own.warType,items={own,other}} end end end
 for _,c in ipairs(cands) do descs[#descs+1]=c.name..":"..c.warType; if selectedType==nil or selectedType==c.warType then eligible[#eligible+1]=c end end
 assert(#eligible>0,"WAR_OPTIONS_NONE eligible="..table.concat(descs,",")); assert(#eligible==1,"WAR_OPTIONS_AMBIGUOUS eligible="..table.concat(descs,","))
 return function()
  for _,e in ipairs(eligible[1].items) do
   local item=deal:AddItemOfType(DealItemTypes.AGREEMENTS,e.owner); assert(item,"WAR_ITEM_UNAVAILABLE"); item:SetSubType(e.subtype); item:SetDuration(e.duration); item:SetValueType(e.enemy); item:SetParameterValue("WarType",e.warType)
   assert(item:GetFromPlayerID()==e.owner and item:GetSubType()==e.subtype and item:GetDuration()==e.duration and item:GetValueType()==e.enemy and item:GetParameterValue("WarType")==e.warType,"WAR_ITEM_UNCONFIRMED")
  end; return #eligible[1].items
 end
end
'''


def build_trade_send(scope: str, target: int, sid: int, token: str, offer: list[dict], request: list[dict], action: str) -> str:
    from civ_mcp.lua.diplomacy import _lua_deal_item
    # Resolve every choice before writing the first item. A failed quote must
    # not strand an incomplete draft and block the next negotiation.
    parts, limits = [], []

    def stage(quote):
        slot = len(parts) + 1
        limits.append(f"quotes[{slot}]={quote}")
        parts.append(f"expectedItems=expectedItems+quotes[{slot}]()")

    for owner, entries in (("me", offer), ("target", request)):
        for item in entries:
            kind = item["type"].upper()
            if kind in ("GOLD", "FAVOR"):
                limits.append(f"checkLimit({owner},DealItemTypes.{kind},{json.dumps(item.get('amount', 0))},{json.dumps(item.get('duration', 0))})")
            if kind == "WAR_AGREEMENT":
                wt, enemy = ("nil" if item.get("war_type") is None else json.dumps(item["war_type"])), ("nil" if item.get("target") is None else json.dumps(item["target"]))
                stage(f"quoteWarAgreement({owner},{enemy},{wt})")
            elif kind == "RESOURCE":
                name, amount = json.dumps(item["name"]), json.dumps(item.get("amount", 1))
                duration = json.dumps(item["duration"]) if "duration" in item else "nil"
                stage(f"quoteResource({owner},{name},{amount},{duration})")
            elif kind == "AGREEMENT" and item.get("subtype") == "OPEN_BORDERS":
                stage(f"quoteOpenBorders({owner})")
            elif kind == "CAPTIVE":
                idx = item.get("name_index")
                stage(f"quoteCaptive({owner},{idx if type(idx) is int else 'nil'})")
            else:
                parts.append("expectedItems=expectedItems+1\n" + _lua_deal_item(owner, item))
    has_money = any(i["type"].upper() in ("GOLD", "FAVOR") for i in offer + request)
    has_resources = any(i["type"].upper() == "RESOURCE" for i in offer + request)
    has_war = any(i["type"].upper() == "WAR_AGREEMENT" for i in offer + request)
    has_captives = any(i["type"].upper() == "CAPTIVE" for i in offer + request)
    has_borders = any(i["type"].upper() == "AGREEMENT" and i.get("subtype") == "OPEN_BORDERS" for i in offer + request)
    borders_check = "if prepared then prepared,prepareError=pcall(checkOpenBorders) end" if has_borders else ""
    captive_check = "if prepared then receipt.captives=captiveTerms; prepared,prepareError=pcall(checkCaptives,deal,captiveTerms) end" if has_captives else ""
    return _deal_guard(scope, target, sid) + _fingerprint() + LUA_TOKEN_RECEIPT + f'''local deal=DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
if not deal or deal:GetItemCount()~=0 then print("TRADE|NOT_SUBMITTED|NOT_EMPTY"); return end
__civmcp_trade_deal={{token={json.dumps(token)},sid=sid,target=target,sent=false}}
{_native_items() if limits else ""}{_money_items() if has_money else ""}{_resource_items() if has_resources else ""}{_war_agreements() if has_war else ""}{_open_borders() if has_borders else ""}{_CAPTIVE_QUOTE if has_captives else ""}local expectedItems=0
{_partner_check()}
local prepared,prepareError=pcall(function()
 local known,finished=pcall(gameTerminal,me)
 if not known or finished then error(known and "GAME_OVER" or "GAME_OUTCOME_UNKNOWN",0) end
 local quotes={{}}
{chr(10).join(limits)}
 assert(deal:GetItemCount()==0,"DRAFT_CHANGED")
{chr(10).join(parts)}
{"checkAmounts()" if has_money else ""}
{"checkResources()" if has_resources else ""}
end)
local receipt=receiptToken(__civmcp_trade_deal,{json.dumps(token)}); receipt.original=fingerprint(deal)
local valid,isValid=pcall(function() return deal:GetItemCount()>0 and deal:Validate()==DealValidationResult.VALID and deal:IsValid()==true end)
{borders_check}
{captive_check}
local count=deal:GetItemCount()
local gOK,still=pcall(ready)
local known,partner=pcall(eligible)
local checked,current=pcall(fingerprint,deal)
if not checked or current~=receipt.original then prepared,prepareError=false,"TERMS_CHANGED" end
if not gOK or not still or receipt~=__civmcp_trade_deal or receipt.token~={json.dumps(token)} or receipt.sid~=sid or receipt.target~=target or receipt.sent~=false then print("TRADE|UNKNOWN|SESSION_CHANGED"); return end
if not prepared and checked then receipt.original=current; receipt.preserve=true end
if prepared and (not known or not partner) then prepared,prepareError=false,"TRADE_PARTNER_OR_GAME_CHANGED" end
if not prepared or count~=expectedItems or not valid or isValid~=true then receipt.failed=true; receipt.reason=not prepared and tostring(prepareError) or "TERMS_UNAVAILABLE"; print("TRADE_PREPARE|NOT_SUBMITTED|TERMS_UNAVAILABLE"); return end
if not receipt.original then receipt.failed=true; print("TRADE_PREPARE|NOT_SUBMITTED|TERMS_UNKNOWN"); return end
receipt.sent=true; DealManager.SendWorkingDeal(DealProposalAction.{action},me,target); print("TRADE|SENT"); print("TRADE_ORIGINAL|"..__civmcp_trade_deal.original)
'''


def build_trade_response(nonce: str, token: str, *, incoming: bool = False) -> str:
    return _trade(nonce, token, incoming=incoming) + _fingerprint() + '''local record=trade.response; if not record then print("TRADE_RESPONSE|WAITING"); return end
if (trade.incoming and (record.from~=target or record.to~=me)) or observer.records[trade.sid]~=record or record.other~=target or record.sid~=trade.sid or record.variant.RespondingToDealAction~=trade.action then print("TRADE_RESPONSE|UNKNOWN"); return end
if DealManager.HasPendingDeal(me,target)~=false then print("TRADE_RESPONSE|WAITING"); return end
local action="UNKNOWN"; for k,v in pairs(DealProposalAction) do if v==record.variant.DealAction then action=k end end
local subtype,deal=DiplomacyManager.GetKeyName(record.variant.StatementSubType),DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target)
-- The deal is mutable. Display precisely the terms used to compute the signature.
local items={}
local function describe(v)
 local owner,t,value,sub,amount,duration=v[1],v[2],v[3],v[4],v[5],v[6]
 if owner~=me and owner~=target then return false end
 local kind="UNKNOWN"
 if t==DealItemTypes.GOLD then kind="GOLD" elseif t==DealItemTypes.RESOURCES then kind="RESOURCE" elseif t==DealItemTypes.AGREEMENTS then kind="AGREEMENT" elseif t==DealItemTypes.FAVOR then kind="FAVOR" elseif t==DealItemTypes.CITIES then kind="CITY" elseif t==DealItemTypes.GREATWORK then kind="GREAT_WORK" elseif DealItemTypes.CAPTIVE and t==DealItemTypes.CAPTIVE then kind="CAPTIVE" end
 if kind=="AGREEMENT" and DealAgreementTypes and sub~=nil and sub==DealAgreementTypes.OPEN_BORDERS then
  sub="OPEN_BORDERS"
 elseif kind=="RESOURCE" and type(value)=="number" then
  local resource=GameInfo and GameInfo.Resources and GameInfo.Resources[value]
  if resource and resource.Index==value and type(resource.ResourceType)=="string"
   and resource.ResourceType:match("^RESOURCE_[A-Z0-9_]+$") then value=resource.ResourceType end
 end
 items[#items+1]="ITEM|"..(owner==me and "US" or "THEM").."|"..kind.."|"..(amount or 0).."|"..(duration or 0).."|"..tostring(value or "UNKNOWN").."|"..tostring(sub or "UNKNOWN")
 return true
end
local sig=fingerprint(deal,nil,describe); if sig==nil then print("TRADE_RESPONSE|UNKNOWN"); return end
print("TRADE_RESPONSE|KNOWN|"..action.."|"..tostring(subtype).."|"..record.seq); print("TRADE_COUNTER|"..sig)
print("CIV|"..target.."|"..Locale.Lookup(PlayerConfigurations[target]:GetCivilizationShortDescription()):gsub("|","/")); print("AI_COUNTER")
for _,line in ipairs(items) do print(line) end
'''


def build_trade_close_preview(scope: str, target: int, sid: int, token: str) -> str:
    return _deal_guard(scope, target, sid) + LUA_TOKEN_RECEIPT + f'local receipt=receiptToken(__civmcp_trade_deal,{json.dumps(token)}); if not receipt or not receipt.sent then print("TRADE_EXIT|NOT_SUBMITTED"); return end\n{LUA_TRADE_EXIT}'

def build_trade_abort_prepare(scope: str, target: int, sid: int, token: str) -> str:
    return _deal_guard(scope, target, sid) + _fingerprint() + LUA_TOKEN_RECEIPT + f'''local receipt,deal=receiptToken(__civmcp_trade_deal,{json.dumps(token)}),DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
if not receipt or receipt.sid~=sid or receipt.target~=target or receipt.sent~=false or receipt.failed~=true or type(receipt.original)~="string" then print("TRADE_EXIT|NOT_SUBMITTED"); return end
local readable,sig,count=pcall(function() return fingerprint(deal),deal:GetItemCount() end)
if not readable or sig==nil or type(count)~="number" or count<0 or count>=math.huge or count~=math.floor(count) or (not (sig=="" and count==0) and not (sig==receipt.original and (sig~="" or count==0))) then print("TRADE_EXIT|NOT_SUBMITTED"); return end
{LUA_TRADE_EXIT}'''

def build_trade_closed(nonce: str, token: str, finish: bool = False) -> str:
    return _trade(nonce, token) + f'if not trade.sid or not trade.closed or DiplomacyManager.FindOpenSessionID(me,target)==trade.sid or DiplomacyManager.HasQueuedSession(me)~=false or DealManager.HasPendingDeal(me,target)~=false then print("TRADE_CLOSED|WAITING"); return end\n{"trade.finished=true; " if finish else ""}print("TRADE_CLOSED|CONFIRMED")\n'

def build_trade_deal_receipt(scope: str, token: str) -> str:
    return _scope() + LUA_TOKEN_RECEIPT + f'''if currentScope()~={json.dumps(scope)} or ContextPtr:GetID()~="DiplomacyDealView" then print("TRADE_RECEIPT|UNKNOWN"); return end
local r=receiptToken(__civmcp_trade_deal,{json.dumps(token)}); if not r or (r.sent~=true and r.failed~=true) then print("TRADE_RECEIPT|UNKNOWN"); return end
if r.failed and r.sent==false then print("TRADE_PREPARE|NOT_SUBMITTED|"..(r.reason or "TERMS_UNAVAILABLE")) end; if r.original and not r.preserve then print("TRADE_ORIGINAL|"..r.original) end; print(ContextPtr:IsHidden() and "TRADE_VIEW|HIDDEN" or "TRADE_VIEW|VISIBLE")
'''

def build_trade_accept(scope: str, target: int, sid: int, token: str, signature: str, *, captives: bool = False) -> str:
    return _deal_guard(scope, target, sid) + _refuse_final("TRADE_ACCEPT") + _partner_check() + _fingerprint() + LUA_TOKEN_RECEIPT + f'''local receipt,inc,out=receiptToken(__civmcp_trade_deal,{json.dumps(token)}),DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target),DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
if not receipt or fingerprint(inc)~={json.dumps(signature)} or fingerprint(out)~={json.dumps(signature)} or DealManager.AreWorkingDealsEqual(me,target)~=true then print("TRADE_ACCEPT|NOT_SUBMITTED|TERMS_CHANGED"); return end
if not Controls.AcceptDeal or Controls.AcceptDeal:IsHidden()~=false or Controls.AcceptDeal:IsDisabled()~=false then print("TRADE_ACCEPT|NOT_SUBMITTED|NATIVE_NOT_READY"); return end
if type(OnProposeOrAcceptDeal)~="function" then print("TRADE_ACCEPT|NOT_SUBMITTED|CALLBACK_UNKNOWN"); return end
{LUA_INT + _CAPTIVE_CHECK if captives else ""}
local function unchanged()
 {"checkCaptives(out,receipt.captives)" if captives else ""}
 return eligible() and ready() and receipt==receiptToken(__civmcp_trade_deal,{json.dumps(token)})
  and receipt.sid==sid and receipt.target==target and receipt.sent==true and not receipt.acceptEntered
  and fingerprint(DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target))=={json.dumps(signature)}
  and fingerprint(DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target))=={json.dumps(signature)}
end
local ok,same=pcall(unchanged)
if not ok or not same then print("TRADE_ACCEPT|NOT_SUBMITTED|EVALUATION_CHANGED"); return end
receipt.acceptSignature={json.dumps(signature)}; receipt.acceptEntered=true; OnProposeOrAcceptDeal(); receipt.acceptReturned=true; print("TRADE_ACCEPT|REQUESTED")
'''

def build_trade_accept_receipt(scope: str, target: int, sid: int, token: str, signature: str) -> str:
    return _scope() + LUA_TOKEN_RECEIPT + f'''local me,target,sid=Game.GetLocalPlayer(),{int(target)},{int(sid)}; if ContextPtr:GetID()~="DiplomacyDealView" or currentScope()~={json.dumps(scope)} then print("TRADE_ACCEPT_RECEIPT|UNKNOWN"); return end
local r=receiptToken(__civmcp_trade_deal,{json.dumps(token)}); if not r or r.sid~=sid or r.target~=target or r.sent~=true or r.acceptEntered~=true or r.acceptSignature~={json.dumps(signature)} then print("TRADE_ACCEPT_RECEIPT|UNKNOWN"); return end; print("TRADE_ACCEPT_RECEIPT|ENTERED")
'''

def build_trade_war_popup(scope: str, target: int, sid: int, token: str, signature: str, *, confirm: bool) -> str:
    # The native Yes button calls the deal callback supplied by this event, then closes the popup.
    return _scope() + LUA_INT + _fingerprint() + f'''local scope,target,sid,token,signature={json.dumps(scope)},{int(target)},{int(sid)},{json.dumps(token)},{json.dumps(signature)}
local me,turn=Game.GetLocalPlayer(),Game.GetCurrentGameTurn()
local event=LuaEvents and LuaEvents.DiplomacyActionView_ConfirmWarDialog
local function terms()
 if currentScope()~=scope or Game.GetCurrentGameTurn()~=turn or DiplomacyManager.FindOpenSessionID(me,target)~=sid then return nil end
 local info=DiplomacyManager.GetSessionInfo(sid)
 if not info or info.FromPlayer~=me or info.ToPlayer~=target or DealManager.HasPendingDeal(me,target)~=false then return nil end
 local out=DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
 local inc=DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target)
 if fingerprint(out)~=signature or fingerprint(inc)~=signature or DealManager.AreWorkingDealsEqual(me,target)~=true then return nil end
 return out
end
if ContextPtr:GetID()~="DeclareWarPopup" or currentScope()~=scope or not event or type(OnClose)~="function" then print("TRADE_WAR_POPUP|UNKNOWN"); return end
local r=__civmcp_trade_war_popup
local same=r and r.token==token and r.scope==scope and r.turn==turn and r.sid==sid and r.target==target and r.signature==signature
if {str(confirm).lower()} then
 if same and r.entered then print("TRADE_WAR_POPUP|ENTERED"); return end
 if not same or r.events~=1 or not r.callback or ContextPtr:IsHidden()~=false or not terms() then print("TRADE_WAR_POPUP|UNKNOWN"); return end
 r.entered=true
 event.Remove(r.listener)
 r.callback()
 OnClose()
 print("TRADE_WAR_POPUP|ENTERED")
 return
end
local out=terms()
if not out or ContextPtr:IsHidden()~=true then print("TRADE_WAR_POPUP|UNKNOWN"); return end
if same and r.events==0 and not r.entered then print("TRADE_WAR_POPUP|ARMED"); return end
local enemy,warType
for item in out:Items() do
 local subtype=item:GetSubType()
 if item:GetType()==DealItemTypes.AGREEMENTS and DealAgreementTypes and (subtype==DealAgreementTypes.JOINT_WAR or subtype==DealAgreementTypes.THIRD_PARTY_WAR) then
  local e,w=item:GetValueType(),item:GetParameterValue("WarType")
  if w==nil and WarTypes then w=WarTypes.FORMAL_WAR end
  if not integer(e) or e<0 or e==me or e==target or not integer(w) or (enemy and (enemy~=e or warType~=w)) then print("TRADE_WAR_POPUP|UNKNOWN"); return end
  enemy,warType=e,w
 end
end
if enemy==nil then print("TRADE_WAR_POPUP|UNKNOWN"); return end
if r and r.listener and not r.entered then event.Remove(r.listener) end
r={{token=token,scope=scope,turn=turn,sid=sid,target=target,signature=signature,events=0}}
r.listener=function(attacker,defender,kind,callback)
 r.events=r.events+1
 if r.events==1 and attacker==me and defender==enemy and kind==warType and type(callback)=="function" and terms() then r.callback=callback end
end
event.Add(r.listener)
__civmcp_trade_war_popup=r
print("TRADE_WAR_POPUP|ARMED")
'''


def build_trade_human_accept(nonce: str, token: str) -> str:
    return _trade(nonce, token) + _PAIR + '''local record,info=observer.records[trade.sid],trade.sid and DiplomacyManager.GetSessionInfo(trade.sid)
if trade.action~=DealProposalAction.ACCEPTED or not trade.evaluation or trade.evaluation.action~=DealProposalAction.INSPECT or not trade.evaluation.response or not record or record.closed or record.sid~=trade.sid or record.other~=target or record.from~=target or record.to~=me or type(trade.afterSeq)~="number" or record.seq<=trade.afterSeq or DiplomacyManager.FindOpenSessionID(me,target)~=trade.sid or not samePair(info,me,target) or DealManager.HasPendingDeal(me,target)~=false then print("TRADE_FINAL|WAITING"); return end
local k=record.variant; if DiplomacyManager.GetKeyName(k.StatementType)~="MAKE_DEAL" or DiplomacyManager.GetKeyName(k.StatementSubType)~="HUMAN_ACCEPT_DEAL" or k.FromPlayer~=target or k.RespondingToDealAction~=0 or k.DealAction~=0 then print("TRADE_FINAL|WAITING"); return end; print("TRADE_FINAL|HUMAN_ACCEPT_DEAL|"..record.seq)
'''

def build_trade_finish(nonce: str, token: str, target: int, sid: int, original: str | None, counter: str | None) -> str:
    # The native UI can leave either side's last evaluation in the outgoing slot.
    # Cache the result before acknowledging so a retry never deletes a later draft.
    return _trade(nonce, token) + _fingerprint() + f'''if not trade.closed or trade.sid~={int(sid)} or target~={int(target)} then print("TRADE_FINISH|UNKNOWN"); return end
if not trade.finishResult then
 local function outgoing() return DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target) end
 local function discardOwned()
  local sig=fingerprint(outgoing())
  if sig=="" then return true end
  if not sig or (sig~={json.dumps(original or "")} and sig~={json.dumps(counter or "")}) then return false end
  local active=DiplomacyManager.FindOpenSessionID(me,target)
  if active~=nil and (type(active)~="number" or not (active<0)) then return false end
  if DiplomacyManager.HasQueuedSession(me)~=false or DealManager.HasPendingDeal(me,target)~=false then return false end
  if fingerprint(outgoing())~=sig or currentScope()~=scope or observer.trade~=trade then return false end
  DealManager.ClearWorkingDeal(DealDirection.OUTGOING,me,target)
  return fingerprint(outgoing())==""
 end
 trade.finishResult=observed(discardOwned)==true and "CONFIRMED" or "DRAFT_PRESERVED"
 trade.finished=true
end
print("TRADE_FINISH|"..trade.finishResult)
'''


def build_trade_diagnostics(nonce: str, scope: str, token: str, sid: int | None) -> str:
    return _scope(safe=True) + _PAIR + f'''local function emit(t) print("DIPLO_DIAGNOSTIC|"..t) end
local function value(v) return (type(v)=="number" or type(v)=="string") and (tostring(v):gsub("[|\\r\\n]","/")) or "unknown" end
local function action(v) if type(v)~="number" then return value(v) end; for n,num in pairs(DealProposalAction) do if num==v then return n.."("..v..")" end end; return "unknown("..v..")" end
local function key(v) local ok,n=pcall(DiplomacyManager.GetKeyName,v); return ok and type(n)=="string" and value(n) or value(v) end
local observer,scope=__civmcp_diplomacy,observed(currentScope)
if ContextPtr:GetID()~="DiplomacyActionView" or not observer or observer.nonce~={json.dumps(nonce)} then emit("diplomacy_observation: owner=UNKNOWN reason=OWNER_OR_CONTEXT"); return end
if not scope or scope~={json.dumps(scope)} or observer.scope~=scope then emit("diplomacy_observation: owner=MATCHED world=UNKNOWN reason=WORLD_CHANGED"); return end
local trade=observer.trade; if not trade or trade.token~={json.dumps(token)} then emit("diplomacy_observation: owner=MATCHED world=MATCHED session=UNKNOWN reason=ATTEMPT_CHANGED"); return end
local sid,me=trade.sid,Game.GetLocalPlayer(); local info=sid and DiplomacyManager.GetSessionInfo(sid)
if type(sid)~="number" or sid~={"nil" if sid is None else int(sid)} or DiplomacyManager.FindOpenSessionID(me,trade.target)~=sid or not samePair(info,me,trade.target) then emit("diplomacy_observation: owner=MATCHED world=MATCHED session=UNKNOWN reason=SESSION_NOT_CURRENT"); return end
emit("diplomacy_observation: owner=MATCHED world=MATCHED session=MATCHED nonce="..value(observer.nonce).." world="..value(scope).." session_id="..value(sid).." expected_action="..action(trade.action).." after_seq="..value(trade.afterSeq).." response_recorded="..tostring(trade.response~=nil).." response_current="..tostring(trade.response~=nil and observer.records[sid]==trade.response).." accepted_seq="..value(trade.response and trade.response.seq))
local ev,acc,inc=trade.latestEvent,observer.records[sid],trade.latestIncoming
if not ev then emit("diplomacy_statement: statement=NONE") else local k=ev.variant; emit("diplomacy_statement: event_seq="..value(ev.seq).." statement_seq="..value(ev.acceptedSeq).." filter="..value(ev.filter).." expected_at_event="..action(ev.expected).." event_from="..value(ev.from).." event_to="..value(ev.to).." k_from="..value(k.FromPlayer).." session_id="..value(k.SessionID).." subtype="..key(k.StatementSubType).." subtype_raw="..value(k.StatementSubType).." responding_action="..action(k.RespondingToDealAction).." deal_action="..action(k.DealAction).." response_type="..value(k.ResponseType)) end
if acc then local k=acc.variant; emit("diplomacy_accepted_statement: statement_seq="..value(acc.seq).." subtype="..key(k.StatementSubType).." responding_action="..action(k.RespondingToDealAction).." deal_action="..action(k.DealAction).." response_type="..value(k.ResponseType)) end
if not inc then emit("diplomacy_incoming: event=NONE") else emit("diplomacy_incoming: event_seq="..value(inc.seq).." event_from="..value(inc.from).." event_to="..value(inc.to).." session_id="..value(inc.sid).." deal_action="..action(inc.action).." diagnostic_only=true") end
print("{SENTINEL}")
'''


def _incoming_guard(scope: str, target: int, sid: int, *, final: bool = False) -> str:
    return _scope(safe=True) + f'''local me,target,sid,observedScope=Game.GetLocalPlayer(),{int(target)},{int(sid)},observed(currentScope); print("INCOMING_WORLD|"..(observedScope or "UNKNOWN"))
local function ready()
 if not observedScope or observedScope~={json.dumps(scope)} or ContextPtr:GetID()~="DiplomacyDealView" or ContextPtr:IsHidden() then return false end
 local lp,op,root,conv=g_LocalPlayer or ms_LocalPlayer,g_OtherPlayer or ms_OtherPlayer,ContextPtr:LookUpControl("/InGame/DiplomacyActionView"),ContextPtr:LookUpControl("/InGame/DiplomacyActionView/ConversationContainer")
 if not root or not conv or (root:IsHidden()==false and conv:IsHidden()==false) or ms_OtherPlayerID~=target or ms_InitiatedByPlayerID~=target or {'type(ms_bIsDemand)~="boolean"' if final else 'ms_bIsDemand~=false'} or not lp or lp:GetID()~=me or not op or op:GetID()~=target or DiplomacyManager.FindOpenSessionID(me,target)~=sid or DiplomacyManager.HasQueuedSession(me)~=false then return false end
 local info=DiplomacyManager.GetSessionInfo(sid); return info and info.FromPlayer==target and info.ToPlayer==me and type(Players[target].IsHuman)=="function" and Players[target]:IsHuman()==false and DealManager.HasPendingDeal(me,target)==false
end
local ok,isReady=pcall(ready); if not ok or not isReady then print("INCOMING|NOT_READY"); return end
'''


def build_incoming_quote(scope: str, target: int, sid: int, *, final: bool = False) -> str:
    return _incoming_guard(scope, target, sid, final=final) + _fingerprint() + '''print("INCOMING_DEMAND|"..tostring(ms_bIsDemand))
local orig,curr=DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target),DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
local a,b=fingerprint(orig),fingerprint(curr)
local ok,phase=pcall(function()
 if not a or not b or orig:GetItemCount()==0 or curr:GetItemCount()==0 or curr:Validate()~=DealValidationResult.VALID or curr:IsValid()~=true then return nil end
 if fingerprint(DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target))~=a or fingerprint(DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target))~=b then return nil end
 if a~=b or DealManager.AreWorkingDealsEqual(me,target)~=true then return "EDITED_UNSENT" end
 if Controls.AcceptDeal:IsHidden()==false and Controls.AcceptDeal:IsDisabled()==false then return "ACCEPTABLE" end; return "EVALUATION_UNAVAILABLE"
end)
if not ok or not phase then print("INCOMING|UNKNOWN"); return end
print("INCOMING_SCOPE|"..currentScope()); print("INCOMING_SESSION|"..sid.."|"..target); print("INCOMING_PHASE|"..phase); print("INCOMING_ORIGINAL|"..a); print("INCOMING_CURRENT|"..b)
'''


def build_incoming_revision(nonce: str) -> str:
    return _observer(nonce, incoming=True) + 'print("INCOMING_REVISION|"..observer.seq)\n'


def build_incoming_arm(nonce: str, token: str, target: int, sid: int, action: str, revision: int) -> str:
    return _observer(nonce, incoming=True) + f'''local target,sid,me={int(target)},{int(sid)},Game.GetLocalPlayer(); local info=DiplomacyManager.GetSessionInfo(sid)
if observer.seq~={int(revision)} or not info or info.FromPlayer~=target or info.ToPlayer~=me or DiplomacyManager.FindOpenSessionID(me,target)~=sid or (observer.trade and not observer.trade.finished) or type(DealProposalAction.{action})~="number" then print("INCOMING|NOT_ARMED"); return end
observer.trade={{token={json.dumps(token)},target=target,sid=sid,action=DealProposalAction.{action},afterSeq=observer.seq,incoming=true}}; print("INCOMING|ARMED")
'''


def build_incoming_send(scope: str, target: int, sid: int, token: str, original: str, current: str, phase: str, edits: dict, action: str) -> str:
    changes = ",".join(f'{{owner={"me" if k.startswith("our_") else "target"},perTurn={str(k.endswith("gpt")).lower()},amount={v}}}' for k, v in edits.items())
    return _incoming_guard(scope, target, sid) + _refuse_final("INCOMING") + _fingerprint() + f'''local token={json.dumps(token)}; if __civmcp_incoming and __civmcp_incoming.token==token then print("INCOMING|ALREADY_ENTERED"); return end
local orig,curr,ph=DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target),DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target),nil
local readable=pcall(function() if fingerprint(orig)~=fingerprint(curr) or DealManager.AreWorkingDealsEqual(me,target)~=true then ph="EDITED_UNSENT" elseif Controls.AcceptDeal:IsHidden()==false and Controls.AcceptDeal:IsDisabled()==false then ph="ACCEPTABLE" else ph="EVALUATION_UNAVAILABLE" end end)
if not readable or ph~={json.dumps(phase)} or fingerprint(orig)~={json.dumps(original)} or fingerprint(curr)~={json.dumps(current)} then print("INCOMING|NOT_SUBMITTED|QUOTE_CHANGED"); return end
local changes={{{changes}}}
local valid,expected=pcall(function()
 local amounts={{}}
 for _,c in ipairs(changes) do
  local cnt=0; for item in curr:Items() do if item:GetType()==DealItemTypes.GOLD and item:GetFromPlayerID()==c.owner and (item:GetDuration()>0)==c.perTurn then cnt=cnt+1; c.item=item end end
  if cnt~=1 then error("GOLD_ENTRY_ABSENT_OR_AMBIGUOUS") end; if c.item:IsLocked()~=false then error("GOLD_ENTRY_LOCKED") end
  local mx=c.item:GetMaxAmount(); if type(mx)~="number" or not (mx>=c.amount and mx<math.huge) then error("GOLD_AMOUNT_UNAVAILABLE") end
  c.previous=c.item:GetAmount(); if type(c.previous)~="number" or not (c.previous>=0 and c.previous<math.huge) or c.previous~=math.floor(c.previous) then error("ORIGINAL_GOLD_UNAVAILABLE") end
  amounts[c.owner]=amounts[c.owner] or {{}}; amounts[c.owner][c.perTurn]=c.amount
 end
 local sig=fingerprint(curr,amounts); if sig==nil then error("EXPECTED_TERMS_UNAVAILABLE") end; return sig
end)
if not valid then print("INCOMING|NOT_SUBMITTED|GOLD_ENTRY_UNAVAILABLE"); return end
local function sameSession() return currentScope()=={json.dumps(scope)} and ready() end
local receipt={{token=token,sid=sid,target=target,sent=false}}; __civmcp_incoming=receipt
local prepared,proposal=pcall(function()
 for _,c in ipairs(changes) do if not sameSession() then error("SESSION_CHANGED") end; c.item:SetAmount(c.amount) end
 if curr:Validate()~=DealValidationResult.VALID or curr:IsValid()~=true then error("INVALID_TERMS") end; if not sameSession() then error("SESSION_CHANGED") end
 local sig=fingerprint(DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)); if sig~=expected then error("EDITED_TERMS_UNVERIFIED") end; return sig
end)
if not prepared then
 local checked,restored=pcall(function()
  local okAll=true; for _,c in ipairs(changes) do if not sameSession() then return false end; if not pcall(function() c.item:SetAmount(c.previous) end) then okAll=false end end
  return okAll and sameSession() and fingerprint(DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target))=={json.dumps(current)} and fingerprint(DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target))=={json.dumps(original)}
 end)
 if checked and restored then receipt.zero=true; print("INCOMING|NOT_SUBMITTED|INVALID_TERMS") else print("INCOMING|UNKNOWN|DRAFT_CHANGED") end; return
end
receipt.proposal,receipt.sent=proposal,true; DealManager.SendWorkingDeal(DealProposalAction.{action},me,target); print("INCOMING|SENT"); print("INCOMING_PROPOSAL|"..receipt.proposal)
'''


def build_incoming_receipt(scope: str, target: int, sid: int, token: str) -> str:
    return _incoming_guard(scope, target, sid) + LUA_TOKEN_RECEIPT + f'local r=receiptToken(__civmcp_incoming,{json.dumps(token)}); if not r or r.sid~=sid or r.target~=target then print("INCOMING_RECEIPT|UNKNOWN"); return end\nif r.zero==true and r.sent==false then print("INCOMING_RECEIPT|ZERO"); return end\nif r.sent~=true or not r.proposal then print("INCOMING_RECEIPT|UNKNOWN"); return end\nprint("INCOMING_RECEIPT|SENT"); print("INCOMING_PROPOSAL|"..r.proposal)\n'

def build_incoming_finish(nonce: str, token: str, *, zero: bool = False) -> str:
    guard = "trade.response==nil" if zero else "trade.response~=nil and observer.records[trade.sid]==trade.response"
    return _trade(nonce, token, incoming=True) + f'if not trade.incoming or not ({guard}) then print("INCOMING_FINISH|UNKNOWN"); return end; trade.finished=true; print("INCOMING_FINISH|CONFIRMED")\n'

def build_incoming_final_send(scope: str, target: int, sid: int, token: str, original: str, current: str, accept: bool, *, demand: bool = False) -> str:
    action, acc_s, dem_s = ("ACCEPTED" if accept else "REJECTED"), str(accept).lower(), str(demand).lower()
    return _incoming_guard(scope, target, sid, final=True) + _refuse_final("INCOMING") + _fingerprint() + f'''if ms_bIsDemand~={dem_s} then print("INCOMING|NOT_SUBMITTED|KIND_CHANGED");return end; local token={json.dumps(token)}; if __civmcp_incoming and __civmcp_incoming.token==token then print("INCOMING_FINAL|ALREADY_ENTERED");return end
local orig,curr=DealManager.GetWorkingDeal(DealDirection.INCOMING,me,target),DealManager.GetWorkingDeal(DealDirection.OUTGOING,me,target)
if fingerprint(orig)~={json.dumps(original)} or fingerprint(curr)~={json.dumps(current)} then print("INCOMING|NOT_SUBMITTED|QUOTE_CHANGED");return end
if {acc_s} and (fingerprint(orig)~=fingerprint(curr) or DealManager.AreWorkingDealsEqual(me,target)~=true or Controls.AcceptDeal:IsHidden()~=false or Controls.AcceptDeal:IsDisabled()~=false) then print("INCOMING|NOT_SUBMITTED|NOT_ACCEPTABLE");return end
local r={{token=token,sid=sid,target=target,action="{action}",demand={dem_s},original={json.dumps(original)},current={json.dumps(current)},entered=true}}; __civmcp_incoming=r
local res=DealManager.SendWorkingDeal(DealProposalAction.{action},me,target); r.returned=true; if res==false then r.refused=true;print("INCOMING_FINAL|UNKNOWN");return end
if not {acc_s} then r.closeEntered=true; local closed=DiplomacyManager.CloseSession(sid); r.closeReturned=true; if closed==false then r.refused=true end end; print("INCOMING_FINAL|REQUESTED")
'''

def build_incoming_final_receipt(scope: str, target: int, sid: int, token: str, action: str, *, original: str, current: str, demand: bool = False) -> str:
    return _scope(safe=True) + LUA_TOKEN_RECEIPT + f'''local world=observed(currentScope); if world then print("INCOMING_WORLD|"..world) end; if not world or world~={json.dumps(scope)} or ContextPtr:GetID()~="DiplomacyDealView" then return end
local r=receiptToken(__civmcp_incoming,{json.dumps(token)})
if r and r.target=={target} and r.sid=={sid} and r.action=={json.dumps(action)} and r.original=={json.dumps(original)} and r.current=={json.dumps(current)} and r.demand=={str(demand).lower()} and r.entered==true and r.returned==true and not r.refused and (r.action=="ACCEPTED" or r.closeEntered==true and r.closeReturned==true) then print("INCOMING_FINAL_RECEIPT|ENTERED") end
'''

def build_incoming_final_confirmation(nonce: str, token: str, action: str, *, demand: bool = False) -> str:
    stmt = "MAKE_DEMAND" if demand else "MAKE_DEAL"
    return _trade(nonce, token, incoming=True) + f'''if not trade.incoming or trade.action~=DealProposalAction.{action} then return end; local complete=false
if trade.action==DealProposalAction.REJECTED then complete=trade.closed==true and DiplomacyManager.FindOpenSessionID(me,target)~=trade.sid and DiplomacyManager.HasQueuedSession(me)==false and DealManager.HasPendingDeal(me,target)==false
else
 local record,info=observer.records[trade.sid],DiplomacyManager.GetSessionInfo(trade.sid)
 if record and not record.closed and record.sid==trade.sid and record.other==target and record.from==target and record.to==me and record.seq>trade.afterSeq and DiplomacyManager.FindOpenSessionID(me,target)==trade.sid and info and info.FromPlayer==target and info.ToPlayer==me and DealManager.HasPendingDeal(me,target)==false then
  local k=record.variant; complete=DiplomacyManager.GetKeyName(k.StatementType)=="{stmt}" and DiplomacyManager.GetKeyName(k.StatementSubType)=="HUMAN_ACCEPT_DEAL" and k.FromPlayer==target and k.RespondingToDealAction==0 and k.DealAction==0
 end
end
if complete then trade.finished=true;print("INCOMING_FINAL|CONFIRMED") else print("INCOMING_FINAL|WAITING") end
'''
