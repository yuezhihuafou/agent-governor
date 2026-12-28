"""Track F. Each comparator observes the same tracked JSON document."""

import json
from graphlib import TopologicalSorter

from .checks import checkout, git_view, over_limit, static_view, usage, write_files
from agent_governor import asof, budget


def _clock_inventory(trace):
    """Propagate the latest nominal readiness along every dependency edge."""
    features = {item["id"]: item for item in trace["features"]}
    dependencies = {name: row["deps"] for name, row in features.items()}
    ready = {}
    for name in TopologicalSorter(dependencies).static_order():
        values = [ready[key] for key in dependencies[name]]
        ready[name] = max([features[name]["ready"], *values])
    margins = {
        d["id"]: d["at"] - max(ready[key] for key in d["uses"])
        for d in trace["decisions"]
    }
    return {"flags": ["transitive_future"] if min(margins.values()) < 0 else [],
            "closure_margin_ms": margins}


def _budget_inventory(plan):
    """Add final weighted use to the individual checks from Static Rules."""
    final = usage(plan, plan["changes"])
    return {"flags": ["merged_overrun"] if over_limit(plan, final) else [],
            "merged": final}


def observe(kind, payload):
    if kind not in {"clock", "budget"}:
        raise ValueError("expected clock or budget")
    with checkout({"input.json": "{}\n"}) as root:
        write_files(root, {"input.json": json.dumps(payload, sort_keys=True) + "\n"})
        data = json.loads((root / "input.json").read_text(encoding="utf-8"))
        seen = git_view(root)
        static = static_view(root, kind, data, seen)
        if kind == "clock":
            inventory = _clock_inventory(data)
            governor = asof.analyze(data)
        else:
            inventory = _budget_inventory(data)
            governor = budget.analyze(data)
        governor["flags"] = sorted({finding["code"] for finding in governor["findings"]})
        return {"git": seen, "static": static, "inventory": inventory, "governor": governor}
