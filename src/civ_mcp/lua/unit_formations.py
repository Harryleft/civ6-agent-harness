from __future__ import annotations

from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, finite_num, j, one_row
from civ_mcp.lua.unit_names import LUA_NAME_TRANSFER, name_transfer

COMMANDS = {"link": "ENTER_FORMATION", "unlink": "EXIT_FORMATION", "corps": "FORM_CORPS", "army": "FORM_ARMY"}

_CTX = W_CORE + r'''
local function ownUnit(owner,id,exact)
 assert(scopeIndex(id),"INVALID_UNIT_ID");local u=wUnit(owner,id,"UNIT_ID_CHANGED",exact)
 assert(scopeIndex(u:GetID()) and scopeIndex(u:GetX()) and scopeIndex(u:GetY()),"UNIT_OFF_MAP");return u
end
local function index(v) return wInt(v,0,"NATIVE_VALUE_UNKNOWN:"..tostring(v)) end
local function military(v) return wInt(v,-1,"MILITARY_FORMATION_UNKNOWN:"..tostring(v)) end
local function facts(u) return {id=index(u:GetID()),type=index(u:GetType()),x=index(u:GetX()),y=index(u:GetY()),military=military(u:GetMilitaryFormation()),count=index(u:GetFormationUnitCount())} end
local function candidates(u,command,link)
 local allowed,result;if link then allowed,result=UnitManager.CanStartCommand(u,command,nil,true) else allowed,result=UnitManager.CanStartCommand(u,command,false,true) end
 assert(type(allowed)=="boolean","ELIGIBILITY_UNKNOWN");if not allowed then return false,{} end
 if not link then result=UnitManager.GetCommandTargets(u,command) end
 assert(type(result)=="table" and UnitCommandResults.UNITS~=nil,"TARGETS_UNKNOWN")
 local units=result[UnitCommandResults.UNITS];assert(type(units)=="table","TARGETS_UNKNOWN");return true,units
end
local function ownedTarget(t,owner,link) return t.player==owner or (not link and t.player==nil) end
-- Both the overlay and submission must validate the actual pair.
local function pairParameters(owner,action,actor,target)
 local expected
 if action=="link" then
  if actor.x~=target.x or actor.y~=target.y then return nil,"LINK_STATE_UNAVAILABLE" end
 else
  if actor.type~=target.type then return nil,"DIFFERENT_UNIT_TYPES" end
  if action=="corps" then expected=MilitaryFormationTypes.CORPS_FORMATION
  else expected=MilitaryFormationTypes.ARMY_FORMATION end
  assert(scopeIndex(expected),"FORMATION_LEVEL_UNAVAILABLE")
  if actor.military==expected or target.military==expected then return nil,"FORMATION_LEVEL_UNAVAILABLE" end
 end
 local playerKey,idKey=UnitCommandTypes.PARAM_UNIT_PLAYER,UnitCommandTypes.PARAM_UNIT_ID
 assert(playerKey~=nil and idKey~=nil,"PARAMETERS_UNAVAILABLE")
 return {[playerKey]=owner,[idKey]=target.id},nil,expected
end
'''


