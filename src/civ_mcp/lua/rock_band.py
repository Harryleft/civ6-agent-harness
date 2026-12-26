"""InGame rock band venue hints, permission and event-backed performance receipts."""
import re

from civ_mcp.lua._json_wire import LUA_JSON, decode_frame
from civ_mcp.lua._local_operation import LOCAL_OPERATION, observe_local, submit_local
from civ_mcp.lua._witness import emit, one_row
from civ_mcp.results import query_result


def build_status(unit_id: int) -> str:
    return emit('''
local ok,data=pcall(function()
 local r,unit=actorReceipt(UNIT_ID,"UNIT_ROCK_BAND")
 local rock=unit:GetRockBand()
 local data={unit_id=r.id,owner=r.owner,turn=r.turn,x=r.x,y=r.y}
 local function read(name,fn)
  local known,val=pcall(fn)
  if known then data[name]=val else data[name]=NULL end
 end
 read("level",function()return wInt(rock:GetRockBandLevel(),0)end)
 read("album_sales",function()return wInt(rock:GetAlbumSales(),0)end)
 read("max_level",function()return wBool(rock:IsMaxLevel())end)
 read("max_promotions",function()return wBool(rock:IsMaxPromotions())end)
 read("moves",function()return wNonneg(unit:GetMovesRemaining())end)
 read("can_perform",function()
  assert(UI.IsGameCoreBusy()==false)
  return permitted(unit,operation("UNITOPERATION_TOURISM_BOMB"))
 end)
 -- Native highlights suggest destinations, never permission to perform remotely.
 read("venues",function()
  local plots,venues=rock:GetActivationHighlightPlots(),A()
  for i,index in pairs(plots) do
   assert(wInt(i,1)<=#plots)
   local plot=Map.GetPlotByIndex(wInt(index,0))
   venues[i]=A({wInt(plot:GetX(),0),wInt(plot:GetY(),0)})
  end
  for i=1,#plots do assert(venues[i]) end
  return venues
 end)
 local current,owned=actors(r)
 assert(current and owned,"ACTOR_CHANGED")
 return data
end)
print("ROCK_BAND|"..encode(ok and data or {error=tostring(data)}))'''.replace("UNIT_ID", str(unit_id)), LOCAL_OPERATION, LUA_JSON)


def parse_status(lines: list[str], unit_id: int) -> str:
    try:
        data = decode_frame(lines, "ROCK_BAND")
        fields = {"level", "album_sales", "max_level", "max_promotions", "moves", "can_perform", "venues"}
        if not isinstance(data, dict) or data.get("unit_id") != unit_id or set(data) != fields | {"unit_id", "owner", "turn", "x", "y"}:
            raise ValueError
    except ValueError:
        return query_result({"status": "unknown", "unit_id": unit_id, "error": "Rock band identity or status unavailable."})
    unknown = sorted(name for name in fields if data[name] is None)
    return query_result({**data, "status": "partial" if unknown else "observed", "unknown_fields": unknown})


def build_concert(unit_id: int, token: str) -> str:
    return submit_local(unit_id, token, tag="CONCERT", kind="UNIT_ROCK_BAND", operation="UNITOPERATION_TOURISM_BOMB",
                        context='''
local function baseline(r,unit)
 assert(GameInfo.Unit_RockbandResults_XP2,"RESULT_TABLE_UNAVAILABLE")
 local rock=unit:GetRockBand()
 r.sales=wInt(rock:GetAlbumSales(),0)
 r.level=wInt(rock:GetRockBandLevel(),0)
 r.max=wBool(rock:IsMaxLevel())
end
local function recheck(r,unit,owned)
 for _,u in ipairs({unit,owned}) do
  local rock=u:GetRockBand()
  assert(rock:GetAlbumSales()==r.sales and rock:GetRockBandLevel()==r.level and rock:IsMaxLevel()==r.max,"BAND_CHANGED")
 end
end
''', observer='''
r.handlers.PostTourismBomb=function(owner,id,x,y,result,tourism)
 if not matches(owner,id) then return end
 if r.result or x~=r.x or y~=r.y or not scopeIndex(result) or not scopeIndex(tourism) then
  r.invalid=true
 else r.result,r.tourism=result,tourism end
end
''')


def build_concert_query(unit_id: int, token: str) -> str:
    return observe_local(unit_id, token, tag="CONCERT", context='''
local function effect(r,unit,owned)
 assert(r.result,"CONCERT_EVENT_MISSING")
 local row=GameInfo.Unit_RockbandResults_XP2[r.result]
 assert(row and type(row.ResultType)=="string" and row.ResultType:match("^RESULT_[A-Z0-9_]+$"),"RESULT_UNAVAILABLE")
 local stars=wInt(row.PerformanceStars,1)
 local died=wBool(row.Dies)
 local detail="venue:"..r.x..","..r.y.."|result:"..row.ResultType.."|stars:"..stars.."|tourism:"..r.tourism.."|disbanded:"..tostring(died)
 if died then
  assert(r.removed and unit==nil and owned==nil,"DISBANDMENT_UNCONFIRMED")
  return detail
 end
 assert(not r.removed and unit and owned,"SURVIVAL_UNCONFIRMED")
 local sales=r.sales+wInt(row.AlbumSales,0)
 local level=r.level+((wBool(row.GainsLevel) and not r.max) and 1 or 0)
 for _,actor in ipairs({unit,owned}) do
  local rock=actor:GetRockBand()
  assert(rock:GetAlbumSales()==sales and rock:GetRockBandLevel()==level,"BAND_EFFECT_UNCONFIRMED")
 end
 return detail.."|album_sales:"..r.sales.."->"..sales.."|level:"..r.level.."->"..level
end
''')


def parse_concert(lines: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(lines, "CONCERT_CONFIRMED|", (8, 10), forbidden=("CONCERT_OBSERVED|",))
    if row and row[1:3] == [token, str(unit_id)]:
        detail = "|".join(row[3:])
        if re.fullmatch(r"venue:[0-9]+,[0-9]+\|result:RESULT_[A-Z0-9_]+\|stars:[1-9][0-9]*\|tourism:[0-9]+\|"
                        r"disbanded:(?:true|false\|album_sales:[0-9]+->[0-9]+\|level:[0-9]+->[0-9]+)", detail):
            return f"CONCERT_PERFORMED|unit:{unit_id}|{detail}"
    return None
