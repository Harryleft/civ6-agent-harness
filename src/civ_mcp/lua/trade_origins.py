"""Trader relocation choices. Native transfer permission is independent of route slots."""

from civ_mcp.lua._helpers import LUA_GAME_TERMINAL
from civ_mcp.lua._json_wire import LUA_JSON, decode_versioned_rows, valid_cells
from civ_mcp.lua._query_lib import LUA_TRADER_ROUTES
from civ_mcp.lua._witness import W_CORE, emit


LUA_TRANSFER = '''
local function traderOnRoute(owner,id)
 for _,route in ipairs(routesFor(owner)) do
  if route.TraderUnitID==id then return true end
 end
 return false
end
local function transferOperation(x,y)
 local op=GameInfo.UnitOperations["UNITOPERATION_TELEPORT_TO_CITY"].Hash
 local px,py=UnitOperationTypes.PARAM_X,UnitOperationTypes.PARAM_Y
 assert(scopeInteger(op) and px~=py,"OPERATION_UNAVAILABLE")
 return op,{[px]=x,[py]=y}
end
'''


def build(unit_id: int) -> str:
    if type(unit_id) is not int or not 0 <= unit_id <= 0xFFFFFFFF:
        raise ValueError("Expected a full trader ID")
    return emit(f"local id={unit_id}\n" + r'''
local rows,add=rowSink()
local function collect()
 local scope=wScope()
 local me=scope.owner
 local function unavailable()
  if gameTerminal(me) then return "GAME_OVER" end
  assert(UI.IsGameCoreBusy()==false)
  if wBool(GameConfiguration.IsPaused()) or not wBool(Players[me]:IsTurnActive()) then return "INACTIVE_TURN" end
  if traderOnRoute(me,id) then return "TRADER_ALREADY_HAS_ROUTE" end
 end
 local unit=UnitManager.GetUnit(me,id%65536)
 if not unit then return "TRADER_MISSING" end
 if wInt(unit:GetID(),0)~=id or wInt(unit:GetOwner(),0)~=me then return "TRADER_ID_CHANGED" end
 local kind=wInt(unit:GetType(),0)
 if not wBool(GameInfo.Units[kind].MakeTradeRoute) then return "NOT_A_TRADER" end
 local reason=unavailable()
 if reason then return reason end
 local x,y=wInt(unit:GetX(),0),wInt(unit:GetY(),0)
 local origin=CityManager.GetCityAt(x,y)
 if not origin or wInt(origin:GetOwner(),0)~=me then return "ORIGIN_NOT_OWNED" end
 local from=wInt(origin:GetID(),0)
 local function checkCity(cid,cx,cy)
  local c=CityManager.GetCityAt(cx,cy)
  assert(c and c:GetID()==cid and c:GetOwner()==me and c:GetX()==cx and c:GetY()==cy)
 end
 local function allowed(actor,cx,cy)
  local op,params=transferOperation(cx,cy)
  return wBool(UnitManager.CanStartOperation(actor,op,nil,params))
 end
 -- TradeOriginChooser checks other owned cities individually. An idle
 -- trader need not have permission to start a route in order to relocate.
 local found=false
 for _,city in Players[me]:GetCities():Members() do
  local cid,cx,cy=wInt(city:GetID(),0),wInt(city:GetX(),0),wInt(city:GetY(),0)
  assert(city:GetOwner()==me)
  if cid==from then
   assert(not found and cx==x and cy==y)
   found=true
  elseif allowed(unit,cx,cy) then
   add("CITY",cid,Locale.Lookup(city:GetName()),cx,cy)
  end
 end
 assert(found)
 local current=wUnit(me,id,nil,true)
 for _,row in ipairs(rows) do
  assert(allowed(current,row[4],row[5]))
  checkCity(row[2],row[4],row[5])
 end
 checkCity(from,x,y)
 current=wUnit(me,id,nil,true)
 assert(current:GetType()==kind and current:GetX()==x and current:GetY()==y)
 assert(not unavailable() and sameScope(scope))
 return "OK"
end
local ok,reason=pcall(collect)
if not ok then rows,add=rowSink();reason="UNKNOWN" end
add("ORIGINS",id,reason)
print("TRADE_ORIGINS_JSON|"..encode({schema_version=2,row_count=#rows,rows=rows}))
''', W_CORE, LUA_GAME_TERMINAL, LUA_TRADER_ROUTES, LUA_TRANSFER, LUA_JSON)


def parse(lines: list[str], unit_id: int) -> dict:
    version, rows = decode_versioned_rows(lines, "TRADE_ORIGINS_JSON")
    if version != 2 or not rows or not valid_cells(rows[-1], "sis") or rows[-1][:2] != ["ORIGINS", unit_id]:
        raise ValueError("Missing or mismatched trader transfer receipt")
    reason = rows.pop()[2]
    if reason != "OK":
        if rows or reason not in {"GAME_OVER", "INACTIVE_TURN", "TRADER_ALREADY_HAS_ROUTE", "TRADER_MISSING",
                                  "TRADER_ID_CHANGED", "NOT_A_TRADER", "ORIGIN_NOT_OWNED"}:
            raise ValueError("Trader transfer eligibility unknown")
        return {"status": "observed", "unit_id": unit_id, "origins": None, "reason": reason}
    cities = []
    for row in rows:
        if (not valid_cells(row, "sisii") or row[0] != "CITY" or min(row[1], row[3], row[4]) < 0
                or not row[2].strip()):
            raise ValueError("Malformed trader transfer city")
        cities.append(dict(city_id=row[1], name=row[2], x=row[3], y=row[4]))
    if len({c["city_id"] for c in cities}) != len(cities) or len({(c["x"], c["y"]) for c in cities}) != len(cities):
        raise ValueError("Conflicting trader transfer cities")
    return {"status": "observed", "unit_id": unit_id, "origins": cities}
