from dataclasses import dataclass


@dataclass(frozen=True)
class Request:
    unit_id: int
    action: str
    target: tuple[int, int] | None
    owner: int
    token: str


# Bind the command hash in addition to the actor and the observed effect.
# Arming precedes each handler's final identity and eligibility recheck.
COMMAND_OBSERVER = '''
local function armCommand(r,command)
 wCheckEv({"UnitCommandStarted"})
 r.handlers=r.handlers or {}
 r.handlers.UnitCommandStarted=function(owner,id,hash)
  if r.entered and r.owner==owner and r.id==id and sameScope(r) then
   if r.started or hash~=command then r.invalid=true else r.started=true end
  end
 end
 assert(wArm(r),"COMMAND_OBSERVER_UNAVAILABLE")
end
'''
