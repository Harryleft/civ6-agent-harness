import re

from civ_mcp.lua._witness import one_row
from civ_mcp.results import ResultText


LUA_UNIT_NAMES = '''
local function unitNames(u,info)
 local function readable(v) return type(v)=="string" and #v>0 and #v<=1024 end
 local ok,name=pcall(function()return u:GetName() end)
 if not ok or not readable(name) then return {} end
 local names={current_name=name}
 local known,base=pcall(function()
  if info then return info.Name end
  local kind=u:GetType()
  local row=GameInfo.Units[kind]
  if row.Index==nil or row.Index==kind then return row.Name end
 end)
 if known and readable(base) then names.custom_name=name~=base end
 local shown,display=pcall(function()return Locale.Lookup(name) end)
 if shown and readable(display) then names.display_name=display end
 return names
end
'''


LUA_NAME_TRANSFER = LUA_UNIT_NAMES + '''
local function nameSnapshot(u)
 local function hex(s)
  if not s then return "?" end
  return (s:gsub(".",function(c)return string.format("%02x",string.byte(c)) end))
 end
 local id,owner=u:GetID(),u:GetOwner()
 local n=unitNames(u)
 local ok,now=pcall(function()return unitNames(wUnit(owner,id,nil,true)) end)
 if not ok or now.current_name~=n.current_name or now.custom_name~=n.custom_name then n={} end
 return table.concat({id,hex(n.current_name),hex(n.display_name),tostring(n.custom_name)},",")
end
'''


def _read_snapshot(value: str, unit_id: int) -> dict:
    def decode(field):
        if field == "?":
            return None
        if not re.fullmatch("[0-9a-f]{2,2048}", field):
            raise ValueError("Invalid unit name")
        return bytes.fromhex(field).decode("utf-8")

    native_id, current, display, custom = value.split(",")
    if (native_id != str(unit_id) or custom not in {"true", "false", "nil"}
            or current == "?" and (display != "?" or custom != "nil")):
        raise ValueError("Invalid unit name evidence")
    return {"unit_id": unit_id, "current_name": decode(current), "display_name": decode(display),
            "custom_name": None if custom == "nil" else custom == "true"}


def name_transfer(message: str, lines: list[str], token: str, source_ids: tuple[int, ...], result_id: int) -> ResultText:
    ids = (*source_ids, result_id)
    row = one_row(lines, "UNIT_NAME_TRANSFER|", len(ids) + 2)
    try:
        if not row or row[1] != token:
            raise ValueError("Missing unit name evidence")
        *before, after = [_read_snapshot(value, uid) for value, uid in zip(row[2:], ids, strict=True)]
    except ValueError:
        *before, after = [dict(unit_id=uid, current_name=None, display_name=None, custom_name=None) for uid in ids]
    for source in before:
        source["name_retained"] = None
        if source["custom_name"] is True and after["custom_name"] is not None:
            source["name_retained"] = after["custom_name"] and source["current_name"] == after["current_name"]
    return ResultText(message, kind="action", status="confirmed", data={"name_transfer": {"before": before, "after": after}})
