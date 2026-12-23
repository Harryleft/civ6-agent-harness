from __future__ import annotations

import json
import re
import uuid

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, SENTINEL, _bail
from civ_mcp.lua._json_wire import LUA_JSON, decode_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_INT, end_lua
from civ_mcp.lua.congress_metrics import CONGRESS_METRICS_LUA, parse_numeric_review
from civ_mcp.lua.congress_review import BALLOT_REVIEW_LUA, parse_ballot_review, parse_review_facts
from civ_mcp.lua.models import CongressProposal, CongressResolution, WorldCongressStatus


def _proposal_eligibility_lua() -> str:
    return LUA_INT + """local function voteCosts(costs)
    if type(costs)~="table" or not integer(costs.MaxVotes) or costs.MaxVotes<1 then return nil end
    local prev,snapshot=0,{MaxVotes=costs.MaxVotes}
    for i=0,costs.MaxVotes-1 do
        local v=costs[i]; if not integer(v) or v<prev then return nil end
        prev=v; snapshot[i]=v
    end
    return snapshot
end
local function nativeVoteCosts(wc,player) local ok,c=pcall(function() return wc:GetVotesandFavorCost(player) end); return ok and voteCosts(c) or nil end
local function hasEligibleProposals(proposals)
    if type(proposals)~="table" or (proposals.Proposals~=nil and type(proposals.Proposals)~="table") then return nil,"Proposal status unknown" end
    local rows,keys,nativePairs,hasChoices,wc={},{},{},false,Game.GetWorldCongress()
    for pType,cat in pairs(proposals.Proposals or {}) do
        if not GameInfo.ProposalTypes[pType] or type(cat)~="table" or type(cat.ProposalsOfType)~="table" then return nil,"Proposal category unknown" end
        for _,p in pairs(cat.ProposalsOfType) do
            if type(p)~="table" or (p.Disabled~=nil and type(p.Disabled)~="boolean") then return nil,"Proposal eligibility unknown" end
            if type(p.TypeName)~="string" or not p.TypeName:find("%S") or p.TypeName:find("; ",1,true) or p.TypeName:find("[|%z\\1-\\31\\127]") or (p.Type~=nil and not integer(p.Type)) or not integer(p.Target) or (p.Sender~=nil and not integer(p.Sender)) or type(p.Name)~="string" or type(p.Description)~="string" then return nil,"Proposal identity or description unknown" end
            local key=p.TypeName.."_"..p.Target.."_"..(p.Sender~=nil and p.Sender or "NONE")
            if keys[key] then return nil,"Duplicate proposal key" end; keys[key]=true
            local blocker,pBlocker=nil,nil
            if p.VotingRestriction then blocker=GameInfo.VotingBlockers[p.VotingRestriction]; if not blocker or type(blocker.NoUpvote)~="boolean" or type(blocker.NoDownvote)~="boolean" then return nil,"Proposal voting restriction unknown" end end
            if p.ProposalBlockerType then pBlocker=GameInfo.ProposalBlockers and GameInfo.ProposalBlockers[p.ProposalBlockerType]; if not pBlocker then return nil,"Proposal blocker unknown" end end
            local costs=cat.FavorCost; if costs==nil then costs=nativeVoteCosts(wc,Game.GetLocalPlayer()) end; costs=voteCosts(costs)
            if not costs then return nil,"Proposal category costs unknown" end
            local up,down=not p.Disabled and not (blocker and blocker.NoUpvote),not p.Disabled and not (blocker and blocker.NoDownvote)
            local eligible=up or down
            if eligible then local pair=tostring(p.Sender)..":"..p.Target; if nativePairs[pair] then return nil,"Ambiguous native proposal identity" end; nativePairs[pair]=true; hasChoices=true end
            local def=GameInfo.ProposalTypes[pType]; local catName=def.Name and Locale.Lookup(def.Name) or def.ProposalType or tostring(pType)
            rows[#rows+1]={key=key,category=tostring(pType),category_name=catName,data=p,costs=costs,eligible=eligible,up=up,down=down,
                reason=pBlocker and pBlocker.Description or (blocker and blocker.Description) or (p.Disabled and "Disabled" or (not eligible and "Both vote directions blocked" or ""))}
        end
    end
    table.sort(rows,function(a,b) return a.key<b.key end); return hasChoices,nil,rows
end
"""


# The native table mixes a Stage field with a one-based resolution array.
# A hole would silently truncate ipairs while the voter used to see later rows.
_RESOLUTION_CHOICES = LUA_DENSE_LEN + r"""
local function playerSlot(raw)
    if type(raw)=="string" and not raw:match("^%d+$") then return nil end
    local n=tonumber(raw)
    if integer(n) and n>=0 and n<64 then return n end
end
local function resolutionChoices(rows)
    if type(rows)~="table" then return nil end
    local count,byHash=0,{}
    for k,r in pairs(rows) do if k~="Stage" then
        if not integer(k) or k<1 or type(r)~="table" or not integer(r.Type) then return nil end
        local hash=tostring(r.Type)
        if byHash[hash] then return nil end
        byHash[hash]=r; count=count+1
        local targets=r.PossibleTargets
        if targets~=nil then
            if not _denseLen(targets) then return nil end
            local seen={}
            for _,raw in ipairs(targets) do
                local key=raw
                if r.TargetType=="PlayerType" then key=playerSlot(raw)
                elseif not integer(raw) and (type(raw)~="string" or not raw:find("%S")) then return nil end
                if key==nil or seen[tostring(key)] then return nil end
                seen[tostring(key)]=true
            end
        end
    end end
    for i=1,count do if rows[i]==nil then return nil end end
    return byHash
end
"""


def _native_stage_lua() -> str:
    return """local function congressStage(seg,inSession)
    if type(inSession)~="boolean" then return "UNKNOWN" end
    if seg==DB.MakeHash("TURNSEG_WORLDCONGRESS_1") then return "STAGE1" end
    if seg==DB.MakeHash("TURNSEG_WORLDCONGRESS_2") then return "STAGE2" end
    if seg==DB.MakeHash("TURNSEG_WORLDCONGRESS_RESOLUTION") then return "RESOLUTION" end
    return inSession and "UNKNOWN" or "NONE"
end
"""


def build_congress_phase_query(*, sentinel: bool = True) -> str:
    return _native_stage_lua() + _congress_phase_rows_lua(sentinel=sentinel)


def _plan_matches_lua(expected: str) -> str:
    return LUA_DENSE_LEN + f"""
local function matchingPlan(votes)
 local expected={expected}
 if _denseLen(votes)~=#expected then return false end
 for i,v in ipairs(expected) do
  local seen=votes[i]
  if type(seen)~="table" or seen.kind~=v.kind or seen.key~=v.key or seen.hash~=v.hash
   or seen.o~=v.o or seen.t~=v.t or seen.v~=v.v then return false end
 end
 return true
end
"""