_ESCORT = r'''
local function watchEscorts(r)
 local t=__civmcpEscorts
 if t and t.owner==r.owner and t.civ==r.civ and t.seed==r.seed and r.turn>=t.turn then
  t.turn=r.turn;return t
 end
 wRetire(t);__civmcpEscorts=nil
 wCheckEv({"UnitEnterFormation","UnitExitFormation","UnitRemovedFromMap"})
 t={owner=r.owner,civ=r.civ,seed=r.seed,turn=r.turn,handlers={},partners={}}
 local function forget(owner,id)
  if owner~=t.owner or not scopeIndex(id) then return end
  local old=t.partners[id]
  if old then t.partners[old.id]=nil;t.partners[id]=nil end
 end
 local function exit(p1,a,p2,b)
  forget(p1,a);forget(p2,b)
 end
 t.forget=forget
 t.handlers.UnitExitFormation=exit
 t.handlers.UnitRemovedFromMap=forget
 t.handlers.UnitEnterFormation=function(p1,a,p2,b)
  if __civmcpEscorts~=t then return end
  exit(p1,a,p2,b)
  if p1~=t.owner or p2~=t.owner or a==b then return end
  pcall(function()
   local now=wScope()
   assert(now.owner==t.owner and now.civ==t.civ and now.seed==t.seed and now.turn>=t.turn)
   local at=index(ownUnit(t.owner,a,true):GetType())
   local bt=index(ownUnit(t.owner,b,true):GetType())
   t.turn=now.turn
   t.partners[a]={id=b,type=bt,turn=now.turn}
   t.partners[b]={id=a,type=at,turn=now.turn}
  end)
 end
 if not wArm(t) then wRetire(t);return end
 __civmcpEscorts=t
 return t
end
'''


def _validate(unit_id, action=None, target_unit_id=None):
    if type(unit_id) is not int or unit_id < 0:
        raise ValueError("unit_id must be a nonnegative integer")
    if action is not None:
        if action not in COMMANDS:
            raise ValueError("action must be link, unlink, corps or army")
        if action == "unlink" and target_unit_id is not None:
            raise ValueError("unlink does not accept a target")
        if action != "unlink" and (type(target_unit_id) is not int or target_unit_id < 0 or target_unit_id == unit_id):
            raise ValueError("a distinct nonnegative target_unit_id is required")


