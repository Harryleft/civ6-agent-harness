"""Optional custom naming is separate from the UnitPanel's random promotion list."""
from civ_mcp.lua._witness import SENTINEL, W_CORE, confirmed_effect, emit, j, one_row


_BAND = W_CORE + """
local function band(r)
 local u=wUnit(r.owner,r.id,"BAND_ID_CHANGED",true)
 assert(GameInfo.Units[u:GetType()].UnitType=="UNIT_ROCK_BAND","NOT_ROCK_BAND")
 assert(scopeIndex(u:GetX()) and scopeIndex(u:GetY()),"BAND_OFF_MAP")
 return u
end
"""


def build_submit(unit_id: int, name: str, token: str) -> str:
    return emit(f"""
local ok,r,u=pcall(function()
 assert(UI.IsGameCoreBusy()==false,"CORE_BUSY_OR_UNKNOWN")
 local r=wScope(Game.GetLocalPlayer(),{{id={unit_id},token={j(token)},name={j(name, ensure_ascii=False)}}})
 local unit=band(r)
 r.before=unit:GetName()
 assert(type(r.before)=="string","BAND_NAME_UNKNOWN")
 if r.before~=r.name then
  assert(wBool(GameCapabilities.HasCapability("CAPABILITY_RENAME"),"RENAME_CAPABILITY_UNKNOWN"),"RENAME_DISABLED")
  r.cmd=wInt(UnitCommandTypes.NAME_UNIT)
  r.key=wInt(UnitCommandTypes.PARAM_NAME)
  local allowed=UnitManager.CanStartCommand(unit,r.cmd,false,true)
  assert(wBool(allowed,"BAND_NAME_PERMISSION_UNKNOWN"),"CANNOT_NAME_BAND")
  assert(type(UnitManager.RequestCommand)=="function","NAME_COMMAND_UNAVAILABLE")
 end
 assert(Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false,"TURN_INACTIVE")
 unit=band(r)
 assert(unit:GetName()==r.before and UI.IsGameCoreBusy()==false and sameScope(r),"BAND_CHANGED")
 return r,unit
end)
if not ok then print("ERR:BAND_NAME_REFUSED|"..tostring(r));print("{SENTINEL}");return end
__civmcpBandName=r
if r.before==r.name then print("OK:BAND_NAME_NOOP|"..r.id);print("{SENTINEL}");return end
r.entered=true
local reply=UnitManager.RequestCommand(u,r.cmd,{{[r.key]=r.name}})
r.returned=reply==nil or reply==true
print((r.returned and "OK:BAND_NAME_REQUESTED|" or "MAYBE:BAND_NAME_REQUESTED|")..r.id)""", _BAND)


def build_query(unit_id: int, name: str, token: str) -> str:
    return emit(f"""
local r=__civmcpBandName
local ok=pcall(function()
 assert(r.token=={j(token)} and r.id=={unit_id} and r.name=={j(name, ensure_ascii=False)})
 assert(sameScope(r) and UI.IsGameCoreBusy()==false)
 assert(r.before==r.name or (r.entered==true and r.returned==true))
 assert(band(r):GetName()==r.name and UI.IsGameCoreBusy()==false and sameScope(r))
end)
if ok then print("BAND_NAME_CONFIRMED|{token}|{unit_id}|"..(r.before==r.name and "NOOP" or "NAMED"))
else print("BAND_NAME_OBSERVED|{token}|UNKNOWN") end""", _BAND)


def confirm(rows: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(rows, "BAND_NAME_CONFIRMED|", 4, forbidden=("BAND_NAME_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or row[3] not in {"NOOP", "NAMED"}:
        return None
    noop = row[3] == "NOOP"
    return confirmed_effect(f"{'BAND_NAME_UNCHANGED' if noop else 'BAND_NAMED'}|unit:{unit_id}", noop=noop)
