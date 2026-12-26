"""Exercise the normal trade lifecycle against simulated native captive data."""
import asyncio

import pytest

from civ_api import CommandError, GameState, devtools_debug, parse_command, server, validate_arguments
from test_server import make_ctx
from test_trade_progress import TradeConn, quick_trade


class CaptiveConn(TradeConn):
    def __init__(self):
        super().__init__()
        self.setup("""
DealItemTypes.CAPTIVE=77
rosters={[0]={{NameIndex=0,OwningPlayer=1}},[1]={{NameIndex=24,OwningPlayer=0}}}
options={[0]={{Type=77,ForType=0,IsValid=true,MaxAmount=0}},[1]={{Type=77,ForType=24,IsValid=true,MaxAmount=0}}}
for holder=0,1 do
 local p=Players[holder]
 local d=setmetatable({}, {__index=p:GetDiplomacy()})
 function d:GetNumSpiesCaptured() return #rosters[holder] end
 function d:GetNthCapturedSpy(who,i)
  assert(who==holder)
  return rosters[holder][i+1]
 end
 function p:GetDiplomacy() return d end
end
DealManager.GetPossibleDealItems=function(holder,owner,kind,deal)
 if kind~=77 then return moneyChoices(holder,owner,kind,deal) end
 assert(owner==1-holder and deal:GetItemCount()==0)
 return options[holder]
end
added=0
DealManager.GetWorkingDeal=function(direction)
 local deal=dealFor(direction)
 local add=deal.AddItemOfType
 function deal:AddItemOfType(kind,holder)
  added=added+1
  local item=add(self,kind,holder)
  function item:IsValid() return true end
  if changeItem then changeItem(item) end
  return item
 end
 function deal:Validate()
  if #working_outgoing>0 and onValidate then onValidate() end
  return 0
 end
 return deal
end
""")


def captive(index):
    return {"type": "CAPTIVE", "name_index": index}


def test_captive_cli_journal_and_native_preview_agree():
    intent = parse_command("trade propose 1 --offer-gold 20 --offer-captive 0 --request-captive 24 --mode test")
    schema = server.mcp._tool_manager.get_tool(intent.tool).parameters
    assert devtools_debug._journal_intent(intent.tool, intent.arguments, schema) == ("test_trade", {
        "other_player_id": 1, "offer_items": [{"type": "GOLD", "amount": 20, "duration": 0}, captive(0)],
        "request_items": [captive(24)],
    })
    conn = CaptiveConn()
    result = asyncio.run(server.propose_trade(make_ctx(game=GameState(conn)), **intent.arguments))
    assert "TERMS_MATCH" in result and "We give: 20 gold, Captive spy (name index 0)" in result
    assert "They give: Captive spy (name index 24)" in result
    assert conn.lua.eval("table.concat(sent_actions, ',')") == "3"  # EQUALIZE, never accept
    assert conn.lua.eval("sent_items[2].owner, sent_items[2].value, sent_items[3].owner, sent_items[3].value") == (0, 0, 1, 24)


def test_ordinary_trade_still_defaults_to_send():
    intent = parse_command("trade propose 1 --offer-gold 20")
    assert intent.arguments["mode"] == "send" and "offer_captive" not in intent.arguments
    conn = TradeConn()
    result = asyncio.run(server.propose_trade(make_ctx(game=GameState(conn)), 1, offer_gold=20))
    assert "ACCEPTED|" in result and "Captive" not in result
    assert conn.lua.eval("table.concat(sent_actions, ',')") == "9,1"


@pytest.mark.parametrize("default_filled", [False, True])
def test_captive_wire_needs_explicit_send_even_with_schema_default(default_filled):
    conn = CaptiveConn()
    ctx = make_ctx(game=GameState(conn))
    tool = server.mcp._tool_manager.get_tool("propose_trade")
    args = {"other_player_id": 1, "offer_gold": 10, "request_captive": 24}
    if default_filled:
        args["mode"] = tool.parameters["properties"]["mode"]["default"]
    rejected = asyncio.run(tool.run(args, context=ctx))
    assert rejected.structuredContent["outcome"]["status"] == "not_submitted"
    assert conn.lua.eval("requests, #sent_actions") == (0, 0)
    result = asyncio.run(tool.run(dict(args, mode="send"), context=ctx))
    assert result.structuredContent["outcome"]["data"]["accepted"]
    assert conn.lua.eval("sent_items[1].amount, sent_items[2].owner, sent_items[2].value") == (10, 1, 24)


@pytest.mark.parametrize("args", ["--request-captive 24", "--offer-captive 0 --mode test --offer-captive 1",
                                  "--request-captive 24 --mode test --mode send",
                                  "--request-captive -1 --mode send", "--offer-captive 2147483648 --mode send"])
def test_reject_ambiguous_or_out_of_range_captive_flags(args):
    with pytest.raises(CommandError):
        parse_command("trade propose 1 " + args)


def test_server_requires_explicit_mode_and_integer_index():
    for value in (False, -1, "24", 0.0, 1 << 31):
        assert validate_arguments("propose_trade", {"mode": "send", "offer_captive": value})
    result = asyncio.run(server.propose_trade(make_ctx(), 1, request_captive=24))
    assert result.outcome["status"] == "not_submitted" and "mode" in result


