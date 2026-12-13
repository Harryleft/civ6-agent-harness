"""Finite policies over shared observations. All bounds use exact integers."""
from __future__ import annotations

from dataclasses import dataclass, replace
from math import prod
from typing import Iterable


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(value, minimum=0):
    require(type(value) is int and value >= minimum, f"Expected integer >= {minimum}")
    return value


def label(value):
    require(isinstance(value, str) and value.strip(), "Missing name")
    return value


def fields(obj, required, optional=()):
    require(isinstance(obj, dict) and set(required) <= obj.keys()
            and obj.keys() <= set(required) | set(optional),
            f"Expected fields {required}, optional {optional}")


def named(rows):
    require(isinstance(rows, list) and rows, "Expected non-empty list")
    names = [label(r.get("name")) if isinstance(r, dict) else None for r in rows]
    require(None not in names and len(set(names)) == len(rows), "Invalid or duplicate names")
    return rows


@dataclass(frozen=True)
class Option:
    name: str
    gains: tuple[int, ...]
    costs: tuple[tuple[str, int], ...]
    requires: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class Decision:
    name: str
    history: tuple[str, ...]
    worlds: tuple[int, ...]
    options: tuple[Option, ...]


def compile_policy(spec, blind):
    fields(spec, ("worlds", "groups", "budgets", "metric"), ("target",))
    worlds, budgets = named(spec["worlds"]), spec["budgets"]
    require(isinstance(budgets, dict), "Expected resource limits")
    for key, cap in budgets.items():
        label(key)
        integer(cap)
    for w in worlds:
        fields(w, ("name",), ("weight", "signals"))
        integer(w.get("weight", 1), 1)
        require(isinstance(w.get("signals", []), list), "Expected signal array")
        for signal in w.get("signals", []):
            label(signal)
    steps = []
    owners = {}
    groups = named(spec["groups"])
    for group in groups:
        fields(group, ("name", "options"), ("stage",))
        integer(group.get("stage", 0))
    for group in sorted(groups, key=lambda g: g.get("stage", 0)):
        stage = group.get("stage", 0)
        partitions = {}
        for i, w in enumerate(worlds):
            signals = w.get("signals", [])
            require(stage <= len(signals), "Missing observation for decision stage")
            history = () if blind else tuple(signals[:stage])
            partitions.setdefault(history, []).append(i)
        rows = []
        for row in named(group["options"]):
            fields(row, ("name", "gain"), ("cost", "requires"))
            costs = row.get("cost", {})
            require(isinstance(costs, dict) and costs.keys() <= budgets.keys(), "Unknown resource")
            gain = row["gain"]
            if type(gain) is int:
                gain = [gain] * len(worlds)
            require(isinstance(gain, list) and len(gain) == len(worlds), "One gain per world")
            costs = {k: integer(v) for k, v in costs.items()}
            requires = row.get("requires", {})
            require(isinstance(requires, dict), "Expected prerequisite choices")
            rows.append((row["name"], tuple(map(integer, gain)),
                         tuple((k, v) for k, v in costs.items() if v), requires))
        for history, ids in partitions.items():
            choices = []
            for name, gains, costs, requires in rows:
                prior = []
                for dep, choice in requires.items():
                    # Every world sharing this history has the same earlier prefix.
                    index = owners.get((dep, ids[0]))
                    require(index is not None and any(o.name == choice for o in steps[index].options),
                            "Prerequisite must name an earlier group and option")
                    prior.append((index, choice))
                choices.append(Option(name, gains, costs, tuple(prior)))
            for i in ids:
                owners[group["name"], i] = len(steps)
            steps.append(Decision(group["name"], history, tuple(ids), tuple(choices)))
    return steps


def solve(spec, nodes=20000, *, blind=False):
    """Maximize expected points, worst points or weighted target coverage.

    A node is a partial policy. For every scenario allow all remaining decisions
    to choose their best option independently, even if it overspends or sees
    hidden information. This relaxation bounds every feasible continuation.
    """
    integer(nodes, 1)
    steps = compile_policy(spec, blind)
    # If the first choice already observes a signal, no policy variable or
    # resource constraint crosses its disjoint histories. Shared openings
    # MUST be solved jointly; splitting those would leak future information.
    parts = {}
    for step in steps:
        parts.setdefault(step.history[:1], []).append(step)
    if not blind and () not in parts and 1 < len(parts) <= nodes:
        return _split(spec, nodes, parts)
    return _joint(spec, nodes, steps)


