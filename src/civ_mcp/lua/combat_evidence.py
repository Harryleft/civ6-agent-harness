from __future__ import annotations

from dataclasses import dataclass
import re

from civ_mcp.lua._witness import finite_num, fmt_num
from civ_mcp.lua.vampire import valid_vampire_state
from civ_mcp.lua.air_damage import air_damage_fields
from civ_mcp.lua.siege import parse_city_attack
from civ_mcp.lua.prize_ships import observed_prize
from civ_mcp.lua.slinger import slinger_kill
from civ_mcp.lua.carrier import carrier_loss


@dataclass(frozen=True)
class CombatEvidence:
    entity: tuple[str, int]
    owner: int
    identity: tuple[str, int]
    turn: int
    target: tuple[int, int]
    city_token: str | None
    siege_token: str | None

    def confirm(self, rows: list[str], receipt: str) -> str | None:
        pre_hp = _extract_pre_hp(receipt)
        metadata_before = {}
        for name in ("target_owner", "target_id", "attacks_before", "civilian_entry",
                     "origin_x", "origin_y"):
            match = re.search(rf"\|{name}:(\d+)", receipt)
            if match:
                metadata_before[name] = int(match[1])
        if receipt.startswith("UNIT_CITY_ATTACK_REQUESTED|") or any(
                row.startswith(("UNIT_CITY_ATTACK_OBSERVED|", "UNIT_CITY_ATTACK_CONFIRMED|"))
                for row in rows):
            return parse_city_attack(rows, self.entity[1], self.siege_token) if self.siege_token else None
        target_line = None
        eagle_at_target = False
        builders = []
        for line in rows:
            if not line.startswith("UNIT|"):
                continue
            fields = line.split("|")
            metadata = dict(field.split(":", 1) for field in fields[3:] if ":" in field)
            if metadata.get("owner") == str(self.owner):
                uid = metadata.get("id", "")
                if uid.isdecimal():
                    if fields[1] == "UNIT_AZTEC_EAGLE_WARRIOR" and self.entity[1] in (int(uid), int(uid) % 65536):
                        eagle_at_target = True
                    elif fields[1] == "UNIT_BUILDER":
                        builders.append(uid)
                continue
            if metadata_before.get("target_owner") is not None:
                if metadata.get("owner") != str(metadata_before["target_owner"]) or metadata.get("id") != str(metadata_before["target_id"]):
                    continue
            target_line = line
            break
        post_hp = _extract_post_hp([target_line], attacker_owner=self.owner) if target_line else None
        attacker = next((line for line in rows if line.startswith("ATTACKER|")), "")
        metadata = dict(field.split(":", 1) for field in attacker.split("|")[1:] if ":" in field)
        attacks_before = metadata_before.get("attacks_before")
        remaining = metadata.get("attacks", "")
        consumed = (attacks_before is not None and remaining.isdecimal()
                    and int(remaining) < attacks_before and metadata.get("busy") == "false")
        damaged = pre_hp is not None and post_hp is not None and 0 <= post_hp < pre_hp
        core_status = next((line.split("|", 1)[1] for line in rows if line.startswith("CORE_BUSY|")), metadata.get("busy", "unknown"))
        core_rows = [line for line in rows if line.startswith("CORE_BUSY|")]
        city_started = core_rows == ["CORE_BUSY|false"] and self._city_attack_witness(rows, metadata_before)
        civilian_entry = False
        moves_match = re.search(r"\|moves_before:([^|]+)", receipt)
        # Native road movement can leave fractional MP; IDs and counters remain integers.
        moves_before = finite_num(moves_match[1], minimum=0) if moves_match else None
        if (self.entity[0] == "unit" and receipt.startswith("MELEE_ATTACK|")
                and metadata_before.get("civilian_entry") == 1 and moves_before is not None
                and metadata.get("busy") == "false"
                and core_rows == ["CORE_BUSY|false"]):
            try:
                origin = (metadata_before["origin_x"], metadata_before["origin_y"])
                position = (int(metadata["x"]), int(metadata["y"]))
                civilian_entry = (origin != self.target
                                  and position == self.target
                                  and 0 <= float(metadata["moves"]) < moves_before)
            except (KeyError, ValueError):
                pass
        if civilian_entry:
            return receipt + "|CIVILIAN_TILE_ENTERED|Target fate unknown; no kill or capture reward measured."
        kill = None
        if (self.entity[0] == "unit" and self.siege_token and core_rows == ["CORE_BUSY|false"]
                and not target_line and (not receipt or (receipt.startswith("RANGE_ATTACK|") and consumed))):
            victim = (metadata_before.get("target_owner"), metadata_before.get("target_id")) if receipt else None
            kill = slinger_kill(rows, self.siege_token, self.owner, self.entity[1], self.target, victim)
        loss = None
        if (self.entity[0] == "unit" and self.siege_token and core_rows == ["CORE_BUSY|false"]
                and [line for line in rows if line.startswith("ATTACKER|")] == ["ATTACKER|gone"]
                and (not receipt or receipt.startswith("MELEE_ATTACK|"))):
            victim = (metadata_before.get("target_owner"), metadata_before.get("target_id")) if receipt else None
            loss = carrier_loss(rows, self.siege_token, self.owner, self.entity[1], self.target, victim)
        if (damaged or consumed or city_started or kill or loss) and core_status == "false":
            damage = ""
            if pre_hp is not None and post_hp is not None and 0 <= post_hp <= pre_hp:
                damage = f"|damage dealt:{pre_hp-post_hp}"
            health = ""
            if loss:
                receipt = receipt or "MELEE_ATTACK|UNIT_AIRCRAFT_CARRIER"
                health = "|" + loss
            elif self.entity[0] == "unit":
                before = re.search(r"\|(?:your|aircraft) HP:(\d+)(?:\|| CS:)", receipt)
                hp = metadata.get("hp", "")
                health = "|attacker_hp:unknown"
                if before and hp.isdecimal() and metadata.get("busy") == "false":
                    health = f"|attacker_hp:{before[1]}->{hp}"
                # Movement and additional attacks are independent observations.
                idle = metadata.get("busy") == "false"
                health += (f"|moves_remaining:{_points(metadata.get('moves')) if idle else 'unknown'}"
                           f"|movement_moves_remaining:{_points(metadata.get('movement_moves')) if idle else 'unknown'}"
                           f"|attacks_remaining:{remaining if idle and remaining.isdecimal() else 'unknown'}")
                if "vampire" in metadata:
                    state = "vampire:" + metadata["vampire"]
                    health += "|" + (state if valid_vampire_state(state, self.entity[1]) else "vampire:unknown")
            if kill:
                return (receipt or "RANGE_ATTACK|UNIT_SLINGER") + health + "|" + kill
            interception = ""
            if self.entity[0] == "unit" and receipt.startswith("AIR_ATTACK|"):
                events = [line for line in rows if line.startswith("AIR_INTERCEPTOR|")]
                matched = self.siege_token and events == [f"AIR_INTERCEPTOR|{self.siege_token}"]
                interception = "|interceptor:observed" if matched else "|interceptor:unknown"
                interception += air_damage_fields(rows, self.siege_token, int(before[1]) if before else None,
                                                  int(hp) if hp.isdecimal() and idle else None)
            observed = _format_attack_followup([target_line] if target_line else [], attacker_owner=self.owner)
            if not target_line and consumed and self.entity[0] == "unit" and receipt.startswith("RANGE_ATTACK|"):
                observed = observed_prize(rows, self.siege_token, self.owner, self.entity[1], self.target,
                                          metadata_before, receipt) or observed
            # An escorted Builder could also have changed hands. A sighting is
            # neither proof of conversion nor evidence that the attack resolved.
            if (consumed and receipt.startswith("MELEE_ATTACK|") and not target_line
                    and not metadata_before.get("civilian_entry") and eagle_at_target and len(builders) == 1):
                observed += f". Your UNIT_BUILDER #{builders[0]} at target (conversion unconfirmed)"
            return receipt + damage + health + interception + "\n  Post-combat: " + observed
        return None

    def _city_attack_witness(self, rows: list[str], metadata_before: dict[str, int]) -> bool:
        token = self.city_token
        if self.entity[0] != "city" or not token:
            return False
        records = [line.split("|") for line in rows if line.startswith("CITY_ATTACK_WITNESS|")]
        sources = [line.split("|") for line in rows if line.startswith("CITY_ATTACK_SOURCE|")]
        if len(records) != 1 or len(records[0]) != 17 or len(sources) != 1 or len(sources[0]) != 5:
            return False
        row, source = records[0], sources[0]
        try:
            if not all(re.fullmatch(r"\d+", row[index]) for index in (2, 3, 4, 5, 8, 11, 12)):
                return False
            if (row[1] != token or int(row[2]) != self.owner or int(row[3]) != self.entity[1]
                    or int(row[4]) != self.owner or row[2:6] != source[1:5]
                    or (row[6].removeprefix("CIVILIZATION_").lower(), int(row[7])) != self.identity
                    or int(row[8]) != self.turn or tuple(map(int, row[9:11])) != self.target
                    or int(row[11]) == self.owner
                    or row[13:15] != ["started:true", "command_matches:true"]
                    or not row[15].startswith("rawCommand:") or not row[16].startswith("rawData:")):
                return False
            for key, index in (("target_owner", 11), ("target_id", 12)):
                if key in metadata_before and int(row[index]) != metadata_before[key]:
                    return False
            return True
        except ValueError:
            return False


