"""Compile explicit counterfactual scenarios. None of these adapters submit orders."""
from fractions import Fraction
from math import lcm

from .search import fields, integer, label, named, require


def vector(value, n):
    result = value if isinstance(value, list) else [value] * n
    require(len(result) == n, "Scenario count mismatch")
    return result


def positive_amount(x):
    require(type(x) in (float, int) and x >= 0, "Expected a nonnegative amount")
    return Fraction(str(x))


def race(spec):
    """Speed begins after 'ready' elapsed transitions; same-turn end effects add nothing."""
    fields(spec, ("kind", "progress", "target", "rate", "horizon", "worlds", "budgets", "projects"))
    worlds = named(spec["worlds"])
    n = len(worlds)
    horizon = integer(spec["horizon"], 1)
    start, goal = map(positive_amount, (spec["progress"], spec["target"]))
    require(goal > start, "Target already reached; check native outcome")
    rates = list(map(positive_amount, vector(spec["rate"], n)))
    base = [r*horizon for r in rates]
    groups = []
    scale = lcm(start.denominator, goal.denominator, *(r.denominator for r in rates))
    for project in named(spec["projects"]):
        fields(project, ("name", "options"), ("stage",))
        stage = integer(project.get("stage", 0))
        opts = [dict(name="hold", gain=[0]*n)]
        for option in named(project["options"]):
            fields(option, ("name", "ready", "boost"), ("cost",))
            gains = []
            for ready, boost in zip(vector(option["ready"], n), vector(option["boost"], n), strict=True):
                gain = max(0, horizon-integer(ready, stage)) * positive_amount(boost)
                scale = lcm(scale, gain.denominator)
                gains.append(gain)
            opts.append(dict(name=option["name"], gain=gains, cost=option.get("cost", {})))
        groups.append(dict(name=project["name"], stage=stage, options=opts))
    groups.insert(0, dict(name="base", options=[dict(name="coast", gain=base)]))
    for group in groups:
        for option in group["options"]:
            option["gain"] = [int(v*scale) for v in option["gain"]]
    return (dict(metric="coverage", target=int((goal-start)*scale), worlds=worlds,
                 budgets=spec["budgets"], groups=groups),
            dict(scope="constant base speed plus persistent increments by deadline",
                 horizon=horizon, units_per_distance=scale, progress=spec["progress"], target=spec["target"]))


def congress(spec):
    """Each option is one direction/target pair. Thresholds are hypotheses, not votes observed."""
    fields(spec, ("kind", "worlds", "favor", "issues", "metric"), ("target", "reserve"))
    n = len(named(spec["worlds"]))
    available = integer(spec["favor"]) - integer(spec.get("reserve", 0))
    require(available >= 0, "Favor reserve exceeds balance")
    groups = []
    for issue in named(spec["issues"]):
        fields(issue, ("name", "prices", "alternatives"), ("stage",))
        prices = issue["prices"]
        require(isinstance(prices, list) and prices and prices == sorted(prices), "Invalid cumulative prices")
        options = []
        for alt in named(issue["alternatives"]):
            fields(alt, ("name", "threshold", "points"))
            needs = [integer(x, 1) for x in vector(alt["threshold"], n)]
            points = [integer(x) for x in vector(alt["points"], n)]
            for votes, cost in enumerate(prices, 1):
                options.append(dict(name=f"{label(alt['name'])} × {votes}", cost={"favor": integer(cost)},
                                    gain=[p if votes >= t else 0 for p, t in zip(points, needs, strict=True)]))
        groups.append(dict(name=issue["name"], stage=issue.get("stage", 0), options=options))
    model = dict(worlds=spec["worlds"], budgets={"favor": available}, groups=groups, metric=spec["metric"])
    if "target" in spec:
        model["target"] = spec["target"]
    return model, dict(scope="fixed agenda and hypothesized thresholds; no native eligibility or refund assumption",
                       reserve=spec.get("reserve", 0), favor=spec["favor"])
