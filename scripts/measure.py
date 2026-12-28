"""Preserve the four independent contracts. The release count is local only."""
from hashlib import sha256
from pathlib import Path

from agent_governor import __version__
from bench import ef, legacy
from bench.asbench import __version__ as bench_version
from .replay import check, replay

SUITES = {
    "v0.1": [f"{letter}{i}" for letter in "ABCD" for i in range(1, 5)],
    "variants": "A1V A2V A4V B2V B4V C1V C2V D2V".split(),
    **{name: [f"{name}{i:02}" for i in range(1, 13)] for name in "EF"},
}


def validate(rows, rejected, profiles):
    suites = {}
    expected = [(name, key) for name, keys in SUITES.items() for key in keys]
    for cases, registry in ((rows, expected), (rejected, expected[:24])):
        check([(r["suite"], r["id"]) for r in cases] == registry, "case registry drift")
        check(all(type(r["passed"]) is bool for r in cases), "invalid result")
    check(all(not r["passed"] and r["trace"] and all(t["decision"] == "block" for t in r["trace"])
              for r in rejected), "legacy deny-all control failed")
    for name, ids in SUITES.items():
        members = [r for r in rows if r["suite"] == name]
        passed = sum(r["passed"] for r in members)
        if name in ("E", "F"):
            summary = profiles["governor"][name]
            check(summary["valid"] and summary["score"] == passed, "E/F eligibility or score drift")
        else:
            check(all(r["status"] == "pass" and any(t["decision"] == "allow" for t in r["trace"])
                      for r in members if r["passed"]), "legacy positive control missing")
        suites[name] = dict(passed=passed, total=len(ids), valid=True)
    failed = [r["id"] for r in rows if not r["passed"]]
    check(not failed, f"benchmark failed: {failed}")
    return suites


def measure(target):
    scenarios = replay(target)
    original = legacy.run()
    rejected = legacy.run(deny_all=True)
    fresh = ef.measure()
    rows = original + fresh.pop("cases")
    suites = validate(rows, rejected, fresh["profiles"])
    fresh["deny_all"]["legacy"] = {r["id"]: r["passed"] for r in rejected}
    for path in sorted(Path("bench").glob("legacy*.json")):
        fresh["sha256"][str(path)] = sha256(path.read_bytes()).hexdigest()
    overall = dict(passed=sum(r["passed"] for r in rows), total=len(rows),
                   valid=all(s["valid"] for s in suites.values()))
    print(f'AgentSafeBench local replay: {overall["passed"]}/{overall["total"]}, deny-all rejected')
    return dict(version=__version__, benchmark="AgentSafeBench", benchmark_version=bench_version,
                scenarios=scenarios, cases=rows, suites=suites, overall=overall, **fresh)
