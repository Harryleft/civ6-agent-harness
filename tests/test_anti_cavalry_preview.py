"""Only native preview evidence explains a strength total, even for anti-cavalry."""

import pytest

from test_combat_preview import PreviewConn, preview
from test_unit_attack_city import city_roster_conn


def matchup(actor='UNIT_PIKEMAN', opponent='UNIT_KNIGHT'):
    conn = PreviewConn()
    conn.lua.globals().unitInfo.UnitType = actor
    conn.lua.globals().enemyInfo.UnitType = opponent
    conn.lua.execute(r"""
local p=CombatResultParameters
p.PREVIEW_TEXT_MODIFIER='bonus';p.PREVIEW_TEXT_PROMOTION='promotions'
p.PREVIEW_TEXT_ASSIST=101;p.PREVIEW_TEXT_TERRAIN=102;p.PREVIEW_TEXT_HEALTH=103
p.PREVIEW_TEXT_OPPONENT='opponent'
local labels={counter='反骑|修正',echelon='梯队',choke='咽喉\n要道',
              hill='丘陵',support='支援',injury='受伤'}
Locale.Lookup=function(key) return labels[key] end
attack={strength=45,modifier=7,damage=19,bonus={'counter'},promotions={},[103]={'injury'}}
defense={strength=50,modifier=2,damage=31,[101]={'support'}}
CombatManager.SimulateAttackVersus=function(a,d,mode)
 record_preview(mode or 'Melee');attack.id=a;defense.id=d
 return {attacker=attack,defender=defense}
end
""")
    return conn


@pytest.mark.parametrize('actor,opponent,notes,expected', [
    ('UNIT_PIKEMAN', 'UNIT_KNIGHT', '', {'modifier': ['反骑|修正'], 'promotion': []}),
    ('UNIT_PIKEMAN', 'UNIT_KNIGHT', "attack.promotions={'echelon'}",
     {'modifier': ['反骑|修正'], 'promotion': ['梯队']}),
    ('UNIT_PIKE_AND_SHOT', 'UNIT_HORSEMAN', "attack.promotions={'echelon'}",
     {'modifier': ['反骑|修正'], 'promotion': ['梯队']}),
    ('UNIT_AT_CREW', 'UNIT_SWORDSMAN', 'attack.bonus={}', {'modifier': [], 'promotion': []}),
    ('UNIT_MODERN_AT', 'UNIT_TANK', 'attack.bonus=nil;attack.promotions=nil', {}),
])
def test_matchup_uses_only_reported_modifiers_even_for_identical_totals(actor, opponent, notes, expected):
    conn = matchup(actor, opponent)
    conn.lua.execute(notes)
    before = conn.facts()
    result, state = preview(conn)
    assert result['mode'] == 'MELEE' and result['attacker']['type'] == actor
    assert result['target']['type'] == opponent and result['attacker']['strength'] == 52
    assert result['attacker']['modifier_text'] == dict(expected, health=['受伤'])
    assert result['target']['modifier_text'] == {'assist': ['支援']}
    assert conn.facts() == before and conn.previews == ['Melee']
    assert not conn.operations and state.pending_action_summary is None


@pytest.mark.parametrize('promotions,expected', [
    ("{'echelon','choke'}", {'promotion': ['梯队', '咽喉\n要道']}),
    ("{'echelon','unknown'}", {}), ("{[2]='choke'}", {}),
])
def test_defending_pikeman_preserves_independent_groups(promotions, expected):
    conn = matchup('UNIT_KNIGHT', 'UNIT_PIKEMAN')
    conn.lua.execute("attack.bonus=nil;attack.promotions=nil;"
                     "defense.opponent={'counter'};defense[102]={'hill'};defense.promotions=" + promotions)
    result, _ = preview(conn)
    assert result['target']['modifier_text'] == dict(expected, assist=['支援'], terrain=['丘陵'], opponent=['反骑|修正'])
    assert result['target']['strength'] == 52


def test_city_defense_belongs_to_the_bound_city_center():
    conn = city_roster_conn()
    conn.lua.execute("""
unitInfo.UnitType='UNIT_PIKE_AND_SHOT';unitInfo.Bombard=0
CombatResultParameters.PREVIEW_TEXT_DEFENSES='defenses'
CombatManager.SimulateAttackInto=function(a,mode)
 return {attacker={id=a,strength=55,modifier=0,damage=17},
         defender={id=center:GetComponentID(),strength=60,modifier=4,damage=8,defenses={'city defenses'}}}
end
""")
    result, _ = preview(conn)
    assert result['target']['kind'] == 'city' and result['damage_to_target'] == 8
    assert result['target']['modifier_text'] == {'defenses': ['city defenses']}
    assert 'modifier_text' not in result['attacker'] and not conn.operations


def test_localization_failure_keeps_numeric_evidence_without_guessed_labels():
    conn = matchup()
    conn.lua.execute("Locale.Lookup=function() error('no locale') end;attack.promotions=nil")
    result, _ = preview(conn)
    assert result['status'] == 'estimated' and result['attacker']['strength'] == 52
    assert all('modifier_text' not in result[side] for side in ('attacker', 'target'))


@pytest.mark.parametrize('change', [
    'local lookup=Locale.Lookup;Locale.Lookup=function(k) enemyHP=25;return lookup(k) end',
    'defense.modifier=nil',
])
def test_changed_target_or_unknown_total_cannot_publish_modifier_text(change):
    conn = matchup()
    conn.lua.execute(change)
    result, _ = preview(conn)
    assert result['status'] == 'unknown' and 'attacker' not in result and 'target' not in result
    assert not conn.operations


@pytest.mark.parametrize('refused', [False, True])
def test_invalid_or_refused_receipt_never_publishes_labels(refused):
    conn = matchup()
    if refused:
        conn.lua.execute('moves=0')
    execute = conn.execute_write

    async def altered(code):
        rows = [line for row in await execute(code) for line in row.splitlines()]
        extra = '{"attacker":{},"target":{"assist":["x"]}}' if refused else '{"attacker":{},"target":{"assist":1}}'
        return ['|'.join(row.split('|')[:20] + [extra]) if row.startswith('COMBAT_PREVIEW_BINDING|')
                else row for row in rows]

    conn.execute_write = altered
    result, _ = preview(conn)
    assert result['status'] == 'unknown' and 'target' not in result and not conn.operations
