"""Optional native evidence for Great Scientist advice and activation."""
import re

from civ_mcp.lua._json_wire import LUA_JSON, loads, valid_cells


# Keep the baseline on the original activation receipt. A later confirmation
# must not replace it with the already-boosted research state.
SCIENTIST_RESEARCH = '''
local function scientistResearch(owner)
 local te=Players[owner]:GetTechs()
 local techs={}
 for tech in GameInfo.Technologies() do
  local i,key=count(tech.Index),tech.TechnologyType
  local revealed=true
  if te.IsTechRevealed~=nil then revealed=wBool(te:IsTechRevealed(i)) end
  if revealed then
   assert(type(key)=="string" and key:match("^TECH_[A-Z0-9_]+$") and not techs[key])
   techs[key]={index=i,boost=wBool(te:HasBoostBeenTriggered(i)),done=wBool(te:HasTech(i)),
               progress=wNonneg(te:GetResearchProgress(i))}
  end
 end
 assert(next(techs))
 local ok,rate=pcall(function() return wNonneg(te:GetScienceYield()) end)
 return {techs=techs,rate=ok and rate or nil}
end
'''

SCIENTIST_CHANGES = LUA_JSON + SCIENTIST_RESEARCH + '''
local function scientistChanges(r)
 local before=assert(r.research)
 local after=scientistResearch(r.owner)
 local changes=A()
 for key,a in pairs(before.techs) do
  local b=after.techs[key]
  if b then
   assert(a.index==b.index)
   if a.boost~=b.boost or a.done~=b.done or a.progress~=b.progress then
    changes[#changes+1]=A({key,a.boost,b.boost,a.done,b.done,a.progress,b.progress})
   end
  end
 end
 local partial=false
 for key in pairs(before.techs) do if not after.techs[key] then partial=true end end
 for key in pairs(after.techs) do if not before.techs[key] then partial=true end end
 local rates
 if before.rate and after.rate then rates=A({before.rate,after.rate}) end
 return encode({changes=changes,partial=partial,rates=rates})
end
'''


def research_note(payload: str) -> str:
    """Only describe comparable observations. The specific modifier is not witnessed."""
    unknown = "tech changes unknown"
    try:
        data = loads(payload)
    except ValueError:
        return unknown
    if (type(data) is not dict or type(data.get("changes")) is not list
            or type(data.get("partial")) is not bool):
        return unknown
    seen, changes = set(), []
    for row in data["changes"]:
        if (type(row) is not list or not valid_cells(row, "sbbbbnn")
                or not re.fullmatch(r"TECH_[A-Z0-9_]+", row[0]) or row[0] in seen or min(row[5:]) < 0):
            return unknown
        key, boosted, now_boosted, done, now_done, before, after = row
        seen.add(key)
        facts = []
        if boosted != now_boosted:
            facts.append("boost" if now_boosted else "boost cleared")
        if done != now_done:
            facts.append("completed" if now_done else "completion cleared")
        if before != after:
            facts.append(f"progress {before}->{after}")
        if facts:
            changes.append(key + " " + ", ".join(facts))
    notes = sorted(changes) or [unknown if data["partial"] else "no visible tech changes observed"]
    if changes and data["partial"]:
        notes.append("partial visibility")
    rates = data.get("rates")
    if type(rates) is list and valid_cells(rates, "nn") and min(rates) >= 0:
        notes.append(f"science per turn {rates[0]}->{rates[1]}")
    return "; ".join(notes) + " (attribution unverified)"
