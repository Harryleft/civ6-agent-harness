"""Measure native production eligibility separately from complete purchase quotes."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shlex
from statistics import median

from civ_api import LUA_PRODUCTION_ELIGIBILITY, LUA_TRADER_CAPACITY, lua, decision, end_turn
from test_domain_batch import CITIES, sample


def command(names):
    # Use the same CanProduce + CanStartOperation predicate as a targeted request.
    body = [decision.LUA_TURN_WORLD, LUA_TRADER_CAPACITY, LUA_PRODUCTION_ELIGIBILITY, '''
local before=turnWorld()
local m,results=Game.GetLocalPlayer(),{}
local function city(id,targets)
 local pCity=CityManager.GetCity(m,id%65536)
 if not pCity or pCity:GetID()~=id or pCity:GetOwner()~=m then print("CITY_CHANGED");return end
 local bq=pCity:GetBuildQueue()
 for name in string.gmatch(targets,"[^ ]+") do
 local unit=name:match("^UNIT_")
 local kind,item=unit and "UNIT" or "BUILDING",(unit and GameInfo.Units or GameInfo.Buildings)[name]
 local state,canProduce=productionEligibility(pCity,bq,kind,item,true)
 if state~="OK" then print("PRODUCTION_UNKNOWN|"..id.."|"..name);return end
 results[#results+1]=id.."|"..name.."|"..tostring(canProduce)
 end
end
''']
    for city, keys in names.items():
        if (type(city) is not int or city < 0 or not keys or len(keys) != len(set(keys))
                or not all(re.fullmatch(r"(UNIT|BUILDING)_[A-Z0-9_]+", key) for key in keys)):
            raise ValueError("Bad city or item identity")
        body.append(f'city({city},"{" ".join(keys)}")')
    body.append(r'print(table.concat(results,"\n"));printTurnWorld(before)')
    code = " ".join(" ".join(body).splitlines())
    return "developer lua " + shlex.quote(code) + " --context ingame --execute"


def test_native_projection_compiles():
    from lupa import LuaRuntime
    names = {i: [o.item_name for o in lua.parse_city_production_response(sample()[f'production_{i}'])
                 if o.category in ('UNIT', 'BUILDING')] for i in CITIES}
    LuaRuntime().compile(shlex.split(command(names))[2])


def measure(path, first, count, cities, rounds, batches):
    events = {e['sequence']: e for e in map(json.loads, path.read_text().splitlines())}
    def result(i):
        e = events[i]
        assert not e['is_error'] and e['event'] == 'tool_result'
        return e['result']['content'][0]['text']
    def ms(i, j):
        t = lambda k: datetime.fromisoformat(events[k]['timestamp'])
        return (t(j)-t(i)).total_seconds()*1000
    def options(i):
        e = events[i]
        assert e['tool'] == 'get_city_production' and e['request'] == i-1
        doc = json.loads(result(i))
        args = events[i-1]['arguments']
        assert args['view'] == 'structured' and doc['city_id'] == args['city_id']
        return doc['city_id'], doc['options']
    names, reference = {}, {}
    for i in range(first, first+3*count, 3):
        city, (o,) = options(i)
        name = o['item_name']
        assert name == events[i-1]['arguments']['item_name'] and o['category'] == events[i-1]['arguments']['item_type']
        names.setdefault(city, []).append(name)
        reference[city,name] = o
    assert len(reference) == count and len(names) == cities
    base = ms(first-2, first+3*(count-1))
    timings = []
    for start in range(first+3*count, first+3*(count+cities*rounds), 3*cities):
        observed = {}
        for i in range(start, start+3*cities, 3):
            city, rows = options(i)
            for o in rows:
                if o['category'] in ('UNIT','BUILDING') and not o['is_repair']:
                    key = city, o['item_name']
                    assert key not in observed
                    observed[key] = o
        assert observed == reference
        timings.append(ms(start-2, start+3*(cities-1)))
    cmd = command(names)
    if not batches:
        print(cmd)
        return
    print(f"{count} targeted {base:.2f} ms vs {rounds} full rounds median {median(timings):.2f} ms, {base/median(timings):.2f}x")
    times, scopes = [], set()
    for i in batches:
        assert events[i-3]['input'] == cmd
        lines = result(i).splitlines()
        scopes.add(end_turn._world_observation(lines))
        answers = {}
        for row in lines:
            if row.startswith('TURN_WORLD'):
                continue
            city, name, flag = row.split('|')
            key = int(city), name
            assert key not in answers
            answers[key] = {'true': True, 'false': False, 'nil': None}[flag]
        assert answers == {k: o['can_produce'] for k,o in reference.items()}
        times.append(ms(i-3, i))
    assert len(scopes) == 1
    print(scopes, f"{len(times)} eligibility rounds {min(times):.2f}/{median(times):.2f}/{max(times):.2f} ms, {base/median(times):.2f}x")


def test_native_projection_handles_localized_refusals_and_unknown_capacity():
    import asyncio
    from test_purchase_quotes import QuoteConn

    conn = QuoteConn()
    conn.lua.execute("""
local trader=GameInfo.Units.UNIT_WARRIOR
trader.UnitType='UNIT_TRADER';GameInfo.Units.UNIT_TRADER=trader
Players[0].GetTrade=function() return {GetOutgoingRouteCapacity=function()return 1.5 end} end
CityOperationResults={FAILURE_REASONS='why'}
CityManager.CanStartOperation=function(_,_,params)
 if params.building then return false,{why={'LOC_NEEDS_TEMPLE'}} end
 return true
end
""")
    script = shlex.split(command({65537: ["BUILDING_MONUMENT", "UNIT_TRADER"]}))[2]
    lines = asyncio.run(conn.execute_write(script))
    assert lines[0].splitlines() == ["65537|BUILDING_MONUMENT|false", "65537|UNIT_TRADER|nil"]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path)
    parser.add_argument('--first', type=int, default=84)
    parser.add_argument('--count', type=int, default=100)
    parser.add_argument('--cities', type=int, default=3)
    parser.add_argument('--rounds', type=int, default=7)
    parser.add_argument('--batches', type=int, nargs='+')
    measure(**vars(parser.parse_args()))
