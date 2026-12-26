"""Read-only spy state machine. Identity is scoped to one observed game branch."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field

from civ_mcp.lua.espionage import SPY_OPERATIONS
from civ_mcp.planning.search import integer, label, require
from civ_mcp.planning.turn import checked, spy_capacity
from civ_mcp.spy_evidence import corroborate_sources, mission_evidence, native_outcome


def _observation(row, units):
    """Normalize both native censuses. Never keep an old command ID off the map."""
    rank = row["rank"]
    if rank is not None or "owner" in row:
        integer(rank, 0 if "owner" in row else 1)
    common = dict(name=label(row["name"]), owner=row.get("owner", row["local_player_id"]), rank=rank)
    if "owner" in row:
        require("unit_id" not in row and "status" not in row, "Mixed captive and unit record")
        return dict(common, status="captured", unit_id=None, holder=row["holder"],
                    name_index=integer(row["name_index"]))
    phase, uid, mission = row["status"], row["unit_id"], row["current_mission"]
    require(phase in ("idle", "unknown", "escaping", "in_transit", "on_mission")
            and row["is_escaping"] is (phase == "escaping"), "Inconsistent spy status")
    if uid is None:
        require(phase == "in_transit" and mission == "TRAVEL", "Missing on-map spy ID")
        integer(row["return_turn"])
    else:
        unit = units[integer(uid)]
        require(all(unit[k] == row[k] for k in ("name", "x", "y"))
                and unit["moves_remaining"] == row["moves"], "Inconsistent spy unit")
        require((phase == "on_mission" and mission in SPY_OPERATIONS)
                or (phase != "on_mission" and mission == "none"), "Inconsistent spy assignment")
    if row.get("mission_end_turn") is not None:
        require(phase == "on_mission", "Unexpected mission deadline")
        integer(row["mission_end_turn"])
    x, y = row["x"], row["y"]
    if phase == "in_transit" and (x, y, row["city_owner"]) == (-9999, -9999, -1):
        x = y = None
    else:
        integer(x)
        integer(y)
    return dict(common, status=phase, unit_id=uid, x=x, y=y,
                **{k: row.get(k) for k in ("city_name", "city_owner", "xp", "needs_promotion",
                                          "current_mission", "mission_end_turn", "return_turn", "escape_routes")})


def _native(row):
    if row["status"] == "captured":
        return "name_index", row["owner"], row["name_index"]
    if row["unit_id"] is not None:
        return "unit_id", row["owner"], row["unit_id"]


def _person(row):
    return row["owner"], row["name"]


def _bridge(old, new, turn):
    # A full ID can change on arrival. A name alone cannot link two map units.
    if old["rank"] is None or old["rank"] != new["rank"]:
        return None
    if old["status"] == "in_transit":
        target = ("x", "y", "city_owner")
        if any(old[k] != new.get(k) for k in target):
            return None
        if new["status"] == "in_transit":
            return "travel_inferred" if new["return_turn"] == old["return_turn"] else None
        if old["x"] is not None and old["return_turn"] is not None and turn >= old["return_turn"]:
            return "arrival_inferred"
    elif new["status"] == "in_transit":
        return "departure_inferred"
    elif new["status"] == "captured" and old["status"] in ("on_mission", "escaping"):
        if old["city_owner"] == new["holder"]:
            return "capture_inferred"
    elif old["status"] == "captured" and new["unit_id"] is not None:
        return "return_inferred"


def _match_history(job, recent):
    # History belongs to the player, but carries no full unit ID. Never
    # link across namesakes, sites, deadlines, or two plausible records.
    due = job["due_turn"]
    if (not job["unique_actor"] or job.get("city_conflict") or due is None or job["first_inactive_turn"] is None
            or not job["first_seen_turn"] < due <= job["first_inactive_turn"]
            or job["last_active_turn"] >= due):
        return
    matches = [entry for entry in recent if type(entry.get("turn")) is int and entry["turn"] == due
               and all(entry.get(k) == job[k] for k in ("name", "mission", "city_name", "x", "y"))]
    if len(matches) == 1 and native_outcome(matches[0]) is not None:
        if "native_report" not in job or job["native_report"] == matches[0]:
            job["native_report"] = matches[0].copy()
            return
    if matches:
        job.pop("native_report", None)
        job["history_ambiguous"] = True


def _check_station(job, facts):
    """Owner and native city ID may change while the name and plot stay the same."""
    for key in ("city_owner", "city_id", "city_name"):
        if key in facts and job.setdefault(key, facts[key]) != facts[key]:
            job["city_conflict"] = True


def _apply_reports(assignment, notices, turn, recent=()):
    reports = mission_evidence(notices, name=assignment["name"], unit_id=assignment["unit_id"],
                               x=assignment["x"], y=assignment["y"], mission=assignment["mission"],
                               city_name=assignment["city_name"], start_turn=assignment["first_seen_turn"],
                               turn=turn)
    evidence = assignment["evidence"]
    for report in reports:
        if report not in evidence:
            evidence.append(report)
    if recent and not assignment.get("history_ambiguous"):
        _match_history(assignment, recent)
    facts_by_source = [e for e in evidence if e["identity"] == "verified"]
    if "native_report" in assignment:
        facts_by_source.append(native_outcome(assignment["native_report"]))
    assignment.pop("result_basis", None)
    assignment.pop("reward_basis", None)
    conflicts = ["city"] if assignment.get("city_conflict") else []
    for key in ("result", "reward", "detected", "fate"):
        facts = [e[key] for e in facts_by_source if e[key] is not None]
        if facts and any(value != facts[0] for value in facts):
            conflicts.append(key)
        assignment[key] = facts[0] if facts and key not in conflicts else None
    if assignment["result"] != "success":
        assignment["reward"] = None
    if assignment["result"] and "native_report" in assignment:
        assignment["result_basis"] = "native_history"
    assignment["conflicts"] = conflicts
    corroborate_sources(assignment)


@dataclass
class _Track:
    spy_id: str
    last: dict
    changes: list[dict] = field(default_factory=list)
    assignments: list[dict] = field(default_factory=list)
    orders: list[dict] = field(default_factory=list)
    last_seen_turn: int | None = None

    @property
    def phase(self):
        return self.changes[-1]["status"] if self.changes else None

    def advance(self, row, basis, turn, sequence, notices, recent, unique):
        """One transition per observation, including evidence-only and same-turn changes."""
        phase = row["status"] if row else "missing"
        assignment = self.assignments[-1] if self.assignments else None
        if assignment and assignment["last_active_turn"] is None:
            assignment["unique_actor"] &= unique
            same = ("interruption" not in assignment and phase == "on_mission" and assignment["unit_id"] == row["unit_id"]
                    and assignment["mission"] == row["current_mission"]
                    and (assignment["x"], assignment["y"]) == (row["x"], row["y"])
                    and (assignment["due_turn"] is None or turn < assignment["due_turn"]
                         or assignment["due_turn"] == row["mission_end_turn"]))
            if same or (phase == "idle" and basis == "unit_id" and assignment["mission"] == "GAIN_SOURCES"):
                _check_station(assignment, row)
            if not same:
                assignment["last_active_turn"] = assignment["last_seen_turn"]
                assignment["first_inactive_turn"] = turn
                assignment["next_status"] = phase
                if (assignment["mission"] == "GAIN_SOURCES" and phase == "idle"
                        and assignment["unique_actor"] and basis == "unit_id"
                        and all(self.last.get(k) == row.get(k) for k in
                                ("owner", "name", "unit_id", "x", "y", "city_owner", "city_name"))):
                    assignment["unique_completion"] = True
                    if "source_turns_remaining" in row:
                        assignment["source_turns_at_completion"] = row["source_turns_remaining"]
            else:
                assignment.update(last_seen_turn=turn, due_turn=row["mission_end_turn"])
        # A delayed notification may describe an earlier turn. A later mission
        # of the same kind, in the same city, can reuse the same full unit ID.
        if notices or recent:
            for prior in self.assignments:
                cutoff = prior["first_inactive_turn"]
                _apply_reports(prior, notices, cutoff if cutoff is not None else turn, recent)
        # A spy can die during an escape even if no earlier mission was observed.
        # Missing from a complete roster alone proves neither capture nor death.
        loss = []
        if not row and self.last["unit_id"] is not None:
            until = self.changes[-1]["turn"] if self.phase == "missing" else turn
            loss = mission_evidence(notices, name=self.last["name"], unit_id=self.last["unit_id"],
                                    x=self.last["x"], y=self.last["y"], city_name=self.last["city_name"],
                                    mission=None, start_turn=self.last_seen_turn, turn=until)
            if self.phase == "missing":
                old = self.changes[-1].get("loss_evidence", [])
                loss = old + [e for e in loss if e not in old]
            fates = {e["fate"] for e in loss if e["identity"] == "verified"}
            if fates == {"killed"}:
                phase, basis = "killed", "notification"
                if assignment and assignment["first_inactive_turn"] == until and assignment["fate"] == phase:
                    assignment["next_status"] = phase
        if phase == "on_mission" and (not assignment or assignment["last_active_turn"] is not None):
            assignment = dict(first_seen_turn=turn, last_seen_turn=turn, last_active_turn=None,
                              first_inactive_turn=None, mission=row["current_mission"],
                              due_turn=row["mission_end_turn"], evidence=[], unique_actor=unique,
                              **{k: row[k] for k in ("unit_id", "name", "x", "y", "city_name")})
            if assignment["mission"] == "GAIN_SOURCES" and "source_turns_remaining" in row:
                assignment["source_turns_at_start"] = row["source_turns_remaining"]
            _check_station(assignment, row)
            if self.orders:
                order = self.orders[-1]
                if (order["sequence"] > self.changes[-1]["sequence"] and order["unit_id"] == row["unit_id"]
                        and order["action"] == row["current_mission"] and order["target"] == [row["x"], row["y"]]
                        and order["due_turn"] == row["mission_end_turn"]):
                    assignment["order_sequence"] = order["sequence"]
                    _check_station(assignment, order)
                    if (assignment["mission"] == "COUNTERSPY" and order["observed_turn"] == turn
                            and self.promoted_on(turn)):
                        assignment["assigned_on_promotion_turn"] = True
            _apply_reports(assignment, [], turn)
            self.assignments.append(assignment)
        if row:
            self.last_seen_turn = turn
        if phase == self.phase and (not row or row == self.last):
            if loss:
                self.changes[-1]["loss_evidence"] = loss
            return
        if row:
            self.last = row
        state = row or dict(status=phase, unit_id=None, name=self.last["name"], owner=self.last["owner"])
        if loss:
            state["loss_evidence"] = loss
        self.changes.append(dict(state, turn=turn, sequence=sequence, previous=self.phase, identity_basis=basis))

    def promoted_on(self, turn):
        return any(o["action"].startswith("PROMOTION_SPY_") and o["unit_id"] == self.last["unit_id"]
                   and o["observed_turn"] == turn for o in self.orders)

    def describe(self, history):
        current = dict(self.changes[-1], spy_id=self.spy_id, last_seen_turn=self.last_seen_turn)
        if history:
            current.update(changes=self.changes, assignments=self.assignments, confirmed_orders=self.orders)
        elif self.assignments:
            current["latest_assignment"] = {k: v for k, v in self.assignments[-1].items() if k != "evidence"}
        return current


class SpyTimeline:
    """Reduce ready observations only. A reload, seat change or rollback starts a new branch."""

    def __init__(self):
        self.branch = 1
        self.identity = None
        self.tracks: list[_Track] = []
        self.capacity = {}
        self.sequence = None
        self.recent_missions = None
        self.pending_promotions = {}

    def reset(self):
        self.pending_promotions.clear()
        if self.identity is not None:
            self.branch += 1
            self.identity, self.tracks, self.capacity, self.sequence = None, [], {}, None
            self.recent_missions = None

    def replaced(self, identity):
        return self.identity is not None and (
            any(self.identity[k] != identity[k] for k in ("civilization", "player_id", "seed"))
            or self.identity["turn"] > identity["turn"])

    def record_order(self, order):
        # An accepted order is evidence of an instruction, not of survival,
        # arrival, promotion eligibility on a later turn, or mission success.
        for track in self.tracks:
            if track.phase in ("missing", "killed") or track.last["unit_id"] != order["unit_id"]:
                continue
            if not any(old["request_id"] == order["request_id"] for old in track.orders):
                track.orders.append(dict(order, observed_turn=self.identity["turn"]))
            return True

    def record_promotion(self, order, scope):
        # A returned spy may be promoted before the first roster of the turn.
        # Bind that receipt only to the next observation of the very same world.
        if self.identity == scope and self.record_order(order):
            return
        self.pending_promotions[order["request_id"]] = (order, scope)

    def promoted_this_turn(self):
        return {t.last["unit_id"] for t in self.tracks if t.phase == "idle" and t.promoted_on(self.identity["turn"])}

    def record_interruption(self, event, sequence):
        if (not isinstance(event, dict) or event.get("evidence") != "native_operation_deactivated_and_cleared"
                or any(type(event.get(k)) is not int for k in ("player_id", "unit_id", "turn"))
                or event["player_id"] != self.identity["player_id"] or event["turn"] != self.identity["turn"]):
            return
        for track in self.tracks:
            if track.phase != "on_mission" or track.last["unit_id"] != event["unit_id"]:
                continue
            job = track.assignments[-1]
            due = event.get("expected_end_turn")
            if (job["mission"] != event.get("mission") or job["last_seen_turn"] != event["turn"]
                    or (due is not None and (type(due) is not int or job["due_turn"] not in (None, due)))):
                return
            deadline = due if due is not None else job["due_turn"]
            job.setdefault("interruption", dict(turn=event["turn"], sequence=sequence, evidence=event["evidence"],
                           early=event["turn"] < deadline if deadline is not None else None,
                           deactivation_data1=event.get("deactivation_data1"), cause="unknown"))
            return

    def observe(self, frame, sequence):
        data = checked(frame)
        identity = frame["identity"]
        turn = identity["turn"]
        roster, cities, notices = data["spies"], data["cities"]["cities"], data["notifications"]
        require(isinstance(notices, list) and all(isinstance(n, dict) for n in notices), "Missing notifications")
        integer(sequence, 1)
        capacity = spy_capacity(data["overview"], roster, cities, data["units"])
        units = {u["unit_id"]: u for u in data["units"] if u["unit_type"] == "UNIT_SPY"}
        rows = [_observation(r, units) for r in deepcopy(roster)]
        section = frame["sections"]["spies"]
        recent = section.get("recent_missions")
        if recent is not None:
            require(isinstance(recent, list) and all(isinstance(m, dict) for m in recent), "Invalid mission reports")
        locations = {r["unit_id"]: r for r in rows if r["unit_id"] is not None}
        for source in section.get("source_turns", []):
            spy = locations[integer(source["unit_id"])]
            require("city_id" not in spy, "Duplicate city source observation")
            spy.update(city_id=integer(source["city_id"]), source_turns_remaining=integer(source["turns"]))
        ids = [_native(row) for row in rows if _native(row)]
        require(len(set(ids)) == len(ids), "Duplicate spy identity")
        if self.replaced(identity):
            self.reset()
        if self.sequence is not None:
            require(sequence >= self.sequence, "Out-of-order spy observation")
            if self.sequence == sequence:
                return
        self.identity, self.sequence = identity.copy(), sequence
        self.capacity = capacity
        self.recent_missions = recent

        previous = [t for t in self.tracks if t.phase != "killed"]
        direct = {_native(t.last): t for t in previous if _native(t.last)}
        old_counts = Counter(_person(t.last) for t in previous)
        counts = Counter(map(_person, rows))
        matched = set()
        for row in rows:
            key, person = _native(row), _person(row)
            track = direct.get(key)
            basis = "first_seen"
            if track and _person(track.last) == person:
                basis = key[0]
            else:
                track = None
                if key is None:
                    # Two indistinguishable travellers are an anonymous count.
                    # Keep the count stable without inferring who arrived.
                    track = next((t for t in previous if t.phase == "in_transit" and t.last == row
                                  and t.spy_id not in matched), None)
                    if track:
                        basis = "travel_observation"
                if not track and counts[person] == old_counts[person] == 1:
                    candidate = next(t for t in previous if _person(t.last) == person)
                    if candidate.phase != "missing" and (reason := _bridge(candidate.last, row, turn)):
                        track, basis = candidate, reason
            if not track:
                track = _Track(f"{self.branch}:{len(self.tracks) + 1}", row)
                self.tracks.append(track)
            unique = counts[person] == 1 and old_counts[person] <= 1
            track.advance(row, basis, turn, sequence, notices, recent, unique)
            matched.add(track.spy_id)
        for track in previous:
            if track.spy_id not in matched:
                person = _person(track.last)
                unique = old_counts[person] == 1 and not counts[person]
                track.advance(None, "absent_from_roster", turn, sequence, notices, recent, unique)
        for order, scope in self.pending_promotions.values():
            if scope == identity:
                self.record_order(order)
        self.pending_promotions.clear()

    def report(self, *, history=False):
        return deepcopy(dict(branch=self.branch, identity=self.identity, observed_at=self.sequence,
                             **({"recent_missions": self.recent_missions} if history and self.recent_missions is not None else {}),
                             capacity=self.capacity, spies=[t.describe(history) for t in self.tracks],
                             submitted=False, status="observed" if self.identity else "unobserved"))