def build_congress_receipt(kind: str, token: str, votes: list[dict] | None = None) -> str:
    check = _plan_matches_lua(encode_vote_preferences(votes)) if votes is not None else ""
    guard = " and matchingPlan(q.votes)" if votes is not None else ""
    record = "__civmcp_wc_open" if kind == "open" else "__civmcp_wc_request"
    return check + _native_stage_lua() + (LUA_GAME_TERMINAL if kind == "open" else "") + end_lua(f'''local me=Game.GetLocalPlayer(); local civ,seed,turn,wc=PlayerConfigurations[me]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn(),Game.GetWorldCongress()
local q={record}
local session=wc and wc:IsInSession()
if wc==nil and not q then session=false end
local stage=congressStage(Game.GetCurrentTurnSegment(),session)
local function decimal(n) if type(n)=="number" and n%1==0 then return string.format("%.0f",n) end; return "" end
print("WC_SCOPE|"..me.."|"..civ.."|"..decimal(seed).."|"..decimal(turn).."|"..stage)
if q and q.token=="{token}"{guard} then
 local same,state=q.owner==me and q.civ==civ and q.seed==seed,q.state
 if not same or turn<q.turn then state="STALE"
 elseif type(session)~="boolean" then state="UNKNOWN"
 elseif q.state=="FAILED" then
  -- A damaged status must never turn an entered vote into a safe retry.
  if q.entered~=false or q.continued~=nil then state="UNKNOWN" end
 elseif "{kind}"=="open" then
  local intro,popup=ContextPtr:LookUpControl("/InGame/WorldCongressIntro"),ContextPtr:LookUpControl("/InGame/WorldCongressPopup")
  if turn~=q.turn or stage~=q.stage then state="STALE" elseif session and popup and intro
     and popup:IsVisible()==true and intro:IsVisible()==false and not gameTerminal(me)
     and GameConfiguration.IsPaused()==false and type(q.entered)=="boolean" then
       state=q.entered and "OPENED" or "ALREADY_OPEN"
  else state="REQUESTED" end
 elseif q.state=="FINISHED" then state="UNKNOWN" -- Derived only from the next native segment.
 elseif q.state=="CONTINUE_REQUESTED" and q.continued==true and turn<=q.turn+1 and (
    (session and q.stage=="STAGE1" and (stage=="STAGE2" or stage=="RESOLUTION"))
    or (session and q.stage=="STAGE2" and stage=="RESOLUTION")
    or (not session and stage=="NONE")) then state="FINISHED"
 elseif turn~=q.turn then state="STALE" end
 print("WC_RECEIPT|"..q.token.."|"..state.."|"..q.stage.."|"..q.turn.."|"..(q.summary or ""))
end''')


def build_congress_scope_guard(world: tuple[str, str, str], turn: int, stage: str) -> str:
    owner, civ, seed = world
    return _native_stage_lua() + f'''local scopeWC=Game.GetWorldCongress()
if Game.GetLocalPlayer()~={int(owner)} or PlayerConfigurations[{int(owner)}]:GetCivilizationTypeName()~={json.dumps(civ)} or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~={int(seed)} or Game.GetCurrentGameTurn()~={turn} or congressStage(Game.GetCurrentTurnSegment(),scopeWC and scopeWC:IsInSession())~={json.dumps(stage)} then
 print("ERR:WC_SCOPE_REFUSED|World or stage changed before entry; no request submitted."); print("{SENTINEL}"); return end
do
{LUA_GAME_TERMINAL}
local known,finished=pcall(gameTerminal,{int(owner)})
if not known or finished then
 print("ERR:WC_SCOPE_REFUSED|"..(known and "GAME_OVER" or "GAME_OUTCOME_UNKNOWN").." before Congress entry.")
 print("{SENTINEL}"); return
end
end
'''


def build_hotseat_congress_handoff(token: str, world: tuple[str, str, str], turn: int,
                                   stage: str, votes: list[dict]) -> str:
    owner, civ, seed = world
    return _native_stage_lua() + _plan_matches_lua(encode_vote_preferences(votes)) + end_lua(f'''local q,me,now=__civmcp_wc_request,Game.GetLocalPlayer(),Game.GetCurrentGameTurn()
if q and q.token=={json.dumps(token)} then
 local seedOK,s=pcall(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") end)
 local civOK,c=pcall(function() return PlayerConfigurations[{int(owner)}]:GetCivilizationTypeName() end)
 if (seedOK and type(s)=="number" and s~={int(seed)}) or (civOK and type(c)=="string" and c~={json.dumps(civ)}) then q.handoff_invalidated=true end
end
local wc=Game.GetWorldCongress()
local session=wc and wc:IsInSession()
local phase=congressStage(Game.GetCurrentTurnSegment(),session)
local finished=now=={turn}+1 and session==false and phase=="NONE"
if not q or q.token~={json.dumps(token)} or q.handoff_invalidated or q.owner~={int(owner)}
   or q.civ~={json.dumps(civ)} or q.seed~={int(seed)} or q.turn~={turn}
   or q.state~="CONTINUE_REQUESTED" or q.continued~=true or not matchingPlan(q.votes)
   or (q.stage~="STAGE1" and q.stage~="STAGE2") or ({json.dumps(stage)}~="NONE" and q.stage~={json.dumps(stage)})
   or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~=q.seed
   or PlayerConfigurations[q.owner]:GetCivilizationTypeName()~=q.civ then print("{SENTINEL}");return end
if (finished or (now==q.turn and session==true and phase==q.stage))
   and GameConfiguration.IsHotseat()==true and me~=q.owner and Players[q.owner]:IsHuman()==true
   and Players[me]:IsHuman()==true and Players[me]:IsTurnActive()==true and GameConfiguration.IsPaused()==true then
 print("WC_HANDOFF_ALLOCATION|"..(q.summary or ""))
 print("HS_HANDOFF|from:"..q.owner.."|to:"..me.."|turn:"..now.."|both_human:true|via:WORLD_CONGRESS|token:"..q.token..(finished and "|stage_finished:true" or ""))
end''')


def _congress_phase_rows_lua(*, sentinel: bool) -> str:
    ending = f'\nprint("{SENTINEL}")' if sentinel else ""
    return f"""local phaseMe,phaseWC=Game.GetLocalPlayer(),Game.GetWorldCongress()
local phaseSession,phaseSegment=phaseWC and phaseWC:IsInSession(),Game.GetCurrentTurnSegment()
if phaseWC==nil and not __civmcp_wc_request then phaseSession=false end
local phaseStage,phaseReceipt,phaseQ=congressStage(phaseSegment,phaseSession),"NONE",__civmcp_wc_request
if phaseQ then
    local same=phaseQ.owner==phaseMe and phaseQ.civ==PlayerConfigurations[phaseMe]:GetCivilizationTypeName() and phaseQ.seed==GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")
    local turn=Game.GetCurrentGameTurn()
    local continued=phaseQ.state=="CONTINUE_REQUESTED" and phaseQ.continued==true
    if same and phaseSession==false and phaseStage=="NONE" and continued and turn>=phaseQ.turn and turn<=phaseQ.turn+1 then phaseReceipt="FINISHED"
    elseif same and phaseQ.turn==turn and (phaseQ.stage==phaseStage or phaseQ.state=="REGISTERED") then phaseReceipt=phaseQ.state
    elseif phaseSession and not (same and continued and turn>phaseQ.turn+1) then phaseReceipt="STALE" end
end
if phaseQ and phaseQ.summary and phaseReceipt~="NONE" and phaseReceipt~="STALE" then print("WC_ALLOCATION|"..phaseQ.summary) end
print("WC_PHASE|"..tostring(phaseSession).."|"..phaseStage.."|"..Game.GetCurrentGameTurn().."|"..phaseReceipt.."|"..tostring(phaseSegment)){ending}
"""


