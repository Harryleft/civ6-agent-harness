"""Native influence eligibility distinguishes city-states from free cities."""
import pytest
from lupa.lua51 import LuaRuntime, LuaError
from civ_api import build_city_states_query, parse_city_states_response
from civ_api import narrate_city_states


def native():
    lua=LuaRuntime()
    rows=[]
    lua.globals().capture=lambda row:rows.append(str(row))
    lua.execute('''
print=capture
Game={GetLocalPlayer=function()return 0 end}
GameConfiguration={IsPaused=function()return false end}
UI={IsGameCoreBusy=function()return false end}
Game.GetWinningTeam=function()return -1 end
local influence={GetTokensToGive=function()return 1 end,CanGiveInfluence=function()return true end,CanGiveTokensToPlayer=function()return true end}
local dip={HasMet=function()return true end}
local recipient={CanReceiveInfluence=function()return true end,GetTokensReceived=function()return 1 end,GetSuzerain=function()return -1 end}
local free={CanReceiveInfluence=function()return false end,GetTokensReceived=function()error('Must not read excluded free city details')end}
Players={[0]={IsTurnActive=function()return true end,GetInfluence=function()return influence end,GetDiplomacy=function()return dip end,IsMajor=function()return true end},
 [7]={GetInfluence=function()return recipient end,IsAlive=function()return true end,IsMajor=function()return false end,IsBarbarian=function()return false end},
 [62]={GetInfluence=function()return free end,IsAlive=function()return true end,IsMajor=function()return false end,IsBarbarian=function()return false end}}
Players[0].IsAlive=function()return true end
PlayerConfigurations={[7]={GetPlayerName=function()return 'Hong Kong'end,GetLeaderTypeName=function()return 'LEADER_HK'end}}
GameInfo={Leaders={LEADER_HK={InheritFrom='LEADER_MINOR_CIV_INDUSTRIAL'}}}
Locale={Lookup=function(s)return s end}
''')
    return lua,rows


@pytest.mark.parametrize('owner', [None, 0])
@pytest.mark.parametrize('revealed,city_owner,expected', [(True, 7, 196609), (0, 7, None), (False, 7, None), (True, 8, None)])
def test_capital_identity_requires_revealed_tile_and_matching_owner(owner, revealed, city_owner, expected):
    lua, rows = native()
    lua.execute(f'''
PlayersVisibility={{[0]={{IsRevealed=function()return {str(revealed).lower()} end}}}}
Players[7].GetCities=function()return {{GetCapitalCity=function()return {{
GetOwner=function()return {city_owner} end,GetID=function()return 196609 end,
GetX=function()return 6 end,GetY=function()return 17 end}} end}} end
''')
    lua.execute(build_city_states_query(owner, {7: True}))
    status = parse_city_states_response(rows)
    assert status.city_states[0].capital_city_id == expected
    text = narrate_city_states(status)
    assert '[player 7]' in text
    assert f'capital city id:{expected if expected is not None else "unknown"}' in text


def test_envoy_prompt_requires_an_eligible_recipient():
    lua, rows = native()
    lua.execute(build_city_states_query(None, {7: True}))
    status = parse_city_states_response(rows)
    assert "Use send_envoy" in narrate_city_states(status)
    status.city_states.clear()
    assert "Use send_envoy" not in narrate_city_states(status)


@pytest.mark.parametrize("owner", [None, 0])
@pytest.mark.parametrize("met", [False, True])
def test_unmet_suzerain_is_not_identified_by_city_state_report(owner, met):
    lua, rows = native()
    lua.execute("""
Players[7]:GetInfluence().GetSuzerain=function() return 2 end
Players[0]:GetDiplomacy().HasMet=function(_,id) return id==7 or met end
Players[2]={IsAlive=function()return true end,IsMajor=function()return true end}
PlayerConfigurations[2]={GetCivilizationShortDescription=function() return "Rival" end}
""")
    lua.globals().met = met
    lua.execute(build_city_states_query(owner, {7: True}))
    text = narrate_city_states(parse_city_states_response(rows))
    assert ("Rival" in text) is met
    assert ("Unmet Civilization" in text) is not met


@pytest.mark.parametrize('owner', [None, 0])
@pytest.mark.parametrize('raw', ['nil', 'false', '63', '7'])
def test_missing_or_invalid_suzerain_is_not_a_verified_vacancy(owner, raw):
    lua, rows = native()
    lua.execute("Players[7]:GetInfluence().GetSuzerain=function() return " + raw + " end")
    lua.execute(build_city_states_query(owner, {7: True}))
    status = parse_city_states_response(rows)
    assert status.city_states[0].suzerain_id is None
    assert 'Suzerain: unknown' in narrate_city_states(status)


def test_unmet_suzerain_slot_not_revealed_in_structured_result():
    lua, rows = native()
    lua.execute("""
Players[7]:GetInfluence().GetSuzerain=function() return 2 end
Players[0]:GetDiplomacy().HasMet=function(_,id) return id==7 end
""")
    lua.execute(build_city_states_query())
    city, = parse_city_states_response(rows).city_states
    assert city.suzerain_id is None and city.suzerain_name == 'Unmet Civilization'
    assert all('|2|Unmet Civilization|' not in row for row in rows)


@pytest.mark.parametrize("owner", [None, 0])
@pytest.mark.parametrize("change", [
    "Players[0]:GetDiplomacy().HasMet=function() return 0 end",
    "Players[7].IsAlive=function()return 0 end",
    "Players[7].IsMajor=function()return nil end",
    "Players[7].IsBarbarian=function()return nil end",
])
def test_unknown_minor_identity_never_produces_a_complete_inventory(owner, change):
    lua, rows = native()
    lua.execute(change)
    with pytest.raises(LuaError, match="CITY_STATE_IDENTITY_UNKNOWN"):
        lua.execute(build_city_states_query(owner, {7: True}))


def test_unmet_suzerain_cannot_retain_a_numeric_slot_in_an_otherwise_valid_row():
    with pytest.raises(ValueError):
        parse_city_states_response(["TOKENS|1", "CS|7|香港|Industrial|5|2|Unmet Civilization|1|65536", "CS_COUNT|1"])


@pytest.mark.parametrize("owner", [None, 0])
@pytest.mark.parametrize("player", ["nil", "{IsAlive=function()return false end,IsMajor=function()return true end}",
                                    "Players[62]"])
def test_stale_configuration_cannot_certify_a_suzerain(owner, player):
    lua, rows = native()
    lua.execute("""
Players[7]:GetInfluence().GetSuzerain=function()return 2 end
PlayerConfigurations[2]={GetCivilizationShortDescription=function()return 'Old suzerain' end}
Players[2]=""" + player)
    lua.execute(build_city_states_query(owner, {7: True}))
    city, = parse_city_states_response(rows).city_states
    assert city.suzerain_id is None and city.suzerain_name == "unknown"


@pytest.mark.parametrize("owner", [None, 0])
@pytest.mark.parametrize("damage", [
    'Players[0]:GetInfluence().GetTokensToGive=function() return "1" end',
    'Players[7]:GetInfluence().GetTokensReceived=function() return "2" end',
])
def test_envoy_numbers_cannot_be_coerced_by_the_line_protocol(owner, damage):
    lua, rows = native()
    lua.execute(damage)
    with pytest.raises(LuaError, match="ENVOY_COUNT_UNKNOWN"):
        lua.execute(build_city_states_query(owner, {7: True}))
