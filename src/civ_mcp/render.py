from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TypeVar


T = TypeVar("T")


def number(value: object) -> str:
    return "unknown" if value is None else str(value).removesuffix(".0")


def yes_no_unknown(value: bool | None) -> str:
    return "unknown" if value is None else "yes" if value else "no"


def append_rows(
    lines: list[str], rows: Iterable[T], formatter: Callable[[T], str]
) -> None:
    lines.extend(formatter(row) for row in rows)


def append_section(
    lines: list[str],
    heading: str,
    rows: Iterable[T],
    formatter: Callable[[T], str],
) -> None:
    lines.append(heading)
    append_rows(lines, rows, formatter)


@dataclass(frozen=True)
class Section:
    heading: str | None
    items: Iterable
    formatter: Callable = str
    when: bool = True


def section(
    heading: str | None,
    items: Iterable,
    formatter: Callable = str,
    *,
    when: bool = True,
) -> Section:
    return Section(heading, items, formatter, when)


def fragment(text: str, when: bool = True) -> str | None:
    return text if when else None


def fields(*parts: object, sep: str = "") -> str:
    values = []
    for part in parts:
        value = part() if callable(part) else part
        if value is not None:
            values.append(str(value))
    return sep.join(values)


def _emit(block):
    if block is None:
        return
    if callable(block):
        yield from _emit(block())
        return
    if isinstance(block, str):
        yield block
        return
    if isinstance(block, Section):
        if block.when:
            if block.heading is not None:
                yield block.heading
            for item in block.items:
                yield from _emit(block.formatter(item))
        return
    for child in block:
        yield from _emit(child)


def render_lines(*blocks: object) -> str:
    return "\n".join(_emit(blocks))


def list_report(
    items: Iterable,
    empty: str,
    heading: str,
    formatter: Callable = str,
    *,
    indexed: bool = False,
    before: object = (),
    after: object = (),
) -> str:
    if not items:
        return empty
    rows = enumerate(items, 1) if indexed else items
    return render_lines(heading, before, section(None, rows, formatter), after)


def match(*rules: tuple[bool, object], default: object = None):
    for condition, value in rules:
        if condition:
            return value() if callable(value) else value
    return default() if callable(default) else default


def research_turns(value: int | None, source: str | None = None) -> str:
    text = f"{value} turns" if value is not None and value >= 0 else "turns unknown"
    return text + (" (estimate)" if source == "remaining_cost_estimate" else "")


def boost_suffix(option: object) -> str:
    boosted = " BOOSTED" if option.boosted else ""
    description = f" [Boost: {option.boost_desc}]" if option.boost_desc else ""
    return boosted + description


def era_suffix(era: str | None) -> str:
    return f" [{era.replace('ERA_', '')}]" if era else ""


def research_option_row(option: object, *, civic: bool = False) -> str:
    option_type = option.civic_type if civic else option.tech_type
    progress = (
        f"{option.progress_pct}%" if option.progress_pct is not None else "progress unknown"
    ) if civic else f"{option.progress_pct}%"
    source = option.turns_source if civic else None
    turns = research_turns(option.turns, source)
    unlocks = "" if civic or not option.unlocks else f" -> {option.unlocks}"
    prerequisites = f" (needs: {option.prereqs})" if option.prereqs else ""
    return (
        f"  {option.name} ({option_type}){era_suffix(option.era)} — {progress}, {turns}"
        f"{boost_suffix(option)}{unlocks}{prerequisites}"
    )


def belief_row(belief: object) -> str:
    return f"  {belief.name} ({belief.belief_type}): {belief.description}"


def trade_suffix(item: object) -> str:
    yields = []
    if item.origin_yields is None:
        yields.append("origin yields unknown")
    elif item.origin_yields:
        yields.append(item.origin_yields)
    if item.dest_yields is None:
        yields.append("destination yields unknown")
    elif item.dest_yields:
        yields.append(f"-> dest: {item.dest_yields}")
    flags = []
    if item.is_city_state is None:
        flags.append("city-state status unknown")
    if item.has_quest is None:
        flags.append("quest unknown")
    elif item.has_quest:
        flags.append("[QUEST]")
    if item.has_trading_post is None:
        flags.append("trading post unknown")
    elif item.has_trading_post:
        flags.append("Trading Post")
    if item.pressure_out is None:
        flags.append("outgoing pressure unknown")
    elif item.pressure_out > 0 and item.religion_out:
        flags.append(f"{item.religion_out} -> {item.pressure_out}")
    if item.pressure_in is None:
        flags.append("incoming pressure unknown")
    elif item.pressure_in > 0 and item.religion_in:
        flags.append(f"{item.religion_in} <- {item.pressure_in}")
    suffix = " | " + " ".join(yields) if yields else ""
    return suffix + (" | " + " ".join(flags) if flags else "")