def build_options(unit_id: int) -> str:
    _validate(unit_id)
    return emit(f'''
local function unitRow(f)
 local info=GameInfo and GameInfo.Units and GameInfo.Units[f.type]
 local name=info and info.UnitType
 if type(name)~="string" or not name:match("^UNIT_[A-Z0-9_]+$") then name="-" end
 local levels=MilitaryFormationTypes or {{}}
 local kind="-"
 if f.military==levels.CORPS_FORMATION then kind="corps"
 elseif f.military==levels.ARMY_FORMATION then kind="army"
 elseif f.military==levels.STANDARD_FORMATION or f.military==levels.STANDARD_MILITARY_FORMATION then kind="standard" end
 local sea=info and info.Domain=="DOMAIN_SEA" and "sea" or "-"
 return table.concat({{f.id,f.type,f.x,f.y,f.military,f.count,kind,name,sea}},"|")
end
local ok,err=pcall(function()
 local r=wScope();local u=ownUnit(r.owner,{unit_id});local f=facts(u)
 local lines={{"FORMATION_UNIT|"..unitRow(f)}}
 local watching,t=pcall(watchEscorts,r)
 if f.count>1 then
  local function moves(method)
   local known,v=pcall(function() return wNonneg(u[method](u)) end)
   return known and tostring(v) or "?"
  end
  lines[#lines+1]="FORMATION_MOVES|"..moves("GetFormationMovesRemaining").."|"..moves("GetFormationMaxMoves")
 end
 local names={{{','.join(f'{k}={j(v)}' for k, v in COMMANDS.items())}}}
 for _,choice in ipairs({{{','.join(j(a) for a in COMMANDS)}}})do
  local optionLines={{}}
  local known,allowed=pcall(function()
   local cmd=UnitCommandTypes[names[choice]];assert(scopeInteger(cmd),"COMMAND_UNAVAILABLE")
   if choice=="unlink" then return wBool(UnitManager.CanStartCommand(u,cmd,false,true),"ELIGIBILITY_UNKNOWN") end
   local available,targets=candidates(u,cmd,choice=="link")
   if not available then return false end
   local seen,stale={{}},false
   for _,t in pairs(targets) do
    assert(ownedTarget(t,r.owner,choice=="link") and scopeIndex(t.id),"TARGET_ID_UNKNOWN")
    local o=facts(ownUnit(r.owner,t.id,true))
    assert(not seen[o.id] and o.id~=f.id,"AMBIGUOUS_TARGET");seen[o.id]=true
    local params,reason=pairParameters(r.owner,choice,f,o)
    if reason=="DIFFERENT_UNIT_TYPES" then stale=true end
    if params and wBool(UnitManager.CanStartCommand(u,cmd,params),"ELIGIBILITY_UNKNOWN") then
     optionLines[#optionLines+1]="FORMATION_TARGET|"..choice.."|"..unitRow(o)
    end
   end
   -- An in-place upgrade can leave a stale overlay. Keep other proven pairs.
   assert(not stale or #optionLines>0,"STALE_MERGE_TARGETS")
   return #optionLines>0
  end)
  if not known then lines[#lines+1]="FORMATION_UNKNOWN|"..choice
  else
   lines[#lines+1]="FORMATION_OPTION|"..choice.."|"..tostring(allowed)
   for _,line in ipairs(optionLines) do lines[#lines+1]=line end
  end
 end
 if watching and t and t.partners[f.id] then
  local pair=t.partners[f.id]
  local check,other=pcall(function()
   assert(UI.IsGameCoreBusy()==false)
   local unit=UnitManager.GetUnit(r.owner,pair.id%65536)
   if not unit or index(unit:GetID())~=pair.id or index(unit:GetOwner())~=r.owner then
    t.forget(r.owner,f.id);return
   end
   local partner=facts(unit)
   local actor=facts(ownUnit(r.owner,f.id,true))
   local original=t.partners[pair.id]
   if t.partners[f.id]~=pair or not original or original.id~=f.id then return end
   if actor.type~=original.type or partner.type~=pair.type or actor.count~=2 or partner.count~=2
    or actor.x~=partner.x or actor.y~=partner.y then
    t.forget(r.owner,f.id);return
   end
   if f.count==2 and f.type==actor.type and f.x==actor.x and f.y==actor.y then return partner end
  end)
  if check and other then lines[#lines+1]="FORMATION_PARTNER|"..pair.turn.."|"..unitRow(other) end
 end
 assert(sameScope(r),"WORLD_CHANGED");print("FORMATION_SCOPE|"..r.owner.."|"..string.format("%.0f",r.turn).."|"..string.format("%.0f",r.seed).."|"..r.civ)
 for _,l in ipairs(lines)do print(l)end
end)
if not ok then print("FORMATION_ERROR|"..tostring(err))end''', _CTX, _ESCORT)


