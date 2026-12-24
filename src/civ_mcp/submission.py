from __future__ import annotations
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal


@dataclass
class SubmissionTracker:
    journal_id: int | None
    on_enter: Callable[[int], None] | None = None
    on_skip: Callable[[int, list[int], list[dict]], None] | None = None
    state: Literal["not_entered", "entered"] = field(default="not_entered", init=False)
    audited: bool = field(default=False, init=False)
    observation_failed: bool = field(default=False, init=False)
    external: bool = field(default=False, init=False)
    completed: set[int] = field(default_factory=set, init=False)
    continued: set[int] = field(default_factory=set, init=False)

    def enter(self, *, external: bool = False) -> int | None:
        if self.state == "not_entered":
            if self.on_enter is not None and self.journal_id is not None:
                self.on_enter(self.journal_id)
            self.state = "entered"
        self.external |= external
        return self.journal_id


_current: ContextVar[SubmissionTracker | None] = ContextVar("submission_tracker", default=None)


@contextmanager
def track_submission(tracker: SubmissionTracker) -> Iterator[None]:
    token = _current.set(tracker)
    try: yield
    finally: _current.reset(token)


@contextmanager
def audited_observation() -> Iterator[None]:
    tracker = _current.get()
    if tracker is None: yield; return
    before, tracker.audited = tracker.audited, True
    try:
        yield
    except BaseException:
        # Retain evidence for cancellation during a read, without exempting
        # a later opaque send if the caller catches this exception.
        tracker.observation_failed = True
        raise
    finally:
        tracker.audited = before


def begin_preparation() -> None:
    if (t := _current.get()) is not None: t.audited = True

def current_journal_id() -> int | None:
    return t.journal_id if (t := _current.get()) is not None else None

def enter_submission(*, external: bool = False) -> int | None:
    return t.enter(external=external) if (t := _current.get()) is not None else None

def enter_untracked_send() -> None:
    if (t := _current.get()) is not None and t.journal_id is not None and not t.audited: t.enter()

def continue_submission(journal_id: int | None) -> None:
    if (t := _current.get()) is None: return
    if journal_id is None or t.journal_id == journal_id: t.enter()
    else: t.continued.add(journal_id)

def observe_submission(journal_id: int | None) -> None:
    if (t := _current.get()) is not None and journal_id is not None and t.journal_id != journal_id:
        t.continued.add(journal_id)

def checkpoint_skips(units: list[int], completed: list[dict]) -> None:
    t = _current.get()
    if t is not None and t.journal_id is not None and t.on_skip is not None:
        t.on_skip(t.journal_id, units, completed)


def complete_submission(journal_id: int | None) -> None:
    if (t := _current.get()) is not None and journal_id is not None: t.completed.add(journal_id)
