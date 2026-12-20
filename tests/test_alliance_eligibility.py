"""Native typed alliance eligibility at public GameState/MCP/Lua seams."""
from civ_api import patch_runtime

import asyncio

import pytest

from civ_api import server
from civ_api import GameState
from test_alliance_confirmation_lua import AllianceConn
from test_server import make_ctx


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_TIMEOUT", .01)
    patch_runtime(monkeypatch, "game_state.ACTION_CONFIRM_INTERVAL", .001)


class EligibleAllianceConn(AllianceConn):
    def __init__(self):
        super().__init__()
        self.lua.execute('''
turn=108;seed=-1896272000;has_civic=false
Players[2]=Players[1];Players[1]=nil
PlayerConfigurations[2].GetCivilizationShortDescription=function() return 'Brazil' end
GameInfo.Civics.CIVIC_CIVIL_SERVICE={Index=66}
GameInfo.Alliances.ALLIANCE_RESEARCH.Index=0
GameInfo.Alliances[0]=GameInfo.Alliances.ALLIANCE_RESEARCH
GameInfo.DiplomaticActions={DIPLOACTION_ALLIANCE_RESEARCH={
 DiplomaticActionType='DIPLOACTION_ALLIANCE_RESEARCH',Hash=430927667,
 InitiatorPrereqCivic='CIVIC_CIVIL_SERVICE',TargetPrereqCivic='CIVIC_CIVIL_SERVICE'}}
GameInfo.DiplomaticActions_XP1={DIPLOACTION_ALLIANCE_RESEARCH={
 DiplomaticActionType='DIPLOACTION_ALLIANCE_RESEARCH',AllianceType='ALLIANCE_RESEARCH'}}
eligibility_calls={};eligibility={DIPLOACTION_ALLIANCE_RESEARCH=true}
local diplo=Players[0]:GetDiplomacy()
diplo.IsDiplomaticActionValid=function(_,action,target,check)
 if action:find('^DIPLOACTION_ALLIANCE_') then
  assert(target==2 and check==true)
  table.insert(eligibility_calls,{action=action,target=target,check=check})
  return eligibility[action]
 end
 return false
end
alliance_steps={{[0]=44,[1]=44,alliance=0}}
for _,owner in ipairs({0,2}) do
 local actor=owner
 Players[actor].GetDiplomaticAI=function() return {
  GetDiplomaticStateIndex=function(_,target)
   assert(target==(actor==0 and 2 or 0))
   if not submitted then return pre_state end
   if actor==0 then observations=observations+1 end
   return alliance_steps[math.max(1,math.min(observations,#alliance_steps))][actor==0 and 0 or 1]
  end,GetDiplomaticModifiers=function() return {} end,
 } end
 Players[actor].GetCulture=function() return {HasCivic=function(_,index) return index==66 end} end
end
diplo.GetAllianceType=function(_,target) assert(target==2);return alliance_steps[math.max(1,math.min(observations,#alliance_steps))].alliance end
''')

    def enable_query_facts(self):
        self.lua.execute('''
PlayersVisibility={[0]={IsRevealed=function() return false end}}
GameInfo.Resources=function() return function() return nil end end
local diplo=Players[0]:GetDiplomacy()
diplo.HasOpenBordersFrom=function() return false end
diplo.GetVisibilityOn=function() return 0 end
diplo.GetGrievancesAgainst=function() return 0 end
diplo.HasDelegationAt=function() return false end
diplo.HasEmbassyAt=function() return false end
diplo.HasDefensivePact=function() return false end
for _,owner in ipairs({0,2}) do
 Players[owner].GetTreasury=function() return {GetGoldBalance=function() return 100 end,
  GetGoldYield=function() return 10 end,GetTotalMaintenance=function() return 1 end} end
 Players[owner].GetFavor=function() return 0 end
 Players[owner].GetCities=function() return {Members=function() return function() return nil end end} end
end
''')