def _points(raw: str | None) -> str:
    value = finite_num(raw or "", minimum=0)
    return fmt_num(value) if value is not None else "unknown"


def _format_attack_followup(lines: list[str], attacker_owner: int = 0) -> str:
    parts = []
    for line in lines:
        if line.startswith("UNIT|"):
            fields = line.split("|")
            if len(fields) >= 4:
                owner_str = fields[3]
                try:
                    owner_id = int(owner_str.split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                label = "(yours) " if owner_id == attacker_owner else ""
                moved = re.search(r"\|now_at:(\d+,\d+)$", line)
                position = f" now at ({moved[1]})" if moved else ""
                parts.append(f"{label}{fields[1]} {fields[2]}{position}")
            elif len(fields) >= 3:
                parts.append(f"{fields[1]} {fields[2]}")
    city_def = _extract_city_defense(lines)
    if city_def:
        wall_hp, wall_max, gar_hp, gar_max = city_def
        if wall_max > 0:
            parts.append(f"Walls {wall_hp}/{wall_max}")
        if gar_max > 0:
            parts.append(f"City garrison {gar_hp}/{gar_max}")
    if not parts:
        return "Target state unknown (not visible at the original tile; elimination unconfirmed)"
    return ", ".join(parts)


def _extract_pre_hp(result: str) -> int | None:
    m = re.search(r"pre_hp:(\d+)/", result)
    if m:
        return int(m.group(1))
    m = re.search(r"enemy HP:(\d+) ->", result)
    if m:
        return int(m.group(1))
    return None


def _extract_post_hp(followup_lines: list[str], attacker_owner: int = 0) -> int | None:
    for line in followup_lines:
        if line.startswith("UNIT|"):
            parts = line.split("|")
            if len(parts) >= 4:
                try:
                    owner_id = int(parts[3].split(":")[1])
                except (IndexError, ValueError):
                    owner_id = -1
                if owner_id == attacker_owner:
                    continue
            if len(parts) >= 3:
                hp_part = parts[2].split("/")[0]
                try:
                    return int(hp_part)
                except ValueError:
                    pass
    return None


def _extract_city_defense(
    followup_lines: list[str],
) -> tuple[int, int, int, int] | None:
    for line in followup_lines:
        if line.startswith("CITY_DEF|"):
            wall_hp = wall_max = gar_hp = gar_max = 0
            for part in line.split("|")[1:]:
                if part.startswith("wall:"):
                    hp, mx = part[5:].split("/")
                    wall_hp, wall_max = int(hp), int(mx)
                elif part.startswith("garrison:"):
                    hp, mx = part[9:].split("/")
                    gar_hp, gar_max = int(hp), int(mx)
            return (wall_hp, wall_max, gar_hp, gar_max)
    return None
