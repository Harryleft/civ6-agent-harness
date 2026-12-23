from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row


def build_close(target: int, token: str) -> str:
    return emit(f'''
local token={j(token)}
local function participants(o,t,sid)
 local i=DiplomacyManager.GetSessionInfo(sid)
 return i and ((i.FromPlayer==o and i.ToPlayer==t) or (i.FromPlayer==t and i.ToPlayer==o))
end
local ok,r=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer();assert(owner~={target} and Players[{target}],"TARGET_UNAVAILABLE")
 local sid=DiplomacyManager.FindOpenSessionID(owner,{target})
 assert(scopeIndex(sid) and DiplomacyManager.IsSessionIDOpen(sid)==true,"NO_OPEN_SESSION")
 assert(participants(owner,{target},sid),"PARTICIPANTS_UNKNOWN")
 assert(type(DiplomacyManager.CloseSession)=="function","CLOSE_UNAVAILABLE")
 wCheckEv({{"DiplomacySessionClosed"}},"CLOSE_UNAVAILABLE")
 local tc=PlayerConfigurations[{target}]:GetCivilizationTypeName()
 assert(type(tc)=="string" and #tc>0,"TARGET_IDENTITY_UNAVAILABLE")
 return wScope(owner,{{token=token,target={target},sid=sid,targetCiv=tc}})
end)
if not ok then print("ERR:DIPLOMACY_CLOSE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
local old=__civmcpDiplomacyClose
if old and old.token==token then print("OK:DIPLOMACY_CLOSE_REQUESTED|existing");print("{SENTINEL}");return end
if old and old.handler then Events.DiplomacySessionClosed.Remove(old.handler) end
__civmcpDiplomacyClose=r
r.handler=function(sid) if __civmcpDiplomacyClose==r and r.entered and sid==r.sid and sameScope(r) then r.closed=true end end
Events.DiplomacySessionClosed.Add(r.handler)
local valid,detail=pcall(function()
 assert(sameScope(r),"SCOPE_CHANGED")
 assert(PlayerConfigurations[r.target]:GetCivilizationTypeName()==r.targetCiv,"TARGET_CHANGED")
 assert(DiplomacyManager.FindOpenSessionID(r.owner,r.target)==r.sid and DiplomacyManager.IsSessionIDOpen(r.sid)==true,"SESSION_CHANGED")
 assert(participants(r.owner,r.target,r.sid),"PARTICIPANTS_CHANGED")
end)
if not valid then Events.DiplomacySessionClosed.Remove(r.handler);print("ERR:DIPLOMACY_CLOSE_REFUSED|"..tostring(detail));print("{SENTINEL}");return end
r.entered=true;DiplomacyManager.CloseSession(r.sid);r.returned=true
print("OK:DIPLOMACY_CLOSE_REQUESTED|"..r.sid)''', W_CORE)


def build_query(target: int, token: str) -> str:
    return emit(f'''
local r=__civmcpDiplomacyClose
local ok=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.target=={target})
 assert(sameScope(r) and r.entered==true and r.returned==true and r.closed==true and UI.IsGameCoreBusy()==false)
 local civ=PlayerConfigurations[r.target]:GetCivilizationTypeName()
 if type(civ)=="string" and civ~=r.targetCiv then r.invalid=true end
 assert(civ==r.targetCiv and not r.invalid and DiplomacyManager.IsSessionIDOpen(r.sid)==false)
 local cur=DiplomacyManager.FindOpenSessionID(r.owner,r.target)
 assert(cur==nil or (scopeInteger(cur) and cur<0))
 assert(sameScope(r))
end)
if ok then print("DIPLOMACY_CLOSE_CONFIRMED|"..r.token.."|"..r.target.."|"..r.sid) else print("DIPLOMACY_CLOSE_OBSERVED|{token}") end''', W_CORE)


def parse_confirmation(lines: list[str], target: int, token: str) -> str | None:
    row = one_row(lines, "DIPLOMACY_CLOSE_CONFIRMED|", 4, forbidden=("DIPLOMACY_CLOSE_OBSERVED|",))
    if row and row[1:3] == [token, str(target)] and row[3].isdigit():
        return f"DIPLOMACY_SESSION_CLOSED|player:{target}|session:{row[3]}"
    return None
