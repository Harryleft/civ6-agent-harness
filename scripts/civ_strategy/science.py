from scripts.civ_learn.production import CAMPUS
from .strategy import assess, milestones, next_project, observe


def policy(frame, version, previous):
    obs = observe(frame)
    target = next_project(obs)
    values = {CAMPUS: 4, "PROJECT_TRAIN_ASTRONAUTS": 2, "PROJECT_ENHANCE_DISTRICT_INDUSTRIAL_ZONE": 1,
              "PROJECT_ORBITAL_LASER": 30, "PROJECT_TERRESTRIAL_LASER": 25}
    tech = target.get("tech_prereq") if target else None
    for name in ("tech", "civic"):
        for candidate in obs["research"]["available_" + name + "s"]:
            item = candidate[name + "_type"]
            eta = candidate.get("turns")
            if type(eta) is int and eta > 0:
                values[item] = 200 if item in (tech, "CIVIC_SPACE_RACE") else max(1, 50 - eta)
    intent = None
    horizon = 10
    if target:
        item = target["project_type"]
        values[item] = 40
    if version != "S0":
        intent = dict(route="science", fallback="disruption", milestone=target["name"] if target else "加速飞行",
                      reason="推进下一航天里程碑", reconsider="对手提速、项目延期或开战时重评")
        if target:
            intent["item"] = item
            quotes = milestones(obs, item)
            if quotes:
                horizon = max(horizon, quotes[0][0])
        state = assess(version, obs, previous, intent)
        if "arrival" in state:
            eta = state["arrival"] - obs["turn"]
            if eta <= 10:
                intent.update(phase="intervene", reason="预计十回合内对手抵达，优先核查能及时生效的干预")
                values["PROJECT_TRAIN_ASTRONAUTS"] = 6
            if "late" in state["events"]:
                intent.update(phase="critical", reason="按报价连下一项都来不及，核查可立刻生效的手段并保留追赶路线")
    return intent, dict(horizon=horizon, values=values)
