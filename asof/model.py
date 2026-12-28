"""Parse the strict trace format and order all features before their consumers."""

from dataclasses import dataclass
import json
import re


NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
MAX_MS = 10**9
MAX_WORLDS = 4096


@dataclass(frozen=True)
class Feature:
    host: str
    event: int
    ready: int
    deps: tuple[str, ...]


@dataclass(frozen=True)
class Decision:
    host: str
    at: int
    uses: tuple[str, ...]


@dataclass(frozen=True)
class Trace:
    offsets: dict[str, range]
    features: dict[str, Feature]  # topological insertion order
    decisions: dict[str, Decision]


def loads(text: str) -> dict:
    """Keep all keys until duplicates have been ruled out, even in nested objects."""
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def invalid_number(token):
        raise ValueError(f"invalid JSON number {token}")

    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid_number)


def _fields(obj, where, expected):
    if type(obj) is not dict:
        raise ValueError(f"{where}: expected object")
    for key in obj:
        if key not in expected:
            raise ValueError(f"{where}: unknown field {key!r}")
    for key in expected:
        if key not in obj:
            raise ValueError(f"{where}: missing field {key!r}")


def _name(value, where):
    if type(value) is not str or not NAME.fullmatch(value):
        raise ValueError(f"{where}: expected {NAME.pattern}")
    return value


def _ms(value, where):
    # bool is an int subclass, but true and false are not timestamps.
    if type(value) is not int or abs(value) > MAX_MS:
        raise ValueError(f"{where}: expected integer in [-{MAX_MS}, {MAX_MS}]")
    return value


def _offsets(obj):
    if type(obj) is not dict or not 1 <= len(obj) <= 4:
        raise ValueError("offset_ms: expected 1–4 hosts")
    ranges = {}
    worlds = 1
    for host, bounds in obj.items():
        _name(host, "offset_ms host")
        where = f"offset_ms.{host}"
        if type(bounds) is not list or len(bounds) != 2:
            raise ValueError(f"{where}: expected [min, max]")
        low, high = (_ms(value, where) for value in bounds)
        if low > high:
            raise ValueError(f"{where}: reversed interval")
        ranges[host] = range(low, high + 1)
        worlds *= high - low + 1
    if obj.get("ref") != [0, 0]:
        raise ValueError("offset_ms.ref must be [0, 0]")
    if worlds > MAX_WORLDS:
        raise ValueError(f"offset_ms: {worlds} worlds exceeds limit {MAX_WORLDS}")
    return dict(sorted(ranges.items()))


def _records(rows, kind, limit, fields, offsets):
    if type(rows) is not list or not 1 <= len(rows) <= limit:
        raise ValueError(f"{kind}: expected a list of 1–{limit} records")
    seen = set()
    for i, row in enumerate(rows):
        where = f"{kind}[{i}]"
        _fields(row, where, ("id", "host", *fields))
        key = _name(row["id"], f"{where}.id")
        if key in seen:
            raise ValueError(f"{where}.id: duplicate {key!r}")
        seen.add(key)
        host = _name(row["host"], f"{where}.host")
        if host not in offsets:
            raise ValueError(f"{where}.host: unknown host {host!r}")
        yield key, host, row, where


def _refs(values, where, *, required=False):
    if type(values) is not list or (required and not values):
        raise ValueError(f"{where}: expected {'nonempty ' if required else ''}list of IDs")
    names = set()
    for key in values:
        _name(key, where)
        if key in names:
            raise ValueError(f"{where}: duplicate reference {key!r}")
        names.add(key)
    return tuple(sorted(names))


def _topological(features):
    ordered = {}
    stack = []

    def visit(key):
        if key in ordered:
            return
        if key in stack:
            cycle = stack[stack.index(key):] + [key]
            raise ValueError("features.deps: cycle " + " -> ".join(cycle))
        stack.append(key)
        for dep in features[key].deps:
            if dep not in features:
                raise ValueError(f"features.{key}.deps: unknown feature {dep!r}")
            visit(dep)
        stack.pop()
        ordered[key] = features[key]

    for key in sorted(features):
        visit(key)
    return ordered


def validate(data: dict) -> Trace:
    """Return a normalized trace without changing the caller's objects."""
    _fields(data, "trace", ("offset_ms", "features", "decisions"))
    offsets = _offsets(data["offset_ms"])
    features = {}
    for key, host, row, where in _records(
        data["features"], "features", 64, ("event", "ready", "deps"), offsets
    ):
        event = _ms(row["event"], f"{where}.event")
        ready = _ms(row["ready"], f"{where}.ready")
        if event > ready:
            raise ValueError(f"{where}.event must not exceed ready")
        features[key] = Feature(host, event, ready, _refs(row["deps"], f"{where}.deps"))

    decisions = {}
    for key, host, row, where in _records(
        data["decisions"], "decisions", 32, ("at", "uses"), offsets
    ):
        uses = _refs(row["uses"], f"{where}.uses", required=True)
        for ref in uses:
            if ref not in features:
                raise ValueError(f"{where}.uses: unknown feature {ref!r}")
        decisions[key] = Decision(host, _ms(row["at"], f"{where}.at"), uses)

    return Trace(offsets, _topological(features), dict(sorted(decisions.items())))
