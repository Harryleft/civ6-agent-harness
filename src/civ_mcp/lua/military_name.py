import re

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._json_wire import LUA_JSON, decode_frame, valid_cells
from civ_mcp.lua._query_lib import LUA_READ_SAFE
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j
from civ_mcp.lua.unit_names import LUA_UNIT_NAMES
from civ_mcp.results import ResultText


_UNIT = W_CORE + LUA_UNIT_NAMES + """
local identity={{"GetID","unit_id",scopeIndex},{"GetOwner","owner",scopePlayer},
 {"GetType","unit_type_index",scopeIndex},{"GetX","x",scopeIndex},{"GetY","y",scopeIndex}}
local function currentUnit(r)
 local u=UnitManager.GetUnit(r.owner,r.unit_id%65536)
 if not u then r.invalid=true;error("UNIT_NOT_FOUND") end
 if r.unit_type then
  assert(wEntity(r,u,r,identity),"UNIT_CHANGED")
 else
  assert(u:GetOwner()==r.owner and u:GetID()==r.unit_id,"UNIT_ID_CHANGED")
  r.unit_type_index=wInt(u:GetType(),0,"UNIT_TYPE_UNKNOWN")
  r.x,r.y=wInt(u:GetX(),0,"UNIT_OFF_MAP"),wInt(u:GetY(),0,"UNIT_OFF_MAP")
 end
 return u
end
local function actor(r)
 local u=currentUnit(r)
 local info=GameInfo.Units[r.unit_type_index]
 assert(info and (info.Index==nil or info.Index==r.unit_type_index) and type(info.UnitType)=="string"
  and info.UnitType:match("^UNIT_[A-Z0-9_]+$"),"UNIT_TYPE_UNKNOWN")
 if not r.unit_type then
  r.unit_type,r.formation_class,r.domain,r.default_name=info.UnitType,info.FormationClass,info.Domain,info.Name
 end
 local names=unitNames(u,info)
 local current=currentUnit(r)
 if current~=u then
  local now=unitNames(current,info)
  if now.current_name~=names.current_name then r.invalid=true;error("UNIT_NAME_CHANGED") end
  names,current=now,currentUnit(r)
 end
 assert(r.unit_type==info.UnitType and r.formation_class==info.FormationClass and r.domain==info.Domain
  and r.default_name==info.Name,"UNIT_TYPE_CHANGED")
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"UNIT_OR_WORLD_CHANGED")
 return current,names
end
"""

_OPTIONS = _UNIT + LUA_GAME_TERMINAL + LUA_READ_SAFE + r"""
local military={FORMATION_CLASS_LAND_COMBAT=true,FORMATION_CLASS_NAVAL=true,
 FORMATION_CLASS_AIR=true,FORMATION_CLASS_SUPPORT=true}
local function failure(value)
 local message=tostring(value):match("^[^\r\n]*"):gsub("^%[string .-%]:%d+: ","")
 if message:match("^[A-Z][A-Z0-9_]+$") then return message end
 return "UNIT_NAMING_UNAVAILABLE|"..message:gsub("[%c|]"," ")
end
local function permission(r,u,name)
 if r.unit_type=="UNIT_ROCK_BAND" or r.formation_class=="FORMATION_CLASS_CIVILIAN" then
  return false,"NOT_MILITARY_UNIT"
 end
 if not military[r.formation_class] then return nil,"UNIT_CLASS_UNKNOWN" end
 if not r.current_name or r.custom_name==nil then return nil,"UNIT_NAME_UNKNOWN" end
 if name==r.current_name then return true end
 if name and name==r.default_name then return false,"DEFAULT_NAME_KEY" end
 local cmd,key=UnitCommandTypes and UnitCommandTypes.NAME_UNIT,UnitCommandTypes and UnitCommandTypes.PARAM_NAME
 if not name then
  r.command_visible=observed(function() return wBool(UnitManager.CanStartCommand(u,wInt(cmd),true)) end)
 end
 r.command_allowed=observed(function() return wBool(UnitManager.CanStartCommand(u,wInt(cmd),false,true)) end)
 r.rename_capability=observed(function() return wBool(GameCapabilities.HasCapability("CAPABILITY_RENAME")) end)
 if r.rename_capability==false then return false,"RENAME_DISABLED" end
 if r.rename_capability==nil then return nil,"RENAME_CAPABILITY_UNKNOWN" end
 if r.command_allowed==false then return false,r.custom_name and "RENAME_NOT_ALLOWED" or "CANNOT_NAME_UNIT" end
 if r.command_allowed==nil then return nil,"UNIT_NAME_PERMISSION_UNKNOWN" end
 if not scopeInteger(key) or type(UnitManager.RequestCommand)~="function" then return nil,"NAME_COMMAND_UNAVAILABLE" end
 return true,nil,cmd,key
end
local function inspect(id,name)
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope(nil,{unit_id=id})
 local u,names=actor(r)
 r.current_name,r.display_name,r.custom_name=names.current_name,names.display_name,names.custom_name
 r.level=observed(function() return wInt(u:GetExperience():GetLevel(),0) end)
 local cmd,key
 r.can_name,r.reason,cmd,key=permission(r,u,name)
 if gameTerminal(r.owner) then r.can_name,r.reason=false,"GAME_OVER"
 elseif not wBool(Players[r.owner]:IsTurnActive()) or wBool(GameConfiguration.IsPaused()) then
  r.can_name,r.reason=false,"TURN_INACTIVE"
 end
 local current,now=actor(r)
 assert(now.current_name==r.current_name and now.custom_name==r.custom_name,"UNIT_NAME_CHANGED")
 return r,current,cmd,key
end
"""


