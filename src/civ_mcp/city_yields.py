import json
import math
from urllib.parse import unquote

from civ_mcp.lua import city_yields as native
from civ_mcp.snapshot import pending_facts

_ROW_METADATA = {'Index', 'Hash', 'PrimaryKey', 'RowId', 'rowid'}


def _facts(row):
    return {k: v for k, v in row.items() if k not in _ROW_METADATA}

def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _rows(rules, table, field=None, value=None):
    rows = list(rules.get(table, {}).values())
    return rows if field is None else [r for r in rows if r.get(field) == value]


def _arguments(rows):
    values = {}
    for row in rows:
        if row.get('Name') in values or row.get('Type') not in (None, 'ARGTYPE_IDENTITY') or any(
            row.get(k) not in (None, '') for k in ('Extra', 'SecondExtra')):
            return None
        values[row['Name']] = row.get('Value')
    return values


def compare_conditions(data):
    rules = data['rules']
    modifiers = []
    for link in _rows(rules, 'PolicyModifiers'):
        mid = link['ModifierId']
        m = _facts(rules.get('Modifiers', {}).get(mid, {}))
        dynamic = rules.get('DynamicModifiers', {}).get(m.get('ModifierType'), {})
        args = _arguments(_rows(rules, 'ModifierArguments', 'ModifierId', mid))
        flags = {k: v for k, v in m.items() if k not in ('ModifierId', 'ModifierType', 'Index', 'Hash')}
        supported = bool(data['rules_complete'] and args is not None and
            set(args) == {'Amount', 'DistrictType', 'YieldType'} and
            args.get('DistrictType') == 'DISTRICT_CAMPUS' and args.get('YieldType') == 'YIELD_SCIENCE' and
            dynamic.get('EffectType') == 'EFFECT_ADJUST_BUILDING_YIELD_MODIFIERS_FOR_DISTRICT' and
            dynamic.get('CollectionType') == 'COLLECTION_PLAYER_CITIES' and
            all(k in m and m[k] in (0, False) for k in ('NewOnly', 'Permanent', 'Repeatable', 'RunOnce')) and
            all(m.get(k) in (None, 0, False) for k in ('NewOnly', 'Permanent', 'Repeatable', 'RunOnce', 'OwnerStackLimit', 'SubjectStackLimit')) and
            not m.get('OwnerRequirementSetId'))
        supported &= set(m) <= {'ModifierId', 'ModifierType', 'Index', 'Hash', 'NewOnly', 'Permanent',
            'Repeatable', 'RunOnce', 'OwnerStackLimit', 'SubjectStackLimit', 'OwnerRequirementSetId', 'SubjectRequirementSetId'}
        sid = m.get('SubjectRequirementSetId')
        requirement_set = _facts(rules.get('RequirementSets', {}).get(sid, {}))
        requirements = []
        for rel in _rows(rules, 'RequirementSetRequirements', 'RequirementSetId', sid):
            rid = rel['RequirementId']
            row = _facts(rules.get('Requirements', {}).get(rid, {}))
            rargs = _arguments(_rows(rules, 'RequirementArguments', 'RequirementId', rid))
            spec = dict(id=rid, definition=row, arguments=rargs)
            requirements.append(spec)
        supported &= requirement_set.get('RequirementSetType') == 'REQUIREMENTSET_TEST_ALL' and len(requirements) == 1
        r = requirements[0] if len(requirements) == 1 else {}
        definition, rargs = r.get('definition', {}), r.get('arguments')
        supported &= bool(definition and rargs is not None and all(
            k in definition and definition[k] in (0, False) for k in ('Inverse', 'Reverse', 'Triggered', 'Persistent')))
        supported &= set(definition) <= {'RequirementId', 'RequirementType', 'Index', 'Hash', 'Inverse',
            'Reverse', 'Triggered', 'Persistent', 'Impact', 'Likeliness', 'ProgressWeight'}
        shape = definition.get('RequirementType')
        expected = {'Amount'} if shape == 'REQUIREMENT_CITY_HAS_X_POPULATION' else (
            {'Amount', 'DistrictType', 'YieldType'} if shape == 'REQUIREMENT_CITY_HAS_HIGH_ADJACENCY_DISTRICT' else set())
        supported &= bool(expected and rargs is not None and set(rargs) == expected)
        if shape == 'REQUIREMENT_CITY_HAS_HIGH_ADJACENCY_DISTRICT':
            supported &= bool(rargs and rargs.get('DistrictType') == 'DISTRICT_CAMPUS' and rargs.get('YieldType') == 'YIELD_SCIENCE')
        try:
            threshold = float((rargs or {})['Amount'])
            amount = float((args or {})['Amount'])
            supported &= math.isfinite(threshold) and math.isfinite(amount)
        except (KeyError, TypeError, ValueError):
            threshold = amount = None; supported = False
        branch = dict(modifier_id=mid, amount_percent=amount, target=(args or {}), flags=flags,
                      requirement_set=requirement_set, requirements=requirements,
                      comparison_supported=bool(supported))
        modifiers.append(branch)
        for city in data['cities']:
            campuses = [d for d in city['districts'] if d['base_district_type'] == 'DISTRICT_CAMPUS']
            observed = city['population'] if shape == 'REQUIREMENT_CITY_HAS_X_POPULATION' else (
                campuses[0]['plot_adjacency'].get('YIELD_SCIENCE') if len(campuses) == 1 else None)
            met = observed >= threshold if supported and _number(observed) else None
            plot_observed = None
            if shape == 'REQUIREMENT_CITY_HAS_HIGH_ADJACENCY_DISTRICT' and len(campuses) == 1:
                plot_observed = campuses[0].get('plot_adjacency', {}).get('YIELD_SCIENCE')
            if supported and shape == 'REQUIREMENT_CITY_HAS_HIGH_ADJACENCY_DISTRICT' and not campuses:
                met = False if data['scan_complete'] else None
            city.setdefault('policy_conditions', []).append(dict(modifier_id=mid, observed=observed,
                plot_observed=plot_observed, threshold=threshold, meets_observed_threshold=met,
                basis='observed population' if shape == 'REQUIREMENT_CITY_HAS_X_POPULATION' else 'plot:GetAdjacencyYield (comparison, not engine state)',
                native_conditions_met=None,
                native_effect_confirmed=None))
    data['modifiers'] = modifiers
    for city in data['cities']:
        campus = [d for d in city['districts'] if d['base_district_type'] == 'DISTRICT_CAMPUS']
        city['campus_status'] = 'absent' if not campus and data['scan_complete'] else (
            'complete' if len(campus) == 1 and campus[0]['complete'] is True and campus[0]['pillaged'] is False else 'unavailable_or_unknown')
        city['campus_buildings'] = [b for b in city['buildings'] if b['base_district_type'] == 'DISTRICT_CAMPUS']
    return data


