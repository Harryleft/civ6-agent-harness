"""Earliest guaranteed terminal win on a declared, partially observed event DAG.

Nature chooses any listed successor after seeing our action. A decision is shared
by all states still consistent with the same observable history.
"""
from .search import fields, integer, label, require

ROUTES = {"science", "culture", "religion", "domination", "diplomacy", "score"}


def _ids(values, states):
    require(isinstance(values, list) and values
            and all(label(v) in states for v in values) and len(set(values)) == len(values),
            "Expected distinct, known state IDs")


def _validate(spec):
    fields(spec, ("kind", "limit", "routes", "start", "states"), ("history",))
    limit = integer(spec["limit"], 1)
    routes, states = spec["routes"], spec["states"]
    _ids(routes, ROUTES)
    require(isinstance(states, dict), "Expected event states")
    _ids(spec["start"], states)
    require(isinstance(spec.get("history", []), list), "Expected observed history")
    for key, row in states.items():
        label(key)
        fields(row, ("turn", "observation"), ("actions", "outcome"))
        label(row["observation"])
        require(integer(row["turn"], 1) <= limit, "Turn exceeds the game limit")
        require(("actions" in row) != ("outcome" in row), "Expected a decision or an outcome")
        if "outcome" in row:
            end = label(row["outcome"])
            require(end in routes or end in ("loss", "unknown"), "Invalid or disabled victory")
            require(end != "score" or row["turn"] == limit, "Early score victory")
        else:
            require(isinstance(row["actions"], dict) and row["actions"], "Missing actions")
            for action, targets in row["actions"].items():
                label(action)
                _ids(targets, states)
    for row in states.values():
        for targets in row.get("actions", {}).values():
            require(all(states[t]["turn"] > row["turn"] for t in targets),
                    "Every event must advance the turn")


def _visible(row):
    return row["turn"], row["observation"]


def _choices(states, group):
    return sorted(set.intersection(*(set(states[s].get("actions", {})) for s in group)))


def _replies(states, group, action):
    buckets = {}
    for key in group:
        for target in states[key]["actions"][action]:
            buckets.setdefault(_visible(states[target]), set()).add(target)
    return {signal: tuple(sorted(ids)) for signal, ids in sorted(buckets.items())}


def _start(spec):
    _validate(spec)
    states = spec["states"]
    root = tuple(sorted(spec["start"]))
    require(len({_visible(states[s]) for s in root}) == 1, "Start needs one visible observation")
    for step in spec.get("history", []):
        fields(step, ("choice", "turn", "observation"))
        action = label(step["choice"])
        require(action in _choices(states, root), "History uses an unavailable choice")
        signal = integer(step["turn"], 1), label(step["observation"])
        replies = _replies(states, root, action)
        require(signal in replies, "Observation outside model: rebuild before replanning")
        root = replies[signal]

    return root


def solve_victory(spec, nodes):
    root = _start(spec)
    states = spec["states"]
    # Expand common choices, never a subset of the replies to a choice. Preserve
    # unexpanded actions as unknown so a small budget cannot prove impossibility.
    queue, ids, graph = [root], {root: 0}, {}
    used = 0
    for group in queue:
        row = states[group[0]]
        require(all(states[s].get("outcome") == row.get("outcome") for s in group),
                "Terminal results must be distinguishable")
        edges = {}
        for action in _choices(states, group):
            if used == nodes:
                break
            used += 1
            children = list(_replies(states, group, action).values())
            edges[action] = children
            for child in children:
                if child not in ids:
                    ids[child] = len(queue)
                    queue.append(child)
        graph[group] = edges

    # limit + 1 represents infinity internally. Min over our choices, max over
    # every observable response. Upper bounds always have a complete policy.
    inf = spec["limit"] + 1
    bounds, witness = {}, {}
    cutoff = False
    for group in sorted(queue, key=lambda g: states[g[0]]["turn"], reverse=True):
        row = states[group[0]]
        turn, end = row["turn"], row.get("outcome")
        if end:
            bounds[group] = (inf if end == "loss" else turn, turn if end in ROUTES else inf)
            continue
        low = high = inf
        if len(graph[group]) < len(_choices(states, group)):
            low = turn + 1
            cutoff = True
        for action, children in graph[group].items():
            low = min(low, max(bounds[c][0] for c in children))
            candidate = max(bounds[c][1] for c in children)
            if candidate < high:
                high = candidate
                witness[group] = action
        bounds[group] = low, high

    low, high = bounds[root]
    policy, first = [], []
    active = {root} if high < inf else set()
    for group in sorted(queue, key=lambda g: states[g[0]]["turn"]):
        if group not in active:
            continue
        turn, observation = _visible(states[group[0]])
        item = dict(id=ids[group], turn=turn, observation=observation, guaranteed_by=bounds[group][1])
        if group in witness:
            action = witness[group]
            children = graph[group][action]
            active.update(children)
            item.update(choice=action, replies=[ids[c] for c in children])
            if group == root:
                first.append(dict(choice=action, turn=turn))
        else:
            item["outcome"] = states[group[0]]["outcome"]
        policy.append(item)

    # Dual of the winning policy. To exclude a faster guarantee, every
    # common action needs just one legal reply that still rules it out.
    refutation, active = [], {root}
    for group in sorted(queue, key=lambda g: states[g[0]]["turn"]):
        if group not in active:
            continue
        row = states[group[0]]
        entry = dict(id=ids[group], turn=row["turn"], observation=row["observation"])
        refutation.append(entry)
        if row.get("outcome") == "loss":
            entry["reason"] = "loss"
        elif row["turn"] + int("actions" in row) >= low:
            entry["reason"] = "time"
        else:
            entry["responses"] = {}
            for action, children in graph[group].items():
                bad = max(children, key=lambda c: bounds[c][0])
                entry["responses"][action] = ids[bad]
                active.add(bad)

    if low == inf:
        status, reason = "no_guarantee", "all_choices_refuted"
    elif low == high:
        status, reason = "optimal", "bound_closed"
    elif cutoff:
        status, reason = "budget", "node_limit"
    else:
        status, reason = "unknown", "unresolved_outcome"
    result = dict(
        status=status, refutation=refutation, native_optimality="unknown",
        stop_reason=reason, metric="earliest_guaranteed_win_turn",
        lower=low if low < inf else None, upper=high if high < inf else None,
        gap=high-low if high < inf else None, policy=policy, first_decisions=first,
        nodes=used, node_limit=nodes, context=dict(
            scope="declared event graph only, not native game optimality",
            turn=states[root[0]]["turn"], limit=spec["limit"], routes=spec["routes"],
            node_unit="one shared choice with all its replies"))

    verify_bounds(spec, result)
    return result


