"""Exact visibility over bounded, shared integer clock offsets."""

import re
from graphlib import TopologicalSorter
from itertools import combinations, product
from math import prod


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", value):
        raise ValueError("invalid clock, feature or decision identifier")
    return value


def _time(value):
    if type(value) is not int or abs(value) > 10**9:
        raise ValueError("expected integer milliseconds in [-10^9, 10^9]")
    return value


def _clocks(bounds):
    if not isinstance(bounds, dict) or not 1 <= len(bounds) <= 4 or bounds.get("ref") != [0, 0]:
        raise ValueError("offset_ms needs 1..4 clocks including ref fixed at zero")
    ranges = {}
    for name, pair in bounds.items():
        if not isinstance(pair, list) or len(pair) != 2 or _time(pair[0]) > _time(pair[1]):
            raise ValueError("expected inclusive [low, high] offset interval")
        ranges[_name(name)] = range(pair[0], pair[1] + 1)
    if prod(map(len, ranges.values())) > 4096:
        raise ValueError("offset product exceeds 4096 worlds")
    return dict(sorted(ranges.items()))


def _records(rows, clocks, *, features):
    kind, refs, fields, limit = (
        ("feature", "deps", {"event", "ready"}, 64) if features
        else ("decision", "uses", {"at"}, 32)
    )
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError(f"expected 1..{limit} {kind} records")
    index = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != {"id", "host", refs} | fields:
            raise ValueError(f"invalid {kind} fields")
        name = _name(row["id"])
        if name in index or _name(row["host"]) not in clocks:
            raise ValueError(f"duplicate {kind} id or unknown clock")
        links = row[refs]
        if not isinstance(links, list) or len(links) > 64 or (not features and not links):
            raise ValueError(f"invalid {refs} list")
        if len({_name(link) for link in links}) != len(links):
            raise ValueError(f"duplicate {refs} entry")
        if features:
            if _time(row["event"]) > _time(row["ready"]):
                raise ValueError("event cannot be later than ready")
        else:
            _time(row["at"])
        index[name] = row
    return dict(sorted(index.items()))


def _profiles(features, decisions):
    """Compress each dependency closure to one limiting witness per host.

    Offsets are shared within a host, so later local readiness dominates
    earlier readiness in every world. Keep lexical paths on equal times.
    """
    graph = {name: row["deps"] for name, row in features.items()}
    links = list(graph.values()) + [row["uses"] for row in decisions.values()]
    if any(link not in features for group in links for link in group):
        raise ValueError("unknown feature reference")

    profiles = {}

    def extend(target, name, dependencies):
        for child in dependencies:
            for host, (negative_time, path) in profiles[child].items():
                candidate = negative_time, (name, *path)
                if host not in target or candidate < target[host]:
                    target[host] = candidate
        return target

    for name in TopologicalSorter(graph).static_order():
        row = features[name]
        own = {row["host"]: (-row["ready"], (name,))}
        profiles[name] = extend(own, name, row["deps"])
    return {name: extend({}, name, row["uses"]) for name, row in decisions.items()}


def analyze(data: dict) -> dict:
    """Fail closed when any decision cannot see all inputs in every world."""
    if not isinstance(data, dict) or data.keys() != {"offset_ms", "features", "decisions"}:
        raise ValueError("expected offset_ms, features and decisions")
    clocks = _clocks(data["offset_ms"])
    features = _records(data["features"], clocks, features=True)
    decisions = _records(data["decisions"], clocks, features=False)
    profiles = _profiles(features, decisions)

    worlds = [dict(zip(clocks, offsets)) for offsets in product(*clocks.values())]
    visible = [0] * len(worlds)
    masks, reports, findings = {}, {}, []
    for name, row in decisions.items():
        mask = event_count = 0
        passing = failing = worst = best = None
        direct = [features[link] for link in row["uses"]]
        for i, clock in enumerate(worlds):
            at = row["at"] + clock[row["host"]]
            event_count += all(f["event"] + clock[f["host"]] <= at for f in direct)
            margin, path = min(
                (at + neg_ready - clock[host], chain)
                for host, (neg_ready, chain) in profiles[name].items()
            )
            if worst is None or (margin, path) < worst:
                worst = margin, path
            if best is None or margin > best:
                best = margin
            if margin >= 0:
                visible[i] += 1
                mask |= 1 << i
                if passing is None:
                    passing = clock
            elif failing is None:
                failing = clock

        masks[name] = mask
        status = "always" if failing is None else ("mixed" if passing else "never")
        reports[name] = {
            "status": status,
            "visible_count": mask.bit_count(),
            "event_only_count": event_count,
            "margin_ms": [worst[0], best],
            "worst_path": list(worst[1]),
            "pass_offset": passing,
            "fail_offset": failing,
        }
        if failing is not None:
            code = "ASOF_UNCERTAIN" if passing else "ASOF_FUTURE"
            findings.append({"code": code, "decision": name})

    pairs = [
        [a, b] for a, b in combinations(decisions, 2)
        if masks[a] and masks[b] and not (masks[a] & masks[b])
    ]
    findings.extend({"code": "ASOF_INCOMPATIBLE", "decisions": pair} for pair in pairs)
    joint = {
        "min_visible": min(visible),
        "max_visible": max(visible),
        "all_visible_worlds": visible.count(len(decisions)),
        "incompatible_pairs": pairs,
    }
    return {
        "findings": findings,
        "details": {"worlds": len(worlds), "decisions": reports, "joint": joint},
    }
