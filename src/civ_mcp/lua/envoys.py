from civ_mcp.lua._helpers import LUA_GAME_TERMINAL, native_integer
from civ_mcp.lua._witness import SENTINEL, W_CORE, W_CORE_SCOPE, emit, j, one_row


_RECIPIENT = '''
local function recipientInfluence(target)
 local cityState=Players[target]
 assert(cityState and cityState:IsAlive()==true and cityState:IsMajor()==false
  and cityState:IsBarbarian()==false,"TARGET_UNAVAILABLE")
 local received=cityState:GetInfluence()
 assert(received:CanReceiveInfluence()==true,"NOT_A_CITY_STATE")
 return received
end
'''

_COUNT = '''
local function count(value)
 assert(type(value)=="number" and value>=0 and value%1==0,"INFLUENCE_COUNT_UNAVAILABLE")
 return value
end
'''

_COUNTS = _RECIPIENT + _COUNT + '''
local function readInfluence(owner,target)
 local influence,received=Players[owner]:GetInfluence(),recipientInfluence(target)
 return count(influence:GetTokensToGive()),count(received:GetTokensReceived(owner)),
  PlayerConfigurations[target]:GetCivilizationTypeName()
end
'''


def build_envoy_preparation(owner: int, target: int, civilization: str, seed: int, turn: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 local tokens,received,targetCiv=readInfluence({owner},{target})
 local r={{token={j(token)},owner={owner},target={target},civ={j(civilization)},
  seed={seed},turn={turn},tokens=tokens,received=received,targetCiv=targetCiv}}
 assert(coreScope(r),"CORE_SCOPE_UNAVAILABLE_OR_CHANGED")
 assert(tokens>0,"NO_ENVOYS")
 assert(Players[r.owner]:GetDiplomacy():HasMet(r.target)==true,"TARGET_NOT_MET")
 return r
end)
if ok then
 __civmcpEnvoyCore=r
 print("ENVOY_BASELINE|"..r.token.."|"..r.owner.."|"..r.target.."|"..r.tokens.."|"..r.received.."|"..r.targetCiv)
else print("ERR:ENVOY_REFUSED|"..tostring(r)) end
''', _COUNTS, W_CORE_SCOPE)


def parse_envoy_preparation(lines: list[str], token: str, owner: int, target: int) -> tuple[int, int, str]:
    row = one_row(lines, 'ENVOY_BASELINE|', 7, forbidden=('ERR:',))
    if (row is None or row[1:4] != [token, str(owner), str(target)]
            or not all(value.isdigit() for value in row[4:6])
            or int(row[4]) <= 0 or not row[6].startswith('CIVILIZATION_')):
        raise ValueError('; '.join(lines) or 'GameCore envoy baseline unavailable')
    return int(row[4]), int(row[5]), row[6]


def build_send_envoy(target: int, token: str, tokens: int, received: int, target_civ: str) -> str:
    return emit(f'''