def parse_congress_phase(lines: list[str]) -> tuple[bool, str, int, str]:
    rows = [line.split("|") for line in lines if line.startswith("WC_PHASE|")]
    if len(rows) != 1 or len(rows[0]) not in (5, 6): raise ValueError("World Congress native phase is unknown")
    _, session, stage, turn, receipt, *_ = rows[0]
    if (session not in ("true", "false") or stage not in ("NONE", "STAGE1", "STAGE2", "RESOLUTION", "UNKNOWN")
            or receipt not in ("NONE", "REGISTERED", "VOTES_REQUESTED", "SUBMIT_REQUESTED", "CONTINUE_REQUESTED", "FINISHED", "FAILED", "STALE")):
        raise ValueError("World Congress native phase is malformed")
    if session == "true" and stage == "NONE":
        raise ValueError("Active World Congress cannot have an inactive stage")
    # These two receipts are produced only by the corresponding branches
    # of _congress_phase_rows_lua, even when the segment lags the session.
    if ((receipt == "FINISHED" and (session != "false" or stage != "NONE"))
            or (receipt == "STALE" and session != "true")):
        raise ValueError("World Congress receipt contradicts the session")
    if not turn.isascii() or not turn.isdecimal():
        raise ValueError("Invalid World Congress phase turn")
    return session == "true", stage, int(turn), receipt


def build_open_world_congress(*, token: str | None = None) -> str:
    token = token or uuid.uuid4().hex
    return end_lua(f"""local me=Game.GetLocalPlayer(); local civ,seed,turn,segment,wc=PlayerConfigurations[me]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn(),Game.GetCurrentTurnSegment(),Game.GetWorldCongress()
{_native_stage_lua()}
local stage=congressStage(segment,wc and wc:IsInSession())
if not wc or wc:IsInSession()~=true or (stage~="STAGE1" and stage~="STAGE2") then {_bail("ERR:WC_OPEN_UNAVAILABLE|No verified native voting stage; no start event sent.")} end
local submitted=__civmcp_wc_request
if submitted then
    local same=submitted.owner==me and submitted.civ==civ and submitted.seed==seed and submitted.turn==turn and submitted.stage==stage
    if (same and submitted.state~="REGISTERED" and submitted.state~="FAILED") or (not same and submitted.state~="CONTINUE_REQUESTED" and submitted.state~="FAILED") then
        {_bail("ERR:OUTCOME_UNKNOWN|Congress request already submitted, continued, or stale; no start event sent.")}
    end
end
local intro,popup=ContextPtr:LookUpControl("/InGame/WorldCongressIntro"),ContextPtr:LookUpControl("/InGame/WorldCongressPopup")
if not intro or not popup then {_bail("ERR:WC_OPEN_REFUSED|Congress UI context missing; no start event sent.")} end
local prior=__civmcp_wc_open
local sameOpen=prior and prior.owner==me and prior.civ==civ and prior.seed==seed and prior.turn==turn and prior.stage==stage and prior.state~="FAILED"
if prior and not sameOpen and prior.state~="OPENED" and prior.state~="FAILED" then {_bail("ERR:OUTCOME_UNKNOWN|Previous congress start remains unknown; no start event resent.")} end
{LUA_GAME_TERMINAL}
local function canOpen()
    local active=Game.GetWorldCongress()
    local ok,over=pcall(gameTerminal,me)
    return ok and not over and active and active:IsInSession()==true and GameConfiguration.IsPaused()==false
        and Game.GetLocalPlayer()==me and PlayerConfigurations[me]:GetCivilizationTypeName()==civ
        and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==seed and Game.GetCurrentGameTurn()==turn
        and Game.GetCurrentTurnSegment()==segment and __civmcp_wc_request==submitted
end
if popup:IsVisible()==true and intro:IsVisible()==false and canOpen() then
    __civmcp_wc_open={{token="{token}",owner=me,civ=civ,seed=seed,turn=turn,stage=stage,state="OPENED",entered=false}}
    print("OK:WC_VOTING_ALREADY_OPEN|stage:"..stage.."|turn:"..turn); print("{SENTINEL}"); return
end
if sameOpen then {_bail("ERR:OUTCOME_UNKNOWN|Congress start already requested but voting UI is not confirmed; no start event resent.")} end
if intro:IsVisible()~=true or popup:IsVisible()~=false then {_bail("ERR:WC_OPEN_REFUSED|Congress Intro visibility is ambiguous; no start event sent.")} end
{LUA_INT}{_RESOLUTION_CHOICES}
local hasChoices=false
if stage=="STAGE1" then
    local ress=wc:GetResolutions(me); if not resolutionChoices(ress) then {_bail("ERR:WC_CHOICES_UNKNOWN|Resolution status unknown; no start event sent.")} end
    for k,r in pairs(ress) do if type(k)=="number" then
        if type(r)~="table" or not GameInfo.Resolutions[r.Type] then {_bail("ERR:WC_CHOICES_UNKNOWN|Resolution choice unknown; no start event sent.")} end; hasChoices=true
    end end
end
{_proposal_eligibility_lua()}
local eligibleProposals,proposalError=hasEligibleProposals(wc:GetProposals(me))
if eligibleProposals==nil then print("ERR:WC_CHOICES_UNKNOWN|"..proposalError.."; no start event sent."); print("{SENTINEL}"); return end
if not (hasChoices or eligibleProposals) then {_bail("ERR:WC_NO_CHOICES|No native voting choices; use an explicit empty vote plan instead of starting the Intro.")} end
local q={{token="{token}",owner=me,civ=civ,seed=seed,turn=turn,stage=stage,state="REQUESTED",entered=false}}; __civmcp_wc_open=q
if intro:IsVisible()~=true or popup:IsVisible()~=false or not canOpen() then
    q.state="FAILED"; {_bail("ERR:WC_OPEN_REFUSED|Congress scope changed; no start event sent.")}
end
-- Dequeue can synchronously switch the native session or open the popup itself.
if UIManager:DequeuePopup(intro)==false or intro:IsVisible()~=false or popup:IsVisible()~=false
   or not canOpen() or __civmcp_wc_open~=q then
    {_bail("ERR:OUTCOME_UNKNOWN|Congress Intro changed during dismissal; no start event sent.")}
end
q.entered=true
LuaEvents.WorldCongressIntro_ShowWorldCongress()
if popup:IsVisible()==true and intro:IsVisible()==false and canOpen() and __civmcp_wc_open==q then
    q.state="OPENED"; print("OK:WC_VOTING_OPEN|stage:"..stage.."|turn:"..turn)
else print("ERR:OUTCOME_UNKNOWN|Congress start requested; voting UI not confirmed. Inspect; do not resend.") end""")


