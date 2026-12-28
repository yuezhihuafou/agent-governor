"""Exhaustive minimal conflicts and minimum-cost rollback for additive budgets."""

import re
from itertools import combinations


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", value):
        raise ValueError("invalid configuration key or identifier")
    return value


def _number(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 1_000_000:
        raise ValueError(f"expected an integer in [{minimum}, 1000000]")
    return value


def _index(rows, fields, low, high):
    if not isinstance(rows, list) or not low <= len(rows) <= high:
        raise ValueError(f"expected {low}..{high} rows with fields {sorted(fields)}")
    index = {}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != fields:
            raise ValueError(f"expected fields {sorted(fields)}")
        name = _name(row["id"])
        if name in index:
            raise ValueError("duplicate id")
        index[name] = row
    return dict(sorted(index.items()))


def _validate(data):
    if not isinstance(data, dict) or data.keys() != {"base", "budgets", "changes"}:
        raise ValueError("expected base, budgets and changes")
    base = data["base"]
    if not isinstance(base, dict) or not 1 <= len(base) <= 64:
        raise ValueError("base must declare 1..64 keys")
    for key, value in base.items():
        _name(key)
        _number(value)
    budgets = _index(data["budgets"], {"id", "limit", "weights"}, 1, 8)
    for rule in budgets.values():
        _number(rule["limit"])
        weights = rule["weights"]
        if not isinstance(weights, dict) or not weights.keys() <= base.keys():
            raise ValueError("weights must map known keys to integers")
        if not sum(_number(w) for w in weights.values()):
            raise ValueError("at least one weight must be positive")
    changes = _index(data["changes"], {"id", "cost", "delta"}, 0, 12)
    written = set()
    for change in changes.values():
        _number(change["cost"], 1)
        delta = change["delta"]
        if not isinstance(delta, dict) or not delta or not delta.keys() <= base.keys():
            raise ValueError("delta must map known keys to nonzero integers")
        for key, value in delta.items():
            if not _number(value, -1_000_000) or base[key] + value < 0:
                raise ValueError("zero change or negative result")
            if key in written:
                raise ValueError("each key may have at most one writer")
            written.add(key)
    return base, budgets, changes


def _weighted(values, weights):
    return sum(n * weights.get(key, 0) for key, n in values.items())


def _optimal(candidates):
    # A valid base ensures at least one feasible rollback (remove everything).
    cost, count, remove = min(candidates)
    ties = sum((x, y) == (cost, count) for x, y, _ in candidates)
    return {"remove": remove, "cost": cost, "ties": ties}


def analyze(data: dict) -> dict:
    """Check the entire batch and all partial deployments, including credits."""
    base, budgets, changes = _validate(data)
    baseline, impact = {}, {}
    for key, rule in budgets.items():
        baseline[key] = _weighted(base, rule["weights"])
        if baseline[key] > rule["limit"]:
            raise ValueError(f"BASE_OVER_LIMIT {key}")
        impact[key] = {
            name: _weighted(row["delta"], rule["weights"]) for name, row in changes.items()
        }

    # Enumerate by cardinality. An immediate subset can fit while containing
    # an overrun, so propagate the existence of *any* failing smaller subset.
    unsafe, conflicts, current, robust = set(), [], [], []
    for size in range(len(changes) + 1):
        for kept in combinations(changes, size):
            readings = []
            for key, rule in budgets.items():
                used = baseline[key] + sum(impact[key][name] for name in kept)
                limit = rule["limit"]
                readings.append({
                    "id": key, "used": used, "limit": limit, "over": max(0, used - limit),
                })
            violations = [row for row in readings if row["over"]]
            inherited = any(kept[:i] + kept[i + 1:] in unsafe for i in range(size))
            if violations or inherited:
                unsafe.add(kept)
            if violations:
                if not inherited:
                    conflicts.append({"changes": list(kept), "violations": violations})
                continue
            remove = [key for key in changes if key not in kept]
            plan = sum(changes[key]["cost"] for key in remove), len(remove), remove
            current.append(plan)
            if not inherited:
                robust.append(plan)

    # The final combination contains the full selected batch, even when empty.
    details = {
        "selected": list(changes),
        "subsets": 1 << len(changes),
        "ok": not violations,
        "all_subsets_ok": not conflicts,
        "budgets": readings,
        "minimal_conflicts": conflicts,
        "rollback": {"current": _optimal(current), "all_subsets": _optimal(robust)},
    }
    findings = [{"code": "BUDGET_MUS", "changes": row["changes"]} for row in conflicts]
    return {"findings": findings, "details": details}