local token={j(token)}
local ok,receipt=pcall(function()
 assert(__civmcpEnvoy==nil or type(__civmcpEnvoy)=="table","RECEIPT_STORAGE_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local owner=Game.GetLocalPlayer()
 local r=wScope(owner,{{token=token,target={target},tokens={tokens},received={received},targetCiv={j(target_civ)}}})
 local influence=Players[owner]:GetInfluence()
 assert(Players[owner]:GetDiplomacy():HasMet({target})==true,"TARGET_NOT_MET")
 recipientInfluence({target})
 assert(influence:CanGiveInfluence()==true and influence:CanGiveTokensToPlayer({target})==true,"CANNOT_SEND")
 -- A UI permission is meaningful only against the same baseline as
 -- GameCore. Do not spend against a prior balance or a replaced recipient.
 local available,effective,civ=readInfluence(owner,r.target)
 assert(civ==r.targetCiv,"TARGET_CHANGED")
 assert(available==r.tokens and effective==r.received,"INFLUENCE_CHANGED")
 assert(type(UI.RequestPlayerOperation)=="function" and PlayerOperations.GIVE_INFLUENCE_TOKEN~=nil
  and PlayerOperations.PARAM_PLAYER_ONE~=nil,"OPERATION_UNAVAILABLE")
 assert(UI.IsGameCoreBusy()==false and sameScope(r) and not gameTerminal(owner),"ENVOY_SCOPE_CHANGED")
 return r
end)
if not ok then print("ERR:ENVOY_REFUSED|"..tostring(receipt));print("{SENTINEL}");return end
if not (__civmcpEnvoy and __civmcpEnvoy.token==token) then
 __civmcpEnvoy=receipt
 local params={{[PlayerOperations.PARAM_PLAYER_ONE]={target}}}
 receipt.entered=true
 receipt.returned=UI.RequestPlayerOperation(receipt.owner,PlayerOperations.GIVE_INFLUENCE_TOKEN,params)~=false
 if not receipt.returned then
  print("ERR:OUTCOME_UNKNOWN|Native envoy request returned false");print("{SENTINEL}");return
 end
end
print("OK:ENVOY_REQUESTED|player:{target}")
''', W_CORE + _COUNTS + LUA_GAME_TERMINAL)


def build_envoy_query(target: int, token: str) -> str:
    return emit(f'''
local r=__civmcpEnvoy
local ok,reason=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.target=={target},"RECEIPT_MISSING_OR_MISMATCHED")
 assert(sameScope(r),"SCOPE_CHANGED_OR_UNKNOWN")
 assert(r.entered==true and r.returned==true,"REQUEST_NOT_RETURNED")
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 print("ENVOY_WITNESS|"..r.token.."|"..r.owner.."|"..r.target.."|"..r.tokens.."|"..r.received)
end)
if not ok then print("ENVOY_OBSERVED|{token}|"..tostring(reason)) end
''', W_CORE)


def build_envoy_core_query(target: int, token: str) -> str:
    return emit(f'''
local r=__civmcpEnvoyCore
local observedTokens,observedReceived
local ok,reason=pcall(function()
 assert(type(r)=="table" and r.token=={j(token)} and r.target=={target},"CORE_RECEIPT_MISSING_OR_MISMATCHED")
 assert(coreScope(r),"CORE_SCOPE_CHANGED_OR_UNKNOWN")
 local tokens,received,civ=readInfluence(r.owner,r.target)
 assert(civ==r.targetCiv and coreScope(r),"CORE_SCOPE_CHANGED_OR_UNKNOWN")
 observedTokens,observedReceived=tokens,received
 assert(tokens==r.tokens-1 and received>r.received,"INFLUENCE_DELTA_UNCONFIRMED")
 print("ENVOY_CONFIRMED|"..r.token.."|"..r.owner.."|"..r.target.."|"..r.tokens.."|"..tokens.."|"..r.received.."|"..received)
end)
if not ok then
 if type(r)=="table" and r.token=={j(token)} then
  print("ENVOY_CORE_COUNTS|"..r.token.."|tokens:"..tostring(r.tokens).."->"..tostring(observedTokens)
   .."|received:"..tostring(r.received).."->"..tostring(observedReceived))
 end
 print("ENVOY_OBSERVED|{token}|"..tostring(reason))
end
''', _COUNTS, W_CORE_SCOPE)


def parse_envoy_confirmation(lines: list[str], token: str, owner: int, target: int, before: tuple[int, int, str]) -> str | None:
    row = one_row(lines, 'ENVOY_CONFIRMED|', 8, forbidden=('ERR:', 'ENVOY_OBSERVED|', 'ENVOY_CORE_COUNTS|'))
    witness = one_row(lines, 'ENVOY_WITNESS|', 6)
    ids = [token, str(owner), str(target)]
    if (row is None or witness is None or row[1:4] != ids or witness[1:4] != ids
            or witness[4:] != [str(before[0]), str(before[1])]
            or [row[4], row[6]] != witness[4:]):
        return None
    try:
        tokens_before, tokens_after, received_before, received_after = (
            native_integer(value, minimum=0) for value in row[4:])
    except ValueError:
        return None
    if tokens_before - tokens_after == 1 and received_after > received_before:
        return f'ENVOY_SENT|player:{target}|remaining:{row[5]}|spent:1|effective_envoys:{row[6]}->{row[7]}'
    return None


def build_city_states_observation(owner: int, civilization: str, seed: int, turn: int, eligibility: dict[int, bool | None]) -> str:
    from civ_mcp.lua.governance import build_city_states_query
    return W_CORE_SCOPE + f'''