def build_world_congress_query() -> str:
    return LUA_JSON + end_lua(f"""local rows,emit=rowSink()
{_proposal_eligibility_lua()}
{LUA_GAME_TERMINAL}
local me=Game.GetLocalPlayer(); local pDiplo,wc=Players[me]:GetDiplomacy(),Game.GetWorldCongress()
local initialTurn,initialSegment=Game.GetCurrentGameTurn(),Game.GetCurrentTurnSegment()
local initialSeed,initialCiv=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),PlayerConfigurations[me]:GetCivilizationTypeName()
local initialFinal,initialRequest=gameTerminal(me),__civmcp_wc_request
local initialState,initialSummary=initialRequest and initialRequest.state,initialRequest and initialRequest.summary
{_native_stage_lua()}
if not wc then {_bail("ERR:NO_WORLD_CONGRESS|World Congress not available yet")} end
local inSession,meeting,favor,costs=wc:IsInSession(),wc:GetMeetingStatus(),Players[me]:GetFavor(),nativeVoteCosts(wc,me)
local maxVotes,costRows=costs and costs.MaxVotes or 0,{{}}; for i=0,maxVotes-1 do costRows[#costRows+1]=costs[i] end
emit("WC_COST_STATUS",costs and "KNOWN" or "UNKNOWN"); emit("WC_STATUS",inSession,meeting and meeting.TurnsLeft or -1,favor,maxVotes,A(costRows))
{_RESOLUTION_CHOICES}
local function knownPlayer(pid)
    if pid==me then return true end
    local ok,met=pcall(function() return pDiplo:HasMet(pid) end)
    return ok and met==true
end
local ress=wc:GetResolutions(me)
if not inSession or congressStage(Game.GetCurrentTurnSegment(),inSession)=="STAGE1" then
    if not resolutionChoices(ress) then {_bail("ERR:WC_CHOICES_UNKNOWN|Incomplete or ambiguous resolution choices.")} end
    local function resolutionPlayerName(pid)
        if pid and PlayerConfigurations[pid] and knownPlayer(pid) then
            return Locale.Lookup(PlayerConfigurations[pid]:GetCivilizationShortDescription())
        end
        return "Unmet Player"
    end
    local function cleanT(s) return (s:gsub("|","/"):gsub("~","-")) end
    for _,res in ipairs(ress) do
        local rType,gRes=res.Type,nil; for row in GameInfo.Resolutions() do if row.Hash==rType then gRes=row end end
        local typeName,name,targetKind=gRes and gRes.ResolutionType or ("HASH_"..tostring(rType)),gRes and Locale.Lookup(gRes.Name) or "Unknown",gRes and (gRes.TargetKind or "") or ""
        local effectA,effectB=gRes and gRes.Effect1Description and Locale.Lookup(gRes.Effect1Description) or "",gRes and gRes.Effect2Description and Locale.Lookup(gRes.Effect2Description) or ""
        local isPassed,winner,chosen,chosenLabel=false,-1,"",""
        if not inSession then
            isPassed,winner=true,res.Winner or -1
            local lOK,lbl=pcall(function() return res.ChosenLabel end); if lOK and (lbl=="A" or lbl=="B") then chosenLabel=lbl end
            if res.ChosenThing then
                if res.TargetType=="PlayerType" then local pid=tonumber(res.ChosenThing); chosen=resolutionPlayerName(pid)
                else chosen=Locale.Lookup(res.ChosenThing) end
            end
        end
        local targets={{}}
        if res.PossibleTargets then
            local isPlayer=(res.TargetType=="PlayerType")
            for ti,tgt in ipairs(res.PossibleTargets) do
                local tName,tId="",tostring(ti-1)
                if isPlayer then local pid=playerSlot(tgt); tId=tostring(pid); tName=resolutionPlayerName(pid)
                else local ok,r=pcall(Locale.Lookup,tostring(tgt)); tName=(ok and r) and r or tostring(tgt) end
                targets[#targets+1]=tId..":"..tName
            end
        end
        emit("WC_RES",rType,typeName,cleanT(name),targetKind,cleanT(effectA),cleanT(effectB),isPassed,winner,cleanT(chosen),A(targets),chosenLabel)
    end
end
if inSession then
    local eligible,proposalError,proposals; local ok=pcall(function() eligible,proposalError,proposals=hasEligibleProposals(wc:GetProposals(me)) end)
    emit("WC_PROPOSAL_STATUS",ok and eligible~=nil and (eligible and "CHOICES" or "EMPTY") or "UNKNOWN")
    local function clean(v) return tostring(v or ""):gsub("[|%z\\1-\\31\\127]"," ") end
    emit("WC_PROPOSAL_ERROR",(clean(proposalError or (not ok and "Native proposal read failed" or ""))))
    local function playerName(player)
        if player==nil then return "NONE" end; local cfg=PlayerConfigurations[player]; if not cfg then return "Generic target "..tostring(player) end
        if not knownPlayer(player) then return "Unmet player" end; return Locale.Lookup(cfg:GetCivilizationShortDescription())
    end
    for _,row in ipairs(proposals or {{}}) do
        local p,costs=row.data,{{}}; for i=0,row.costs.MaxVotes-1 do costs[#costs+1]=row.costs[i] end; local tName=playerName(p.Target)
        emit("WC_PROP",row.key,clean(row.category),p.TypeName,p.Type,p.Sender,clean(playerName(p.Sender)),p.Target,clean(tName),clean(Locale.Lookup(p.Name,tName)),clean(Locale.Lookup(p.Description,tName)),clean(p.EmergencyType),p.Disabled==true,row.eligible,row.up,row.down,clean(p.VotingRestriction),clean(Locale.Lookup(row.reason)),row.costs.MaxVotes,A(costs),clean(row.category_name),(clean(p.ProposalBlockerType)))
    end
end
print("WC_STATUS|"..encode({{schema_version=2,row_count=#rows,rows=rows}}))
{_congress_phase_rows_lua(sentinel=False)}{CONGRESS_METRICS_LUA}{BALLOT_REVIEW_LUA}
if not inSession then pcall(printBallotReview,wc,me) end
-- GetReview and modifier reads can span a meeting transition. Even
-- the phase and earlier rows in this packet must then be discarded.
local function stableCongress()
 local latest=Game.GetWorldCongress()
 return latest and latest:IsInSession()==inSession and Game.GetCurrentTurnSegment()==initialSegment
    and Players[me]:GetFavor()==favor and gameTerminal(me)==initialFinal
    and PlayerConfigurations[me]:GetCivilizationTypeName()==initialCiv
    and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==initialSeed
    and Game.GetCurrentGameTurn()==initialTurn and Game.GetLocalPlayer()==me
    and __civmcp_wc_request==initialRequest and (not initialRequest or
        (initialRequest.state==initialState and initialRequest.summary==initialSummary))
end
local ok,stable=pcall(stableCongress)
if not ok or not stable then print("ERR:WC_STATE_CHANGED|Congress changed during observation") end""")


def _world_congress_records(lines: list[str]) -> list[list]:
    if error := next((row for row in lines if row.startswith("ERR:")), None):
        raise ValueError(error)
    records = decode_rows([l for l in lines if l == SENTINEL or l.startswith("WC_STATUS|")], "WC_STATUS")
    records.extend(l.split("|") for l in lines if l.startswith("WC_ALLOCATION|"))
    return records


def _parse_vote_allocation(summary: str) -> dict[str, tuple[int, int]]:
    """Check the native allocation independently of whether we still own the plan."""
    *items, total = summary.split("; ")
    budget = re.fullmatch(r"favor=([0-9]+)/([0-9]+)", total)
    spent, choices = 0, {}
    for item in items:
        entry = re.fullmatch(
            r"(resolution:-?[0-9]+|proposal:.+_-?[0-9]+_(?:-?[0-9]+|NONE)) "
            r"option=([12]) votes=(-?[1-9][0-9]*) cost=([0-9]+)", item)
        if not entry or entry[1] in choices:
            raise ValueError("Invalid or duplicate World Congress allocation entry")
        key, option, votes = entry[1], int(entry[2]), int(entry[3])
        if (votes < 0) != (key.startswith("proposal:") and option == 2):
            raise ValueError("Invalid World Congress allocation direction")
        spent += int(entry[4])
        choices[key] = (option, abs(votes))
    if not budget or not spent == int(budget[1]) <= int(budget[2]):
        raise ValueError("Invalid World Congress allocation budget")
    return choices


def _check_prices(limit, prices, known):
    if (type(limit) is not int or not isinstance(prices, list) or limit != len(prices)
            or known != (limit > 0) or any(type(v) is not int or v < 0 for v in prices)
            or any(a > b for a, b in zip(prices, prices[1:]))):
        raise ValueError("Invalid World Congress vote costs")