def parse_options(lines: list[str]) -> dict:
    try:
        if errors := [r.split("|", 1)[1] for r in lines if r.startswith("FORMATION_ERROR|")]:
            return {"status": "unknown", "data": None, "error": errors[0]}
        scope, = [r.split("|") for r in lines if r.startswith("FORMATION_SCOPE|")]
        unit, = [r.split("|") for r in lines if r.startswith("FORMATION_UNIT|")]
        def unit_fields(row):
            *row, kind, name, sea = row
            if kind not in {"standard", "corps", "army", "-"} or sea not in {"sea", "-"}:
                raise ValueError("Invalid native formation kind")
            values = dict(zip(("id", "unit_type_index", "x", "y", "military_formation", "escort_unit_count"), map(int, row), strict=True))
            if any(v < (-1 if k == "military_formation" else 0) for k, v in values.items()):
                raise ValueError("Invalid native unit facts")
            values["unit_type"] = None if name == "-" else name
            values["military_formation_kind"] = None if kind == "-" else kind
            if sea == "sea":
                values["naval_formation"] = {"standard": "standard", "corps": "fleet", "army": "armada", "-": "unknown"}[kind]
            return values
        data, unknown = unit_fields(unit[1:]) | {"actions": {}}, []
        data["escort_partner"] = None
        if data["escort_unit_count"] > 1:
            partners = [r.split("|") for r in lines if r.startswith("FORMATION_PARTNER|")]
            if partners:
                partner, = partners
                other = unit_fields(partner[2:])
                turn = int(partner[1])
                if (other["id"] == data["id"] or other["escort_unit_count"] != 2
                        or data["escort_unit_count"] != 2 or not 0 <= turn <= int(scope[2])
                        or (other["x"], other["y"]) != (data["x"], data["y"])):
                    raise ValueError("Invalid escort pair")
                data["escort_partner"] = other | {"link_turn": turn, "evidence": "enter_event_and_readback"}
            else:
                unknown.append("escort_partner")
            movement, = [r.split("|")[1:] for r in lines if r.startswith("FORMATION_MOVES|")]
            for key, value in zip(("escort_moves_remaining", "escort_max_moves"), movement, strict=True):
                data[key] = finite_num(value, minimum=0)
                if data[key] is None:
                    unknown.append(key)
        for action in COMMANDS:
            if f"FORMATION_UNKNOWN|{action}" in lines:
                unknown.append(action); data["actions"][action] = {"allowed": None, "targets": None}
            else:
                option, = [r.split("|") for r in lines if r.startswith("FORMATION_OPTION|" + action + "|")]
                if len(option) != 3 or option[2] not in {"true", "false"}:
                    raise ValueError("Invalid native formation option")
                data["actions"][action] = {"allowed": option[2] == "true", "targets": [unit_fields(r.split("|")[2:]) for r in lines if r.startswith("FORMATION_TARGET|" + action + "|")]}
        if len(scope) != 5:
            raise ValueError("Invalid formation scope")
        return {"status": "partial" if unknown else "ready", "data": data, "unknown_fields": unknown,
                "identity": {"player_id": int(scope[1]), "turn": int(scope[2]), "seed": int(scope[3]), "civilization": scope[4]}}
    except (ValueError, IndexError) as error:
        return {"status": "unknown", "data": None, "error": "Incomplete native formation query: " + str(error)}


