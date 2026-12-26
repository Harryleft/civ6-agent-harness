"""Replay final and active wire frames through the same public report methods."""
import asyncio
import json

import pytest
from lupa.lua51 import LuaRuntime

from civ_api import GameState, LuaError, narrate
from test_domain_batch import SAMPLE, readers
from test_policy_lua_execution import PolicyConn

run = asyncio.run
FINAL = json.loads(SAMPLE.with_name('terminal-mali.json').read_text(encoding='utf-8'))[0]
QUERIES = readers([65536], [2], governors=True, routes=True)


class Replay:
    def __init__(self, outcome, frames=None):
        self.frames = FINAL["frames"] if frames is None else frames
        self.lua = LuaRuntime()
        self.lua.execute("""
        Game={GetLocalPlayer=function() return 0 end, GetWinningTeam=function() return winner end}
        Players={[0]={IsAlive=function() return alive end}}
        """ + outcome)
        self.calls = 0

    async def execute_write(self, code):
        self.calls += 1
        # Execute the real guard, substituting only the captured native query.
        section, = [k for k, (query, _) in QUERIES.items() if code.endswith(query)]
        rows = []
        self.lua.globals().print = rows.append
        self.lua.execute(code.removesuffix(QUERIES[section][0]))
        if section == "production_65536":
            # First ES15 settler quote, reframed as a single-item response.
            return rows + [
                'UNIT|UNIT_SETTLER|40|2|125',
                'PRODUCTION_FACTS|UNIT|UNIT_SETTLER|80|0',
                'PRODUCIBLE|UNIT|UNIT_SETTLER|true',
                'PURCHASE|UNIT|UNIT_SETTLER|YIELD_GOLD|125|3034.5703125|true|true|',
                'PURCHASE|UNIT|UNIT_SETTLER|YIELD_FAITH|nil|404.76953125|false|false|CURRENCY_NOT_SUPPORTED',
                'PRODUCTION_COUNT|65536|1',
            ]
        return rows + self.frames[section]


@pytest.mark.parametrize("outcome", ["winner=2; alive=true", "winner=-1; alive=false"])
def test_final_reports_keep_facts_and_drop_action_offers(outcome):
    conn = Replay(outcome)
    game = GameState(conn)
    civs = run(game.get_diplomacy())
    assert any(c.has_met for c in civs) and not any(c.available_actions for c in civs)
    assert "Can:" not in narrate.narrate_diplomacy(civs)
    trade = run(game.get_deal_options(2))
    report = narrate.narrate_deal_options(trade)
    assert "ECONOMIC" in report and "Our gold" in report and "tradeable" not in report
    spies = run(game.get_spies())
    assert spies[0].mission_end_turn == 253 and not spies[0].available_ops
    assert "scheduled" in narrate.narrate_spies(spies) and "spy_action" not in narrate.narrate_spies(spies)
    wc = run(game.get_world_congress())
    report = narrate.narrate_world_congress(wc)
    assert "Favor:" in report and "Next session" not in report and "GAME OVER" in report
    options = run(game.list_city_production(65536))
    assert options and all(o.can_produce is False for o in options)
    assert all(q.can_purchase is False for o in options for q in o.purchases)
    settler = next(o for o in options if o.item_name == "UNIT_SETTLER")
    assert any(q.cost == 125 and "GAME_OVER" in q.reasons for q in settler.purchases)
    assert "[can buy" not in narrate.narrate_city_production(options)
    gov = run(game.get_governors(True))
    assert gov.appointed and not gov.can_appoint and not gov.available_to_appoint
    assert "appoint_governor" not in narrate.narrate_governors(gov)
    routes = run(game.get_trade_routes())
    assert routes.game_over and routes.active_count == 2 and routes.capacity == 4
    report = narrate.narrate_trade_routes(routes)
    assert 'GAME OVER' in report and 'free route' not in report and 'moves' not in report
    assert conn.calls == 7


def test_outcome_precedes_native_permissions_without_caching():
    conn = Replay("winner=-1; alive=true")
    game = GameState(conn)
    assert any(c.available_actions for c in run(game.get_diplomacy()))
    conn.lua.execute('winner="unknown"')
    with pytest.raises(LuaError):
        run(game.get_diplomacy())
    conn.lua.execute('winner=0')
    assert not any(c.available_actions for c in run(game.get_diplomacy()))
    assert conn.calls == 3


def test_final_policy_report_keeps_slots_without_suggesting_changes():
    conn = PolicyConn()
    conn.lua.execute('Game.GetWinningTeam=function() return 2 end')
    gov = run(GameState(conn).get_policies())
    assert gov.slots and gov.can_change_now is False and not gov.available_policies
    report = narrate.narrate_policies(gov)
    assert "GAME OVER" in report and "set_policies" not in report


def test_historical_spy_orders_and_congress_reports_at_a_terminal_transition():
    # Inject only a change of outcome, preserving the original roster, ballot
    # and native stage. This is an adversarial replay, not a live vote.
    from test_domain_pairs import timelines

    operations = set()
    conn = Replay('alive=true')
    game = GameState(conn)

    async def check():
        for group in timelines():
            for point in group:
                conn.frames = point['frames']
                conn.lua.execute('winner=-1')
                before = await game.get_spies()
                wc = await game.get_world_congress()
                operations.update(op for s in before for op in getattr(s, "available_ops", []))
                conn.lua.execute('winner=2')
                after = await game.get_spies()
                closed = await game.get_world_congress()
                assert [(s.name, s.rank) for s in before] == [(s.name, s.rank) for s in after]
                assert not any(getattr(s, "available_ops", []) or getattr(s, "escape_routes", []) for s in after)
                assert "spy_action" not in narrate.narrate_spies(after)
                assert (wc.favor, wc.native_stage, wc.vote_review) == (closed.favor, closed.native_stage, closed.vote_review)
                assert not closed.proposals and not closed.max_votes
                assert "queue_wc_votes" not in narrate.narrate_world_congress(closed)

    run(check())
    assert {"COUNTERSPY", "TRAVEL", "FABRICATE_SCANDAL"} <= operations


@pytest.mark.parametrize('stage', ['STAGE1', 'STAGE2'])
def test_terminal_meeting_keeps_stage_evidence_without_choices(stage):
    from test_congress_proposals_lua import ProposalConn

    conn = ProposalConn(stage=stage)
    if stage == 'STAGE2':
        conn.lua.execute('resolutions={}')
    game = GameState(conn)
    opened = run(game.get_world_congress())
    assert opened.proposals and opened.proposal_status == "CHOICES"
    assert bool(opened.resolutions) == (stage == 'STAGE1')
    conn.lua.execute("Game.GetWinningTeam=function() return 2 end")
    closed = run(game.get_world_congress())
    assert closed.game_over and closed.native_stage == stage
    assert closed.proposal_status == 'GAME_OVER' and not closed.proposals
    assert not closed.resolutions and not closed.max_votes
    assert "queue_wc_votes" not in narrate.narrate_world_congress(closed)