def _consistent_engine_rows(rows, *, filtered):
    """A single-city request includes global modifier counts, but only one city's objects."""
    sizes = {"CY_ENGINE_MOD": 6, "CY_ENGINE_OBJECT": 9, "CY_ENGINE_SET": 6, "CY_ENGINE_REQUIREMENT": 6}
    if not rows or rows[-1] != ["CY_ENGINE_SCAN", "true", "~"]:
        return False
    seen = set()
    counts = {}
    for r in rows[:-1]:
        if not r or len(r) != sizes.get(r[0]) or not r[1].isascii() or not r[1].isdigit():
            return False
        tag = r[0]
        width = {"CY_ENGINE_MOD": 2, "CY_ENGINE_OBJECT": 3, "CY_ENGINE_SET": 3, "CY_ENGINE_REQUIREMENT": 4}[tag]
        key = tuple(r[:width])
        if key in seen:
            return False
        seen.add(key)
        if tag == "CY_ENGINE_MOD":
            if r[3] not in ("true", "false") or not all(v.isascii() and v.isdigit() and len(v)<=10 for v in r[4:]):
                return False
            if int(r[4]) > int(r[5]):
                return False
            counts[r[1]] = [int(r[4]), int(r[5])]
        elif tag == "CY_ENGINE_OBJECT":
            if (r[1] not in counts or r[3] != "LOC_MODIFIER_OBJECT_CITY" or r[6] not in ("true", "false")
                    or not all(v.isascii() and v.isdigit() for v in (r[2], r[7], r[8]))
                    or r[5] != f"City ({r[7]}), Owner: {r[8]}, Name: {r[4]}"):
                return False
            counts[r[1]][0] -= int(r[6] == "true")
            counts[r[1]][1] -= 1
        else:
            parent = "CY_ENGINE_OBJECT" if tag == "CY_ENGINE_SET" else "CY_ENGINE_SET"
            if (parent, r[1], r[2]) not in seen or not r[3].isascii() or not r[3].isdigit():
                return False
    return all(0 <= met <= tracked and (filtered or tracked == 0) for met, tracked in counts.values())