def verify_bounds(spec, result):
    """Replay both inequalities from visible histories, without running search.

    A null lower denotes impossibility in this graph. A null upper provides
    no guarantee. Neither direction establishes coverage of the native game.
    """
    states, root = spec["states"], _start(spec)
    inf = spec["limit"] + 1
    floor = inf if result["lower"] is None else integer(result["lower"], 1)
    ceiling = inf if result["upper"] is None else integer(result["upper"], 1)
    require(floor <= ceiling and (floor < inf or result["lower"] is None)
            and (ceiling < inf or result["upper"] is None), "Invalid victory interval")
    status = result["status"]
    require(status == "no_guarantee" if floor == inf else
            status == "optimal" if floor == ceiling else status in ("unknown", "budget"),
            "Status does not match interval")
    require(result["gap"] == (ceiling - floor if ceiling < inf else None), "Invalid gap")

    def replay(rows, winning):
        entries = {integer(r["id"]): r for r in rows}
        require(len(entries) == len(rows), "Duplicate certificate ID")
        pending, seen = [(root, 0)], {}
        while pending:
            group, index = pending.pop()
            require(index in entries, "Missing certificate node")
            if index in seen:
                require(seen[index] == group, "Different histories mapped to one certificate node")
                continue
            seen[index] = group
            node = entries[index]
            row = states[group[0]]
            require(_visible(node) == _visible(row), "Wrong visible history")
            end = row.get("outcome")
            require(all(states[k].get("outcome") == end for k in group), "Mixed terminal observations")
            if winning:
                require(row["turn"] <= integer(node["guaranteed_by"]) <= ceiling, "Late terminal or decision")
                if end:
                    require(end in ROUTES and node.get("outcome") == end, "Unproven terminal")
                    continue
                action = node["choice"]
                require(action in _choices(states, group), "Invalid policy action")
                replies = _replies(states, group, action)
                ids = node["replies"]
                require(len(ids) == len(replies), "Missing policy response")
                for child, child_id in zip(replies.values(), ids, strict=True):
                    require(integer(child_id) in entries and
                            integer(entries[child_id]["guaranteed_by"]) <= node["guaranteed_by"],
                            "Missing or late policy reply")
                    pending.append((child, child_id))
            elif node.get("reason") == "loss":
                require(end == "loss", "Unproven loss")
            elif node.get("reason") == "time":
                require(row["turn"] + int(end is None) >= floor, "Time bound is too early")
            else:
                answers = node["responses"]
                require(not end and set(answers) == set(_choices(states, group)), "Incomplete refutation")
                for action, child_id in answers.items():
                    require(integer(child_id) in entries, "Missing adverse reply")
                    replies = _replies(states, group, action)
                    signal = _visible(entries[child_id])
                    require(signal in replies, "Invented adverse reply")
                    pending.append((replies[signal], child_id))
        require(seen.keys() == entries.keys(), "Unused certificate node")

    replay(result["refutation"], False)
    if ceiling < inf:
        replay(result["policy"], True)
        start = next(r for r in result["policy"] if r["id"] == 0)
        expected = [dict(turn=start["turn"], choice=start["choice"])] if "choice" in start else []
        require(result["first_decisions"] == expected, "Unverified first decision")
    else:
        require(not result["policy"] and not result["first_decisions"], "Unsupported policy")
