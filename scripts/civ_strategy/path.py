from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter

from civ_mcp.planning.search import fields, integer, label, require


def _prepare(tasks, stock):
    require(isinstance(tasks, list) and 1 <= len(tasks) <= 64, "Expected 1 to 64 tasks")
    require(isinstance(stock, dict), "Expected stock map")
    for resource, amount in stock.items():
        label(resource)
        if amount is not None:
            integer(amount)
    rows, parents, owners, spend = {}, {}, defaultdict(list), Counter()
    for task in tasks:
        fields(task, ("id", "duration"), ("after", "owner", "cost", "release"))
        key = label(task["id"])
        require(key not in rows, "Duplicate task")
        rows[key] = task
        duration = integer(task["duration"])
        integer(task.get("release", 0))
        if "owner" in task:
            owner = label(task["owner"])
            if duration:
                owners[owner].append(key)
        deps = task.get("after", [])
        require(isinstance(deps, list), "Expected prerequisite list")
        parents[key] = tuple(label(d) for d in deps)
        require(len(set(deps)) == len(deps), "Duplicate prerequisite")
        cost = task.get("cost", {})
        require(isinstance(cost, dict), "Expected cost map")
        for resource, amount in cost.items():
            spend[label(resource)] += integer(amount, 1)
    require(all(d in rows for deps in parents.values() for d in deps), "Unknown prerequisite")
    return rows, parents, owners, dict(spend)


def _earliest(rows, parents):
    start, finish = {}, {}
    for key in TopologicalSorter(parents).static_order():
        ready = max((finish[p] for p in parents[key]), default=0)
        start[key] = max(ready, rows[key].get("release", 0))
        finish[key] = start[key] + rows[key]["duration"]
    return start, max(finish.values())


def _search(rows, parents, owners, nodes):
    pending = [(0, parents)]
    used = 0
    best = None
    while pending:
        bound, deps = pending.pop()
        if best and bound >= best[0]:
            continue
        if used == nodes:
            pending.append((bound, deps))
            break
        used += 1
        early, bound = _earliest(rows, deps)
        order, conflict = deps.copy(), None
        for group in owners.values():
            previous, available = None, 0
            for key in sorted(group, key=lambda k: (early[k], k)):
                if previous is not None:
                    if available > early[key] and conflict is None:
                        conflict = previous, key
                    if previous not in deps[key]:
                        order[key] = (*deps[key], previous)
                available = max(available, early[key]) + rows[key]["duration"]
                previous = key
            bound = max(bound, available)
        start, duration = _earliest(rows, order)
        if best is None or duration < best[0]:
            best = duration, start, order
        if conflict and bound < best[0]:
            a, b = conflict
            for first, second in ((a, b), (b, a)):
                pending.append((bound, {**deps, second: (*deps[second], first)}))
    lower = min([best[0], *(bound for bound, _ in pending)])
    return lower, best, used


def _steps(rows, duration, start, order, deadline):
    latest = {key: duration - row["duration"] for key, row in rows.items()}
    for key in reversed(start):
        for p in order[key]:
            latest[p] = min(latest[p], latest[key] - rows[p]["duration"])
    return [
        dict(id=k, owner=rows[k].get("owner"), after=list(order[k]), start=start[k],
             finish=start[k] + rows[k]["duration"], latest_start=latest[k],
             float=latest[k] - start[k],
             deadline_latest_start=None if deadline is None else latest[k] + deadline - duration)
        for k in sorted(start, key=start.get)
    ]


def schedule(tasks, stock, deadline, *, nodes=20000):
    integer(nodes, 1)
    if deadline is not None:
        integer(deadline)
    rows, parents, owners, spend = _prepare(tasks, stock)
    conflicts = []
    result = dict(deadline=deadline, cost=spend, conflicts=conflicts, lower=None, upper=None,
                  gap=None, duration=None, critical=[], steps=[], nodes=0, node_limit=nodes,
                  slack=None, meets_deadline=None)
    for resource, amount in spend.items():
        have = stock.get(resource)
        if have is None or have < amount:
            conflicts.append(dict(kind="unknown_stock" if have is None else "insufficient_stock",
                                  resource=resource, required=amount, available=have,
                                  tasks=[k for k in rows if resource in rows[k].get("cost", {})]))
    try:
        TopologicalSorter(parents).prepare()
    except CycleError as exc:
        conflicts.append(dict(kind="cycle", tasks=exc.args[1]))
    if conflicts:
        reason = next((c["kind"] for c in conflicts if c["kind"] != "unknown_stock"), None)
        return dict(result, status="infeasible" if reason else "unknown", stop_reason=reason or "unknown_stock")
    lower, (duration, start, order), used = _search(rows, parents, owners, nodes)
    steps = _steps(rows, duration, start, order, deadline)
    optimal = lower == duration
    meets = None
    if deadline is not None and (duration <= deadline or lower > deadline):
        meets = duration <= deadline
    return dict(result, status="optimal" if optimal else "budget",
                stop_reason="bounds_closed" if optimal else "node_limit", lower=lower,
                upper=duration, gap=duration - lower, duration=duration, nodes=used,
                steps=steps, critical=[s["id"] for s in steps if not s["float"]],
                slack=None if deadline is None else deadline - duration, meets_deadline=meets)
