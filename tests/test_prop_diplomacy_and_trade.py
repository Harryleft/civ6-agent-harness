"""Property-based tests for diplomacy sessions, incoming world scope, and native choice decoding.

Bug families covered:
- _single_status exact uniqueness across overlapping prefixes and duplicate lines (diplomacy.py, formal proof)
- Incoming trade world identity validation and sticky scope_invalid latch (2026-10-19-incoming-p2-boundaries, 57fdaedb)
- Native diplomacy choice UTF-8 hex decoding, legacy key-only handling, and duplicate/malformed rejection (004f4e12, 065b10db)
- DiplomacyProgress.invalidate_scope preserves pending lock vs idle nonce rotation (diplomacy.py)
"""
from __future__ import annotations

import asyncio

from hypothesis import given, settings, strategies as st

from civ_api import diplomacy


CIVS = st.sampled_from(["CIVILIZATION_SUMERIA", "CIVILIZATION_ROME", "CIVILIZATION_CHINA", "CIVILIZATION_CANADA"])
SEEDS = st.integers(min_value=-1_000_000, max_value=1_000_000)
PLAYERS = st.integers(min_value=0, max_value=63)


@given(
    rows=st.lists(
        st.one_of(
            st.just("INCOMING_RECEIPT|ZERO"),
            st.just("INCOMING_RECEIPT|SENT"),
            st.just("INCOMING_RECEIPT|UNKNOWN"),
            st.just("DIPLO_RESPONSE|REQUESTED"),
            st.just("DIPLO_RESPONSE|NOT_SUBMITTED|STATEMENT_CHANGED"),
            st.just("INCOMING_WORLD|0|CIVILIZATION_SUMERIA|42"),
            st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789|_", min_size=0, max_size=24),
        ),
        min_size=0,
        max_size=10,
    ),
    prefixes=st.lists(
        st.sampled_from(["INCOMING_RECEIPT|", "INCOMING_", "DIPLO_RESPONSE|", "TRADE|"]),
        min_size=1,
        max_size=3,
        unique=True,
    ),
)
@settings(max_examples=150, deadline=None)
def test_single_status_exact_uniqueness_over_arbitrary_rows_and_prefixes(rows, prefixes):
    """_single_status counts matching lines (not prefix hits); returns the line iff exactly one line matches."""
    prefix_tuple = tuple(prefixes)
    matched = [r for r in rows if r.startswith(prefix_tuple)]
    expected = matched[0] if len(matched) == 1 else None
    assert diplomacy._single_status(rows, *prefix_tuple) == expected


class _StubIncoming:
    def __init__(self, scope: str):
        self.scope = scope


class _StubGameState:
    def __init__(self, allow: bool):
        self.allow = allow
        self.seen: list[str] = []

    def allows_incoming_trade_world(self, world: str) -> bool:
        self.seen.append(world)
        return self.allow


@given(
    owner=PLAYERS,
    civ=CIVS,
    seed=SEEDS,
    initial_invalid=st.booleans(),
    gs_allows=st.booleans(),
    worlds=st.lists(
        st.one_of(
            st.tuples(PLAYERS, CIVS, SEEDS).map(lambda t: f"INCOMING_WORLD|{t[0]}|{t[1]}|{t[2]}"),
            st.just("INCOMING_WORLD|64|CIVILIZATION_SUMERIA|1"),
            st.just("INCOMING_WORLD|-1|CIVILIZATION_SUMERIA|1"),
            st.just("INCOMING_WORLD|0|BAD_CIV|1"),
            st.just("INCOMING_WORLD|incomplete"),
            st.just("NOISE|ignored"),
        ),
        min_size=0,
        max_size=6,
    ),
)
@settings(max_examples=150, deadline=None)
def test_incoming_world_allowed_latches_foreign_identity_and_requires_unique_match(
    owner, civ, seed, initial_invalid, gs_allows, worlds
):
    """Any complete foreign INCOMING_WORLD latches scope_invalid; confirmation requires exactly one matching allowed world."""
    progress = diplomacy.DiplomacyProgress()
    expected_scope = f"{owner}|{civ}|{seed}"
    progress.incoming = _StubIncoming(expected_scope)
    progress.scope_invalid = initial_invalid
    gs = _StubGameState(gs_allows)

    allowed = progress._incoming_world_allowed(gs, worlds)

    raw_worlds = [w.split("|", 1)[1] for w in worlds if w.startswith("INCOMING_WORLD|")]
    assert gs.seen == raw_worlds

    def parse_world(s: str):
        parts = s.split("|")
        if len(parts) != 3:
            return None
        try:
            p = int(parts[0])
            sd = int(parts[2])
        except ValueError:
            return None
        if not (0 <= p <= 63) or not parts[1].startswith("CIVILIZATION_"):
            return None
        return (p, parts[1], sd)

    parsed = [parse_world(w) for w in raw_worlds]
    foreign = any(w is not None and w != (owner, civ, seed) for w in parsed)
    expected_invalid = initial_invalid or foreign
    assert progress.scope_invalid is expected_invalid
    assert allowed is (not expected_invalid and parsed == [(owner, civ, seed)] and gs_allows)


