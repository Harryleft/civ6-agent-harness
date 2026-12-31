from math import ceil, isfinite


def amount(value):
    return type(value) in (float, int) and isfinite(value) and value >= 0


def crossing(left, rate, slope):
    if left <= 0:
        return 0
    if not rate:
        return None
    for elapsed in range(1, 6):
        left -= rate + slope * (elapsed-1)
        if left <= 0:
            return elapsed
    return 5 + ceil(left / (rate + 5 * slope))


def forecast(turn, players, ours, tracks):
    next_tracks = dict(tracks)
    clocks = []
    for row in players:
        name = row["name"]
        now, target, speed = [row.get(k) for k in ("science_vp", "science_vp_needed", "science_rate")]
        if not all(map(amount, (target, now))) or not target:
            continue
        old = [x for x in tracks.get(name, []) if 0 < turn - x[0] <= 5 and x[1] <= now and x[3] == target]
        native = amount(speed)
        if not native:
            speed = (now - old[-1][1]) / (turn - old[-1][0]) if old else None
        next_tracks[name] = old + [[turn, now, speed, target, native]]
        trend = 0
        previous = next((x for x in old if x[4] and x[2] > 0), None)
        if previous and native and speed:
            trend = min(1, max(0, (speed - previous[2]) / (turn - previous[0])))
        left = target - now
        clocks.append(dict(name=name, ours=name == ours, progress=now, target=target,
                           speed=speed, native=native, trend=trend,
                           fixed=crossing(left, speed, 0), eta=crossing(left, speed, trend),
                           fast=crossing(left, speed, 1), slow=crossing(left, speed, 0) if not speed
                           else crossing(left, max(0, speed-1), 0)))
    rivals = [r for r in clocks if not r["ours"] and r["eta"] is not None]
    first = min(rivals, key=lambda r: (r["eta"], r["name"]), default=None)
    return dict(clocks=clocks, rival=first["name"] if first else None, deadline=first["eta"] if first else None,
                stress=min((r["fast"] for r in rivals), default=None),
                unclocked=[r["name"] for r in clocks if not r["ours"] and r["eta"] is None]), next_tracks
