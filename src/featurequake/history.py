"""Random histories of what happens to a feature platform.

Time is counted in whole minutes. Every event writes a unique value, so any value that
comes back can be traced to exactly one event.
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass

FAULTS = ("late", "redelivery", "crash")


@dataclass(frozen=True)
class Event:
    now: int  # when the platform receives it
    entity: str
    value: int
    happened: int  # when it happened in the real world

    def __str__(self) -> str:
        late = self.now - self.happened
        note = f", {late} min late" if late > 1 else ""
        return f"event #{self.value} for {self.entity} (happened at {self.happened}{note})"


@dataclass(frozen=True)
class Publish:
    now: int
    crash: bool = False

    def __str__(self) -> str:
        if self.crash:
            return "publish to the online store, crashes halfway"
        return "publish to the online store"


@dataclass(frozen=True)
class Read:
    now: int
    entity: str

    def __str__(self) -> str:
        return f"the live model reads {self.entity}"


Action = Event | Publish | Read


def generate(seed: int, length: int = 30, faults: Iterable[str] = FAULTS) -> list[Action]:
    faults = set(faults)
    if unknown := faults - set(FAULTS):
        raise ValueError(f"unknown fault: {', '.join(sorted(unknown))}")
    rng = random.Random(seed)
    now, value = 60, 0
    history: list[Action] = []
    events: list[Event] = []
    entities = ("ann", "bob")
    for _ in range(length):
        now += rng.randint(1, 5)
        roll = rng.random()
        if roll < 0.45:
            if "redelivery" in faults and events and rng.random() < 0.15:
                old = rng.choice(events)
                history.append(Event(now, old.entity, old.value, old.happened))
                continue
            value += 1
            late = rng.randint(5, 40) if "late" in faults and rng.random() < 0.35 else 0
            event = Event(now, rng.choice(entities), value, now - late)
            events.append(event)
            history.append(event)
        elif roll < 0.7:
            history.append(Publish(now, "crash" in faults and rng.random() < 0.3))
        else:
            history.append(Read(now, rng.choice(entities)))
    # Finish calmly, so that a platform that only lags has a chance to catch up.
    history.append(Publish(now + 1))
    history += [Read(now + 2, e) for e in entities]
    return history