@pytest.mark.parametrize("change,reason",[
    ("eligibility.DIPLOACTION_ALLIANCE_RESEARCH=false","ALLIANCE_NOT_ELIGIBLE"),
    ("eligibility.DIPLOACTION_ALLIANCE_RESEARCH=nil","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("eligibility.DIPLOACTION_ALLIANCE_RESEARCH=1","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("eligibility.DIPLOACTION_ALLIANCE_RESEARCH='true'","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("eligibility.DIPLOACTION_ALLIANCE_RESEARCH={}","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("Players[0]:GetDiplomacy().IsDiplomaticActionValid=nil","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("Players[0]:GetDiplomacy().IsDiplomaticActionValid=function() error('unknown eligibility') end","ALLIANCE_ELIGIBILITY_UNKNOWN"),
    ("GameInfo.DiplomaticActions=nil","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_RESEARCH=nil","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_RESEARCH.DiplomaticActionType='DIPLOACTION_ALLIANCE_MILITARY'","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_RESEARCH.Hash=nil","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_RESEARCH.Hash='430927667'","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_RESEARCH.Hash=0/0","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions_XP1=nil","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions_XP1.DIPLOACTION_ALLIANCE_RESEARCH=nil","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions_XP1.DIPLOACTION_ALLIANCE_RESEARCH.DiplomaticActionType='DIPLOACTION_ALLIANCE_MILITARY'","ALLIANCE_ACTION_UNAVAILABLE"),
    ("GameInfo.DiplomaticActions_XP1.DIPLOACTION_ALLIANCE_RESEARCH.AllianceType='ALLIANCE_MILITARY'","ALLIANCE_ACTION_UNAVAILABLE"),
])
def test_native_false_unknown_or_unbound_action_refuses_before_any_deal_or_session_write(change,reason):
    conn=EligibleAllianceConn();conn.enable_query_facts();conn.lua.execute(change);state=GameState(conn)
    options=asyncio.run(state.get_deal_options(2))
    assert options.alliance_eligible is False
    assert not any(a.startswith("ALLIANCE_") for a in asyncio.run(state.get_diplomacy())[0].available_actions)
    text=asyncio.run(server.get_trade_options(make_ctx(game=state),2))
    assert "no currently verified eligible native type" in text and "Diplomatic Service" not in text
    result=asyncio.run(state.form_alliance(2,"RESEARCH"))
    assert result.startswith("Error: RELATIONSHIP_REFUSED|") and reason in result
    assert state.pending_action_summary is None
    assert list(conn.lua.globals().mutations.values())==[]
    assert conn.lua.eval("#friendship_requests")==conn.lua.eval("#alliance_sends")==conn.lua.eval("reads")==0


def test_eligibility_for_another_type_cannot_authorize_the_requested_research_alliance():
    conn=EligibleAllianceConn();conn.enable_query_facts();state=GameState(conn)
    conn.lua.execute('''
eligibility.DIPLOACTION_ALLIANCE_RESEARCH=false
eligibility.DIPLOACTION_ALLIANCE_MILITARY=true
GameInfo.DiplomaticActions.DIPLOACTION_ALLIANCE_MILITARY={DiplomaticActionType='DIPLOACTION_ALLIANCE_MILITARY',Hash=123}
GameInfo.DiplomaticActions_XP1.DIPLOACTION_ALLIANCE_MILITARY={DiplomaticActionType='DIPLOACTION_ALLIANCE_MILITARY',AllianceType='ALLIANCE_MILITARY'}
''')
    # The public generic bool promises only that at least one typed action is valid.
    assert asyncio.run(state.get_deal_options(2)).alliance_eligible is True
    assert asyncio.run(state.get_diplomacy())[0].available_actions == ["ALLIANCE_MILITARY"]
    result=asyncio.run(state.form_alliance(2,"RESEARCH"))
    assert "ALLIANCE_NOT_ELIGIBLE" in result
    assert list(conn.lua.globals().mutations.values())==[]
    conn.lua.execute("alliance_steps={{[0]=44,[1]=44,alliance=9}}")
    assert asyncio.run(state.form_alliance(2,"MILITARY"))=="ACCEPTED|MILITARY alliance formed with Brazil"
    assert conn.lua.eval("submitted_alliance")==9
    assert conn.lua.eval("#friendship_requests")==1


@pytest.mark.parametrize(('native_result', 'expected'), [('false', False), ('true', True), ('nil', None)])
def test_visibility_does_not_grant_open_borders_or_confirm_a_deal(native_result, expected):
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute('local d=Players[0]:GetDiplomacy(); d.GetVisibilityOn=function() return 3 end; '
                     f'd.HasOpenBordersFrom=function() return {native_result} end')
    state = GameState(conn)
    assert asyncio.run(state.get_deal_options(2)).has_open_borders is expected
    report = asyncio.run(server.get_trade_options(make_ctx(game=state),2))
    assert 'not active (available)' not in report
    assert {None: 'unknown', True: 'active', False: 'not active'}[expected] in report.split('Open borders from ')[1]


def test_trade_resource_options_use_directional_native_limits_without_reading_rival_stock():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
local iron={Index=3,Name="Iron",ResourceType="RESOURCE_IRON",ResourceClassType="RESOURCECLASS_STRATEGIC"}
GameInfo.Resources=setmetatable({[3]=iron},{__call=function()
 local rows={iron};return function() return table.remove(rows) end end})
for _,id in ipairs({0,2}) do
 Players[id].GetResources=function() return {GetResourceAmount=function() return 12 end} end
end
DealDirection={OUTGOING=1};DealItemTypes.RESOURCES=3
DealManager.GetWorkingDeal=function(direction,me,other) assert(direction==1 and me==0 and other==2);return {} end
DealManager.GetPossibleDealItems=function(source,dest,kind,deal)
 assert(source~=dest and kind==3 and type(deal)=='table')
 if source==0 then return {{Type=kind,IsValid=true,ForType=3,MaxAmount=2,Duration=0}} end
 return {}
end
""")
    state = GameState(conn)
    options = asyncio.run(state.get_deal_options(2))
    assert options.our_strategics == ["Iron x2"] and options.their_strategics == []
    conn.lua.execute("DealManager.GetPossibleDealItems=nil")
    report = asyncio.run(server.get_trade_options(make_ctx(game=state),2))
    assert "resource eligibility unknown" in report and "Iron x12" not in report


def test_trade_report_preserves_fractional_balance_and_negative_income():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
Players[0].GetTreasury=function() return {
 GetGoldBalance=function() return 276.546875 end,
 GetGoldYield=function() return 4.57421875 end,GetTotalMaintenance=function() return 9 end} end
""")
    report = asyncio.run(server.get_trade_options(make_ctx(game=GameState(conn)),2))
    assert 'Our gold: 276.546875 (-4.42578125/turn)' in report


@pytest.mark.parametrize(('target', 'reason'), [(0, 'SELF_TARGET'), (2, 'NOT_MET'), (5, 'INVALID_PLAYER')])
def test_trade_options_preserve_native_target_refusal(target, reason):
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute('Players[0]:GetDiplomacy().HasMet=function() return false end')
    with pytest.raises(ValueError, match=reason):
        asyncio.run(GameState(conn).get_deal_options(target))


@pytest.mark.parametrize("index,kind", [(0, "RESEARCH"), (9, "MILITARY")])
def test_nonordinal_allied_state_is_consistent_across_diplomacy_and_trade(index, kind):
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute(f"pre_state=44; alliance_steps[1].alliance={index}")
    state = GameState(conn)
    civ, = asyncio.run(state.get_diplomacy())
    options = asyncio.run(state.get_deal_options(2))
    assert civ.diplomatic_state == "ALLIED"
    assert civ.alliance_type == options.current_alliance == kind


def test_captive_trade_options_require_valid_directional_offer_even_when_max_amount_zero():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
DealDirection={OUTGOING=1};DealItemTypes.CAPTIVE=-1666338544
DealManager.GetWorkingDeal=function() return {} end
DealManager.GetPossibleDealItems=function(src,dest,kind,deal)
 if kind~=DealItemTypes.CAPTIVE then return {} end
 return {{IsValid=src==0,Type=kind,ForType=20,ForTypeName=src==0 and "Andrei" or "Hidden",MaxAmount=0}}
end
""")
    ctx = make_ctx(game=GameState(conn))
    text = asyncio.run(server.get_trade_options(ctx, 2))
    assert 'We can return: Andrei (name index 20)' in text and 'Hidden' not in text
    conn.lua.execute("DealManager.GetPossibleDealItems=function() return nil end")
    assert 'captive eligibility unknown' in asyncio.run(server.get_trade_options(ctx, 2))


@pytest.mark.parametrize("boundary", ["report", "options", "alliance"])
def test_unverified_contact_cannot_expose_or_open_diplomacy(boundary):
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("Players[0]:GetDiplomacy().HasMet=function() return 0 end")
    state = GameState(conn)
    if boundary == "report":
        civ, = asyncio.run(state.get_diplomacy())
        assert not civ.has_met and civ.civ_name == "Unmet Civilization"
    elif boundary == "options":
        with pytest.raises(ValueError, match="NOT_MET"):
            asyncio.run(state.get_deal_options(2))
    else:
        assert "NOT_MET" in asyncio.run(state.form_alliance(2, "RESEARCH"))
        assert not list(conn.lua.globals().mutations.values())


def test_diplomatic_choices_and_pacts_require_positive_native_flags():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
local d=Players[0]:GetDiplomacy()
d.IsDiplomaticActionValid=function() return "false" end
d.CanDeclareWarOn=function() return 0 end
Players[2]:GetDiplomacy().HasDefensivePact=function() return 0 end
""")
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    assert not civ.available_actions
    assert not civ.defensive_pact_with_us


def test_city_count_does_not_authorize_unverified_city_visibility():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
PlayersVisibility[0].IsRevealed=function() return 0 end
local city={GetX=function() return 5 end,GetY=function() return 4 end,
 GetName=function() return "Unknown" end,GetPopulation=function() return 3 end,
 GetCulturalIdentity=function() return nil end}
Players[2].GetCities=function() return {Members=function() return ipairs({city}) end} end
""")
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    assert civ.num_cities == 1 and not civ.visible_cities


def test_unverified_peace_cannot_authorize_a_new_alliance():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("Players[0]:GetDiplomacy().IsAtWarWith=function() return nil end")
    result = asyncio.run(GameState(conn).form_alliance(2, "RESEARCH"))
    assert not list(conn.lua.globals().mutations.values())
    assert "RELATIONSHIP_REFUSED" in result


def test_wartime_economy_is_read_only_and_never_quotes_a_working_deal():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
Players[0]:GetDiplomacy().IsAtWarWith=function() return true end
DealDirection={OUTGOING=1}
lookups=0
DealManager.GetWorkingDeal=function() lookups=lookups+1; return {} end
DealManager.GetPossibleDealItems=function() return {} end
""")
    state = GameState(conn)
    opts = asyncio.run(state.get_deal_options(2))
    report = asyncio.run(server.get_trade_options(make_ctx(game=state), 2))
    assert conn.lua.eval("lookups") == 0
    assert opts.is_at_war and opts.our_gold == opts.their_gold == 100
    assert "AT WAR" in report and "ordinary trade unavailable" in report
    assert "eligible cities" not in report and "tradeable resources" not in report