do
 local r={{owner={owner},civ={j(civilization)},seed={seed},turn={turn}}}
 if not coreScope(r) then
  print("ERR:CITY_STATE_SCOPE_UNAVAILABLE|Engine identity does not match the local UI scope")
  print("{SENTINEL}");return
 end
end
''' + build_city_states_query(owner, eligibility)


def build_keep_envoys_balance(owner: int, civ: str, seed: int, turn: int, token: str) -> str:
    return emit(f'''
local ok,balance=pcall(function()
 local r={{owner={owner},civ={j(civ)},seed={seed},turn={turn}}}
 assert(coreScope(r))
 local balance=count(Players[r.owner]:GetInfluence():GetTokensToGive())
 assert(coreScope(r))
 return balance
end)
if ok then print("KEEP_BALANCE|{token}|{owner}|"..tostring(balance))
else print("ERR:KEEP_BALANCE_UNKNOWN") end
''', _COUNT, W_CORE_SCOPE)


def build_keep_envoys(expected: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 local me=Game.GetLocalPlayer()
 local i=Players[me]:GetInfluence()
 local blocker=EndTurnBlockingTypes.ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN
 assert(UI.IsGameCoreBusy()==false,"BUSY")
 assert(scopeInteger(blocker) and NotificationManager.GetFirstEndTurnBlocking(me)==blocker,"NO_ENVOY_REVIEW")
 assert(i:IsGivingTokensConsidered()==false and type(i.SetGivingTokensConsidered)=="function","REVIEW_UNAVAILABLE")
 assert(i:GetTokensToGive()=={expected},"BALANCE_CHANGED")
 return wScope(me,{{token={j(token)},tokens={expected}}})
end)
if not ok then print("ERR:KEEP_ENVOYS_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if not (__civmcpKeepEnvoys and __civmcpKeepEnvoys.token==r.token) then
 __civmcpKeepEnvoys=r
 r.returned=Players[r.owner]:GetInfluence():SetGivingTokensConsidered(true)~=false
end
print("OK:KEEP_ENVOYS_REQUESTED|{token}")
''', W_CORE)


def build_keep_envoys_query(token: str) -> str:
    return emit(f'''
local r=__civmcpKeepEnvoys
local ok=pcall(function()
 assert(r and r.token=={j(token)} and r.returned==true and sameScope(r))
 assert(UI.IsGameCoreBusy()==false)
 local i=Players[r.owner]:GetInfluence()
 local current=NotificationManager.GetFirstEndTurnBlocking(r.owner)
 local review=EndTurnBlockingTypes.ENDTURN_BLOCKING_GIVE_INFLUENCE_TOKEN
 assert(scopeInteger(current) and scopeInteger(review) and current~=review)
 assert(i:IsGivingTokensConsidered()==true and i:GetTokensToGive()==r.tokens)
end)
if ok then print("KEEP_REVIEWED|"..r.token.."|"..r.owner.."|"..r.tokens)
else print("KEEP_UNVERIFIED|{token}") end
''', W_CORE)


def keep_envoys_verified(rows: list[str], token: str, owner: int, expected: int, *, before: bool = False) -> bool:
    facts = [r for r in rows if not r.startswith("ACTION_IDENTITY|") and r != SENTINEL]
    value = f"{token}|{owner}|{expected}"
    return facts == ([f"KEEP_BALANCE|{value}"] if before else [f"KEEP_REVIEWED|{value}", f"KEEP_BALANCE|{value}"])