@given(
    entries=st.lists(
        st.tuples(
            st.from_regex(r"CHOICE_[A-Z0-9_]{1,12}", fullmatch=True),
            st.text(min_size=0, max_size=24),
            st.text(min_size=0, max_size=16),
            st.text(min_size=0, max_size=16),
            st.booleans(),  # legacy 1-field format vs 4-field hex format
        ),
        min_size=0,
        max_size=6,
    ),
    seq=st.integers(min_value=-1, max_value=1000),
    duplicate_header=st.booleans(),
)
@settings(max_examples=100, deadline=None)
def test_diplomacy_choices_utf8_hex_decoding_and_duplicate_rejection(entries, seq, duplicate_header):
    """Diplomacy choices decode arbitrary UTF-8 hex cleanly, preserve legacy blank meanings, and reject duplicate keys/headers."""
    progress = diplomacy.DiplomacyProgress()
    rows = [f"DIPLO_CHOICES|KNOWN|{seq}"]
    if duplicate_header:
        rows.append(f"DIPLO_CHOICES|KNOWN|{seq}")
    for key, text, action, tooltip, legacy in entries:
        if legacy:
            rows.append(f"DIPLO_CHOICE|{key}")
        else:
            rows.append(
                f"DIPLO_CHOICE|{key}|{text.encode('utf-8').hex()}|{action.encode('utf-8').hex()}|{tooltip.encode('utf-8').hex()}"
            )

    class _Conn:
        async def execute_in_named_state(self, context, code):
            if "DIPLO_OBSERVER|READY" in code:
                return ["DIPLO_OBSERVER|READY", "DIPLO_SCOPE|0|CIVILIZATION_SUMERIA|42"]
            return rows

    choices, parsed_seq = asyncio.run(progress.choices(_Conn(), 1, 2))
    keys = [e[0] for e in entries]
    has_dup_key = len(keys) != len(set(keys))

    # The native observer increments before storing the first statement.
    if seq <= 0 or duplicate_header or has_dup_key:
        assert choices is None and parsed_seq is None
    else:
        assert parsed_seq == seq
        assert len(choices) == len(entries)
        for choice, (key, text, tooltip, action, legacy) in zip(choices, entries):
            assert choice.key == key
            if legacy:
                assert choice.text == ""
                assert choice.tooltip is None
                assert choice.diplomatic_action_type is None
            else:
                assert choice.text == text
                assert choice.tooltip == (tooltip or None)
                assert choice.diplomatic_action_type == (action or None)


@given(has_pending=st.booleans())
@settings(max_examples=20, deadline=None)
def test_invalidate_scope_latches_when_pending_and_rotates_nonce_when_idle(has_pending):
    """Invalidating scope while pending latches scope_invalid without rotating nonce; idle invalidation rotates nonce."""
    progress = diplomacy.DiplomacyProgress()
    progress.observer_ready = True
    progress.observer_scope = "0|CIVILIZATION_SUMERIA|42"
    old_nonce = progress.nonce
    if has_pending:
        progress.incoming = _StubIncoming("0|CIVILIZATION_SUMERIA|42")

    progress.invalidate_scope()

    if has_pending:
        assert progress.scope_invalid is True
        assert progress.nonce == old_nonce
    else:
        assert progress.scope_invalid is False
        assert progress.nonce != old_nonce
        assert progress.observer_ready is False
        assert progress.observer_scope is None