def test_trade_offers_require_a_known_war_state():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("Players[0]:GetDiplomacy().IsAtWarWith=function() return nil end")
    with pytest.raises(ValueError, match="RELATIONSHIP_UNKNOWN"):
        asyncio.run(GameState(conn).get_deal_options(2))


@pytest.mark.parametrize("level", ["nil", "false", "error('unknown')"])
def test_unobserved_alliance_level_is_not_a_level_one_alliance(level):
    from civ_api import narrate
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute(f"""
pre_state=44
alliance_steps[1].alliance=9
Players[0]:GetDiplomacy().GetAllianceLevel=function()return {level} end
""")
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    assert civ.alliance_type == "MILITARY"
    assert " Lv" not in narrate.narrate_diplomacy([civ])


@pytest.mark.parametrize("inbound,outbound,expected", [
    ("false", "true", True), ("true", "false", False), ("true", "nil", None), ("true", "0", None),
])
def test_bilateral_border_rights_are_independent(inbound, outbound, expected):
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute(f"""
local ours=Players[0]:GetDiplomacy()
ours.HasOpenBordersFrom=function(_,p) assert(p==2);return {inbound} end
local other=setmetatable({{}},{{__index=Players[2]:GetDiplomacy()}})
other.HasOpenBordersFrom=function(_,p) assert(p==0);return {outbound} end
Players[2].GetDiplomacy=function()return other end
""")
    state = GameState(conn)
    opts = asyncio.run(state.get_deal_options(2))
    assert opts.has_open_borders is (inbound == "true")
    assert opts.grants_open_borders is expected
    text = asyncio.run(server.get_trade_options(make_ctx(game=state), 2))
    status = {True: "active", False: "not active", None: "unknown"}[expected]
    assert f"Open borders granted to {opts.other_civ_name}: {status}" in text