def parse_world_congress_response(lines: list[str], *, vote_tokens: set[str] | None = None,
                                  vote_requests=None) -> WorldCongressStatus:
    status = WorldCongressStatus(False, -1, 0, 5, [], [], [])
    records = _world_congress_records(lines)
    headers = [r for r in records if r[0] == "WC_STATUS"]
    costs = [r for r in records if r[0] == "WC_COST_STATUS"]
    if (len(headers) != 1 or len(headers[0]) != 6 or type(headers[0][1]) is not bool
            or any(type(v) is not int for v in headers[0][2:5])
            or headers[0][2] < -1 or headers[0][3] < 0
            or costs not in ([["WC_COST_STATUS", "KNOWN"]], [["WC_COST_STATUS", "UNKNOWN"]])):
        raise ValueError("Invalid World Congress status")
    _check_prices(headers[0][4], headers[0][5], costs[0][1] == "KNOWN")
    has_phase = any(l.startswith("WC_PHASE|") for l in lines)
    if has_phase:
        session, status.native_stage, _, status.local_request = parse_congress_phase(lines)
        if session != headers[0][1]:
            raise ValueError("World Congress session changed during observation")
    resolutions, proposals, eligible_pairs = set(), set(), set()
    resolution_types = set()
    status_in_session = headers[0][1]
    proposal_headers = {}
    malformed = False
    for p in records:
        t = p[0]
        if t in ("WC_PROPOSAL_STATUS", "WC_PROPOSAL_ERROR"):
            if t in proposal_headers or not valid_cells(p[1:], "s"):
                raise ValueError("Invalid proposal header")
            proposal_headers[t] = p[1]
        elif t == "WC_COST_STATUS": status.vote_cost_status = p[1]
        elif t == "WC_ALLOCATION":
            if (status.local_request not in ("VOTES_REQUESTED", "SUBMIT_REQUESTED", "CONTINUE_REQUESTED", "FINISHED")
                    or status.vote_allocation
                    or not valid_cells(p[1:], "s") or not p[1].strip()):
                raise ValueError("Unbound or repeated World Congress vote allocation")
            _parse_vote_allocation(p[1])
            status.vote_allocation = p[1]
        elif t == "WC_STATUS":
            status.is_in_session, status.turns_until_next, status.favor, status.max_votes = p[1] is True, int(p[2]), int(p[3]), int(p[4])
            if len(p) > 5: status.favor_costs = [int(v) for v in p[5]]
        elif t == "WC_RES":
            if len(p) != 12 or type(p[1]) is not int or p[1] in resolutions:
                raise ValueError("Invalid or duplicate World Congress resolution")
            if (type(p[7]) is not bool or type(p[8]) is not int or p[11] not in ("", "A", "B")
                    or not all(isinstance(p[i], str) for i in (2, 3, 4, 5, 6, 9)) or not p[2].strip()
                    or not p[3].strip() or p[8] < -1 or p[2] in resolution_types
                    or (p[2].startswith("HASH_") and p[2] != f"HASH_{p[1]}")
                    or (not p[7] and (p[8] != -1 or p[9] or p[11]))
                    or not isinstance(p[10], list) or any(not isinstance(t, str) for t in p[10])):
                raise ValueError("Malformed World Congress outcome or targets")
            if p[7] == status_in_session:
                raise ValueError("World Congress resolution from wrong session")
            if status_in_session and has_phase and status.native_stage != "STAGE1":
                raise ValueError("Resolution choices outside the first voting stage")
            targets = set()
            for index, target in enumerate(p[10]):
                key, sep, label = target.partition(":")
                if not sep or not label.strip() or not key.isascii() or not key.isdecimal() or str(int(key)) != key or key in targets:
                    raise ValueError("Invalid or duplicate resolution target")
                # Player slots can be sparse. Other known kinds use the
                # zero-based ordinal emitted by the native choice reader.
                if (p[4] == "PLAYER" and int(key) >= 64) or (p[4] not in ("", "PLAYER") and int(key) != index):
                    raise ValueError("Resolution target does not match its ballot index")
                targets.add(key)
            resolutions.add(p[1])
            resolution_types.add(p[2])
            status.resolutions.append(CongressResolution(p[2], int(p[1]), p[3], p[4], p[5], p[6], list(p[10]), p[7] is True, int(p[8]), p[9], p[11] if p[11] in ("A", "B") else ""))
        elif t == "WC_PROP":
            if len(p) != 22:
                malformed = True
                continue
            if (not valid_cells(p[1:4], "sss") or not p[3].strip() or "; " in p[3] or any(ord(c) < 32 or c in "|\x7f" for c in p[3])
                    or (p[4] is not None and type(p[4]) is not int)
                    or not valid_cells(p[6:12], "sissss") or not valid_cells(p[16:18] + p[20:], "ssss")):
                raise ValueError("Invalid proposal identity or description")
            _check_prices(p[18], p[19], True)
            if not isinstance(p[1], str) or not p[1] or p[1] in proposals:
                raise ValueError("Invalid or duplicate World Congress proposal")
            if (type(p[7]) is not int or (p[5] is not None and type(p[5]) is not int)
                    or p[1] != f"{p[3]}_{p[7]}_{p[5] if p[5] is not None else 'NONE'}"):
                raise ValueError("Inconsistent World Congress proposal key")
            if (any(type(flag) is not bool for flag in p[12:16]) or p[13] != (p[14] or p[15])
                    or (p[12] and p[13])):
                raise ValueError("Inconsistent World Congress proposal eligibility")
            if p[13]:
                pair = (p[5], p[7])
                if pair in eligible_pairs:
                    raise ValueError("Ambiguous native proposal identity")
                eligible_pairs.add(pair)
            proposals.add(p[1])
            status.proposals.append(CongressProposal(
                proposal_key=p[1], category=p[2], type_name=p[3], proposal_type=p[4], sender_id=p[5],
                sender_name=p[6], target_id=int(p[7]), target_name=p[8], name=p[9], description=p[10],
                emergency_type=p[11], disabled=p[12] is True, eligible=p[13] is True, can_upvote=p[14] is True,
                can_downvote=p[15] is True, voting_restriction=p[16], restriction_reason=p[17], max_votes=int(p[18]),
                favor_costs=[int(v) for v in p[19]], category_name=p[20], proposal_blocker_type=p[21],
            ))
        else:
            raise ValueError("Unknown World Congress row")
    # Header order cannot turn an incomplete proposal set into a voting recommendation.
    if not status.is_in_session:
        if proposal_headers or proposals or malformed:
            raise ValueError("Proposal outside World Congress session")
    elif malformed:
        status.proposal_status, status.proposal_error = "UNKNOWN", "Malformed proposal row"
        status.proposals.clear()
    else:
        state = proposal_headers.get("WC_PROPOSAL_STATUS")
        error = proposal_headers.get("WC_PROPOSAL_ERROR")
        if error is None or (state == "UNKNOWN" and proposals) or (
                state != "UNKNOWN" and (error or state != ("CHOICES" if eligible_pairs else "EMPTY"))):
            raise ValueError("Inconsistent World Congress proposal summary")
        status.proposal_status, status.proposal_error = state, error
    if vote_tokens and not status.is_in_session and status.native_stage == "NONE":
        _attach_review(status, lines, vote_tokens, vote_requests)
    return status


# Mirror the effects emitted by printCongressMetrics. Only a verified
# winning rule can explain a numeric change, even if the delta is exact.
_RULE_METRICS = {
    "WC_RES_DIPLOVICTORY": ("diplomatic_victory_points", (1, 2)),
    "WC_RES_TRADE_TREATY": ("outgoing_trade_capacity", (1,)),
    "WC_RES_WORLD_IDEOLOGY": ("wildcard_slots", (1, 2)),
    "WC_RES_PATRONAGE": ("great_person_points_per_turn", (2,)),
    "WC_RES_MIGRATION_TREATY": ("city_loyalty_per_turn", (1, 2)),
}