def bind_engine_conditions(data, *, filtered=False):
    rows = data.get('engine', [])
    if (data['policy'].get('slotted') is not True or not data.get('stable_world_turn') or not data['scan_complete'] or not data['requested_city_found']
            or not _consistent_engine_rows(rows, filtered=filtered)):
        return
    mods = {r[1]: r for r in rows if r[0] == 'CY_ENGINE_MOD'}
    objects = [r for r in rows if r[0] == 'CY_ENGINE_OBJECT']
    sets = {(r[1], r[2]): r for r in rows if r[0] == 'CY_ENGINE_SET'}
    requirements = {}
    for r in rows:
        if r[0] == 'CY_ENGINE_REQUIREMENT':
            requirements.setdefault((r[1], r[2]), []).append(r)
    definitions = {m['modifier_id']: m for m in data['modifiers']}
    for city in data['cities']:
        for cond in city.get('policy_conditions', []):
            mid = cond['modifier_id']; definition = definitions[mid]
            instances = [m for m in mods.values() if m[2] == mid]
            if len(instances) != 1 or not definition['comparison_supported']:
                continue
            inst = instances[0]
            targets = [o for o in objects if o[1] == inst[1] and o[7] == str(city['city_id']) and o[8] == str(city['owner'])]
            if len(targets) != 1:
                continue
            obj = targets[0]; key = (inst[1], obj[2]); state = sets.get(key)
            reqs = requirements.get(key, [])
            expected = {r['id'] for r in definition['requirements']}
            if not state or state[5] != definition['requirement_set']['RequirementSetId'] or len(reqs) != len(expected) or {r[4] for r in reqs} != expected:
                continue
            native_met = {'Met': True, 'NotMet': False}.get(state[4])
            if native_met is None or obj[6] != str(native_met).lower() or any(r[5] != state[4] for r in reqs):
                continue
            if inst[3] not in ('true', 'false'):
                continue
            cond.update(native_conditions_met=native_met,
                        native_effect_confirmed=inst[3] == 'true' and native_met,
                        native_requirement_state=state[4], native_modifier_instance=inst[1],
                        native_object_id=obj[2], native_requirement_instance=state[3])
            if cond['meets_observed_threshold'] is not None and cond['meets_observed_threshold'] != native_met:
                cond['native_effect_confirmed'] = None
                data['status'] = 'unknown'
                data['errors'].append(dict(section='native_condition', error=f"{city['city_id']} {mid}: native condition disagrees with observed threshold"))


def _uses_power(building):
    return bool(building['required_power'] or building['bonus_with_power'] or building['entertainment_bonus_with_power'])


def _building_context(city, data, scoped):
    districts = {}
    for d in city['districts']:
        districts.setdefault(d['base_district_type'], []).append(d)
    for b in city['buildings']:
        if not _uses_power(b):
            continue
        sites = districts.get(b['base_district_type'], [])
        site = sites[0] if len(sites) == 1 else None
        power = city.get('power', {})
        status = 'unknown'
        if scoped and b['pillaged'] is True:
            status = 'pillaged'
        elif scoped and b['pillaged'] is False and site:
            if site['pillaged'] is True or site['complete'] is False:
                status = 'district_unavailable'
            elif site['complete'] and site['pillaged'] is False and power['required'] and b['required_power']:
                status = {True: 'powered', False: 'unpowered', None: 'unknown'}[power['fully_powered']]
        b['power_bonus_status'] = status

    science = None
    buildings = city['campus_buildings']
    campuses = districts.get('DISTRICT_CAMPUS', [])
    if scoped:
        if not buildings or (len(campuses) == 1 and (campuses[0]['pillaged'] or campuses[0]['complete'] is False)):
            science = 0
        elif city['campus_status'] == 'complete' and all(b['pillaged'] is not None for b in buildings):
            values = [b['yields']['YIELD_SCIENCE'] for b in buildings if not b['pillaged']]
            if all(v is not None for v in values):
                science = sum(values)
    city['campus_building_science'] = science
    conditions = city.get('policy_conditions', [])

    def percent(field):
        if science == 0:
            return 0
        if science is None or not conditions or any(cond[field] is None for cond in conditions):
            return None
        return sum(mod['amount_percent'] for mod, cond in zip(data['modifiers'], conditions, strict=True) if cond[field])

    city['rationalism_threshold_percent'] = percent('meets_observed_threshold')
    city['rationalism_active_percent'] = (
        0 if scoped and data['policy'].get('slotted') is False else percent('native_effect_confirmed'))


