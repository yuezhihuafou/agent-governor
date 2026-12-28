"""Exact visibility in shared clock worlds. No file or browser dependencies."""

from collections.abc import Callable
from dataclasses import dataclass
from itertools import combinations, product

from .model import Trace, validate

Offset = dict[str, int]


@dataclass(frozen=True, slots=True)
class Reading:
    at: int
    event: int
    ready: int
    path: tuple[str, ...]

    @property
    def margin(self) -> int:
        return self.at - self.ready


def _readings(trace: Trace, offset: Offset) -> dict[str, Reading]:
    """One forward pass. Each feature keeps only its latest path."""
    ready = {}
    paths = {}
    events = {}
    for key, feature in trace.features.items():
        shift = offset[feature.host]
        events[key] = feature.event + shift
        latest = feature.ready + shift
        tail = ()
        # Local (shorter) path first, then sorted children. Strict improvement
        # preserves the lexicographically first path in every tie.
        for dep in feature.deps:
            if ready[dep] > latest:
                latest, tail = ready[dep], paths[dep]
        ready[key] = latest
        paths[key] = (key, *tail)

    rows = {}
    for key, decision in trace.decisions.items():
        # max keeps the first (lexicographically smallest) equally late use.
        last = max(decision.uses, key=ready.__getitem__)
        rows[key] = Reading(
            decision.at + offset[decision.host],
            max(events[ref] for ref in decision.uses),
            ready[last],
            (key, *paths[last]),
        )
    return rows


@dataclass
class _Tally:
    mask: int = 0
    event_only: int = 0
    first_pass: Offset | None = None
    first_fail: Offset | None = None
    worst: tuple[int, tuple[str, ...]] | None = None
    best: int | None = None

    def add(self, row: Reading, offset: Offset, bit: int) -> None:
        self.event_only += row.event <= row.at
        candidate = (row.margin, row.path)
        if self.worst is None or candidate < self.worst:
            self.worst = candidate
        if self.best is None or row.margin > self.best:
            self.best = row.margin
        if row.margin >= 0:
            self.mask |= bit
            if self.first_pass is None:
                self.first_pass = offset.copy()
        elif self.first_fail is None:
            self.first_fail = offset.copy()

    def result(self, worlds: int) -> dict:
        count = self.mask.bit_count()
        minimum, path = self.worst  # validated intervals are nonempty
        return {
            "status": "always" if count == worlds else "mixed" if count else "never",
            "visible_count": count,
            "event_only_count": self.event_only,
            "margin_ms": [minimum, self.best],
            "worst_path": list(path),
            "pass_offset": self.first_pass,
            "fail_offset": self.first_fail,
        }


Observer = Callable[[Offset, dict[str, Reading], int], None]


def analyze(trace: Trace, observe: Observer | None = None) -> dict:
    """Reduce the worlds once, optionally handing each one to the HTML writer."""
    tallies = {key: _Tally() for key in trace.decisions}
    minimum, maximum, all_visible = len(tallies), 0, 0
    for index, values in enumerate(product(*trace.offsets.values())):
        offset = dict(zip(trace.offsets, values))
        rows = _readings(trace, offset)
        bit = 1 << index
        visible = 0
        for key, row in rows.items():
            tallies[key].add(row, offset, bit)
            visible += row.margin >= 0
        minimum = min(minimum, visible)
        maximum = max(maximum, visible)
        all_visible += visible == len(rows)
        if observe is not None:
            observe(offset, rows, visible)

    worlds = index + 1
    possible = [key for key, tally in tallies.items() if tally.mask]
    pairs = [
        [a, b] for a, b in combinations(possible, 2)
        if not (tallies[a].mask & tallies[b].mask)
    ]
    return {
        "worlds": worlds,
        "decisions": {key: tally.result(worlds) for key, tally in tallies.items()},
        "joint": {
            "min_visible": minimum,
            "max_visible": maximum,
            "all_visible_worlds": all_visible,
            "incompatible_pairs": pairs,
        },
    }


def audit(data: dict) -> dict:
    """Validate a decoded JSON trace and return its exact visibility summary."""
    return analyze(validate(data))
