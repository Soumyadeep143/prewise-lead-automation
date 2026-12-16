"""Lead status machine.

Transitions are enforced here, in code, not in a prompt. Anything not in
ALLOWED raises InvalidTransition, so a model can never move a lead into a state
the workflow does not permit.
"""

from __future__ import annotations

from .models import LeadStatus as S

ALLOWED: dict[S, frozenset[S]] = {
    S.NEW: frozenset({S.QUALIFYING, S.OPTED_OUT, S.HANDED_OVER}),
    S.QUALIFYING: frozenset({S.NEEDS_INFO, S.SCORED, S.OPTED_OUT, S.HANDED_OVER}),
    S.NEEDS_INFO: frozenset({S.QUALIFYING, S.SCORED, S.NURTURE, S.OPTED_OUT, S.HANDED_OVER}),
    S.SCORED: frozenset({S.NEEDS_INFO, S.BOOKING_SENT, S.FOLLOWUP_SENT, S.NURTURE, S.HANDED_OVER, S.CLOSED, S.OPTED_OUT}),
    S.BOOKING_SENT: frozenset({S.HANDED_OVER, S.CLOSED, S.OPTED_OUT}),
    S.FOLLOWUP_SENT: frozenset({S.SCORED, S.BOOKING_SENT, S.NURTURE, S.HANDED_OVER, S.CLOSED, S.OPTED_OUT}),
    S.NURTURE: frozenset({S.SCORED, S.CLOSED, S.OPTED_OUT}),
    S.HANDED_OVER: frozenset({S.CLOSED, S.OPTED_OUT}),
    S.CLOSED: frozenset({S.OPTED_OUT}),
    S.OPTED_OUT: frozenset(),
}

TERMINAL = frozenset({S.CLOSED, S.OPTED_OUT})


class InvalidTransition(RuntimeError):
    def __init__(self, current: S, target: S) -> None:
        super().__init__(f"illegal lead status transition {current.value} -> {target.value}")
        self.current = current
        self.target = target


def can_transition(current: S, target: S) -> bool:
    return target in ALLOWED[current]


def assert_transition(current: S, target: S) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