def _joint(spec, nodes, steps):
    worlds, budgets, metric = spec["worlds"], spec["budgets"], spec["metric"]
    require(metric in ("expected", "worst", "coverage"), "Unknown objective")
    require(("target" in spec) == (metric == "coverage"), "Only coverage requires target")
    target = integer(spec.get("target", 1), 1)
    weights = tuple(w.get("weight", 1) for w in worlds)
    total = 1 if metric == "worst" else sum(weights)

    def score(values: Iterable[int]):
        if metric == "worst":
            return min(values)
        if metric == "coverage":
            return sum(w for v, w in zip(values, weights, strict=True) if v >= target)
        return sum(v*w for v, w in zip(values, weights, strict=True))

    zero = (0,) * len(worlds)
    remaining = [zero] * (len(steps)+1)
    for depth in reversed(range(len(steps))):
        step = steps[depth]
        bound = list(remaining[depth+1])
        for i in step.worlds:
            bound[i] += max(o.gains[i] for o in step.options)
        remaining[depth] = tuple(bound)

    incumbent, best = -1, None
    expanded = pruned = over = unmet = 0
    # Lazy sibling expansion keeps the node budget independent of fan-out.
    stack = [(score(remaining[0]), (), zero, {}, 0)]
    while stack and expanded < nodes:
        upper, path, gains, spent, cursor = stack.pop()
        if upper <= incumbent:
            pruned += 1
            continue
        depth = len(path)
        step = steps[depth]
        option = step.options[cursor]
        if cursor + 1 < len(step.options):
            stack.append((upper, path, gains, spent, cursor+1))
        expanded += 1
        if any(path[index] != choice for index, choice in option.requires):
            unmet += 1
            continue
        new = spent.copy()
        values = list(gains)
        feasible = True
        for i in step.worlds:
            values[i] += option.gains[i]
            for key, qty in option.costs:
                new[i, key] = new.get((i, key), 0) + qty
                if new[i, key] > budgets[key]:
                    feasible = False
                    break
            if not feasible:
                break
        if not feasible:
            over += 1
            continue
        path = path + (option.name,)
        if len(path) == len(steps):
            value = score(values)
            if value > incumbent:
                incumbent, best = value, (path, values, new)
        else:
            limit = score(a+b for a, b in zip(values, remaining[len(path)], strict=True))
            if limit > incumbent:
                stack.append((limit, path, tuple(values), new, 0))
            else:
                pruned += 1

    ceiling = max([incumbent] + [item[0] for item in stack])
    exact = best is not None and ceiling == incumbent
    result = dict(status="optimal" if exact else "budget" if stack else "infeasible",
                  stop_reason="bound_closed" if exact else "node_limit" if stack else "no_feasible_policy",
                  metric=metric, denominator=total, lower=None, upper=ceiling if ceiling >= 0 else None,
                  gap=None, nodes=expanded, node_limit=nodes, pruned=pruned, over_budget=over, unmet_prerequisites=unmet,
                  policies_before_constraints=prod(len(d.options) for d in steps),
                  policy=[], scenarios=[], budgets=budgets)
    if metric == "coverage":
        result["target"] = target
    if best is not None:
        path, values, spent = best
        result.update(lower=incumbent, gap=ceiling-incumbent,
                      policy=[dict(group=d.name, history=list(d.history), choice=c)
                              for d, c in zip(steps, path, strict=True)],
                      scenarios=[dict(name=w["name"], gain=values[i], weight=weights[i],
                                      spent={k: spent.get((i, k), 0) for k in budgets})
                                 for i, w in enumerate(worlds)])
    return result


