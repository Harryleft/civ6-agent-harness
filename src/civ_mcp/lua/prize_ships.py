"""Optional Sea Dog evidence. It never authorizes or confirms the attack itself."""

import re

from civ_mcp.lua._witness import one_row


PRIZE_WATCH = """
local function watchPrize(r,actor,defender)
 local info=GameInfo.Units[defender:GetType()]
 if GameInfo.Units[actor:GetType()].UnitType~="UNIT_ENGLISH_SEADOG" or info.Domain~="DOMAIN_SEA" then return end
 local prior={}
 for _,u in Players[r.owner]:GetUnits():Members() do prior[wInt(u:GetID(),0)]=true end
 assert(prior[r.actor])
 local function captured(owner,id,original,captor)
  if __civmcpUnitAttack~=r or not r.entered or owner~=r.targetOwner or id~=r.defender or not sameScope(r) then return end
  if captor~=r.owner or r.captureOwner~=nil then r.captureConflict=true
  elseif scopePlayer(original) then r.captureOwner=original end
 end
 wCheckEv({"UnitCaptured"})
 r.handlers.UnitCaptured=captured
 if Events.UnitCaptured.Add(captured)~=false then r.priorShips,r.shipType=prior,info.UnitType end
end
"""

PRIZE_OBSERVATION = """
pcall(function()
 local r=original
 if r.invalid or not r.priorShips or not r.combat or r.captureOwner==nil or r.captureConflict or not attacker then return end
 assert(PlayersVisibility[me]:IsVisible(r.x,r.y)==true and UI.IsGameCoreBusy()==false)
 local ship
 for _,u in Players[me]:GetUnits():Members() do
  if u:GetOwner()==me and not r.priorShips[u:GetID()] and u:GetX()==r.x and u:GetY()==r.y
   and GameInfo.Units[u:GetType()].UnitType==r.shipType and u:GetOriginalOwner()==r.captureOwner then
   assert(not ship and scopeIndex(u:GetID()));ship=u:GetID()
  end
 end
 if ship and sameScope(r) then
  print(table.concat({"PRIZE_SHIP",r.token,r.owner,r.actor,r.targetOwner,r.defender,r.x,r.y,r.shipType,ship},"|"))
 end
end)
"""


def observed_prize(rows, token, owner, actor, target, before, receipt):
    row = one_row(rows, "PRIZE_SHIP|", 10)
    if not row or not token or not receipt.startswith("RANGE_ATTACK|target:" + row[8] + " at "):
        return None
    if (row[1:3] != [token, str(owner)] or not row[3].isdecimal()
            or int(row[3]) % 65536 != actor % 65536 or (actor >= 65536 and int(row[3]) != actor)
            or row[4:8] != [str(before.get("target_owner")), str(before.get("target_id")), *map(str, target)]
            or not re.fullmatch(r"UNIT_[A-Z0-9_]+", row[8]) or not row[9].isdecimal()
            or row[9] == row[3] or "TARGET_NOT_VISIBLE" in rows or "EMPTY" in rows):
        return None
    # Require the new friendly ship in the independent combat tile read as well.
    if sum(line.startswith(f"UNIT|{row[8]}|") and line.endswith(f"|owner:{owner}|id:{row[9]}") for line in rows) != 1:
        return None
    return f"PRIZE_SHIP_CAPTURED|{row[8]}|unit:{row[9]}"
