"""Optional kill attribution for a scoped Slinger shot. Never infer it from an empty tile."""

from civ_mcp.lua._witness import one_row


SLINGER_WITNESS = r'''
local function observeSlinger(r,actor)
 local function archery()
  local ok,value=pcall(function()
   local idx=GameInfo.Technologies.TECH_ARCHERY.Index
   assert(scopeIndex(idx))
   return Players[r.owner]:GetTechs():HasBoostBeenTriggered(idx)
  end)
  if ok and type(value)=="boolean" then return tostring(value) end
  return "unknown"
 end
 local before=archery()
 local attacks=actor:GetAttacksRemaining()
 local killed,conflict=false,false
 -- The interturn observer needs only the victim. Here an event without
 -- both full identities cannot attribute a death to this particular shot.
 local function onDeath(owner,id,killer,source)
  if __civmcpUnitAttack~=r or r.entered~=true or owner~=r.targetOwner or id~=r.defender or not sameScope(r) then return end
  if killer==r.owner and source==r.actor then killed=true else conflict=true end
 end
 wCheckEv({"UnitKilledInCombat"})
 r.handlers.UnitKilledInCombat=onDeath
 assert(Events.UnitKilledInCombat.Add(onDeath)~=false)
 r.slingerKill=function(u)
  if r.invalid or not killed or conflict or not r.combat or not r.armed or not r.returned or not u then return end
  if u:GetID()~=r.actor or u:GetOwner()~=r.owner or GameInfo.Units[u:GetType()].UnitType~="UNIT_SLINGER" then return end
  local left=u:GetAttacksRemaining()
  if not scopeIndex(left) or left>=attacks or not sameScope(r) or UI.IsGameCoreBusy()~=false then return end
  if PlayersVisibility[r.owner]:IsVisible(r.x,r.y)~=true or Players[r.targetOwner]:GetUnits():FindID(r.defender)~=nil then return end
  local after=archery()
  if r.invalid or conflict or __civmcpUnitAttack~=r or UI.IsGameCoreBusy()~=false or not sameScope(r) then return end
  return table.concat({"SLINGER_KILL",r.token,r.owner,r.actor,r.x,r.y,r.targetOwner,r.defender,before,after},"|")
 end
end
'''


def slinger_kill(rows: list[str], token: str, owner: int, actor: int, target: tuple[int, int],
                 victim: tuple[int | None, int | None] | None = None) -> str | None:
    row = one_row(rows, "SLINGER_KILL|", 10)
    if not row or row[1] != token or not all(f.isdecimal() for f in row[2:8]):
        return None
    source, full_id, x, y, enemy, unit_id = map(int, row[2:8])
    if (source != owner or full_id % 65536 != actor % 65536 or (actor >= 65536 and actor != full_id)
            or (x, y) != target or enemy == owner or enemy > 63
            or (victim is not None and victim != (enemy, unit_id))
            or any(v not in {"true", "false", "unknown"} for v in row[8:])):
        return None
    return f"target_killed:{enemy}:{unit_id}|TECH_ARCHERY_boost:{row[8]}->{row[9]}"