def _attach_review(status, lines, tokens, requests):
    # Lua keeps one request per stage. The public facts omit the request
    # token, so reject ambiguous joins before projecting it away.
    by_stage, by_token = {}, {}
    for line in lines:
        tag, *fields = line.split("|", 3)
        if tag not in {"WC_BALLOT", "WC_RULE", "WC_TARGET", "WC_EFFECT", "WC_NUMERIC", "WC_DEBIT"} or len(fields) < 2:
            continue
        token, stage = fields[:2]
        if token in tokens and stage in ("STAGE1", "STAGE2"):
            by_stage.setdefault(stage, set()).add(token)
            by_token.setdefault(token, set()).add(stage)
    bound = {token for token, stages in by_token.items()
             if len(stages) == 1 and all(len(by_stage[s]) == 1 for s in stages)}
    status.vote_review = parse_ballot_review(lines, bound)
    personal = {(v.stage, v.key) for v in status.vote_review if v.kind == "resolution"}
    types = {str(r.resolution_hash): r.resolution_type for r in status.resolutions}
    facts = parse_review_facts(lines, bound)
    outcomes = {str(r.resolution_hash): r for r in status.resolutions}
    for fact in facts:
        if fact.kind != "rule" or fact.status != "ACTIVE":
            continue
        resolution = outcomes.get(fact.key)
        rule = fact.data
        if (not resolution
                or (resolution.chosen_label and resolution.chosen_label != "AB"[rule["option"]-1])
                or (resolution.target_kind and (resolution.target_kind == "PLAYER") != rule["target"].startswith("P:"))
                or (status.turns_until_next >= 0 and rule["turns"] != status.turns_until_next + 1)):
            fact.status, fact.data = "UNKNOWN", {}
    rules = {(f.stage, f.key): f.data for f in facts if f.kind == "rule" and f.status == "ACTIVE"}
    # A discarded rule also cannot contribute a winning-vote point.
    numeric_lines = [line for line in lines if not line.startswith("WC_RULE|")
                     or tuple(line.split("|", 4)[2:4]) in rules]
    for fact in facts + parse_numeric_review(numeric_lines, bound, resolutions={int(k) for k in types}):
        slot = fact.stage, fact.key
        if fact.kind == "target" and slot not in personal:
            continue
        if fact.kind in ("effect", "numeric"):
            rule = rules.get(slot)
            if not rule:
                continue
            name = types.get(fact.key)
            if fact.kind == "effect":
                if name != "WC_RES_BORDER_CONTROL" or rule["option"] != 2 or not rule["target"].startswith("P:"):
                    continue
            else:
                metric, options = _RULE_METRICS.get(name, (None, ()))
                if fact.data["metric"] != metric or rule["option"] not in options:
                    continue
        status.review_facts.append(fact)
    if requests and bound:
        turn = parse_congress_phase(lines)[2]
        for token in bound:
            stage, = by_token[token]
            _check_local_review(status, requests[token], stage, turn, token == next(reversed(requests)))


def _check_local_review(status, request, stage, turn, latest):
    # Lua retains one ballot per stage, but the public allocation header
    # belongs only to the last request. Earlier stages have their own receipt.
    if request.stage not in ("NONE", stage) or not request.turn <= turn <= request.turn + 1:
        raise ValueError("Congress review outside the original voting stage or turn")
    allocation = request.allocation
    if latest and status.local_request == "FINISHED":
        if not status.vote_allocation or (allocation and status.vote_allocation != allocation):
            raise ValueError("Congress allocation changed after submission")
        allocation = status.vote_allocation
    choices = _parse_vote_allocation(allocation) if allocation else {}
    plan = {("proposal:" + v["proposal_key"] if "proposal_key" in v else f"resolution:{v['hash']}"): v
            for v in json.loads(request.intent)}
    if allocation and (list(choices) != list(plan) or any(
            opt != plan[key]["option"] or count > plan[key]["votes"] for key, (opt, count) in choices.items())):
        raise ValueError("Congress allocation differs from the original plan")
    for ballot in status.vote_review:
        if ballot.stage != stage:
            continue
        key = f"{ballot.kind}:{ballot.key}"
        vote = plan.get(key)
        if (not vote or vote["option"] != ballot.expected[0] or vote["votes"] < ballot.expected[1]
                or (allocation and choices[key] != ballot.expected)):
            raise ValueError("Congress review differs from the allocated vote")
        ballot.requested_votes = vote["votes"]
    for fact in status.review_facts:
        if fact.stage != stage or fact.kind != "debit" or not allocation:
            continue
        spent, budget = map(int, allocation.rsplit("favor=", 1)[1].split("/"))
        if fact.data["planned"] != spent or fact.data["before"] not in (None, budget):
            raise ValueError("Congress debit differs from the allocation budget")


def encode_vote_preferences(votes: list[dict]) -> str:
    if not isinstance(votes, list): raise ValueError("World Congress votes must be a list of explicit preferences.")
    entries, seen = [], set()
    for vote in votes:
        if not isinstance(vote, dict): raise ValueError("Each vote must be an object.")
        is_prop = "proposal_key" in vote
        if set(vote) != ({"proposal_key", "option", "votes"} if is_prop else {"hash", "option", "target", "votes"}):
            raise ValueError("Use exactly hash/option/target/votes or proposal_key/option/votes.")
        o, n = vote["option"], vote["votes"]
        if type(o) is not int or o not in (1, 2) or type(n) is not int or not 1 <= n <= 2147483647:
            raise ValueError("option must be 1 or 2 and votes a positive integer.")
        if is_prop:
            key = vote["proposal_key"]
            if (not isinstance(key, str) or "; " in key or not re.fullmatch(r".+_-?[0-9]+_(?:-?[0-9]+|NONE)", key)
                    or any(ord(c) < 32 or c in "|\x7f" for c in key)):
                raise ValueError("proposal_key must be the exact nonempty native key from the query.")
            key.encode("utf-8")
            kind, details = "proposal", ""
        else:
            h, t = vote["hash"], vote["target"]
            if type(h) is not int or not -2147483648 <= h <= 4294967295:
                raise ValueError("hash must be a native 32-bit integer.")
            if not (type(t) is int and 0 <= t <= 2147483647) and not (isinstance(t, str) and t.strip() and not any(ord(c) < 32 for c in t)):
                raise ValueError("target must be a nonnegative integer or a non-empty raw string.")
            if isinstance(t, str):
                t.encode("utf-8")
            key, kind, details = str(h), "resolution", f", hash={h}, t={json.dumps(t, ensure_ascii=False)}"
        if (kind, key) in seen: raise ValueError("Each resolution hash or proposal key must appear only once.")
        seen.add((kind, key))
        entries.append(f'{{kind="{kind}", key={json.dumps(key, ensure_ascii=False)}, o={o}, v={n}{details}}}')
    return "{" + ", ".join(entries) + "}"


