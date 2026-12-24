"""Closed, read-only demo contracts. No handler accepts configuration or records."""

from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from career_os.automation import Policy


@dataclass(frozen=True)
class Handler:
    policy: Policy
    run: Callable[[Callable[[float], None]], None]


def health_check(checkpoint: Callable[[float], None]) -> None:
    # A successful checkpoint verifies the live owner, attempt and v2 DB access.
    checkpoint(0)


def demo_wait(checkpoint: Callable[[float], None]) -> None:
    checkpoint(18)


def demo_failure(checkpoint: Callable[[float], None]) -> None:
    checkpoint(0)
    raise RuntimeError("Demonstration failure")


LOCAL = Policy(consent=False, replay_safe=True)
HANDLERS = MappingProxyType({
    "health_check": Handler(LOCAL, health_check),
    "demo_wait": Handler(LOCAL, demo_wait),
    "demo_failure": Handler(LOCAL, demo_failure),
    "demo_consent": Handler(Policy(consent=True, replay_safe=True), health_check),
})
