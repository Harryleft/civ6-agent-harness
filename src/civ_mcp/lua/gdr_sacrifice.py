"""Red Death's UNIT_SACRIFICE consumes the donor, never the recipient."""

from civ_mcp.lua._helpers import native_integer
from civ_mcp.lua._witness import SENTINEL, W_CORE, emit, j, one_row
from civ_mcp.lua.units import _matches_unit_id


# The script accepts no target coordinates. Check the recipient selected by
# the installed scenario itself before sending the irreversible command.
_TARGET = """
local function pair(r)
 local donor=wUnit(r.owner,r.id,nil,true)
 assert(wInt(donor:GetType(),0)~=r.kind,"GDR_CANNOT_SACRIFICE")
 assert(GameConfiguration.GetRuleSet()=="RULESET_SCENARIO_CIV_ROYALE","RED_DEATH_REQUIRED")
 if not m_ScenarioUnitCommands then include("CivRoyaleScenario_UnitCommandDefs") end
 local command=m_ScenarioUnitCommands.UNIT_SACRIFICE
 assert(command.EventName=="ScenarioCommand_UnitSacrifice" and command.IsVisible(donor)==true
  and command.CanUse(donor)==true and command.IsDisabled(donor)==false,"SACRIFICE_UNAVAILABLE")
 local gdr=GetSacrificeTarget(donor)
 assert(gdr and gdr:GetType()==r.kind and gdr:GetOwner()==r.owner and gdr:GetX()==r.x and gdr:GetY()==r.y,"GDR_TARGET_MISMATCH")
 local target=wInt(gdr:GetID(),0)
 assert(target%65536~=r.id%65536 and (not r.target or target==r.target),"GDR_CHANGED")
 assert(wUnit(r.owner,target,nil,true):GetType()==r.kind,"GDR_CHANGED")
 local roster=Players[r.owner]:GetUnits()
 assert(roster:FindID(r.id):GetID()==r.id and roster:FindID(target):GetID()==target,"ROSTER_CHANGED")
 r.target=target
 return donor,gdr:GetExperience()
end
"""


