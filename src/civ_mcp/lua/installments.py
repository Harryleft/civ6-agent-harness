"""Read enacted gold and resource terms independently of working deals and cached treasury yields."""

import re

from civ_mcp.lua._query_lib import LUA_DENSE_LEN, LUA_INT

# Native GetPlayerDeals and FindItemsByType return nil for no matches. A failed
# call, malformed list or unverified term instead invalidates the entire list.
LUA_INSTALLMENTS = LUA_INT + LUA_DENSE_LEN + r'''
local function activeTerms(me,target,turn,resources)
 local result=A()
 local function collect(other)
  local deals=DealManager.GetPlayerDeals(me,other)
  if deals==nil then return end
  assert(_denseLen(deals))
  for _,deal in ipairs(deals) do
   for _,payer in ipairs({me,other}) do
    local kind=DealItemTypes[resources and "RESOURCES" or "GOLD"]
    assert(integer(kind))
    local items=deal:FindItemsByType(kind,DealItemSubTypes.NONE,payer)
    if items~=nil then
     assert(_denseLen(items))
     for _,item in ipairs(items) do
      local duration=item:GetDuration()
      assert(item:GetType()==kind and item:GetFromPlayerID()==payer and integer(duration) and duration>=0)
      if duration>0 then
       local start,amount=item:GetEnactedTurn(),item:GetAmount()
       assert(integer(start) and start>=0 and start<=turn and integer(amount) and amount>0)
       local remaining=duration-(turn-start)
       if remaining>0 then
        local term={partner_id=other,direction=payer==me and "pay" or "receive",
         amount=amount,enacted_turn=start,duration=duration,remaining_turns=remaining}
        if resources then
         local idx=item:GetValueType()
         local row=GameInfo.Resources[idx]
         assert(integer(idx) and idx>=0 and row.Index==idx and row.ResourceType:match("^RESOURCE_[A-Z0-9_]+$"))
         term.resource=row.ResourceType
         term.direction=payer==me and "export" or "import"
        end
        result[#result+1]=term
       end
      end
     end
    end
   end
  end
 end
 local ok=pcall(function()
  assert(integer(turn) and turn>=0 and type(DealManager.GetPlayerDeals)=="function")
  if target then collect(target);return end
  local dip=Players[me]:GetDiplomacy()
  for id=0,62 do
   local p=Players[id]
   if id~=me and p and p:IsAlive()==true and p:IsMajor()==true and dip:HasMet(id)==true then collect(id) end
  end
 end)
 if ok then return result end
 return nil
end
'''


def installments(rows, turn, *, me=None, partner=None, resources=False):
    if rows is None:
        return None
    if not isinstance(rows, list) or type(turn) is not int or turn < 0:
        raise ValueError("Invalid installment snapshot")
    fields = ("partner_id", "amount", "enacted_turn", "duration", "remaining_turns")
    directions = ("export", "import") if resources else ("pay", "receive")
    for row in rows:
        if (not isinstance(row, dict) or row.get("direction") not in directions
                or any(type(row.get(k)) is not int for k in fields)):
            raise ValueError("Malformed active deal term")
        if resources and (not isinstance(row.get("resource"), str) or not re.fullmatch(r"RESOURCE_[A-Z0-9_]+", row["resource"])):
            raise ValueError("Invalid contract resource")
        other, amount, start, duration, remaining = (row[k] for k in fields)
        if (not 0 <= other <= 62 or other == me or (partner is not None and other != partner)
                or amount <= 0 or not 0 <= start <= turn or remaining <= 0 or remaining != duration - (turn - start)):
            raise ValueError("Invalid installment partner, amount or period")
    return rows
