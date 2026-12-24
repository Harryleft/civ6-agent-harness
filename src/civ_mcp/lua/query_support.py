from __future__ import annotations

import json
import math

from civ_mcp.lua._json_wire import PRECISE_NUMBER, lua_json_encoder
from civ_mcp.lua._query_lib import LUA_INT


def _finite_number(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Native public report contains a non-finite number")
    return value


def parse_json_observation(rows: list[str], *, payload_key: str, payload_type: type) -> dict:
    values = [row.split("|", 1)[1] for row in rows if row.startswith("PUBLIC_REPORT|")]
    if len(values) != 1:
        return {"status": "unknown", "error": "Native public report unavailable", payload_key: None}
    value = json.loads(values[0], parse_float=_finite_number, parse_constant=_finite_number)
    if not isinstance(value, dict):
        raise ValueError("Native public report is not a JSON object")
    status, identity, fields = value.get("status"), value.get("identity"), value.get("unknown_fields")
    if (type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or status not in ("ready", "partial", "unknown") or payload_key not in value
            or not isinstance(identity, dict) or not {"civilization", "seed", "player_id", "turn"} <= identity.keys()
            or not isinstance(fields, list) or any(not isinstance(f, str) for f in fields)):
        raise ValueError("Native public report is missing its version, status, identity or unknown-field list")
    payload = value[payload_key]
    if status == "unknown":
        if payload is not None or not isinstance(value.get("error"), str) or not value["error"]:
            raise ValueError("Native public report lacks an explanation for the unknown result")
    elif not isinstance(payload, payload_type):
        raise ValueError("Native public report is missing its section data")
    return value


def city_literal(city_id: int) -> str:
    # Lua 5.1 parses literals as doubles. A rounded request can select
    # another valid city even when both ownership checks succeed.
    if type(city_id) is not int or not 0 <= city_id < 2**53:
        raise ValueError("city_id must be a nonnegative full city ID below 2**53")
    return str(city_id)


def json_query_header(*, precise_numbers: bool = False) -> str:
    number = PRECISE_NUMBER if precise_numbers else "tostring(v)"
    encoder = lua_json_encoder(number=number, stop_at_first_hole=True)
    return encoder + _LUA_OBSERVATION + _WORLD_START


async def read_city_report(game, city_id, view, *, build, brief, payload_key):
    from civ_mcp.snapshot import pending_facts

    if view not in ("brief", "structured", "evidence"):
        raise ValueError("view must be brief, structured or evidence")
    source = build(city_id, evidence=view == "evidence")
    pending = pending_facts(game)
    if any(pending.values()):
        return dict(schema_version=1, status="blocked", pending=pending,
                    error="Confirm the original pending operation first.")
    rows = await game.conn.execute_write(source, timeout=30.0)
    data = parse_json_observation(rows, payload_key=payload_key, payload_type=list)
    if data["status"] == "unknown" and city_id is not None:
        data["next_command"] = "city list"
    if view != "brief":
        return data
    summary = dict(schema_version=1, status=data["status"], report=brief(data))
    summary.update((k, data[k]) for k in ("error", "next_command") if k in data)
    return summary


_LUA_OBSERVATION = r'''
local unknown,seenUnknown=A(),{}
local function missing(label) if not seenUnknown[label] then unknown[#unknown+1]=label; seenUnknown[label]=true end; return NULL end
local function read(label,fn)
 local ok,v=pcall(fn)
 if not ok or v==nil or (type(v)=="number" and (v~=v or math.abs(v)==math.huge)) then return missing(label) end
 return v
end
local function readTyped(label,fn,kind)
 local value=read(label,fn)
 if type(value)~=kind then return missing(label) end
 return value
end
'''

_WORLD_START = LUA_INT + r'''
local me,turn=Game.GetLocalPlayer(),Game.GetCurrentGameTurn()
local seed,civ=GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED"),PlayerConfigurations[me]:GetCivilizationTypeName()
local p,vis=Players[me],PlayersVisibility[me]
local function queryWorldKnown(pl,gt,gs,cv)
 return integer(pl) and pl>=0 and pl<=63 and integer(gt) and gt>=0 and integer(gs)
  and type(cv)=="string" and cv:match("^CIVILIZATION_[A-Z0-9_]+$")~=nil
end
local function queryWorldStable()
 if not queryWorldKnown(me,turn,seed,civ) then missing("world.identity"); return false end
 local ok,same=pcall(function() return Game.GetLocalPlayer()==me and Game.GetCurrentGameTurn()==turn
  and GameConfiguration.GetValue("GAME_SYNC_RANDOM_SEED")==seed and PlayerConfigurations[me]:GetCivilizationTypeName()==civ end)
 return ok and same
end
'''