def build_submit(unit_id: int, action: str, target_unit_id: int | None, token: str) -> str:
    _validate(unit_id, action, target_unit_id)
    target = "nil" if target_unit_id is None else str(target_unit_id)
    return emit(f'''
local action,token={j(action)},{j(token)}
local ok,r,u,params=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope();local u=ownUnit(r.owner,{unit_id});r.actor=facts(u)
 r.token,r.action,r.requested,r.target_requested=token,action,{unit_id},{target};r.command=UnitCommandTypes.{COMMANDS[action]}
 assert(scopeInteger(r.command) and type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 local params={{}}
 if action~="unlink"then
  local other=ownUnit(r.owner,{target});r.target=facts(other);assert(r.target.id~=r.actor.id,"SAME_UNIT")
  local allowed,targets=candidates(u,r.command,action=="link");local matches=0
  for _,c in pairs(targets)do if ownedTarget(c,r.owner,action=="link") and c.id==r.target.id then matches=matches+1 end end
  assert(allowed and matches==1,"TARGET_NOT_ELIGIBLE")
  local reason
  params,reason,r.expected=pairParameters(r.owner,action,r.actor,r.target)
  assert(params,reason)
 else assert(r.actor.count>1,"NOT_LINKED")end
 assert(UnitManager.CanStartCommand(u,r.command,params)==true,"CANNOT_START_COMMAND")
 r.handlers,r.removed,r.formed={{}},{{}},{{}};assert(sameScope(r),"WORLD_CHANGED");return r,u,params
end)
if not ok then print("ERR:UNIT_FORMATION_REFUSED|"..tostring(r));print("{SENTINEL}");return end
if action=="link" then pcall(watchEscorts,r) end
local function bind(name,fn) wCheckEv({{name}},"EVENT_UNAVAILABLE:"..name);r.handlers[name]=function(...) if __civmcpFormation==r and r.entered and sameScope(r)then fn(...)end end;assert(Events[name].Add(r.handlers[name])~=false,"EVENT_UNAVAILABLE:"..name) end
wRetire(__civmcpFormation);__civmcpFormation=r
local armed,reason=pcall(function()
 bind("UnitCommandStarted",function(owner,id,command) if owner==r.owner and id==r.actor.id and command==r.command then r.started=true end end)
 if action=="link" then
  local function involved(owner,id)
   return owner==r.owner and (id==r.actor.id or id==r.target.id)
  end
  local function invalidate(p1,id1,p2,id2)
   if r.linked and (involved(p1,id1) or involved(p2,id2)) then r.invalid=true end
  end
  bind("UnitExitFormation",invalidate)
  bind("UnitRemovedFromMap",function(owner,id) invalidate(owner,id) end)
  bind("UnitEnterFormation",function(p1,id1,p2,id2)
   if id1~=id2 and involved(p1,id1) and involved(p2,id2) then r.linked=true
   else invalidate(p1,id1,p2,id2) end
  end)
 elseif action=="unlink" then
  bind("UnitExitFormation",function(p1,id1,p2,id2)
   if p1==r.owner and p2==r.owner and id1~=id2 and (id1==r.actor.id or id2==r.actor.id) then r.linked=true end
  end)
 else
  bind(action=="corps"and "UnitFormCorps"or "UnitFormArmy",function(owner,id) if owner==r.owner and (id==r.actor.id or id==r.target.id)then r.formed[id]=true end end)
  bind("UnitRemovedFromMap",function(owner,id) if owner==r.owner and (id==r.actor.id or id==r.target.id)then r.removed[id]=true end end)
 end
end)
if not armed then wRetire(r);print("ERR:UNIT_FORMATION_REFUSED|"..tostring(reason));print("{SENTINEL}");return end
local valid,actorOrError=pcall(function()
 local actor=ownUnit(r.owner,r.actor.id)
 -- Native permission calls may re-enter the engine; validate facts afterwards.
 assert(UnitManager.CanStartCommand(actor,r.command,params)==true,"CANNOT_START_COMMAND")
 if r.expected then
  r.actorName=nameSnapshot(actor)
  r.targetName=nameSnapshot(ownUnit(r.owner,r.target.id,true))
 end
 local f=facts(ownUnit(r.owner,r.actor.id))
 -- The captured ID may be generation zero; do not rebind a reused low slot.
 assert(f.id==r.actor.id and f.type==r.actor.type and f.x==r.actor.x and f.y==r.actor.y and f.military==r.actor.military and f.count==r.actor.count,"ACTOR_CHANGED")
 if r.target then local tf=facts(ownUnit(r.owner,r.target.id));for _,k in ipairs({{"id","type","x","y","military","count"}})do assert(tf[k]==r.target[k],"TARGET_CHANGED")end end
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN");assert(sameScope(r),"WORLD_CHANGED");return actor
end)
if not valid then wRetire(r);print("ERR:UNIT_FORMATION_REFUSED|"..tostring(actorOrError));print("{SENTINEL}");return end
r.entered=true;r.returned=UnitManager.RequestCommand(actorOrError,r.command,params)~=false
print("OK:UNIT_FORMATION_REQUESTED|"..r.actor.id.."|"..action)''', _CTX, _ESCORT, LUA_NAME_TRANSFER)