def brief(data):
    def number(v):
        return 'unknown' if v is None else str(v).removesuffix('.0')
    def state(v):
        return {True: 'yes', False: 'no', None: 'unknown'}[v]
    def amounts(values):
        facts = ','.join(f"{k.removeprefix('YIELD_')}={number(v)}" for k, v in values.items() if v is None or v != 0)
        return facts or ('all six yields 0' if len(values) == 6 else 'unknown')
    p = data['policy']
    lines = [f"City yields: {data['status']} | {data.get('identity')} | current owned cities",
             'Sources: native district/plot yields; current GameInfo rules; GameCore requirement instances when slotted.',
             f"Rationalism: unlocked {state(p.get('unlocked'))}; can slot {state(p.get('can_slot'))}; slotted {state(p.get('slotted'))}."]
    branch_names = {m['modifier_id']: f'B{i}' for i,m in enumerate(data['modifiers'],1)}
    for m in data['modifiers']:
        args = m['target']
        lines.append(f"  {branch_names[m['modifier_id']]} = {m['modifier_id']}: {number(m['amount_percent'])}% {args.get('YieldType', 'unknown')} from {args.get('DistrictType', 'unknown')} buildings; "
                     f"comparison {'supported' if m['comparison_supported'] else 'unknown'}; flags {json.dumps(m['flags'], ensure_ascii=False, separators=(',', ':'))}; "
                     f"{json.dumps(m['requirement_set'], ensure_ascii=False, separators=(',', ':'))}; "
                     f"{json.dumps(m['requirements'], ensure_ascii=False, separators=(',', ':'))}")
    for c in data['cities']:
        lines.append(f"{c['name']} [id:{c['city_id']}] pop {number(c['population'])}; food surplus {number(c['food_surplus'])}; campus {c['campus_status']}.")
        lines.append(f"  City yields {amounts(c['yields'])}. Happiness adjustment on non-food yields {number(c['happiness_nonfood_yield_percent'])}%.")
        power = c.get('power', {})
        if power.get('required') or any('power_bonus_status' in b for b in c['buildings']):
            lines.append(f"  Power required {number(power.get('required'))}, free {number(power.get('free'))}, temporary {number(power.get('temporary'))}, fully powered {state(power.get('fully_powered'))}, by project {state(power.get('by_project'))}.")
        for d in c['districts']:
            if d['district_type'] == 'DISTRICT_CITY_CENTER':
                continue
            fields = []
            for label, values in [('district_adj', d['adjacency']), ('plot_adj', d['plot_adjacency']), ('yield', d['yields'])]:
                if label != 'district_adj' and values == d['adjacency']:
                    fields.append(f'{label}=district_adj')
                else:
                    fields.append(f"{label} {amounts(values)}")
            lines.append(f"  {d['district_type']} [id:{d['district_id']}] ({d['x']},{d['y']}) complete {state(d['complete'])}, pillaged {state(d['pillaged'])}; " + '; '.join(fields))
        for b in c['buildings']:
            if 'power_bonus_status' not in b and b['base_district_type'] != 'DISTRICT_CAMPUS' and b['pillaged'] is False:
                continue
            detail = f"  {b['building_type']} pillaged {state(b['pillaged'])}, native {amounts(b['yields'])}"
            if 'power_bonus_status' in b:
                bonus = dict(b['bonus_with_power'] or {})
                if b['entertainment_bonus_with_power']:
                    bonus['AMENITIES'] = b['entertainment_bonus_with_power']
                detail += f", requires {number(b['required_power'])} power, {b['power_bonus_status']}, bonus rule {amounts(bonus) if bonus else 'unknown'}"
            lines.append(detail)
        lines.append(f"  Native output of intact campus buildings {number(c['campus_building_science'])} science. "
                     f"Rationalism by thresholds {number(c['rationalism_threshold_percent'])}%, currently applicable {number(c['rationalism_active_percent'])}%.")
        for cond in c.get('policy_conditions', []):
            lines.append(f"  {branch_names[cond['modifier_id']]}: observed {number(cond['observed'])} / required {number(cond['threshold'])}; threshold met {state(cond['meets_observed_threshold'])}; native condition {state(cond['native_conditions_met'])}; native branch active {state(cond['native_effect_confirmed'])}.")
    lines.append('Power rules and policy percentages describe bonuses. Do not add them to native yields. Regional effects and net changes require separate evidence.')
    lines.append('Thresholds use population and plot adjacency. Native branches report engine state. Use --view structured for rules and zero yields or --view evidence for six city yield tooltips.')
    if not data['rules_complete']:
        lines.append('Current rule graph incomplete; all comparisons unknown.')
    for error in data['errors']:
        lines.append(f"Unavailable {error['section']}: {error['error']}")
    return '\n'.join(lines)


