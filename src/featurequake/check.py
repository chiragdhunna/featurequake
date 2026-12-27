"""Run a history against a platform and look for answers that can never be right."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from featurequake.history import Action, Event, Publish, Read


class Platform(Protocol):
    """What featurequake needs from the system under test."""

    def ingest(self, event: Event) -> None:
        """Store one raw event."""

    def publish(self, now: int, crash: bool) -> None:
        """Copy fresh values to the online store. If ``crash``, stop partway through."""

    def read(self, entity: str, now: int) -> int | None:
        """The value the live model gets."""

    def training(self, reads: list[Read]) -> list[int | None]:
        """The values a training set built afterwards contains for the same moments."""

    def close(self) -> None: ...


KINDS = {
    "lost": "serving never got a value that was published before",
    "backwards": "serving went back to an older value",
    "future": "training saw a value that had not arrived yet",
    "phantom": "a value came from nowhere",
}


@dataclass(frozen=True)
class Anomaly:
    kind: str
    read: Read
    got: int | None
    expected: int | None

    def __str__(self) -> str:
        side = "training" if self.kind == "future" else "serving"
        name = {True: "nothing", False: f"#{self.got}"}[self.got is None]
        want = "nothing" if self.expected is None else f"#{self.expected}"
        return (
            f"{self.kind.upper()}: {KINDS[self.kind]}. For {self.read.entity} at minute "
            f"{self.read.now}, {side} got {name} and should have got {want}"
        )


def _order(e: Event) -> tuple[int, int]:
    return e.happened, e.value


def _latest(events: list[Event]) -> int | None:
    """The newest event by the time it happened. Values break ties: they only grow."""
    return max(events, key=_order).value if events else None


def run(platform: Platform, history: list[Action]) -> list[Anomaly]:
    received: list[Event] = []
    published: list[Event] = []  # safely in the online store, as far as the platform said
    reads: list[Read] = []
    known: list[int | None] = []  # the newest value that had arrived at each read
    best_seen: dict[str, Event] = {}
    by_value: dict[int, Event] = {}
    found: list[Anomaly] = []
    for action in history:
        if isinstance(action, Event):
            platform.ingest(action)
            by_value.setdefault(action.value, action)
            received.append(action)
        elif isinstance(action, Publish):
            platform.publish(action.now, action.crash)
            if not action.crash:
                published = list(received)
        else:
            got = platform.read(action.entity, action.now)
            mine = [e for e in received if e.entity == action.entity]
            reads.append(action)
            known.append(_latest(mine))
            must = _latest([e for e in published if e.entity == action.entity])
            if got is not None and got not in {e.value for e in mine}:
                found.append(Anomaly("phantom", action, got, must))
                continue
            seen = best_seen.get(action.entity)
            served = by_value[got] if got is not None else None
            if seen and (served is None or _order(served) < _order(seen)):
                found.append(Anomaly("backwards", action, got, seen.value))
            elif must is not None and (served is None or _order(served) < _order(by_value[must])):
                found.append(Anomaly("lost", action, got, must))
            if served and (not seen or _order(served) > _order(seen)):
                best_seen[action.entity] = served
    for read, got, possible in zip(reads, platform.training(reads), known, strict=True):
        if got is None:
            continue
        if got not in by_value:
            found.append(Anomaly("phantom", read, got, possible))
        elif by_value[got].now > read.now:
            found.append(Anomaly("future", read, got, possible))
    return found


def shrink(make: Callable[[], Platform], history: list[Action], kind: str) -> list[Action]:
    """Remove actions while the same kind of anomaly remains (delta debugging)."""

    def fails(candidate: list[Action]) -> bool:
        platform = make()
        try:
            return any(a.kind == kind for a in run(platform, candidate))
        finally:
            platform.close()

    size = max(1, len(history) // 2)
    while True:
        i = 0
        removed = False
        while i < len(history):
            candidate = history[:i] + history[i + size :]
            if candidate and fails(candidate):
                history, removed = candidate, True
            else:
                i += size
        if size == 1 and not removed:
            return history
        size = max(1, size // 2)


@dataclass(frozen=True)
class Failure:
    seed: int
    anomaly: Anomaly
    history: list[Action]


def explore(
    make: Callable[[], Platform], cases: int, length: int = 30, faults=None, start: int = 0
) -> dict:
    """Run many random histories. Keep one minimal example of each kind of anomaly."""
    from featurequake.history import FAULTS, generate

    counts = dict.fromkeys(KINDS, 0)
    failed = 0
    examples: dict[str, Failure] = {}
    for seed in range(start, start + cases):
        history = generate(seed, length, FAULTS if faults is None else faults)
        platform = make()
        try:
            kinds = {a.kind for a in run(platform, history)}
        finally:
            platform.close()
        failed += bool(kinds)
        for kind in kinds:
            counts[kind] += 1
            if kind not in examples:
                small = shrink(make, history, kind)
                platform = make()
                try:
                    anomaly = next(a for a in run(platform, small) if a.kind == kind)
                finally:
                    platform.close()
                examples[kind] = Failure(seed, anomaly, small)
    return {"cases": cases, "failed": failed, "counts": counts, "examples": examples}
