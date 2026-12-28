"""Check every original test ID and every independent regression boundary probe."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .replay import check, load

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "qa"
REQUIRED = load(QA / "required.json")
V11_EXTRA = load(QA / "v11_extra_units.json")
V11_COUNT = sum(len(v["units"]) for v in REQUIRED.values()) + len(V11_EXTRA)


def run(project, helper, *args, **env):
    cwd = ROOT if project == "agent-governor" else QA / project
    # Give each component its original fixture root and import the shipped code.
    output = subprocess.check_output(
        [sys.executable, "-B", QA / helper, *args], cwd=cwd, timeout=180,
        env=dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (cwd, ROOT))), **env))
    return json.loads(output)


def units():
    check(V11_COUNT == 155, "v1.1 unit registry drift")
    counts = {}
    for project, ids in REQUIRED.items():
        passed = run(project, "units.py")
        required = set(ids["units"])
        if project == "agent-governor":
            required.update(V11_EXTRA)
            check(len(required) == 67, "governor unit registry drift")
        missing = required - set(passed)
        check(not missing and len(set(passed)) == len(passed), f"{project} unit ID drift: {missing}")
        counts[project] = len(passed)
    return counts


def probes(results):
    counts = {}
    for project, ids in REQUIRED.items():
        rows = run(project, "probe.py", QA / (project + ".py"),
                   GOVERNOR_RESULTS=str(results.resolve()))
        check([r["id"] for r in rows] == sorted(ids["probes"]), f"{project} probe ID drift")
        errors = [r for r in rows if not r["passed"]]
        check(not errors, f"{project} probe failures: {errors}")
        counts[project] = len(rows)
        print(f"{project}: {len(rows)} boundary probes passed")
    return counts