async def read_context(game, city_id=None, view='brief'):
    if view not in ('brief', 'structured', 'evidence'):
        raise ValueError('City yield view must be brief, structured or evidence')
    code = native.build_query(city_id, evidence=view == 'evidence')
    pending = pending_facts(game)
    if any(pending.values()):
        return dict(schema_version=1, status='blocked', pending=pending,
                    error='Pending operation exists; confirm its original request first.')
    rows = await game.conn.execute_write(code, timeout=30.0)
    try:
        data = native.parse_response(rows)
    except (ValueError, KeyError, IndexError, OverflowError) as exc:
        message = f"Invalid city yield evidence: {exc}"
        return dict(schema_version=1, status="unknown", error=message, report=message,
                    cities=[], scan_complete=False, native_fields_complete=False, native_conditions_complete=False,
                    rules_complete=False, next_command="city list")
    engine_rows, final_rows = None, None
    if view == 'evidence' or data['policy'].get('slotted') is True:
        engine_rows = await game.conn.execute_read(native.build_engine_query(city_id), timeout=30.0)
        data['engine'] = [[unquote(v) for v in row.split('|')]
                          for row in engine_rows if row.startswith('CY_ENGINE_')]
        final_rows = await game.conn.execute_write(native.LUA_TURN_WORLD + '\nlocal before=turnWorld();printTurnWorld(before)\n' + f'print({native.SENTINEL!r})', timeout=30.0)
    from civ_mcp.end_turn import _world_observation
    try:
        world, turn = _world_observation(rows)
        civ, seed, owner = world
        witnesses = [r for r in rows if r.startswith('TURN_WORLD_SEEN|')]
        stable = witnesses == [f'TURN_WORLD_SEEN|{civ}|{seed}|{owner}|{turn}'] * 2
        data['identity'] = dict(civilization=civ, seed=seed, player_id=owner, turn=turn)
        stable &= all(c['owner'] == owner for c in data['cities'])
        for extra in (engine_rows, final_rows):
            if extra is not None:
                stable &= _world_observation(extra) == (world, turn)
                stable &= [r for r in extra if r.startswith("TURN_WORLD_SEEN|")] == witnesses
    except ValueError:
        stable = False; data['identity'] = None
    data.update(schema_version=1, stable_world_turn=stable, pending=pending,
                scope='owned cities, placed districts including unfinished; current GameInfo rules; not atomic')
    if city_id is not None and (not data["requested_city_found"] or [c["city_id"] for c in data["cities"]] != [city_id]):
        data.update(requested_city_found=False, error="Owned city ID not found or changed", next_command="city list")
        data["cities"] = []
    scoped = stable and data['scan_complete'] and data['requested_city_found']
    data['native_fields_complete'] = scoped and all(
        all(c[k] is not None for k in ('population', 'food_surplus', 'happiness_nonfood_yield_percent')) and
        all(v is not None for v in c['yields'].values()) and
        all(b['required_power'] and b['bonus_with_power'] is not None and all(v is not None for v in c['power'].values())
            for b in c['buildings'] if _uses_power(b)) and
        all(d['complete'] is not None and d['pillaged'] is not None and
            all(v is not None for v in (*d['adjacency'].values(), *d['plot_adjacency'].values(), *d['yields'].values())) for d in c['districts']) and
        all(b['pillaged'] is not None and len(b['yields']) == 6 and all(v is not None for v in b['yields'].values()) for b in c['buildings']) for c in data['cities'])
    complete = stable and data['scan_complete'] and data['requested_city_found'] and data['rules_complete'] and data['native_fields_complete'] and bool(data['policy']) and all(v is not None for v in data['policy'].values())
    data['status'] = 'ready' if complete else 'unknown'
    if not stable or not data['scan_complete']:
        data['rules_complete'] = False
    compare_conditions(data)
    bind_engine_conditions(data, filtered=city_id is not None)
    for city in data['cities']:
        _building_context(city, data, scoped)
        if view == 'evidence':
            city['science_tooltip'] = city.get('yield_tooltips', {}).get('YIELD_SCIENCE')
    data['native_conditions_complete'] = None
    if data['policy'].get('slotted') is True:
        data['native_conditions_complete'] = scoped and bool(data["modifiers"]) and all(
            c['native_conditions_met'] is not None and c['native_effect_confirmed'] is not None
            for city in data['cities'] for c in city.get('policy_conditions', []))
        if not data['native_conditions_complete']:
            data['status'] = 'unknown'
            data['errors'].append(dict(section='native_condition', error='Equipped policy conditions are incomplete or unbound; no effect confirmed.'))
    if view == 'brief':
        summary = dict(schema_version=1, status=data['status'], report=brief(data))
        if data.get('error'):
            summary.update(error=data['error'], next_command=data['next_command'])
            summary['report'] += '\n' + data['error']
        return summary
    return data