_BALLOT_COMMANDS = """
local function validReply(value) return value==nil or value==true end
local function commandCheck(plan)
    local required, opcodes = {}, {}
    local function bind(key,seen)
        local value=PlayerOperations[key]
        if not (integer(value) or (type(value)=="string" and value~="")) or seen[value] then return false end
        seen[value]=true; required[key]=value; return true
    end
    local function need(op,fields)
        if required[op] then return true end
        if not bind(op,opcodes) then return false end
        local seen={}
        for _,key in ipairs(fields) do if not bind(key,seen) then return false end end
        return true
    end
    if not need("WORLD_CONGRESS_SUBMIT_TURN",{}) then return nil end
    for _,item in ipairs(plan) do
        if item.proposal then
            if not need("WORLD_CONGRESS_DISCUSSION_VOTE",{"PARAM_PLAYER_ONE","PARAM_PLAYER_TWO","PARAM_WORLD_CONGRESS_VOTES"}) then return nil end
        elseif not need("WORLD_CONGRESS_RESOLUTION_VOTE",{"PARAM_RESOLUTION_TYPE","PARAM_WORLD_CONGRESS_VOTES",
                "PARAM_RESOLUTION_OPTION","PARAM_RESOLUTION_SELECTION"}) then return nil end
    end
    local finish=ActionTypes.ACTION_ENDTURN
    if not (integer(finish) or (type(finish)=="string" and finish~="")) then return nil end
    return function()
        for key,value in pairs(required) do if PlayerOperations[key]~=value then return false end end
        return finish==ActionTypes.ACTION_ENDTURN and type(UI.RequestPlayerOperation)=="function" and type(UI.RequestAction)=="function"
    end
end
"""