def test_war_choices_name_only_supported_native_declarations():
    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
pre_state=60
local d=Players[0]:GetDiplomacy()
d.CanDeclareWarOn=function() return true end
d.IsDiplomaticActionValid=function(_,key,target,check)
 if key=="DIPLOACTION_DECLARE_FORMAL_WAR" then return 1 end
 return key=="DIPLOACTION_DECLARE_SURPRISE_WAR" and target==2 and check==true
end
""")
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    assert civ.available_actions == ["DECLARE_SURPRISE_WAR"]
    conn.lua.execute("Players[0]:GetDiplomacy().CanDeclareWarOn=function() return false end")
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    assert not civ.available_actions


@pytest.mark.parametrize("change,mutual", [
    ("", True), ("quotes[0]={}", False), ("quotes[2]={}", False),
    ("quotes[0][1].IsValid=false", False), ("quotes[2][2]=quotes[2][1]", False),
    ("quotes[0][1].Duration=nil", False), ("DealManager.GetWorkingDeal=nil", False),
])
def test_diplomatic_action_names_survive_text_output(change, mutual):
    from civ_api import narrate

    conn = EligibleAllianceConn()
    conn.enable_query_facts()
    conn.lua.execute("""
    local d=Players[0]:GetDiplomacy()
    d.IsDiplomaticActionValid=function(_,key)
     return key=='DIPLOACTION_RESIDENT_EMBASSY' or key=='DIPLOACTION_OPEN_BORDERS'
    end
    DealDirection={OUTGOING=1}; DealItemTypes.AGREEMENTS=9; DealAgreementTypes={OPEN_BORDERS=4}
    local deal={}
    DealManager.GetWorkingDeal=function(dir,a,b) assert(dir==1 and a==0 and b==2); return deal end
    quotes={}
    for _,id in ipairs({0,2}) do quotes[id]={{SubType=4,Type=9,IsValid=true,Duration=20,ForType=-1}} end
    DealManager.GetPossibleDealItems=function(a,b,kind,current)
     assert(current==deal and kind==9 and a+b==2); return quotes[a]
    end
    """ + change)
    civ, = asyncio.run(GameState(conn).get_diplomacy())
    text = narrate.narrate_diplomacy([civ])
    assert "RESIDENT_EMBASSY" in text and ("OPEN_BORDERS" in text) is mutual
    assert civ.available_actions == ["RESIDENT_EMBASSY"] + (["OPEN_BORDERS"] if mutual else [])