@pytest.mark.parametrize("change", [
    "rosters[1]={}", "rosters[1][1].NameIndex=25", "rosters[1][1].OwningPlayer=2",
    "rosters[1][1].OwningPlayer=nil", "rosters[1][2]=rosters[1][1]",
    "Players[1]:GetDiplomacy().GetNthCapturedSpy=nil", "options[1]={}", "options[1][1].IsValid=false",
    "options[1][1].IsValid=1", "options[1][1].ForType=0", "options[1][1].Type=DealItemTypes.GOLD",
    "options[1][2]=options[1][1]", "options[1][3]=options[1][1]",
])
def test_unknown_owner_or_quote_leaves_even_gold_unstaged(change, quick_trade):
    conn = CaptiveConn()
    conn.setup(change)
    state = GameState(conn)
    result = asyncio.run(state.propose_trade(1, [{"type": "GOLD", "amount": 10}], [captive(24)]))
    assert "NOT_SUBMITTED" in result and not state.diplomacy_pending
    assert conn.lua.eval("added, #sent_actions") == (0, 0)


def test_third_party_captive_is_indistinguishable_from_no_match(quick_trade):
    def attempt(roster):
        conn = CaptiveConn()
        # Even a stale, otherwise eligible option cannot establish custody.
        conn.setup("rosters[1]=" + roster)
        result = asyncio.run(GameState(conn).propose_trade(1, [], [captive(24)]))
        assert result.outcome["status"] == "not_submitted"
        assert conn.lua.eval("added, #sent_actions") == (0, 0)
        return str(result), result.outcome

    absent = attempt("{}")
    assert attempt("{{OwningPlayer=2,NameIndex=24}}") == absent
    assert attempt("{{OwningPlayer=2,NameIndex=25}}") == absent
    assert attempt("{{OwningPlayer=2}}") == absent
    assert attempt('{setmetatable({},{__index=function() error("private roster") end})}') == absent


def test_name_indices_are_scoped_to_the_two_trading_players(quick_trade):
    conn = CaptiveConn()
    conn.setup("""
table.insert(rosters[1],1,{OwningPlayer=2,NameIndex=24})
table.insert(rosters[0],{OwningPlayer=2,NameIndex=0})
table.insert(rosters[1],setmetatable({OwningPlayer=2},{__index=function() error("private field") end}))
""")
    result = asyncio.run(GameState(conn).propose_trade(1, [captive(0)], [captive(24)]))
    assert result.outcome["data"]["accepted"]
    assert conn.lua.eval("#sent_items, sent_items[1].owner, sent_items[1].value, sent_items[2].owner, sent_items[2].value") == (2, 0, 0, 1, 24)


@pytest.mark.parametrize("change", [
    "function changeItem(i) i.owner=0 end",
    "function changeItem(i) i.kind=DealItemTypes.GOLD end",
    "function changeItem(i) i.SetValueType=function(s,n) s.value=n+1 end end",
    "function changeItem(i) i.IsValid=function() return false end end",
    "function onValidate() rosters[1]={} end",
    "function onValidate() working_outgoing[1].value=12 end",
])
def test_draft_must_still_contain_the_requested_captive(change, quick_trade):
    conn = CaptiveConn()
    conn.setup(change)
    result = asyncio.run(GameState(conn).propose_trade(1, [], [captive(24)]))
    assert "NOT_SUBMITTED" in result
    assert conn.lua.eval("added, #sent_actions") == (1, 0)


@pytest.mark.parametrize("remaining", ["{}", "{{OwningPlayer=2,NameIndex=24}}"])
def test_changed_custody_after_inspection_stops_acceptance(remaining, quick_trade):
    class Released(CaptiveConn):
        def response_event(self, action):
            return "rosters[1]=" + remaining + "\n" + super().response_event(action)

    conn = Released()
    result = asyncio.run(GameState(conn).propose_trade(1, [], [captive(24)]))
    assert "NOT_SUBMITTED" in result
    assert conn.lua.eval("table.concat(sent_actions, ',')") == "9"


def test_acceptance_confirms_only_trade_and_does_not_repeat_pending_exchange(quick_trade):
    conn = CaptiveConn()
    state = GameState(conn)
    result = asyncio.run(state.propose_trade(1, [captive(0)], [captive(24)]))
    assert result.outcome["data"]["accepted"] and result.outcome["data"]["captive_release"] == "unverified"
    assert "PENDING_TRADE_MISMATCH" in asyncio.run(state.propose_trade(1, [captive(0)], [captive(23)]))
    asyncio.run(state.propose_trade(1, [captive(0)], [captive(24)]))
    assert conn.lua.eval("requests, table.concat(sent_actions, ',')") == (1, "9,1")


def test_lost_accept_reply_is_observed_without_paying_twice(quick_trade):
    class LostReply(CaptiveConn):
        async def execute_in_named_state(self, name, source, timeout=5):
            rows = await super().execute_in_named_state(name, source, timeout)
            if rows == ["TRADE_ACCEPT|REQUESTED"]:
                raise TimeoutError("lost reply after acceptance")
            return rows

    conn = LostReply()
    state = GameState(conn)
    offer = [{"type": "GOLD", "amount": 10}]
    assert "OUTCOME_UNKNOWN" in asyncio.run(state.propose_trade(1, offer, [captive(24)]))
    result = asyncio.run(state.propose_trade(1, offer, [captive(24)]))
    assert result.outcome["data"]["accepted"] and not result.outcome["data"]["submitted"]
    assert conn.lua.eval("requests, table.concat(sent_actions, ',')") == (1, "9,1")