def _split(spec, nodes, parts):
    """Factor free initial observations. Node allowance is shared, not multiplied."""
    pieces = []
    remaining = nodes
    for key in parts:
        indices = [i for i, w in enumerate(spec["worlds"]) if tuple(w["signals"][:1]) == key]
        local_groups = []
        for g in spec["groups"]:
            options = [dict(row, gain=[row["gain"][i] for i in indices])
                       if isinstance(row["gain"], list) else row for row in g["options"]]
            local_groups.append(dict(g, options=options))
        local = dict(spec, groups=local_groups, worlds=[spec["worlds"][i] for i in indices])
        allowance = remaining // (len(parts)-len(pieces))
        part = _joint(local, allowance, compile_policy(local, False))
        remaining -= part["nodes"]
        pieces.append(part)
    worst = spec["metric"] == "worst"
    combine = min if worst else sum
    impossible = any(p["status"] == "infeasible" for p in pieces)
    upper = None if impossible else combine(p["upper"] for p in pieces)
    lower = None if any(p["lower"] is None for p in pieces) else combine(p["lower"] for p in pieces)
    gap = None if lower is None else upper-lower
    counts = {k: sum(p[k] for p in pieces) for k in ("nodes", "pruned", "over_budget", "unmet_prerequisites")}
    result = dict(pieces[0], **counts, node_limit=nodes, independent_histories=len(parts),
                  lower=lower, upper=upper, gap=gap,
                  status="infeasible" if impossible else "optimal" if gap == 0 else "budget",
                  stop_reason="no_feasible_policy" if impossible else "bound_closed" if gap == 0 else "node_limit",
                  denominator=1 if worst else sum(p["denominator"] for p in pieces),
                  policies_before_constraints=prod(p["policies_before_constraints"] for p in pieces),
                  policy=[], scenarios=[])
    if lower is not None:
        result["policy"] = [d for p in pieces for d in p["policy"]]
        by_name = {s["name"]: s for p in pieces for s in p["scenarios"]}
        result["scenarios"] = [by_name[w["name"]] for w in spec["worlds"]]
    return result


def compare_information(spec, nodes=20000):
    informed = solve(spec, nodes)
    blind = solve(spec, nodes, blind=True)
    value = {"lower": None, "upper": None, "denominator": informed["denominator"]}
    if informed["lower"] is not None and blind["lower"] is not None:
        # A policy can always ignore a free signal.
        value.update(lower=max(0, informed["lower"] - blind["upper"]),
                     upper=informed["upper"] - blind["lower"])
    return dict(informed=informed, blind=blind, information_value=value)


def compare_choices(spec, focus, options, nodes):
    """Fix one present decision at a time. Re-optimize every other decision.

    Restrict only after compilation so prerequisites referring to another
    opening remain valid and make that continuation infeasible as intended.
    A stage-zero decision couples all worlds, so no history split is needed.
    """
    steps = compile_policy(spec, blind=False)
    index = next((i for i, d in enumerate(steps) if d.name == focus and not d.history), None)
    require(index is not None, "Focus must name a current (stage zero) decision group")
    step = steps[index]
    lookup = {o.name: o for o in step.options}
    names = list(lookup) if options is None else options
    require(isinstance(names, list) and names and all(label(n) in lookup for n in names)
            and len(set(names)) == len(names), f"Expected distinct choices from {list(lookup)}")
    require(nodes >= len(names), "Allow at least one node per choice or select fewer choices")
    rows = []
    share, extra = divmod(nodes, len(names))
    for i, name in enumerate(names):
        steps[index] = replace(step, options=(lookup[name],))
        run = _joint(spec, share + (i < extra), steps)
        rows.append(dict(choice=name, **{k: run[k] for k in (
            "status", "nodes", "lower", "upper", "policy", "scenarios")}))

    # If no witness exists a branch may still be infeasible. Do not price
    # its regret, but keep its upper bound when evaluating the other choices.
    lower = max((r["lower"] for r in rows if r["lower"] is not None), default=None)
    ceilings = sorted((r["upper"] for r in rows if r["upper"] is not None), reverse=True)
    upper = ceilings[0] if ceilings else None
    second = ceilings[1] if len(ceilings) > 1 else 0
    for row in rows:
        row["loss"] = None
        if row["lower"] is not None:
            rival = second if row["upper"] == upper else upper
            row["loss"] = [max(0, lower-row["upper"]), max(0, rival-row["lower"])]
    gap = upper-lower if lower is not None else None
    selected = set(names)
    return dict(focus=focus, omitted=[k for k in lookup if k not in selected],
                status="infeasible" if upper is None else "optimal" if gap == 0 else "budget",
                metric=spec["metric"], denominator=run["denominator"], budgets=spec["budgets"],
                nodes=sum(r["nodes"] for r in rows), node_limit=nodes,
                lower=lower, upper=upper, gap=gap, alternatives=rows,
                proven_best=[r["choice"] for r in rows if r["loss"] == [0, 0]])