def build_confirmation(unit_id: int, action: str, target_unit_id: int | None, token: str) -> str:
    _validate(unit_id, action, target_unit_id)
    target = "nil" if target_unit_id is None else str(target_unit_id)
    return emit(f'''
local r=__civmcpFormation
local ok,survivor,after=pcall(function()
 assert(r and r.token=={j(token)} and r.requested=={unit_id} and r.action=={j(action)} and r.target_requested=={target})
 assert(sameScope(r) and r.entered and r.returned and r.started and UI.IsGameCoreBusy()==false)
 local function current(expected)
  local u=UnitManager.GetUnit(r.owner,expected.id%65536)
  if u and u:GetID()==expected.id and u:GetOwner()==r.owner then
   -- An in-place upgrade invalidates the old escort witness even if its type later returns.
   local kind=u:GetType();assert(scopeIndex(kind),"UNIT_TYPE_UNKNOWN")
   if kind~=expected.type then r.invalid=true end;assert(not r.invalid,"UNIT_TYPE_CHANGED")
   return u
  end
 end
 local actor=current(r.actor)
 if r.action=="link"then
  local other=current(r.target);assert(actor and other and r.linked)
  -- Escort membership must belong to the originally observed unit kinds/levels.
  assert(actor:GetMilitaryFormation()==r.actor.military and other:GetMilitaryFormation()==r.target.military)
  local expected=math.max(1,r.actor.count)+math.max(1,r.target.count)
  assert(actor:GetFormationUnitCount()==expected and other:GetFormationUnitCount()==expected and actor:GetX()==other:GetX() and actor:GetY()==other:GetY())
  assert(sameScope(r))
  local pair=__civmcpEscorts and __civmcpEscorts.partners[r.actor.id]
  if r.confirmed then
   assert(pair and pair==r.confirmedPair,"ESCORT_CHANGED")
  else
   r.confirmed=true
   if pair and pair.id==r.target.id and pair.turn==r.turn then r.confirmedPair=pair end
  end
  return r.actor.id
 elseif r.action=="unlink"then
  assert(actor and r.linked and actor:GetMilitaryFormation()==r.actor.military);local count=actor:GetFormationUnitCount();assert(scopeIndex(count) and count<=1);assert(sameScope(r));return r.actor.id
 else
  local other=current(r.target);assert((actor~=nil)~=(other~=nil))
  local kept,consumed=actor and r.actor or r.target,actor and r.target or r.actor
  assert(r.removed[consumed.id] and r.formed[kept.id])
  local after=nameSnapshot(actor or other)
  local survivor=current(kept)
  assert(survivor and not current(consumed) and survivor:GetMilitaryFormation()==r.expected)
  assert(UI.IsGameCoreBusy()==false and sameScope(r));return kept.id,after
 end
end)
if r and (ok or r.invalid) then wRetire(r);r.handlers={{}} end
if ok then print("UNIT_FORMATION_CONFIRMED|{token}|{unit_id}|{action}|"..r.actor.id.."|"..(r.target and tostring(r.target.id) or "-").."|"..survivor)
 if after and type(r.actorName)=="string" and type(r.targetName)=="string" then
  print("UNIT_NAME_TRANSFER|"..r.token.."|"..r.actorName.."|"..r.targetName.."|"..after)
 end
else print("UNIT_FORMATION_OBSERVED|{token}|UNKNOWN")end''', _CTX, LUA_NAME_TRANSFER)


def _matches_request(native: str, requested: int) -> bool:
    try:
        resolved = int(native)
    except ValueError:
        return False
    return resolved >= 0 and str(resolved) == native and (resolved if requested >= 65536 else resolved % 65536) == requested


def parse_confirmation(lines: list[str], unit_id: int, action: str, target_unit_id: int | None, token: str) -> str | None:
    row = one_row(lines, "UNIT_FORMATION_CONFIRMED|", 7, forbidden=("UNIT_FORMATION_OBSERVED|", "ERR:"))
    if not row or row[1:4] != [token, str(unit_id), action]:
        return None
    actor, target, survivor = row[4:]
    if not _matches_request(actor, unit_id):
        return None
    if target_unit_id is None:
        if action != "unlink" or target != "-":
            return None
    elif actor == target or not _matches_request(target, target_unit_id):
        return None
    if survivor == actor or (action in {"corps", "army"} and survivor == target):
        message = f"FORMATION_CONFIRMED|{action}|unit:{survivor}"
        if action in {"corps", "army"}:
            return name_transfer(message, lines, token, (int(actor), int(target)), int(survivor))
        return message
    return None
