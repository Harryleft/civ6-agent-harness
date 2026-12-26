"""Improvement candidates use native build eligibility, including trait content."""

import asyncio

import pytest

from test_attack_mode_lua import CandidateAttackConn, state_for


def builder_conn(unit_type='UNIT_BUILDER'):
    conn = CandidateAttackConn()
    conn.lua.globals().builder_type = unit_type
    conn.lua.execute('''
unitInfo.UnitType=builder_type
unitInfo.Combat=0
unitInfo.RangedCombat=0
unit.GetBuildCharges=function() return 3 end
local improvements={
    {ImprovementType='IMPROVEMENT_FARM',Hash=101,Buildable=true},
    {ImprovementType='IMPROVEMENT_ZIGGURAT',Hash=102,Buildable=true,TraitType='TRAIT_CIVILIZATION_IMPROVEMENT_ZIGGURAT'},
    {ImprovementType='IMPROVEMENT_GREAT_WALL',Hash=103,Buildable=true,TraitType='TRAIT_CIVILIZATION_IMPROVEMENT_GREAT_WALL'},
    {ImprovementType='IMPROVEMENT_UNRESEARCHED',Hash=104,Buildable=true},
    {ImprovementType='IMPROVEMENT_UNKNOWN',Hash=105,Buildable=true},
    {ImprovementType='IMPROVEMENT_NOT_BUILDABLE',Hash=106,Buildable=false},
}
GameInfo.Improvements=setmetatable({}, {__call=function()
    local index=0
    return function() index=index+1;return improvements[index] end
end})
local originalPlot=Map.GetPlot
Map.GetPlot=function(px,py)
    local plot=originalPlot(px,py)
    plot.GetOwner=function() return 0 end
    plot.IsImprovementPillaged=function() return false end
    plot.GetImprovementType=function() return -1 end
    plot.GetFeatureType=function() return -1 end
    return plot
end
UnitOperationTypes.BUILD_IMPROVEMENT='improvement'
UnitOperationTypes.PARAM_IMPROVEMENT_TYPE='improvement_type'
UnitManager.CanStartOperation=function(_,operation,_,params)
    if operation~='improvement' then return false end
    local imp=params.improvement_type
    if imp==105 then error('native eligibility unavailable') end
    return imp==101 or imp==102
end
''')
    return conn


def test_own_trait_improvement_and_common_allowed_improvement_are_visible_without_submitting():
    conn = builder_conn()
    units = asyncio.run(state_for(conn).get_units())
    assert len(units) == 1
    assert units[0].valid_improvements == ['IMPROVEMENT_FARM', 'IMPROVEMENT_ZIGGURAT']
    assert conn.operations == []


@pytest.mark.parametrize('unit_type', ['UNIT_BUILDER', 'UNIT_MILITARY_ENGINEER'])
@pytest.mark.parametrize('outcome', ['nil', '1', '"true"', 'false', 'error("native eligibility unavailable")'])
def test_unconfirmed_native_improvement_eligibility_is_not_advertised(unit_type, outcome):
    conn = builder_conn(unit_type)
    result = outcome if outcome.startswith('error(') else 'return ' + outcome
    conn.lua.execute('UnitManager.CanStartOperation=function() '+result+' end')
    assert asyncio.run(state_for(conn).get_units())[0].valid_improvements == []
    assert conn.operations == []


@pytest.mark.parametrize(("unit_type", "owner", "charges", "improvement"), [
    ("UNIT_BUILDER", 0, 1, "IMPROVEMENT_SOLAR_FARM"),
    ("UNIT_GREAT_MERCHANT", 0, 0, "IMPROVEMENT_CORPORATION"),
    ("UNIT_PORTUGUESE_NAU", 1, 2, "IMPROVEMENT_FEITORIA"),
    ("UNIT_MILITARY_ENGINEER", -1, 2, "IMPROVEMENT_AIRSTRIP"),
])
def test_rule_linked_units_and_foreign_sites_follow_native_permission(unit_type, owner, charges, improvement):
    conn = builder_conn(unit_type)
    lua = conn.lua.globals()
    lua.tile_owner, lua.charges, lua.imp = owner, charges, improvement
    conn.lua.execute("""
unit.GetBuildCharges=function() return charges end
local function one(row) return function() local sent=false; return function()
 if not sent then sent=true; return row end end end end
GameInfo.Improvement_ValidBuildUnits=one({UnitType=builder_type,ImprovementType=imp})
GameInfo.Improvements=one({ImprovementType=imp,Hash=105,Buildable=imp~="IMPROVEMENT_SOLAR_FARM"})
Map.GetPlot=function() return {GetOwner=function() return tile_owner end} end
UnitManager.CanStartOperation=function(_,operation,_,p)
 return operation=='improvement' and p.improvement_type==105
end
""")
    assert asyncio.run(state_for(conn).get_units())[0].valid_improvements == [improvement]
    assert conn.operations == []


@pytest.mark.parametrize("permission,advertised", [
    ("true", True), ("false", False), ("nil", False),
    ("1", False), ('"true"', False), ("{}", False),
])
def test_route_candidate_requires_native_boolean_permission(permission, advertised):
    conn = builder_conn("UNIT_MILITARY_ENGINEER")
    conn.lua.execute(f"""
GameInfo.UnitOperations={{UNITOPERATION_BUILD_ROUTE={{Hash=35}}}}
UnitManager.CanStartOperation=function(_,op)
 if op==35 then return {permission} end
 return false
end
""")
    unit = asyncio.run(state_for(conn).get_units())[0]
    assert ("BUILD_ROUTE" in unit.valid_improvements) is advertised
    assert unit.build_charges == 3
    assert conn.operations == []
