"""Francia is AI-controlled in the Vikings scenario."""
import asyncio
import json

from test_attack_mode_lua import CandidateAttackConn, state_for


def test_wounded_caballarii_keeps_native_defense_and_disappears_in_fog():
    conn = CandidateAttackConn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_NORWEGIAN_BERSERKER'; unitInfo.RangedCombat=0
enemyInfo.UnitType='UNIT_FRANKISH_CABALLARII'
Players[2].IsMajor=function() return true end
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return 'Francia' end}
enemy.GetCombat=function() return enemyInfo.Combat end
enemy.GetRangedCombat=function() return 0 end
local simulate=CombatManager.SimulateAttackVersus
CombatManager.SimulateAttackVersus=function(...)
    local result=simulate(...)
    result.defender.strength=enemyInfo.Combat
    result.defender.modifier=7
    return result
end
""")
    state = state_for(conn)
    (threat,) = asyncio.run(state.get_threat_scan())
    assert threat.unit_type == 'UNIT_FRANKISH_CABALLARII' and threat.hp < threat.max_hp
    target = json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))['target']
    assert (target['type'], target['owner'], target['id'], target['hp']) == (
        threat.unit_type, threat.owner_id, threat.unit_id, threat.hp)
    assert target['strength'] == threat.combat_strength + 7

    conn.lua.execute("PlayersVisibility[0].IsUnitVisible=function() return false end")
    assert asyncio.run(state.get_threat_scan()) == []
    assert asyncio.run(state.get_units())[0].targets == []
    assert json.loads(asyncio.run(state.get_combat_preview(1245192, 19, 16)))['status'] == 'unknown'
    assert conn.previews == ['Melee'] and conn.operations == []
