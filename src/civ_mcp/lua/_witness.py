from __future__ import annotations

import json
import math
import re

from civ_mcp.results import ResultText
from civ_mcp.lua._helpers import SENTINEL, _LUA_ACTION_SCOPE

j = json.dumps
W_NUM_RE = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"

W_CORE = _LUA_ACTION_SCOPE + '''
local function wNum(v,e) assert(type(v)=="number" and v==v and math.abs(v)<math.huge,e or "NUMBER_UNAVAILABLE");return v end
local function wNonneg(v,e) assert(type(v)=="number" and v>=0 and v<math.huge,e or "NUMBER_UNAVAILABLE");return v end
local function wInt(v,m,e) assert(scopeInteger(v) and (m==nil or v>=m),e or "NUMBER_UNAVAILABLE");return v end
local function wBool(v,e) assert(type(v)=="boolean",e or "BOOL_UNAVAILABLE");return v end
local function wScope(o,t)
 o=o or Game.GetLocalPlayer();t=t or {}
 t.owner,t.civ,t.seed,t.turn=o,PlayerConfigurations[o]:GetCivilizationTypeName(),GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),Game.GetCurrentGameTurn()
 return t
end
local function wRetire(r) for n,h in pairs(r and r.handlers or {}) do pcall(function() Events[n].Remove(h) end) end end
local function wCheckEv(ns,e)
 for _,n in ipairs(ns) do local ev=Events and Events[n];assert(ev and type(ev.Add)=="function" and type(ev.Remove)=="function",e or "OBSERVER_UNAVAILABLE") end
end
local function wArm(r) return pcall(function() for n,h in pairs(r.handlers) do assert(Events[n].Add(h)~=false) end end) end
local function wOwnerEvent(r,active,owner)
 return active==r and r.entered==true and owner==r.owner and sameScope(r)
end
local function wEvent(r,active,owner,id)
 return id~=nil and id==r.id and wOwnerEvent(r,active,owner)
end
local function wUnit(o,id,e,ex)
 local u=UnitManager.GetUnit(o,id%65536)
 assert(u and u:GetOwner()==o and (ex and u:GetID()==id or not ex and (id<65536 or u:GetID()==id)),e or "UNIT_ID_CHANGED")
 return u
end
local function wCity(o,id,e)
 local c=CityManager.GetCity(o,id%65536);assert(c and c:GetOwner()==o and c:GetID()==id,e or "CITY_ID_CHANGED");return c
end
local function wField(r,fn,v,exp) local ok,x=pcall(fn);if not ok or not v(x) then return false end;if x~=exp then r.invalid=true end;return true end
local function wEntity(r,ent,b,spec)
 local k=true;for _,f in ipairs(spec) do if not wField(r,function() return ent[f[1]](ent) end,f[3],b[f[2]]) then k=false end end;return k and not r.invalid
end
'''

W_CORE_SCOPE = '''
local function coreScope(r)
 if r.invalid then return false end
 local k=true
 local function chk(fn,v,exp) local ok,x=pcall(fn);if not ok or not v(x) then k=false elseif x~=exp then r.invalid=true end end
 local function ig(v) return type(v)=="number" and v==v and math.abs(v)<math.huge and v%1==0 end
 local function cv(v) return type(v)=="string" and v:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil end
 chk(function() return PlayerConfigurations[r.owner]:GetCivilizationTypeName() end,cv,r.civ)
 chk(function() return GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED") end,ig,r.seed)
 chk(function() return Game.GetCurrentGameTurn() end,ig,r.turn)
 if r.target~=nil then chk(function() return PlayerConfigurations[r.target]:GetCivilizationTypeName() end,cv,r.targetCiv) end
 return k and not r.invalid
end
'''

W_PRESSURES = '''
local function wPressures(city,trackedReligion)
 local rows=city:GetReligion():GetReligionsInCity();assert(type(rows)=="table","PRESSURE_UNAVAILABLE")
 local vals,followers={},nil
 for _,row in pairs(rows) do
  assert(type(row)=="table" and scopeInteger(row.Religion) and row.Religion>=-1 and vals[row.Religion]==nil and type(row.Pressure)=="number" and row.Pressure>=0 and row.Pressure<math.huge,"PRESSURE_UNAVAILABLE")
  vals[row.Religion]=row.Pressure
  if row.Religion==trackedReligion and scopeIndex(row.Followers) then followers=row.Followers end
 end
 return vals,followers
end
'''


def emit(body: str, *ctx: str) -> str:
    return "\n".join((*ctx, body, f'print("{SENTINEL}")'))


def one_row(
    lines: list[str],
    prefix: str | tuple[str, ...],
    length: int | tuple[int, ...] | None = None,
    *,
    forbidden: tuple[str, ...] = (),
) -> list[str] | None:
    if any(line.startswith(("ERR:", "MAYBE:", "Error:", *forbidden)) for line in lines):
        return None
    rows = [line.split("|") for line in lines if line.startswith(prefix)]
    if len(rows) != 1:
        return None
    row = rows[0]
    if length is not None and (len(row) != length if isinstance(length, int) else len(row) not in length):
        return None
    return row


def finite_num(text: str, *, minimum: float | None = None, maximum: float | None = None) -> float | None:
    try:
        v = float(text)
    except ValueError:
        return None
    if not math.isfinite(v) or (minimum is not None and v < minimum) or (maximum is not None and v > maximum):
        return None
    return v


def fmt_num(value: float) -> str:
    return str(int(value)) if value == int(value) else str(value)


def purchase_balance_matches(cost_field: str, balance_field: str, currency_label: str) -> bool:
    cost = re.fullmatch(rf"cost:({W_NUM_RE})", cost_field)
    balances = re.fullmatch(rf"{currency_label}:({W_NUM_RE})->({W_NUM_RE})", balance_field)
    if cost is None or balances is None:
        return False
    price = finite_num(cost[1], minimum=0)
    before, after = (finite_num(value, minimum=0) for value in balances.groups())
    if price is None or before is None or after is None:
        return False
    # Reject nonzero significands that underflow to zero on the wire.
    for text, value in zip((cost[1], *balances.groups()), (price, before, after)):
        if value == 0 and any(d in "123456789" for d in text.lower().split("e")[0]):
            return False
    return before - price == after and (price == 0 or after < before)


def confirmed_effect(message: str, *, noop: bool) -> str:
    if noop:
        return ResultText(message, kind="action", status="confirmed", data={"submitted": False, "noop": True})
    return message