def build_register_wc_voter(votes: list[dict] | None = None, *, token: str | None = None) -> str:
    prefs_lua, token = encode_vote_preferences(votes), token or uuid.uuid4().hex
    return end_lua(f"""local me=Game.GetLocalPlayer(); local civ,seed,turn=PlayerConfigurations[me]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn()
{_native_stage_lua()}
local current=Game.GetWorldCongress(); local session=current and current:IsInSession()
local stage,prior=congressStage(Game.GetCurrentTurnSegment(),session),__civmcp_wc_request
if not prior and __civmcp_wc_handler then {_bail("ERR:OUTCOME_UNKNOWN|Untracked prior congress handler; no votes submitted.")} end
if prior then
    local same=prior.owner == me and prior.civ == civ and prior.seed == seed and prior.turn == turn
    if same and prior.state~="FAILED" and (prior.stage == stage or prior.state=="REGISTERED") then
        local tag=(prior.state=="REGISTERED" or prior.state=="CONTINUE_REQUESTED") and "OK:WC_REQUEST|" or "ERR:OUTCOME_UNKNOWN|WC_REQUEST|"
        print(tag..prior.state.."|stage:"..prior.stage.."|token:"..prior.token..(prior.summary and "|allocation:"..prior.summary or "")); print("{SENTINEL}"); return
    end
    if prior.state~="CONTINUE_REQUESTED" and prior.state~="FAILED" then {_bail("ERR:OUTCOME_UNKNOWN|Stale or partial World Congress request; no votes or continuation resent.")} end
end
-- Only a verified inactive segment may arm a deferred voter.
if not ((session==false and stage=="NONE") or (session==true and (stage=="STAGE1" or stage=="STAGE2"))) then {_bail("ERR:WC_PHASE_UNKNOWN|No verified local voting stage; no votes submitted.")} end
if GameConfiguration.IsPaused()~=false then {_bail("ERR:WC_PAUSED|An unpaused game is required; no votes submitted.")} end
{_plan_matches_lua(prefs_lua)}{LUA_GAME_TERMINAL}
local q={{token="{token}",owner=me,civ=civ,seed=seed,turn=turn,stage=stage,state="REGISTERED",entered=false,votes={prefs_lua}}}
local function cleanup()
    if q.handler then pcall(function() Events.WorldCongressStage1.Remove(q.handler) end); pcall(function() Events.WorldCongressStage2.Remove(q.handler) end) end
    if __civmcp_wc_handler==q.handler then __civmcp_wc_handler=nil end
end
local function stop(msg) q.state="FAILED"; q.summary=nil; cleanup(); print("ERR:WC_VOTE_PREFERENCES|"..msg) end
{_proposal_eligibility_lua()}{CONGRESS_METRICS_LUA}{BALLOT_REVIEW_LUA}{_RESOLUTION_CHOICES}{_BALLOT_COMMANDS}
local function handler(eventPlayer)
    if __civmcp_wc_request~=q or q.state ~= "REGISTERED" or (eventPlayer~=nil and eventPlayer~=me) then return end
    local wc=Game.GetWorldCongress(); if not wc or not wc:IsInSession() then return end
    if Game.GetLocalPlayer()~=q.owner or PlayerConfigurations[Game.GetLocalPlayer()]:GetCivilizationTypeName()~=q.civ or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~=q.seed or Game.GetCurrentGameTurn()~=q.turn then stop("Request identity/turn changed"); return end
    if GameConfiguration.IsPaused()~=false then stop("Game pause changed or unavailable before voting"); return end
    if not matchingPlan(q.votes) then stop("Original vote preferences changed"); return end
    local nowStage=congressStage(Game.GetCurrentTurnSegment(),wc:IsInSession())
    if nowStage~="STAGE1" and nowStage~="STAGE2" then stop("Voting stage unavailable"); return end
    if q.stage~="NONE" and q.stage ~= nowStage then stop("Request stage changed"); return end; q.stage=nowStage
    local function prepare(wc)
        local eligibleProposals,proposalError,proposals=hasEligibleProposals(wc:GetProposals(me)); if eligibleProposals==nil then stop(proposalError); return end
        local ress={{}}
        if nowStage=="STAGE1" then
            ress=wc:GetResolutions(me); if type(ress)~="table" then stop("Resolution status unavailable"); return end
        end
        local resByHash,propByKey=resolutionChoices(ress),{{}}
        if not resByHash then stop("Incomplete or ambiguous resolution choices"); return end
        for _,res in pairs(resByHash) do
            if not GameInfo.Resolutions[res.Type] then stop("Unknown resolution"); return end
        end
        for _,proposal in ipairs(proposals) do propByKey[proposal.key]=proposal end
        local plan,seenRes,seenProp,generalCosts={{}},{{}},{{}},nil
        for _,pref in ipairs(q.votes) do
            if pref.kind=="resolution" then
                local res=resByHash[pref.key]; if not res then stop("Preference does not match this native stage"); return end
                local targetIdx,targets=nil,res.PossibleTargets
                local count=targets==nil and 0 or _denseLen(targets)
                if count==nil then stop("Resolution targets unavailable"); return end
                if count==0 then
                    if res.TargetType~="PlayerType" and pref.t==0 then targetIdx=0 end
                elseif res.TargetType~="PlayerType" and type(pref.t)=="number" then
                    if pref.t>=0 and pref.t<count then targetIdx=pref.t end
                else
                    for ti,tgt in ipairs(targets) do
                        local matches
                        if res.TargetType=="PlayerType" then matches=playerSlot(tgt)==playerSlot(pref.t)
                        else matches=tostring(tgt)==pref.t end
                        if matches then
                            if targetIdx~=nil then stop("Ambiguous resolution target"); return end
                            targetIdx=ti-1
                        end
                    end
                end
                if targetIdx==nil then stop("Target not found for "..pref.key); return end
                generalCosts=generalCosts or nativeVoteCosts(wc,me); if not generalCosts then stop("Resolution vote costs unavailable"); return end
                seenRes[pref.key]=true; plan[#plan+1]={{hash=res.Type,pref=pref,target=targetIdx,rawTarget=targets and targets[targetIdx+1],targetType=res.TargetType,costs=generalCosts,targetKey=targets and reviewTarget(res.TargetType,targets[targetIdx+1]),ruleType=GameInfo.Resolutions[res.Type].ResolutionType}}
            else
                local proposal=propByKey[pref.key]; if not proposal or not proposal.eligible then stop("Proposal is absent, disabled or not eligible"); return end
                if (pref.o==1 and not proposal.up) or (pref.o==2 and not proposal.down) then stop("Proposal vote direction is blocked"); return end
                seenProp[pref.key]=true; plan[#plan+1]={{proposal=proposal,sender=proposal.data.Sender,recipient=proposal.data.Target,pref=pref,costs=proposal.costs}}
            end
        end
        for hash in pairs(resByHash) do if not seenRes[hash] then stop("Missing explicit vote for "..hash); return end end
        for key,proposal in pairs(propByKey) do if proposal.eligible and not seenProp[key] then stop("Explicit proposal votes are required; missing "..key.."; no defaults supplied"); return end end
        local spent,startingFavor=0,0
        if #plan>0 then
            startingFavor=Players[me]:GetFavor(); if not integer(startingFavor) or startingFavor<0 then stop("Favor unavailable"); return end
            for _,item in ipairs(plan) do item.count=1; item.cost=item.costs[0]; spent=spent+item.cost end
            if spent>startingFavor then stop("Favor cannot fund every required first vote"); return end; local rem=startingFavor-spent
            for _,item in ipairs(plan) do for v=2,math.min(item.pref.v,item.costs.MaxVotes) do local extra=item.costs[v-1]-item.cost; if extra>rem then break end; rem=rem-extra; spent=spent+extra; item.count=v; item.cost=item.costs[v-1] end end
        end
        local summary={{}}; for _,item in ipairs(plan) do local signed=item.proposal and item.pref.o==2 and -item.count or item.count; summary[#summary+1]=item.pref.kind..":"..item.pref.key.." option="..item.pref.o.." votes="..signed.." cost="..item.cost end
        summary[#summary+1]="favor="..spent.."/"..startingFavor; return plan,proposals,spent,startingFavor,table.concat(summary,"; ")
    end
    local plan,proposals,spent,startingFavor,summary=prepare(wc)
    if not plan then return end
    local commandsOK=commandCheck(plan)
    if not commandsOK then stop("Missing or ambiguous voting command");return end
    local function ownsStage()
        if GameConfiguration.IsPaused()~=false or __civmcp_wc_request~=q or Game.GetLocalPlayer()~=q.owner or PlayerConfigurations[me]:GetCivilizationTypeName()~=q.civ or GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")~=q.seed or Game.GetCurrentGameTurn()~=q.turn then return false end
        local active=Game.GetWorldCongress()
        return active and active:IsInSession()==true and congressStage(Game.GetCurrentTurnSegment(),true)==nowStage
            and not gameTerminal(me) and commandsOK() and matchingPlan(q.votes)
    end
    if not ownsStage() then stop("Request scope changed during validation"); return end
    local function canContinue() if ownsStage() then return true end; print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|Request scope changed during submission"); return false end
    q.aidRequests=aidRequests(proposals)
    local priorReview=ballotReview(wc,me,true,q.aidRequests); q.ballots={{}}; q.priorRules=priorReview.rules; q.priorReviewError=priorReview.resolutionError
    for _,item in ipairs(plan) do if item.ruleType=="WC_RES_BORDER_CONTROL" then q.borderBefore=borderRuleInstance(me); break end end
    if #plan>0 then q.favorCost=spent; local bl=congressFavor(me); if bl==startingFavor and ownsStage() then q.favorBefore=bl end end
    -- Reprice after the review reads. Compare actual target identities as well
    -- as slots: the same index can now refer to a different player or yield.
    local checked,_,_,balance,allocation=prepare(Game.GetWorldCongress())
    if not checked then return end
    if balance~=startingFavor or allocation~=summary or not ownsStage() then stop("Vote budget or request changed");return end
    for i,item in ipairs(plan) do
        local fresh=checked[i]
        if item.target~=fresh.target or item.rawTarget~=fresh.rawTarget or item.targetType~=fresh.targetType
           or item.ruleType~=fresh.ruleType or item.sender~=fresh.sender or item.recipient~=fresh.recipient then
            stop("Native ballot target changed");return
        end
    end
    q.summary=summary; q.entered=true
    __civmcp_wc_ballots=__civmcp_wc_ballots or {{}}; __civmcp_wc_ballots[nowStage]=q; q.state = "VOTES_REQUESTED"; cleanup()
    for _,item in ipairs(plan) do if not item.proposal then
        if not canContinue() then return end
        local params={{}}; params[PlayerOperations.PARAM_RESOLUTION_TYPE]=item.hash; params[PlayerOperations.PARAM_WORLD_CONGRESS_VOTES]=item.count; params[PlayerOperations.PARAM_RESOLUTION_OPTION]=item.pref.o; params[PlayerOperations.PARAM_RESOLUTION_SELECTION]=item.target
        recordBallot(q,priorReview,item); if not canContinue() then return end
        if not validReply(UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_RESOLUTION_VOTE,params)) then print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|Native resolution request not acknowledged"); return end
    end end
    for _,item in ipairs(plan) do if item.proposal then
        if not canContinue() then return end
        local params={{}}; params[PlayerOperations.PARAM_PLAYER_ONE]=item.sender; params[PlayerOperations.PARAM_PLAYER_TWO]=item.recipient; params[PlayerOperations.PARAM_WORLD_CONGRESS_VOTES]=item.count*(item.pref.o==1 and 1 or -1)
        recordBallot(q,priorReview,item); if not canContinue() then return end
        if not validReply(UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_DISCUSSION_VOTE,params)) then print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|Native proposal request not acknowledged"); return end
    end end
    if not canContinue() then return end; q.state="SUBMIT_REQUESTED"
    if not validReply(UI.RequestPlayerOperation(me, PlayerOperations.WORLD_CONGRESS_SUBMIT_TURN, {{}})) then print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|Native submit not acknowledged"); return end
    if not canContinue() then return end
    if q.favorBefore~=nil then
        local after=congressFavor(me)
        -- The balance getter can still return the pre-submit sample in this frame.
        if ownsStage() and (q.favorCost==0 or after~=q.favorBefore) then q.favorAfter=after end
    end
    if not canContinue() then return end; q.state = "CONTINUE_REQUESTED"; if not validReply(UI.RequestAction(ActionTypes.ACTION_ENDTURN)) then print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|Native continuation not acknowledged"); return end
    q.continued=true
    pcall(function() local popup = ContextPtr:LookUpControl("/InGame/WorldCongressPopup"); if popup and popup:IsVisible() then LuaEvents.DiplomacyActionView_HideCongress() end end)
    pcall(function() local intro = ContextPtr:LookUpControl("/InGame/WorldCongressIntro"); if intro and intro:IsVisible() then UIManager:DequeuePopup(intro) end end)
    pcall(function() LuaEvents.WorldCongressPopup_HideWorldCongressBetweenTurns() end)
    print("OK:WC_STAGE_CONTINUE_REQUESTED|stage:"..q.stage.."|token:"..q.token.."|allocation:"..q.summary)
end
q.handler=function(ep)
    if not q.armed or q.running then return end; q.running=true; local ok,err=pcall(handler,ep); q.running=false
    if not ok then if q.state=="REGISTERED" then q.state="FAILED"; q.summary=nil; cleanup() end; print("ERR:OUTCOME_UNKNOWN|WC_REQUEST|"..q.state.."|"..tostring(err)) end
end
__civmcp_wc_request,__civmcp_wc_handler=q,q.handler
local armed=pcall(function()
    -- The native Add returns the callback itself (FV79), unlike RequestAction.
    for _,name in ipairs({{"WorldCongressStage1","WorldCongressStage2"}}) do
        local added=Events[name].Add(q.handler)
        assert(validReply(added) or added==q.handler)
    end
end)
q.armed=armed
if not armed then stop("Native congress handler unavailable")
elseif current and current:IsInSession() then q.handler()
else print("OK:WC_VOTER_REGISTERED") end""")
