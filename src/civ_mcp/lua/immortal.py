"""The Immortal can choose a melee attack even when it can also shoot."""

LUA_IMMORTAL = """
local function isImmortal(info)
 return info and info.UnitType=="UNIT_PERSIAN_IMMORTAL" and info.Domain=="DOMAIN_LAND"
end
local function immortalMeleeOperation()
 return UnitOperationTypes and UnitOperationTypes.MOVE_TO~=nil and UnitOperationTypes.PARAM_MODIFIERS~=nil
  and UnitOperationMoveModifiers and UnitOperationMoveModifiers.ATTACK~=nil
end
"""

# Like other melee advice, only advertise adjacent strikes. Never turn a
# refused ranged request into an attack that risks retaliation or movement.
LUA_IMMORTAL_ADVICE = """
local function immortalOrders(u,tx,ty,d,range,canShoot)
 local params={[UnitOperationTypes.PARAM_X]=tx,[UnitOperationTypes.PARAM_Y]=ty}
 local shot=canShoot and range and d<=range and UnitOperationTypes.RANGE_ATTACK~=nil
  and observed(function() return UnitManager.CanStartOperation(u,UnitOperationTypes.RANGE_ATTACK,nil,params) end)==true
 local melee=d==1 and immortalMeleeOperation() and observed(function()
  params[UnitOperationTypes.PARAM_MODIFIERS]=UnitOperationMoveModifiers.ATTACK
  return meleeAttackEligibility(u,params,true)==nil
 end)==true
 if melee then return shot and " [attack, immortal_melee]" or " [immortal_melee]" end
 if shot then return " [attack]" end
end
"""