def build_options(unit_id: int) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 0xFFFFFFFF:
        raise ValueError("Expected a full native unit ID")
    return emit(f'''
local ok,r=pcall(inspect,{unit_id})
print("UNIT_NAMING|"..encode(ok and r or {{error=failure(r)}}))''', _OPTIONS, LUA_JSON)


def parse_options(rows: list[str], unit_id: int) -> dict:
    d = decode_frame(rows, "UNIT_NAMING")
    if isinstance(d, dict) and isinstance(d.get("error"), str):
        return {"status": "unknown", "data": None, "error": d["error"]}
    fields = ("unit_id", "unit_type", "unit_type_index", "owner", "turn", "seed", "civ", "x", "y")
    optional = ("formation_class", "domain", "default_name", "current_name", "display_name", "custom_name",
                "level", "rename_capability", "command_visible", "command_allowed", "can_name", "reason")
    if (not isinstance(d, dict) or d.keys() - {*fields, *optional}
            or not valid_cells([d.get(k) for k in (*fields, *optional)], "isiiiisiiSSSSSBNBBBBS")
            or d["unit_id"] != unit_id or d["owner"] > 63
            or min(d[k] for k in ("owner", "turn", "unit_type_index", "x", "y")) < 0
            or not re.fullmatch(r"CIVILIZATION_[A-Z0-9_]+", d["civ"])
            or not re.fullmatch(r"UNIT_[A-Z0-9_]+", d["unit_type"])
            or (d.get("level") is not None and (type(d["level"]) is not int or d["level"] < 0))
            or (d.get("custom_name") is not None and (not d.get("default_name") or not d.get("current_name")
                or d["custom_name"] != (d["current_name"] != d["default_name"])))
            or (d.get("can_name") is True) != (d.get("reason") is None)
            or d.get("can_name") is True and (d.get("command_allowed") is not True
                or d.get("rename_capability") is not True or not d.get("current_name") or d.get("custom_name") is None)):
        raise ValueError("Invalid unit naming report")
    d = dict.fromkeys(optional) | d
    missing = [k for k in optional if d[k] is None and k != "reason"]
    return {"status": "partial" if missing else "ok", "data": d, "unknown_fields": missing}


def build_submit(unit_id: int, name: str, token: str) -> str:
    return emit(f'''
local name={j(name, ensure_ascii=False)}
local ok,r,u,cmd,key=pcall(inspect,{unit_id},name)
if not ok or not r.can_name then
 print("ERR:UNIT_NAME_REFUSED|"..(ok and r.reason or failure(r)));print("{SENTINEL}");return
end
r.token,r.requested={j(token)},name
__civmcpUnitName=r
if r.current_name==name then print("OK:UNIT_NAME_NOOP|"..r.unit_id);print("{SENTINEL}");return end
r.entered=true
local reply=UnitManager.RequestCommand(u,cmd,{{[key]=name}})
r.returned=reply==nil or reply==true
print((r.returned and "OK:UNIT_NAME_REQUESTED|" or "MAYBE:UNIT_NAME_REQUESTED|")..r.unit_id)''', _OPTIONS)


def build_query(unit_id: int, name: str, token: str) -> str:
    return emit(f'''
local r=__civmcpUnitName
local ok,data=pcall(function()
 assert(r.token=={j(token)} and r.unit_id=={unit_id} and r.requested=={j(name, ensure_ascii=False)})
 assert(r.current_name==r.requested or (r.entered==true and r.returned==true))
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 local _,now=actor(r)
 assert(now.current_name==r.requested and now.custom_name~=nil)
 now.token,now.unit_id,now.unit_type=r.token,r.unit_id,r.unit_type
 now.before_name,now.before_custom=r.current_name,r.custom_name
 return now
end)
if ok then print("UNIT_NAME_CONFIRMED|"..encode(data)) else print("UNIT_NAME_OBSERVED|UNKNOWN") end''', _UNIT, LUA_JSON)


def confirm(rows: list[str], unit_id: int, token: str, name: str) -> str | None:
    try:
        d = decode_frame([r for r in rows if not r.startswith("ACTION_IDENTITY|")], "UNIT_NAME_CONFIRMED")
    except ValueError:
        return None
    fields = ("token", "unit_id", "unit_type", "before_name", "before_custom", "current_name", "custom_name", "display_name")
    if (not isinstance(d, dict) or d.keys() - set(fields)
            or not valid_cells([d.get(k) for k in fields], "sissbsbS")
            or d.pop("token") != token or d["unit_id"] != unit_id or not re.fullmatch(r"UNIT_[A-Z0-9_]+", d["unit_type"])
            or d["unit_type"] == "UNIT_ROCK_BAND" or not d["before_name"] or d["current_name"] != name):
        return None
    noop = d["before_name"] == d["current_name"]
    prior_custom = d.pop("before_custom")
    if d["custom_name"] != (prior_custom if noop else True):
        return None
    d.setdefault("display_name", None)
    d["name_action"] = "unchanged" if noop else "rename" if prior_custom else "name"
    tag = "UNIT_NAME_UNCHANGED" if noop else "UNIT_RENAMED" if prior_custom else "UNIT_NAMED"
    return ResultText(f"{tag}|unit:{unit_id}", kind="action", status="confirmed",
                      data={**d, "submitted": not noop, "noop": noop})
