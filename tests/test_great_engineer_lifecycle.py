"""Great Engineer lifecycle through public GameState and generated Lua, offline only."""
import asyncio
import pytest
from civ_api import GameState


pytestmark = pytest.mark.usefixtures("fast_action_confirmation")


@pytest.mark.parametrize('getter', [
    "error('unavailable')", 'return nil', 'return -1', 'return 0/0',
    'return math.huge', 'return 1.5', "return '2'", 'return true',
])
def test_unknown_engineer_charge_count_preserves_advice_and_reports_unknown(getter):
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection

    conn = connection()
    conn.lua.execute('''
GameInfo.Units[20].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE={Index=4,DistrictType='DISTRICT_INDUSTRIAL_ZONE'}
unit:GetGreatPerson().GetActionCharges=function() ''' + getter + ''' end
''')
    result = asyncio.run(GameState(conn).get_gp_advisor(5))
    assert result.charges == -1
    assert 'charges unknown' in narrate_gp_advisor(result)


def test_known_zero_engineer_charges_are_reported_separately_from_unknown():
    from civ_api import narrate_gp_advisor
    from test_gp_advisor_native import connection

    conn = connection()
    conn.lua.execute('''
GameInfo.Units[20].UnitType='UNIT_GREAT_ENGINEER'
GameInfo.GreatPersonClasses[3].GreatPersonClassType='GREAT_PERSON_CLASS_ENGINEER'
GameInfo.Districts.DISTRICT_INDUSTRIAL_ZONE={Index=4,DistrictType='DISTRICT_INDUSTRIAL_ZONE'}
unit:GetGreatPerson().GetActionCharges=function()return 0 end
''')
    result = asyncio.run(GameState(conn).get_gp_advisor(5))
    assert result.charges == 0
    assert '[0 charge(s)]' in narrate_gp_advisor(result)
    assert 'charges unknown' not in narrate_gp_advisor(result)
