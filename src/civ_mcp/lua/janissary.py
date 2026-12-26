"""City-specific Janissary rule preview, independent of native BUILD/PURCHASE eligibility."""
import re


LUA_JANISSARY_POPULATION = r"""
local function janissaryPopulation(item)
 if item.UnitType~="UNIT_SULEIMAN_JANISSARY" then return "" end
 local popOK,pop=pcall(function() return pCity:GetPopulation() end)
 local minimum=item.PrereqPopulation
 -- The modifier is conditional on original ownership, unlike the population floor.
 -- This describes creation only, never an upgrade or an observed population debit.
 local ok,delta=pcall(function()
  local founder=pCity:GetOriginalOwner()
  assert(integer(founder) and founder>=0 and pCity:GetOwner()==me)
  local id="JANISSARY_LOSE_POPULATION_IN_FOUNDED_CITIES"
  local rule=GameInfo.Modifiers[id]
  assert(rule.ModifierType=="MODIFIER_PLAYER_CITIES_CHANGE_POPULATION_CREATE_UNIT"
    and rule.SubjectRequirementSetId=="JANISSARY_CITY_FOUNDED")
  local args={}
  for row in GameInfo.ModifierArguments() do
   if row.ModifierId==id then args[row.Name]=row.Value end
  end
  local amount=tonumber(args.Amount)
  assert(args.UnitType==item.UnitType and integer(amount) and amount<0)
  return founder==me and amount or 0
 end)
 return "|POPULATION="..(popOK and integer(pop) and pop>=0 and pop or "?")..","..
  (integer(minimum) and minimum>=0 and minimum or "?")..","..(ok and delta or "?")
end
"""


def parse_janissary_population(kind, name, raw):
    if ((kind, name) != ("UNIT", "UNIT_SULEIMAN_JANISSARY")
            or not re.fullmatch(r"([0-9]+|\?),([0-9]+|\?),(0|-[1-9][0-9]*|\?)", raw)):
        raise ValueError("Invalid Janissary population rule")
    return {key: None if value == "?" else int(value)
            for key, value in zip(("current", "minimum", "change_on_creation"), raw.split(","))}