def build_sacrifice(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local ok,r=pcall(function()
 local owner=Game.GetLocalPlayer()
 local info=GameInfo.Units.UNIT_CRIPPLED_GDR
 assert(info and info.PromotionClass=="PROMOTION_CLASS_CRIPPLED_GDR","RED_DEATH_REQUIRED")
 local cap=0
 for promotion in GameInfo.UnitPromotions() do
  if promotion.PromotionClass==info.PromotionClass then cap=cap+1 end
 end
 local id=wInt(wUnit(owner,{unit_id},nil,true):GetID(),0)
 assert(id%65536=={unit_id}%65536,"DONOR_CHANGED")
 local r=wScope(owner,{{id=id,token={j(token)},requested={unit_id},x={x},y={y},kind=wInt(info.Index,0),
  cap=cap,cmd=wInt(UnitCommandTypes.EXECUTE_SCRIPT),key=wInt(UnitCommandTypes.PARAM_NAME),handlers={{}}}})
 assert(UI.IsGameCoreBusy()==false and sameScope(r),"GDR_SCOPE_UNAVAILABLE")
 assert(type(UnitManager.RequestCommand)=="function","COMMAND_UNAVAILABLE")
 pair(r)
 wCheckEv({{"UnitCommandStarted","UnitRemovedFromMap"}})
 r.handlers.UnitCommandStarted=function(owner,id,cmd)
  if cmd==r.cmd and wEvent(r,__civmcpGdrSacrifice,owner,id) then r.started=true end
 end
 r.handlers.UnitRemovedFromMap=function(owner,id)
  if r.started and wEvent(r,__civmcpGdrSacrifice,owner,id) then r.removed=true end
 end
 return r
end)
if not ok then print("ERR:GDR_SACRIFICE_REFUSED|"..tostring(r));print("{SENTINEL}");return end
wRetire(__civmcpGdrSacrifice);__civmcpGdrSacrifice=r
local ready,actor=pcall(function()
 assert(wArm(r),"OBSERVER_UNAVAILABLE")
 local donor,exp=pair(r)
 assert(wInt(exp:GetLevel(),1)<=r.cap,"GDR_MAX_LEVEL")
 -- CanPromote is used by the scenario in GameCore. InGame may only
 -- expose XP, so confirm the actual threshold crossing or stored delta.
 r.xp=wNonneg(exp:GetExperiencePoints())
 r.need=wNonneg(exp:GetExperienceForNextLevel())
 local canPromote=r.xp>=r.need
 if exp.CanPromote then canPromote=wBool(exp:CanPromote()) end
 if canPromote then
  assert(exp.GetStoredPromotions,"SELECT_PENDING_PROMOTION_FIRST")
  r.stored=wInt(exp:GetStoredPromotions(),0,"SELECT_PENDING_PROMOTION_FIRST")
 else
  assert(r.xp<r.need,"GDR_XP_UNKNOWN")
 end
 assert(Players[r.owner]:IsTurnActive()==true and GameConfiguration.IsPaused()==false
  and UI.IsGameCoreBusy()==false and sameScope(r),"GDR_SCOPE_CHANGED")
 return donor
end)
if not ready then wRetire(r);print("ERR:GDR_SACRIFICE_REFUSED|"..tostring(actor));print("{SENTINEL}");return end
r.entered=true
local reply=UnitManager.RequestCommand(actor,r.cmd,{{[r.key]="ScenarioCommand_UnitSacrifice"}})
r.returned=reply==nil or reply==true
print("OK:GDR_SACRIFICE_REQUESTED|"..r.id)''', W_CORE, _TARGET)


def build_query(unit_id: int, x: int, y: int, token: str) -> str:
    return emit(f'''
local r=__civmcpGdrSacrifice
local ok,effect=pcall(function()
 assert(r and r.token=={j(token)} and r.requested=={unit_id} and r.x=={x} and r.y=={y})
 assert(sameScope(r) and UI.IsGameCoreBusy()==false and r.entered and r.returned and r.started and r.removed)
 assert(GameConfiguration.GetRuleSet()=="RULESET_SCENARIO_CIV_ROYALE")
 local roster=Players[r.owner]:GetUnits()
 assert(UnitManager.GetUnit(r.owner,r.id%65536)==nil and roster:FindID(r.id)==nil)
 assert(roster:FindID(r.target):GetID()==r.target)
 local gdr=wUnit(r.owner,r.target,nil,true)
 assert(gdr:GetType()==r.kind and gdr:GetX()==r.x and gdr:GetY()==r.y)
 local exp=gdr:GetExperience()
 if r.stored~=nil then
  assert(exp:GetStoredPromotions()==r.stored+1)
  return "stored"
 end
 assert(wNonneg(exp:GetExperiencePoints())>=r.need and r.xp<r.need)
 return "xp_ready"
end)
if ok and sameScope(r) then
 wRetire(r);print("GDR_SACRIFICE_CONFIRMED|{token}|{unit_id}|"..r.id.."|"..r.target.."|"..effect)
else print("GDR_SACRIFICE_OBSERVED|{token}|UNKNOWN") end''', W_CORE)


def confirm(rows: list[str], unit_id: int, token: str) -> str | None:
    row = one_row(rows, "GDR_SACRIFICE_CONFIRMED|", 6, forbidden=("GDR_SACRIFICE_OBSERVED|",))
    if not row or row[1:3] != [token, str(unit_id)] or not _matches_unit_id(row[3], unit_id):
        return None
    try:
        target = native_integer(row[4], minimum=0, maximum=0xFFFFFFFF)
    except ValueError:
        return None
    if target % 65536 == unit_id % 65536 or row[5] not in ("xp_ready", "stored"):
        return None
    return f"GDR_SACRIFICE|unit:{row[3]}|gdr:{target}|{row[5]}"
